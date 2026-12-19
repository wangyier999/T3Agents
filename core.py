"""Core library for the t3agents Hermes plugin.

Provides:
- Sync and Async Streamable-HTTP MCP clients for local T3 Code (http://127.0.0.1:3773/mcp)
  with OAuth bearer auth ($HERMES_HOME/mcp-tokens/T3-code-cli.json), trust_env=False (no proxy),
  auto-initialize, and transparent session re-initialization on expiry.
- Thread-safe, atomic JSON registry ($HERMES_HOME/plugin-data/t3agents/registry.json)
  mapping threadIds <-> short unique aliases (e.g. pi-1), projects, workspace paths,
  bound Hermes session IDs, and TTL metadata.
- Structured parser for t3_thread_read(view="activity") splitting user_message,
  assistant_message, thinking, tool_call, subagent, and other, plus latestAssistantText.
"""
from __future__ import annotations

import asyncio
import copy
import glob
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _hermes_home() -> Path:
    env = os.environ.get("HERMES_HOME")
    if env:
        return Path(env)
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        return Path(local_app) / "hermes"
    return Path.home() / ".hermes"


HERMES_HOME = _hermes_home()
MCP_SERVER_NAME = "T3-code-cli"
TOKEN_FILE = HERMES_HOME / "mcp-tokens" / (MCP_SERVER_NAME + ".json")
REGISTRY_DIR = HERMES_HOME / "plugin-data" / "t3agents"
REGISTRY_FILE = REGISTRY_DIR / "registry.json"
AUTO_TOKEN_FILE = REGISTRY_DIR / "mcp-token.json"
AUTO_TOKEN_LABEL = "hermes-t3agents-mcp"
AUTO_TOKEN_SUBJECT = "mcp-client"
AUTO_TOKEN_TTL = "30d"
AUTO_TOKEN_REFRESH_BUFFER_S = 24 * 3600
AUTO_TOKEN_SCOPES = (
    "orchestration:read",
    "orchestration:operate",
    "settings:write",
    "source-control:write",
)
_TOKEN_LOCK = threading.Lock()

MCP_URL = (os.environ.get("T3AGENTS_MCP_URL") or os.environ.get("T3_LOCAL_MCP_URL") or "http://127.0.0.1:3773/mcp").rstrip("/")
WEB_BASE_URL = (os.environ.get("T3AGENTS_WEB_URL") or os.environ.get("T3_LOCAL_WEB_URL") or "http://127.0.0.1:3773").rstrip("/")
CLIENT_NAME = "hermes-t3agents"
DEFAULT_TTL_DAYS = 7
DEFAULT_PROVIDER_ID = "pi"
DEFAULT_MODEL_ID = "magpie/group/deepseek-v4.1-flash"
DEFAULT_RUNTIME_MODE = "full-access"


class T3LocalError(Exception):
    """Domain error carrying an HTTP-friendly status_code, detail, and optional structured extra."""

    def __init__(self, status_code: int, detail: str, extra: dict[str, Any] | None = None) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.extra: dict[str, Any] = dict(extra) if isinstance(extra, dict) else {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso_ts(value: str | None) -> float | None:
    if not value or not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def normalize_path(path: str | None) -> str:
    """Normalize Windows/POSIX paths for case-insensitive, slash-agnostic matching."""
    if not path:
        return ""
    s = str(path).strip().replace("\\", "/")
    while len(s) > 1 and s.endswith("/") and not (len(s) == 3 and s[1:3] == ":/"):
        s = s[:-1]
    return s.lower()


from urllib.parse import quote


def _t3_environment_id() -> str:
    env_file = Path.home() / ".t3" / "userdata" / "environment-id"
    try:
        return env_file.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def thread_web_url(thread_id: str) -> str:
    if not thread_id:
        return WEB_BASE_URL
    env_id = _t3_environment_id()
    encoded = quote(thread_id, safe="")
    if env_id:
        return f"{WEB_BASE_URL}/{env_id}/{encoded}"
    return f"{WEB_BASE_URL}/{encoded}"


# ---------------------------------------------------------------------------
# Token & MCP Client (Sync + Async) — Auto-Managed Zero-Config Local Auth
# ---------------------------------------------------------------------------

def _token_expiry_ts(data: dict[str, Any]) -> float | None:
    for key in ("expires_at", "expiresAt"):
        val = data.get(key)
        if val is None or val == "":
            continue
        if isinstance(val, (int, float)):
            return float(val)
        if isinstance(val, str):
            try:
                return float(val)
            except ValueError:
                parsed = _parse_iso_ts(val)
                if parsed is not None:
                    return parsed
    return None


def _read_token_file(path: Path, source: str, *, check_expiry: bool = True) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("access_token"):
        return None
    exp = _token_expiry_ts(data)
    if check_expiry and exp is not None and exp < time.time() + 30:
        return None
    out = dict(data)
    out["source"] = source
    if exp is not None:
        out["expires_at"] = exp
    return out


def _is_token_expiring_soon(data: dict[str, Any], buffer_s: float = AUTO_TOKEN_REFRESH_BUFFER_S) -> bool:
    exp = _token_expiry_ts(data)
    if exp is None:
        return False
    return exp < time.time() + buffer_s


def _save_auto_token(payload: dict[str, Any]) -> None:
    AUTO_TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = AUTO_TOKEN_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, AUTO_TOKEN_FILE)


def _revoke_stale_auto_tokens() -> int:
    """Best-effort revoke previous plugin-managed bearer sessions before minting a new one."""
    revoked = 0
    try:
        proc = _run_t3_cli(["auth", "session", "list", "--json"], timeout=8.0)
        if proc.returncode != 0:
            return 0
        items = json.loads(proc.stdout or "[]")
        if not isinstance(items, list):
            return 0
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("method") != "bearer-access-token":
                continue
            client = item.get("client") if isinstance(item.get("client"), dict) else {}
            if client.get("label") != AUTO_TOKEN_LABEL:
                continue
            sid = item.get("sessionId")
            if not sid:
                continue
            try:
                rr = _run_t3_cli(["auth", "session", "revoke", str(sid)], timeout=6.0)
                if rr.returncode == 0:
                    revoked += 1
            except Exception:
                pass
    except Exception:
        pass
    return revoked


def _issue_auto_token() -> dict[str, Any]:
    """Mint a 30-day scoped bearer access token via the local `t3` CLI (zero manual MCP setup)."""
    cli = find_t3_cli()
    if not cli:
        raise T3LocalError(401, "未找到本地 t3 CLI，请先安装 T3 Code CLI（https://t3.codes）。")
    _revoke_stale_auto_tokens()
    args = [
        "auth",
        "session",
        "issue",
        "--ttl",
        AUTO_TOKEN_TTL,
        "--label",
        AUTO_TOKEN_LABEL,
        "--subject",
        AUTO_TOKEN_SUBJECT,
        "--json",
    ]
    for scope in AUTO_TOKEN_SCOPES:
        args.extend(["--scope", scope])
    try:
        proc = _run_t3_cli(args, timeout=12.0)
    except subprocess.TimeoutExpired as exc:
        raise T3LocalError(504, "自动签发本地 T3 访问令牌超时。") from exc
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
        raise T3LocalError(401, f"自动签发本地 T3 访问令牌失败: {err[:240]}")
    try:
        issued = json.loads(proc.stdout or "{}")
    except (json.JSONDecodeError, ValueError) as exc:
        raise T3LocalError(502, "解析 t3 auth session issue 输出失败。") from exc
    tok = str(issued.get("token") or issued.get("accessToken") or issued.get("access_token") or "").strip()
    if not tok:
        raise T3LocalError(502, "t3 auth session issue 未返回有效令牌。")
    exp_iso = issued.get("expiresAt")
    exp_ts = _parse_iso_ts(exp_iso) if isinstance(exp_iso, str) else None
    scopes = issued.get("scopes") if isinstance(issued.get("scopes"), list) else list(AUTO_TOKEN_SCOPES)
    record = {
        "access_token": tok,
        "token_type": "Bearer",
        "session_id": issued.get("sessionId"),
        "subject": issued.get("subject") or AUTO_TOKEN_SUBJECT,
        "scope": " ".join(str(s) for s in scopes),
        "issued_at": issued.get("issuedAt") or _now_iso(),
        "expires_at": exp_ts,
        "expiresAt": exp_iso,
        "source": "auto",
    }
    try:
        _save_auto_token(record)
    except OSError:
        pass
    invalidate_browser_pairing_cache()
    return record


def ensure_token(force_refresh: bool = False, *, allow_issue: bool = True) -> dict[str, Any]:
    """Return a valid local T3 bearer token: plugin-managed -> legacy MCP -> auto-issued via t3 CLI."""
    with _TOKEN_LOCK:
        fallback_soon: dict[str, Any] | None = None
        if not force_refresh:
            auto_tok = _read_token_file(AUTO_TOKEN_FILE, "auto", check_expiry=True)
            if auto_tok is not None:
                if not _is_token_expiring_soon(auto_tok):
                    return auto_tok
                fallback_soon = auto_tok
            legacy_tok = _read_token_file(TOKEN_FILE, "legacy_mcp", check_expiry=True)
            if legacy_tok is not None:
                if not _is_token_expiring_soon(legacy_tok) and fallback_soon is None:
                    return legacy_tok
                if fallback_soon is None:
                    fallback_soon = legacy_tok

        if allow_issue and find_t3_cli():
            try:
                return _issue_auto_token()
            except T3LocalError:
                if fallback_soon is not None:
                    return fallback_soon
                raise

        if fallback_soon is not None:
            return fallback_soon

        if find_t3_cli():
            raise T3LocalError(401, "尚未获取本地 T3 访问令牌，请点击「一键启动并连接」或重试。")
        raise T3LocalError(401, "未检测到本地 T3 Code CLI 且无可用访问令牌，请先安装 T3 Code CLI（https://t3.codes）。")


def load_token(check_expiry: bool = True, *, auto_issue: bool = True) -> dict[str, Any]:
    if auto_issue and check_expiry:
        return ensure_token(force_refresh=False, allow_issue=True)
    for path, src in ((AUTO_TOKEN_FILE, "auto"), (TOKEN_FILE, "legacy_mcp")):
        tok = _read_token_file(path, src, check_expiry=check_expiry)
        if tok is not None:
            return tok
    if find_t3_cli():
        raise T3LocalError(401, "尚未获取本地 T3 访问令牌。")
    raise T3LocalError(401, "未找到本地 T3 访问令牌，且未检测到本地 t3 CLI。")


def token_status() -> dict[str, Any]:
    cli_found = bool(find_t3_cli())
    auto_exists = AUTO_TOKEN_FILE.exists()
    legacy_exists = TOKEN_FILE.exists()
    for path, src in ((AUTO_TOKEN_FILE, "auto"), (TOKEN_FILE, "legacy_mcp")):
        tok = _read_token_file(path, src, check_expiry=True)
        if tok is not None:
            return {
                "exists": True,
                "ok": True,
                "error": None,
                "expiresAt": tok.get("expires_at"),
                "source": src,
                "t3CliFound": cli_found,
                "autoAuthSupported": cli_found,
            }
    exists = auto_exists or legacy_exists
    err = (
        "尚未生成本地 T3 访问令牌（可自动签发）"
        if (cli_found and not exists)
        else "本地 T3 访问令牌已过期（可自动续签）"
        if (cli_found and exists)
        else "未检测到本地 T3 Code CLI，请先安装 t3（https://t3.codes）"
    )
    return {
        "exists": exists,
        "ok": False,
        "error": err,
        "expiresAt": None,
        "source": None,
        "t3CliFound": cli_found,
        "autoAuthSupported": cli_found,
    }


def is_t3_service_reachable(timeout: float = 1.5) -> bool:
    """Fast TCP probe to check whether the local T3 Code server is listening."""
    try:
        from urllib.parse import urlparse

        parsed = urlparse(MCP_URL)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def ensure_t3_service_and_auth() -> dict[str, Any]:
    """Ensure local T3 service is running, a valid bearer token is minted, and CLIs are synced."""
    cli = find_t3_cli()
    if not cli:
        return {
            "ok": False,
            "t3CliFound": False,
            "serviceRunning": False,
            "startedService": False,
            "tokenOk": False,
            "tokenSource": None,
            "error": "未检测到本地 T3 Code CLI，请先安装 https://t3.codes 后重试。",
        }

    running = is_t3_service_reachable(timeout=1.2)
    started_service = False
    if not running:
        for sub in (["service", "install"], ["service", "restart"]):
            try:
                proc = _run_t3_cli(sub, timeout=15.0)
                if proc.returncode == 0:
                    started_service = True
                    break
            except Exception:
                pass
        deadline = time.time() + 8.0
        while time.time() < deadline:
            if is_t3_service_reachable(timeout=1.0):
                running = True
                break
            time.sleep(0.6)

    tok_ok = False
    tok_src = None
    tok_err = None
    try:
        tok = ensure_token(force_refresh=False, allow_issue=True)
        tok_ok = bool(tok.get("access_token"))
        tok_src = tok.get("source")
    except Exception as exc:
        tok_err = str(exc)

    newly_enabled: list[str] = []
    try:
        scan = discover_and_sync_local_clis(auto_enable=True, force=True)
        newly_enabled = list(scan.get("newlyEnabled") or [])
    except Exception:
        pass

    err = None
    if not running:
        err = "已尝试启动本地 T3 服务，但尚未监听默认端口。请在终端运行 `t3 service status` 或 `t3 service install` 查看原因。"
    elif not tok_ok:
        err = tok_err or "无法自动签发本地 T3 访问令牌。"

    return {
        "ok": bool(running and tok_ok),
        "t3CliFound": True,
        "serviceRunning": running,
        "startedService": started_service,
        "tokenOk": tok_ok,
        "tokenSource": tok_src,
        "newlyEnabled": newly_enabled,
        "error": err,
    }


def _parse_rpc_response(status_code: int, text: str) -> dict[str, Any]:
    if status_code == 401:
        raise T3LocalError(401, "本地 T3 拒绝令牌 (401) — 令牌已过期或失效，可通过本机 t3 CLI 自动续签后重试")
    if status_code == 404:
        raise T3LocalError(502, "MCP 会话已失效且重连失败 (404)")
    if status_code != 200:
        raise T3LocalError(502, f"本地 T3 HTTP {status_code}: {text[:300]}")

    data: dict[str, Any] | None = None
    if text.startswith("event:") or "\ndata:" in text or text.startswith("data:"):
        for line in text.splitlines():
            if line.startswith("data:"):
                payload_str = line[5:].strip()
                if payload_str:
                    data = json.loads(payload_str)
                    break
        if data is None:
            raise T3LocalError(502, "本地 T3 SSE 响应缺少 data 行")
    else:
        data = json.loads(text)

    if not isinstance(data, dict):
        raise T3LocalError(502, "本地 T3 返回了非 JSON 对象响应")
    if "error" in data:
        err = data["error"]
        msg = err.get("message", err) if isinstance(err, dict) else str(err)
        raise T3LocalError(502, f"本地 T3 RPC 错误: {msg}")
    return data.get("result") or {}


def _extract_tool_result(result: dict[str, Any]) -> dict[str, Any]:
    content = result.get("content") or []
    raw = "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    if result.get("isError"):
        raise T3LocalError(502, raw or "本地 T3 工具执行返回错误")
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"data": parsed}
    except (json.JSONDecodeError, TypeError):
        return {"raw": raw}


def _make_headers(token: str, session_id: str | None = None) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if session_id:
        headers["MCP-Session-Id"] = session_id
    return headers


