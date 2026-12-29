"""Core library for the t3agents Hermes plugin.

Provides:
- Sync and Async Streamable-HTTP MCP clients for the local loopback T3 Code service
  (default http://127.0.0.1:3773/mcp), trust_env=False (no proxy), auto-initialize, and
  transparent session re-initialization on expiry.
- Per-profile persistent state under `$HERMES_HOME/plugin-data/t3agents/` (resolved
  dynamically from the active Hermes profile; never fixed at import time).
- Thread-safe, atomic JSON registry mapping threadIds <-> short unique task aliases,
  projects, workspace paths, bound Hermes session aliases, and TTL metadata.
- Structured parser / paginated reader for t3_thread_read(view="activity"|"messages").
"""
from __future__ import annotations

import asyncio
import contextvars
import copy
import glob
import hashlib
import inspect
import ipaddress
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlsplit


def _env_fallback_hermes_home() -> Path:
    env = os.environ.get("HERMES_HOME")
    if env:
        return Path(env)
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        return Path(local_app) / "hermes"
    return Path.home() / ".hermes"


# Per-manager / per-test profile home override. ``None`` means "resolve dynamically".
_PROFILE_HOME_OVERRIDE: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "t3agents_profile_home", default=None
)


def hermes_home() -> Path:
    """Resolve the active Hermes profile home dynamically (never cached at import time)."""
    override = _PROFILE_HOME_OVERRIDE.get()
    if override:
        return Path(override)
    try:
        from hermes_constants import get_hermes_home  # type: ignore
        return Path(get_hermes_home())
    except Exception:
        return _env_fallback_hermes_home()


def _hermes_home() -> Path:
    """Backward-compatible alias for :func:`hermes_home`."""
    return hermes_home()


def set_profile_home(home: str | Path | None):
    """Bind tool/backend calls to a specific Hermes profile home (returns a reset token)."""
    if home is None:
        return _PROFILE_HOME_OVERRIDE.set(None)
    return _PROFILE_HOME_OVERRIDE.set(str(Path(home)))


def reset_profile_home(token) -> None:
    try:
        _PROFILE_HOME_OVERRIDE.reset(token)
    except Exception:
        pass


def profile_key(home: str | Path | None = None) -> str:
    """Stable short hash identifying a Hermes profile home (no path/username leak)."""
    target = Path(home) if home else hermes_home()
    try:
        from hermes_constants import hermes_home_key  # type: ignore
        raw = str(hermes_home_key(target.resolve()))
    except Exception:
        raw = str(target.resolve())
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]


def profile_label(home: str | Path | None = None) -> str:
    """Human-safe profile label: named profile name or 'default' (never a user path)."""
    target = Path(home) if home else hermes_home()
    try:
        from hermes_constants import profile_name_for_home  # type: ignore
        name = profile_name_for_home(target)
        if name:
            return str(name)
    except Exception:
        pass
    try:
        root = Path(home) if home else hermes_home()
        if root.parent.name.lower() == "profiles":
            return root.name
    except Exception:
        pass
    return "default"


def registry_dir(home: str | Path | None = None) -> Path:
    return (Path(home) if home else hermes_home()) / "plugin-data" / "t3agents"


def registry_file(home: str | Path | None = None) -> Path:
    return registry_dir(home) / "registry.json"


def auto_token_file(home: str | Path | None = None) -> Path:
    return registry_dir(home) / "mcp-token.json"


def rpc_token_file(home: str | Path | None = None) -> Path:
    return registry_dir(home) / "rpc-token.json"


def profile_file(home: str | Path | None = None) -> Path:
    return registry_dir(home) / "profile.json"


def browser_pairing_file(home: str | Path | None = None) -> Path:
    return registry_dir(home) / "browser-pairing.json"


AUTO_TOKEN_LABEL_BASE = "hermes-t3agents-mcp"
AUTO_TOKEN_SUBJECT = "mcp-client"
AUTO_TOKEN_TTL = "30d"
AUTO_TOKEN_REFRESH_BUFFER_S = 24 * 3600
AUTO_TOKEN_SCOPES = (
    "orchestration:read",
    "orchestration:operate",
    "settings:write",
    "providers:manage",
    "source-control:write",
)
# Local T3 rejects MCP-client-subject sessions (`mcp-client`) on non-/mcp routes such as
# the `/ws` orchestration WebSocket (HTTP 401). WebSocket RPC therefore uses a separate
# non-MCP session token with a distinct subject and label.
AUTO_RPC_TOKEN_SUBJECT = "hermes-t3agents-rpc"
AUTO_RPC_TOKEN_SCOPES = (
    "orchestration:read",
    "orchestration:operate",
)
_TOKEN_LOCKS: dict[str, threading.Lock] = {}
_TOKEN_LOCKS_GUARD = threading.Lock()

_DEFAULT_MCP_URL = "http://127.0.0.1:3773/mcp"
_DEFAULT_WEB_URL = "http://127.0.0.1:3773"
URL_CONFIG_ERRORS: dict[str, str] = {}

CLIENT_NAME = "hermes-t3agents"
DEFAULT_TTL_DAYS = 14
DEFAULT_PROVIDER_ID = "pi"
DEFAULT_MODEL_ID = "magpie/group/deepseek-v4.1-flash"
DEFAULT_RUNTIME_MODE = "approval-required"
PROFILE_RUNTIME_MODES = ("full-access", "auto-accept-edits", "approval-required")
PROFILE_SETTINGS_SCHEMA = 2
SAFE_RUNTIME_MODE_PREFERENCE = ("approval-required", "auto-accept-edits", "full-access", "ask", "default")
ELEVATED_RUNTIME_MODES = frozenset({"full-access", "unrestricted", "yolo", "full_access"})
CAPABILITIES_CACHE_TTL_S = 45.0
PENDING_APPROVALS_CACHE_TTL_S = 4.0
TERMINAL_THREAD_STATUSES = frozenset({
    "completed", "complete", "done", "finished", "idle", "ready", "failed", "error",
    "cancelled", "canceled", "interrupted", "aborted", "stopped", "archived", "expired", "ended",
})
ACTIVE_THREAD_STATUSES = frozenset({
    "running", "starting", "preparing", "queued", "in_progress", "in-progress", "busy",
    "thinking", "working", "active", "streaming", "waiting",
})