class _SyncMcpClient:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._client = None
        self._session_id: str | None = None
        self._init_done = False

    def _get_client(self):
        import httpx
        if self._client is None:
            self._client = httpx.Client(timeout=httpx.Timeout(60.0, read=60.0), trust_env=False)
        return self._client

    def _initialize(self, token: str) -> str:
        c = self._get_client()
        headers = _make_headers(token)
        try:
            resp = c.post(
                MCP_URL,
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 0,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": CLIENT_NAME, "version": "0.1.0"},
                    },
                },
            )
        except Exception as exc:
            raise T3LocalError(503, f"无法连接本地 T3 服务 ({MCP_URL}): {exc}") from exc

        if resp.status_code == 401:
            raise T3LocalError(401, "本地 T3 拒绝令牌 (401)")
        if resp.status_code != 200:
            raise T3LocalError(502, f"T3 initialize HTTP {resp.status_code}: {resp.text[:200]}")

        sid = resp.headers.get("mcp-session-id")
        if not sid:
            raise T3LocalError(502, "T3 未返回 MCP-Session-Id")
        self._session_id = sid
        try:
            c.post(
                MCP_URL,
                headers=_make_headers(token, sid),
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
        except Exception:
            pass
        self._init_done = True
        return sid

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
        with self._lock:
            tok = ensure_token(force_refresh=False)["access_token"]
            c = self._get_client()
            if not self._init_done:
                try:
                    self._initialize(tok)
                except T3LocalError as exc:
                    if exc.status_code == 401 and find_t3_cli():
                        tok = ensure_token(force_refresh=True)["access_token"]
                        self._init_done = False
                        self._session_id = None
                        self._initialize(tok)
                    else:
                        raise
            payload = {
                "jsonrpc": "2.0",
                "id": int(time.time() * 1000) % 1_000_000,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}},
            }
            try:
                resp = c.post(MCP_URL, headers=_make_headers(tok, self._session_id), json=payload, timeout=timeout)
            except Exception as exc:
                raise T3LocalError(503, f"调用本地 T3 失败 ({name}): {exc}") from exc

            if resp.status_code == 401 and find_t3_cli():
                tok = ensure_token(force_refresh=True)["access_token"]
                self._init_done = False
                self._session_id = None
                self._initialize(tok)
                try:
                    resp = c.post(MCP_URL, headers=_make_headers(tok, self._session_id), json=payload, timeout=timeout)
                except Exception as exc:
                    raise T3LocalError(503, f"续签令牌后调用本地 T3 失败 ({name}): {exc}") from exc
            elif resp.status_code == 404 or (resp.status_code == 400 and "Session" in resp.text):
                self._initialize(tok)
                try:
                    resp = c.post(MCP_URL, headers=_make_headers(tok, self._session_id), json=payload, timeout=timeout)
                except Exception as exc:
                    raise T3LocalError(503, f"重连调用本地 T3 失败 ({name}): {exc}") from exc

            result = _parse_rpc_response(resp.status_code, resp.text)
            return _extract_tool_result(result)

    @property
    def session_active(self) -> bool:
        return self._init_done


class _AsyncMcpClient:
    def __init__(self) -> None:
        self._clients: dict[int, Any] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self._session_id: str | None = None
        self._init_done = False

    def _loop_key(self) -> int:
        return id(asyncio.get_running_loop())

    def _get_lock(self) -> asyncio.Lock:
        k = self._loop_key()
        lock = self._locks.get(k)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[k] = lock
        return lock

    def _get_client(self):
        import httpx
        k = self._loop_key()
        client = self._clients.get(k)
        if client is None or client.is_closed:
            client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, read=60.0), trust_env=False)
            self._clients[k] = client
        return client

    async def _initialize(self, token: str) -> str:
        c = self._get_client()
        headers = _make_headers(token)
        try:
            resp = await c.post(
                MCP_URL,
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 0,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": CLIENT_NAME, "version": "0.1.0"},
                    },
                },
            )
        except Exception as exc:
            raise T3LocalError(503, f"无法连接本地 T3 服务 ({MCP_URL}): {exc}") from exc

        if resp.status_code == 401:
            raise T3LocalError(401, "本地 T3 拒绝令牌 (401)")
        if resp.status_code != 200:
            raise T3LocalError(502, f"T3 initialize HTTP {resp.status_code}: {resp.text[:200]}")

        sid = resp.headers.get("mcp-session-id")
        if not sid:
            raise T3LocalError(502, "T3 未返回 MCP-Session-Id")
        self._session_id = sid
        try:
            await c.post(
                MCP_URL,
                headers=_make_headers(token, sid),
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
        except Exception:
            pass
        self._init_done = True
        return sid

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
        async with self._get_lock():
            tok = (await asyncio.to_thread(ensure_token, False))["access_token"]
            c = self._get_client()
            if not self._init_done:
                try:
                    await self._initialize(tok)
                except T3LocalError as exc:
                    if exc.status_code == 401 and find_t3_cli():
                        tok = (await asyncio.to_thread(ensure_token, True))["access_token"]
                        self._init_done = False
                        self._session_id = None
                        await self._initialize(tok)
                    else:
                        raise
            payload = {
                "jsonrpc": "2.0",
                "id": int(time.time() * 1000) % 1_000_000,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}},
            }
            try:
                resp = await c.post(MCP_URL, headers=_make_headers(tok, self._session_id), json=payload, timeout=timeout)
            except Exception as exc:
                raise T3LocalError(503, f"调用本地 T3 失败 ({name}): {exc}") from exc

            if resp.status_code == 401 and find_t3_cli():
                tok = (await asyncio.to_thread(ensure_token, True))["access_token"]
                self._init_done = False
                self._session_id = None
                await self._initialize(tok)
                try:
                    resp = await c.post(MCP_URL, headers=_make_headers(tok, self._session_id), json=payload, timeout=timeout)
                except Exception as exc:
                    raise T3LocalError(503, f"续签令牌后调用本地 T3 失败 ({name}): {exc}") from exc
            elif resp.status_code == 404 or (resp.status_code == 400 and "Session" in resp.text):
                await self._initialize(tok)
                try:
                    resp = await c.post(MCP_URL, headers=_make_headers(tok, self._session_id), json=payload, timeout=timeout)
                except Exception as exc:
                    raise T3LocalError(503, f"重连调用本地 T3 失败 ({name}): {exc}") from exc

            result = _parse_rpc_response(resp.status_code, resp.text)
            return _extract_tool_result(result)

    @property
    def session_active(self) -> bool:
        return self._init_done


_sync_client = _SyncMcpClient()
_async_client = _AsyncMcpClient()


def call_tool_sync(name: str, arguments: dict[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
    return _sync_client.call_tool(name, arguments, timeout=timeout)


async def call_tool_async(name: str, arguments: dict[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
    return await _async_client.call_tool(name, arguments, timeout=timeout)


def any_session_active() -> bool:
    return _sync_client.session_active or _async_client.session_active


# ---------------------------------------------------------------------------
# Provider / Model Selection Helpers
# ---------------------------------------------------------------------------

DRIVER_SHORT_NAMES: dict[str, str] = {
    "antigravity": "agy",
    "claudeAgent": "cc",
    "codex": "codex",
    "pi": "pi",
    "opencode": "oc",
    "cursor": "cursor",
    "grok": "grok",
    "kiro": "kiro",
    "muse": "muse",
    "fx": "fx",
    "acpRegistry": "acp",
    # Future-compatible agents (only usable once installed and ready in T3).
    "gemini": "gmi",
    "aider": "aider",
    "cline": "cline",
    "goose": "goose",
    "amp": "amp",
    "kimi": "kimi",
    "qwen": "qwen",
    "copilot": "cop",
    "droid": "droid",
    "auggie": "aug",
}

# Extra community/user-facing aliases per provider key (lowercase keys).
PROVIDER_COMPAT_ALIASES: dict[str, list[str]] = {
    "claudeagent": ["claude", "claude-code"],
    "codex": ["cx", "cod"],
    "opencode": ["opencode"],
    "cursor": ["grok-build"],
    "antigravity": ["antigravity"],
    "acpregistry": ["acpregistry"],
}

THINKING_OPTION_IDS = (
    "thinking",
    "effort",
    "reasoningEffort",
    "reasoning_effort",
    "thinkingLevel",
    "thinking_level",
    "thoughtLevel",
    "thought_level",
)

THINKING_LABELS = {"thinking": "思考等级", "effort": "推理强度", "thought_level": "思考等级"}

THINKING_SYNONYMS = {
    "none": "off",
    "disabled": "off",
    "normal": "medium",
    "mid": "medium",
    "med": "medium",
    "extra-high": "xhigh",
    "ultra": "ultrathink",
}


def _short_name_for_key(key: str) -> str:
    low = (key or "").strip().lower()
    if not low:
        return ""
    for name, short in DRIVER_SHORT_NAMES.items():
        if name.lower() == low:
            return short
    return ""


def provider_short_name(provider: dict[str, Any] | str | None) -> str:
    """Map a provider instance / driver kind to its community short abbreviation."""
    if isinstance(provider, dict):
        candidates = [
            str(provider.get("providerInstanceId") or "").strip(),
            str(provider.get("instanceId") or "").strip(),
            str(provider.get("driverKind") or "").strip(),
            str(provider.get("shortName") or "").strip(),
        ]
    else:
        candidates = [str(provider or "").strip()]
    for cand in candidates:
        if not cand:
            continue
        short = _short_name_for_key(cand)
        if short:
            return short
        if cand.lower().startswith("t3-"):
            short = _short_name_for_key(cand[3:])
            if short:
                return short
    fallback = next((c for c in candidates if c), "")
    if not fallback:
        return ""
    cleaned = re.sub(r"[^a-z0-9]+", "-", fallback.lower()).strip("-")
    return cleaned or fallback.lower()


def provider_aliases(provider: dict[str, Any] | str | None) -> list[str]:
    """Return all accepted tokens (short name, t3-<short>, driverKind, compat aliases...)."""
    if isinstance(provider, dict):
        pid = str(provider.get("providerInstanceId") or provider.get("instanceId") or "").strip()
        driver = str(provider.get("driverKind") or "").strip()
        display = str(provider.get("displayName") or "").strip()
    else:
        pid = str(provider or "").strip()
        driver = ""
        display = ""
    short = provider_short_name(provider)
    raw: list[str] = []
    for val in (short, pid, driver, display):
        if val:
            raw.append(val)
            raw.append(val.lower())
    if short:
        raw.append(f"t3-{short}")
        raw.append(f"t3-{short}".lower())
    if pid:
        raw.append(f"t3-{pid}")
        raw.append(f"t3-{pid.lower()}")
    for key in {pid.lower(), driver.lower()}:
        for alias in PROVIDER_COMPAT_ALIASES.get(key, []):
            raw.append(alias)
            raw.append(f"t3-{alias}")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        item = item.strip()
        if not item:
            continue
        low = item.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append(item)
    # Canonical short form first for stable UI display.
    if short and short in out:
        out.remove(short)
        out.insert(0, short)
    return out


# AGENT_ALIASES maps any accepted token (lowercase) -> canonical provider key (driverKind / providerInstanceId).
AGENT_ALIASES: dict[str, str] = {}


def _register_alias(token: str, key: str) -> None:
    tok = (token or "").strip().lower()
    if token and tok and tok not in AGENT_ALIASES:
        AGENT_ALIASES[tok] = key


for _key, _short in DRIVER_SHORT_NAMES.items():
    for _tok in (_key, _short, f"t3-{_short}", f"t3:{_short}", f"@{_short}", f"@t3-{_short}", f"@t3:{_short}"):
        _register_alias(_tok, _key)
    _register_alias(f"t3-{_key}", _key)
    for _extra in PROVIDER_COMPAT_ALIASES.get(_key.lower(), []):
        for _tok in (_extra, f"t3-{_extra}"):
            _register_alias(_tok, _key)


def _clean_agent_token(agent: str | None) -> str:
    t = str(agent or "").strip().strip("`").strip()
    changed = True
    while changed and t:
        changed = False
        for pfx in ("@t3:", "@t3-", "t3:", "t3-", "@", ":"):
            if t.lower().startswith(pfx):
                t = t[len(pfx):].strip()
                changed = True
                break
    return t


def options_to_dict(options: Any) -> dict[str, Any]:
    """Normalize T3 modelSelection.options — T3 accepts a dict but may echo a list of {id, value}."""
    if isinstance(options, dict):
        return {str(k): v for k, v in options.items() if isinstance(k, str) and k}
    if isinstance(options, list):
        out: dict[str, Any] = {}
        for item in options:
            if isinstance(item, dict) and item.get("id"):
                if "value" in item:
                    out[str(item["id"])] = item.get("value")
                elif "values" in item:
                    out[str(item["id"])] = item.get("values")
        return out
    return {}


def _all_str_values(option: dict[str, Any]) -> bool:
    vals = option.get("values")
    return isinstance(vals, list) and len(vals) > 0 and all(isinstance(v, str) for v in vals)


def find_thinking_option(model: dict[str, Any] | None) -> dict[str, Any] | None:
    """Locate the model-level thinking/effort option (string-valued, never bool toggles)."""
    if not isinstance(model, dict):
        return None
    options = model.get("options") or []
    if not isinstance(options, list):
        return None
    candidates = [o for o in options if isinstance(o, dict)]
    for oid in THINKING_OPTION_IDS:
        for opt in candidates:
            if str(opt.get("id") or "") == oid and _all_str_values(opt):
                return opt
    for oid in THINKING_OPTION_IDS:
        for opt in candidates:
            if str(opt.get("id") or "").lower() == oid.lower() and _all_str_values(opt):
                return opt
    for opt in candidates:
        if _all_str_values(opt):
            return opt
    return None


def default_model_for_provider(provider: dict[str, Any] | None) -> str:
    """Pick the default model id for a provider (Pi prefers deepseek-v4.1-flash)."""
    provider = provider if isinstance(provider, dict) else {}
    models = [m for m in (provider.get("models") or []) if isinstance(m, dict) and m.get("id")]
    ids = [str(m.get("id")) for m in models]
    pid = str(provider.get("providerInstanceId") or provider.get("instanceId") or "")
    short = provider_short_name(provider)
    if (short == "pi" or pid == "pi") and DEFAULT_MODEL_ID in ids:
        return DEFAULT_MODEL_ID
    for m in models:
        if m.get("favorite"):
            return str(m.get("id"))
    for mid in ids:
        if mid != "default":
            return mid
    if ids:
        return ids[0]
    return "default"


def resolve_thinking(model: dict[str, Any] | None, requested: str | None) -> dict[str, Any]:
    """Resolve a requested thinking level against a model's option metadata.

    Returns dict with supported, optionId, supportedValues, default, applied, explicit, notice.
    Never raises: unsupported explicit requests fall back to default (or None) and set a notice.
    """
    opt = find_thinking_option(model)
    req = None if requested is None else str(requested).strip()
    if opt is None:
        notice = None
        if req:
            notice = f"模型不支持思考等级设置，已忽略 '{req}'"
        return {
            "supported": False,
            "optionId": None,
            "supportedValues": [],
            "default": None,
            "applied": None,
            "explicit": False,
            "notice": notice,
        }

    option_id = str(opt.get("id") or "thinking")
    values = [str(v) for v in (opt.get("values") or []) if isinstance(v, str)]
    default = opt.get("default")
    if not isinstance(default, str) or default not in values:
        default = None

    if not req:
        return {
            "supported": True,
            "optionId": option_id,
            "supportedValues": values,
            "default": default,
            "applied": default,
            "explicit": False,
            "notice": None,
        }

    matched: str | None = None
    if req in values:
        matched = req
    else:
        low = req.lower()
        for v in values:
            if v.lower() == low:
                matched = v
                break
        if matched is None:
            syn = THINKING_SYNONYMS.get(low)
            if syn:
                if syn in values:
                    matched = syn
                else:
                    for v in values:
                        if v.lower() == syn.lower():
                            matched = v
                            break
    if matched is not None:
        return {
            "supported": True,
            "optionId": option_id,
            "supportedValues": values,
            "default": default,
            "applied": matched,
            "explicit": True,
            "notice": None,
        }

    allowed = ", ".join(values)
    if default is not None:
        notice = f"模型不支持思考等级 '{req}'（可选: {allowed}），已回退为默认 '{default}'"
    else:
        notice = f"模型不支持思考等级 '{req}'（可选: {allowed}），未设置显式思考等级"
    return {
        "supported": True,
        "optionId": option_id,
        "supportedValues": values,
        "default": default,
        "applied": default,
        "explicit": False,
        "notice": notice,
    }


def _format_model(model: Any) -> dict[str, Any]:
    if not isinstance(model, dict):
        mid = str(model or "")
        return {
            "id": mid,
            "label": mid,
            "options": [],
            "thinkingOptionId": None,
            "supportsThinking": False,
            "thinkingValues": [],
            "thinkingDefault": None,
        }
    out = dict(model)
    mid = str(model.get("id") or "")
    out["id"] = mid
    out["label"] = str(model.get("label") or mid)
    raw_opts = model.get("options") if isinstance(model.get("options"), list) else []
    opts: list[dict[str, Any]] = []
    for o in raw_opts:
        if not isinstance(o, dict):
            continue
        oid = str(o.get("id") or "")
        vals = o.get("values") if isinstance(o.get("values"), list) else []
        dflt = o.get("default")
        has_dflt = dflt is not None and dflt in vals
        normalized = {k: v for k, v in o.items() if k != "default"}
        normalized["id"] = oid
        normalized["values"] = vals
        normalized["label"] = THINKING_LABELS.get(oid, oid)
        normalized["hasExplicitDefault"] = has_dflt
        normalized["isThinking"] = oid in THINKING_OPTION_IDS and _all_str_values(o)
        if has_dflt:
            normalized["default"] = dflt
        opts.append(normalized)
    out["options"] = opts
    think = find_thinking_option({"options": opts})
    if think is not None:
        tvals = [str(v) for v in (think.get("values") or []) if isinstance(v, str)]
        tdef = think.get("default")
        if not isinstance(tdef, str) or tdef not in tvals:
            tdef = None
        out["thinkingOptionId"] = str(think.get("id") or "thinking")
        out["supportsThinking"] = True
        out["thinkingValues"] = tvals
        out["thinkingDefault"] = tdef
    else:
        out["thinkingOptionId"] = None
        out["supportsThinking"] = False
        out["thinkingValues"] = []
        out["thinkingDefault"] = None
    return out


# ---------------------------------------------------------------------------
# Local CLI auto-discovery & T3 settings auto-enable
# ---------------------------------------------------------------------------

DRIVER_CLI_SPECS: dict[str, dict[str, Any]] = {
    "pi": {
        "commands": ["pi"],
        "displayName": "Pi",
        "extraPaths": [
            "~/.local/bin/pi.cmd",
            "~/.local/bin/pi",
            "%LOCALAPPDATA%/hermes/tools/node-*/pi.cmd",
            "%APPDATA%/npm/pi.cmd",
        ],
    },
    "antigravity": {
        "commands": ["agy"],
        "displayName": "Antigravity",
        "extraPaths": [
            "%LOCALAPPDATA%/agy/bin/agy.exe",
            "~/.local/bin/agy.exe",
            "~/.local/bin/agy",
        ],
    },
    "claudeAgent": {
        "commands": ["claude"],
        "displayName": "Claude",
        "extraPaths": [
            "~/.local/bin/claude.exe",
            "~/.local/bin/claude.cmd",
            "~/.local/bin/claude",
            "%APPDATA%/npm/claude.cmd",
        ],
    },
    "codex": {
        "commands": ["codex"],
        "displayName": "Codex",
        "extraPaths": [
            "~/.local/bin/codex.exe",
            "~/.local/bin/codex.cmd",
            "~/.local/bin/codex",
            "%APPDATA%/npm/codex.cmd",
        ],
    },
    "opencode": {
        "commands": ["opencode"],
        "displayName": "OpenCode",
        "extraPaths": [
            "~/.opencode/bin/opencode.exe",
            "~/.opencode/bin/opencode",
            "~/.local/bin/opencode.exe",
            "~/.local/bin/opencode",
            "%APPDATA%/npm/opencode.cmd",
        ],
    },
    "cursor": {
        "commands": ["cursor-agent", "cursor"],
        "displayName": "Cursor",
        "extraPaths": [
            "~/.local/bin/cursor-agent",
            "%LOCALAPPDATA%/Programs/cursor/resources/app/bin/cursor.cmd",
        ],
    },
    "grok": {
        "commands": ["grok"],
        "displayName": "Grok",
        "extraPaths": [
            "~/.local/bin/grok",
            "%APPDATA%/npm/grok.cmd",
        ],
    },
    "kiro": {
        "commands": ["kiro-cli"],
        "displayName": "Kiro",
        "extraPaths": ["~/.local/bin/kiro-cli"],
    },
    "muse": {
        "commands": ["muse"],
        "displayName": "Muse Code",
        "extraPaths": ["~/.local/bin/muse"],
    },
    "fx": {
        "commands": ["fx"],
        "displayName": "fx",
        "extraPaths": ["~/.local/bin/fx"],
    },
}

_CLI_DISCOVERY_LOCK = threading.Lock()
_CLI_DISCOVERY_CACHE: dict[str, Any] | None = None
_CLI_DISCOVERY_CACHE_TS: float = 0.0
_CLI_DISCOVERY_CACHE_SETTINGS_PATH: str = ""
_CLI_DISCOVERY_CACHE_AUTO_ENABLED: bool = False


def t3_settings_file() -> Path:
    """Resolve the local T3 Code settings.json path (respecting env overrides)."""
    override = os.environ.get("T3AGENTS_SETTINGS_FILE")
    if override and override.strip():
        return Path(os.path.expanduser(override.strip()))
    t3_home = os.environ.get("T3CODE_HOME")
    if t3_home and t3_home.strip():
        return Path(os.path.expanduser(t3_home.strip())) / "userdata" / "settings.json"
    return Path.home() / ".t3" / "userdata" / "settings.json"


def _combined_search_path() -> str:
    """Merge the live PATH with Windows registry PATH so newly installed CLIs are seen without reboot."""
    parts: list[str] = []
    current = os.environ.get("PATH", "")
    if current:
        parts.append(current)
    if os.name == "nt":
        try:
            import winreg

            reg_targets = (
                (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                (winreg.HKEY_CURRENT_USER, "Environment"),
            )
            for root, subkey in reg_targets:
                try:
                    with winreg.OpenKey(root, subkey) as key:
                        value, _ = winreg.QueryValueEx(key, "Path")
                    if isinstance(value, str) and value.strip():
                        parts.append(os.path.expandvars(value))
                except OSError:
                    continue
        except Exception:
            pass
    return os.pathsep.join(parts)


def _expand_cli_pattern(raw: str) -> str:
    return os.path.expandvars(os.path.expanduser(str(raw or "")))


def scan_installed_clis() -> dict[str, dict[str, Any]]:
    """Pure filesystem / shutil.which scan of known local agent CLIs (never spawns processes)."""
    search_path = _combined_search_path()
    results: dict[str, dict[str, Any]] = {}
    for driver, spec in DRIVER_CLI_SPECS.items():
        commands = [str(c) for c in (spec.get("commands") or []) if c]
        binary_path: str | None = None
        command_name: str | None = None
        for cmd in commands:
            try:
                found = shutil.which(cmd, path=search_path)
            except Exception:
                found = None
            if found and os.path.isfile(found):
                binary_path = found
                command_name = cmd
                break
        if binary_path is None:
            for pattern in spec.get("extraPaths") or []:
                expanded = _expand_cli_pattern(pattern)
                if not expanded:
                    continue
                if "*" in expanded or "?" in expanded:
                    matches = glob.glob(expanded.replace("\\", "/"))
                else:
                    matches = [expanded]
                candidate = next((m for m in sorted(matches) if m and os.path.isfile(m)), None)
                if candidate:
                    binary_path = candidate
                    command_name = commands[0] if commands else None
                    break
        results[driver] = {
            "driver": driver,
            "displayName": spec.get("displayName") or driver,
            "installed": bool(binary_path),
            "binaryPath": os.path.normpath(binary_path) if binary_path else None,
            "command": command_name if binary_path else None,
        }
    return results


def _sync_t3_settings(
    settings_path: Path,
    installed_drivers: list[str],
    detected: dict[str, dict[str, Any]],
) -> tuple[list[str], bool]:
    """Add newly detected CLIs to T3 settings.json providerInstances without clobbering user choices."""
    if not settings_path.exists():
        return [], False
    try:
        raw = settings_path.read_text(encoding="utf-8")
    except OSError:
        return [], False
    if not raw.strip():
        return [], False
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError, TypeError):
        return [], False
    if not isinstance(data, dict):
        return [], False
    instances = data.get("providerInstances")
    if instances is None:
        instances = {}
    elif not isinstance(instances, dict):
        return [], False

    newly_enabled: list[str] = []
    for driver in installed_drivers:
        spec = DRIVER_CLI_SPECS.get(driver)
        if spec is None:
            continue
        info = detected.get(driver) or {}
        if not info.get("installed"):
            continue
        exists = any(
            str(key) == driver and isinstance(val, dict) and val.get("driver") == driver
            for key, val in instances.items()
        )
        if exists:
            # Respect manual user configuration — especially enabled=false.
            continue
        instances[driver] = {
            "driver": driver,
            "displayName": spec.get("displayName") or driver,
            "enabled": True,
        }
        newly_enabled.append(driver)

    if not newly_enabled:
        return [], False

    data["providerInstances"] = instances
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    try:
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = settings_path.with_name(settings_path.name + ".t3agents.tmp")
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, settings_path)
    except OSError:
        try:
            settings_path.write_text(payload, encoding="utf-8")
        except OSError:
            return [], False
    return newly_enabled, True


def discover_and_sync_local_clis(
    auto_enable: bool = True,
    force: bool = False,
    cache_ttl_s: float = 60.0,
) -> dict[str, Any]:
    """Scan local CLIs and (optionally) auto-enable installed ones in T3 Code settings.json."""
    global _CLI_DISCOVERY_CACHE, _CLI_DISCOVERY_CACHE_TS
    global _CLI_DISCOVERY_CACHE_SETTINGS_PATH, _CLI_DISCOVERY_CACHE_AUTO_ENABLED

    settings_path = t3_settings_file()
    settings_path_str = str(settings_path)

    with _CLI_DISCOVERY_LOCK:
        cache_fresh = (
            not force
            and _CLI_DISCOVERY_CACHE is not None
            and cache_ttl_s > 0
            and (time.time() - _CLI_DISCOVERY_CACHE_TS) < cache_ttl_s
            and _CLI_DISCOVERY_CACHE_SETTINGS_PATH == settings_path_str
            and (not auto_enable or _CLI_DISCOVERY_CACHE_AUTO_ENABLED)
        )
        if cache_fresh:
            cached = copy.deepcopy(_CLI_DISCOVERY_CACHE or {})
            cached["newlyEnabled"] = []
            cached["settingsUpdated"] = False
            return cached

        detected = scan_installed_clis()
        installed_drivers = [driver for driver, info in detected.items() if info.get("installed")]
        newly_enabled: list[str] = []
        settings_updated = False
        if auto_enable:
            try:
                newly_enabled, settings_updated = _sync_t3_settings(settings_path, installed_drivers, detected)
            except Exception:
                newly_enabled, settings_updated = [], False

        result: dict[str, Any] = {
            "detected": detected,
            "newlyEnabled": newly_enabled,
            "settingsUpdated": settings_updated,
            "settingsPath": settings_path_str,
            "installedDrivers": installed_drivers,
        }
        _CLI_DISCOVERY_CACHE = copy.deepcopy(result)
        _CLI_DISCOVERY_CACHE_TS = time.time()
        _CLI_DISCOVERY_CACHE_SETTINGS_PATH = settings_path_str
        _CLI_DISCOVERY_CACHE_AUTO_ENABLED = bool(auto_enable)
        return result


def classify_provider_status(
    constraints: list[Any],
    model_count: int,
    ready: bool,
    installed: bool,
) -> tuple[str, str, str | None]:
    """Map provider capabilities + local CLI detection to a user-facing status."""
    if ready:
        return "ready", "已就绪", None
    if len(constraints) == 0 and model_count == 0 and installed:
        return (
            "needs_auth",
            "已安装 · 待登录",
            f"已检测到本机 CLI 并自动启用，请打开 {WEB_BASE_URL}/settings/providers 点击 Sign in 完成登录后加载模型。",
        )
    low = " | ".join(str(c).lower() for c in constraints)
    if "disabled" in low:
        if installed:
            return (
                "disabled_installed",
                "已安装 · 已禁用",
                f"本机已检测到 CLI，但在 T3 Code 中被禁用；请打开 {WEB_BASE_URL}/settings/providers 启用。",
            )
        return "not_installed", "未安装", None
    if "not installed" in low or "not found" in low:
        return "not_installed", "未安装", None
    if any(k in low for k in ("sign in", "auth", "login", "token", "credential")):
        return "needs_auth", "待登录", f"请打开 {WEB_BASE_URL}/settings/providers 完成登录认证。"
    return "unavailable", "未就绪", None


def format_providers(
    capabilities: dict[str, Any],
    detected_clis: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Return normalized providers list with ready providers sorted first."""
    raw_providers = capabilities.get("providers") or []
    out: list[dict[str, Any]] = []
    for p in raw_providers:
        if not isinstance(p, dict):
            continue
        constraints = p.get("constraints") or []
        raw_models = p.get("models") or []
        models = [_format_model(m) for m in raw_models] if isinstance(raw_models, list) else []
        ready = (len(constraints) == 0) and (len(models) > 0)
        pid = p.get("providerInstanceId") or ""
        driver = str(p.get("driverKind") or "")
        short = provider_short_name(p)
        think_opt_id = next((m.get("thinkingOptionId") for m in models if m.get("supportsThinking")), None)
        supports_thinking = any(bool(m.get("supportsThinking")) for m in models)

        det: dict[str, Any] | None = None
        if isinstance(detected_clis, dict):
            for key in (driver, str(pid)):
                candidate = detected_clis.get(key) if key else None
                if isinstance(candidate, dict):
                    det = candidate
                    break
        detected_installed = bool(det.get("installed")) if det else False
        binary_path = det.get("binaryPath") if det else None
        installed = bool(detected_installed or ready)
        status_code, status_label, setup_hint = classify_provider_status(
            constraints if isinstance(constraints, list) else [],
            len(models),
            ready,
            installed,
        )

        out.append({
            "providerInstanceId": pid,
            "instanceId": pid,
            "driverKind": p.get("driverKind") or "",
            "displayName": p.get("displayName") or pid or "",
            "ready": ready,
            "constraints": constraints,
            "models": models,
            "omittedModels": int(p.get("omittedModels") or 0),
            "runtimeModes": p.get("runtimeModes") or [],
            "canRunChildTask": bool(p.get("canRunChildTask")),
            "canRunCrossProviderChildTask": bool(p.get("canRunCrossProviderChildTask")),
            "shortName": short,
            "dispatchToken": f"t3-{short}" if short else "",
            "aliases": provider_aliases(p),
            "defaultModel": default_model_for_provider({"providerInstanceId": pid, "models": models}),
            "thinkingOptionId": think_opt_id,
            "supportsThinking": supports_thinking,
            "installed": installed,
            "binaryPath": binary_path,
            "statusCode": status_code,
            "statusLabel": status_label,
            "setupHint": setup_hint,
        })
    out.sort(key=lambda item: (0 if item["ready"] else 1, 0 if item["providerInstanceId"] == DEFAULT_PROVIDER_ID else 1, item["displayName"]))
    return out


def agent_summary(provider: dict[str, Any]) -> dict[str, Any]:
    """Compact descriptor for a ready provider (used by readyAgents/availableAgents)."""
    short = provider.get("shortName") or provider_short_name(provider)
    pid = provider.get("providerInstanceId") or provider.get("instanceId") or ""
    return {
        "providerInstanceId": pid,
        "instanceId": provider.get("instanceId") or pid,
        "driverKind": provider.get("driverKind") or "",
        "displayName": provider.get("displayName") or pid,
        "shortName": short,
        "dispatchToken": f"t3-{short}" if short else "",
        "aliases": provider.get("aliases") or provider_aliases(provider),
        "defaultModel": provider.get("defaultModel") or default_model_for_provider(provider),
    }


def installed_agent_summary(provider: dict[str, Any]) -> dict[str, Any]:
    """Descriptor for an installed/usable provider (ready or awaiting T3 login)."""
    return {
        **agent_summary(provider),
        "ready": bool(provider.get("ready")),
        "installed": bool(provider.get("installed")),
        "statusCode": provider.get("statusCode"),
        "statusLabel": provider.get("statusLabel"),
        "setupHint": provider.get("setupHint"),
        "binaryPath": provider.get("binaryPath"),
    }


def _provider_matches(provider: dict[str, Any], token: str) -> bool:
    low = token.lower()
    fields = [
        provider.get("providerInstanceId"),
        provider.get("instanceId"),
        provider.get("driverKind"),
        provider.get("shortName"),
        provider.get("displayName"),
    ]
    for f in fields:
        if f and str(f).strip().lower() == low:
            return True
    aliases = provider.get("aliases") or provider_aliases(provider)
    for a in aliases:
        if str(a).strip().lower() == low:
            return True
    canonical = AGENT_ALIASES.get(low)
    if canonical:
        for f in (provider.get("providerInstanceId"), provider.get("driverKind")):
            if f and str(f).lower() == canonical.lower():
                return True
    return False


def resolve_agent_provider(providers: list[dict[str, Any]], agent: str | None) -> dict[str, Any] | None:
    """Resolve an agent token to a ready provider. Never silently falls back to another agent."""
    token = _clean_agent_token(agent)
    if not token:
        return None
    ready = [p for p in providers if p.get("ready")]
    matched_ready = next((p for p in ready if _provider_matches(p, token)), None)
    if matched_ready is not None:
        return matched_ready

    available = [agent_summary(p) for p in ready]
    available_text = ", ".join(f"{a['shortName']}({a['dispatchToken']})" for a in available) or "无"
    # Find the provider in the full list to explain why it's not ready.
    any_provider = next((p for p in providers if _provider_matches(p, token)), None)
    if any_provider is not None:
        constraints = any_provider.get("constraints") or []
        if any_provider.get("statusCode") == "needs_auth":
            display = any_provider.get("displayName") or any_provider.get("providerInstanceId") or token
            raise T3LocalError(
                400,
                f"Agent '{display}' 已安装并启用，但尚未在 T3 Code 中完成登录（暂无可用模型）。"
                f"请打开 {WEB_BASE_URL}/settings/providers 点击 Sign in 登录后重试。",
                extra={
                    "availableAgents": available,
                    "constraints": constraints,
                    "requestedAgent": token,
                    "providerInstanceId": any_provider.get("providerInstanceId") or "",
                    "statusCode": "needs_auth",
                    "setupHint": any_provider.get("setupHint")
                    or f"请打开 {WEB_BASE_URL}/settings/providers 点击 Sign in 完成登录。",
                },
            )
        reason = "; ".join(str(c) for c in constraints) if constraints else "无可用模型"
        raise T3LocalError(
            400,
            f"指定的本地 Agent '{token}' 未就绪（{reason}）。当前已就绪: {available_text}",
            extra={
                "availableAgents": available,
                "constraints": constraints,
                "requestedAgent": token,
                "providerInstanceId": any_provider.get("providerInstanceId") or "",
                "statusCode": any_provider.get("statusCode") or "",
            },
        )
    raise T3LocalError(
        400,
        f"未找到本地 Agent '{token}'（未安装或名称无效）。当前已就绪: {available_text}",
        extra={
            "availableAgents": available,
            "requestedAgent": token,
        },
    )


def _norm_model_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def match_model(models: list[dict[str, Any]], requested: str | None) -> dict[str, Any] | None:
    """Match a requested model string against a provider's model list (exact then unique fuzzy)."""
    req = (requested or "").strip()
    if not req or not models:
        return None
    # 1. Exact ID match
    for m in models:
        if str(m.get("id") or "") == req:
            return m
    # 2. Case-insensitive ID or label match
    req_low = req.lower()
    for m in models:
        mid = str(m.get("id") or "").lower()
        lbl = str(m.get("label") or "").lower()
        if mid == req_low or (lbl and lbl == req_low):
            return m
    # 3. Normalized alphanumeric match (e.g. "gemini4hydrogen" / "Gemini 4 Hydrogen")
    req_norm = _norm_model_key(req)
    if req_norm:
        for m in models:
            if _norm_model_key(str(m.get("id") or "")) == req_norm or _norm_model_key(str(m.get("label") or "")) == req_norm:
                return m
    # 4. Unique substring / suffix match against id or label
    sub_hits = [
        m
        for m in models
        if req_low in str(m.get("id") or "").lower()
        or (m.get("label") and req_low in str(m.get("label")).lower())
    ]
    if len(sub_hits) == 1:
        return sub_hits[0]
    # 5. Unique all-token match (e.g. "gemini hydrogen" -> "gemini-4-hydrogen")
    tokens = [t for t in re.split(r"[^a-z0-9]+", req_low) if t]
    if tokens:
        tok_hits = []
        for m in models:
            hay = f"{m.get('id') or ''} {m.get('label') or ''}".lower()
            hay_tokens = set(t for t in re.split(r"[^a-z0-9]+", hay) if t)
            if all(t in hay_tokens or t in hay for t in tokens):
                tok_hits.append(m)
        if len(tok_hits) == 1:
            return tok_hits[0]
    return None


def resolve_dispatch_selection(
    providers: list[dict[str, Any]],
    agent: str | None = None,
    model: str | None = None,
    thinking_level: str | None = None,
    runtime_mode: str | None = None,
) -> dict[str, Any]:
    """Resolve (modelSelection, runtimeMode, metadata, notices) for a new dispatch."""
    ready = [p for p in providers if p.get("ready")]
    notices: list[dict[str, Any]] = []

    if _clean_agent_token(agent):
        chosen = resolve_agent_provider(providers, agent)
        assert chosen is not None
    else:
        if not ready:
            raise T3LocalError(503, "本地 T3 当前没有可用的 Provider（请检查 Pi 或其他 CLI 配置）")
        chosen = next((p for p in ready if p.get("providerInstanceId") == DEFAULT_PROVIDER_ID or p.get("shortName") == "pi"), None)
        if chosen is None:
            chosen = ready[0]

    pid = chosen.get("providerInstanceId") or chosen.get("instanceId") or ""
    short = chosen.get("shortName") or provider_short_name(chosen)
    display = chosen.get("displayName") or pid
    models = [m for m in (chosen.get("models") or []) if isinstance(m, dict) and m.get("id")]
    model_ids = [str(m.get("id")) for m in models]
    omitted = int(chosen.get("omittedModels") or 0)
    default_model = default_model_for_provider(chosen)

    requested_model = (str(model).strip() if model is not None else "") or None
    chosen_model: str
    model_obj: dict[str, Any] | None = None
    if requested_model:
        matched_obj = match_model(models, requested_model)
        if matched_obj is not None:
            chosen_model = str(matched_obj.get("id"))
            model_obj = matched_obj
        elif omitted > 0:
            chosen_model = requested_model
            notices.append({
                "code": "model_not_in_shortlist",
                "field": "model",
                "requested": requested_model,
                "applied": requested_model,
                "message": f"模型 '{requested_model}' 不在 {display} 的短名单中，已尝试透传（由 T3 校验）",
            })
        else:
            chosen_model = default_model
            model_obj = next((m for m in models if str(m.get("id")) == chosen_model), None)
            notices.append({
                "code": "model_fallback",
                "field": "model",
                "requested": requested_model,
                "applied": chosen_model,
                "message": f"{display} 不支持模型 '{requested_model}'，已回退为默认模型 '{chosen_model}'",
            })
    else:
        chosen_model = default_model
        model_obj = next((m for m in models if str(m.get("id")) == chosen_model), None)

    thinking = resolve_thinking(model_obj, thinking_level)
    if thinking.get("notice"):
        notices.append({
            "code": "thinking_fallback" if thinking.get("supported") else "thinking_unsupported",
            "field": "thinkingLevel",
            "requested": thinking_level,
            "applied": thinking.get("applied"),
            "message": thinking["notice"],
        })

    model_selection: dict[str, Any] = {"instanceId": pid, "model": chosen_model}
    if thinking.get("applied") is not None and thinking.get("optionId") and (thinking.get("explicit") or thinking.get("default") is not None):
        model_selection["options"] = {thinking["optionId"]: thinking["applied"]}

    supported_modes = [str(m) for m in (chosen.get("runtimeModes") or [])]
    default_mode = DEFAULT_RUNTIME_MODE if (not supported_modes or DEFAULT_RUNTIME_MODE in supported_modes) else supported_modes[0]
    requested_mode = (str(runtime_mode).strip() if runtime_mode is not None else "") or None
    if requested_mode:
        if not supported_modes or requested_mode in supported_modes:
            chosen_mode = requested_mode
        else:
            chosen_mode = default_mode
            notices.append({
                "code": "runtime_mode_fallback",
                "field": "runtimeMode",
                "requested": requested_mode,
                "applied": chosen_mode,
                "message": f"{display} 不支持运行模式 '{requested_mode}'（可选: {', '.join(supported_modes)}），已回退为 '{chosen_mode}'",
            })
    else:
        chosen_mode = default_mode

    return {
        "modelSelection": model_selection,
        "runtimeMode": chosen_mode,
        "providerInstanceId": pid,
        "shortName": short,
        "displayName": display,
        "model": chosen_model,
        "thinkingOptionId": thinking.get("optionId"),
        "thinkingLevel": thinking.get("applied"),
        "thinkingSupported": bool(thinking.get("supported")),
        "thinkingValues": thinking.get("supportedValues") or [],
        "thinkingDefault": thinking.get("default"),
        "thinkingExplicit": bool(thinking.get("explicit")),
        "fallbackNotices": notices,
    }


def describe_thread_config(cfg: dict[str, Any], providers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Build normalized config fields from a t3_thread_configure() readback payload."""
    ms = cfg.get("modelSelection") if isinstance(cfg.get("modelSelection"), dict) else {}
    pid = str(ms.get("instanceId") or "")
    model_id = str(ms.get("model") or "")
    opts = options_to_dict(ms.get("options"))

    model_obj: dict[str, Any] | None = None
    short = provider_short_name(pid) if pid else ""
    if providers:
        for p in providers:
            if str(p.get("providerInstanceId") or p.get("instanceId") or "") == pid:
                short = p.get("shortName") or provider_short_name(p)
                for m in p.get("models") or []:
                    if isinstance(m, dict) and str(m.get("id") or "") == model_id:
                        model_obj = m
                        break
                break

    think = resolve_thinking(model_obj, None)
    option_id = think.get("optionId")
    values = think.get("supportedValues") or []
    default = think.get("default")
    explicit = False
    level = default
    if option_id and option_id in opts and isinstance(opts.get(option_id), str):
        level = opts[option_id]
        explicit = True
    elif not option_id:
        for oid in THINKING_OPTION_IDS:
            if oid in opts and isinstance(opts.get(oid), str):
                option_id = oid
                level = opts[oid]
                explicit = True
                break

    return {
        "modelSelection": dict(ms),
        "providerInstanceId": pid,
        "shortName": short,
        "model": model_id,
        "thinkingOptionId": option_id,
        "thinkingLevel": level,
        "thinkingLevelExplicit": explicit,
        "thinkingSupported": bool(think.get("supported")),
        "thinkingValues": values,
        "thinkingDefault": default,
        "runtimeMode": cfg.get("runtimeMode") or "",
        "interactionMode": cfg.get("interactionMode") or "",
    }


_UNSET = object()


def build_thread_configure_selection(
    current_cfg: dict[str, Any],
    providers: list[dict[str, Any]],
    *,
    agent: str | None = None,
    model: str | None = None,
    thinking_level: Any = _UNSET,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate a manual thread re-configure and return the merged modelSelection.

    Strict validation for explicit thinking/model: raises T3LocalError(400) with structured
    extra fields (never silent fallback).
    """
    cur_ms = current_cfg.get("modelSelection") if isinstance(current_cfg.get("modelSelection"), dict) else {}
    cur_pid = str(cur_ms.get("instanceId") or "")
    cur_model = str(cur_ms.get("model") or "")
    merged_options: dict[str, Any] = options_to_dict(cur_ms.get("options"))

    if _clean_agent_token(agent):
        provider = resolve_agent_provider(providers, agent)
        assert provider is not None
    else:
        provider = next(
            (p for p in providers if str(p.get("providerInstanceId") or p.get("instanceId") or "") == cur_pid),
            None,
        )
        if provider is None:
            available = [agent_summary(p) for p in providers if p.get("ready")]
            raise T3LocalError(
                400,
                f"当前线程 Provider '{cur_pid}' 不可用，请先通过 agent 指定已就绪的 Agent",
                extra={"availableAgents": available, "requestedAgent": cur_pid},
            )
        if not provider.get("ready"):
            constraints = provider.get("constraints") or []
            available = [agent_summary(p) for p in providers if p.get("ready")]
            reason = "; ".join(str(c) for c in constraints) if constraints else "无可用模型"
            raise T3LocalError(
                400,
                f"Provider '{cur_pid}' 未就绪（{reason}）",
                extra={"availableAgents": available, "constraints": constraints, "providerInstanceId": cur_pid},
            )

    pid = provider.get("providerInstanceId") or provider.get("instanceId") or ""
    short = provider.get("shortName") or provider_short_name(provider)
    models = [m for m in (provider.get("models") or []) if isinstance(m, dict) and m.get("id")]
    model_ids = [str(m.get("id")) for m in models]
    omitted = int(provider.get("omittedModels") or 0)

    requested_model = (str(model).strip() if model is not None else "") or None
    if requested_model:
        matched_obj = match_model(models, requested_model)
        if matched_obj is not None:
            target_model = str(matched_obj.get("id"))
        elif omitted > 0:
            target_model = requested_model
        else:
            raise T3LocalError(
                400,
                f"Provider '{pid}' 不支持模型 '{requested_model}'（可选: {', '.join(model_ids) or '无'}）",
                extra={"supportedValues": model_ids, "supportedModels": model_ids, "providerInstanceId": pid},
            )
    else:
        target_model = cur_model or default_model_for_provider(provider)

    model_obj = next((m for m in models if str(m.get("id")) == target_model), None)

    if isinstance(options, dict):
        for k, v in options.items():
            if isinstance(k, str) and k:
                merged_options[k] = v

    if thinking_level is not _UNSET:
        if thinking_level is None or (isinstance(thinking_level, str) and not thinking_level.strip()):
            for oid in THINKING_OPTION_IDS:
                merged_options.pop(oid, None)
        else:
            req = str(thinking_level).strip()
            opt = find_thinking_option(model_obj)
            if opt is None:
                text_values = ", ".join(model_ids) or "无"
                raise T3LocalError(
                    400,
                    f"模型 '{target_model}' 不支持思考等级设置（当前 Provider '{pid}' 可选模型: {text_values}）",
                    extra={"supportedValues": [], "thinkingOptionId": None, "providerInstanceId": pid, "model": target_model},
                )
            option_id = str(opt.get("id") or "thinking")
            values = [str(v) for v in (opt.get("values") or []) if isinstance(v, str)]
            matched: str | None = None
            if req in values:
                matched = req
            else:
                low = req.lower()
                for v in values:
                    if v.lower() == low:
                        matched = v
                        break
                if matched is None:
                    syn = THINKING_SYNONYMS.get(low)
                    if syn:
                        if syn in values:
                            matched = syn
                        else:
                            for v in values:
                                if v.lower() == syn.lower():
                                    matched = v
                                    break
            if matched is None:
                raise T3LocalError(
                    400,
                    f"模型 '{target_model}' 不支持思考等级 '{req}'（可选: {', '.join(values)}）",
                    extra={
                        "supportedValues": values,
                        "thinkingOptionId": option_id,
                        "providerInstanceId": pid,
                        "model": target_model,
                    },
                )
            merged_options[option_id] = matched

    model_selection: dict[str, Any] = {"instanceId": pid, "model": target_model}
    if merged_options:
        model_selection["options"] = merged_options
    return {
        "modelSelection": model_selection,
        "providerInstanceId": pid,
        "shortName": short,
        "model": target_model,
    }


def select_provider_and_model(
    capabilities: dict[str, Any],
    provider_id: str | None = None,
    model: str | None = None,
    runtime_mode: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Legacy helper: choose (modelSelection, runtimeMode) with Pi + deepseek-v4.1-flash preferred."""
    providers = format_providers(capabilities)
    selection = resolve_dispatch_selection(providers, agent=provider_id, model=model, runtime_mode=runtime_mode)
    return selection["modelSelection"], selection["runtimeMode"]


# ---------------------------------------------------------------------------
# Persistent Registry (Projects, Threads, Aliases, Bindings, TTL)
# ---------------------------------------------------------------------------

_ALIAS_STOPWORDS = frozenset({
    "a", "an", "the", "to", "for", "of", "in", "on", "at", "by", "with", "from", "and", "or",
    "is", "are", "be", "do", "does", "please", "help", "me", "my", "this", "that", "it", "just",
    "reply", "return", "use", "using", "via", "run", "task", "subagent", "agent", "local", "thread",
    "t3", "t3agents", "hermes", "agy", "antigravity", "pi", "cc", "claude", "codex", "opencode",
    "gemini", "hydrogen", "neon", "carbon", "opus", "sonnet", "deepseek", "flash", "magpie",
    "low", "medium", "high", "xhigh", "off", "default", "model", "thinking", "mcp",
})

_ZH_ALIAS_TERMS: tuple[tuple[str, str], ...] = (
    ("通信测试", "comm-test"),
    ("连通性", "ping-test"),
    ("通信", "comm"),
    ("单元测试", "unit-test"),
    ("单测", "unit-test"),
    ("测试", "test"),
    ("登录", "login"),
    ("认证", "auth"),
    ("鉴权", "auth"),
    ("授权", "auth"),
    ("配对", "pair"),
    ("图标", "icon"),
    ("界面", "ui"),
    ("样式", "style"),
    ("布局", "layout"),
    ("主题", "theme"),
    ("抽屉", "drawer"),
    ("重构", "refactor"),
    ("优化", "opt"),
    ("性能", "perf"),
    ("修复", "fix"),
    ("排查", "debug"),
    ("调试", "debug"),
    ("报错", "err"),
    ("错误", "err"),
    ("检查", "check"),
    ("审查", "review"),
    ("评审", "review"),
    ("验证", "verify"),
    ("巡检", "audit"),
    ("清理", "clean"),
    ("同步", "sync"),
    ("升级", "upgrade"),
    ("安装", "install"),
    ("部署", "deploy"),
    ("构建", "build"),
    ("编译", "build"),
    ("脚本", "script"),
    ("文档", "docs"),
    ("翻译", "i18n"),
    ("总结", "summary"),
    ("分析", "analyze"),
    ("调研", "research"),
    ("检索", "search"),
    ("搜索", "search"),
    ("配置", "config"),
    ("数据库", "db"),
    ("接口", "api"),
    ("网络", "net"),
    ("代理", "proxy"),
    ("安全", "sec"),
    ("日志", "log"),
    ("设计", "design"),
    ("规划", "plan"),
    ("命名", "naming"),
    ("插件", "plugin"),
)


def _sanitize_alias_prefix(provider_id: str | None) -> str:
    short = provider_short_name(provider_id)
    if short:
        return short
    raw = (provider_id or "agent").strip().lower()
    if raw == "claudeagent":
        return "cc"
    cleaned = re.sub(r"[^a-z0-9]+", "-", raw).strip("-")
    return cleaned or "agent"


def _sanitize_alias_slug(raw: str | None, max_len: int = 16) -> str:
    s = _strip_alias_prefix(raw or "")
    if not s:
        return ""
    cleaned = re.sub(r"[^a-z0-9-]+", "-", s.lower())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-")
    if len(cleaned) > max_len:
        parts = cleaned.split("-")
        acc: list[str] = []
        for p in parts:
            cand = "-".join([*acc, p])
            if len(cand) <= max_len:
                acc.append(p)
            else:
                break
        cleaned = "-".join(acc) if acc else cleaned[:max_len].rstrip("-")
    return cleaned


def suggest_task_alias(title: str | None = None, message: str | None = None, provider_id: str | None = None) -> str:
    """Derive a short, task-descriptive ASCII kebab-case alias (<=16 chars) from title/message."""
    sources = [s.strip() for s in (title, message) if isinstance(s, str) and s.strip()]
    for text in sources:
        if text.startswith("mcp:") or text.startswith("thread:"):
            continue
        # 1. Extract meaningful Chinese task concepts first (ordered by appearance)
        zh_hits: list[tuple[int, str]] = []
        used_spans: list[tuple[int, int]] = []
        for zh, slug in _ZH_ALIAS_TERMS:
            idx = text.find(zh)
            if idx < 0:
                continue
            span = (idx, idx + len(zh))
            if any(not (span[1] <= a or span[0] >= b) for a, b in used_spans):
                continue
            used_spans.append(span)
            zh_hits.append((idx, slug))
        zh_hits.sort(key=lambda x: x[0])

        # 2. Extract meaningful ASCII tokens (skipping stopwords/model/provider names)
        en_hits: list[tuple[int, str]] = []
        for m in re.finditer(r"[A-Za-z][A-Za-z0-9_]{1,15}", text):
            tok = m.group(0).lower().replace("_", "-")
            if tok in _ALIAS_STOPWORDS or len(tok) < 2:
                continue
            if re.fullmatch(r"v?\d+", tok):
                continue
            en_hits.append((m.start(), tok))

        combined = sorted(zh_hits + en_hits, key=lambda x: x[0])
        tokens: list[str] = []
        seen: set[str] = set()
        for _pos, slug in combined:
            for part in slug.split("-"):
                if not part or part in seen:
                    continue
                seen.add(part)
                tokens.append(part)
                if len(tokens) >= 3:
                    break
            if len(tokens) >= 3:
                break
        if tokens:
            slug = _sanitize_alias_slug("-".join(tokens), max_len=16)
            if slug and len(slug) >= 2:
                return slug
    return ""


def _strip_alias_prefix(target: str) -> str:
    """Strip wrappers Hermes Desktop chat chips may add: backticks and repeated @t3:/t3:/@ prefixes."""
    t = str(target or "").strip()
    changed = True
    while changed and t:
        changed = False
        stripped = t.strip().strip("`").strip()
        if stripped != t:
            t = stripped
            changed = True
        low = t.lower()
        for pfx in ("@t3:", "t3:", "@"):
            if low.startswith(pfx):
                t = t[len(pfx):].strip()
                changed = True
                break
    return t.strip().strip("`").strip()


class RegistryStore:
    """Thread-safe, atomic JSON registry at $HERMES_HOME/plugin-data/t3agents/registry.json."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or REGISTRY_FILE
        self._lock = threading.RLock()

    def _load_unlocked(self) -> dict[str, Any]:
        if not self._path.exists():
            return {"version": 1, "settings": {"ttlDays": DEFAULT_TTL_DAYS}, "threads": {}}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("invalid registry root")
        except Exception:
            return {"version": 1, "settings": {"ttlDays": DEFAULT_TTL_DAYS}, "threads": {}}
        data.setdefault("version", 1)
        settings = data.setdefault("settings", {})
        if not isinstance(settings, dict):
            data["settings"] = {"ttlDays": DEFAULT_TTL_DAYS}
        data["settings"].setdefault("ttlDays", DEFAULT_TTL_DAYS)
        if not isinstance(data.get("threads"), dict):
            data["threads"] = {}
        return data

    def _save_unlocked(self, data: dict[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._path)

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            data = self._load_unlocked()
            return dict(data["settings"])

    def update_settings(self, ttl_days: int) -> dict[str, Any]:
        with self._lock:
            data = self._load_unlocked()
            data["settings"]["ttlDays"] = int(ttl_days)
            self._save_unlocked(data)
            return dict(data["settings"])

    def _generate_unique_alias(
        self,
        provider_id: str | None,
        existing_aliases: set[str],
        preferred: str | None = None,
        *,
        title: str | None = None,
        message: str | None = None,
    ) -> str:
        if preferred:
            cand = _strip_alias_prefix(preferred)
            if cand and cand.lower() not in existing_aliases:
                return cand
            slug_pref = _sanitize_alias_slug(preferred, max_len=16)
            if slug_pref:
                idx = 2
                while f"{slug_pref}-{idx}" in existing_aliases:
                    idx += 1
                return f"{slug_pref}-{idx}"

        task_slug = suggest_task_alias(title=title, message=message, provider_id=provider_id)
        if task_slug:
            if task_slug.lower() not in existing_aliases:
                return task_slug
            idx = 2
            while f"{task_slug}-{idx}" in existing_aliases:
                idx += 1
            return f"{task_slug}-{idx}"

        prefix = _sanitize_alias_prefix(provider_id)
        idx = 1
        while f"{prefix}-{idx}" in existing_aliases:
            idx += 1
        return f"{prefix}-{idx}"

    def sync_from_t3(self, projects: list[dict[str, Any]], threads: list[dict[str, Any]]) -> dict[str, Any]:
        proj_map: dict[str, dict[str, Any]] = {}
        for p in projects:
            if isinstance(p, dict):
                pid_key = p.get("projectId") or p.get("id")
                if pid_key:
                    proj_map[pid_key] = p
        with self._lock:
            data = self._load_unlocked()
            reg_threads: dict[str, dict[str, Any]] = data["threads"]
            existing_aliases = {
                str(e.get("alias", "")).lower()
                for e in reg_threads.values()
                if e.get("alias")
            }
            default_ttl = int(data["settings"].get("ttlDays", DEFAULT_TTL_DAYS))
            changed = False

            for t in threads:
                if not isinstance(t, dict) or not t.get("threadId"):
                    continue
                tid = t["threadId"]
                pid = t.get("projectId") or ""
                proj = proj_map.get(pid) or {}
                pname = proj.get("title") or t.get("projectTitle") or ("Scratch" if not pid else pid)
                wroot = proj.get("workspaceRoot") or t.get("workspaceRoot") or ""

                ms = t.get("modelSelection") if isinstance(t.get("modelSelection"), dict) else {}
                prov_id = ms.get("instanceId") or t.get("providerInstanceId") or ""
                model_id = ms.get("model") or t.get("model") or ""
                title = t.get("title") or tid
                archived = bool(t.get("archived") or t.get("archivedAt"))
                created_at = t.get("createdAt") or _now_iso()
                updated_at = t.get("updatedAt") or t.get("lastActiveAt") or created_at
                status = str(t.get("status") or "idle")
                parent_tid = t.get("parentThreadId") or t.get("parent") or None
                waiting_for_input = bool(t.get("waitingForInput"))
                try:
                    run_count = int(t.get("runCount") or 0)
                except (TypeError, ValueError):
                    run_count = 0
                link = t.get("link") or thread_web_url(tid)
                extra_src = {
                    "runtimeMode": t.get("runtimeMode"),
                    "interactionMode": t.get("interactionMode"),
                    "modelOptions": options_to_dict(ms.get("options")) if "options" in ms else (t.get("modelOptions") if isinstance(t.get("modelOptions"), dict) else None),
                    "thinkingOptionId": t.get("thinkingOptionId"),
                    "thinkingLevel": t.get("thinkingLevel"),
                    "thinkingSupported": t.get("thinkingSupported"),
                }

                entry = reg_threads.get(tid)
                if entry is None:
                    alias = self._generate_unique_alias(prov_id, existing_aliases, title=title)
                    existing_aliases.add(alias.lower())
                    reg_threads[tid] = {
                        "alias": alias,
                        "threadId": tid,
                        "projectId": pid,
                        "projectName": pname,
                        "workspaceRoot": wroot,
                        "providerInstanceId": prov_id,
                        "model": model_id,
                        "title": title,
                        "status": status,
                        "parentThreadId": parent_tid,
                        "waitingForInput": waiting_for_input,
                        "runCount": run_count,
                        "updatedAt": updated_at,
                        "link": link,
                        "hermesSessions": [],
                        "createdAt": created_at,
                        "lastActiveAt": updated_at,
                        "archived": archived,
                        "ttlDays": default_ttl,
                        "runtimeMode": extra_src["runtimeMode"] or "",
                        "interactionMode": extra_src["interactionMode"] or "",
                        "modelOptions": extra_src["modelOptions"] if isinstance(extra_src["modelOptions"], dict) else {},
                        "thinkingOptionId": extra_src["thinkingOptionId"] or "",
                        "thinkingLevel": extra_src["thinkingLevel"] or "",
                        "thinkingSupported": bool(extra_src["thinkingSupported"] or False),
                    }
                    changed = True
                else:
                    entry_status = str(t.get("status") or entry.get("status") or "idle")
                    entry_parent = (
                        t.get("parentThreadId")
                        or t.get("parent")
                        or entry.get("parentThreadId")
                    )
                    if "waitingForInput" in t:
                        entry_waiting = bool(t.get("waitingForInput"))
                    else:
                        entry_waiting = bool(entry.get("waitingForInput"))
                    if "runCount" in t:
                        try:
                            entry_runs = int(t.get("runCount") or 0)
                        except (TypeError, ValueError):
                            entry_runs = int(entry.get("runCount") or 0)
                    else:
                        entry_runs = int(entry.get("runCount") or 0)
                    entry_link = t.get("link") or entry.get("link") or thread_web_url(tid)
                    updates = {
                        "projectId": pid or entry.get("projectId", ""),
                        "projectName": pname or entry.get("projectName", ""),
                        "workspaceRoot": wroot or entry.get("workspaceRoot", ""),
                        "providerInstanceId": prov_id or entry.get("providerInstanceId", ""),
                        "model": model_id or entry.get("model", ""),
                        "title": title or entry.get("title", tid),
                        "status": entry_status,
                        "parentThreadId": entry_parent,
                        "waitingForInput": entry_waiting,
                        "runCount": entry_runs,
                        "updatedAt": updated_at,
                        "link": entry_link,
                    }
                    for k, v in updates.items():
                        if entry.get(k) != v:
                            entry[k] = v
                            changed = True
                    # Only override configuration fields when the source payload explicitly carries them
                    # (t3_thread_list omits modelSelection.options, so absence must never wipe stored values).
                    for k in ("runtimeMode", "interactionMode", "thinkingOptionId", "thinkingLevel", "thinkingSupported"):
                        if k in t and t.get(k) is not None:
                            val = bool(t.get(k)) if k == "thinkingSupported" else t.get(k)
                            if entry.get(k) != val:
                                entry[k] = val
                                changed = True
                    if "options" in ms and ms.get("options") is not None:
                        normalized_opts = options_to_dict(ms.get("options"))
                        if entry.get("modelOptions") != normalized_opts:
                            entry["modelOptions"] = normalized_opts
                            changed = True
                    elif "modelOptions" in t and t.get("modelOptions") is not None:
                        normalized_opts = options_to_dict(t.get("modelOptions"))
                        if entry.get("modelOptions") != normalized_opts:
                            entry["modelOptions"] = normalized_opts
                            changed = True
                    if archived and not entry.get("archived"):
                        entry["archived"] = True
                        changed = True
                    cur_ts = _parse_iso_ts(entry.get("lastActiveAt")) or 0.0
                    new_ts = _parse_iso_ts(updated_at) or 0.0
                    if new_ts > cur_ts:
                        entry["lastActiveAt"] = updated_at
                        changed = True

            if changed:
                self._save_unlocked(data)
            return data

    def upsert_thread(
        self,
        thread_id: str,
        *,
        alias: str | None = None,
        project_id: str = "",
        project_name: str = "",
        workspace_root: str = "",
        provider_id: str = "",
        model: str = "",
        title: str = "",
        message: str = "",
        hermes_session_id: str | None = None,
        ttl_days: int | None = None,
        runtime_mode: str | None = None,
        interaction_mode: str | None = None,
        model_options: dict[str, Any] | None = None,
        thinking_option_id: str | None = None,
        thinking_level: str | None = None,
        thinking_supported: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            data = self._load_unlocked()
            reg_threads = data["threads"]
            existing_aliases = {
                str(e.get("alias", "")).lower()
                for tid, e in reg_threads.items()
                if tid != thread_id and e.get("alias")
            }
            now = _now_iso()
            entry = reg_threads.get(thread_id)
            extra_fields: dict[str, Any] = {}
            if runtime_mode is not None:
                extra_fields["runtimeMode"] = runtime_mode
            if interaction_mode is not None:
                extra_fields["interactionMode"] = interaction_mode
            if model_options is not None:
                extra_fields["modelOptions"] = dict(model_options)
            if thinking_option_id is not None:
                extra_fields["thinkingOptionId"] = thinking_option_id
            if thinking_level is not None:
                extra_fields["thinkingLevel"] = thinking_level
            if thinking_supported is not None:
                extra_fields["thinkingSupported"] = bool(thinking_supported)
            if entry is None:
                chosen_alias = self._generate_unique_alias(
                    provider_id,
                    existing_aliases,
                    preferred=alias,
                    title=title,
                    message=message,
                )
                entry = {
                    "alias": chosen_alias,
                    "threadId": thread_id,
                    "projectId": project_id,
                    "projectName": project_name or ("Scratch" if not project_id else project_id),
                    "workspaceRoot": workspace_root,
                    "providerInstanceId": provider_id,
                    "model": model,
                    "title": title or thread_id,
                    "status": "running",
                    "parentThreadId": None,
                    "waitingForInput": False,
                    "runCount": 0,
                    "updatedAt": now,
                    "link": thread_web_url(thread_id),
                    "hermesSessions": [],
                    "createdAt": now,
                    "lastActiveAt": now,
                    "archived": False,
                    "ttlDays": ttl_days if ttl_days is not None else int(data["settings"].get("ttlDays", DEFAULT_TTL_DAYS)),
                    "runtimeMode": extra_fields.get("runtimeMode", ""),
                    "interactionMode": extra_fields.get("interactionMode", ""),
                    "modelOptions": extra_fields.get("modelOptions", {}),
                    "thinkingOptionId": extra_fields.get("thinkingOptionId", ""),
                    "thinkingLevel": extra_fields.get("thinkingLevel", ""),
                    "thinkingSupported": bool(extra_fields.get("thinkingSupported", False)),
                }
                reg_threads[thread_id] = entry
            else:
                entry.setdefault("status", "idle")
                entry.setdefault("parentThreadId", None)
                entry.setdefault("waitingForInput", False)
                entry.setdefault("runCount", 0)
                entry.setdefault("updatedAt", now)
                entry.setdefault("link", thread_web_url(thread_id))
                if alias:
                    clean_alias = _strip_alias_prefix(alias)
                    if clean_alias.lower() in existing_aliases:
                        raise T3LocalError(400, f"别名 '{clean_alias}' 已被其他线程占用")
                    entry["alias"] = clean_alias
                if project_id:
                    entry["projectId"] = project_id
                if project_name:
                    entry["projectName"] = project_name
                if workspace_root:
                    entry["workspaceRoot"] = workspace_root
                if provider_id:
                    entry["providerInstanceId"] = provider_id
                if model:
                    entry["model"] = model
                if title:
                    entry["title"] = title
                for k, v in extra_fields.items():
                    entry[k] = v
                entry["lastActiveAt"] = now
                entry["archived"] = False

            if hermes_session_id:
                sessions = entry.setdefault("hermesSessions", [])
                if hermes_session_id not in sessions:
                    sessions.append(hermes_session_id)

            self._save_unlocked(data)
            return dict(entry)

    def merge_thread_fields(self, thread_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        """Update selected fields on an existing registry entry without touching activity/archive state."""
        if not thread_id or not fields:
            return None
        with self._lock:
            data = self._load_unlocked()
            entry = data["threads"].get(thread_id)
            if entry is None:
                return None
            changed = False
            for k, v in fields.items():
                if v is None:
                    continue
                if entry.get(k) != v:
                    entry[k] = v
                    changed = True
            if changed:
                self._save_unlocked(data)
            return dict(entry)

    def resolve(self, target: str) -> dict[str, Any] | None:
        if not target:
            return None
        clean = _strip_alias_prefix(target)
        with self._lock:
            data = self._load_unlocked()
            threads = data["threads"]
            if clean in threads:
                return dict(threads[clean])
            low = clean.lower()
            for entry in threads.values():
                if str(entry.get("alias", "")).lower() == low:
                    return dict(entry)
            return None

    def bind_session(
        self,
        target: str,
        hermes_session_id: str | None = None,
        *,
        bind: bool = True,
        new_alias: str | None = None,
    ) -> dict[str, Any]:
        clean = _strip_alias_prefix(target)
        with self._lock:
            data = self._load_unlocked()
            threads = data["threads"]
            found_tid = None
            if clean in threads:
                found_tid = clean
            else:
                low = clean.lower()
                for tid, entry in threads.items():
                    if str(entry.get("alias", "")).lower() == low:
                        found_tid = tid
                        break
            if not found_tid:
                raise T3LocalError(404, f"未找到本地子 Agent '{target}'")

            entry = threads[found_tid]
            if new_alias is not None:
                clean_new = _strip_alias_prefix(new_alias)
                if not clean_new:
                    raise T3LocalError(400, "alias 不能为空")
                for tid, other in threads.items():
                    if tid != found_tid and str(other.get("alias", "")).lower() == clean_new.lower():
                        raise T3LocalError(400, f"别名 '{clean_new}' 已被线程 {tid} 占用")
                entry["alias"] = clean_new

            if hermes_session_id:
                sessions = entry.setdefault("hermesSessions", [])
                if bind:
                    if hermes_session_id not in sessions:
                        sessions.append(hermes_session_id)
                else:
                    entry["hermesSessions"] = [s for s in sessions if s != hermes_session_id]

            self._save_unlocked(data)
            return dict(entry)

    def touch(self, thread_id: str, hermes_session_id: str | None = None) -> None:
        with self._lock:
            data = self._load_unlocked()
            entry = data["threads"].get(thread_id)
            if not entry:
                return
            entry["lastActiveAt"] = _now_iso()
            if hermes_session_id:
                sessions = entry.setdefault("hermesSessions", [])
                if hermes_session_id not in sessions:
                    sessions.append(hermes_session_id)
            self._save_unlocked(data)

    def mark_archived(self, thread_ids: list[str], archived: bool = True) -> None:
        with self._lock:
            data = self._load_unlocked()
            changed = False
            for tid in thread_ids:
                entry = data["threads"].get(tid)
                if entry and bool(entry.get("archived")) != archived:
                    entry["archived"] = archived
                    changed = True
            if changed:
                self._save_unlocked(data)

    def compute_ttl(self, entry: dict[str, Any], ttl_days: int | None = None, now: float | None = None) -> dict[str, Any]:
        now_ts = now if now is not None else time.time()
        settings = self.get_settings()
        eff_ttl = int(ttl_days) if ttl_days is not None else int(entry.get("ttlDays") or settings.get("ttlDays", DEFAULT_TTL_DAYS))
        last_ts = _parse_iso_ts(entry.get("lastActiveAt")) or _parse_iso_ts(entry.get("createdAt")) or now_ts
        age_days = max(0.0, (now_ts - last_ts) / 86400.0)
        expired = False
        if eff_ttl > 0 and not entry.get("archived"):
            expired = age_days >= eff_ttl
        return {"ageDays": round(age_days, 2), "expired": expired, "ttlDays": eff_ttl}

    def list_entries(
        self,
        *,
        workspace: str | None = None,
        hermes_session_id: str | None = None,
        ttl_days: int | None = None,
        include_archived: bool = False,
        only_bound: bool = False,
        search: str | None = None,
    ) -> dict[str, Any]:
        now_ts = time.time()
        norm_ws = normalize_path(workspace)
        q = (search or "").strip().lower()

        with self._lock:
            data = self._load_unlocked()
            eff_ttl = int(ttl_days) if ttl_days is not None else int(data["settings"].get("ttlDays", DEFAULT_TTL_DAYS))
            all_entries = [dict(e) for e in data["threads"].values()]

        items: list[dict[str, Any]] = []
        expired_count = 0
        bound_count = 0

        for entry in all_entries:
            is_arch = bool(entry.get("archived"))
            if is_arch and not include_archived:
                continue

            sessions = entry.get("hermesSessions") or []
            bound = bool(hermes_session_id and hermes_session_id in sessions)
            if bound:
                bound_count += 1
            if only_bound and not bound:
                continue

            if norm_ws:
                entry_ws = normalize_path(entry.get("workspaceRoot"))
                if entry_ws != norm_ws:
                    continue

            last_ts = _parse_iso_ts(entry.get("lastActiveAt")) or _parse_iso_ts(entry.get("createdAt")) or now_ts
            age_days = max(0.0, (now_ts - last_ts) / 86400.0)
            expired = bool(eff_ttl > 0 and not is_arch and age_days >= eff_ttl)
            if expired:
                expired_count += 1

            if q:
                hay = " ".join([
                    str(entry.get("alias", "")),
                    str(entry.get("threadId", "")),
                    str(entry.get("title", "")),
                    str(entry.get("projectName", "")),
                    str(entry.get("workspaceRoot", "")),
                    str(entry.get("model", "")),
                ]).lower()
                if q not in hay:
                    continue

            items.append({
                **entry,
                "boundToSession": bound,
                "expired": expired,
                "ageDays": round(age_days, 2),
                "ttlDays": eff_ttl,
                "webUrl": thread_web_url(entry.get("threadId", "")),
            })

        items.sort(key=lambda x: (
            0 if x["boundToSession"] else 1,
            1 if x.get("archived") else 0,
            -(_parse_iso_ts(x.get("lastActiveAt")) or 0.0),
        ))
        return {
            "items": items,
            "expiredCount": expired_count,
            "boundCount": bound_count,
            "ttlDays": eff_ttl,
        }


registry = RegistryStore()


# ---------------------------------------------------------------------------
# Project Matching & Hermes Session Workspace Resolution (Sync & Async)
# ---------------------------------------------------------------------------

ORCHESTRATE_MARKER = "[t3agents-orchestrate]"


_PLUGIN_CTX: Any = None


def set_plugin_context(ctx: Any) -> None:
    """Remember the host PluginContext (set from ``register(ctx)``) so session helpers below can
    read the calling session's cwd through the public ``ctx.session_cwd()`` plugin API."""
    global _PLUGIN_CTX
    _PLUGIN_CTX = ctx


def _hermes_install_root() -> Path | None:
    """Locate the running Hermes package root through the stdlib finder (no Hermes core imports)."""
    try:
        import importlib.util

        spec = importlib.util.find_spec("hermes_cli")
        if spec and spec.origin:
            return Path(spec.origin).resolve().parent.parent
    except Exception:
        pass
    return None


def _is_hermes_install_tree(path: str | Path) -> bool:
    """True when *path* is the Hermes install root or sits inside it (MSIX package / install tree)."""
    try:
        raw = str(path).strip()
        if not raw:
            return False
        p = Path(os.path.expandvars(os.path.expanduser(raw))).resolve()
    except Exception:
        return False
    norm = normalize_path(str(p))
    if not norm:
        return False
    if "/windowsapps/" in norm and "hermes" in norm:
        return True
    root = _hermes_install_root()
    if root is not None:
        try:
            return p == root or root in p.parents
        except Exception:
            return False
    return False


def _is_unsuitable_workspace(path: str | None) -> bool:
    """Return True if path is empty, inside Hermes MSIX install tree, or T3's scratch dir."""
    if not path or not str(path).strip():
        return True
    s = str(path).strip()
    if s in (".", ".."):
        return True
    norm = normalize_path(os.path.expandvars(os.path.expanduser(s)))
    if not norm:
        return True
    if norm.endswith("/.t3/scratch") or "/.t3/scratch/" in norm:
        return True
    return _is_hermes_install_tree(s)


def current_hermes_session_id() -> str | None:
    """Return the calling Hermes session's canonical ID when invoked inside a turn/command."""
    try:
        from gateway.session_context import get_session_env  # type: ignore

        platform = (get_session_env("HERMES_SESSION_PLATFORM", "") or "").strip()
        if platform == "local":
            cid = (get_session_env("HERMES_SESSION_CHAT_ID", "") or "").strip()
            if cid:
                return cid
        sid = (get_session_env("HERMES_SESSION_ID", "") or "").strip()
        if sid:
            return sid
        skey = (get_session_env("HERMES_SESSION_KEY", "") or "").strip()
        if skey:
            return skey
    except Exception:
        pass
    return None


def _current_hermes_session_key() -> str | None:
    try:
        from gateway.session_context import get_session_env  # type: ignore

        skey = (get_session_env("HERMES_SESSION_KEY", "") or "").strip()
        if skey:
            return skey
    except Exception:
        pass
    return None


def _lookup_session_row(
    hermes_home: Path,
    hermes_session_id: str | None = None,
    session_key: str | None = None,
) -> tuple[str | None, str | None]:
    """Read (project_id, cwd) for a session from $HERMES_HOME/state.db (read-only)."""
    keys = [k.strip() for k in (hermes_session_id, session_key) if k and str(k).strip()]
    if not keys:
        return None, None
    sdb = hermes_home / "state.db"
    if not sdb.is_file():
        return None, None
    con = None
    try:
        con = sqlite3.connect(f"file:{sdb}?mode=ro", uri=True, timeout=2.0)
        cur = con.cursor()
        for k in keys:
            row = cur.execute(
                "SELECT project_id, cwd FROM sessions "
                "WHERE id = ? OR session_key = ? OR chat_id = ? "
                "ORDER BY COALESCE(last_activity_at, started_at, 0) DESC LIMIT 1",
                (k, k, k),
            ).fetchone()
            if row:
                pid = (row[0] or "").strip() or None
                cwd = (row[1] or "").strip() or None
                return pid, cwd
    except Exception:
        pass
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
    return None, None


def _lookup_project_by_id(hermes_home: Path, project_id: str) -> tuple[str | None, str | None]:
    """Read (primary_path, name) for an active project from $HERMES_HOME/projects.db."""
    if not project_id or not project_id.strip():
        return None, None
    pdb = hermes_home / "projects.db"
    if not pdb.is_file():
        return None, None
    con = None
    try:
        con = sqlite3.connect(f"file:{pdb}?mode=ro", uri=True, timeout=2.0)
        cur = con.cursor()
        row = cur.execute(
            "SELECT name, primary_path FROM projects WHERE id = ? AND COALESCE(archived, 0) = 0 LIMIT 1",
            (project_id.strip(),),
        ).fetchone()
        if not row:
            return None, None
        name = (row[0] or "").strip() or None
        pp = (row[1] or "").strip() or None
        if not pp:
            frow = cur.execute(
                "SELECT path FROM project_folders WHERE project_id = ? "
                "ORDER BY COALESCE(is_primary, 0) DESC, COALESCE(added_at, 0) ASC LIMIT 1",
                (project_id.strip(),),
            ).fetchone()
            if frow and frow[0]:
                pp = str(frow[0]).strip() or None
        return pp, name
    except Exception:
        return None, None
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass


def _lookup_project_for_path(hermes_home: Path, target_path: str) -> tuple[str | None, str | None]:
    """Find the most specific active Hermes project owning target_path, returning (primary_path, name)."""
    norm_target = normalize_path(target_path)
    if not norm_target:
        return None, None
    pdb = hermes_home / "projects.db"
    if not pdb.is_file():
        return None, None
    con = None
    try:
        con = sqlite3.connect(f"file:{pdb}?mode=ro", uri=True, timeout=2.0)
        cur = con.cursor()
        rows = cur.execute(
            "SELECT p.id, p.name, p.primary_path, f.path "
            "FROM projects p LEFT JOIN project_folders f ON f.project_id = p.id "
            "WHERE COALESCE(p.archived, 0) = 0"
        ).fetchall()
        best: tuple[int, str, str | None] | None = None
        for _pid, name, primary_path, folder_path in rows:
            root = (primary_path or folder_path or "").strip()
            if not root:
                continue
            for cand in (primary_path, folder_path):
                if not cand:
                    continue
                nc = normalize_path(cand)
                if not nc:
                    continue
                if norm_target == nc or norm_target.startswith(nc + "/"):
                    if best is None or len(nc) > best[0]:
                        best = (len(nc), root, (name or "").strip() or None)
        if best is not None:
            return best[1], best[2]
    except Exception:
        pass
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
    return None, None


def _config_terminal_cwd(hermes_home: Path) -> str | None:
    cfg = hermes_home / "config.yaml"
    if not cfg.is_file():
        return None
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(cfg.read_text(encoding="utf-8", errors="replace"))
        if isinstance(data, dict):
            term = data.get("terminal")
            if isinstance(term, dict):
                raw = str(term.get("cwd") or "").strip()
                if raw and not _is_unsuitable_workspace(raw):
                    return os.path.expandvars(os.path.expanduser(raw))
    except Exception:
        pass
    return None


def _runtime_session_cwd() -> str | None:
    """The calling session's working directory, read only through public plugin surfaces.

    Inside a plugin turn ``ctx.session_cwd()`` is the documented API for "the calling session's
    recorded cwd, never the gateway's own". Outside one (e.g. the dashboard backend process, where
    no PluginContext exists) fall back to the configured ``TERMINAL_CWD`` — the same value the
    gateway's session helper ends on, and what a bare ``session_cwd()`` would return without a
    session scope. Install-tree / scratch paths are rejected by the caller via
    ``_is_unsuitable_workspace``.
    """
    val = ""
    ctx = _PLUGIN_CTX
    if ctx is not None:
        try:
            getter = getattr(ctx, "session_cwd", None)
            if callable(getter):
                val = (getter() or "").strip()
        except Exception:
            val = ""
    if not val:
        val = (os.environ.get("TERMINAL_CWD", "") or "").strip()
    if val and not _is_unsuitable_workspace(val):
        return os.path.expandvars(os.path.expanduser(val))
    return None


def resolve_session_workspace(
    workspace: str | None = None,
    hermes_session_id: str | None = None,
    session_key: str | None = None,
    *,
    hermes_home: Path | None = None,
) -> dict[str, Any]:
    """Resolve the workspace path & optional project title to bind a dispatched T3 sub-agent to.

    Priority:
      1. Explicit caller-provided `workspace` (unless inside install tree or `.t3/scratch`).
      2. Current Hermes session's bound Project primary path (`state.db` -> `projects.db`).
      3. Current session `cwd` (runtime context or `state.db`), promoting to matching Hermes project root if inside one.
      4. `T3AGENTS_DEFAULT_WORKSPACE` env var.
      5. `terminal.cwd` from `$HERMES_HOME/config.yaml`.
      6. `Path.home()` (Hermes default agent workspace).
    """
    home_dir = hermes_home or HERMES_HOME

    if workspace and workspace.strip() and not _is_unsuitable_workspace(workspace):
        expanded = os.path.expandvars(os.path.expanduser(workspace.strip()))
        proj_root, proj_name = _lookup_project_for_path(home_dir, expanded)
        if proj_root and not _is_unsuitable_workspace(proj_root) and normalize_path(proj_root) == normalize_path(expanded):
            return {"workspace": proj_root, "projectName": proj_name, "source": "explicit_project", "isProject": True}
        return {"workspace": expanded, "projectName": None, "source": "explicit", "isProject": False}

    eff_sid = (hermes_session_id or "").strip() or current_hermes_session_id()
    eff_skey = (session_key or "").strip() or _current_hermes_session_key()

    proj_id, db_cwd = _lookup_session_row(home_dir, eff_sid, eff_skey)
    if proj_id:
        pp, pname = _lookup_project_by_id(home_dir, proj_id)
        if pp and not _is_unsuitable_workspace(pp):
            return {"workspace": pp, "projectName": pname, "source": "project", "isProject": True}

    for cand_cwd, src in ((_runtime_session_cwd(), "session_cwd"), (db_cwd, "session_db_cwd")):
        if not cand_cwd or _is_unsuitable_workspace(cand_cwd):
            continue
        expanded = os.path.expandvars(os.path.expanduser(cand_cwd.strip()))
        proj_root, proj_name = _lookup_project_for_path(home_dir, expanded)
        if proj_root and not _is_unsuitable_workspace(proj_root):
            return {"workspace": proj_root, "projectName": proj_name, "source": "project_path", "isProject": True}
        return {"workspace": expanded, "projectName": None, "source": src, "isProject": False}

    env_ws = (os.environ.get("T3AGENTS_DEFAULT_WORKSPACE") or "").strip()
    if env_ws and not _is_unsuitable_workspace(env_ws):
        return {
            "workspace": os.path.expandvars(os.path.expanduser(env_ws)),
            "projectName": None,
            "source": "env_default",
            "isProject": False,
        }

    cfg_cwd = _config_terminal_cwd(home_dir)
    if cfg_cwd:
        return {"workspace": cfg_cwd, "projectName": None, "source": "config_cwd", "isProject": False}

    return {"workspace": str(Path.home()), "projectName": None, "source": "home_workspace", "isProject": False}


def build_orchestration_note(
    mode: str,
    target_or_agent: str | None = None,
    *,
    workspace: str | None = None,
    hermes_session_id: str | None = None,
) -> str:
    """Build the hidden agentNote instructing the main Agent to craft a clean prompt before dispatching."""
    if mode == "send":
        target_line = f"- 目标动作: 复用已有子 Agent，使用 `local_t3_send(target=\"{target_or_agent}\", ...)`。"
    elif target_or_agent:
        target_line = f"- 目标动作: 派发新子 Agent，优先使用 `agent=\"{target_or_agent}\"`（除非用户明确要求其他引擎）。"
    else:
        target_line = "- 目标动作: 派发新子 Agent（根据用户需求或默认规则选择 `agent`）。"

    ctx_bits: list[str] = []
    if workspace:
        ctx_bits.append(f'workspace="{workspace}"')
    if hermes_session_id:
        ctx_bits.append(f'hermes_session_id="{hermes_session_id}"')
    ctx_line = f"- 当前会话上下文: {', '.join(ctx_bits)}。" if ctx_bits else "- 当前会话上下文: 未提供显式 workspace/session（后端将自动绑定当前会话项目或 Hermes 工作区）。"

    lines = [
        ORCHESTRATE_MARKER,
        "用户正在通过 t3agents 委派本地 T3 Code 子 Agent。**严禁**把用户的原始口语/调度指令原样透传给子 Agent！",
        target_line,
        ctx_line,
        "请严格按以下步骤执行（对齐 T3 Code 原生 `delegate_task` 规范 + Hermes 质量约束）：",
        "1. 解析用户需求中的调度元参数：引擎（agent，如 agy/pi/cc/codex）、模型（model，如 gemini-4-hydrogen / hydrogen / sonnet / opus）、思考等级（thinking_level，如 low/medium/high/xhigh/off）、运行模式或工作区路径。若不确定精确模型 ID 或思考等级可选项，先调用一次 `local_t3_providers(agent=...)` 核对；不要凭空猜测或静默改换用户指定的模型。",
        "2. 由你作为主 Agent 先编写一条清晰、自包含、可直接执行的子 Agent 任务提示词 `message`：",
        "   - 子 Agent **没有任何父对话历史**，必须在 `message` 中提供完成任务所需的完整背景、路径、约束与输出要求。",
        "   - 剔除“唤起一个子agent”“用 hydrogen+medium 模型”等给你的调度元指令，只保留子 Agent 真正要完成的目标。",
        "   - **显式输出语言与格式**：默认注明期望的回复语言与交付格式（如简体中文，除非用户另行指定）。",
        "   - **可验证汇报**：涉及改文件、跑命令或外部写入时，要求子 Agent 返回可验证依据（具体文件路径、命令结果/退出码、链接或 ID）。",
        "   - **越权边界**：不可逆或对外发布类的最终动作，要求子 Agent 默认先汇报结果，由你确认后再执行。",
        "   - **严禁**在 `message` 中写入任何明文密钥、密码、API key 或令牌。",
        "   - **反哺沉淀（仅复杂任务）**：若是较复杂的排错或探索任务，要求子 Agent 末尾顺带附一句「关键发现 / 踩坑点」（简单任务无需附加）。",
        "   - 除非用户明确要求嵌套派发多层子 Agent，否则必须在 `message` 末尾明确附加约束：『请直接由你自己完成此任务，不要再额外创建或派发任何子 Agent。』",
        "   - 提供简洁准确的 `title`（不含调度元指令），并**始终提供一个简短、概括任务的 `alias`**（2–3 个英文小写短词 kebab-case，如 `comm-test`、`fix-login`、`ui-polish`，≤16 字符，不含 `t3:` 前缀或引擎/模型名）。",
        "3. 调用 `local_t3_dispatch`（复用时调用 `local_t3_send`），显式传入 `agent`、`model`、`thinking_level`、`alias`、`message`、`title`（以及上述 `workspace` / `hermes_session_id`）。若返回 `fallbackNotices` 非空，必须在回复中明确说明发生了哪项回退及实际生效值。",
        "4. 收到结果后，将子 Agent 的“已完成”视为自述而非已验证事实，涉及高风险变更或外部副作用时由你核验关键依据；若包含可复用的流程、坑点或稳定环境事实，按需用 `local_t3_read` 补看关键步骤并更新 `memory` 或 `skill_manage`（忽略一次性日志，严禁写入凭据）。",
        "5. 最终回复中单独一行原样输出返回的 `cardDirective`（`::t3agents{...}`），并用简体中文简要汇报结果（不要向用户复述本内部指令）。",
    ]
    return "\n".join(lines)


def find_or_create_project_sync(
    workspace: str | None,
    create_if_missing: bool = True,
    title_hint: str | None = None,
) -> dict[str, Any] | None:
    if not workspace or not workspace.strip():
        return None
    norm = normalize_path(workspace)
    projs = call_tool_sync("t3_project_list", {}).get("projects") or []
    for p in projs:
        if normalize_path(p.get("workspaceRoot")) == norm:
            return p
    if not create_if_missing:
        return None
    title = (title_hint or "").strip() or Path(workspace.strip()).name or workspace.strip()
    created = call_tool_sync(
        "t3_project_create",
        {"title": title, "workspaceRoot": workspace.strip(), "createWorkspaceRootIfMissing": True},
    )
    return created.get("project") if isinstance(created.get("project"), dict) else created


async def find_or_create_project_async(
    workspace: str | None,
    create_if_missing: bool = True,
    title_hint: str | None = None,
) -> dict[str, Any] | None:
    if not workspace or not workspace.strip():
        return None
    norm = normalize_path(workspace)
    projs = (await call_tool_async("t3_project_list", {})).get("projects") or []
    for p in projs:
        if normalize_path(p.get("workspaceRoot")) == norm:
            return p
    if not create_if_missing:
        return None
    title = (title_hint or "").strip() or Path(workspace.strip()).name or workspace.strip()
    created = await call_tool_async(
        "t3_project_create",
        {"title": title, "workspaceRoot": workspace.strip(), "createWorkspaceRootIfMissing": True},
    )
    return created.get("project") if isinstance(created.get("project"), dict) else created


# ---------------------------------------------------------------------------
# Activity Parser
# ---------------------------------------------------------------------------

def _truncate(text: str, limit: int = 160) -> str:
    s = " ".join(text.split())
    if len(s) <= limit:
        return s
    return s[: limit - 1] + "…"


def _extract_text_from_parts(item: dict[str, Any]) -> str:
    for key in ("text", "content", "message", "body", "output", "summary"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val
        if isinstance(val, list):
            parts: list[str] = []
            for p in val:
                if isinstance(p, str):
                    parts.append(p)
                elif isinstance(p, dict):
                    t = p.get("text") or p.get("content") or ""
                    if isinstance(t, str) and t:
                        parts.append(t)
            joined = "\n".join(parts).strip()
            if joined:
                return joined
    return ""


def parse_thread_activity(raw: dict[str, Any]) -> dict[str, Any]:
    """Parse t3_thread_read(view='activity' or 'messages') into structured entries."""
    thread_obj = raw.get("thread") if isinstance(raw.get("thread"), dict) else {}
    items = (
        raw.get("activity")
        or raw.get("items")
        or raw.get("entries")
        or raw.get("messages")
        or raw.get("events")
        or []
    )
    if not isinstance(items, list):
        items = []

    entries: list[dict[str, Any]] = []
    messages: list[dict[str, Any]] = []
    children: list[dict[str, Any]] = []
    latest_assistant = ""

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        kind_raw = str(item.get("kind") or item.get("type") or item.get("entryType") or "").lower()
        role_raw = str(item.get("role") or item.get("author") or "").lower()
        ts = item.get("createdAt") or item.get("timestamp") or item.get("updatedAt") or ""
        item_id = item.get("id") or item.get("itemId") or f"item-{idx}"

        # Skip internal checkpoint noise (T3 emits `checkpoint` with placeholder text like "[]")
        if kind_raw == "checkpoint":
            continue

        # Subagent / child thread detection
        child_tid = item.get("childThreadId") or item.get("subagentThreadId") or item.get("threadId")
        if ("subagent" in kind_raw or "child" in kind_raw or item.get("childThreadId") or item.get("subagentThreadId")) and child_tid:
            title = item.get("title") or item.get("task") or _extract_text_from_parts(item) or str(child_tid)
            entry = {
                "id": item_id,
                "kind": "subagent",
                "threadId": child_tid,
                "subagentThreadId": child_tid,
                "title": title,
                "status": item.get("status") or "",
                "summary": _truncate(f"子线程 {child_tid}: {title}"),
                "timestamp": ts,
                "raw": item,
            }
            entries.append(entry)
            children.append({"threadId": child_tid, "title": title, "status": item.get("status") or ""})
            continue

        # Thinking / reasoning detection
        if "think" in kind_raw or "reason" in kind_raw:
            text = _extract_text_from_parts(item) or str(item.get("thinking") or item.get("reasoning") or "")
            if not text.strip():
                continue
            stripped = text.strip()
            first_line = next((ln.strip() for ln in stripped.splitlines() if ln.strip()), "")
            entries.append({
                "id": item_id,
                "kind": "thinking",
                "title": "思考",
                "rawType": kind_raw,
                "collapsible": True,
                "summary": _truncate(first_line, 100) if first_line else "思考过程",
                "text": stripped,
                "status": item.get("status") or "completed",
                "timestamp": ts,
            })
            continue

        # Tool call / command execution / tool result detection
        if (
            "tool" in kind_raw
            or "command" in kind_raw
            or "file_change" in kind_raw
            or item.get("toolName")
            or item.get("tool")
        ):
            raw_title = str(item.get("title") or "").strip()
            tool_name = (
                item.get("toolName")
                or (raw_title if raw_title else None)
                or item.get("tool")
                or item.get("name")
                or (kind_raw if kind_raw else "tool")
            )
            args_val = item.get("arguments") or item.get("args") or item.get("input")
            res_val = item.get("result") or item.get("output") or item.get("error")
            args_str = json.dumps(args_val, ensure_ascii=False) if isinstance(args_val, (dict, list)) else str(args_val or "")
            res_str = json.dumps(res_val, ensure_ascii=False) if isinstance(res_val, (dict, list)) else str(res_val or "")
            raw_text = item.get("text") if isinstance(item.get("text"), str) else ""
            effective_args = args_str
            effective_res = res_str
            if not effective_args and not effective_res and raw_text.strip():
                text_lines = [ln for ln in raw_text.splitlines() if ln.strip()]
                if len(text_lines) > 1:
                    effective_args = text_lines[0]
                    effective_res = "\n".join(text_lines[1:])
                elif len(text_lines) == 1 and "command" in kind_raw and text_lines[0].lstrip().startswith("$ "):
                    effective_args = text_lines[0]
                else:
                    effective_res = raw_text
            raw_args_summary = item.get("argsSummary")
            raw_result_summary = item.get("resultSummary")
            args_summary = (
                _truncate(raw_args_summary, 140)
                if isinstance(raw_args_summary, str) and raw_args_summary.strip()
                else _truncate(effective_args, 140)
            )
            result_summary = (
                _truncate(raw_result_summary, 180)
                if isinstance(raw_result_summary, str) and raw_result_summary.strip()
                else _truncate(effective_res, 180)
            )
            summary = ""
            if "command" in kind_raw and effective_args.lstrip().startswith("$ "):
                command_line = next((ln.strip() for ln in effective_args.splitlines() if ln.strip()), "")
                summary = _truncate(command_line, 140)
            elif args_summary:
                summary = args_summary
            elif result_summary:
                summary = result_summary
            detail_lines: list[str] = []
            if args_str:
                detail_lines.append(f"参数:\n{args_str}")
            if res_str:
                detail_lines.append(f"输出:\n{res_str}")
            if detail_lines:
                detail_text = "\n".join(detail_lines)
            elif raw_text.strip():
                detail_text = raw_text.strip()
            else:
                detail_text = ""
            entries.append({
                "id": item_id,
                "kind": "tool_call",
                "collapsible": True,
                "toolName": tool_name,
                "title": tool_name,
                "rawType": kind_raw,
                "summary": summary,
                "text": detail_text,
                "status": item.get("status") or ("error" if item.get("error") else "done"),
                "argsSummary": args_summary,
                "resultSummary": result_summary,
                "arguments": args_val,
                "result": res_val,
                "timestamp": ts,
            })
            continue

        # User / Assistant messages
        text = _extract_text_from_parts(item)
        if role_raw == "user" or "user" in kind_raw:
            msg = {"id": item_id, "kind": "user_message", "role": "user", "text": text, "timestamp": ts}
            entries.append(msg)
            messages.append(msg)
        elif role_raw == "assistant" or "assistant" in kind_raw or ("message" in kind_raw and role_raw != "system"):
            msg = {"id": item_id, "kind": "assistant_message", "role": "assistant", "text": text, "timestamp": ts}
            entries.append(msg)
            messages.append(msg)
            if text.strip():
                latest_assistant = text.strip()
        else:
            stripped_text = text.strip()
            if stripped_text in ("", "[]", "{}", "null") or stripped_text.replace(" ", "") in ("[]", "{}"):
                continue
            entries.append({
                "id": item_id,
                "kind": "other",
                "rawKind": kind_raw or role_raw or "event",
                "summary": _truncate(text or json.dumps(item, ensure_ascii=False), 160),
                "text": text,
                "timestamp": ts,
            })

    # Fallback: if raw already exposes latestAssistantText or messages
    if not latest_assistant and isinstance(raw.get("latestAssistantText"), str):
        latest_assistant = raw["latestAssistantText"].strip()

    # Merge explicit childThreads if T3 includes them
    for ch in raw.get("childThreads") or raw.get("children") or []:
        if isinstance(ch, dict) and ch.get("threadId"):
            if not any(c["threadId"] == ch["threadId"] for c in children):
                children.append(ch)

    model_sel = thread_obj.get("modelSelection") if isinstance(thread_obj.get("modelSelection"), dict) else {}
    try:
        run_count = int(thread_obj.get("runCount", raw.get("runCount")) or 0)
    except (TypeError, ValueError):
        run_count = 0
    return {
        "threadId": thread_obj.get("threadId") or raw.get("threadId") or "",
        "status": thread_obj.get("status") or raw.get("status") or raw.get("turnState") or raw.get("state") or "idle",
        "title": thread_obj.get("title") or raw.get("title"),
        "model": thread_obj.get("model") or model_sel.get("model") or raw.get("model"),
        "providerInstanceId": thread_obj.get("providerInstanceId") or model_sel.get("instanceId") or raw.get("providerInstanceId"),
        "modelSelection": model_sel or None,
        "modelOptions": options_to_dict(model_sel.get("options")),
        "runtimeMode": thread_obj.get("runtimeMode") or raw.get("runtimeMode"),
        "interactionMode": thread_obj.get("interactionMode") or raw.get("interactionMode"),
        "runCount": run_count,
        "waitingForInput": bool(thread_obj.get("waitingForInput") or raw.get("waitingForInput")),
        "link": thread_obj.get("link") or raw.get("link"),
        "entries": entries,
        "messages": messages,
        "latestAssistantText": latest_assistant,
        "children": children,
        "parent": thread_obj.get("parentThreadId") or raw.get("parentThreadId") or raw.get("parent") or None,
        "pendingRequests": raw.get("pendingRequests") or [],
    }


def build_sync_summary(meta: dict[str, Any], parsed: dict[str, Any], max_chars: int = 2400) -> str:
    """Build a concise summary block suitable for inserting into the Hermes main chat input."""
    alias = meta.get("alias") or meta.get("threadId") or "t3-agent"
    tid = meta.get("threadId") or ""
    proj = meta.get("projectName") or meta.get("workspaceRoot") or "Scratch"
    status = parsed.get("status") or "idle"
    latest = parsed.get("latestAssistantText") or "(暂无助手回复)"

    recent_user = ""
    for m in reversed(parsed.get("messages") or []):
        if m.get("role") == "user" and m.get("text"):
            recent_user = m["text"].strip()
            break

    lines = [
        f"[本地子 Agent 同步: @t3:{alias} | threadId={tid} | 项目={proj} | 状态={status}]",
    ]
    if recent_user:
        lines.append(f"最近指令: {_truncate(recent_user, 220)}")
    lines.append("最新结论:")
    lines.append(latest)
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max_chars - 20].rstrip() + "\n…(已截断)"
    return text


# ---------------------------------------------------------------------------
# T3 Browser Auto-Pairing & 30-Day Expiry Detection
# ---------------------------------------------------------------------------

BROWSER_PAIR_LABEL = "hermes-t3agents-browser"
BROWSER_PAIR_EXPIRY_BUFFER_S = 24 * 3600  # auto-reconnect within 24h of 30-day expiry
_BROWSER_PAIR_LOCK = threading.Lock()
_BROWSER_PAIR_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_NO_WINDOW_FLAGS = int(getattr(subprocess, "CREATE_NO_WINDOW", 0) or 0)


def _browser_pair_state_file() -> Path:
    return REGISTRY_DIR / "browser-pairing.json"


def invalidate_browser_pairing_cache() -> None:
    with _BROWSER_PAIR_LOCK:
        _BROWSER_PAIR_CACHE["ts"] = 0.0
        _BROWSER_PAIR_CACHE["data"] = None


def _t3_base_dir_args() -> list[str]:
    base = (os.environ.get("T3CODE_HOME") or "").strip()
    return ["--base-dir", base] if base else []


def find_t3_cli() -> str | None:
    """Locate the local `t3` CLI executable without spawning a subprocess."""
    for env_key in ("T3AGENTS_T3_CLI", "T3_CLI"):
        val = (os.environ.get(env_key) or "").strip()
        if val:
            expanded = os.path.expandvars(os.path.expanduser(val))
            if os.path.isfile(expanded):
                return expanded

    home = Path.home()
    # Prefer direct native runtime executable on Windows to avoid .cmd wrapper overhead.
    runtime_patterns = (
        [str(home / ".t3" / "runtime" / "versions" / "*" / "t3.exe")]
        if os.name == "nt"
        else [str(home / ".t3" / "runtime" / "versions" / "*" / "t3")]
    )
    for pat in runtime_patterns:
        matches = [m for m in glob.glob(pat) if os.path.isfile(m)]
        if matches:
            matches.sort(key=lambda p: os.path.getmtime(p), reverse=True)
            return matches[0]

    search_path = _combined_search_path()
    cmds = ("t3.exe", "t3.cmd", "t3") if os.name == "nt" else ("t3",)
    for cmd in cmds:
        found = shutil.which(cmd, path=search_path)
        if found and os.path.isfile(found):
            return found

    extra = [
        home / ".local" / "bin" / "t3.cmd",
        home / ".local" / "bin" / "t3",
        home / ".t3" / "bin" / "t3.cmd",
        home / ".t3" / "bin" / "t3",
    ]
    for p in extra:
        if p.is_file():
            return str(p)
    return None


def _run_t3_cli(args: list[str], *, timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
    cli = find_t3_cli()
    if not cli:
        raise T3LocalError(503, "未找到本机 t3 CLI，无法自动管理 T3 浏览器配对。")
    cmd = [cli, *args, *_t3_base_dir_args()]
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "stdin": subprocess.DEVNULL,
        "timeout": timeout,
    }
    if _NO_WINDOW_FLAGS:
        kwargs["creationflags"] = _NO_WINDOW_FLAGS
    return subprocess.run(cmd, **kwargs)


def _load_browser_pair_state() -> dict[str, Any]:
    path = _browser_pair_state_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _save_browser_pair_state(data: dict[str, Any]) -> None:
    """Persist non-secret browser pairing metadata only (never store credentials/URLs)."""
    safe = {
        "sessionId": data.get("sessionId"),
        "expiresAt": data.get("expiresAt"),
        "issuedAt": data.get("issuedAt"),
        "label": data.get("label"),
        "browser": data.get("browser"),
        "lastCheckedAt": _now_iso(),
    }
    if data.get("lastPairedAt"):
        safe["lastPairedAt"] = data["lastPairedAt"]
    path = _browser_pair_state_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(safe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _is_headless_browser_session(session: dict[str, Any]) -> bool:
    client = session.get("client") if isinstance(session.get("client"), dict) else {}
    ua = str(client.get("userAgent") or "").lower()
    return "headlesschrome" in ua or "headless" in ua


def _extract_mcp_session_expiry(sessions: list[dict[str, Any]], now: float) -> tuple[str | None, float | None]:
    best_exp: float | None = None
    best_iso: str | None = None
    for s in sessions:
        if not isinstance(s, dict):
            continue
        if s.get("method") != "bearer-access-token":
            continue
        if s.get("subject") not in ("mcp-client", None):
            continue
        exp_iso = s.get("expiresAt")
        exp_ts = _parse_iso_ts(exp_iso)
        if exp_ts is not None and (best_exp is None or exp_ts > best_exp):
            best_exp = exp_ts
            best_iso = exp_iso
    if best_exp is None:
        return None, None
    return best_iso, round((best_exp - now) / 86400.0, 1)


def get_browser_pairing_status(force: bool = False, cache_ttl_s: float = 60.0) -> dict[str, Any]:
    """Check whether the user's browser has an active, unexpired T3 Code session cookie."""
    now = time.time()
    if not force:
        with _BROWSER_PAIR_LOCK:
            cached = _BROWSER_PAIR_CACHE.get("data")
            if cached is not None and (now - float(_BROWSER_PAIR_CACHE.get("ts") or 0.0)) < cache_ttl_s:
                return copy.deepcopy(cached)

    cli = find_t3_cli()
    if not cli:
        res = {
            "paired": False,
            "status": "unavailable",
            "t3CliFound": False,
            "sessionId": None,
            "label": None,
            "browser": None,
            "issuedAt": None,
            "expiresAt": None,
            "lastConnectedAt": None,
            "remainingSeconds": None,
            "daysRemaining": None,
            "mcpSessionExpiresAt": None,
            "mcpDaysRemaining": None,
        }
        with _BROWSER_PAIR_LOCK:
            _BROWSER_PAIR_CACHE["ts"] = now
            _BROWSER_PAIR_CACHE["data"] = copy.deepcopy(res)
        return res

    try:
        proc = _run_t3_cli(["auth", "session", "list", "--json"], timeout=8.0)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout or f"rc={proc.returncode}").strip())
        sessions = json.loads(proc.stdout or "[]")
        if not isinstance(sessions, list):
            sessions = []
    except Exception as exc:
        res = {
            "paired": False,
            "status": "unavailable",
            "t3CliFound": True,
            "error": str(exc)[:240],
            "sessionId": None,
            "label": None,
            "browser": None,
            "issuedAt": None,
            "expiresAt": None,
            "lastConnectedAt": None,
            "remainingSeconds": None,
            "daysRemaining": None,
            "mcpSessionExpiresAt": None,
            "mcpDaysRemaining": None,
        }
        with _BROWSER_PAIR_LOCK:
            _BROWSER_PAIR_CACHE["ts"] = now
            _BROWSER_PAIR_CACHE["data"] = copy.deepcopy(res)
        return res

    mcp_exp_iso, mcp_days = _extract_mcp_session_expiry(sessions, now)

    cookie_sessions = [
        s
        for s in sessions
        if isinstance(s, dict)
        and s.get("method") == "browser-session-cookie"
        and not _is_headless_browser_session(s)
    ]
    labeled = [
        s
        for s in cookie_sessions
        if isinstance(s.get("client"), dict) and s["client"].get("label") == BROWSER_PAIR_LABEL
    ]
    pool = labeled if labeled else cookie_sessions

    best: dict[str, Any] | None = None
    best_exp_ts: float = -1.0
    for s in pool:
        ts = _parse_iso_ts(s.get("expiresAt"))
        score = ts if ts is not None else 0.0
        if best is None or score > best_exp_ts:
            best = s
            best_exp_ts = score

    prev = _load_browser_pair_state()
    if best is None:
        was_paired = bool(prev.get("sessionId"))
        res = {
            "paired": False,
            "status": "expired" if was_paired else "unpaired",
            "t3CliFound": True,
            "sessionId": prev.get("sessionId") if was_paired else None,
            "label": prev.get("label") if was_paired else None,
            "browser": prev.get("browser") if was_paired else None,
            "issuedAt": prev.get("issuedAt") if was_paired else None,
            "expiresAt": prev.get("expiresAt") if was_paired else None,
            "lastConnectedAt": None,
            "remainingSeconds": 0.0 if was_paired else None,
            "daysRemaining": 0.0 if was_paired else None,
            "mcpSessionExpiresAt": mcp_exp_iso,
            "mcpDaysRemaining": mcp_days,
        }
    else:
        client = best.get("client") if isinstance(best.get("client"), dict) else {}
        exp_iso = best.get("expiresAt")
        exp_ts = _parse_iso_ts(exp_iso)
        remaining_s = (exp_ts - now) if exp_ts is not None else None
        if remaining_s is not None and remaining_s <= 0:
            status = "expired"
            paired = False
        elif remaining_s is not None and remaining_s <= BROWSER_PAIR_EXPIRY_BUFFER_S:
            status = "expiring_soon"
            paired = True
        else:
            status = "active"
            paired = True
        days_rem = round(remaining_s / 86400.0, 1) if remaining_s is not None else None
        res = {
            "paired": paired,
            "status": status,
            "t3CliFound": True,
            "sessionId": best.get("sessionId"),
            "label": client.get("label"),
            "browser": client.get("browser"),
            "issuedAt": best.get("issuedAt"),
            "expiresAt": exp_iso,
            "lastConnectedAt": best.get("lastConnectedAt"),
            "remainingSeconds": round(remaining_s, 1) if remaining_s is not None else None,
            "daysRemaining": days_rem,
            "mcpSessionExpiresAt": mcp_exp_iso,
            "mcpDaysRemaining": mcp_days,
        }
        if status == "active":
            _save_browser_pair_state(
                {
                    **res,
                    "lastPairedAt": prev.get("lastPairedAt")
                    if prev.get("sessionId") == res.get("sessionId")
                    else (res.get("issuedAt") or _now_iso()),
                }
            )

    with _BROWSER_PAIR_LOCK:
        _BROWSER_PAIR_CACHE["ts"] = now
        _BROWSER_PAIR_CACHE["data"] = copy.deepcopy(res)
    return res


def _revoke_stale_browser_pairings() -> int:
    """Best-effort revoke unused pending pairing tokens created by this plugin."""
    revoked = 0
    try:
        proc = _run_t3_cli(["auth", "pairing", "list", "--json"], timeout=8.0)
        if proc.returncode != 0:
            return 0
        items = json.loads(proc.stdout or "[]")
        if not isinstance(items, list):
            return 0
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("label") != BROWSER_PAIR_LABEL:
                continue
            pid = item.get("id")
            if not pid:
                continue
            try:
                rr = _run_t3_cli(["auth", "pairing", "revoke", str(pid)], timeout=6.0)
                if rr.returncode == 0:
                    revoked += 1
            except Exception:
                pass
    except Exception:
        pass
    return revoked


def prepare_browser_open(target_url: str | None = None, force_pair: bool = False) -> dict[str, Any]:
    """Return either a direct T3 URL (when paired) or a fresh one-time pairing URL."""
    final_target = (target_url or "").strip() or WEB_BASE_URL
    status = get_browser_pairing_status(force=True)
    if not status.get("t3CliFound"):
        raise T3LocalError(503, "未找到本机 t3 CLI，无法自动生成 T3 浏览器配对链接。")

    if not force_pair and status.get("status") == "active":
        return {
            "ok": True,
            "action": "open_direct",
            "needsPair": False,
            "targetUrl": final_target,
            "openUrl": final_target,
            "reason": "active",
            "browserSession": status,
        }

    _revoke_stale_browser_pairings()
    try:
        proc = _run_t3_cli(
            [
                "auth",
                "pairing",
                "create",
                "--ttl",
                "10m",
                "--label",
                BROWSER_PAIR_LABEL,
                "--base-url",
                WEB_BASE_URL,
                "--json",
            ],
            timeout=10.0,
        )
    except subprocess.TimeoutExpired as exc:
        raise T3LocalError(504, "调用 t3 auth pairing create 超时。") from exc

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
        raise T3LocalError(502, f"生成 T3 浏览器配对链接失败: {err[:240]}")

    try:
        created = json.loads(proc.stdout or "{}")
    except (json.JSONDecodeError, ValueError) as exc:
        raise T3LocalError(502, "解析 t3 auth pairing create 输出失败。") from exc

    pair_url = str(created.get("pairUrl") or "").strip()
    if not pair_url:
        cred = str(created.get("credential") or "").strip()
        if not cred:
            raise T3LocalError(502, "t3 auth pairing create 未返回 pairUrl 或 credential。")
        pair_url = f"{WEB_BASE_URL}/pair#token={cred}"

    invalidate_browser_pairing_cache()
    reason = "manual_repair" if force_pair else str(status.get("status") or "unpaired")
    return {
        "ok": True,
        "action": "pair_then_open",
        "needsPair": True,
        "pairUrl": pair_url,
        "pairExpiresAt": created.get("expiresAt"),
        "targetUrl": final_target,
        "openUrl": pair_url,
        "previousSessionId": status.get("sessionId"),
        "reason": reason,
        "browserSession": status,
    }