class T3LocalError(Exception):
    """Domain error carrying an HTTP-friendly status_code, detail, code, and optional structured extra."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        extra: dict[str, Any] | None = None,
        *,
        code: str | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code
        self.extra: dict[str, Any] = dict(extra) if isinstance(extra, dict) else {}
        if code and "code" not in self.extra:
            self.extra["code"] = code


class AsyncTTLCache:
    """TTL cache with per-profile isolation and async singleflight loading.

    Entries are keyed by ``(profile_key(), key)`` so concurrent profiles in one
    process never observe each other's cached payloads. Concurrent ``get_or_load``
    calls for the same key and event loop share one loader task.
    """

    def __init__(self) -> None:
        self._entries: dict[tuple[str, str], tuple[float, Any]] = {}
        self._inflight: dict[tuple[int, str, str], asyncio.Task] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _profile(profile: str | None = None) -> str:
        return str(profile) if profile else profile_key()

    def _cached(self, profile: str, key: str) -> tuple[bool, Any]:
        entry = self._entries.get((profile, key))
        if entry is None:
            return False, None
        expires_at, value = entry
        if expires_at <= time.monotonic():
            self._entries.pop((profile, key), None)
            return False, None
        return True, value

    async def get_or_load(
        self,
        key: str,
        ttl: float,
        loader: Callable[[], Any],
        force: bool = False,
        *,
        profile: str | None = None,
    ) -> Any:
        """Return the cached value or run ``loader`` once (singleflight per key)."""
        prof = self._profile(profile)
        if not force:
            with self._lock:
                hit, value = self._cached(prof, key)
                if hit:
                    return value
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is None:
            result = loader()
            if inspect.isawaitable(result):
                result = await result
            with self._lock:
                self._entries[(prof, key)] = (time.monotonic() + float(ttl), result)
            return result

        inflight_key = (id(loop), prof, key)
        task: asyncio.Task | None = None
        with self._lock:
            if not force:
                hit, value = self._cached(prof, key)
                if hit:
                    return value
            existing = self._inflight.get(inflight_key)
            if existing is not None and not existing.done():
                task = existing
            else:
                async def _load() -> Any:
                    try:
                        res = loader()
                        if inspect.isawaitable(res):
                            res = await res
                        with self._lock:
                            self._entries[(prof, key)] = (time.monotonic() + float(ttl), res)
                        return res
                    finally:
                        with self._lock:
                            current = self._inflight.get(inflight_key)
                            if current is asyncio.current_task():
                                self._inflight.pop(inflight_key, None)

                task = loop.create_task(_load())
                self._inflight[inflight_key] = task
        if task is None:
            raise T3LocalError(500, "AsyncTTLCache failed to schedule loader.", code="cache_load_failed")
        return await asyncio.shield(task)

    def invalidate_prefix(self, profile: str | None = None) -> int:
        """Drop cached entries for one profile (defaults to the active profile)."""
        prof = self._profile(profile)
        with self._lock:
            keys = [k for k in self._entries if k[0] == prof]
            for k in keys:
                self._entries.pop(k, None)
        return len(keys)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


def validate_loopback_url(
    raw: str,
    *,
    name: str,
    allow_path: bool = True,
    allow_fragment: bool = False,
) -> str:
    """Validate and normalize an endpoint URL; only loopback http(s) endpoints are accepted.

    Query strings are never accepted. URL fragments are rejected unless ``allow_fragment=True``
    (used for the local browser pairing link ``#token=...``), in which case the fragment must be
    a single safe ``token=<value>`` pair without whitespace or control characters.
    """
    value = str(raw or "").strip()
    if not value:
        raise T3LocalError(400, f"Invalid {name}: empty URL", code="invalid_endpoint")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise T3LocalError(400, f"Invalid {name}: {exc}", code="invalid_endpoint") from exc
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise T3LocalError(
            400,
            f"Invalid {name}: only http/https loopback URLs are allowed",
            code="invalid_endpoint",
        )
    if parts.username is not None or parts.password is not None:
        raise T3LocalError(
            400,
            f"Invalid {name}: credentials in URLs are not allowed",
            code="invalid_endpoint",
        )
    if parts.query:
        raise T3LocalError(
            400,
            f"Invalid {name}: query strings are not allowed",
            code="invalid_endpoint",
        )
    fragment = parts.fragment or ""
    if fragment:
        if not allow_fragment:
            raise T3LocalError(
                400,
                f"Invalid {name}: URL fragments are not allowed",
                code="invalid_endpoint",
            )
        if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in fragment):
            raise T3LocalError(
                400,
                f"Invalid {name}: URL fragment contains unsafe characters",
                code="invalid_endpoint",
            )
        if not fragment.startswith("token=") or len(fragment) <= len("token="):
            raise T3LocalError(
                400,
                f"Invalid {name}: URL fragment must be a token=... value",
                code="invalid_endpoint",
            )
        if "&" in fragment or "#" in fragment:
            raise T3LocalError(
                400,
                f"Invalid {name}: URL fragment must contain a single token value",
                code="invalid_endpoint",
            )
    host = (parts.hostname or "").strip().lower()
    if not host:
        raise T3LocalError(400, f"Invalid {name}: missing host", code="invalid_endpoint")
    is_loopback = host == "localhost"
    if not is_loopback:
        try:
            is_loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_loopback = False
    if not is_loopback:
        raise T3LocalError(
            400,
            f"Invalid {name}: only loopback hosts are allowed (127.0.0.0/8, ::1, localhost)",
            code="invalid_endpoint",
        )
    if port is not None and not (1 <= port <= 65535):
        raise T3LocalError(400, f"Invalid {name}: port out of range", code="invalid_endpoint")
    host_part = f"[{host}]" if ":" in host else host
    netloc = f"{host_part}:{port}" if port is not None else host_part
    path = parts.path or ""
    if not allow_path:
        path = ""
    if len(path) > 1:
        path = path.rstrip("/")
    suffix = f"#{fragment}" if fragment else ""
    return f"{scheme}://{netloc}{path}{suffix}"


def _resolve_env_endpoint(label: str, names: tuple[str, ...], default: str) -> tuple[str, str | None]:
    for name in names:
        raw = os.environ.get(name)
        if raw is not None and str(raw).strip():
            try:
                url = validate_loopback_url(str(raw).strip(), name=name)
                URL_CONFIG_ERRORS.pop(label, None)
                return url, None
            except T3LocalError as exc:
                URL_CONFIG_ERRORS[label] = exc.detail
                return default, exc.detail
    URL_CONFIG_ERRORS.pop(label, None)
    return default, None


def endpoint_config() -> dict[str, Any]:
    """Resolve loopback endpoint config without raising (for status/disclosure responses)."""
    mcp_value, mcp_err = _resolve_env_endpoint(
        "mcp", ("T3AGENTS_MCP_URL", "T3_LOCAL_MCP_URL"), _DEFAULT_MCP_URL
    )
    web_value, web_err = _resolve_env_endpoint(
        "web", ("T3AGENTS_WEB_URL", "T3_LOCAL_WEB_URL"), _DEFAULT_WEB_URL
    )
    errors = {k: v for k, v in (("mcp", mcp_err), ("web", web_err)) if v}
    return {
        "mcpUrl": mcp_value,
        "webBaseUrl": web_value,
        "errors": errors,
        "configurationError": "; ".join(errors.values()) if errors else None,
    }


def mcp_url() -> str:
    cfg = endpoint_config()
    err = cfg["errors"].get("mcp")
    if err:
        raise T3LocalError(400, err, code="invalid_endpoint")
    return str(cfg["mcpUrl"])


def web_base_url() -> str:
    cfg = endpoint_config()
    err = cfg["errors"].get("web")
    if err:
        raise T3LocalError(400, err, code="invalid_endpoint")
    return str(cfg["webBaseUrl"])


def __getattr__(name: str):
    # Dynamic compatibility attributes (never import-time-frozen profile paths or endpoints).
    if name == "MCP_URL":
        return mcp_url()
    if name == "WEB_BASE_URL":
        return web_base_url()
    if name in ("HERMES_HOME", "REGISTRY_DIR", "REGISTRY_FILE", "AUTO_TOKEN_FILE"):
        mapping = {
            "HERMES_HOME": hermes_home,
            "REGISTRY_DIR": registry_dir,
            "REGISTRY_FILE": registry_file,
            "AUTO_TOKEN_FILE": auto_token_file,
        }
        return mapping[name]()
    raise AttributeError(name)


def _auto_token_label(home: str | Path | None = None) -> str:
    if profile_label(home) == "default":
        return AUTO_TOKEN_LABEL_BASE
    return f"{AUTO_TOKEN_LABEL_BASE}-{profile_key(home)}"


def _rpc_token_label(home: str | Path | None = None) -> str:
    return f"{_auto_token_label(home)}-rpc"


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
    base = web_base_url()
    if not thread_id:
        return base
    env_id = _t3_environment_id()
    encoded = quote(thread_id, safe="")
    if env_id:
        return f"{base}/{env_id}/{encoded}"
    return f"{base}/{encoded}"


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


def _read_secret_token() -> str | None:
    """Read the optional profile-scoped ``T3AGENTS_TOKEN`` secret via Hermes public get_secret."""
    try:
        import agent.secret_scope as secret_scope  # type: ignore

        value = secret_scope.get_secret("T3AGENTS_TOKEN")
        if isinstance(value, str) and value.strip():
            return value.strip()
    except Exception:
        pass
    return None


def _is_token_expiring_soon(data: dict[str, Any], buffer_s: float = AUTO_TOKEN_REFRESH_BUFFER_S) -> bool:
    exp = _token_expiry_ts(data)
    if exp is None:
        return False
    return exp < time.time() + buffer_s


def _token_lock() -> threading.Lock:
    key = str(auto_token_file().resolve())
    with _TOKEN_LOCKS_GUARD:
        lock = _TOKEN_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _TOKEN_LOCKS[key] = lock
        return lock


def _save_auto_token(payload: dict[str, Any]) -> None:
    _save_token_file(auto_token_file(), payload)


def _save_token_file(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _revoke_tokens_by_label(label: str) -> int:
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
            if client.get("label") != label:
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


def _revoke_stale_auto_tokens() -> int:
    """Best-effort revoke previous plugin-managed bearer sessions for this profile label only."""
    return _revoke_tokens_by_label(_auto_token_label())


def _revoke_stale_rpc_tokens() -> int:
    """Best-effort revoke previous plugin-managed WebSocket RPC sessions for this profile only."""
    return _revoke_tokens_by_label(_rpc_token_label())


def _issue_scoped_local_token(
    *,
    label: str,
    subject: str,
    scopes: tuple[str, ...],
    token_path: Path,
    revoke_stale,
) -> dict[str, Any]:
    cli = find_t3_cli()
    if not cli:
        raise T3LocalError(
            401,
            "Local t3 CLI not found. Install T3 Code CLI (https://t3.codes) or set T3AGENTS_TOKEN.",
            code="t3_cli_missing",
        )
    revoke_stale()
    args = [
        "auth",
        "session",
        "issue",
        "--ttl",
        AUTO_TOKEN_TTL,
        "--label",
        label,
        "--subject",
        subject,
        "--json",
    ]
    for scope in scopes:
        args.extend(["--scope", scope])
    try:
        proc = _run_t3_cli(args, timeout=12.0)
    except subprocess.TimeoutExpired as exc:
        raise T3LocalError(504, "Timed out issuing a local T3 bearer token.", code="token_issue_timeout") from exc
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
        raise T3LocalError(
            401,
            f"Failed to issue a local T3 bearer token: {err[:240]}",
            code="token_issue_failed",
        )
    try:
        issued = json.loads(proc.stdout or "{}")
    except (json.JSONDecodeError, ValueError) as exc:
        raise T3LocalError(
            502, "Failed to parse t3 auth session issue output.", code="token_issue_parse_failed"
        ) from exc
    tok = str(issued.get("token") or issued.get("accessToken") or issued.get("access_token") or "").strip()
    if not tok:
        raise T3LocalError(502, "t3 auth session issue did not return a token.", code="token_issue_empty")
    exp_iso = issued.get("expiresAt")
    exp_ts = _parse_iso_ts(exp_iso) if isinstance(exp_iso, str) else None
    issued_scopes = issued.get("scopes") if isinstance(issued.get("scopes"), list) else list(scopes)
    record = {
        "access_token": tok,
        "token_type": "Bearer",
        "session_id": issued.get("sessionId"),
        "subject": issued.get("subject") or subject,
        "scope": " ".join(str(s) for s in issued_scopes),
        "issued_at": issued.get("issuedAt") or _now_iso(),
        "expires_at": exp_ts,
        "expiresAt": exp_iso,
        "label": label,
        "source": "auto",
    }
    try:
        _save_token_file(token_path, record)
    except OSError:
        pass
    invalidate_browser_pairing_cache()
    return record


def _issue_auto_token() -> dict[str, Any]:
    """Mint a 30-day scoped bearer access token via the local ``t3`` CLI for this profile."""
    return _issue_scoped_local_token(
        label=_auto_token_label(),
        subject=AUTO_TOKEN_SUBJECT,
        scopes=AUTO_TOKEN_SCOPES,
        token_path=auto_token_file(),
        revoke_stale=_revoke_stale_auto_tokens,
    )


def _issue_rpc_token() -> dict[str, Any]:
    """Mint a 30-day non-MCP bearer token accepted by local T3's WebSocket RPC route."""
    return _issue_scoped_local_token(
        label=_rpc_token_label(),
        subject=AUTO_RPC_TOKEN_SUBJECT,
        scopes=AUTO_RPC_TOKEN_SCOPES,
        token_path=rpc_token_file(),
        revoke_stale=_revoke_stale_rpc_tokens,
    )


def ensure_rpc_token(force_refresh: bool = False, *, allow_issue: bool = True) -> dict[str, Any]:
    """Return a valid local T3 bearer token accepted on the ``/ws`` orchestration route.

    Local T3 only accepts MCP-client sessions on ``/mcp``; WebSocket RPC needs a normal
    bearer session token (no ``mcp-client`` subject). This is issued separately from the
    MCP token via ``t3 auth session issue``.
    """
    with _token_lock():
        fallback_soon: dict[str, Any] | None = None
        if not force_refresh:
            rpc_tok = _read_token_file(rpc_token_file(), "auto-rpc", check_expiry=True)
            if rpc_tok is not None:
                if not _is_token_expiring_soon(rpc_tok):
                    return rpc_tok
                fallback_soon = rpc_tok
        if allow_issue and find_t3_cli():
            try:
                return _issue_rpc_token()
            except T3LocalError:
                if fallback_soon is not None:
                    return fallback_soon
                raise
        if fallback_soon is not None:
            return fallback_soon
        if find_t3_cli():
            raise T3LocalError(
                401,
                "No local T3 RPC token yet. Retry the request.",
                code="rpc_token_missing",
            )
        return ensure_token(force_refresh=force_refresh, allow_issue=allow_issue)


def ensure_token(force_refresh: bool = False, *, allow_issue: bool = True) -> dict[str, Any]:
    """Return a valid local T3 bearer token: profile secret -> auto-issued via t3 CLI -> cached auto token.

    Never reads Hermes MCP credential files, .env files, or other tools' token stores.
    """
    with _token_lock():
        fallback_soon: dict[str, Any] | None = None
        if not force_refresh:
            secret = _read_secret_token()
            if secret:
                return {"access_token": secret, "token_type": "Bearer", "source": "secret"}
            auto_tok = _read_token_file(auto_token_file(), "auto", check_expiry=True)
            if auto_tok is not None:
                if not _is_token_expiring_soon(auto_tok):
                    return auto_tok
                fallback_soon = auto_tok

        if allow_issue and find_t3_cli():
            try:
                return _issue_auto_token()
            except T3LocalError:
                if fallback_soon is not None:
                    return fallback_soon
                secret = _read_secret_token()
                if secret:
                    return {"access_token": secret, "token_type": "Bearer", "source": "secret"}
                raise

        if fallback_soon is not None:
            return fallback_soon

        secret = _read_secret_token()
        if secret:
            return {"access_token": secret, "token_type": "Bearer", "source": "secret"}

        if find_t3_cli():
            raise T3LocalError(
                401,
                "No local T3 token yet. Retry or set the optional T3AGENTS_TOKEN secret.",
                code="token_missing",
            )
        raise T3LocalError(
            401,
            "Local T3 CLI not found and no T3AGENTS_TOKEN secret configured. Install T3 Code CLI (https://t3.codes).",
            code="t3_cli_missing",
        )


def load_token(check_expiry: bool = True, *, auto_issue: bool = True) -> dict[str, Any]:
    if auto_issue and check_expiry:
        return ensure_token(force_refresh=False, allow_issue=True)
    secret = _read_secret_token()
    if secret:
        return {"access_token": secret, "token_type": "Bearer", "source": "secret"}
    tok = _read_token_file(auto_token_file(), "auto", check_expiry=check_expiry)
    if tok is not None:
        return tok
    if find_t3_cli():
        raise T3LocalError(401, "No local T3 token acquired yet.", code="token_missing")
    raise T3LocalError(
        401,
        "No local T3 token and no local t3 CLI found.",
        code="t3_cli_missing",
    )


def token_status() -> dict[str, Any]:
    cli_found = bool(find_t3_cli())
    path = auto_token_file()
    auto_exists = path.exists()
    secret = _read_secret_token()
    if secret:
        return {
            "exists": True,
            "ok": True,
            "error": None,
            "errorCode": None,
            "expiresAt": None,
            "source": "secret",
            "t3CliFound": cli_found,
            "autoAuthSupported": cli_found,
        }
    tok = _read_token_file(path, "auto", check_expiry=True)
    if tok is not None:
        return {
            "exists": True,
            "ok": True,
            "error": None,
            "errorCode": None,
            "expiresAt": tok.get("expires_at"),
            "source": "auto",
            "t3CliFound": cli_found,
            "autoAuthSupported": cli_found,
        }
    exists = auto_exists
    if cli_found and not exists:
        err, code = "No local T3 token yet (auto-issued on use).", "token_missing"
    elif cli_found and exists:
        err, code = "Local T3 token expired (auto-renewed on use).", "token_expired"
    else:
        err, code = "Local T3 CLI not found. Install t3 (https://t3.codes) or set T3AGENTS_TOKEN.", "t3_cli_missing"
    return {
        "exists": exists,
        "ok": False,
        "error": err,
        "errorCode": code,
        "expiresAt": None,
        "source": None,
        "t3CliFound": cli_found,
        "autoAuthSupported": cli_found,
    }


def is_t3_service_reachable(timeout: float = 1.5) -> bool:
    """Fast TCP probe to check whether the local loopback T3 Code server is listening."""
    try:
        parsed = urlsplit(mcp_url())
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def ensure_t3_service_and_auth(*, apply_cli_sync: bool = False) -> dict[str, Any]:
    """Ensure the local T3 service is running and a valid token exists.

    CLI discovery is read-only unless the caller explicitly opts into applying detected
    CLIs (``apply_cli_sync=True`` + an explicit UI confirmation), and even then only
    through :func:`apply_detected_clis`.
    """
    cli = find_t3_cli()
    if not cli:
        return {
            "ok": False,
            "t3CliFound": False,
            "serviceRunning": False,
            "startedService": False,
            "tokenOk": False,
            "tokenSource": None,
            "newlyEnabled": [],
            "pendingEnable": [],
            "error": "Local T3 CLI not found. Install https://t3.codes and retry.",
            "errorCode": "t3_cli_missing",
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
    tok_code = None
    try:
        tok = ensure_token(force_refresh=False, allow_issue=True)
        tok_ok = bool(tok.get("access_token"))
        tok_src = tok.get("source")
    except Exception as exc:
        tok_err = str(exc)
        tok_code = getattr(exc, "code", None)

    newly_enabled: list[str] = []
    pending_enable: list[str] = []
    try:
        scan = discover_and_sync_local_clis(auto_enable=False, force=True)
        newly_enabled = list(scan.get("newlyEnabled") or [])
        pending_enable = list(scan.get("pendingEnable") or [])
    except Exception:
        pass

    err = None
    err_code = None
    if not running:
        err = "Tried to start the local T3 service but it is not listening yet. Run `t3 service status` or `t3 service install`."
        err_code = "service_not_running"
    elif not tok_ok:
        err = tok_err or "Unable to issue a local T3 bearer token."
        err_code = tok_code or "token_missing"

    return {
        "ok": bool(running and tok_ok),
        "t3CliFound": True,
        "serviceRunning": running,
        "startedService": started_service,
        "tokenOk": tok_ok,
        "tokenSource": tok_src,
        "newlyEnabled": newly_enabled,
        "pendingEnable": pending_enable,
        "error": err,
        "errorCode": err_code,
    }


def _parse_rpc_response(status_code: int, text: str) -> dict[str, Any]:
    if status_code == 401:
        raise T3LocalError(
            401,
            "Local T3 rejected the bearer token (401). It will be renewed automatically when possible.",
            code="t3_unauthorized",
        )
    if status_code == 404:
        raise T3LocalError(502, "Local T3 MCP session expired and reconnect failed (404).", code="t3_session_expired")
    if status_code != 200:
        raise T3LocalError(502, f"Local T3 HTTP {status_code}: {text[:300]}", code="t3_http_error")

    data: dict[str, Any] | None = None
    if text.startswith("event:") or "\ndata:" in text or text.startswith("data:"):
        for line in text.splitlines():
            if line.startswith("data:"):
                payload_str = line[5:].strip()
                if payload_str:
                    data = json.loads(payload_str)
                    break
        if data is None:
            raise T3LocalError(502, "Local T3 SSE response is missing a data line.", code="t3_sse_invalid")
    else:
        data = json.loads(text)

    if not isinstance(data, dict):
        raise T3LocalError(502, "Local T3 returned a non-JSON-object response.", code="t3_invalid_response")
    if "error" in data:
        err = data["error"]
        msg = err.get("message", err) if isinstance(err, dict) else str(err)
        raise T3LocalError(502, f"Local T3 RPC error: {msg}", code="t3_rpc_error")
    return data.get("result") or {}


def _extract_tool_result(result: dict[str, Any]) -> dict[str, Any]:
    content = result.get("content") or []
    raw = "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    if result.get("isError"):
        raise T3LocalError(502, raw or "Local T3 tool execution returned an error.", code="t3_tool_error")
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
        self._token_cache: tuple[str, str, float] | None = None

    def _get_client(self):
        import httpx
        if self._client is None:
            self._client = httpx.Client(timeout=httpx.Timeout(60.0, read=60.0), trust_env=False)
        return self._client

    def _cached_token(self, *, force: bool = False) -> str:
        prof = profile_key()
        now = time.monotonic()
        cached = self._token_cache
        if not force and cached is not None and cached[0] == prof and now - cached[2] < 5.0:
            return cached[1]
        token = ensure_token(force_refresh=force)["access_token"]
        self._token_cache = (prof, token, time.monotonic())
        return token

    def _initialize(self, token: str) -> str:
        url = mcp_url()
        c = self._get_client()
        headers = _make_headers(token)
        try:
            resp = c.post(
                url,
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
            raise T3LocalError(503, f"Unable to connect to local T3 service ({url}): {exc}", code="t3_unreachable") from exc

        if resp.status_code == 401:
            raise T3LocalError(401, "Local T3 rejected the bearer token (401).", code="t3_unauthorized")
        if resp.status_code != 200:
            raise T3LocalError(502, f"T3 initialize HTTP {resp.status_code}: {resp.text[:200]}", code="t3_http_error")

        sid = resp.headers.get("mcp-session-id")
        if not sid:
            raise T3LocalError(502, "T3 did not return MCP-Session-Id.", code="t3_session_missing")
        self._session_id = sid
        try:
            c.post(
                url,
                headers=_make_headers(token, sid),
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
        except Exception:
            pass
        self._init_done = True
        return sid

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
        """Call one MCP tool while holding the session lock only around init/reconnect.

        Long-running tools such as ``t3_thread_wait`` keep the HTTP request outside the
        lock so the pre_tool_call hook and other plugin calls are never blocked behind a
        (up to 45s) wait.
        """
        url = mcp_url()
        with self._lock:
            tok = self._cached_token()
            c = self._get_client()
            if not self._init_done:
                try:
                    self._initialize(tok)
                except T3LocalError as exc:
                    if exc.status_code == 401 and find_t3_cli():
                        tok = self._cached_token(force=True)
                        self._init_done = False
                        self._session_id = None
                        self._initialize(tok)
                    else:
                        raise
            session_id = self._session_id

        payload = {
            "jsonrpc": "2.0",
            "id": int(time.time() * 1000) % 1_000_000,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }
        try:
            resp = c.post(url, headers=_make_headers(tok, session_id), json=payload, timeout=timeout)
        except Exception as exc:
            raise T3LocalError(503, f"Local T3 call failed ({name}): {exc}", code="t3_unreachable") from exc

        if resp.status_code == 401 and find_t3_cli():
            with self._lock:
                tok = self._cached_token(force=True)
                self._init_done = False
                self._session_id = None
                self._initialize(tok)
                session_id = self._session_id
            try:
                resp = c.post(url, headers=_make_headers(tok, session_id), json=payload, timeout=timeout)
            except Exception as exc:
                raise T3LocalError(503, f"Local T3 call failed after token renewal ({name}): {exc}", code="t3_unreachable") from exc
        elif resp.status_code == 404 or (resp.status_code == 400 and "Session" in resp.text):
            with self._lock:
                self._initialize(tok)
                session_id = self._session_id
            try:
                resp = c.post(url, headers=_make_headers(tok, session_id), json=payload, timeout=timeout)
            except Exception as exc:
                raise T3LocalError(503, f"Local T3 call failed after reconnect ({name}): {exc}", code="t3_unreachable") from exc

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
        self._token_cache: tuple[str, str, float] | None = None

    async def _cached_token(self, *, force: bool = False) -> str:
        prof = profile_key()
        now = time.monotonic()
        cached = self._token_cache
        if not force and cached is not None and cached[0] == prof and now - cached[2] < 5.0:
            return cached[1]
        token = (await asyncio.to_thread(ensure_token, force))["access_token"]
        self._token_cache = (prof, token, time.monotonic())
        return token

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
        url = mcp_url()
        c = self._get_client()
        headers = _make_headers(token)
        try:
            resp = await c.post(
                url,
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
            raise T3LocalError(503, f"Unable to connect to local T3 service ({url}): {exc}", code="t3_unreachable") from exc

        if resp.status_code == 401:
            raise T3LocalError(401, "Local T3 rejected the bearer token (401).", code="t3_unauthorized")
        if resp.status_code != 200:
            raise T3LocalError(502, f"T3 initialize HTTP {resp.status_code}: {resp.text[:200]}", code="t3_http_error")

        sid = resp.headers.get("mcp-session-id")
        if not sid:
            raise T3LocalError(502, "T3 did not return MCP-Session-Id.", code="t3_session_missing")
        self._session_id = sid
        try:
            await c.post(
                url,
                headers=_make_headers(token, sid),
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
        except Exception:
            pass
        self._init_done = True
        return sid

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
        url = mcp_url()
        tok = await self._cached_token()
        async with self._get_lock():
            c = self._get_client()
            if not self._init_done:
                try:
                    await self._initialize(tok)
                except T3LocalError as exc:
                    if exc.status_code == 401 and find_t3_cli():
                        tok = await self._cached_token(force=True)
                        self._init_done = False
                        self._session_id = None
                        await self._initialize(tok)
                    else:
                        raise
            session_id = self._session_id

        payload = {
            "jsonrpc": "2.0",
            "id": int(time.time() * 1000) % 1_000_000,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }
        try:
            resp = await c.post(url, headers=_make_headers(tok, session_id), json=payload, timeout=timeout)
        except Exception as exc:
            raise T3LocalError(503, f"Local T3 call failed ({name}): {exc}", code="t3_unreachable") from exc

        if resp.status_code == 401 and find_t3_cli():
            tok = await self._cached_token(force=True)
            async with self._get_lock():
                self._init_done = False
                self._session_id = None
                await self._initialize(tok)
                session_id = self._session_id
            try:
                resp = await c.post(url, headers=_make_headers(tok, session_id), json=payload, timeout=timeout)
            except Exception as exc:
                raise T3LocalError(503, f"Local T3 call failed after token renewal ({name}): {exc}", code="t3_unreachable") from exc
        elif resp.status_code == 404 or (resp.status_code == 400 and "Session" in resp.text):
            async with self._get_lock():
                await self._initialize(tok)
                session_id = self._session_id
            try:
                resp = await c.post(url, headers=_make_headers(tok, session_id), json=payload, timeout=timeout)
            except Exception as exc:
                raise T3LocalError(503, f"Local T3 call failed after reconnect ({name}): {exc}", code="t3_unreachable") from exc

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


_CAPS_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_CAPS_CACHE_LOCK = threading.RLock()


def _capabilities_cache_key() -> tuple[str, str]:
    return (mcp_url(), profile_key())


def invalidate_capabilities_cache(profile: str | None = None) -> int:
    """Drop cached orchestrator_capabilities entries (all profiles or one profile key)."""
    with _CAPS_CACHE_LOCK:
        keys = [k for k in _CAPS_CACHE if profile is None or k[1] == profile]
        for k in keys:
            _CAPS_CACHE.pop(k, None)
        return len(keys)


def get_cached_capabilities_sync(timeout: float = 15.0, force: bool = False) -> dict[str, Any]:
    """Return orchestrator_capabilities through a 45s per-(endpoint, profile) TTL cache."""
    key = _capabilities_cache_key()
    now = time.monotonic()
    stale_entry: tuple[float, dict[str, Any]] | None = None
    with _CAPS_CACHE_LOCK:
        entry = _CAPS_CACHE.get(key)
        if entry is not None:
            if not force and entry[0] > now:
                return copy.deepcopy(entry[1])
            if (now - entry[0]) <= 300.0:
                stale_entry = entry
    try:
        caps = call_tool_sync("orchestrator_capabilities", {}, timeout=timeout)
    except Exception:
        if not force and stale_entry is not None:
            return copy.deepcopy(stale_entry[1])
        raise
    if isinstance(caps, dict):
        with _CAPS_CACHE_LOCK:
            _CAPS_CACHE[key] = (time.monotonic() + CAPABILITIES_CACHE_TTL_S, copy.deepcopy(caps))
        return copy.deepcopy(caps)
    return caps


async def get_cached_capabilities_async(timeout: float = 15.0, force: bool = False) -> dict[str, Any]:
    """Async variant of :func:`get_cached_capabilities_sync` sharing the same TTL cache."""
    key = _capabilities_cache_key()
    now = time.monotonic()
    stale_entry: tuple[float, dict[str, Any]] | None = None
    with _CAPS_CACHE_LOCK:
        entry = _CAPS_CACHE.get(key)
        if entry is not None:
            if not force and entry[0] > now:
                return copy.deepcopy(entry[1])
            if (now - entry[0]) <= 300.0:
                stale_entry = entry
    try:
        caps = await call_tool_async("orchestrator_capabilities", {}, timeout=timeout)
    except Exception:
        if not force and stale_entry is not None:
            return copy.deepcopy(stale_entry[1])
        raise
    if isinstance(caps, dict):
        with _CAPS_CACHE_LOCK:
            _CAPS_CACHE[key] = (time.monotonic() + CAPABILITIES_CACHE_TTL_S, copy.deepcopy(caps))
        return copy.deepcopy(caps)
    return caps


def ws_base_url() -> str:
    """Derive the loopback WebSocket RPC endpoint from web_base_url()."""
    base = web_base_url()
    if base.startswith("https://"):
        return "wss://" + base[len("https://"):] + "/ws?orchestrationProtocol=2"
    return "ws://" + base[len("http://"):] + "/ws?orchestrationProtocol=2"


async def call_ws_rpc_async(
    tag: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: float = 10.0,
) -> Any:
    """Execute a single Effect RPC request over local T3's loopback WebSocket."""
    try:
        import websockets  # type: ignore
    except Exception as exc:
        raise T3LocalError(
            501,
            f"WebSocket client library is unavailable: {exc}",
            code="ws_unavailable",
        ) from exc

    url = ws_base_url()
    req_id = f"t3a-{uuid.uuid4().hex[:12]}"
    frame = json.dumps({
        "_tag": "Request",
        "id": req_id,
        "tag": tag,
        "payload": payload if payload is not None else {},
        "headers": [],
    })

    last_exc: Exception | None = None
    for attempt in range(2):
        tok_info = await asyncio.to_thread(ensure_rpc_token, attempt > 0)
        tok = tok_info["access_token"]
        try:
            async with websockets.connect(
                url,
                additional_headers={"Authorization": f"Bearer {tok}"},
                open_timeout=min(timeout, 5.0),
                close_timeout=2.0,
            ) as ws:
                await ws.send(frame)
                deadline = time.monotonic() + timeout
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise T3LocalError(504, f"Local T3 WS RPC '{tag}' timed out.", code="t3_ws_timeout")
                    raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                    if isinstance(raw, bytes):
                        raw = raw.decode("utf-8", errors="replace")
                    try:
                        msg = json.loads(raw)
                    except Exception:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    if str(msg.get("requestId") or "") != req_id:
                        continue
                    if msg.get("_tag") == "Exit":
                        exit_obj = msg.get("exit") or {}
                        if exit_obj.get("_tag") == "Success":
                            return exit_obj.get("value")
                        cause = exit_obj.get("cause") or exit_obj
                        raise T3LocalError(
                            502,
                            f"Local T3 WS RPC '{tag}' failed: {str(cause)[:240]}",
                            code="t3_ws_rpc_error",
                        )
        except T3LocalError:
            raise
        except Exception as exc:
            last_exc = exc
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status == 401 and attempt == 0 and find_t3_cli():
                continue
            raise T3LocalError(
                502,
                f"Local T3 WS RPC '{tag}' failed: {exc}",
                code="t3_ws_error",
            ) from exc
    raise T3LocalError(502, f"Local T3 WS RPC '{tag}' failed: {last_exc}", code="t3_ws_error")


async def set_thread_runtime_mode_async(
    thread_id: str,
    runtime_mode: str,
    *,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Update an existing thread's runtimeMode via T3's orchestration.dispatchCommand WS RPC."""
    tid = str(thread_id or "").strip()
    if not tid:
        raise T3LocalError(400, "threadId is required.", code="thread_id_required")
    norm_mode = _normalize_runtime_mode(runtime_mode)
    if norm_mode not in PROFILE_RUNTIME_MODES:
        raise T3LocalError(
            400,
            f"Unsupported runtimeMode '{runtime_mode}'. Supported: {', '.join(PROFILE_RUNTIME_MODES)}.",
            code="unsupported_runtime_mode",
            extra={"supported": list(PROFILE_RUNTIME_MODES)},
        )
    res = await call_ws_rpc_async(
        "orchestration.dispatchCommand",
        {
            "type": "thread.runtime-mode.set",
            "commandId": str(uuid.uuid4()),
            "threadId": tid,
            "runtimeMode": norm_mode,
        },
        timeout=timeout,
    )
    return {"threadId": tid, "runtimeMode": norm_mode, "result": res}


async def delete_thread_async(
    thread_id: str,
    *,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Permanently delete a thread in local T3 via orchestration.dispatchCommand (thread.delete)."""
    tid = str(thread_id or "").strip()
    if not tid:
        raise T3LocalError(400, "threadId is required.", code="thread_id_required")
    res = await call_ws_rpc_async(
        "orchestration.dispatchCommand",
        {
            "type": "thread.delete",
            "commandId": str(uuid.uuid4()),
            "threadId": tid,
        },
        timeout=timeout,
    )
    return {"threadId": tid, "deleted": True, "result": res}


def delete_thread(thread_id: str, *, timeout: float = 10.0) -> dict[str, Any]:
    """Synchronous wrapper for delete_thread_async."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(delete_thread_async(thread_id, timeout=timeout))
    result_box: dict[str, Any] = {}
    error_box: list[BaseException] = []

    def _runner() -> None:
        try:
            result_box["value"] = asyncio.run(delete_thread_async(thread_id, timeout=timeout))
        except BaseException as exc:
            error_box.append(exc)

    t = threading.Thread(target=_runner, daemon=True)
    t.start()
    t.join(timeout=max(timeout + 5.0, 15.0))
    if error_box:
        raise error_box[0]
    if "value" not in result_box:
        raise T3LocalError(504, "Timed out deleting local T3 thread.", code="t3_ws_timeout")
    return result_box["value"]


def set_thread_runtime_mode(
    thread_id: str,
    runtime_mode: str,
    *,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Synchronous wrapper for set_thread_runtime_mode_async."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(set_thread_runtime_mode_async(thread_id, runtime_mode, timeout=timeout))
    # Running inside an active event loop: run in a dedicated worker thread.
    result_box: dict[str, Any] = {}
    error_box: list[BaseException] = []

    def _runner() -> None:
        try:
            result_box["value"] = asyncio.run(
                set_thread_runtime_mode_async(thread_id, runtime_mode, timeout=timeout)
            )
        except BaseException as exc:
            error_box.append(exc)

    th = threading.Thread(target=_runner, daemon=True)
    th.start()
    th.join(timeout=timeout + 2.0)
    if error_box:
        raise error_box[0]
    if "value" not in result_box:
        raise T3LocalError(504, "Timed out updating thread runtimeMode.", code="t3_ws_timeout")
    return result_box["value"]


# ---------------------------------------------------------------------------
# WS RPC launch/send fallback (bypass MCP caller runtimeMode ceiling, Issue #20)
# ---------------------------------------------------------------------------

def _run_coro_sync(coro_factory, *, timeout: float = 30.0) -> Any:
    """Run an async helper from sync plugin code (safe inside or outside an event loop)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro_factory())
    result_box: dict[str, Any] = {}
    error_box: list[BaseException] = []

    def _runner() -> None:
        try:
            result_box["value"] = asyncio.run(coro_factory())
        except BaseException as exc:
            error_box.append(exc)

    th = threading.Thread(target=_runner, daemon=True)
    th.start()
    th.join(timeout=timeout + 5.0)
    if error_box:
        raise error_box[0]
    if "value" not in result_box:
        raise T3LocalError(504, "Timed out calling local T3 WS RPC.", code="t3_ws_timeout")
    return result_box["value"]


def is_runtime_mode_escalation(exc: Exception) -> bool:
    """Return True when T3 refused a launch/send because the MCP caller has a narrower mode ceiling."""
    text = str(getattr(exc, "detail", None) or exc or "").lower()
    return any(
        marker in text
        for marker in (
            "runtime_mode_escalation_denied",
            "broader than parent mode",
            "above this caller",
            "runtime mode ceiling",
            "runtimemodeceiling",
        )
    )


def _dispatch_mode_for_send(mode: str) -> dict[str, Any]:
    m = (mode or "auto").strip().lower()
    if m == "queue":
        return {"dispatchMode": {"type": "queue_after_active"}}
    if m == "steer":
        return {"dispatchMode": {"type": "start_immediately"}, "deliveryIntent": "steer"}
    if m == "restart":
        return {"dispatchMode": {"type": "start_immediately"}, "deliveryIntent": "restart"}
    return {"dispatchMode": {"type": "start_immediately"}, "deliveryIntent": "auto"}


async def send_thread_message_protocol_async(
    thread_id: str,
    message: str,
    mode: str = "auto",
    *,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Send a message to a thread via WS RPC message.dispatch (works even for full-access threads)."""
    tid = str(thread_id or "").strip()
    text = str(message or "")
    if not tid or not text:
        raise T3LocalError(400, "threadId and message are required.", code="thread_and_message_required")
    payload: dict[str, Any] = {
        "type": "message.dispatch",
        "commandId": str(uuid.uuid4()),
        "createdBy": "user",
        "creationSource": "web",
        "threadId": tid,
        "messageId": str(uuid.uuid4()),
        "text": text,
        "attachments": [],
    }
    payload.update(_dispatch_mode_for_send(mode))
    res = await call_ws_rpc_async("orchestration.dispatchCommand", payload, timeout=timeout)
    return {"threadId": tid, "mode": (mode or "auto").strip().lower(), "via": "ws-rpc", "result": res}


async def send_thread_message_async(
    thread_id: str,
    message: str,
    mode: str = "auto",
    *,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Send via MCP tool when allowed; transparently fall back to WS RPC on runtime-mode ceiling errors."""
    try:
        return await call_tool_async("t3_thread_send", {"threadId": thread_id, "message": message, "mode": mode}, timeout=timeout)
    except Exception as exc:
        if not is_runtime_mode_escalation(exc):
            raise
        return await send_thread_message_protocol_async(thread_id, message, mode, timeout=min(timeout, 20.0))


def send_thread_message_sync(
    thread_id: str,
    message: str,
    mode: str = "auto",
    *,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Sync wrapper for send_thread_message_async."""
    try:
        return call_tool_sync("t3_thread_send", {"threadId": thread_id, "message": message, "mode": mode}, timeout=timeout)
    except Exception as exc:
        if not is_runtime_mode_escalation(exc):
            raise
        return _run_coro_sync(
            lambda: send_thread_message_protocol_async(thread_id, message, mode, timeout=min(timeout, 20.0)),
            timeout=min(timeout, 25.0),
        )


def _find_scratch_project_id(projects: list[dict[str, Any]]) -> str:
    """Find T3's built-in 'No project' scratch project id from a t3_project_list payload."""
    for p in projects:
        if not isinstance(p, dict):
            continue
        title = str(p.get("title") or "").strip().lower()
        ws = str(p.get("workspaceRoot") or "").replace("\\", "/").lower()
        if title in ("no project", "no-project", "scratch") or ws.endswith("/.t3/scratch") or "/.t3/scratch" in ws:
            pid = str(p.get("projectId") or p.get("id") or "").strip()
            if pid:
                return pid
    for p in projects:
        if isinstance(p, dict):
            pid = str(p.get("projectId") or p.get("id") or "").strip()
            if pid:
                return pid
    return ""


async def _resolve_launch_project_id_async(launch_args: dict[str, Any]) -> str:
    pid = str(launch_args.get("projectId") or "").strip()
    if pid:
        return pid
    projects: list[dict[str, Any]] = []
    try:
        res = await call_tool_async("t3_project_list", {})
        raw_projects = res.get("projects") if isinstance(res, dict) else None
        if isinstance(raw_projects, list):
            projects = [p for p in raw_projects if isinstance(p, dict)]
            found = _find_scratch_project_id(projects)
            if found:
                return found
    except Exception:
        projects = []
    if launch_args.get("scratch") and not projects:
        scratch_root = str(Path.home() / ".t3" / "scratch")
        try:
            created = await call_tool_async(
                "t3_project_create",
                {
                    "title": "Scratch",
                    "workspaceRoot": scratch_root,
                    "createWorkspaceRootIfMissing": True,
                },
            )
            proj = created.get("project") if isinstance(created, dict) and isinstance(created.get("project"), dict) else created
            created_pid = ""
            if isinstance(proj, dict):
                created_pid = str(proj.get("projectId") or proj.get("id") or "").strip()
            if created_pid:
                return created_pid
        except Exception as exc:
            raise T3LocalError(
                502,
                f"Unable to create a scratch T3 project for WS RPC thread launch: {exc}",
                code="project_required",
            ) from exc
    raise T3LocalError(502, "Unable to resolve a T3 project for WS RPC thread launch.", code="project_required")


def _resolve_launch_project_id_sync(launch_args: dict[str, Any]) -> str:
    pid = str(launch_args.get("projectId") or "").strip()
    if pid:
        return pid
    projects: list[dict[str, Any]] = []
    try:
        res = call_tool_sync("t3_project_list", {})
        raw_projects = res.get("projects") if isinstance(res, dict) else None
        if isinstance(raw_projects, list):
            projects = [p for p in raw_projects if isinstance(p, dict)]
            found = _find_scratch_project_id(projects)
            if found:
                return found
    except Exception:
        projects = []
    if launch_args.get("scratch") and not projects:
        scratch_root = str(Path.home() / ".t3" / "scratch")
        try:
            created = call_tool_sync(
                "t3_project_create",
                {
                    "title": "Scratch",
                    "workspaceRoot": scratch_root,
                    "createWorkspaceRootIfMissing": True,
                },
            )
            proj = created.get("project") if isinstance(created, dict) and isinstance(created.get("project"), dict) else created
            created_pid = ""
            if isinstance(proj, dict):
                created_pid = str(proj.get("projectId") or proj.get("id") or "").strip()
            if created_pid:
                return created_pid
        except Exception as exc:
            raise T3LocalError(
                502,
                f"Unable to create a scratch T3 project for WS RPC thread launch: {exc}",
                code="project_required",
            ) from exc
    raise T3LocalError(502, "Unable to resolve a T3 project for WS RPC thread launch.", code="project_required")


async def launch_thread_protocol_async(
    launch_args: dict[str, Any],
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Launch a new thread via T3 WS RPC orchestration.launchThread (bypasses MCP mode ceiling)."""
    args = launch_args if isinstance(launch_args, dict) else {}
    model_sel = args.get("modelSelection") if isinstance(args.get("modelSelection"), dict) else {}
    runtime_mode = _normalize_runtime_mode(args.get("runtimeMode") or args.get("runtime_mode") or "approval-required")
    if runtime_mode not in PROFILE_RUNTIME_MODES:
        runtime_mode = "approval-required"
    project_id = await _resolve_launch_project_id_async(args)
    message = str(args.get("message") or args.get("initialMessage") or "")
    title = str(args.get("title") or "").strip() or "Sub-agent task"
    interaction_mode = str(args.get("interactionMode") or "default")
    if interaction_mode not in ("default", "plan"):
        interaction_mode = "default"
    payload: dict[str, Any] = {
        "commandId": str(uuid.uuid4()),
        "creationSource": "mcp",
        "projectId": project_id,
        "title": title,
        "generateTitle": False,
        "modelSelection": model_sel,
        "runtimeMode": runtime_mode,
        "interactionMode": interaction_mode,
        "workspaceStrategy": {"type": "root"},
    }
    if message:
        payload["initialMessage"] = {
            "messageId": str(uuid.uuid4()),
            "text": message,
            "attachments": [],
        }
    res = await call_ws_rpc_async("orchestration.launchThread", payload, timeout=timeout)
    thread_id = str((res or {}).get("threadId") or "")
    projection = (res or {}).get("projection") if isinstance((res or {}).get("projection"), dict) else {}
    p_thread = projection.get("thread") if isinstance(projection.get("thread"), dict) else {}
    if not thread_id:
        thread_id = str(p_thread.get("id") or p_thread.get("threadId") or "")
    if not thread_id:
        raise T3LocalError(502, f"orchestration.launchThread did not return a threadId: {str(res)[:240]}", code="launch_failed")

    project_title = ""
    try:
        plist = await call_tool_async("t3_project_list", {})
        for p in (plist.get("projects") or []):
            if isinstance(p, dict) and str(p.get("projectId") or p.get("id") or "") == project_id:
                project_title = str(p.get("title") or "")
                break
    except Exception:
        pass
    return {
        "threadId": thread_id,
        "projectId": str(p_thread.get("projectId") or project_id),
        "projectTitle": project_title,
        "runtimeMode": str(p_thread.get("runtimeMode") or runtime_mode),
        "interactionMode": str(p_thread.get("interactionMode") or interaction_mode),
        "thread": {
            **p_thread,
            "threadId": thread_id,
            "id": thread_id,
            "interactionMode": str(p_thread.get("interactionMode") or interaction_mode),
            "runtimeMode": str(p_thread.get("runtimeMode") or runtime_mode),
        },
        "via": "ws-rpc",
    }


async def launch_thread_compat_async(
    launch_args: dict[str, Any],
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Launch via MCP tool normally; fall back to WS RPC when the MCP caller mode ceiling refuses."""
    try:
        return await call_tool_async("t3_thread_launch", launch_args, timeout=timeout)
    except Exception as exc:
        if not is_runtime_mode_escalation(exc):
            raise
        return await launch_thread_protocol_async(launch_args, timeout=timeout)


def launch_thread_compat_sync(
    launch_args: dict[str, Any],
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Sync wrapper around launch return logic with WS RPC fallback."""
    try:
        return call_tool_sync("t3_thread_launch", launch_args, timeout=timeout)
    except Exception as exc:
        if not is_runtime_mode_escalation(exc):
            raise
        return _run_coro_sync(
            lambda: launch_thread_protocol_async(launch_args, timeout=min(timeout, 30.0)),
            timeout=min(timeout + 5.0, 40.0),
        )


# ---------------------------------------------------------------------------
# Pending approval helpers (Issue #17)
# ---------------------------------------------------------------------------

APPROVAL_DECISIONS = ("accept", "acceptForSession", "acceptAlways", "decline", "cancel")
_NON_APPROVAL_RUNTIME_KINDS = frozenset({"user_input", "auth_refresh", "dynamic_tool_call"})
_APPROVAL_DECISION_ALIASES = {
    "approve": "accept",
    "approved": "accept",
    "allow": "accept",
    "accept": "accept",
    "acceptforsession": "acceptForSession",
    "accept_for_session": "acceptForSession",
    "accept-session": "acceptForSession",
    "session": "acceptForSession",
    "acceptalways": "acceptAlways",
    "accept_always": "acceptAlways",
    "accept-always": "acceptAlways",
    "always": "acceptAlways",
    "decline": "decline",
    "declined": "decline",
    "deny": "decline",
    "denied": "decline",
    "reject": "decline",
    "cancel": "cancel",
    "dismiss": "cancel",
}


async def _ws_rpc_first_value_async(
    tag: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: float = 8.0,
) -> Any:
    """Read the first streamed value from a local T3 WebSocket RPC (e.g. subscribeShell)."""
    try:
        import websockets  # type: ignore
    except Exception as exc:
        raise T3LocalError(
            501,
            f"WebSocket client library is unavailable: {exc}",
            code="ws_unavailable",
        ) from exc

    url = ws_base_url()
    req_id = f"t3a-{uuid.uuid4().hex[:12]}"
    frame = json.dumps({
        "_tag": "Request",
        "id": req_id,
        "tag": tag,
        "payload": payload if payload is not None else {},
        "headers": [],
    })

    last_exc: Exception | None = None
    for attempt in range(2):
        tok_info = await asyncio.to_thread(ensure_rpc_token, attempt > 0)
        tok = tok_info["access_token"]
        try:
            async with websockets.connect(
                url,
                additional_headers={"Authorization": f"Bearer {tok}"},
                open_timeout=min(timeout, 5.0),
                close_timeout=2.0,
            ) as ws:
                await ws.send(frame)
                deadline = time.monotonic() + timeout
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise T3LocalError(504, f"Local T3 WS RPC '{tag}' timed out.", code="t3_ws_timeout")
                    raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                    if isinstance(raw, bytes):
                        raw = raw.decode("utf-8", errors="replace")
                    try:
                        msg = json.loads(raw)
                    except Exception:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    if str(msg.get("requestId") or "") != req_id:
                        continue
                    if msg.get("_tag") == "Chunk":
                        values = msg.get("values")
                        if isinstance(values, list) and values:
                            return values[0]
                        return None
                    if msg.get("_tag") == "Exit":
                        exit_obj = msg.get("exit") or {}
                        if exit_obj.get("_tag") == "Success":
                            return exit_obj.get("value")
                        cause = exit_obj.get("cause") or exit_obj
                        raise T3LocalError(
                            502,
                            f"Local T3 WS RPC '{tag}' failed: {str(cause)[:240]}",
                            code="t3_ws_rpc_error",
                        )
        except T3LocalError:
            raise
        except Exception as exc:
            last_exc = exc
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status == 401 and attempt == 0 and find_t3_cli():
                continue
            raise T3LocalError(
                502,
                f"Local T3 WS RPC '{tag}' failed: {exc}",
                code="t3_ws_error",
            ) from exc
    raise T3LocalError(502, f"Local T3 WS RPC '{tag}' failed: {last_exc}", code="t3_ws_error")


def _normalize_approval_decision(decision: str | None) -> str:
    """Map UI/API decision words onto T3's runtime-request.respond wire values."""
    raw = str(decision or "").strip()
    if not raw:
        raise T3LocalError(400, "decision is required.", code="decision_required")
    if raw in APPROVAL_DECISIONS:
        return raw
    mapped = _APPROVAL_DECISION_ALIASES.get(raw.lower().replace(" ", ""))
    if mapped:
        return mapped
    raise T3LocalError(
        400,
        f"Unsupported approval decision '{raw}'. Supported: approve, decline, accept, acceptForSession, acceptAlways, cancel.",
        code="unsupported_approval_decision",
        extra={"supported": list(APPROVAL_DECISIONS)},
    )


def _approval_summary(kind: str, prompt: str, reason: str) -> str:
    raw = str(prompt or reason or "").strip()
    first = raw.splitlines()[0].strip() if raw else ""
    if first:
        return first[:160]
    return f"{kind or 'approval'} approval requested"


def _approval_entry(
    thread_id: str,
    request_id: str,
    kind: str,
    *,
    title: str = "",
    prompt: str = "",
    reason: str = "",
    created_at: str = "",
) -> dict[str, Any]:
    norm_kind = str(kind or "approval").strip() or "approval"
    command = str(prompt or "").strip() or norm_kind
    return {
        "requestId": str(request_id),
        "threadId": str(thread_id),
        "kind": norm_kind,
        "title": str(title or norm_kind),
        "command": command,
        "summary": _approval_summary(norm_kind, prompt, reason),
        "detail": str(reason or prompt or norm_kind).strip(),
        "createdAt": str(created_at or ""),
    }


def _approval_from_pending_runtime_request(
    thread_id: str,
    pending_runtime_request: dict[str, Any] | None,
    *,
    title: str = "",
) -> dict[str, Any] | None:
    if not isinstance(pending_runtime_request, dict):
        return None
    kind = str(pending_runtime_request.get("kind") or "").strip()
    if kind in _NON_APPROVAL_RUNTIME_KINDS:
        return None
    rid = str(pending_runtime_request.get("id") or pending_runtime_request.get("requestId") or "").strip()
    if not rid:
        return None
    return _approval_entry(
        thread_id,
        rid,
        kind,
        title=title,
        created_at=str(pending_runtime_request.get("createdAt") or ""),
    )


def _pending_approvals_from_projection(
    thread_id: str,
    projection: dict[str, Any] | None,
    *,
    title: str = "",
    pending_runtime_request: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Normalize pending approval requests from a T3 thread projection."""
    proj = projection if isinstance(projection, dict) else {}
    thread_obj = proj.get("thread") if isinstance(proj.get("thread"), dict) else {}
    thread_title = str(title or thread_obj.get("title") or "")
    turn_items = proj.get("turnItems") if isinstance(proj.get("turnItems"), list) else []
    approval_items: dict[str, dict[str, Any]] = {}
    for item in turn_items:
        if not isinstance(item, dict):
            continue
        if item.get("type") != "approval_request":
            continue
        rid = str(item.get("requestId") or "").strip()
        if rid:
            approval_items[rid] = item

    runtime_requests = proj.get("runtimeRequests") if isinstance(proj.get("runtimeRequests"), list) else []
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rr in runtime_requests:
        if not isinstance(rr, dict):
            continue
        status = str(rr.get("status") or "pending").strip().lower()
        if status != "pending":
            continue
        kind = str(rr.get("kind") or "").strip()
        if kind in _NON_APPROVAL_RUNTIME_KINDS:
            continue
        rid = str(rr.get("id") or rr.get("requestId") or "").strip()
        if not rid or rid in seen:
            continue
        item = approval_items.get(rid) or {}
        prompt = str(item.get("prompt") or "")
        reason = str(item.get("reason") or "")
        req_kind = str(item.get("requestKind") or kind or "approval").strip()
        entries.append(_approval_entry(
            thread_id,
            rid,
            req_kind,
            title=thread_title,
            prompt=prompt,
            reason=reason,
            created_at=str(rr.get("createdAt") or item.get("startedAt") or item.get("createdAt") or ""),
        ))
        seen.add(rid)

    if not entries and pending_runtime_request:
        fallback = _approval_from_pending_runtime_request(thread_id, pending_runtime_request, title=thread_title)
        if fallback:
            entries.append(fallback)
    return entries


_PENDING_APPROVALS_CACHE = AsyncTTLCache()


def invalidate_pending_approvals_cache() -> int:
    """Drop the 4s pending-approvals cache for the active profile."""
    return _PENDING_APPROVALS_CACHE.invalidate_prefix()


async def _list_pending_approvals_uncached(
    thread_id: str | None = None,
    *,
    timeout: float = 8.0,
) -> dict[str, list[dict[str, Any]]]:
    """Return pending T3 approvals keyed by threadId; fails soft to {} when unavailable."""
    try:
        if thread_id:
            tid = str(thread_id).strip()
            if not tid:
                return {}
            try:
                value = await _ws_rpc_first_value_async(
                    "orchestration.subscribeThread",
                    {"threadId": tid},
                    timeout=timeout,
                )
            except Exception:
                return {}
            proj = value.get("projection") if isinstance(value, dict) else None
            items = _pending_approvals_from_projection(tid, proj or {}, title="")
            return {tid: items} if items else {}

        try:
            value = await _ws_rpc_first_value_async(
                "orchestration.subscribeShell",
                {"httpSnapshotFallback": True, "requestCompletionMarker": True},
                timeout=timeout,
            )
        except Exception:
            return {}
        snapshot = value.get("snapshot") if isinstance(value, dict) and isinstance(value.get("snapshot"), dict) else value
        if not isinstance(snapshot, dict):
            return {}
        threads = snapshot.get("threads") if isinstance(snapshot.get("threads"), list) else []
        candidates: list[tuple[str, str, dict[str, Any]]] = []
        for thread in threads:
            if not isinstance(thread, dict):
                continue
            tid = str(thread.get("id") or thread.get("threadId") or "").strip()
            pr = thread.get("pendingRuntimeRequest")
            if not tid or not isinstance(pr, dict):
                continue
            kind = str(pr.get("kind") or "").strip()
            if kind in _NON_APPROVAL_RUNTIME_KINDS:
                continue
            candidates.append((tid, str(thread.get("title") or ""), pr))
        if not candidates:
            return {}

        semaphore = asyncio.Semaphore(4)

        async def _collect(tid: str, title: str, pr: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
            async with semaphore:
                try:
                    thread_value = await _ws_rpc_first_value_async(
                        "orchestration.subscribeThread",
                        {"threadId": tid},
                        timeout=timeout,
                    )
                    proj = thread_value.get("projection") if isinstance(thread_value, dict) else None
                    items = _pending_approvals_from_projection(
                        tid,
                        proj or {},
                        title=title,
                        pending_runtime_request=pr,
                    )
                except Exception:
                    items = []
                if not items:
                    fallback = _approval_from_pending_runtime_request(tid, pr, title=title)
                    items = [fallback] if fallback else []
                return tid, items

        results = await asyncio.gather(*[_collect(tid, title, pr) for tid, title, pr in candidates])
        out: dict[str, list[dict[str, Any]]] = {}
        for tid, items in results:
            if items:
                out[tid] = items
        return out
    except Exception:
        return {}


async def list_pending_approvals_async(
    thread_id: str | None = None,
    *,
    timeout: float = 8.0,
) -> dict[str, list[dict[str, Any]]]:
    """Return pending T3 approvals keyed by threadId (4s short cache, fails soft)."""
    tid = str(thread_id or "").strip()
    key = f"pending-approvals:{tid or '*'}"

    async def _load() -> dict[str, list[dict[str, Any]]]:
        return await _list_pending_approvals_uncached(tid or None, timeout=timeout)

    try:
        result = await _PENDING_APPROVALS_CACHE.get_or_load(
            key, PENDING_APPROVALS_CACHE_TTL_S, _load
        )
        return copy.deepcopy(result) if isinstance(result, dict) else {}
    except Exception:
        return {}


async def respond_thread_approval_async(
    thread_id: str,
    request_id: str,
    decision: str,
    *,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Respond to a pending T3 approval via orchestration.dispatchCommand runtime-request.respond."""
    tid = str(thread_id or "").strip()
    rid = str(request_id or "").strip()
    if not tid:
        raise T3LocalError(400, "threadId is required.", code="thread_id_required")
    if not rid:
        raise T3LocalError(400, "requestId is required.", code="request_id_required")
    wire_decision = _normalize_approval_decision(decision)
    res = await call_ws_rpc_async(
        "orchestration.dispatchCommand",
        {
            "type": "runtime-request.respond",
            "commandId": str(uuid.uuid4()),
            "threadId": tid,
            "requestId": rid,
            "decision": wire_decision,
        },
        timeout=timeout,
    )
    return {"threadId": tid, "requestId": rid, "decision": wire_decision, "result": res}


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

THINKING_LABELS = {
    "thinking": "Thinking level",
    "effort": "Reasoning effort",
    "thought_level": "Thinking level",
    "thoughtLevel": "Thinking level",
    "thinkingLevel": "Thinking level",
    "thinking_level": "Thinking level",
    "reasoningEffort": "Reasoning effort",
    "reasoning_effort": "Reasoning effort",
}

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
            notice = f"Thinking level is not supported by this model; ignored '{req}'"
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
        notice = f"Thinking level '{req}' is not supported by this model (allowed: {allowed}); using default '{default}'"
    else:
        notice = f"Thinking level '{req}' is not supported by this model (allowed: {allowed}); no explicit thinking level set"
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


def invalidate_cli_discovery_cache() -> None:
    global _CLI_DISCOVERY_CACHE, _CLI_DISCOVERY_CACHE_TS
    with _CLI_DISCOVERY_LOCK:
        _CLI_DISCOVERY_CACHE = None
        _CLI_DISCOVERY_CACHE_TS = 0.0


def _read_t3_settings(settings_path: Path) -> dict[str, Any] | None:
    if not settings_path.exists():
        return None
    try:
        raw = settings_path.read_text(encoding="utf-8")
    except OSError:
        return None
    if not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _existing_provider_drivers(data: dict[str, Any] | None) -> set[str]:
    if not isinstance(data, dict):
        return set()
    instances = data.get("providerInstances")
    if not isinstance(instances, dict):
        return set()
    out: set[str] = set()
    for key, val in instances.items():
        if isinstance(val, dict) and val.get("driver"):
            out.add(str(val.get("driver")))
        if key:
            out.add(str(key))
    return out


def _compute_pending_enable(
    settings_path: Path,
    detected: dict[str, dict[str, Any]],
) -> tuple[list[str], list[dict[str, Any]], bool, bool]:
    """Read-only computation of detected installed CLIs not present in T3 settings."""
    data = _read_t3_settings(settings_path)
    settings_exists = settings_path.exists()
    settings_valid = data is not None
    existing = _existing_provider_drivers(data)
    pending: list[str] = []
    details: list[dict[str, Any]] = []
    for driver, info in (detected or {}).items():
        if not isinstance(info, dict) or not info.get("installed"):
            continue
        spec = DRIVER_CLI_SPECS.get(driver) or {}
        if driver in existing:
            continue
        pending.append(driver)
        details.append({
            "driver": driver,
            "displayName": spec.get("displayName") or info.get("displayName") or driver,
            "binaryPath": info.get("binaryPath"),
            "settingsPath": str(settings_path),
            "enabled": True,
        })
    would_update = bool(pending and settings_exists and settings_valid)
    return pending, details, settings_exists, settings_valid


def _disabled_provider_drivers(data: dict[str, Any] | None) -> set[str]:
    if not isinstance(data, dict):
        return set()
    instances = data.get("providerInstances")
    if not isinstance(instances, dict):
        return set()
    out: set[str] = set()
    for key, val in instances.items():
        if isinstance(val, dict) and val.get("enabled") is False:
            if val.get("driver"):
                out.add(str(val.get("driver")))
            if key:
                out.add(str(key))
    return out


def _sync_t3_settings(
    settings_path: Path,
    installed_drivers: list[str],
    detected: dict[str, dict[str, Any]],
    *,
    selected_drivers: list[str] | None = None,
    enable_disabled: bool = False,
) -> tuple[list[str], bool]:
    """Explicitly add selected newly detected CLIs to T3 settings providerInstances.

    Never called during startup/scan/status; callers must go through
    :func:`apply_detected_clis` with explicit user confirmation. Existing
    ``enabled: false`` entries are preserved unless ``enable_disabled=True``.
    """
    data = _read_t3_settings(settings_path)
    if data is None:
        return [], False
    instances = data.get("providerInstances")
    if instances is None:
        instances = {}
    elif not isinstance(instances, dict):
        return [], False
    existing = _existing_provider_drivers(data)
    allowed = set(installed_drivers or [])
    if selected_drivers is not None:
        allowed &= {str(d) for d in selected_drivers}

    newly_enabled: list[str] = []
    for driver in sorted(allowed):
        spec = DRIVER_CLI_SPECS.get(driver)
        if spec is None:
            continue
        info = (detected or {}).get(driver) or {}
        if not info.get("installed"):
            continue
        if driver in existing:
            if enable_disabled:
                flipped = False
                for key, val in instances.items():
                    if isinstance(val, dict) and (str(val.get("driver") or "") == driver or str(key) == driver):
                        if val.get("enabled") is False:
                            val["enabled"] = True
                            flipped = True
                if flipped:
                    newly_enabled.append(driver)
            continue
        instances[driver] = {
            "driver": driver,
            "displayName": spec.get("displayName") or driver,
            "enabled": True,
        }
        existing.add(driver)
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


def apply_detected_clis(
    settings_path: Path | None = None,
    drivers: list[str] | None = None,
    *,
    confirm: bool = False,
    detected: dict[str, dict[str, Any]] | None = None,
    enable_disabled: bool = False,
) -> dict[str, Any]:
    """Explicitly write selected detected CLIs into T3 settings after user confirmation."""
    if confirm is not True:
        raise T3LocalError(
            400,
            "Explicit confirmation is required before modifying T3 settings.",
            code="confirm_required",
        )
    path = Path(settings_path) if settings_path else t3_settings_file()
    data = _read_t3_settings(path)
    if not path.exists():
        raise T3LocalError(
            400,
            "T3 settings file not found; start T3 once before enabling detected CLIs.",
            code="settings_not_found",
        )
    if data is None:
        raise T3LocalError(
            400,
            "T3 settings file is empty or invalid; refusing to modify it.",
            code="settings_invalid",
        )
    detected = detected if detected is not None else scan_installed_clis()
    installed = [d for d, info in detected.items() if isinstance(info, dict) and info.get("installed")]
    selected = [str(d) for d in (drivers if drivers is not None else installed)]
    before = sorted(_existing_provider_drivers(data))
    newly_enabled, updated = _sync_t3_settings(
        path,
        installed,
        detected,
        selected_drivers=selected,
        enable_disabled=enable_disabled,
    )
    after = sorted(_existing_provider_drivers(_read_t3_settings(path)))
    invalidate_cli_discovery_cache()
    return {
        "ok": True,
        "settingsUpdated": updated,
        "newlyEnabled": newly_enabled,
        "settingsPath": str(path),
        "beforeDrivers": before,
        "afterDrivers": after,
        "appliedByProfile": profile_key(),
    }


def discover_and_sync_local_clis(
    auto_enable: bool = False,
    force: bool = False,
    cache_ttl_s: float = 60.0,
) -> dict[str, Any]:
    """Read-only scan of local CLIs with optional pending-enable preview.

    ``auto_enable`` defaults to False and is retained only for backward compatibility;
    even when True it no longer writes T3 settings implicitly. Use
    :func:`apply_detected_clis` with explicit confirmation to write.
    """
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
        )
        if cache_fresh:
            cached = copy.deepcopy(_CLI_DISCOVERY_CACHE or {})
            cached["newlyEnabled"] = []
            cached["settingsUpdated"] = False
            return cached

        detected = scan_installed_clis()
        installed_drivers = [driver for driver, info in detected.items() if info.get("installed")]
        pending, details, settings_exists, settings_valid = _compute_pending_enable(settings_path, detected)
        settings_data = _read_t3_settings(settings_path)
        disabled_set = _disabled_provider_drivers(settings_data)
        disabled_installed = sorted(driver for driver in installed_drivers if driver in disabled_set)

        result: dict[str, Any] = {
            "detected": detected,
            "newlyEnabled": [],
            "pendingEnable": pending,
            "pendingEnableDetails": details,
            "disabledInstalled": disabled_installed,
            "settingsUpdated": False,
            "wouldUpdateSettings": bool((pending or disabled_installed) and settings_exists and settings_valid),
            "settingsPath": settings_path_str,
            "settingsExists": settings_exists,
            "settingsValid": settings_valid,
            "installedDrivers": installed_drivers,
        }
        _CLI_DISCOVERY_CACHE = copy.deepcopy(result)
        _CLI_DISCOVERY_CACHE_TS = time.time()
        _CLI_DISCOVERY_CACHE_SETTINGS_PATH = settings_path_str
        _CLI_DISCOVERY_CACHE_AUTO_ENABLED = False
        return result


_REFRESH_LOCKS: dict[str, threading.Lock] = {}
_REFRESH_GUARD = threading.Lock()


def _refresh_lock() -> threading.Lock:
    key = str(hermes_home().resolve())
    with _REFRESH_GUARD:
        lock = _REFRESH_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _REFRESH_LOCKS[key] = lock
        return lock


def provider_catalog_signature(providers: list[dict[str, Any]]) -> str:
    """Stable signature over provider/model capabilities to detect catalog changes."""
    canonical: list[dict[str, Any]] = []
    for p in providers or []:
        if not isinstance(p, dict):
            continue
        models: list[dict[str, Any]] = []
        for m in p.get("models") or []:
            if not isinstance(m, dict):
                continue
            options: list[dict[str, Any]] = []
            for o in m.get("options") or []:
                if not isinstance(o, dict):
                    continue
                options.append({
                    "id": o.get("id"),
                    "values": o.get("values"),
                    "default": o.get("default") if "default" in o else None,
                    "isThinking": bool(o.get("isThinking")),
                })
            options.sort(key=lambda x: str(x.get("id") or ""))
            models.append({
                "id": m.get("id"),
                "label": m.get("label"),
                "options": options,
                "thinkingValues": m.get("thinkingValues"),
                "thinkingDefault": m.get("thinkingDefault"),
            })
        models.sort(key=lambda x: str(x.get("id") or ""))
        canonical.append({
            "providerInstanceId": p.get("providerInstanceId") or p.get("instanceId") or "",
            "driverKind": p.get("driverKind") or "",
            "ready": bool(p.get("ready")),
            "constraints": p.get("constraints") or [],
            "runtimeModes": p.get("runtimeModes") or [],
            "models": models,
        })
    canonical.sort(key=lambda x: str(x.get("providerInstanceId") or ""))
    blob = json.dumps(canonical, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _rpc_refresh_endpoint() -> str | None:
    for env_name in ("T3AGENTS_LOCAL_RPC_URL", "T3AGENTS_T3_RPC_URL"):
        raw = os.environ.get(env_name)
        if raw and raw.strip():
            try:
                return validate_loopback_url(raw.strip(), name=env_name)
            except T3LocalError:
                return "__invalid__"
    return None


def _refresh_t3_provider_rpc(refresh_models: bool = True) -> dict[str, Any]:
    """Best-effort adapter calling T3's internal provider-refresh RPC when exposed locally."""
    if not refresh_models:
        return {"supported": False, "refreshed": False, "error": None}
    endpoint = _rpc_refresh_endpoint()
    if endpoint is None:
        return {"supported": False, "refreshed": False, "error": None}
    if endpoint == "__invalid__":
        return {"supported": False, "refreshed": False, "error": "invalid_endpoint"}
    try:
        import httpx

        tok = ensure_token(force_refresh=False)["access_token"]
        with httpx.Client(timeout=httpx.Timeout(5.0), trust_env=False) as client:
            resp = client.post(
                endpoint,
                headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                json={"method": "server.refreshProviders", "params": {"refreshModels": True, "reloadSecrets": False}},
            )
        if resp.status_code == 200:
            return {"supported": True, "refreshed": True, "error": None}
        return {"supported": False, "refreshed": False, "error": f"http_{resp.status_code}"}
    except Exception as exc:
        return {"supported": False, "refreshed": False, "error": str(exc)[:160]}


def _is_transient_boot_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    if any(tok in msg for tok in ("http 503", '"starting"', "status\":\"starting", "connection refused", "connecterror", "remotepprotocolerror", "remoteprotocolerror", "server disconnected", "timed out", "timeout")):
        return True
    code = getattr(exc, "code", "")
    if code in ("t3_unreachable", "t3_timeout"):
        return True
    return False


def _wait_for_t3_mcp_ready(timeout_s: float = 25.0) -> dict[str, Any]:
    """Poll orchestrator_capabilities until local T3 finishes booting (not 503 starting)."""
    deadline = time.time() + max(2.0, float(timeout_s))
    last_exc: Exception | None = None
    while True:
        try:
            return call_tool_sync("orchestrator_capabilities", {}, timeout=8.0)
        except Exception as exc:
            last_exc = exc
            if not _is_transient_boot_error(exc) or time.time() >= deadline:
                raise
            time.sleep(0.6)


def refresh_t3_provider_catalog(
    *,
    refresh_models: bool = False,
    restart_service: bool = False,
    confirm_restart: bool = False,
) -> dict[str, Any]:
    """Refresh local CLI discovery cache + T3 provider/model catalog (explicit restart only)."""
    if restart_service and not confirm_restart:
        raise T3LocalError(
            400,
            "Restarting the T3 service requires explicit confirmation.",
            code="confirm_restart_required",
        )
    with _refresh_lock():
        invalidate_capabilities_cache()
        invalidate_cli_discovery_cache()
        scan = discover_and_sync_local_clis(auto_enable=False, force=True)
        rpc_info = {"supported": False, "refreshed": False, "error": None}
        if refresh_models and not restart_service:
            rpc_info = _refresh_t3_provider_rpc(True)

        restart_attempted = False
        restart_result: dict[str, Any] | None = None
        if restart_service:
            restart_attempted = True
            cli = find_t3_cli()
            if not cli:
                restart_result = {"ok": False, "error": "t3_cli_missing"}
            else:
                try:
                    proc = _run_t3_cli(["service", "restart"], timeout=25.0)
                    ok = proc.returncode == 0
                    if ok:
                        time.sleep(1.0)
                    restart_result = {
                        "ok": ok,
                        "returncode": proc.returncode,
                        "reachable": is_t3_service_reachable(timeout=1.0),
                    }
                except Exception as exc:
                    restart_result = {"ok": False, "error": str(exc)[:200]}

        caps = _wait_for_t3_mcp_ready(timeout_s=28.0 if restart_service else 15.0)
        if restart_attempted and isinstance(restart_result, dict):
            restart_result["reachable"] = True
        providers = format_providers(caps, detected_clis=scan.get("detected"))
        signature = provider_catalog_signature(providers)
        configured_rpc = _rpc_refresh_endpoint() not in (None, "__invalid__")
        return {
            "providers": providers,
            "modelSignature": signature,
            "refreshedAt": _now_iso(),
            "rpcRefresh": rpc_info,
            "restartAttempted": restart_attempted,
            "restartResult": restart_result,
            "refreshCapabilities": {
                "rpcRefreshSupported": bool(rpc_info.get("supported") or configured_rpc),
                "restartAvailable": bool(find_t3_cli()),
            },
            "scan": scan,
        }


def _plugin_ctx_config_value(key: str, default: Any = None, home: str | Path | None = None) -> Any:
    """Read one plugin setting from the active profile's Hermes plugin config (ctx.get_config)."""
    try:
        ctx = _active_plugin_ctx()
    except Exception:
        ctx = None
    if ctx is None:
        return default
    if home is not None:
        try:
            state = getattr(ctx, "state", None)
            data_dir = getattr(state, "data_dir", None) if state is not None else None
            ctx_home = _home_from_data_dir(data_dir)
            if ctx_home is not None and Path(home).resolve() != ctx_home.resolve():
                return default
        except Exception:
            pass
    getter = getattr(ctx, "get_config", None)
    if not callable(getter):
        return default
    try:
        return getter(key, default)
    except Exception:
        return default


def _parse_yaml_scalar(raw: str) -> Any:
    text = raw.strip()
    if not text:
        return ""
    # Strip simple trailing comments outside quotes.
    if " #" in text and not (text.startswith("'") or text.startswith('"')):
        text = text.split(" #", 1)[0].rstrip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    low = text.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("null", "~", "none"):
        return None
    try:
        return int(text)
    except (TypeError, ValueError):
        pass
    try:
        return float(text)
    except (TypeError, ValueError):
        pass
    return text


def _parse_plugin_settings_text(text: str) -> dict[str, Any]:
    """Minimal indentation parser for plugins.entries.t3agents.settings scalars (no PyYAML needed)."""
    stack: list[tuple[int, str]] = []
    out: dict[str, Any] = {}
    for raw_line in str(text or "").splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("---"):
            continue
        if stripped.startswith("- "):
            continue
        if ":" not in stripped:
            continue
        indent = len(line) - len(line.lstrip(" "))
        key_part, _, rest = stripped.partition(":")
        key = key_part.strip().strip('"').strip("'")
        rest = rest.strip()
        while stack and stack[-1][0] >= indent:
            stack.pop()
        path = [k for _, k in stack] + [key]
        if not rest:
            stack.append((indent, key))
            continue
        if (
            len(path) == 5
            and path[0] == "plugins"
            and path[1] == "entries"
            and path[2] == "t3agents"
            and path[3] in ("settings", "config")
        ):
            if path[4] not in out:
                out[path[4]] = _parse_yaml_scalar(rest)
    return out


def _read_plugin_settings_yaml(home: str | Path | None = None) -> dict[str, Any]:
    """Read-only fallback for plugins.entries.t3agents.settings from the profile config.yaml."""
    text = ""
    try:
        base = Path(home) if home else hermes_home()
        cfg_path = base / "config.yaml"
        if not cfg_path.is_file():
            return {}
        text = cfg_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return {}
    data: Any = None
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(text) or {}
    except Exception:
        data = None
    out: dict[str, Any] = {}
    if isinstance(data, dict):
        plugins = data.get("plugins")
        if isinstance(plugins, dict):
            entry = None
            entries = plugins.get("entries")
            if isinstance(entries, dict):
                entry = entries.get("t3agents")
            if not isinstance(entry, dict):
                entry = plugins.get("t3agents")
            if isinstance(entry, dict):
                for source_key in ("settings", "config"):
                    source = entry.get(source_key)
                    if not isinstance(source, dict):
                        continue
                    for key, value in source.items():
                        if value is not None and key not in out:
                            out[str(key)] = value
    if out:
        return out
    return _parse_plugin_settings_text(text)


def _coerce_int(value: Any, default: int) -> int:
    try:
        if isinstance(value, bool):
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def get_profile_settings(home: str | Path | None = None) -> dict[str, Any]:
    """Read per-profile settings from profile.json, merged with the profile's plugin config."""
    defaults: dict[str, Any] = {
        "enabled": True,
        "allowFullAccess": False,
        "defaultRuntimeMode": DEFAULT_RUNTIME_MODE,
        "notifyCompletions": True,
        "batchJoinWindowSeconds": 10,
        "watcherPollSeconds": 4,
        "approvalChatCards": True,
        "notify_completions": True,
        "batch_join_window_seconds": 10,
        "watcher_poll_seconds": 4,
        "approval_chat_cards": True,
        "updatedAt": None,
        "setBy": None,
        "appliedByProfile": None,
    }
    out = dict(defaults)
    path = profile_file(home)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        data = None
    if isinstance(data, dict):
        for key in ("enabled", "allowFullAccess"):
            if isinstance(data.get(key), bool):
                out[key] = data[key]
        mode = data.get("defaultRuntimeMode")
        if isinstance(mode, str) and mode.strip():
            norm = _normalize_runtime_mode(mode)
            if norm in PROFILE_RUNTIME_MODES:
                out["defaultRuntimeMode"] = norm
        for key in ("updatedAt", "setBy", "appliedByProfile"):
            if isinstance(data.get(key), str):
                out[key] = data[key]

    # Merge explicit values from the current profile's Hermes plugin settings page
    # (plugins.entries.t3agents.settings) so per-agent config changes take effect.
    # When the host PluginContext is missing/unavailable (or points at another profile),
    # fall back to a direct read-only parse of the profile's config.yaml so stale
    # profile.json values never override default_runtime_mode from config.yaml.
    ctx = None
    try:
        ctx = _active_plugin_ctx()
    except Exception:
        ctx = None
    ctx_usable = ctx is not None and callable(getattr(ctx, "get_config", None))
    yaml_cfg: dict[str, Any] | None = None
    missing = object()

    def _cfg_value(key: str) -> Any:
        nonlocal yaml_cfg
        if ctx_usable:
            val = _plugin_ctx_config_value(key, missing, home)
            if val is not missing and val is not None:
                return val
        if yaml_cfg is None:
            yaml_cfg = _read_plugin_settings_yaml(home)
        return yaml_cfg.get(key, missing)

    cfg_enabled = _cfg_value("enabled")
    if isinstance(cfg_enabled, bool):
        out["enabled"] = cfg_enabled
    cfg_allow = _cfg_value("allow_full_access")
    if cfg_allow is missing or cfg_allow is None:
        cfg_allow = _cfg_value("allowFullAccess")
    if isinstance(cfg_allow, bool):
        out["allowFullAccess"] = cfg_allow
    cfg_mode = _cfg_value("default_runtime_mode")
    if cfg_mode is missing or cfg_mode is None:
        cfg_mode = _cfg_value("defaultRuntimeMode")
    if isinstance(cfg_mode, str) and cfg_mode.strip():
        norm = _normalize_runtime_mode(cfg_mode)
        if norm in PROFILE_RUNTIME_MODES:
            out["defaultRuntimeMode"] = norm

    cfg_notify = _cfg_value("notify_completions")
    if cfg_notify is missing or cfg_notify is None:
        cfg_notify = _cfg_value("notifyCompletions")
    if isinstance(cfg_notify, bool):
        out["notifyCompletions"] = cfg_notify
        out["notify_completions"] = cfg_notify
    cfg_join = _cfg_value("batch_join_window_seconds")
    if cfg_join is missing or cfg_join is None:
        cfg_join = _cfg_value("batchJoinWindowSeconds")
    if cfg_join is not missing and cfg_join is not None:
        val = max(0, _coerce_int(cfg_join, int(out["batchJoinWindowSeconds"])))
        out["batchJoinWindowSeconds"] = val
        out["batch_join_window_seconds"] = val
    cfg_poll = _cfg_value("watcher_poll_seconds")
    if cfg_poll is missing or cfg_poll is None:
        cfg_poll = _cfg_value("watcherPollSeconds")
    if cfg_poll is not missing and cfg_poll is not None:
        val = max(1, _coerce_int(cfg_poll, int(out["watcherPollSeconds"])))
        out["watcherPollSeconds"] = val
        out["watcher_poll_seconds"] = val
    cfg_cards = _cfg_value("approval_chat_cards")
    if cfg_cards is missing or cfg_cards is None:
        cfg_cards = _cfg_value("approvalChatCards")
    if isinstance(cfg_cards, bool):
        out["approvalChatCards"] = cfg_cards
        out["approval_chat_cards"] = cfg_cards
    return out


def update_profile_settings(home: str | Path | None = None, **patch: Any) -> dict[str, Any]:
    """Update per-profile settings atomically; full-access is a supported configurable default."""
    if "enabled" in patch and patch["enabled"] is not None:
        if not isinstance(patch["enabled"], bool):
            raise T3LocalError(400, "enabled must be a boolean.", code="invalid_profile_setting")
    if "allowFullAccess" in patch and patch["allowFullAccess"] is not None:
        if not isinstance(patch["allowFullAccess"], bool):
            raise T3LocalError(400, "allowFullAccess must be a boolean.", code="invalid_profile_setting")
    if "defaultRuntimeMode" in patch and patch["defaultRuntimeMode"] is not None:
        mode = _normalize_runtime_mode(str(patch["defaultRuntimeMode"]))
        if mode not in PROFILE_RUNTIME_MODES:
            raise T3LocalError(
                400,
                "defaultRuntimeMode must be one of: full-access, auto-accept-edits, approval-required.",
                code="invalid_profile_setting",
            )
        patch["defaultRuntimeMode"] = mode
    path = profile_file(home)
    current = get_profile_settings(home)
    for key in ("enabled", "allowFullAccess", "defaultRuntimeMode"):
        if patch.get(key) is not None:
            current[key] = patch[key]
    current["schemaVersion"] = PROFILE_SETTINGS_SCHEMA
    current["updatedAt"] = _now_iso()
    current["setBy"] = "user"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return current


def is_profile_enabled(home: str | Path | None = None) -> bool:
    return bool(get_profile_settings(home).get("enabled", True))


def classify_provider_status(
    constraints: list[Any],
    model_count: int,
    ready: bool,
    installed: bool,
) -> tuple[str, str, str | None]:
    """Map provider capabilities + local CLI detection to a user-facing status."""
    try:
        web_settings = f"{web_base_url()}/settings/providers"
    except T3LocalError:
        web_settings = "the configured loopback T3 settings page"
    if ready:
        return "ready", "Ready", None
    if len(constraints) == 0 and model_count == 0 and installed:
        return (
            "needs_auth",
            "Installed · sign-in required",
            f"Local CLI detected and enabled; open {web_settings} and click Sign in to load models.",
        )
    low = " | ".join(str(c).lower() for c in constraints)
    if "disabled" in low:
        if installed:
            return (
                "disabled_installed",
                "Installed · disabled",
                f"Local CLI detected but disabled in T3 Code; enable it at {web_settings}.",
            )
        return "not_installed", "Not installed", None
    if "not installed" in low or "not found" in low:
        return "not_installed", "Not installed", None
    if any(k in low for k in ("sign in", "auth", "login", "token", "credential")):
        return "needs_auth", "Sign-in required", f"Open {web_settings} to finish sign-in."
    return "unavailable", "Unavailable", None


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
    available_text = ", ".join(f"{a['shortName']}({a['dispatchToken']})" for a in available) or "none"
    # Find the provider in the full list to explain why it's not ready.
    any_provider = next((p for p in providers if _provider_matches(p, token)), None)
    if any_provider is not None:
        constraints = any_provider.get("constraints") or []
        if any_provider.get("statusCode") == "needs_auth":
            display = any_provider.get("displayName") or any_provider.get("providerInstanceId") or token
            try:
                settings_url = f"{web_base_url()}/settings/providers"
            except T3LocalError:
                settings_url = "the T3 settings page"
            raise T3LocalError(
                400,
                f"Agent '{display}' is installed and enabled but not signed in yet (no available models). "
                f"Open {settings_url} and click Sign in, then retry.",
                extra={
                    "availableAgents": available,
                    "constraints": constraints,
                    "requestedAgent": token,
                    "providerInstanceId": any_provider.get("providerInstanceId") or "",
                    "statusCode": "needs_auth",
                    "setupHint": any_provider.get("setupHint")
                    or f"Open {settings_url} and click Sign in.",
                },
                code="agent_needs_auth",
            )
        reason = "; ".join(str(c) for c in constraints) if constraints else "no available models"
        raise T3LocalError(
            400,
            f"Local agent '{token}' is not ready ({reason}). Ready now: {available_text}",
            extra={
                "availableAgents": available,
                "constraints": constraints,
                "requestedAgent": token,
                "providerInstanceId": any_provider.get("providerInstanceId") or "",
                "statusCode": any_provider.get("statusCode") or "",
            },
            code="agent_not_ready",
        )
    raise T3LocalError(
        400,
        f"Local agent '{token}' not found (not installed or invalid name). Ready now: {available_text}",
        extra={
            "availableAgents": available,
            "requestedAgent": token,
        },
        code="agent_not_found",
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


def _normalize_runtime_mode(mode: str | None) -> str:
    raw = re.sub(r"[\s_]+", "-", str(mode or "").strip().lower())
    raw = raw.strip("-")
    if raw in ("fullaccess", "full"):
        return "full-access"
    if raw in ("unrestricted", "yolo"):
        return "full-access"
    return raw


def _is_elevated_mode(mode: str | None) -> bool:
    return _normalize_runtime_mode(mode) in ELEVATED_RUNTIME_MODES or str(mode or "").strip().lower() in ELEVATED_RUNTIME_MODES


def entry_owned_by_profile(entry: dict[str, Any] | None, current_profile_key: str | None = None) -> bool:
    """True only for threads started by this Hermes profile (never auto-archive external threads).

    Legacy entries without ``createdByHermes`` count as owned only when they are
    Hermes-bound (non-empty ``hermesSessions``).
    """
    if not isinstance(entry, dict):
        return False
    created = entry.get("createdByHermes")
    if created is False:
        return False
    cur = current_profile_key if current_profile_key is not None else profile_key()
    if created is True:
        owner = entry.get("createdByProfile")
        return owner in (cur, None, "")
    return bool(entry.get("hermesSessions"))


def runtime_escalation_error(exc: Exception, requested_mode: str = "") -> T3LocalError | None:
    """Translate T3's ``runtime_mode_escalation_denied`` refusal into a clean structured English error."""
    text = str(getattr(exc, "detail", None) or exc or "")
    if "runtime_mode_escalation_denied" not in text and "broader than parent mode" not in text:
        return None
    mode = (_normalize_runtime_mode(requested_mode) if requested_mode else "") or "full-access"
    return T3LocalError(
        403,
        (
            f"Local T3 refused to start a child in '{mode}' mode: the MCP tool call was rejected because MCP client "
            "sessions are capped at a narrower runtime mode ('approval-required'), and the WebSocket RPC fallback "
            "launch also failed. Verify the local T3 service and WebSocket RPC authentication (rpc-token), or retry "
            f"with 'approval-required' or 'auto-accept-edits'. T3 detail: {text[:240]}"
        ),
        extra={
            "code": "runtime_mode_escalation_denied",
            "requestedRuntimeMode": mode,
            "detail": text[:400],
        },
        code="runtime_mode_escalation_denied",
    )


def resolve_dispatch_selection(
    providers: list[dict[str, Any]],
    agent: str | None = None,
    model: str | None = None,
    thinking_level: str | None = None,
    runtime_mode: str | None = None,
    *,
    allow_elevated: bool = False,
    confirm_full_access: bool = False,
    default_runtime_mode: str | None = None,
) -> dict[str, Any]:
    """Resolve (modelSelection, runtimeMode, metadata, notices) for a new dispatch."""
    ready = [p for p in providers if p.get("ready")]
    notices: list[dict[str, Any]] = []

    if _clean_agent_token(agent):
        chosen = resolve_agent_provider(providers, agent)
        assert chosen is not None
    else:
        if not ready:
            raise T3LocalError(503, "No ready local T3 provider is available (check Pi or another CLI configuration).")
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
                "message": f"Model '{requested_model}' is not in the {display} shortlist; passing it through to T3 for validation",
            })
        else:
            chosen_model = default_model
            model_obj = next((m for m in models if str(m.get("id")) == chosen_model), None)
            notices.append({
                "code": "model_fallback",
                "field": "model",
                "requested": requested_model,
                "applied": chosen_model,
                "message": f"{display} does not support model '{requested_model}'; fell back to default model '{chosen_model}'",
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

    supported_modes = [str(m) for m in (chosen.get("runtimeModes") or []) if str(m).strip()]
    supported_low: dict[str, str] = {}
    for m in supported_modes:
        supported_low.setdefault(m.lower(), m)
        supported_low.setdefault(_normalize_runtime_mode(m).lower(), m)
    pref = _normalize_runtime_mode(default_runtime_mode or DEFAULT_RUNTIME_MODE) or DEFAULT_RUNTIME_MODE
    preferred_modes = (pref, DEFAULT_RUNTIME_MODE, "approval-required", "auto-accept-edits", "full-access", "ask", "default")
    chosen_mode = ""
    if not supported_modes:
        chosen_mode = pref
    else:
        for pref_mode in preferred_modes:
            hit = supported_low.get(_normalize_runtime_mode(pref_mode).lower())
            if hit:
                chosen_mode = hit
                break
        if not chosen_mode:
            chosen_mode = supported_modes[0]

    requested_mode_raw = (str(runtime_mode).strip() if runtime_mode is not None else "") or None
    requested_mode = _normalize_runtime_mode(requested_mode_raw) if requested_mode_raw else None
    runtime_mode_explicit = False
    elevated = False
    if requested_mode:
        is_elev = _is_elevated_mode(requested_mode)
        hit = supported_low.get(requested_mode.lower())
        if not supported_modes:
            chosen_mode = requested_mode
            runtime_mode_explicit = True
            elevated = is_elev
        elif hit:
            chosen_mode = hit
            runtime_mode_explicit = True
            elevated = is_elev or _is_elevated_mode(hit)
        else:
            elevated = _is_elevated_mode(chosen_mode)
            notices.append({
                "code": "runtime_mode_fallback",
                "field": "runtimeMode",
                "requested": requested_mode_raw,
                "applied": chosen_mode,
                "message": (
                    f"{display} does not support runtime mode '{requested_mode_raw}' "
                    f"(available: {', '.join(supported_modes)}); using '{chosen_mode}'."
                ),
            })
    elif chosen_mode:
        elevated = _is_elevated_mode(chosen_mode)

    return {
        "modelSelection": model_selection,
        "runtimeMode": chosen_mode,
        "runtimeModeExplicit": runtime_mode_explicit,
        "elevated": elevated,
        "requiresElevatedOptIn": False,
        "allowElevated": True,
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
                f"Current thread provider '{cur_pid}' is unavailable. Specify a ready agent via the agent field first.",
                extra={"availableAgents": available, "requestedAgent": cur_pid},
            )
        if not provider.get("ready"):
            constraints = provider.get("constraints") or []
            available = [agent_summary(p) for p in providers if p.get("ready")]
            reason = "; ".join(str(c) for c in constraints) if constraints else "no available models"
            raise T3LocalError(
                400,
                f"Provider '{cur_pid}' is not ready ({reason})",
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
                f"Provider '{pid}' does not support model '{requested_model}' (available: {', '.join(model_ids) or 'none'})",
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
                text_values = ", ".join(model_ids) or "none"
                raise T3LocalError(
                    400,
                    f"Model '{target_model}' does not support thinking level settings (current provider '{pid}' models: {text_values})",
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
                    f"Model '{target_model}' does not support thinking level '{req}' (allowed: {', '.join(values)})",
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
    "gpt", "o1", "o3", "o4", "haiku", "grok", "cursor", "kiro", "muse", "aider", "cline",
    "goose", "amp", "kimi", "qwen", "copilot", "droid", "auggie", "acp", "llm", "ai",
    "the", "can", "you", "we", "i", "should", "would", "could", "what", "how", "why",
    "make", "made", "get", "got", "set", "add", "new", "old", "all", "some", "any", "not",
})

_ZH_ALIAS_TERMS: tuple[tuple[str, str], ...] = (
    ("通信测试", "comm-test"),
    ("连通性", "ping-test"),
    ("完整内容", "content"),
    ("单元测试", "unit-test"),
    ("集成测试", "integration-test"),
    ("国际化", "i18n"),
    ("通信", "comm"),
    ("回归", "regression"),
    ("单测", "unit-test"),
    ("测试", "test"),
    ("登录", "login"),
    ("认证", "auth"),
    ("鉴权", "auth"),
    ("授权", "permission"),
    ("权限", "permission"),
    ("配对", "pair"),
    ("图标", "icon"),
    ("界面", "ui"),
    ("样式", "style"),
    ("布局", "layout"),
    ("主题", "theme"),
    ("抽屉", "drawer"),
    ("弹窗", "dialog"),
    ("按钮", "button"),
    ("面板", "panel"),
    ("控制台", "console"),
    ("重构", "refactor"),
    ("优化", "optimize"),
    ("性能", "perf"),
    ("修复", "fix"),
    ("排查", "debug"),
    ("调试", "debug"),
    ("报错", "fix"),
    ("异常", "fix"),
    ("错误", "err"),
    ("检查", "check"),
    ("审查", "review"),
    ("评审", "review"),
    ("验证", "verify"),
    ("校验", "validate"),
    ("巡检", "audit"),
    ("审计", "audit"),
    ("清理", "cleanup"),
    ("缓存", "cache"),
    ("同步", "sync"),
    ("刷新", "refresh"),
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
    ("导出", "export"),
    ("导入", "import"),
    ("迁移", "migrate"),
    ("归档", "archive"),
    ("分页", "pagination"),
    ("列表", "list"),
    ("过滤", "filter"),
    ("排序", "sort"),
    ("聚合", "group"),
    ("文案", "copy"),
    ("模型", "model"),
    ("配置", "config"),
    ("数据库", "db"),
    ("接口", "api"),
    ("网络", "network"),
    ("代理", "proxy"),
    ("并发", "concurrency"),
    ("超时", "timeout"),
    ("断线", "reconnect"),
    ("重试", "retry"),
    ("安全", "security"),
    ("兼容", "compat"),
    ("日志", "log"),
    ("设计", "design"),
    ("规划", "plan"),
    ("命名", "naming"),
    ("插件", "plugin"),
    ("技能", "skill"),
    ("记忆", "memory"),
    ("索引", "index"),
    ("统计", "stats"),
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


def normalize_target(raw: str | None) -> str:
    """Normalize a target reference (alias/threadId/@t3:mention) from chat/API input."""
    t = str(raw or "").strip()
    changed = True
    while changed and t:
        changed = False
        prev = t
        t = t.strip().strip("`").strip().strip('"').strip("'").strip()
        low = t.lower()
        for pfx in ("@t3:", "t3:", "@t3-", "t3-", "@"):
            if low.startswith(pfx):
                t = t[len(pfx):].strip()
                changed = True
                break
        else:
            if t.startswith(":") or t.startswith("："):
                t = t[1:].strip()
                changed = True
        if t != prev:
            changed = True
    t = t.rstrip(".,;:!?，。；：！？、").rstrip("`").strip()
    return t


def _strip_alias_prefix(target: str) -> str:
    return normalize_target(target)


def _sanitize_alias_slug(raw: str | None, max_len: int = 16) -> str:
    s = _strip_alias_prefix(raw or "")
    if not s:
        return ""
    cleaned = re.sub(r"[^a-z0-9-]+", "-", s.lower())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-")
    if len(cleaned) > max_len:
        parts = cleaned.split("-")
        acc: list[str] = []
        for part in parts:
            cand = "-".join([*acc, part])
            if len(cand) <= max_len:
                acc.append(part)
            else:
                break
        cleaned = "-".join(acc) if acc else cleaned[:max_len].rstrip("-")
    return cleaned


def _extract_task_tokens(title: str | None = None, message: str | None = None) -> list[str]:
    """Extract up to 3 meaningful ASCII kebab tokens from title/message."""
    sources = [str(s).strip() for s in (title, message) if isinstance(s, str) and s.strip()]
    for text in sources:
        if text.startswith("mcp:") or text.startswith("thread:"):
            continue
        cleaned = re.sub(r"@t3(?::|-)?[A-Za-z0-9_.-]*", " ", text, flags=re.I)
        cleaned = re.sub(r"\bt3-[a-z0-9_-]+", " ", cleaned, flags=re.I)

        en_hits: list[tuple[int, str]] = []
        for m in re.finditer(r"[A-Za-z][A-Za-z0-9_]{1,20}", cleaned):
            tok_raw = m.group(0)
            if "_" in tok_raw:
                parts = [p.lower() for p in tok_raw.split("_") if p]
            else:
                parts = [tok_raw.lower()]
            for tok in parts:
                tok = re.sub(r"[^a-z0-9]+", "-", tok).strip("-")
                if not tok or tok in _ALIAS_STOPWORDS or len(tok) < 2:
                    continue
                if re.fullmatch(r"v?\d+", tok):
                    continue
                en_hits.append((m.start(), tok))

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

        tokens: list[str] = []
        seen: set[str] = set()
        # Prefer ASCII technical words, then Chinese task-concept mappings.
        for _pos, slug in sorted(en_hits + zh_hits, key=lambda x: (0 if x in en_hits else 1, x[0])):
            for part in slug.split("-"):
                if not part or part in seen or part in _ALIAS_STOPWORDS:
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
                return tokens
    return []


def suggest_task_alias_with_source(
    title: str | None = None,
    message: str | None = None,
    provider_id: str | None = None,
) -> dict[str, Any]:
    """Return {'alias', 'source', 'tokens'} derived from task title/message."""
    sources = [("title", title), ("message", message)]
    for source, text in sources:
        if not isinstance(text, str) or not text.strip():
            continue
        if text.strip().startswith(("mcp:", "thread:")):
            continue
        tokens = _extract_task_tokens(title=text if source == "title" else None,
                                      message=text if source == "message" else None)
        if tokens:
            slug = _sanitize_alias_slug("-".join(tokens), max_len=16)
            if slug and len(slug) >= 2:
                return {"alias": slug, "source": f"task_{source}", "tokens": tokens}
    return {"alias": "", "source": "fallback", "tokens": []}


def suggest_task_alias(title: str | None = None, message: str | None = None, provider_id: str | None = None) -> str:
    """Derive a short, task-descriptive ASCII kebab-case alias (<=16 chars) from title/message."""
    return str(suggest_task_alias_with_source(title=title, message=message, provider_id=provider_id).get("alias") or "")


def _is_generic_title(title: str | None) -> bool:
    low = str(title or "").strip().lower()
    return low in ("", "local subagent", "local agent", "new thread", "subagent", "untitled", "new subagent")


def _meaningful_task_slug(title: str | None, message: str | None) -> tuple[str, str]:
    info = suggest_task_alias_with_source(title=title, message=message)
    return str(info.get("alias") or ""), str(info.get("source") or "fallback")


def _same_project_root(a: str | None, b: str | None) -> bool:
    na, nb = normalize_path(a), normalize_path(b)
    if not na or not nb:
        return False
    if "/.t3/scratch" in na or "/.t3/scratch" in nb:
        return False
    return na == nb or na.startswith(nb + "/") or nb.startswith(na + "/")


def classify_entry(
    entry: dict[str, Any],
    *,
    now_ts: float,
    ttl_days: int,
    hermes_session_ids: list[str] | tuple[str, ...] = (),
    cwd: str | None = None,
    workspace: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Single source of truth for top-level subagent classification (mutually exclusive)."""
    tid = str(entry.get("threadId") or "")
    is_child = bool(entry.get("parentThreadId")) or tid.startswith("thread:delegated-task:")
    archived = bool(entry.get("archived"))
    last_ts = _parse_iso_ts(entry.get("lastActiveAt")) or _parse_iso_ts(entry.get("createdAt")) or now_ts
    age_days = max(0.0, (now_ts - last_ts) / 86400.0)
    expired = bool(ttl_days > 0 and not archived and age_days >= ttl_days)
    sessions = [str(s) for s in (entry.get("hermesSessions") or []) if s]
    bound_ids = [s for s in sessions if s in set(hermes_session_ids or [])]
    bound = bool(bound_ids)
    e_pid = str(entry.get("projectId") or "")
    same_project = False
    if project_id and e_pid and e_pid == str(project_id):
        same_project = True
    else:
        for cand in (cwd, workspace):
            if _same_project_root(entry.get("workspaceRoot"), cand):
                same_project = True
                break
    if archived:
        category = "archived"
    elif is_child:
        category = "child"
    elif expired:
        category = "expired"
    elif bound:
        category = "current"
    elif same_project:
        category = "project"
    else:
        category = "other"
    return {
        "category": category,
        "isChild": is_child,
        "archived": archived,
        "expired": expired,
        "bound": bound,
        "boundSessionIds": bound_ids,
        "sameProject": same_project,
        "ageDays": round(age_days, 2),
    }


def is_terminal_thread_status(status: Any) -> bool:
    """True when a T3 thread status represents a finished run (never for active states)."""
    value = str(status or "").strip().lower()
    if not value or value in ACTIVE_THREAD_STATUSES:
        return False
    return value in TERMINAL_THREAD_STATUSES


def is_active_thread_status(status: Any) -> bool:
    """True for statuses that indicate the sub-agent is still working/starting."""
    return str(status or "").strip().lower() in ACTIVE_THREAD_STATUSES


def build_completion_notice(
    alias: str,
    thread_id: str,
    status: str,
    *,
    batch_id: str = "",
    batch: bool = False,
    members: list[dict[str, Any]] | None = None,
) -> str:
    """Build the visible English completion notice injected into the main conversation."""
    clean_alias = _strip_alias_prefix(str(alias or thread_id or "").strip())
    tid = str(thread_id or "").strip()
    st = str(status or "completed").strip() or "completed"
    if not batch:
        return (
            f"[T3Agents notice] Sub-agent @t3:{clean_alias} (thread {tid}) finished (status: {st}). "
            f'Read its result with local_t3_read(target="@t3:{clean_alias}") and summarize it for me.'
        )
    member_bits: list[str] = []
    for item in members or []:
        if not isinstance(item, dict):
            continue
        m_alias = _strip_alias_prefix(str(item.get("alias") or item.get("threadId") or "").strip())
        m_tid = str(item.get("threadId") or "").strip()
        m_status = str(item.get("status") or "completed").strip() or "completed"
        if m_alias or m_tid:
            member_bits.append(f"@t3:{m_alias} (thread {m_tid}, status: {m_status})")
    count = len(member_bits) or len(members or []) or 1
    batch_label = str(batch_id or "").strip() or "default"
    parts = [f"[T3Agents notice] All {count} sub-agents in batch '{batch_label}' have finished."]
    if member_bits:
        parts.append("Members: " + ", ".join(member_bits) + ".")
    parts.append(
        'Read each result with local_t3_read(target="@t3:<alias>") and summarize the whole batch systematically for me.'
    )
    return " ".join(parts)


def _card_text(value: Any, limit: int = 2000) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        return text[: max(0, limit - 1)] + "…"
    return text


def build_batch_progress_card_payload(
    thread_id: str,
    alias: str,
    status: str,
    batch_id: str,
    done: int,
    total: int,
) -> dict[str, Any]:
    """Build a valid post_card payload for one finished member of a batch."""
    tid = str(thread_id or "").strip()
    clean_alias = _strip_alias_prefix(str(alias or tid).strip())
    st = str(status or "completed").strip() or "completed"
    bid = str(batch_id or "").strip()
    digest = hashlib.sha1(f"{bid}|{tid}|{st}".encode("utf-8")).hexdigest()[:20]
    card_id = f"t3a-batch-{digest}"
    attrs = {
        "id": tid or clean_alias,
        "alias": clean_alias,
        "status": st,
        "mode": "batch",
        "batch": bid,
        "done": str(int(done)),
        "total": str(int(total)),
    }
    text = _card_text(
        f"T3Agents batch '{bid or 'default'}': @t3:{clean_alias} finished with status {st} ({int(done)}/{int(total)} done).",
        2000,
    )
    return {"id": card_id, "text": text, "directive": {"name": "t3agents", "attrs": attrs}}


def build_approval_card_payload(
    thread_id: str,
    alias: str,
    request_id: str,
    *,
    kind: str = "approval",
    summary: str = "",
    title: str = "",
) -> dict[str, Any]:
    """Build a post_card payload for a pending sub-agent approval.

    Respects host post_card limits: card id ``[A-Za-z0-9_-]{1,64}``, text <= 2000,
    directive name ``t3agents``, string attrs <= 16 keys and <= 2048 JSON chars.
    """
    tid = str(thread_id or "").strip()
    clean_alias = _strip_alias_prefix(str(alias or tid).strip())
    rid = str(request_id or "").strip()
    kind_s = _card_text(kind or "approval", 40) or "approval"
    summary_s = _card_text(summary or "", 240)
    title_s = _card_text(title or "", 120)
    digest = hashlib.sha1(f"{tid}|{rid}".encode("utf-8")).hexdigest()[:20]
    card_id = f"t3a-ap-{digest}"
    label = f"@{clean_alias}" if clean_alias else tid
    text = _card_text(
        f"T3Agents approval required for {label} (thread {tid}): {summary_s or kind_s}",
        2000,
    )
    attrs: dict[str, str] = {
        "id": tid or clean_alias,
        "alias": clean_alias,
        "mode": "approval",
        "approval": rid,
        "kind": kind_s,
        "summary": summary_s,
    }
    if title_s:
        attrs["title"] = title_s
    while len(json.dumps(attrs, ensure_ascii=False)) > 2048 and attrs.get("summary"):
        attrs["summary"] = attrs["summary"][:-16]
    attrs = {str(k): str(v) for k, v in attrs.items()}
    return {"id": card_id, "text": text, "directive": {"name": "t3agents", "attrs": attrs}}


def resolve_route_session_key(hermes_session_id: str | None = None) -> str | None:
    """Resolve the Hermes gateway route session_key for background injection/cards.

    Prefers the live gateway session scope (``sessionKey``), then falls back to a
    read-only lookup in the active profile's ``state.db``.
    """
    try:
        live_key = str(current_hermes_session_ids().get("sessionKey") or "").strip()
        if live_key:
            return live_key
    except Exception:
        pass
    sid = str(hermes_session_id or "").strip()
    if not sid:
        return None
    try:
        sdb = hermes_home() / "state.db"
        if not sdb.is_file():
            return None
        con = sqlite3.connect(f"file:{sdb}?mode=ro", uri=True, timeout=2.0)
        try:
            row = con.execute(
                "SELECT session_key FROM sessions "
                "WHERE id = ? OR session_key = ? OR chat_id = ? "
                "ORDER BY COALESCE(last_activity_at, started_at, 0) DESC LIMIT 1",
                (sid, sid, sid),
            ).fetchone()
        finally:
            con.close()
        if row and str(row[0] or "").strip():
            return str(row[0]).strip()
    except Exception:
        pass
    return None


class RegistryStore:
    """Thread-safe, atomic JSON registry under the active profile's plugin-data dir."""

    def __init__(self, path: Path | None = None) -> None:
        self._fixed_path = Path(path) if path is not None else None
        self._lock = threading.RLock()

    @property
    def _path(self) -> Path:
        return self._fixed_path if self._fixed_path is not None else registry_file()

    def _load_unlocked(self) -> dict[str, Any]:
        path = self._path
        default = {
            "version": 3,
            "settings": {"ttlDays": DEFAULT_TTL_DAYS},
            "threads": {},
            "batches": {},
            "notices": [],
        }
        if not path.exists():
            return default
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("invalid registry root")
        except Exception:
            return default
        version = int(data.get("version") or 1)
        if version < 2:
            data["version"] = 2
            data.setdefault("ownerProfileKey", profile_key())
            version = 2
        if version < 3:
            data["version"] = 3
        data.setdefault("version", 3)
        settings = data.setdefault("settings", {})
        if not isinstance(settings, dict):
            data["settings"] = {"ttlDays": DEFAULT_TTL_DAYS}
        if data["settings"].get("ttlDays") in (None, 7, 30):
            data["settings"]["ttlDays"] = DEFAULT_TTL_DAYS
        if not isinstance(data.get("threads"), dict):
            data["threads"] = {}
        for entry in data["threads"].values():
            if isinstance(entry, dict):
                entry.setdefault("watch", None)
        if not isinstance(data.get("batches"), dict):
            data["batches"] = {}
        if not isinstance(data.get("notices"), list):
            data["notices"] = []
        return data

    def _save_unlocked(self, data: dict[str, Any]) -> None:
        path = self._path
        path.parent.mkdir(parents=True, exist_ok=True)
        data["version"] = max(3, int(data.get("version") or 3))
        data.setdefault("ownerProfileKey", profile_key())
        if not isinstance(data.get("batches"), dict):
            data["batches"] = {}
        if not isinstance(data.get("notices"), list):
            data["notices"] = []
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)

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
            if cand:
                if cand.lower() not in existing_aliases:
                    return cand
                slug_pref = _sanitize_alias_slug(cand, max_len=16) or "task"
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

    def _record_alias_history(self, entry: dict[str, Any], old_alias: str) -> None:
        old = str(old_alias or "").strip()
        if not old:
            return
        history = entry.setdefault("aliasHistory", [])
        if not isinstance(history, list):
            history = []
            entry["aliasHistory"] = history
        if any(isinstance(h, dict) and str(h.get("alias", "")).lower() == old.lower() for h in history):
            return
        history.append({"alias": old, "replacedAt": _now_iso()})
        if len(history) > 20:
            del history[:-20]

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
                archived_explicit = ("archived" in t) or ("archivedAt" in t) or bool(t.get("archived"))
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

                entry = reg_threads.get(tid)
                if entry is None:
                    if _is_generic_title(title):
                        task_slug = ""
                        alias_source = "fallback"
                    else:
                        task_slug, alias_source = _meaningful_task_slug(title, None)
                    alias = self._generate_unique_alias(prov_id, existing_aliases, preferred=task_slug or None, title=title)
                    existing_aliases.add(alias.lower())
                    reg_threads[tid] = {
                        "alias": alias,
                        "aliasSource": alias_source if task_slug else "fallback",
                        "aliasManual": False,
                        "aliasHistory": [],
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
                        "archived": archived if archived_explicit else False,
                        "ttlDays": default_ttl,
                        "runtimeMode": t.get("runtimeMode") or "",
                        "interactionMode": t.get("interactionMode") or "",
                        "modelOptions": options_to_dict(ms.get("options")) if "options" in ms else {},
                        "thinkingOptionId": t.get("thinkingOptionId") or "",
                        "thinkingLevel": t.get("thinkingLevel") or "",
                        "thinkingSupported": bool(t.get("thinkingSupported") or False),
                        "createdByHermes": False,
                        "watch": None,
                    }
                    changed = True
                else:
                    updates = {
                        "projectId": pid or entry.get("projectId", ""),
                        "projectName": pname or entry.get("projectName", ""),
                        "workspaceRoot": wroot or entry.get("workspaceRoot", ""),
                        "providerInstanceId": prov_id or entry.get("providerInstanceId", ""),
                        "model": model_id or entry.get("model", ""),
                        "title": title or entry.get("title", tid),
                        "status": status or entry.get("status", "idle"),
                        "parentThreadId": parent_tid or entry.get("parentThreadId"),
                        "waitingForInput": waiting_for_input,
                        "runCount": run_count,
                        "updatedAt": updated_at,
                        "link": t.get("link") or entry.get("link") or link,
                    }
                    for k, v in updates.items():
                        if entry.get(k) != v:
                            entry[k] = v
                            changed = True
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
                    if archived_explicit and bool(entry.get("archived")) != archived:
                        entry["archived"] = archived
                        changed = True
                    cur_ts = _parse_iso_ts(entry.get("lastActiveAt")) or 0.0
                    new_ts = _parse_iso_ts(updated_at) or 0.0
                    if new_ts > cur_ts:
                        entry["lastActiveAt"] = updated_at
                        changed = True
                    entry.setdefault("aliasHistory", [])
                    entry.setdefault("aliasSource", "manual")
                    entry.setdefault("aliasManual", True)

            if changed:
                self._save_unlocked(data)
            return data

    def upsert_thread(
        self,
        thread_id: str,
        *,
        alias: str | None = None,
        alias_source: str | None = None,
        project_id: str = "",
        project_name: str = "",
        workspace_root: str = "",
        provider_id: str = "",
        model: str = "",
        title: str = "",
        message: str = "",
        hermes_session_id: str | None = None,
        hermes_session_ids: list[str] | tuple[str, ...] | None = None,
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
                preferred_alias = _strip_alias_prefix(alias) if alias else ""
                inferred_source = alias_source
                if not preferred_alias:
                    preferred_alias, inferred_source = _meaningful_task_slug(title, message)
                if preferred_alias:
                    if preferred_alias.lower() in existing_aliases:
                        if alias:
                            raise T3LocalError(
                                400,
                                f"Alias '{preferred_alias}' is already used by another thread.",
                                code="alias_conflict",
                            )
                        choice = self._generate_unique_alias(provider_id, existing_aliases, preferred=preferred_alias)
                    else:
                        choice = preferred_alias
                    source = alias_source or (inferred_source if inferred_source != "fallback" else "explicit")
                    if not alias and inferred_source == "fallback":
                        source = "explicit"
                else:
                    choice = self._generate_unique_alias(provider_id, existing_aliases)
                    source = alias_source or "fallback"
                entry = {
                    "alias": choice,
                    "aliasSource": source,
                    "aliasManual": bool(alias),
                    "aliasHistory": [],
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
                    "hermesProfile": profile_label(),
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
                    "createdByHermes": True,
                    "createdByProfile": profile_key(),
                    "watch": None,
                }
                reg_threads[thread_id] = entry
            else:
                if entry.get("createdByHermes") is not True:
                    entry["createdByHermes"] = True
                if not entry.get("createdByProfile"):
                    entry["createdByProfile"] = profile_key()
                entry.setdefault("status", "idle")
                entry.setdefault("parentThreadId", None)
                entry.setdefault("waitingForInput", False)
                entry.setdefault("runCount", 0)
                entry.setdefault("updatedAt", now)
                entry.setdefault("link", thread_web_url(thread_id))
                entry.setdefault("aliasHistory", [])
                entry.setdefault("aliasSource", "manual")
                entry.setdefault("aliasManual", True)
                entry.setdefault("watch", None)
                if alias:
                    clean_alias = _strip_alias_prefix(alias)
                    if clean_alias and clean_alias.lower() != str(entry.get("alias", "")).lower():
                        if clean_alias.lower() in existing_aliases:
                            raise T3LocalError(
                                400,
                                f"Alias '{clean_alias}' is already used by another thread.",
                                code="alias_conflict",
                            )
                        self._record_alias_history(entry, str(entry.get("alias") or ""))
                        entry["alias"] = clean_alias
                        entry["aliasSource"] = alias_source or "explicit"
                        entry["aliasManual"] = True
                elif not entry.get("aliasManual", True) and entry.get("aliasSource") == "fallback":
                    new_slug, new_source = _meaningful_task_slug(title, message)
                    if new_slug and new_slug.lower() not in existing_aliases:
                        self._record_alias_history(entry, str(entry.get("alias") or ""))
                        entry["alias"] = new_slug
                        entry["aliasSource"] = alias_source or new_source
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

            sessions = entry.setdefault("hermesSessions", [])
            if not isinstance(sessions, list):
                sessions = []
                entry["hermesSessions"] = sessions
            for sid in [hermes_session_id, *(hermes_session_ids or [])]:
                if isinstance(sid, str) and sid.strip() and sid not in sessions:
                    sessions.append(sid.strip())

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

    def _resolve_unlocked(self, data: dict[str, Any], target: str, *, include_archived: bool = True) -> dict[str, Any] | None:
        details = self._resolve_detailed_unlocked(data, target, include_archived=include_archived)
        return details.get("entry")

    def _resolve_detailed_unlocked(self, data: dict[str, Any], target: str, *, include_archived: bool = True) -> dict[str, Any]:
        threads = data.get("threads") or {}
        clean = normalize_target(target)
        candidates_all = []
        for tid, entry in threads.items():
            if not isinstance(entry, dict):
                continue
            candidates_all.append({
                "alias": entry.get("alias"),
                "threadId": tid,
                "title": entry.get("title"),
                "archived": bool(entry.get("archived")),
            })
        if not clean:
            return {"entry": None, "reason": "empty_target", "candidates": candidates_all[:20], "matchedBy": None}
        low = clean.lower()
        if clean in threads:
            entry = dict(threads[clean])
            entry["matchedBy"] = "thread_id"
            return {"entry": entry, "reason": "ok", "candidates": [], "matchedBy": "thread_id"}
        for tid, entry in threads.items():
            if not isinstance(entry, dict):
                continue
            if str(entry.get("alias", "")).lower() == low:
                out = dict(entry)
                out["matchedBy"] = "alias"
                return {"entry": out, "reason": "ok", "candidates": [], "matchedBy": "alias"}
        for tid, entry in threads.items():
            if not isinstance(entry, dict):
                continue
            for hist in entry.get("aliasHistory") or []:
                if isinstance(hist, dict) and str(hist.get("alias", "")).lower() == low:
                    out = dict(entry)
                    out["matchedBy"] = "alias_history"
                    return {"entry": out, "reason": "ok", "candidates": [], "matchedBy": "alias_history"}
        prefix_hits = []
        for tid, entry in threads.items():
            if not isinstance(entry, dict):
                continue
            alias_low = str(entry.get("alias", "")).lower()
            if alias_low.startswith(low):
                prefix_hits.append((tid, entry))
        if len(prefix_hits) == 1:
            tid, entry = prefix_hits[0]
            out = dict(entry)
            out["matchedBy"] = "alias_prefix"
            return {"entry": out, "reason": "ok", "candidates": [], "matchedBy": "alias_prefix"}
        if len(prefix_hits) > 1:
            return {
                "entry": None,
                "reason": "ambiguous_alias",
                "candidates": [{"alias": e.get("alias"), "threadId": tid, "title": e.get("title"), "archived": bool(e.get("archived"))} for tid, e in prefix_hits[:20]],
                "matchedBy": None,
            }
        title_hits = []
        for tid, entry in threads.items():
            if not isinstance(entry, dict):
                continue
            title_low = str(entry.get("title", "")).strip().lower()
            if title_low == low:
                title_hits.append((tid, entry))
        if len(title_hits) == 1:
            tid, entry = title_hits[0]
            out = dict(entry)
            out["matchedBy"] = "title"
            return {"entry": out, "reason": "ok", "candidates": [], "matchedBy": "title"}
        tid_prefix = [(tid, e) for tid, e in threads.items() if tid.lower().startswith(low)]
        if len(tid_prefix) == 1:
            tid, entry = tid_prefix[0]
            out = dict(entry)
            out["matchedBy"] = "thread_id_prefix"
            return {"entry": out, "reason": "ok", "candidates": [], "matchedBy": "thread_id_prefix"}
        return {"entry": None, "reason": "not_found", "candidates": candidates_all[:20], "matchedBy": None}

    def resolve(self, target: str, *, include_archived: bool = True) -> dict[str, Any] | None:
        with self._lock:
            data = self._load_unlocked()
            return self._resolve_unlocked(data, target, include_archived=include_archived)

    def resolve_detailed(self, target: str, *, include_archived: bool = True) -> dict[str, Any]:
        with self._lock:
            data = self._load_unlocked()
            return self._resolve_detailed_unlocked(data, target, include_archived=include_archived)

    def bind_session(
        self,
        target: str,
        hermes_session_id: str | list[str] | None = None,
        *,
        hermes_session_ids: list[str] | None = None,
        bind: bool = True,
        new_alias: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            data = self._load_unlocked()
            threads = data["threads"]
            details = self._resolve_detailed_unlocked(data, target)
            entry = details.get("entry")
            if entry is None:
                extra = {"candidates": details.get("candidates") or []}
                raise T3LocalError(
                    404,
                    f"Local sub-agent '{target}' not found.",
                    extra=extra,
                    code="target_not_found",
                )
            found_tid = entry["threadId"]
            entry = threads[found_tid]
            if new_alias is not None:
                clean_new = _strip_alias_prefix(new_alias)
                if not clean_new:
                    raise T3LocalError(400, "alias cannot be empty", code="alias_empty")
                for tid, other in threads.items():
                    if tid != found_tid and str(other.get("alias", "")).lower() == clean_new.lower():
                        raise T3LocalError(
                            400,
                            f"Alias '{clean_new}' is already used by thread {tid}.",
                            code="alias_conflict",
                        )
                if str(entry.get("alias", "")).lower() != clean_new.lower():
                    self._record_alias_history(entry, str(entry.get("alias") or ""))
                    entry["alias"] = clean_new
                    entry["aliasSource"] = "explicit"
                    entry["aliasManual"] = True

            ids: list[str] = []
            if isinstance(hermes_session_id, list):
                ids.extend(str(s) for s in hermes_session_id if s)
            elif isinstance(hermes_session_id, str) and hermes_session_id.strip():
                ids.append(hermes_session_id.strip())
            for s in hermes_session_ids or []:
                if isinstance(s, str) and s.strip():
                    ids.append(s.strip())
            if ids:
                sessions = entry.setdefault("hermesSessions", [])
                if not isinstance(sessions, list):
                    sessions = []
                    entry["hermesSessions"] = sessions
                if bind:
                    for sid in ids:
                        if sid not in sessions:
                            sessions.append(sid)
                else:
                    entry["hermesSessions"] = [s for s in sessions if s not in set(ids)]

            self._save_unlocked(data)
            return dict(entry)

    def touch(
        self,
        thread_id: str,
        hermes_session_id: str | list[str] | None = None,
        *,
        hermes_session_ids: list[str] | None = None,
    ) -> None:
        with self._lock:
            data = self._load_unlocked()
            entry = data["threads"].get(thread_id)
            if not entry:
                return
            entry["lastActiveAt"] = _now_iso()
            ids: list[str] = []
            if isinstance(hermes_session_id, str) and hermes_session_id.strip():
                ids.append(hermes_session_id.strip())
            elif isinstance(hermes_session_id, list):
                ids.extend(str(s) for s in hermes_session_id if s)
            ids.extend(str(s) for s in (hermes_session_ids or []) if s)
            if ids:
                sessions = entry.setdefault("hermesSessions", [])
                if not isinstance(sessions, list):
                    sessions = []
                    entry["hermesSessions"] = sessions
                for sid in ids:
                    if sid not in sessions:
                        sessions.append(sid)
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

    def remove_thread(self, thread_id: str) -> bool:
        tid = str(thread_id or "").strip()
        if not tid:
            return False
        with self._lock:
            data = self._load_unlocked()
            if tid in data["threads"]:
                del data["threads"][tid]
                self._save_unlocked(data)
                return True
            return False

    def arm_watch(
        self,
        thread_id: str,
        *,
        session_key: str = "",
        session_id: str = "",
        batch_id: str | None = None,
        last_observed: dict[str, Any] | None = None,
        delivered_run_count: int | None = None,
        notified_run_count: int | None = None,
        approval_seen: list[str] | None = None,
    ) -> dict[str, Any] | None:
        """Arm completion/approval watching for one thread entry."""
        tid = str(thread_id or "").strip()
        if not tid:
            return None
        with self._lock:
            data = self._load_unlocked()
            entry = data["threads"].get(tid)
            if not isinstance(entry, dict):
                return None
            now = _now_iso()
            existing = entry.get("watch") if isinstance(entry.get("watch"), dict) else {}
            old_observed = existing.get("lastObserved") if isinstance(existing.get("lastObserved"), dict) else {}
            if isinstance(last_observed, dict):
                observed = dict(last_observed)
            else:
                observed = {
                    "status": str(entry.get("status") or old_observed.get("status") or "running"),
                    "runCount": int(entry.get("runCount") or old_observed.get("runCount") or 0),
                    "updatedAt": str(entry.get("updatedAt") or now),
                }
            effective_batch = batch_id if batch_id is not None else str(existing.get("batchId") or "")
            delivered = (
                int(delivered_run_count)
                if delivered_run_count is not None
                else int(existing.get("deliveredRunCount") or 0)
            )
            notified = (
                int(notified_run_count)
                if notified_run_count is not None
                else int(existing.get("notifiedRunCount") or 0)
            )
            seen: list[str] = []
            for rid in list(existing.get("approvalSeen") or []) + list(approval_seen or []):
                s = str(rid or "").strip()
                if s and s not in seen:
                    seen.append(s)
            watch = {
                "armedAt": now,
                "sessionKey": str(session_key or existing.get("sessionKey") or ""),
                "sessionId": str(session_id or existing.get("sessionId") or ""),
                "batchId": effective_batch,
                "lastObserved": observed,
                "deliveredRunCount": max(0, delivered),
                "notifiedRunCount": max(0, notified),
                "approvalSeen": seen,
            }
            entry["watch"] = watch
            if effective_batch:
                batches = data.setdefault("batches", {})
                batch = batches.get(effective_batch)
                if not isinstance(batch, dict):
                    batch = {
                        "id": effective_batch,
                        "createdAt": now,
                        "members": [],
                        "state": "collecting",
                        "done": 0,
                        "total": 0,
                    }
                members = batch.setdefault("members", [])
                if not isinstance(members, list):
                    members = []
                    batch["members"] = members
                if tid not in members:
                    members.append(tid)
                batch["updatedAt"] = now
                batches[effective_batch] = batch
            self._save_unlocked(data)
            return dict(entry)

    def update_watch(self, thread_id: str, **fields: Any) -> dict[str, Any] | None:
        """Merge fields into an existing watch record without changing other entry fields."""
        tid = str(thread_id or "").strip()
        if not tid:
            return None
        with self._lock:
            data = self._load_unlocked()
            entry = data["threads"].get(tid)
            if not isinstance(entry, dict):
                return None
            watch = entry.get("watch")
            if not isinstance(watch, dict):
                return dict(entry)
            for key, value in fields.items():
                if value is not None:
                    watch[key] = value
            self._save_unlocked(data)
            return dict(entry)

    def mark_delivered(
        self,
        thread_id: str,
        run_count: int | None = None,
        *,
        status: str | None = None,
    ) -> dict[str, Any] | None:
        """Record that the caller already consumed this run (prevents duplicate notices)."""
        tid = str(thread_id or "").strip()
        if not tid:
            return None
        with self._lock:
            data = self._load_unlocked()
            entry = data["threads"].get(tid)
            if not isinstance(entry, dict):
                return None
            watch = entry.get("watch")
            if not isinstance(watch, dict):
                return dict(entry)
            rc = int(run_count if run_count is not None else (entry.get("runCount") or 0))
            watch["deliveredRunCount"] = max(int(watch.get("deliveredRunCount") or 0), rc)
            watch["notifiedRunCount"] = max(int(watch.get("notifiedRunCount") or 0), rc)
            observed = watch.get("lastObserved") if isinstance(watch.get("lastObserved"), dict) else {}
            if status:
                observed["status"] = str(status)
            observed["runCount"] = max(int(observed.get("runCount") or 0), rc)
            observed.setdefault("updatedAt", _now_iso())
            watch["lastObserved"] = observed
            self._save_unlocked(data)
            return dict(entry)

    def update_batch(self, batch_id: str, **fields: Any) -> dict[str, Any] | None:
        bid = str(batch_id or "").strip()
        if not bid:
            return None
        with self._lock:
            data = self._load_unlocked()
            batches = data.setdefault("batches", {})
            batch = batches.get(bid)
            if not isinstance(batch, dict):
                batch = {"id": bid, "createdAt": _now_iso(), "members": [], "state": "collecting"}
            for key, value in fields.items():
                if value is not None:
                    batch[key] = value
            batch["updatedAt"] = _now_iso()
            batches[bid] = batch
            self._save_unlocked(data)
            return dict(batch)

    def get_batch(self, batch_id: str) -> dict[str, Any] | None:
        bid = str(batch_id or "").strip()
        if not bid:
            return None
        with self._lock:
            data = self._load_unlocked()
            batch = data.get("batches", {}).get(bid)
            return dict(batch) if isinstance(batch, dict) else None

    def list_watched_entries(self) -> dict[str, dict[str, Any]]:
        """Return ``{threadId: entry}`` for entries with a watch record."""
        with self._lock:
            data = self._load_unlocked()
            return {
                tid: dict(entry)
                for tid, entry in data["threads"].items()
                if isinstance(entry, dict) and isinstance(entry.get("watch"), dict)
            }

    def has_pending_watches(self) -> bool:
        """True when at least one watch entry has not converged (still active or unnotified)."""
        with self._lock:
            data = self._load_unlocked()
            for entry in data["threads"].values():
                if not isinstance(entry, dict):
                    continue
                watch = entry.get("watch")
                if not isinstance(watch, dict):
                    continue
                observed = watch.get("lastObserved") if isinstance(watch.get("lastObserved"), dict) else {}
                status = observed.get("status") or entry.get("status")
                if not is_terminal_thread_status(status):
                    return True
                rc = int(entry.get("runCount") or observed.get("runCount") or 0)
                if int(watch.get("notifiedRunCount") or 0) < rc:
                    return True
            return False

    def record_notice(
        self,
        kind: str = "",
        thread_id: str = "",
        *,
        alias: str = "",
        batch_id: str = "",
        title: str = "",
        summary: str = "",
        notice_id: str | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        """Append a bounded fallback notice (max 50, newest kept); returns the notice."""
        if "threadId" in extra and not thread_id:
            thread_id = str(extra.get("threadId") or "")
        if "batchId" in extra and not batch_id:
            batch_id = str(extra.get("batchId") or "")
        if "id" in extra and not notice_id:
            notice_id = str(extra.get("id") or "")
        nid = str(notice_id or uuid.uuid4().hex[:16])
        with self._lock:
            data = self._load_unlocked()
            notices = data.setdefault("notices", [])
            if not isinstance(notices, list):
                notices = []
                data["notices"] = notices
            for existing in notices:
                if isinstance(existing, dict) and existing.get("id") == nid:
                    return dict(existing)
            notice = {
                "id": nid,
                "kind": str(kind or "notice"),
                "threadId": str(thread_id or ""),
                "alias": str(alias or ""),
                "batchId": str(batch_id or ""),
                "title": str(title or ""),
                "summary": str(summary or ""),
                "createdAt": _now_iso(),
                "ackedAt": None,
            }
            notices.append(notice)
            if len(notices) > 50:
                del notices[:-50]
            self._save_unlocked(data)
            return dict(notice)

    def list_notices(self, since: Any = None) -> list[dict[str, Any]]:
        """Return notices (chronological), optionally only those created after ``since``."""
        with self._lock:
            data = self._load_unlocked()
            notices = [dict(n) for n in data.get("notices", []) if isinstance(n, dict)]
        if since is None or since == "":
            return notices
        since_ts: float | None = None
        if isinstance(since, (int, float)):
            since_ts = float(since)
        elif isinstance(since, str):
            since_ts = _parse_iso_ts(since)
            if since_ts is None:
                try:
                    since_ts = float(since)
                except (TypeError, ValueError):
                    since_ts = None
        if since_ts is None:
            return notices
        out: list[dict[str, Any]] = []
        for notice in notices:
            ts = _parse_iso_ts(notice.get("createdAt"))
            if ts is not None and ts > since_ts:
                out.append(notice)
        return out

    def ack_notices(self, ids: Any) -> int:
        """Acknowledge notices by id (list/tuple/set/str, or None for all); returns count."""
        if ids is None:
            target = None
        elif isinstance(ids, str):
            target = {ids}
        else:
            try:
                target = {str(i) for i in ids}
            except TypeError:
                target = {str(ids)}
        with self._lock:
            data = self._load_unlocked()
            notices = data.setdefault("notices", [])
            if not isinstance(notices, list):
                return 0
            now = _now_iso()
            changed = 0
            for notice in notices:
                if not isinstance(notice, dict):
                    continue
                nid = str(notice.get("id") or "")
                if target is not None and nid not in target:
                    continue
                if notice.get("ackedAt") is None:
                    notice["ackedAt"] = now
                    changed += 1
            if changed:
                self._save_unlocked(data)
            return changed

    def list_unseen_completions(self) -> list[dict[str, Any]]:
        """Return unacknowledged completion notices for tool responses."""
        with self._lock:
            data = self._load_unlocked()
            out: list[dict[str, Any]] = []
            for notice in data.get("notices", []):
                if not isinstance(notice, dict):
                    continue
                kind = str(notice.get("kind") or "").lower()
                is_completion = kind in ("completion", "completed", "batch_completion", "batch-completed") or kind.startswith("completion")
                if is_completion and notice.get("ackedAt") is None:
                    out.append(dict(notice))
            return out

    def compute_ttl(self, entry: dict[str, Any], ttl_days: int | None = None, now: float | None = None) -> dict[str, Any]:
        now_ts = now if now is not None else time.time()
        settings = self.get_settings()
        eff_ttl = int(ttl_days) if ttl_days is not None else int(entry.get("ttlDays") or settings.get("ttlDays", DEFAULT_TTL_DAYS))
        last_ts = _parse_iso_ts(entry.get("lastActiveAt")) or _parse_iso_ts(entry.get("createdAt")) or now_ts
        age_days = max(0.0, (now_ts - last_ts) / 86400.0)
        expired = bool(eff_ttl > 0 and not entry.get("archived") and age_days >= eff_ttl)
        return {"ageDays": round(age_days, 2), "expired": expired, "ttlDays": eff_ttl}

    def list_entries(
        self,
        *,
        workspace: str | None = None,
        hermes_session_id: str | None = None,
        hermes_session_ids: list[str] | tuple[str, ...] | None = None,
        ttl_days: int | None = None,
        include_archived: bool = False,
        only_bound: bool = False,
        search: str | None = None,
        cwd: str | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        now_ts = time.time()
        norm_ws = normalize_path(workspace)
        q = (search or "").strip().lower()
        ids: list[str] = []
        if hermes_session_id:
            ids.append(str(hermes_session_id))
        for sid in hermes_session_ids or []:
            if sid and str(sid) not in ids:
                ids.append(str(sid))

        with self._lock:
            data = self._load_unlocked()
            stored_ttl = data["settings"].get("ttlDays")
            if ttl_days is not None:
                eff_ttl = int(ttl_days)
            elif stored_ttl in (None, 7, 30):
                eff_ttl = DEFAULT_TTL_DAYS
            else:
                eff_ttl = int(stored_ttl)
            all_entries = [dict(e) for e in data["threads"].values()]

        cur_profile_home = _profile_home_for_registry_path(self._path) if self._fixed_path is not None else hermes_home()
        peer_overlay = _load_peer_registry_overlay(cur_profile_home) if cur_profile_home is not None else {}
        if peer_overlay:
            for entry in all_entries:
                tid = str(entry.get("threadId") or "").strip()
                if not tid:
                    continue
                peer = peer_overlay.get(tid)
                if not peer:
                    continue
                owned_here = bool(entry.get("createdByHermes") or entry.get("hermesSessions"))
                if not owned_here:
                    entry["hermesProfile"] = peer["hermesProfile"]
                    if peer.get("hermesSessions"):
                        entry["hermesSessions"] = list(peer["hermesSessions"])
                    if peer.get("alias"):
                        entry["alias"] = peer["alias"]
                        if peer.get("aliasSource"):
                            entry["aliasSource"] = peer["aliasSource"]
                    if peer.get("createdByHermes"):
                        entry["createdByHermes"] = True

        all_bound_sids: set[str] = set(ids)
        peer_sids_by_profile: dict[str, set[str]] = {}
        cur_profile_id = _agent_display_name(profile_label(cur_profile_home))[0] if cur_profile_home is not None else "default"
        for entry in all_entries:
            e_prof = str(entry.get("hermesProfile") or "").strip()
            e_sids = [str(sid).strip() for sid in (entry.get("hermesSessions") or []) if sid and str(sid).strip()]
            if e_prof and e_prof != cur_profile_id:
                bucket = peer_sids_by_profile.setdefault(e_prof, set())
                bucket.update(e_sids)
            else:
                all_bound_sids.update(e_sids)
        grouping_ctx = resolve_hermes_grouping_context(
            session_ids=all_bound_sids,
            home=cur_profile_home,
            peer_session_ids_by_profile=peer_sids_by_profile,
        )
        current_proj_id, current_proj_name = resolve_current_hermes_project(
            grouping_ctx, ids, cwd=cwd
        )
        current_proj_norm_path = ""
        if current_proj_id:
            cur_proj_obj = (grouping_ctx.get("projectsById") or {}).get(current_proj_id) or {}
            current_proj_norm_path = normalize_path(cur_proj_obj.get("primaryPath"))
        current_agent_id = grouping_ctx.get("currentAgentId") or "default"

        counts = {
            "current": 0,
            "project": 0,
            "hermesProject": 0,
            "agent": 0,
            "other": 0,
            "all": 0,
            "allNonArchived": 0,
            "active": 0,
            "expired": 0,
            "archived": 0,
            "children": 0,
            "total": len(all_entries),
        }
        items: list[dict[str, Any]] = []
        for entry in all_entries:
            cls = classify_entry(
                entry,
                now_ts=now_ts,
                ttl_days=eff_ttl,
                hermes_session_ids=ids,
                cwd=cwd,
                workspace=workspace,
                project_id=project_id,
            )
            cat = cls["category"]
            if cat == "child":
                counts["children"] += 1
                continue
            if cat == "archived":
                counts["archived"] += 1
                if not include_archived:
                    continue
            grp = assign_thread_group(entry, grouping_ctx)
            # Only show sub-agents owned by Hermes Desktop agents (exclude external T3 Code threads)
            if grp.get("hermesProfile") == "external":
                continue
            if cat == "expired":
                counts["expired"] += 1
            elif cat in ("current", "project", "other"):
                counts[cat] += 1
            counts["all"] = counts["current"] + counts["project"] + counts["other"]
            counts["active"] = counts["all"]
            counts["allNonArchived"] = counts["active"] + counts["expired"]
            if cat == "archived":
                continue
            grp_proj_norm = normalize_path(grp.get("hermesProjectPath"))
            in_current_project = bool(
                current_proj_id
                and (
                    grp.get("hermesProjectId") == current_proj_id
                    or (current_proj_norm_path and grp_proj_norm and grp_proj_norm == current_proj_norm_path)
                )
            )
            in_current_agent = bool(grp.get("hermesProfile") == current_agent_id)
            if cat != "expired":
                if in_current_project:
                    counts["hermesProject"] += 1
                if in_current_agent:
                    counts["agent"] += 1
            if only_bound and not cls["bound"]:
                continue
            if norm_ws:
                entry_ws = normalize_path(entry.get("workspaceRoot"))
                if entry_ws != norm_ws:
                    continue
            if q:
                hay = " ".join([
                    str(entry.get("alias", "")),
                    str(entry.get("threadId", "")),
                    str(entry.get("title", "")),
                    str(entry.get("projectName", "")),
                    str(entry.get("workspaceRoot", "")),
                    str(entry.get("model", "")),
                    str(grp.get("agentGroupLabel", "")),
                    str(grp.get("projectGroupLabel", "")),
                    str(grp.get("sessionGroupLabel", "")),
                    str(grp.get("groupLabel", "")),
                ]).lower()
                if q not in hay:
                    continue
            items.append({
                **entry,
                **grp,
                "boundToSession": bool(cls["bound"]),
                "boundSessionIds": list(cls["boundSessionIds"]),
                "expired": bool(cls["expired"]),
                "ageDays": cls["ageDays"],
                "ttlDays": eff_ttl,
                "category": cat,
                "isChild": False,
                "sameProject": bool(cls["sameProject"]),
                "inCurrentProject": in_current_project,
                "inCurrentAgent": in_current_agent,
                "currentProjectId": current_proj_id or "",
                "currentProjectName": current_proj_name or "",
                "webUrl": thread_web_url(entry.get("threadId", "")),
            })

        if include_archived:
            for entry in all_entries:
                cls = classify_entry(
                    entry, now_ts=now_ts, ttl_days=eff_ttl, hermes_session_ids=ids,
                    cwd=cwd, workspace=workspace, project_id=project_id,
                )
                if cls["category"] != "archived":
                    continue
                grp = assign_thread_group(entry, grouping_ctx)
                if q and q not in " ".join([
                    *(str(entry.get(k, "")) for k in ("alias", "threadId", "title", "projectName", "model")),
                    str(grp.get("groupLabel", "")),
                ]).lower():
                    continue
                items.append({
                    **entry,
                    **grp,
                    "boundToSession": bool(cls["bound"]),
                    "boundSessionIds": list(cls["boundSessionIds"]),
                    "expired": False,
                    "ageDays": cls["ageDays"],
                    "ttlDays": eff_ttl,
                    "category": "archived",
                    "isChild": False,
                    "sameProject": bool(cls["sameProject"]),
                    "webUrl": thread_web_url(entry.get("threadId", "")),
                })

        order = {"current": 0, "project": 1, "other": 2, "expired": 3, "archived": 4}
        items.sort(key=lambda x: (
            order.get(x.get("category"), 5),
            1 if x.get("archived") else 0,
            -(_parse_iso_ts(x.get("lastActiveAt")) or 0.0),
        ))
        return {
            "items": items,
            "counts": counts,
            "expiredCount": counts["expired"],
            "boundCount": counts["current"],
            "ttlDays": eff_ttl,
        }


_REGISTRIES: dict[str, RegistryStore] = {}
_REGISTRIES_LOCK = threading.Lock()


def get_registry(home: str | Path | None = None) -> RegistryStore:
    target = Path(home) if home is not None else hermes_home()
    key = str(target.resolve())
    with _REGISTRIES_LOCK:
        reg = _REGISTRIES.get(key)
        if reg is None:
            reg = RegistryStore(path=registry_file(target))
            _REGISTRIES[key] = reg
        return reg


class _RegistryProxy:
    """Backward-compatible dynamic proxy resolving the current profile's registry per call."""

    def __getattr__(self, name: str):
        return getattr(get_registry(), name)


registry = _RegistryProxy()
registry = RegistryStore()


# ---------------------------------------------------------------------------
# Project Matching & Hermes Session Workspace Resolution (Sync & Async)
# ---------------------------------------------------------------------------

ORCHESTRATE_MARKER = "T3Agents dispatch guidance (visible instructions):"


_PLUGIN_CTX: Any = None
_PLUGIN_CTX_VAR: contextvars.ContextVar[Any] = contextvars.ContextVar("t3agents_plugin_ctx", default=None)


def _home_from_data_dir(data_dir: Any) -> Path | None:
    try:
        raw = str(data_dir or "").strip()
        if not raw:
            return None
        p = Path(raw)
        # PluginState.data_dir is <home>/plugin-data/<namespace>; parent.parent is <home>.
        if p.parent.parent.name.lower() == str(p.parent.parent.name) and p.parent.name == "plugin-data":
            return p.parent.parent
        if p.parent.name == "plugin-data":
            return p.parent.parent
        return None
    except Exception:
        return None


def set_plugin_context(ctx: Any) -> None:
    """Remember the host PluginContext and bind this execution context to its profile home."""
    global _PLUGIN_CTX
    _PLUGIN_CTX = ctx
    try:
        _PLUGIN_CTX_VAR.set(ctx)
    except Exception:
        pass
    if ctx is None:
        return
    try:
        state = getattr(ctx, "state", None)
        data_dir = getattr(state, "data_dir", None) if state is not None else None
        home = _home_from_data_dir(data_dir)
        if home is not None:
            set_profile_home(home)
    except Exception:
        pass


def _active_plugin_ctx() -> Any:
    ctx = _PLUGIN_CTX_VAR.get()
    return ctx if ctx is not None else _PLUGIN_CTX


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


def current_hermes_session_ids() -> dict[str, Any]:
    """Collect every candidate Hermes session alias from the public gateway session scope."""
    platform = chat_id = sid = skey = ui_id = ""
    try:
        from gateway.session_context import get_session_env  # type: ignore

        platform = str(get_session_env("HERMES_SESSION_PLATFORM", "") or "").strip()
        chat_id = str(get_session_env("HERMES_SESSION_CHAT_ID", "") or "").strip()
        sid = str(get_session_env("HERMES_SESSION_ID", "") or "").strip()
        skey = str(get_session_env("HERMES_SESSION_KEY", "") or "").strip()
        ui_id = str(get_session_env("HERMES_UI_SESSION_ID", "") or "").strip()
    except Exception:
        pass
    primary = ""
    if platform == "local" and chat_id:
        primary = chat_id
    elif sid:
        primary = sid
    elif skey:
        primary = skey
    elif chat_id:
        primary = chat_id
    elif ui_id:
        primary = ui_id
    ids: list[str] = []
    for val in (primary, sid, skey, chat_id, ui_id):
        if val and val not in ids:
            ids.append(val)
    return {
        "ids": ids,
        "primary": primary or None,
        "platform": platform,
        "sessionId": sid,
        "sessionKey": skey,
        "chatId": chat_id,
        "uiSessionId": ui_id,
    }


def current_hermes_session_id() -> str | None:
    """Return the calling Hermes session's primary canonical ID (backward compatible)."""
    return current_hermes_session_ids().get("primary")


def resolve_session_aliases(home: Path | None = None, candidate_ids: list[str] | tuple[str, ...] | None = None) -> list[str]:
    """Expand candidate session IDs to all known aliases via read-only state.db lookup."""
    ids: list[str] = []
    for sid in candidate_ids or []:
        s = str(sid or "").strip()
        if s and s not in ids:
            ids.append(s)
    if not ids:
        return []
    base = Path(home) if home else hermes_home()
    sdb = base / "state.db"
    if not sdb.is_file():
        return ids
    con = None
    try:
        con = sqlite3.connect(f"file:{sdb}?mode=ro", uri=True, timeout=2.0)
        cur = con.cursor()
        try:
            cols = [r[1] for r in cur.execute("PRAGMA table_info(sessions)").fetchall()]
        except Exception:
            cols = ["id", "session_key", "chat_id"]
        if not cols:
            return ids
        search_cols = [c for c in ("id", "session_key", "chat_id") if c in cols]
        if not search_cols:
            return ids
        select_cols = [c for c in ("id", "session_key", "chat_id") if c in cols]
        where = " OR ".join(f"{c} = ?" for c in search_cols)
        for sid in list(ids):
            try:
                rows = cur.execute(
                    f"SELECT {', '.join(select_cols)} FROM sessions WHERE {where} LIMIT 20",
                    tuple([sid] * len(search_cols)),
                ).fetchall()
            except Exception:
                rows = []
            for row in rows:
                for val in row:
                    v = str(val or "").strip()
                    if v and v not in ids:
                        ids.append(v)
    except Exception:
        pass
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
    return ids


def _current_hermes_session_key() -> str | None:
    info = current_hermes_session_ids()
    return info.get("sessionKey") or None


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


def _agent_display_name(raw_profile: str | None) -> tuple[str, str]:
    pid = str(raw_profile or "").strip() or "default"
    if pid.lower() == "external":
        return "external", "T3 Code"
    label = "Hermes" if pid.lower() == "default" else pid
    return pid, label


def _profile_home_for_registry_path(path: Path) -> Path | None:
    """Infer a profile home dir from a standard `<profile>/plugin-data/t3agents/registry.json` path."""
    try:
        if path.parent.name.lower() == "t3agents" and path.parent.parent.name.lower() == "plugin-data":
            return path.parent.parent.parent
    except Exception:
        pass
    return None


def _hermes_root_dir(base: Path) -> Path:
    try:
        if base.parent.name.lower() == "profiles":
            return base.parent.parent
    except Exception:
        pass
    return base


def _discover_profile_homes(current_home: Path) -> dict[str, Path]:
    """Read-only discovery of all Hermes profile homes on the same machine."""
    root = _hermes_root_dir(current_home)
    homes: dict[str, Path] = {}
    if root.is_dir():
        homes["default"] = root
    profiles_dir = root / "profiles"
    if profiles_dir.is_dir():
        try:
            for child in sorted(profiles_dir.iterdir(), key=lambda p: p.name.lower()):
                if child.is_dir():
                    pid = _agent_display_name(child.name)[0]
                    homes[pid] = child
        except Exception:
            pass
    cur_pid = _agent_display_name(profile_label(current_home))[0]
    homes.setdefault(cur_pid, current_home)
    return homes


def _load_peer_registry_overlay(current_home: Path) -> dict[str, dict[str, Any]]:
    """Read-only scan of sibling Hermes profiles' t3agents registries on the same host.

    Returns `{threadId: {hermesProfile, hermesSessions, alias, aliasSource, createdByHermes, updatedAt}}`
    for threads owned (created or session-bound) by another local Hermes profile.
    """
    try:
        cur_resolved = current_home.resolve()
    except Exception:
        cur_resolved = current_home
    cur_pid = _agent_display_name(profile_label(current_home))[0]
    overlay: dict[str, dict[str, Any]] = {}
    for pid, phome in _discover_profile_homes(current_home).items():
        try:
            if phome.resolve() == cur_resolved or pid == cur_pid:
                continue
        except Exception:
            if pid == cur_pid:
                continue
        reg_path = phome / "plugin-data" / "t3agents" / "registry.json"
        if not reg_path.is_file():
            continue
        try:
            raw = json.loads(reg_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        threads = raw.get("threads") if isinstance(raw, dict) else None
        if not isinstance(threads, dict):
            continue
        for tid_raw, entry in threads.items():
            if not isinstance(entry, dict):
                continue
            tid = str(entry.get("threadId") or tid_raw or "").strip()
            if not tid:
                continue
            created = bool(entry.get("createdByHermes"))
            sids = [str(s).strip() for s in (entry.get("hermesSessions") or []) if s and str(s).strip()]
            e_prof = str(entry.get("hermesProfile") or "").strip()
            if not (created or sids or (e_prof and e_prof == pid)):
                continue
            owner_prof = e_prof or pid
            cand = {
                "hermesProfile": owner_prof,
                "hermesSessions": sids,
                "alias": str(entry.get("alias") or "").strip(),
                "aliasSource": str(entry.get("aliasSource") or "").strip(),
                "createdByHermes": created,
                "updatedAt": str(entry.get("updatedAt") or entry.get("lastActiveAt") or ""),
            }
            prev = overlay.get(tid)
            if prev is None:
                overlay[tid] = cand
            else:
                # Prefer createdByHermes=True, then more recent updatedAt
                prev_rank = (1 if prev.get("createdByHermes") else 0, prev.get("updatedAt") or "")
                cand_rank = (1 if cand.get("createdByHermes") else 0, cand.get("updatedAt") or "")
                if cand_rank > prev_rank:
                    overlay[tid] = cand
    return overlay


def _load_profile_grouping_meta(
    base: Path,
    session_ids: set[str] | list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Read-only lookup of one Hermes profile's projects.db and state.db."""
    projects_by_id: dict[str, dict[str, Any]] = {}
    project_paths: list[tuple[str, str, str, str]] = []  # (norm_path, project_id, project_name, raw_path)

    pdb = base / "projects.db"
    if pdb.is_file():
        con = None
        try:
            con = sqlite3.connect(f"file:{pdb}?mode=ro", uri=True, timeout=2.0)
            cur = con.cursor()
            rows = cur.execute(
                "SELECT p.id, p.name, p.primary_path, f.path "
                "FROM projects p LEFT JOIN project_folders f ON f.project_id = p.id "
                "WHERE COALESCE(p.archived, 0) = 0"
            ).fetchall()
            seen_pairs: set[tuple[str, str]] = set()
            for pid_raw, name_raw, primary_path, folder_path in rows:
                pid = str(pid_raw or "").strip()
                if not pid:
                    continue
                pname = str(name_raw or "").strip() or pid
                raw_primary = str(primary_path or folder_path or "").strip()
                proj = projects_by_id.setdefault(
                    pid, {"id": pid, "name": pname, "primaryPath": raw_primary, "paths": []}
                )
                if not proj["primaryPath"] and raw_primary:
                    proj["primaryPath"] = raw_primary
                for cand in (primary_path, folder_path):
                    nc = normalize_path(cand)
                    if nc and (nc, pid) not in seen_pairs:
                        seen_pairs.add((nc, pid))
                        proj["paths"].append(nc)
                        project_paths.append((nc, pid, pname, str(cand or "").strip()))
        except Exception:
            pass
        finally:
            if con is not None:
                try:
                    con.close()
                except Exception:
                    pass
    project_paths.sort(key=lambda item: len(item[0]), reverse=True)

    sessions_by_key: dict[str, dict[str, Any]] = {}
    clean_sids = sorted({str(s).strip() for s in (session_ids or []) if s and str(s).strip()})
    sdb = base / "state.db"
    if clean_sids and sdb.is_file():
        con = None
        try:
            con = sqlite3.connect(f"file:{sdb}?mode=ro", uri=True, timeout=2.0)
            cur = con.cursor()
            cols = {str(r[1]).lower() for r in cur.execute("PRAGMA table_info(sessions)").fetchall()}
            has_profile_col = "profile_name" in cols
            select_cols = (
                "id, session_key, chat_id, title, project_id, cwd, profile_name"
                if has_profile_col
                else "id, session_key, chat_id, title, project_id, cwd, NULL"
            )
            chunk_size = 150
            for idx in range(0, len(clean_sids), chunk_size):
                chunk = clean_sids[idx : idx + chunk_size]
                ph = ",".join("?" for _ in chunk)
                rows = cur.execute(
                    f"SELECT {select_cols} "
                    f"FROM sessions "
                    f"WHERE id IN ({ph}) OR session_key IN ({ph}) OR chat_id IN ({ph}) "
                    f"ORDER BY COALESCE(last_activity_at, started_at, 0) DESC",
                    (*chunk, *chunk, *chunk),
                ).fetchall()
                for sid_raw, skey_raw, cid_raw, title_raw, pid_raw, cwd_raw, prof_raw in rows:
                    canonical = str(sid_raw or skey_raw or cid_raw or "").strip()
                    if not canonical:
                        continue
                    info = {
                        "id": canonical,
                        "title": str(title_raw or "").strip(),
                        "projectId": str(pid_raw or "").strip() or None,
                        "cwd": str(cwd_raw or "").strip() or None,
                        "profileName": str(prof_raw or "").strip() or None,
                    }
                    for k in (sid_raw, skey_raw, cid_raw):
                        ks = str(k or "").strip()
                        if ks and ks not in sessions_by_key:
                            sessions_by_key[ks] = info
        except Exception:
            pass
        finally:
            if con is not None:
                try:
                    con.close()
                except Exception:
                    pass

    return {
        "projectsById": projects_by_id,
        "projectPaths": project_paths,
        "sessionsByKey": sessions_by_key,
    }


def resolve_hermes_grouping_context(
    *,
    session_ids: set[str] | list[str] | tuple[str, ...] | None = None,
    home: str | Path | None = None,
    peer_session_ids_by_profile: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Batch read-only lookup of active Hermes projects (projects.db) and session metadata (state.db).

    Used to build the 3-level hierarchy:
      Level 1: Agent (Hermes / named profile) — always present
      Level 2: Project (active Hermes Project folder from projects.db) — optional (empty if none)
      Level 3: Session (bound Hermes session from state.db) — always present
    """
    base = Path(home) if home is not None else hermes_home()
    cur_agent_id, cur_agent_label = _agent_display_name(profile_label(base))
    cur_meta = _load_profile_grouping_meta(base, session_ids=session_ids)
    profiles_meta: dict[str, dict[str, Any]] = {cur_agent_id: cur_meta}

    if peer_session_ids_by_profile:
        all_homes = _discover_profile_homes(base)
        for peer_pid, peer_sids in peer_session_ids_by_profile.items():
            norm_pid = _agent_display_name(peer_pid)[0]
            if norm_pid == cur_agent_id or norm_pid in profiles_meta:
                continue
            phome = all_homes.get(norm_pid)
            if phome is not None and phome.is_dir():
                profiles_meta[norm_pid] = _load_profile_grouping_meta(phome, session_ids=peer_sids)

    return {
        "currentAgentId": cur_agent_id,
        "currentAgentLabel": cur_agent_label,
        "projectsById": cur_meta["projectsById"],
        "projectPaths": cur_meta["projectPaths"],
        "sessionsByKey": cur_meta["sessionsByKey"],
        "profilesMeta": profiles_meta,
    }


def resolve_current_hermes_project(
    grouping_ctx: dict[str, Any] | None,
    session_ids: list[str] | tuple[str, ...] | set[str] | None = None,
    *,
    cwd: str | None = None,
) -> tuple[str | None, str | None]:
    """Return (project_id, project_name) for the current Hermes session ONLY if it belongs to a Hermes Project."""
    ctx = grouping_ctx or {}
    projects_by_id: dict[str, dict[str, Any]] = ctx.get("projectsById") or {}
    project_paths: list[tuple[str, str, str, str]] = ctx.get("projectPaths") or []
    sessions_by_key: dict[str, dict[str, Any]] = ctx.get("sessionsByKey") or {}

    for sid in session_ids or []:
        sinfo = sessions_by_key.get(str(sid or "").strip())
        if not sinfo:
            continue
        spid = sinfo.get("projectId")
        if spid and spid in projects_by_id:
            return spid, projects_by_id[spid]["name"]
        scwd = normalize_path(sinfo.get("cwd"))
        if scwd and project_paths:
            for norm_proj_path, pid, pname, _raw_path in project_paths:
                if scwd == norm_proj_path or scwd.startswith(norm_proj_path + "/"):
                    return pid, pname

    norm_cwd = normalize_path(cwd)
    if norm_cwd and project_paths:
        for norm_proj_path, pid, pname, _raw_path in project_paths:
            if norm_cwd == norm_proj_path or norm_cwd.startswith(norm_proj_path + "/"):
                return pid, pname

    return None, None


def _short_session_label(session_id: str) -> str:
    s = str(session_id or "").strip()
    if len(s) <= 18:
        return s
    return f"{s[:10]}...{s[-4:]}"


def assign_thread_group(entry: dict[str, Any], grouping_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
    """Classify a thread into the 3-level hierarchy: Agent -> Project (optional) -> Session."""
    ctx = grouping_ctx or {}
    profiles_meta: dict[str, dict[str, Any]] = ctx.get("profilesMeta") or {}
    entry_prof = str(entry.get("hermesProfile") or "").strip()
    meta = profiles_meta.get(entry_prof) if entry_prof and entry_prof in profiles_meta else None
    projects_by_id: dict[str, dict[str, Any]] = (meta or ctx).get("projectsById") or {}
    project_paths: list[tuple[str, str, str, str]] = (meta or ctx).get("projectPaths") or []
    sessions_by_key: dict[str, dict[str, Any]] = (meta or ctx).get("sessionsByKey") or {}

    bound_sids = [str(s).strip() for s in (entry.get("hermesSessions") or []) if s and str(s).strip()]

    # Locate best matched Hermes session metadata
    matched_session: dict[str, Any] | None = None
    matched_project: tuple[str, str, str] | None = None  # (pid, pname, ppath)
    for sid in bound_sids:
        sinfo = sessions_by_key.get(sid)
        if not sinfo:
            continue
        if matched_session is None or (not matched_session.get("title") and sinfo.get("title")):
            matched_session = sinfo
        if matched_project is None:
            spid = sinfo.get("projectId")
            if spid and spid in projects_by_id:
                proj = projects_by_id[spid]
                matched_project = (spid, proj["name"], proj.get("primaryPath") or "")

    # Level 1: Agent (required; unowned external T3 threads do not impersonate currentAgentId)
    is_owned_by_any_hermes = bool(entry_prof or entry.get("createdByHermes") or bound_sids or matched_session)
    if is_owned_by_any_hermes:
        raw_agent = (
            entry_prof
            or (matched_session or {}).get("profileName")
            or ctx.get("currentAgentId")
            or "default"
        )
    else:
        raw_agent = "external"
    agent_id, agent_label = _agent_display_name(raw_agent)

    # Level 2: Project (optional — only real Hermes Projects from projects.db; empty if none)
    if matched_project is None and project_paths:
        for cand_path in ((matched_session or {}).get("cwd"), entry.get("workspaceRoot")):
            norm_ws = normalize_path(cand_path)
            if not norm_ws:
                continue
            for norm_proj_path, pid, pname, raw_path in project_paths:
                if norm_ws == norm_proj_path or norm_ws.startswith(norm_proj_path + "/"):
                    proj = projects_by_id.get(pid) or {}
                    matched_project = (pid, pname, proj.get("primaryPath") or raw_path)
                    break
            if matched_project is not None:
                break

    proj_id, proj_name, proj_path = matched_project if matched_project else ("", "", "")

    # Level 3: Session (required — falls back to __unbound__ only for legacy threads with no session)
    if matched_session:
        sess_id = matched_session["id"]
        sess_title = matched_session.get("title") or ""
        sess_label = sess_title or _short_session_label(sess_id)
    elif bound_sids:
        sess_id = bound_sids[0]
        sess_title = ""
        sess_label = _short_session_label(sess_id)
    else:
        sess_id = "__unbound__"
        sess_title = ""
        sess_label = ""

    return {
        "agentGroupId": f"agent:{agent_id}",
        "agentGroupLabel": agent_label,
        "hermesProfile": agent_id,
        "projectGroupId": f"project:{proj_id}" if proj_id else "",
        "projectGroupLabel": proj_name,
        "hermesProjectId": proj_id,
        "hermesProjectName": proj_name,
        "hermesProjectPath": proj_path,
        "sessionGroupId": f"session:{sess_id}",
        "sessionGroupLabel": sess_label,
        "hermesSessionId": "" if sess_id == "__unbound__" else sess_id,
        "hermesSessionTitle": sess_title,
        # backward-compat summary fields
        "groupKind": "project" if proj_id else ("session" if sess_id != "__unbound__" else "unassigned"),
        "groupId": f"project:{proj_id}" if proj_id else (f"session:{sess_id}" if sess_id != "__unbound__" else "unassigned"),
        "groupLabel": proj_name if proj_id else sess_label,
    }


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
    ctx = _active_plugin_ctx()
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
    home_dir = Path(hermes_home) if hermes_home else globals()["hermes_home"]()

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
    default_runtime_mode: str | None = None,
) -> str:
    """Visible delegation guidance (never hidden; never instructs automatic memory/skill writes)."""
    if mode == "send":
        target_line = f"- Action: reuse the existing subagent via local_t3_send(target=\"{target_or_agent}\", ...)."
    elif target_or_agent:
        target_line = f"- Action: dispatch a new subagent, preferring agent=\"{target_or_agent}\" unless the user asks for another engine."
    else:
        target_line = "- Action: dispatch a new subagent and choose the engine from the user's request or defaults."
    if default_runtime_mode is None:
        try:
            default_runtime_mode = str(get_profile_settings().get("defaultRuntimeMode") or DEFAULT_RUNTIME_MODE)
        except Exception:
            default_runtime_mode = DEFAULT_RUNTIME_MODE
    eff_default_mode = _normalize_runtime_mode(default_runtime_mode)
    if eff_default_mode not in PROFILE_RUNTIME_MODES:
        eff_default_mode = DEFAULT_RUNTIME_MODE
    ctx_bits: list[str] = []
    if workspace:
        ctx_bits.append(f'workspace="{workspace}"')
    if hermes_session_id:
        ctx_bits.append(f'hermes_session_id="{hermes_session_id}"')
    ctx_line = (
        f"- Session context: {', '.join(ctx_bits)}."
        if ctx_bits
        else "- Session context: automatic workspace/session binding will be used."
    )
    lines = [
        ORCHESTRATE_MARKER,
        target_line,
        ctx_line,
        f"- Current profile default runtime mode: {eff_default_mode}.",
        "Follow these visible rules:",
        "1. Parse engine, model, thinking level, runtime mode, and workspace from the user's request. Use local_t3_providers(agent=...) if unsure about model IDs or thinking values.",
        "2. Write a self-contained task prompt for the subagent (it has no parent chat history): include background, paths, constraints, expected output language/format, verifiable evidence for file/command changes, and a reminder not to include plaintext secrets.",
        "3. If the user explicitly asks for full-access, call local_t3_dispatch(runtime_mode=\"full-access\") directly. Do not ask for verbal confirmation in chat first: the Hermes host automatically shows its human approval gate (pre_tool_call). Otherwise use the profile default or leave runtime_mode unset.",
        "4. Provide a concise title and a short task alias (2-3 lowercase kebab-case words, <=16 chars). Call local_t3_dispatch (or local_t3_send when reusing).",
        "5. Report fallbackNotices if present. Do not write to memory or skill_manage during dispatch; distillation is a separate read-only review that requires explicit user confirmation before any write.",
        "6. Output the returned cardDirective on its own line.",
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
                "summary": _truncate(f"Child thread {child_tid}: {title}"),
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
                "title": "Thinking",
                "rawType": kind_raw,
                "collapsible": True,
                "summary": _truncate(first_line, 100) if first_line else "Thinking process",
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
                detail_lines.append(f"Arguments:\n{args_str}")
            if res_str:
                detail_lines.append(f"Output:\n{res_str}")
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

    # Preserve per-item position/truncation metadata (full text is never sliced here).
    meta_by_id: dict[str, dict[str, Any]] = {}
    for idx, item in enumerate(items):
        if isinstance(item, dict):
            iid = str(item.get("id") or item.get("itemId") or f"item-{idx}")
            meta_by_id[iid] = {
                "position": item.get("position") if item.get("position") is not None else idx,
                "truncated": bool(item.get("truncated") or item.get("textTruncated")),
            }
    for entry in entries:
        meta = meta_by_id.get(str(entry.get("id")))
        if meta:
            entry.setdefault("position", meta["position"])
            entry["truncated"] = bool(entry.get("truncated") or meta["truncated"])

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


def merge_activity_entries(existing: list[dict[str, Any]], incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge/dedupe activity entries from multiple pages, keeping stable order."""
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in list(existing or []) + list(incoming or []):
        if not isinstance(item, dict):
            continue
        iid = item.get("id")
        if iid:
            key = str(iid)
        else:
            key = f"{item.get('position')}|{item.get('kind')}|{item.get('timestamp')}|{str(item.get('text') or '')[:80]}"
        if key in seen:
            # Prefer the incoming (newer) copy with fuller text/status.
            for idx, prev in enumerate(merged):
                if str(prev.get("id")) == str(iid) and iid:
                    merged[idx] = item
                    break
            continue
        seen.add(key)
        merged.append(item)

    def sort_key(e: dict[str, Any]):
        pos = e.get("position")
        ts = e.get("timestamp") or ""
        return (
            pos if isinstance(pos, (int, float)) else 10**9,
            str(ts),
        )

    try:
        merged.sort(key=sort_key)
    except Exception:
        pass
    return merged


def _raw_activity_items(raw: dict[str, Any]) -> list[Any]:
    for key in ("activity", "items", "entries", "messages", "events"):
        val = raw.get(key)
        if isinstance(val, list):
            return val
    return []


def _extract_pagination(raw: dict[str, Any], entries: list[dict[str, Any]]) -> dict[str, Any]:
    pag = raw.get("pagination") if isinstance(raw.get("pagination"), dict) else {}

    def pick(*keys: str):
        for source in (pag, raw):
            for key in keys:
                if key in source and source.get(key) is not None:
                    return source.get(key)
        return None

    positions = [e.get("position") for e in entries if isinstance(e.get("position"), (int, float))]
    oldest = pick("oldestPosition", "startPosition")
    newest = pick("newestPosition", "endPosition")
    if oldest is None and positions:
        oldest = min(positions)
    if newest is None and positions:
        newest = max(positions)
    next_before = pick("nextBeforePosition", "next_before_position")
    next_after = pick("nextAfterPosition", "next_after_position")
    has_older_raw = pick("hasMoreOlder", "has_more_older")
    has_newer_raw = pick("hasMoreNewer", "has_more_newer")
    has_more = pick("hasMore", "has_more")
    has_older = bool(has_older_raw) if has_older_raw is not None else bool(has_more or next_before is not None)
    has_newer = bool(has_newer_raw) if has_newer_raw is not None else False
    return {
        "hasMoreOlder": has_older,
        "hasMoreNewer": has_newer,
        "nextBeforePosition": next_before,
        "nextAfterPosition": next_after,
        "oldestPosition": oldest,
        "newestPosition": newest,
        "truncatedItemIds": [],
    }


def _build_read_result(
    raw: dict[str, Any],
    *,
    warnings: list[str] | None = None,
    limit_applied: int | None = None,
    max_chars_applied: int | None = None,
) -> dict[str, Any]:
    parsed = parse_thread_activity(raw)
    pagination = _extract_pagination(raw, parsed.get("entries") or [])
    return {
        "raw": raw,
        "parsed": parsed,
        "entries": parsed.get("entries") or [],
        "messages": parsed.get("messages") or [],
        "latestAssistantText": parsed.get("latestAssistantText") or "",
        "children": parsed.get("children") or [],
        "parent": parsed.get("parent"),
        "pendingRequests": parsed.get("pendingRequests") or [],
        "status": parsed.get("status", "idle"),
        "pagination": pagination,
        "warnings": list(warnings or []),
        "limitApplied": limit_applied,
        "maxCharsPerItemApplied": max_chars_applied,
    }


def _normalize_read_params(
    *,
    limit: Any = 100,
    view: str = "activity",
    before_position: Any = None,
    after_position: Any = None,
    run_limit: Any = 50,
    max_chars_per_item: Any = 20000,
    item_id: str | None = None,
    text_offset: Any = None,
) -> tuple[dict[str, Any], list[str], int, int]:
    warnings: list[str] = []
    try:
        lim = int(limit) if limit is not None else 100
    except (TypeError, ValueError):
        lim = 100
    if lim < 1 or lim > 100:
        warnings.append(f"limit clamped to 1..100 (requested {limit})")
        lim = min(max(lim, 1), 100)
    try:
        rlim = int(run_limit) if run_limit is not None else 50
    except (TypeError, ValueError):
        rlim = 50
    if rlim < 1 or rlim > 50:
        warnings.append(f"run_limit clamped to 1..50 (requested {run_limit})")
        rlim = min(max(rlim, 1), 50)
    try:
        max_chars = int(max_chars_per_item) if max_chars_per_item is not None else 20000
    except (TypeError, ValueError):
        max_chars = 20000
    if max_chars < 1 or max_chars > 20000:
        warnings.append(f"max_chars_per_item clamped to 1..20000 (requested {max_chars_per_item})")
        max_chars = min(max(max_chars, 1), 20000)
    args: dict[str, Any] = {"view": view or "activity", "limit": lim, "runLimit": rlim, "maxCharsPerItem": max_chars}
    if before_position is not None:
        try:
            bp = int(before_position)
            if bp < 0:
                warnings.append("before_position must be >= 0; ignored")
            else:
                args["beforePosition"] = bp
        except (TypeError, ValueError):
            warnings.append("before_position must be an integer; ignored")
    if after_position is not None:
        try:
            ap = int(after_position)
            if ap < -1:
                warnings.append("after_position must be >= -1; ignored")
            else:
                args["afterPosition"] = ap
        except (TypeError, ValueError):
            warnings.append("after_position must be an integer; ignored")
    if item_id:
        args["itemId"] = str(item_id)
    if text_offset is not None:
        try:
            to = int(text_offset)
            if to >= 0:
                args["textOffset"] = to
        except (TypeError, ValueError):
            warnings.append("text_offset must be a non-negative integer; ignored")
    return args, warnings, lim, max_chars


def _item_text_for_chunk(item: dict[str, Any]) -> str:
    if isinstance(item.get("text"), str):
        return item["text"]
    return _extract_text_from_parts(item)


def _needs_chunk_expansion(item: dict[str, Any], text: str, max_chars: int) -> bool:
    trunc_flag = item.get("truncated") if "truncated" in item else item.get("textTruncated")
    if trunc_flag is True:
        return True
    if trunc_flag is False:
        return False
    return len(text) >= max_chars


def _expand_truncated_items_sync(
    raw: dict[str, Any],
    *,
    thread_id: str,
    view: str,
    max_chars: int,
    warnings: list[str],
) -> list[str]:
    expanded: list[str] = []
    items = _raw_activity_items(raw)
    for item in items:
        if not isinstance(item, dict):
            continue
        iid = item.get("id") or item.get("itemId")
        text = _item_text_for_chunk(item)
        if not iid or not _needs_chunk_expansion(item, text, max_chars):
            continue
        collected = text
        chunks = 1
        truncated_hit = False
        while chunks < 50 and len(collected) < 1_000_000:
            try:
                cont_args = {
                    "threadId": thread_id,
                    "view": view,
                    "limit": 1,
                    "maxCharsPerItem": max_chars,
                    "item_id": str(iid),
                    "text_offset": len(collected),
                }
                cont_raw = call_tool_sync("t3_thread_read", cont_args)
            except Exception:
                warnings.append(f"chunk read failed for item {iid}")
                break
            cont_items = _raw_activity_items(cont_raw)
            cont_item = next(
                (c for c in cont_items if isinstance(c, dict) and str(c.get("id") or c.get("itemId") or "") == str(iid)),
                cont_items[0] if cont_items and isinstance(cont_items[0], dict) else None,
            )
            if not cont_item:
                break
            piece = _item_text_for_chunk(cont_item)
            if not piece:
                break
            collected += piece
            chunks += 1
            flag = cont_item.get("truncated") if "truncated" in cont_item else cont_item.get("textTruncated")
            if flag is False:
                break
            if flag is not True and len(piece) < max_chars:
                break
        else:
            truncated_hit = True
        if len(collected) >= 1_000_000 or chunks >= 50:
            truncated_hit = True
        item["text"] = collected
        item["truncated"] = truncated_hit
        expanded.append(str(iid))
    return expanded


async def _expand_truncated_items_async(
    raw: dict[str, Any],
    *,
    thread_id: str,
    view: str,
    max_chars: int,
    warnings: list[str],
) -> list[str]:
    expanded: list[str] = []
    items = _raw_activity_items(raw)
    for item in items:
        if not isinstance(item, dict):
            continue
        iid = item.get("id") or item.get("itemId")
        text = _item_text_for_chunk(item)
        if not iid or not _needs_chunk_expansion(item, text, max_chars):
            continue
        collected = text
        chunks = 1
        truncated_hit = False
        while chunks < 50 and len(collected) < 1_000_000:
            try:
                cont_args = {
                    "threadId": thread_id,
                    "view": view,
                    "limit": 1,
                    "maxCharsPerItem": max_chars,
                    "item_id": str(iid),
                    "text_offset": len(collected),
                }
                cont_raw = await call_tool_async("t3_thread_read", cont_args)
            except Exception:
                warnings.append(f"chunk read failed for item {iid}")
                break
            cont_items = _raw_activity_items(cont_raw)
            cont_item = next(
                (c for c in cont_items if isinstance(c, dict) and str(c.get("id") or c.get("itemId") or "") == str(iid)),
                cont_items[0] if cont_items and isinstance(cont_items[0], dict) else None,
            )
            if not cont_item:
                break
            piece = _item_text_for_chunk(cont_item)
            if not piece:
                break
            collected += piece
            chunks += 1
            flag = cont_item.get("truncated") if "truncated" in cont_item else cont_item.get("textTruncated")
            if flag is False:
                break
            if flag is not True and len(piece) < max_chars:
                break
        else:
            truncated_hit = True
        if len(collected) >= 1_000_000 or chunks >= 50:
            truncated_hit = True
        item["text"] = collected
        item["truncated"] = truncated_hit
        expanded.append(str(iid))
    return expanded


def read_thread_activity(
    thread_id: str,
    *,
    view: str = "activity",
    limit: int = 100,
    before_position: Any = None,
    after_position: Any = None,
    run_limit: int = 50,
    max_chars_per_item: int = 20000,
    item_id: str | None = None,
    text_offset: Any = None,
) -> dict[str, Any]:
    """Paginated + chunk-complete activity reader (sync)."""
    args, warnings, lim, max_chars = _normalize_read_params(
        limit=limit, view=view, before_position=before_position, after_position=after_position,
        run_limit=run_limit, max_chars_per_item=max_chars_per_item, item_id=item_id, text_offset=text_offset,
    )
    args["threadId"] = thread_id
    raw = call_tool_sync("t3_thread_read", args)
    expanded = _expand_truncated_items_sync(
        raw, thread_id=thread_id, view=args["view"], max_chars=max_chars, warnings=warnings
    )
    result = _build_read_result(raw, warnings=warnings, limit_applied=lim, max_chars_applied=max_chars)
    result["pagination"]["truncatedItemIds"] = expanded
    return result


async def read_thread_activity_async(
    thread_id: str,
    *,
    view: str = "activity",
    limit: int = 100,
    before_position: Any = None,
    after_position: Any = None,
    run_limit: int = 50,
    max_chars_per_item: int = 20000,
    item_id: str | None = None,
    text_offset: Any = None,
) -> dict[str, Any]:
    """Paginated + chunk-complete activity reader (async)."""
    args, warnings, lim, max_chars = _normalize_read_params(
        limit=limit, view=view, before_position=before_position, after_position=after_position,
        run_limit=run_limit, max_chars_per_item=max_chars_per_item, item_id=item_id, text_offset=text_offset,
    )
    args["threadId"] = thread_id
    raw = await call_tool_async("t3_thread_read", args)
    expanded = await _expand_truncated_items_async(
        raw, thread_id=thread_id, view=args["view"], max_chars=max_chars, warnings=warnings
    )
    result = _build_read_result(raw, warnings=warnings, limit_applied=lim, max_chars_applied=max_chars)
    result["pagination"]["truncatedItemIds"] = expanded
    return result


def build_sync_summary(meta: dict[str, Any], parsed: dict[str, Any], max_chars: int = 2400) -> str:
    """Build a concise summary block suitable for inserting into the Hermes main chat input."""
    alias = meta.get("alias") or meta.get("threadId") or "t3-agent"
    tid = meta.get("threadId") or ""
    proj = meta.get("projectName") or meta.get("workspaceRoot") or "Scratch"
    status = parsed.get("status") or "idle"
    latest = parsed.get("latestAssistantText") or "(no assistant reply yet)"

    recent_user = ""
    for m in reversed(parsed.get("messages") or []):
        if m.get("role") == "user" and m.get("text"):
            recent_user = m["text"].strip()
            break

    lines = [
        f"[Local sub-agent sync: @t3:{alias} | threadId={tid} | project={proj} | status={status}]",
    ]
    if recent_user:
        lines.append(f"Latest instruction: {_truncate(recent_user, 220)}")
    lines.append("Latest conclusion:")
    lines.append(latest)
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max_chars - 20].rstrip() + "\n...(truncated)"
    return text


# ---------------------------------------------------------------------------
# T3 Browser Auto-Pairing & 30-Day Expiry Detection
# ---------------------------------------------------------------------------

def _browser_pair_label() -> str:
    base = "hermes-t3agents-browser"
    return base if profile_label() == "default" else f"{base}-{profile_key()}"
BROWSER_PAIR_EXPIRY_BUFFER_S = 24 * 3600  # auto-reconnect within 24h of 30-day expiry
_BROWSER_PAIR_LOCK = threading.Lock()
_BROWSER_PAIR_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_NO_WINDOW_FLAGS = int(getattr(subprocess, "CREATE_NO_WINDOW", 0) or 0)


def _browser_pair_state_file() -> Path:
    return browser_pairing_file()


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
        raise T3LocalError(503, "Local t3 CLI not found; cannot manage T3 browser pairing automatically.")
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
        if isinstance(s.get("client"), dict) and s["client"].get("label") == _browser_pair_label()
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
            if item.get("label") != _browser_pair_label():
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
    base = web_base_url()
    requested_target = (target_url or "").strip()
    if requested_target:
        final_target = validate_loopback_url(requested_target, name="targetUrl")
    else:
        final_target = base
    status = get_browser_pairing_status(force=True)
    if not status.get("t3CliFound"):
        raise T3LocalError(503, "Local t3 CLI not found; cannot generate a T3 browser pairing link automatically.")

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
                _browser_pair_label(),
                "--base-url",
                base,
                "--json",
            ],
            timeout=10.0,
        )
    except subprocess.TimeoutExpired as exc:
        raise T3LocalError(504, "Timed out calling t3 auth pairing create.") from exc

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
        raise T3LocalError(502, f"Failed to generate a T3 browser pairing link: {err[:240]}")

    try:
        created = json.loads(proc.stdout or "{}")
    except (json.JSONDecodeError, ValueError) as exc:
        raise T3LocalError(502, "Failed to parse t3 auth pairing create output.") from exc

    pair_url = str(created.get("pairUrl") or "").strip()
    if not pair_url:
        cred = str(created.get("credential") or "").strip()
        if not cred:
            raise T3LocalError(502, "t3 auth pairing create did not return pairUrl or credential.")
        pair_url = f"{base}/pair#token={cred}"

    pair_url = validate_loopback_url(pair_url, name="pairUrl", allow_fragment=True)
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
