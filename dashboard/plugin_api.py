"""FastAPI backend for the t3agents standalone desktop plugin (v0.10.0)."""
from __future__ import annotations

import asyncio
import copy
import hashlib
import importlib
import json
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

try:
    from .. import core
    if not hasattr(core, "ensure_t3_service_and_auth"):
        core = importlib.reload(core)
except ImportError:
    _PLUGIN_DIR = Path(__file__).resolve().parent.parent
    if str(_PLUGIN_DIR) not in sys.path:
        sys.path.insert(0, str(_PLUGIN_DIR))
    import core
    if not hasattr(core, "ensure_t3_service_and_auth"):
        core = importlib.reload(core)

router = APIRouter()

# Per-profile async cache with singleflight loading for dashboard read endpoints.
_API_CACHE = core.AsyncTTLCache()
_STATE_CACHE_TTL_S = 10.0
_PROVIDERS_CACHE_TTL_S = 20.0
_PROJECTS_CACHE_TTL_S = 60.0
_THREADS_CACHE_TTL_S = 3.0
_STATE_PROBE_TIMEOUT_S = 5.0
_LAST_HEALTHY_STATE: dict[str, dict[str, Any]] = {}


class _ProbeTransient(Exception):
    """A /state upstream probe failed transiently (timeout / 503 / network jitter)."""

    def __init__(self, message: str = "", *, timeout: bool = True) -> None:
        super().__init__(message)
        self.message = message or "T3 probe timed out."
        self.probe_timeout = bool(timeout)


_TRANSIENT_CODES = (
    "timeout",
    "timed_out",
    "t3_ws_timeout",
    "t3_timeout",
    "gateway_not_ready",
    "superseded",
    "unreachable",
    "connection",
    "econn",
    "etimedout",
    "network",
)


def _is_transient_error(exc: BaseException) -> bool:
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError, OSError)):
        return True
    status = getattr(exc, "status_code", None)
    if isinstance(status, int) and status in (408, 425, 429, 502, 503, 504):
        return True
    code = str(getattr(exc, "code", "") or "").lower()
    detail = str(getattr(exc, "detail", "") or "").lower()
    msg = str(exc).lower()
    haystack = f"{code} {detail} {msg}"
    return any(token in haystack for token in _TRANSIENT_CODES)


def _invalidate_api_cache(*, approvals: bool = False) -> None:
    """Drop cached dashboard payloads for the active profile (and optionally approvals)."""
    try:
        _API_CACHE.invalidate_prefix(core.profile_key())
    except Exception:
        pass
    if approvals:
        try:
            core.invalidate_pending_approvals_cache()
        except Exception:
            pass


async def _thread_web_url(thread_id: str) -> str:
    return await asyncio.to_thread(core.thread_web_url, thread_id)


async def _json(request: Request) -> dict[str, Any]:
    """Accept a normal JSON object or a JSON-encoded string body (SDK may double-encode)."""
    raw = await request.body()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        if isinstance(data, str):
            data = json.loads(data)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}


async def _sync_from_t3_async() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    projs_res = await core.call_tool_async("t3_project_list", {})
    threads_res = await core.call_tool_async(
        "t3_thread_list", {"allProjects": True, "includeSubagents": True, "limit": 100}
    )
    projs = projs_res.get("projects") or []
    threads = threads_res.get("threads") or []
    await asyncio.to_thread(lambda: core.get_registry().sync_from_t3(projs, threads))
    return projs, threads


def _error_detail(exc: Exception) -> Any:
    if isinstance(exc, core.T3LocalError):
        detail: dict[str, Any] = dict(exc.extra or {})
        detail.setdefault("code", exc.code or "t3_error")
        detail.setdefault("message", exc.detail)
        return detail
    if isinstance(exc, HTTPException):
        return exc.detail
    return {"code": "internal_error", "message": str(exc)}


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, core.T3LocalError):
        raise HTTPException(exc.status_code, _error_detail(exc))
    raise HTTPException(500, {"code": "internal_error", "message": str(exc)})


async def _require_profile_enabled() -> None:
    if not await asyncio.to_thread(core.is_profile_enabled):
        raise HTTPException(
            423,
            {
                "code": "profile_disabled",
                "message": "T3Agents is disabled for this agent profile. Enable it in T3Agents settings.",
            },
        )


def _safe_discover(force: bool = False) -> dict[str, Any]:
    """Best-effort read-only local CLI discovery (never writes T3 settings)."""
    try:
        return core.discover_and_sync_local_clis(auto_enable=False, force=force)
    except Exception:
        return {
            "detected": None,
            "newlyEnabled": [],
            "pendingEnable": [],
            "pendingEnableDetails": [],
            "disabledInstalled": [],
            "settingsUpdated": False,
            "wouldUpdateSettings": False,
            "settingsPath": "",
            "installedDrivers": [],
        }


def _profile_info() -> dict[str, Any]:
    settings = core.get_profile_settings()
    return {
        "profileKey": core.profile_key(),
        "profileLabel": core.profile_label(),
        "enabled": bool(settings.get("enabled", True)),
        "profileEnabled": bool(settings.get("enabled", True)),
        "allowFullAccess": bool(settings.get("allowFullAccess", False)),
        "defaultRuntimeMode": settings.get("defaultRuntimeMode") or core.DEFAULT_RUNTIME_MODE,
        "settings": settings,
        "hostAvailable": True,
    }


def _provider_payload(
    providers: list[dict[str, Any]],
    scan: dict[str, Any],
    *,
    agent_filter: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ready_agents = [core.agent_summary(p) for p in providers if p.get("ready")]
    installed_agents = [
        core.installed_agent_summary(p)
        for p in providers
        if p.get("statusCode") in ("ready", "needs_auth")
    ]
    default_selection = None
    settings = core.get_profile_settings()
    if any(p.get("ready") for p in providers):
        try:
            default_selection = core.resolve_dispatch_selection(
                providers,
                allow_elevated=True,
                default_runtime_mode=str(settings.get("defaultRuntimeMode") or core.DEFAULT_RUNTIME_MODE),
            )
        except core.T3LocalError:
            default_selection = None
    filtered = providers
    if agent_filter:
        token = core._clean_agent_token(agent_filter)
        filtered = [p for p in providers if core._provider_matches(p, token)]
    try:
        web_base = core.web_base_url()
    except core.T3LocalError:
        web_base = core.endpoint_config()["webBaseUrl"]
    payload: dict[str, Any] = {
        "providers": filtered,
        "readyCount": sum(1 for p in providers if p.get("ready")),
        "readyAgents": ready_agents,
        "installedAgents": installed_agents,
        "installedDrivers": scan.get("installedDrivers") or [],
        "newlyEnabled": [],
        "pendingEnable": scan.get("pendingEnable") or [],
        "pendingEnableDetails": scan.get("pendingEnableDetails") or [],
        "disabledInstalled": scan.get("disabledInstalled") or [],
        "wouldUpdateSettings": bool(scan.get("wouldUpdateSettings")),
        "settingsUpdated": False,
        "settingsPath": scan.get("settingsPath") or "",
        "settingsUrl": web_base + "/settings/providers",
        "defaultSelection": default_selection,
        "defaultProvider": core.DEFAULT_PROVIDER_ID,
        "defaultModel": core.DEFAULT_MODEL_ID,
        "modelSignature": core.provider_catalog_signature(providers),
        "refreshedAt": core._now_iso(),
        "refreshCapabilities": {
            "rpcRefreshSupported": core._rpc_refresh_endpoint() not in (None, "__invalid__"),
            "restartAvailable": bool(core.find_t3_cli()),
        },
    }
    if extra:
        payload.update(extra)
    return payload


def _session_ids_from_body(body: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    for key in ("hermesSessionId", "hermes_session_id"):
        val = body.get(key)
        if isinstance(val, str) and val.strip():
            ids.append(val.strip())
    for key in ("hermesSessionIds", "hermes_session_ids"):
        val = body.get(key)
        if isinstance(val, str) and val.strip():
            ids.append(val.strip())
        elif isinstance(val, (list, tuple)):
            ids.extend(str(x).strip() for x in val if isinstance(x, str) and x.strip())
    try:
        for sid in core.current_hermes_session_ids().get("ids") or []:
            if sid and sid not in ids:
                ids.append(str(sid))
    except Exception:
        pass
    try:
        return core.resolve_session_aliases(home=core.hermes_home(), candidate_ids=ids)
    except Exception:
        return ids


@router.get("/profile")
async def get_profile():
    try:
        info = await asyncio.to_thread(_profile_info)
        return {"ok": True, **info}
    except Exception as exc:
        _raise_http(exc)


@router.put("/profile")
async def put_profile(request: Request):
    try:
        body = await _json(request)
        updated = await asyncio.to_thread(
            lambda: core.update_profile_settings(
                enabled=body.get("enabled") if "enabled" in body else None,
                allowFullAccess=body.get("allowFullAccess") if "allowFullAccess" in body else None,
                defaultRuntimeMode=body.get("defaultRuntimeMode") if "defaultRuntimeMode" in body else None,
            )
        )
        info = await asyncio.to_thread(_profile_info)
        _invalidate_api_cache()
        return {"ok": True, **info, "updated": updated}
    except Exception as exc:
        _raise_http(exc)


async def _load_state_uncached() -> dict[str, Any]:
    cfg = await asyncio.to_thread(core.endpoint_config)
    profile = await asyncio.to_thread(_profile_info)
    await asyncio.to_thread(core.get_profile_settings)
    tok = await asyncio.to_thread(core.token_status)
    ttl_days = await asyncio.to_thread(
        lambda: int(core.get_registry().get_settings().get("ttlDays", core.DEFAULT_TTL_DAYS))
    )
    healthy = False
    health_error = None
    ready_providers = 0
    providers: list[dict[str, Any]] = []
    signature = None
    updated_at = None
    cli_found = bool(tok.get("t3CliFound"))
    auto_auth = bool(tok.get("autoAuthSupported"))
    cfg_error = cfg.get("configurationError")
    service_running = False
    if cfg_error:
        health_error = cfg_error
    else:
        try:
            service_running = bool(await asyncio.wait_for(
                asyncio.to_thread(core.is_t3_service_reachable, 1.0),
                timeout=_STATE_PROBE_TIMEOUT_S,
            ))
        except Exception:
            service_running = False

    if service_running and not tok["ok"] and auto_auth:
        try:
            await asyncio.wait_for(
                asyncio.to_thread(core.ensure_token, False, allow_issue=True),
                timeout=_STATE_PROBE_TIMEOUT_S,
            )
            tok = await asyncio.to_thread(core.token_status)
        except Exception as exc:
            if _is_transient_error(exc):
                raise _ProbeTransient(str(exc) or "Token probe timed out.") from exc
            health_error = exc.detail if isinstance(exc, core.T3LocalError) else str(exc)

    scan: dict[str, Any]
    try:
        scan = await asyncio.wait_for(
            asyncio.to_thread(_safe_discover, False), timeout=_STATE_PROBE_TIMEOUT_S
        )
    except Exception:
        scan = {}

    if tok["ok"] and service_running:
        try:
            caps = await asyncio.wait_for(
                core.get_cached_capabilities_async(timeout=_STATE_PROBE_TIMEOUT_S, force=False),
                timeout=_STATE_PROBE_TIMEOUT_S,
            )
            providers = await asyncio.to_thread(
                core.format_providers, caps, detected_clis=scan.get("detected")
            )
            ready_providers = sum(1 for p in providers if p.get("ready"))
            signature = core.provider_catalog_signature(providers)
            updated_at = core._now_iso()
            healthy = True
            tok = await asyncio.to_thread(core.token_status)
            try:
                await asyncio.wait_for(_sync_from_t3_async(), timeout=_STATE_PROBE_TIMEOUT_S)
            except _ProbeTransient:
                raise
            except Exception as exc:
                if _is_transient_error(exc):
                    raise _ProbeTransient(str(exc) or "Registry sync timed out.") from exc
        except _ProbeTransient:
            raise
        except Exception as exc:
            if _is_transient_error(exc):
                raise _ProbeTransient(str(exc) or "Capabilities probe timed out.") from exc
            if isinstance(exc, core.T3LocalError):
                health_error = exc.detail
            else:
                health_error = str(exc)
    elif not service_running and not cfg_error:
        health_error = (
            "Local T3 Code service is not running yet."
            if cli_found
            else "Local T3 Code CLI not found. Install from https://t3.codes."
        )
    elif not health_error:
        health_error = tok.get("error")

    session_ids: list[str] = []
    try:
        def _resolve_ids() -> list[str]:
            return core.resolve_session_aliases(
                core.hermes_home(), core.current_hermes_session_ids().get("ids") or []
            )

        session_ids = await asyncio.to_thread(_resolve_ids)
    except Exception:
        session_ids = []
    listed = await asyncio.to_thread(
        lambda: core.get_registry().list_entries(
            hermes_session_ids=session_ids,
            ttl_days=ttl_days,
            include_archived=False,
            cwd=None,
        )
    )
    counts = listed["counts"]
    pending_enable = scan.get("pendingEnable") or []

    setup_hints: list[str] = []
    setup_codes: list[dict[str, Any]] = []
    if cfg_error:
        setup_hints.append(cfg_error)
        setup_codes.append({"code": "invalid_endpoint", "params": {"message": cfg_error}})
    elif not cli_found and not tok["ok"]:
        setup_hints.append("Install T3 Code CLI from https://t3.codes.")
        setup_hints.append("Then run `t3 service install` and retry; T3AGENTS_TOKEN is optional.")
        setup_codes.append({"code": "install_t3"})
        setup_codes.append({"code": "start_service"})
    elif cli_found and not service_running:
        setup_hints.append("Local T3 Code CLI found, but the background service is not running.")
        setup_hints.append("Click Start & Connect to start the service and authenticate automatically.")
        setup_codes.append({"code": "service_not_running"})
        setup_codes.append({"code": "start_and_connect"})
    elif cli_found and not tok["ok"]:
        setup_hints.append("Local T3 CLI found. Click Start & Connect to issue a scoped local token.")
        setup_codes.append({"code": "token_missing"})
    elif not healthy:
        setup_hints.append(
            f"Unable to connect to the local T3 service ({cfg.get('webBaseUrl')}). Click Start & Connect or run `t3 service status`."
        )
        setup_codes.append({"code": "service_unreachable"})
    if healthy and ready_providers == 0:
        setup_hints.append(
            f"T3 service is connected but no local agent CLI is ready yet. Open {cfg.get('webBaseUrl')}/settings/providers to sign in/enable one."
        )
        setup_codes.append({"code": "no_ready_providers"})
    if pending_enable:
        setup_hints.append(
            "Detected local CLIs not enabled in T3: " + ", ".join(pending_enable) + ". Use Scan CLIs and confirm Enable to write them."
        )
        setup_codes.append({"code": "pending_cli_enable", "params": {"drivers": pending_enable}})

    browser_session: dict[str, Any] = {"paired": False, "status": "unavailable", "t3CliFound": cli_found}
    try:
        browser_session = await asyncio.wait_for(
            asyncio.to_thread(core.get_browser_pairing_status),
            timeout=_STATE_PROBE_TIMEOUT_S,
        )
    except Exception as exc:
        if _is_transient_error(exc):
            raise _ProbeTransient(str(exc) or "Browser pairing probe timed out.") from exc
        prev = _LAST_HEALTHY_STATE.get(core.profile_key()) or {}
        if isinstance(prev.get("browserSession"), dict):
            browser_session = copy.deepcopy(prev["browserSession"])
    mcp_days = browser_session.get("mcpDaysRemaining")
    if tok["ok"] and not auto_auth and isinstance(mcp_days, (int, float)) and mcp_days <= 3:
        setup_hints.append(f"Local T3 token expires in about {max(0, round(mcp_days))} days; renew soon.")
        setup_codes.append({"code": "token_expiring", "params": {"days": max(0, round(mcp_days))}})

    try:
        default_ws_info = await asyncio.to_thread(core.resolve_session_workspace)
    except Exception:
        default_ws_info = {"workspace": "", "source": ""}
    try:
        session_active = bool(await asyncio.to_thread(core.any_session_active))
    except Exception:
        session_active = False

    result = {
        "stateStatus": "ok" if healthy else "unhealthy",
        "stale": False,
        "probeTimeout": False,
        "healthy": healthy,
        "ok": healthy,
        "error": health_error,
        "configurationError": cfg_error,
        "setupHints": setup_hints,
        "setupHintCodes": setup_codes,
        "mcpUrl": cfg.get("mcpUrl"),
        "webBaseUrl": cfg.get("webBaseUrl"),
        "serverUrl": cfg.get("webBaseUrl"),
        "t3CliFound": cli_found,
        "autoAuthSupported": auto_auth,
        "serviceRunning": service_running,
        "tokenOk": tok["ok"],
        "tokenExists": tok["exists"],
        "tokenSource": tok.get("source"),
        "tokenError": tok.get("error"),
        "tokenErrorCode": tok.get("errorCode"),
        "sessionActive": session_active,
        "browserSession": browser_session,
        "defaultWorkspace": default_ws_info.get("workspace") or "",
        "defaultWorkspaceSource": default_ws_info.get("source") or "",
        "readyProviders": ready_providers,
        "counts": counts,
        "activeCount": counts["all"],
        "totalCount": counts["all"],
        "boundCount": counts["current"],
        "expiredCount": counts["expired"],
        "ttlDays": ttl_days,
        "defaultTtlDays": ttl_days,
        "modelSignature": signature,
        "providersUpdatedAt": updated_at,
        "pendingEnable": pending_enable,
        "disabledInstalled": scan.get("disabledInstalled") or [],
        "wouldUpdateSettings": bool(scan.get("wouldUpdateSettings")),
        "currentSessionIds": session_ids,
        **profile,
    }
    if healthy:
        _LAST_HEALTHY_STATE[core.profile_key()] = copy.deepcopy(result)
    return result


async def _build_stale_state(exc: _ProbeTransient) -> dict[str, Any] | None:
    """Build a degraded /state response preserving the last healthy snapshot when possible."""
    prof = core.profile_key()
    snap = _LAST_HEALTHY_STATE.get(prof)
    reachable = False
    try:
        reachable = bool(await asyncio.wait_for(
            asyncio.to_thread(core.is_t3_service_reachable, 1.0), timeout=2.0
        ))
    except Exception:
        reachable = False
    if snap is None and not reachable:
        return None
    if snap is not None:
        result = copy.deepcopy(snap)
        was_healthy = bool(result.get("healthy"))
        result["healthy"] = bool(was_healthy or reachable)
        result["ok"] = result["healthy"]
    else:
        try:
            cfg = await asyncio.to_thread(core.endpoint_config)
            profile = await asyncio.to_thread(_profile_info)
            tok = await asyncio.to_thread(core.token_status)
            ttl_days = await asyncio.to_thread(
                lambda: int(core.get_registry().get_settings().get("ttlDays", core.DEFAULT_TTL_DAYS))
            )
            listed = await asyncio.to_thread(
                lambda: core.get_registry().list_entries(ttl_days=ttl_days, include_archived=False)
            )
            counts = listed["counts"]
            cli_found = bool(tok.get("t3CliFound"))
            result = {
                "healthy": True,
                "ok": True,
                "error": None,
                "configurationError": cfg.get("configurationError"),
                "setupHints": [],
                "setupHintCodes": [],
                "mcpUrl": cfg.get("mcpUrl"),
                "webBaseUrl": cfg.get("webBaseUrl"),
                "serverUrl": cfg.get("webBaseUrl"),
                "t3CliFound": cli_found,
                "autoAuthSupported": bool(tok.get("autoAuthSupported")),
                "serviceRunning": True,
                "tokenOk": bool(tok.get("ok")),
                "tokenExists": bool(tok.get("exists")),
                "tokenSource": tok.get("source"),
                "tokenError": tok.get("error"),
                "tokenErrorCode": tok.get("errorCode"),
                "sessionActive": False,
                "browserSession": {"paired": False, "status": "unavailable", "t3CliFound": cli_found},
                "defaultWorkspace": "",
                "defaultWorkspaceSource": "",
                "readyProviders": 0,
                "counts": counts,
                "activeCount": counts["all"],
                "totalCount": counts["all"],
                "boundCount": counts["current"],
                "expiredCount": counts["expired"],
                "ttlDays": ttl_days,
                "defaultTtlDays": ttl_days,
                "modelSignature": None,
                "providersUpdatedAt": None,
                "pendingEnable": [],
                "disabledInstalled": [],
                "wouldUpdateSettings": False,
                "currentSessionIds": [],
                **profile,
            }
        except Exception:
            result = {
                "healthy": True,
                "ok": True,
                "error": None,
                "serviceRunning": True,
                "counts": {"all": 0, "current": 0, "expired": 0},
                "activeCount": 0,
                "totalCount": 0,
                "boundCount": 0,
                "expiredCount": 0,
                "setupHints": [],
                "setupHintCodes": [],
            }
    result.update({
        "stateStatus": "stale",
        "stale": True,
        "probeTimeout": True,
        "probeError": exc.message,
        "staleAt": core._now_iso(),
    })
    return result


@router.get("/state")
async def get_state(force: bool = False):
    try:
        async def _load() -> dict[str, Any]:
            return await _load_state_uncached()

        try:
            return await _API_CACHE.get_or_load(
                "state", _STATE_CACHE_TTL_S, _load, force=bool(force)
            )
        except _ProbeTransient as exc:
            stale = await _build_stale_state(exc)
            if stale is not None:
                return stale
            raise core.T3LocalError(
                503, exc.message or "T3 state probe failed.", code="state_probe_unavailable"
            ) from exc
    except Exception as exc:
        _raise_http(exc)


@router.post("/service/ensure")
async def post_service_ensure():
    try:
        await _require_profile_enabled()
        res = await asyncio.to_thread(core.ensure_t3_service_and_auth, apply_cli_sync=False)
        healthy = False
        ready_providers = 0
        err = res.get("error")
        code = res.get("errorCode")
        tok_src = res.get("tokenSource")
        cfg_error = (await asyncio.to_thread(core.endpoint_config)).get("configurationError")
        if cfg_error:
            err = cfg_error
            code = "invalid_endpoint"
        elif res.get("ok"):
            try:
                caps = await core.call_tool_async("orchestrator_capabilities", {}, timeout=10.0)
                provs = await asyncio.to_thread(core.format_providers, caps)
                ready_providers = sum(1 for p in provs if p["ready"])
                healthy = True
                tok = await asyncio.to_thread(core.token_status)
                tok_src = tok.get("source") or tok_src
                try:
                    await _sync_from_t3_async()
                except Exception:
                    pass
            except core.T3LocalError as exc:
                err = exc.detail
                code = exc.code
            except Exception as exc:
                err = str(exc)
                code = "internal_error"
        if res.get("ok") and healthy:
            _invalidate_api_cache()
        return {
            "ok": bool(res.get("ok") and healthy),
            "healthy": healthy,
            "t3CliFound": bool(res.get("t3CliFound")),
            "serviceRunning": bool(res.get("serviceRunning")),
            "startedService": bool(res.get("startedService")),
            "tokenOk": bool(res.get("tokenOk")),
            "tokenSource": tok_src,
            "readyProviders": ready_providers,
            "newlyEnabled": [],
            "pendingEnable": list(res.get("pendingEnable") or []),
            "error": err,
            "errorCode": code,
        }
    except Exception as exc:
        _raise_http(exc)


@router.get("/browser/status")
async def get_browser_status():
    try:
        await _require_profile_enabled()
        bs = await asyncio.to_thread(core.get_browser_pairing_status, True)
        return {"ok": True, "browserSession": bs}
    except Exception as exc:
        _raise_http(exc)


@router.post("/browser/open")
async def post_browser_open(request: Request):
    try:
        await _require_profile_enabled()
        body = await _json(request)
        target_url = str(body.get("targetUrl") or body.get("url") or "").strip()
        force_pair = bool(body.get("forcePair") or body.get("force"))
        return await asyncio.to_thread(core.prepare_browser_open, target_url or None, force_pair)
    except Exception as exc:
        _raise_http(exc)


async def _load_providers_payload(*, rescan: bool = False, force_caps: bool = False) -> dict[str, Any]:
    scan = await asyncio.to_thread(_safe_discover, bool(rescan))
    caps = await core.get_cached_capabilities_async(timeout=10.0, force=bool(force_caps))
    providers = await asyncio.to_thread(core.format_providers, caps, detected_clis=scan.get("detected"))
    payload = await asyncio.to_thread(_provider_payload, providers, scan)
    return {"ok": True, **payload}


async def _load_refreshed_providers_payload() -> dict[str, Any]:
    refreshed = await asyncio.to_thread(core.refresh_t3_provider_catalog, refresh_models=True)
    payload = await asyncio.to_thread(
        _provider_payload,
        refreshed.get("providers") or [],
        refreshed.get("scan") or {},
        extra={
            "modelSignature": refreshed.get("modelSignature"),
            "refreshedAt": refreshed.get("refreshedAt"),
            "rpcRefresh": refreshed.get("rpcRefresh"),
            "refreshCapabilities": refreshed.get("refreshCapabilities"),
            "refresh": refreshed.get("rpcRefresh"),
        },
    )
    return {"ok": True, **payload}


@router.get("/providers")
async def get_providers(rescan: bool = False, refresh: bool = False):
    try:
        await _require_profile_enabled()
        if refresh:
            try:
                core.invalidate_capabilities_cache(core.profile_key())
            except Exception:
                pass
            _invalidate_api_cache()
            return await _API_CACHE.get_or_load(
                "providers", _PROVIDERS_CACHE_TTL_S, _load_refreshed_providers_payload, force=True
            )

        async def _load() -> dict[str, Any]:
            return await _load_providers_payload(rescan=rescan, force_caps=bool(rescan))

        return await _API_CACHE.get_or_load(
            "providers", _PROVIDERS_CACHE_TTL_S, _load, force=bool(rescan)
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/providers/refresh")
async def post_providers_refresh(request: Request):
    try:
        await _require_profile_enabled()
        body = await _json(request)
        refresh_models = bool(body.get("refreshModels", True))
        restart_service = bool(body.get("restartService", False))
        confirm_restart = bool(body.get("confirmRestart", False))
        if restart_service and not confirm_restart:
            raise core.T3LocalError(
                400,
                "Restarting the T3 service requires explicit confirmation.",
                code="confirm_restart_required",
            )
        refreshed = await asyncio.to_thread(
            core.refresh_t3_provider_catalog,
            refresh_models=refresh_models,
            restart_service=restart_service,
            confirm_restart=confirm_restart,
        )
        rpc = refreshed.get("rpcRefresh") or {}
        notice = None
        notice_code = None
        if refresh_models and not rpc.get("supported"):
            notice = "T3 did not expose an RPC model refresh. If models are still stale, restart the T3 service explicitly."
            notice_code = "model_refresh_unavailable"
        payload = await asyncio.to_thread(
            _provider_payload,
            refreshed.get("providers") or [],
            refreshed.get("scan") or {},
            extra={
                "modelSignature": refreshed.get("modelSignature"),
                "refreshedAt": refreshed.get("refreshedAt"),
                "rpcRefresh": rpc,
                "restartAttempted": refreshed.get("restartAttempted"),
                "restartResult": refreshed.get("restartResult"),
                "refreshCapabilities": refreshed.get("refreshCapabilities"),
                "refreshNotice": notice,
                "refreshNoticeCode": notice_code,
            },
        )
        try:
            core.invalidate_capabilities_cache(core.profile_key())
        except Exception:
            pass
        _invalidate_api_cache()
        return {"ok": True, **payload}
    except Exception as exc:
        _raise_http(exc)


@router.post("/providers/scan")
async def post_providers_scan(request: Request):
    return await _providers_scan_impl(request)


@router.post("/providers/apply-sync")
async def post_providers_apply_sync(request: Request):
    return await _providers_scan_impl(request, force_apply=True)


async def _providers_scan_impl(request: Request, *, force_apply: bool = False) -> dict[str, Any]:
    try:
        await _require_profile_enabled()
        body = await _json(request)
        apply = force_apply or bool(body.get("apply", False))
        confirm = bool(body.get("confirm", False))
        enable_disabled = bool(body.get("enableDisabled", False))
        drivers = body.get("drivers")
        if drivers is not None and not isinstance(drivers, list):
            drivers = [str(drivers)]
        applied_result = None
        scan = await asyncio.to_thread(_safe_discover, True)
        if apply:
            default_targets = (
                (scan.get("installedDrivers") or [])
                if enable_disabled
                else (scan.get("pendingEnable") or [])
            )
            applied_result = await asyncio.to_thread(
                core.apply_detected_clis,
                None,
                [str(d) for d in (drivers if drivers is not None else default_targets)],
                confirm=confirm,
                detected=scan.get("detected"),
                enable_disabled=enable_disabled,
            )
            if applied_result.get("settingsUpdated"):
                await asyncio.sleep(1.2)
            scan = await asyncio.to_thread(_safe_discover, True)
        caps = await asyncio.to_thread(core._wait_for_t3_mcp_ready, 15.0)
        providers = await asyncio.to_thread(core.format_providers, caps, detected_clis=scan.get("detected"))
        payload = await asyncio.to_thread(
            _provider_payload, providers, scan, extra={"applied": applied_result}
        )
        _invalidate_api_cache()
        return {"ok": True, **payload}
    except Exception as exc:
        _raise_http(exc)


@router.get("/projects")
async def get_projects():
    try:
        await _require_profile_enabled()

        async def _load() -> dict[str, Any]:
            res = await core.call_tool_async("t3_project_list", {})
            projs = []
            for proj in res.get("projects") or []:
                if isinstance(proj, dict):
                    pid = proj.get("projectId") or proj.get("id") or ""
                    projs.append({**proj, "projectId": pid, "id": pid})
            return {"projects": projs}

        return await _API_CACHE.get_or_load("projects", _PROJECTS_CACHE_TTL_S, _load)
    except Exception as exc:
        _raise_http(exc)


@router.post("/threads")
async def post_threads(request: Request):
    try:
        await _require_profile_enabled()
        body = await _json(request)
        force = bool(body.get("force"))
        ttl_raw = body.get("ttlDays")
        ttl_days = int(ttl_raw) if ttl_raw is not None else None
        session_ids = await asyncio.to_thread(_session_ids_from_body, body)
        workspace = body.get("workspace") or None
        include_archived = bool(body.get("includeArchived", False))
        only_bound = bool(body.get("onlyBound", False))
        search = body.get("search") or None
        cwd = body.get("cwd") or None
        project_id = body.get("projectId") or body.get("project_id") or None
        key_payload = json.dumps({
            "workspace": workspace,
            "ttlDays": ttl_days,
            "sessionIds": session_ids,
            "includeArchived": include_archived,
            "onlyBound": only_bound,
            "search": search,
            "cwd": cwd,
            "projectId": project_id,
        }, sort_keys=True, ensure_ascii=False, default=str)
        cache_key = "threads:" + hashlib.sha1(key_payload.encode("utf-8")).hexdigest()[:20]

        async def _load() -> dict[str, Any]:
            try:
                await _sync_from_t3_async()
            except Exception:
                pass
            res = await asyncio.to_thread(
                lambda: core.get_registry().list_entries(
                    workspace=workspace,
                    hermes_session_ids=session_ids,
                    ttl_days=ttl_days,
                    include_archived=include_archived,
                    only_bound=only_bound,
                    search=search,
                    cwd=cwd,
                    project_id=project_id,
                )
            )
            try:
                pending_map = await core.list_pending_approvals_async()
            except Exception:
                pending_map = {}
            enriched: list[dict[str, Any]] = []
            pending_total = 0
            for raw_item in res["items"]:
                item = dict(raw_item)
                tid = str(item.get("threadId") or "")
                approvals = pending_map.get(tid) or []
                count = len(approvals)
                item["pendingApprovals"] = approvals[:3]
                item["pendingApprovalCount"] = count
                item["waitingForApproval"] = count > 0
                watch = item.get("watch") if isinstance(item.get("watch"), dict) else {}
                batch_id = watch.get("batchId") or item.get("batchId") or ""
                item["batchId"] = str(batch_id or "")
                if count > 0:
                    pending_total += count
                    item["waitingForInput"] = bool(item.get("waitingForInput") or approvals)
                enriched.append(item)
            return {
                "threads": enriched,
                "total": len(enriched),
                "counts": res["counts"],
                "expiredCount": res["expiredCount"],
                "boundCount": res["boundCount"],
                "ttlDays": res["ttlDays"],
                "pendingApprovalTotal": pending_total,
            }

        return await _API_CACHE.get_or_load(
            cache_key, _THREADS_CACHE_TTL_S, _load, force=force
        )
    except Exception as exc:
        _raise_http(exc)


@router.get("/notices")
async def get_notices(since: str | None = None):
    try:
        await _require_profile_enabled()
        notices = await asyncio.to_thread(
            lambda: core.get_registry().list_notices(since)
        )
        return {"ok": True, "notices": notices}
    except Exception as exc:
        _raise_http(exc)


@router.post("/notices/ack")
async def post_notices_ack(request: Request):
    try:
        await _require_profile_enabled()
        body = await _json(request)
        ids = body.get("ids")
        if ids is None:
            ids = []
        elif not isinstance(ids, (list, tuple, str)):
            ids = [ids]
        count = await asyncio.to_thread(lambda: core.get_registry().ack_notices(ids))
        _invalidate_api_cache()
        return {"ok": True, "acked": count}
    except Exception as exc:
        _raise_http(exc)


@router.post("/thread/approval/respond")
async def post_thread_approval_respond(request: Request):
    try:
        await _require_profile_enabled()
        body = await _json(request)
        thread_id = str(body.get("threadId") or "").strip()
        request_id = str(body.get("requestId") or "").strip()
        decision = body.get("decision")
        if not thread_id:
            raise core.T3LocalError(400, "threadId is required.", code="thread_id_required")
        if not request_id:
            raise core.T3LocalError(400, "requestId is required.", code="request_id_required")
        if decision is None or str(decision).strip() == "":
            raise core.T3LocalError(400, "decision is required.", code="decision_required")
        res = await core.respond_thread_approval_async(thread_id, request_id, str(decision))
        _invalidate_api_cache(approvals=True)
        return {
            "ok": True,
            "threadId": res.get("threadId", thread_id),
            "requestId": res.get("requestId", request_id),
            "decision": res.get("decision", decision),
            "result": res.get("result"),
        }
    except Exception as exc:
        _raise_http(exc)


@router.get("/thread/{thread_id:path}")
async def get_thread(
    thread_id: str,
    limit: int = 100,
    view: str = "activity",
    before_position: int | None = None,
    after_position: int | None = None,
    run_limit: int = 50,
    max_chars_per_item: int = 20000,
    item_id: str | None = None,
    text_offset: int | None = None,
):
    try:
        await _require_profile_enabled()
        entry = await asyncio.to_thread(lambda: core.get_registry().resolve(thread_id))
        if entry is None:
            await _sync_from_t3_async()
            entry = await asyncio.to_thread(lambda: core.get_registry().resolve(thread_id))
        real_tid = entry["threadId"] if entry else thread_id

        result = await core.read_thread_activity_async(
            real_tid,
            view=view,
            limit=limit,
            before_position=before_position,
            after_position=after_position,
            run_limit=run_limit,
            max_chars_per_item=max_chars_per_item,
            item_id=item_id,
            text_offset=text_offset,
        )
        parsed = result.get("parsed") or {}
        pending = result.get("pendingRequests") or []
        if not pending:
            try:
                p_res = await core.call_tool_async("t3_pending_request", {"action": "list", "threadId": real_tid})
                pending = p_res.get("requests") or p_res.get("pendingRequests") or []
            except Exception:
                pass

        if entry:
            meta = dict(entry)
        else:
            meta = {
                "threadId": real_tid,
                "alias": real_tid,
                "webUrl": await _thread_web_url(real_tid),
            }
        if "webUrl" not in meta:
            meta["webUrl"] = await _thread_web_url(real_tid)
        if entry:
            meta.update(await asyncio.to_thread(lambda: core.get_registry().compute_ttl(entry)))

        cfg_res, caps_res, approvals_res = await asyncio.gather(
            core.call_tool_async("t3_thread_configure", {"threadId": real_tid}, timeout=10.0),
            core.call_tool_async("orchestrator_capabilities", {}, timeout=10.0),
            core.list_pending_approvals_async(real_tid, timeout=6.0),
            return_exceptions=True,
        )
        pending_approvals: list[dict[str, Any]] = []
        if isinstance(approvals_res, dict):
            pending_approvals = approvals_res.get(real_tid) or []
        providers: list[dict[str, Any]] | None = None
        if isinstance(caps_res, dict):
            try:
                providers = await asyncio.to_thread(core.format_providers, caps_res)
            except Exception:
                providers = None
        cfg: dict[str, Any] = cfg_res if isinstance(cfg_res, dict) else {}
        if cfg:
            effective_cfg = cfg
        else:
            fallback_ms: dict[str, Any] = {
                "instanceId": meta.get("providerInstanceId") or "",
                "model": parsed.get("model") or meta.get("model") or "",
            }
            if isinstance(meta.get("modelOptions"), dict) and meta.get("modelOptions"):
                fallback_ms["options"] = meta["modelOptions"]
            effective_cfg = {
                "modelSelection": fallback_ms,
                "runtimeMode": meta.get("runtimeMode") or "",
                "interactionMode": meta.get("interactionMode") or "",
            }
        config_info = core.describe_thread_config(effective_cfg, providers)

        effective_ms = config_info.get("modelSelection") or {}
        effective_options = core.options_to_dict(effective_ms.get("options"))
        if entry:
            await asyncio.to_thread(lambda: core.get_registry().merge_thread_fields(real_tid, {
                "providerInstanceId": config_info.get("providerInstanceId") or meta.get("providerInstanceId") or "",
                "model": config_info.get("model") or meta.get("model") or "",
                "runtimeMode": config_info.get("runtimeMode") or "",
                "interactionMode": config_info.get("interactionMode") or "",
                "modelOptions": effective_options,
                "thinkingOptionId": config_info.get("thinkingOptionId") or "",
                "thinkingLevel": config_info.get("thinkingLevel") or "",
                "thinkingSupported": bool(config_info.get("thinkingSupported")),
            }))

        thread_obj = {
            "threadId": real_tid,
            "alias": meta.get("alias"),
            "title": parsed.get("title") or meta.get("title"),
            "status": parsed.get("status", "idle"),
            "model": config_info.get("model") or parsed.get("model") or meta.get("model"),
            "providerInstanceId": config_info.get("providerInstanceId") or meta.get("providerInstanceId"),
            "modelSelection": effective_ms or None,
            "thinkingOptionId": config_info.get("thinkingOptionId"),
            "thinkingLevel": config_info.get("thinkingLevel"),
            "thinkingLevelExplicit": bool(config_info.get("thinkingLevelExplicit")),
            "thinkingSupported": bool(config_info.get("thinkingSupported")),
            "thinkingValues": config_info.get("thinkingValues") or [],
            "thinkingDefault": config_info.get("thinkingDefault"),
            "runtimeMode": config_info.get("runtimeMode") or meta.get("runtimeMode"),
            "elevated": bool(core._is_elevated_mode(config_info.get("runtimeMode") or meta.get("runtimeMode") or "")),
            "interactionMode": config_info.get("interactionMode") or meta.get("interactionMode"),
            "projectId": meta.get("projectId"),
            "projectName": meta.get("projectName"),
            "workspaceRoot": meta.get("workspaceRoot"),
            "runCount": parsed.get("runCount") or meta.get("runCount") or 0,
            "waitingForInput": bool(parsed.get("waitingForInput") or pending or pending_approvals),
            "waitingForApproval": bool(pending_approvals),
            "pendingApprovals": pending_approvals,
            "pendingApprovalCount": len(pending_approvals),
            "webUrl": meta.get("webUrl") or await _thread_web_url(real_tid),
            "parentThreadId": parsed.get("parent") or meta.get("parentThreadId"),
            "hermesSessions": meta.get("hermesSessions") or [],
        }

        return {
            "threadId": real_tid,
            "status": parsed.get("status", "idle"),
            "entries": result.get("entries") or [],
            "messages": result.get("messages") or [],
            "latestAssistantText": result.get("latestAssistantText", ""),
            "children": result.get("children") or [],
            "parent": result.get("parent"),
            "pendingRequests": pending,
            "pendingApprovals": pending_approvals,
            "pagination": result.get("pagination") or {},
            "limitApplied": result.get("limitApplied"),
            "maxCharsPerItemApplied": result.get("maxCharsPerItemApplied"),
            "warnings": result.get("warnings") or [],
            "meta": meta,
            "thread": thread_obj,
        }
    except Exception as exc:
        _raise_http(exc)


def _config_payload(thread_id: str, cfg: dict[str, Any], providers: list[dict[str, Any]] | None, meta: dict[str, Any]) -> dict[str, Any]:
    info = core.describe_thread_config(cfg, providers or [])
    ms = info.get("modelSelection") or (cfg.get("modelSelection") if isinstance(cfg.get("modelSelection"), dict) else {})
    runtime_mode = info.get("runtimeMode")
    return {
        "ok": True,
        "threadId": thread_id,
        "modelSelection": ms,
        "providerInstanceId": info.get("providerInstanceId"),
        "shortName": info.get("shortName"),
        "model": info.get("model"),
        "thinkingOptionId": info.get("thinkingOptionId"),
        "thinkingLevel": info.get("thinkingLevel"),
        "thinkingLevelExplicit": bool(info.get("thinkingLevelExplicit")),
        "thinkingSupported": bool(info.get("thinkingSupported")),
        "thinkingValues": info.get("thinkingValues") or [],
        "thinkingDefault": info.get("thinkingDefault"),
        "runtimeMode": runtime_mode,
        "elevated": bool(core._is_elevated_mode(runtime_mode or "")),
        "elevatedWarning": (
            "This thread currently runs in an elevated mode (full-access). Change it only with explicit user intent."
            if core._is_elevated_mode(runtime_mode or "") else None
        ),
        "interactionMode": info.get("interactionMode"),
        "meta": meta,
    }


@router.post("/thread/configure")
async def post_thread_configure(request: Request):
    try:
        await _require_profile_enabled()
        body = await _json(request)
        target = str(body.get("threadId") or body.get("target") or "").strip()
        if not target:
            raise HTTPException(400, "threadId is required.")
        entry = await asyncio.to_thread(lambda: core.get_registry().resolve(target))
        if entry is None:
            await _sync_from_t3_async()
            entry = await asyncio.to_thread(lambda: core.get_registry().resolve(target))
        real_tid = entry["threadId"] if entry else target

        agent_raw = body.get("providerInstanceId") or body.get("agent") or body.get("provider") or ""
        agent = agent_raw.strip() if isinstance(agent_raw, str) else ""
        model_raw = body.get("model")
        model = model_raw.strip() if isinstance(model_raw, str) else ""

        has_thinking = ("thinkingLevel" in body) or ("thinking_level" in body)
        thinking_level: Any = core._UNSET
        if has_thinking:
            thinking_level = body.get("thinkingLevel") if "thinkingLevel" in body else body.get("thinking_level")
        options = body.get("options") if isinstance(body.get("options"), dict) else None
        runtime_mode_raw = body.get("runtimeMode") if "runtimeMode" in body else body.get("runtime_mode")
        has_runtime_mode = isinstance(runtime_mode_raw, str) and bool(runtime_mode_raw.strip())
        requested_runtime_mode = core._normalize_runtime_mode(runtime_mode_raw) if has_runtime_mode else ""
        has_model_mods = bool(agent or model or has_thinking or (options is not None and len(options) > 0))
        has_mods = bool(has_model_mods or has_runtime_mode)

        if not has_mods:
            cfg = await core.call_tool_async("t3_thread_configure", {"threadId": real_tid})
            return {**cfg, "ok": True, "readOnly": True, "threadId": cfg.get("threadId") or real_tid}

        caps = await core.call_tool_async("orchestrator_capabilities", {})
        scan = await asyncio.to_thread(_safe_discover, False)
        providers = await asyncio.to_thread(core.format_providers, caps, detected_clis=scan.get("detected"))
        current_cfg = await core.call_tool_async("t3_thread_configure", {"threadId": real_tid})
        if has_model_mods:
            built = core.build_thread_configure_selection(
                current_cfg,
                providers,
                agent=agent or None,
                model=model or None,
                thinking_level=thinking_level,
                options=options,
            )
            await core.call_tool_async(
                "t3_thread_configure",
                {"threadId": real_tid, "modelSelection": built["modelSelection"]},
            )
        if has_runtime_mode:
            cur_mode = core._normalize_runtime_mode(current_cfg.get("runtimeMode"))
            if requested_runtime_mode != cur_mode:
                await core.set_thread_runtime_mode_async(real_tid, requested_runtime_mode)
        cfg_after = await core.call_tool_async("t3_thread_configure", {"threadId": real_tid})

        meta = dict(entry) if entry else {"threadId": real_tid, "alias": real_tid}
        meta["webUrl"] = meta.get("webUrl") or await _thread_web_url(real_tid)
        payload = _config_payload(real_tid, cfg_after, providers, meta)
        if entry:
            updated = await asyncio.to_thread(lambda: core.get_registry().merge_thread_fields(real_tid, {
                "providerInstanceId": payload.get("providerInstanceId") or "",
                "model": payload.get("model") or "",
                "runtimeMode": payload.get("runtimeMode") or "",
                "interactionMode": payload.get("interactionMode") or "",
                "modelOptions": core.options_to_dict(payload["modelSelection"].get("options")),
                "thinkingOptionId": payload.get("thinkingOptionId") or "",
                "thinkingLevel": payload.get("thinkingLevel") or "",
                "thinkingSupported": bool(payload.get("thinkingSupported")),
            }))
            if updated:
                payload["meta"] = {**updated, "webUrl": updated.get("webUrl") or await _thread_web_url(real_tid)}
        _invalidate_api_cache()
        return payload
    except Exception as exc:
        _raise_http(exc)


@router.post("/thread/launch")
async def post_thread_launch(request: Request):
    try:
        await _require_profile_enabled()
        body = await _json(request)
        message = (body.get("message") or body.get("prompt") or "").strip()
        if not message:
            raise HTTPException(400, {"code": "message_required", "message": "message/prompt must not be empty."})

        alias_raw = (body.get("alias") or "").strip()
        explicit_alias = core.normalize_target(alias_raw) if alias_raw else None
        workspace = (body.get("workspace") or "").strip() or None
        project_id = (body.get("projectId") or "").strip() or None
        session_ids = await asyncio.to_thread(_session_ids_from_body, body)
        hermes_session_id = session_ids[0] if session_ids else None
        title_arg = (body.get("title") or "").strip() or None
        title = title_arg or _clean_title(message)
        agent_raw = body.get("agent") or body.get("providerInstanceId") or body.get("provider") or ""
        agent = agent_raw.strip() if isinstance(agent_raw, str) else ""
        model_raw = body.get("model")
        model = model_raw.strip() if isinstance(model_raw, str) else ""
        thinking_raw = body.get("thinkingLevel") if "thinkingLevel" in body else body.get("thinking_level")
        thinking_level = thinking_raw.strip() if isinstance(thinking_raw, str) else None
        runtime_mode_raw = body.get("runtimeMode") or body.get("runtime_mode") or ""
        runtime_mode = runtime_mode_raw.strip() if isinstance(runtime_mode_raw, str) else None
        wait = bool(body.get("wait", False))
        settings = await asyncio.to_thread(core.get_profile_settings)

        caps = await core.call_tool_async("orchestrator_capabilities", {})
        scan = await asyncio.to_thread(_safe_discover, False)
        providers = await asyncio.to_thread(core.format_providers, caps, detected_clis=scan.get("detected"))
        selection = core.resolve_dispatch_selection(
            providers,
            agent=agent or None,
            model=model or None,
            thinking_level=thinking_level or None,
            runtime_mode=runtime_mode or None,
            allow_elevated=True,
            default_runtime_mode=str(settings.get("defaultRuntimeMode") or core.DEFAULT_RUNTIME_MODE),
        )
        model_sel = selection["modelSelection"]
        chosen_mode = selection["runtimeMode"]

        if explicit_alias and (bool(body.get("reuse")) or not title_arg):
            existing = await asyncio.to_thread(lambda: core.get_registry().resolve(explicit_alias))
            if existing is None:
                try:
                    await _sync_from_t3_async()
                except Exception:
                    pass
                existing = await asyncio.to_thread(lambda: core.get_registry().resolve(explicit_alias))
            if existing is not None:
                if existing.get("archived"):
                    raise core.T3LocalError(
                        400,
                        f"Sub-agent '{existing.get('alias')}' is archived. Unarchive it in T3 before reusing.",
                        extra={"code": "thread_archived", "archived": True, "threadId": existing.get("threadId")},
                        code="thread_archived",
                    )
                tid = existing["threadId"]
                await core.send_thread_message_async(tid, message, "auto")
                await asyncio.to_thread(
                    lambda: core.get_registry().touch(tid, hermes_session_id, hermes_session_ids=session_ids)
                )
                _invalidate_api_cache()
                return {
                    "ok": True,
                    "reused": True,
                    "threadId": tid,
                    "alias": existing.get("alias"),
                    "aliasSource": existing.get("aliasSource", "manual"),
                    "status": existing.get("status", "idle"),
                    "model": existing.get("model"),
                    "providerInstanceId": existing.get("providerInstanceId"),
                    "runtimeMode": existing.get("runtimeMode"),
                    "meta": {**existing, "webUrl": await _thread_web_url(tid)},
                }

        if explicit_alias:
            chosen_alias = explicit_alias
            alias_source = "explicit"
        else:
            suggestion = await asyncio.to_thread(
                core.suggest_task_alias_with_source,
                title=title,
                message=message,
                provider_id=agent or None,
            )
            chosen_alias = suggestion.get("alias") or None
            alias_source = suggestion.get("source") or "fallback"

        proj_name = ""
        ws_info = await asyncio.to_thread(
            core.resolve_session_workspace,
            workspace=workspace,
            hermes_session_id=hermes_session_id,
        )
        ws_root = ws_info.get("workspace") or workspace or ""
        if not project_id and ws_root:
            try:
                proj = await core.find_or_create_project_async(
                    ws_root, create_if_missing=True, title_hint=ws_info.get("projectName")
                )
            except Exception:
                proj = None
            if proj:
                project_id = proj.get("projectId") or proj.get("id")
                proj_name = proj.get("title") or ws_info.get("projectName") or ""
                ws_root = proj.get("workspaceRoot") or ws_root

        launch_args: dict[str, Any] = {
            "title": title,
            "modelSelection": model_sel,
            "message": message,
        }
        if chosen_mode:
            launch_args["runtimeMode"] = chosen_mode
        if project_id:
            launch_args["projectId"] = project_id
        else:
            launch_args["scratch"] = True

        try:
            launched = await core.launch_thread_compat_async(launch_args)
        except core.T3LocalError as exc:
            translated = core.runtime_escalation_error(exc, chosen_mode or "")
            if translated is not None:
                raise translated from exc
            raise
        tid = launched.get("threadId") or (launched.get("thread") or {}).get("threadId") or ""
        if not tid:
            raise HTTPException(502, {"code": "launch_failed", "message": f"t3_thread_launch did not return a threadId: {launched}"})

        launched_thread = launched.get("thread") if isinstance(launched.get("thread"), dict) else {}
        interaction_mode = launched_thread.get("interactionMode") or launched.get("interactionMode") or "default"
        entry = await asyncio.to_thread(
            lambda: core.get_registry().upsert_thread(
                tid,
                alias=chosen_alias,
                alias_source=alias_source,
                project_id=project_id or launched.get("projectId", ""),
                project_name=proj_name or launched.get("projectTitle", ""),
                workspace_root=ws_root,
                provider_id=model_sel["instanceId"],
                model=model_sel["model"],
                title=title,
                message=message,
                hermes_session_id=hermes_session_id,
                hermes_session_ids=session_ids,
                runtime_mode=chosen_mode or "",
                interaction_mode=interaction_mode,
                model_options=model_sel.get("options") or {},
                thinking_option_id=selection.get("thinkingOptionId") or "",
                thinking_level=selection.get("thinkingLevel") or "",
                thinking_supported=bool(selection.get("thinkingSupported")),
            )
        )

        wait_res = None
        if wait:
            timeout_ms = min(max(int(body.get("timeoutMs", 45000)), 1000), 45000)
            wait_res = await core.call_tool_async("t3_thread_wait", {"threadId": tid, "timeoutMs": timeout_ms}, timeout=60.0)

        launch_status = launched_thread.get("status") or launched.get("status") or "running"
        _invalidate_api_cache()
        return {
            "ok": True,
            "threadId": tid,
            "alias": entry["alias"],
            "aliasSource": entry.get("aliasSource", alias_source),
            "title": title,
            "status": launch_status,
            "providerInstanceId": selection["providerInstanceId"],
            "shortName": selection["shortName"],
            "model": selection["model"],
            "modelSelection": model_sel,
            "runtimeMode": chosen_mode,
            "runtimeModeExplicit": bool(selection.get("runtimeModeExplicit")),
            "elevated": bool(selection.get("elevated")),
            "requiresElevatedOptIn": bool(selection.get("requiresElevatedOptIn")),
            "thinkingOptionId": selection.get("thinkingOptionId"),
            "thinkingLevel": selection.get("thinkingLevel"),
            "thinkingSupported": bool(selection.get("thinkingSupported")),
            "fallbackNotices": selection.get("fallbackNotices") or [],
            "meta": {
                **entry,
                "webUrl": await _thread_web_url(tid),
                "boundToSession": bool(set(session_ids) & set(entry.get("hermesSessions") or [])),
            },
            "launch": launched,
            "wait": wait_res,
        }
    except Exception as exc:
        _raise_http(exc)


@router.post("/thread/send")
async def post_thread_send(request: Request):
    try:
        await _require_profile_enabled()
        body = await _json(request)
        target = str(body.get("threadId") or body.get("target") or "").strip()
        message = (body.get("message") or "").strip()
        if not target or not message:
            raise HTTPException(400, {"code": "target_and_message_required", "message": "threadId/target and message are required."})

        entry = await asyncio.to_thread(lambda: core.get_registry().resolve(target))
        if entry is None:
            await _sync_from_t3_async()
            entry = await asyncio.to_thread(lambda: core.get_registry().resolve(target))
        tid = entry["threadId"] if entry else target

        mode = (body.get("mode") or "auto").strip()
        session_ids = await asyncio.to_thread(_session_ids_from_body, body)
        wait = bool(body.get("wait", False))

        res = await core.send_thread_message_async(tid, message, mode)
        await asyncio.to_thread(
            lambda: core.get_registry().touch(tid, hermes_session_ids=session_ids)
        )
        _invalidate_api_cache()

        wait_res = None
        if wait:
            timeout_ms = min(max(int(body.get("timeoutMs", 45000)), 1000), 45000)
            wait_res = await core.call_tool_async("t3_thread_wait", {"threadId": tid, "timeoutMs": timeout_ms}, timeout=60.0)

        sessions = (entry or {}).get("hermesSessions") or []
        return {
            "ok": True,
            "threadId": tid,
            "alias": entry["alias"] if entry else tid,
            "boundToSession": bool(set(session_ids) & set(sessions)),
            "result": res,
            "wait": wait_res,
        }
    except Exception as exc:
        _raise_http(exc)


@router.post("/thread/bind")
async def post_thread_bind(request: Request):
    try:
        await _require_profile_enabled()
        body = await _json(request)
        target = str(body.get("threadId") or body.get("target") or "").strip()
        if not target:
            raise HTTPException(400, {"code": "target_required", "message": "threadId or target is required."})

        if await asyncio.to_thread(lambda: core.get_registry().resolve(target)) is None:
            await _sync_from_t3_async()

        session_ids = await asyncio.to_thread(_session_ids_from_body, body)
        hermes_session_id = session_ids[0] if session_ids else None
        bind = bool(body.get("bind", True))
        new_alias = body.get("alias")
        if new_alias is not None:
            new_alias = str(new_alias).strip()

        new_title = (body.get("title") or "").strip() or None
        entry = await asyncio.to_thread(
            lambda: core.get_registry().bind_session(
                target, hermes_session_id, hermes_session_ids=session_ids, bind=bind, new_alias=new_alias
            )
        )

        if new_title:
            await core.call_tool_async("t3_thread_update", {"threadId": entry["threadId"], "action": "rename", "title": new_title})
            entry = await asyncio.to_thread(
                lambda: core.get_registry().upsert_thread(entry["threadId"], title=new_title)
            )
        _invalidate_api_cache()

        sessions = entry.get("hermesSessions") or []
        return {
            "ok": True,
            "meta": {
                **entry,
                "boundToSession": bool(set(session_ids) & set(sessions)),
                "boundSessionIds": [s for s in sessions if s in set(session_ids)],
                "webUrl": await _thread_web_url(entry["threadId"]),
            },
        }
    except Exception as exc:
        _raise_http(exc)


@router.post("/thread/interrupt")
async def post_thread_interrupt(request: Request):
    try:
        await _require_profile_enabled()
        body = await _json(request)
        target = (body.get("threadId") or body.get("target") or "").strip()
        if not target:
            raise HTTPException(400, "threadId is required.")
        entry = await asyncio.to_thread(lambda: core.get_registry().resolve(target))
        tid = entry["threadId"] if entry else target
        stop = bool(body.get("stop", True))
        res = await core.call_tool_async("t3_thread_interrupt", {"threadId": tid, "stop": stop})
        _invalidate_api_cache()
        return {"ok": True, "threadId": tid, "result": res}
    except Exception as exc:
        _raise_http(exc)


@router.post("/thread/archive")
async def post_thread_archive(request: Request):
    try:
        await _require_profile_enabled()
        body = await _json(request)
        target = (body.get("threadId") or body.get("target") or "").strip() or None
        targets = body.get("targets") or []
        older_than_days = body.get("olderThanDays")
        dry_run = bool(body.get("dryRun", False))

        to_archive: list[str] = []
        if target:
            entry = await asyncio.to_thread(lambda: core.get_registry().resolve(target))
            to_archive.append(entry["threadId"] if entry else target)
        elif targets:
            for t in targets:
                entry = await asyncio.to_thread(lambda tid=t: core.get_registry().resolve(str(tid)))
                to_archive.append(entry["threadId"] if entry else str(t))
        elif older_than_days is not None:
            await _sync_from_t3_async()
            listed = await asyncio.to_thread(
                lambda: core.get_registry().list_entries(
                    ttl_days=int(older_than_days), include_archived=False
                )
            )
            current_key = core.profile_key()
            to_archive = [
                item["threadId"] for item in listed["items"]
                if item.get("expired") and core.entry_owned_by_profile(item, current_key)
            ]
        else:
            raise HTTPException(400, "Provide threadId/targets or olderThanDays.")

        archived_ids: list[str] = []
        errors: list[dict[str, str]] = []
        if not dry_run:
            for tid in to_archive:
                try:
                    await core.call_tool_async("t3_thread_organize", {"threadId": tid, "action": "archive"})
                    archived_ids.append(tid)
                except Exception as exc:
                    errors.append({"threadId": tid, "error": str(exc)})
            if archived_ids:
                await asyncio.to_thread(
                    lambda: core.get_registry().mark_archived(archived_ids, archived=True)
                )
            _invalidate_api_cache()

        return {
            "ok": True,
            "dryRun": dry_run,
            "candidates": to_archive,
            "archivedCount": len(archived_ids),
            "archivedIds": archived_ids,
            "errors": errors,
        }
    except Exception as exc:
        _raise_http(exc)


@router.post("/thread/delete")
async def post_thread_delete(request: Request):
    try:
        await _require_profile_enabled()
        body = await _json(request)
        target = (body.get("threadId") or body.get("target") or "").strip()
        if not target:
            raise HTTPException(400, "threadId is required.")
        reg = core.get_registry()
        entry = await asyncio.to_thread(reg.resolve, target)
        tid = entry["threadId"] if entry else target
        res = await core.delete_thread_async(tid)
        await asyncio.to_thread(reg.remove_thread, tid)
        _invalidate_api_cache()
        return {
            "ok": True,
            "threadId": tid,
            "deleted": True,
            "result": res.get("result"),
        }
    except Exception as exc:
        _raise_http(exc)


@router.post("/thread/sync-summary")
async def post_thread_sync_summary(request: Request):
    try:
        await _require_profile_enabled()
        body = await _json(request)
        target = (body.get("threadId") or body.get("target") or "").strip()
        if not target:
            raise HTTPException(400, "threadId or target is required.")

        entry = await asyncio.to_thread(lambda: core.get_registry().resolve(target))
        if entry is None:
            await _sync_from_t3_async()
            entry = await asyncio.to_thread(lambda: core.get_registry().resolve(target))
        tid = entry["threadId"] if entry else target
        meta = dict(entry) if entry else {"threadId": tid, "alias": tid}

        result = await core.read_thread_activity_async(tid, view="activity", limit=100, max_chars_per_item=20000)
        parsed = result.get("parsed") or {}
        max_chars = int(body.get("maxChars") or 2400)
        summary = core.build_sync_summary(meta, parsed, max_chars=max_chars)
        alias = meta.get("alias") or tid

        return {
            "ok": True,
            "threadId": tid,
            "alias": alias,
            "status": parsed.get("status", "idle"),
            "summary": summary,
            "summaryText": summary,
            "cardDirective": f'::t3agents{{id="{tid}" alias="{alias}"}}',
        }
    except Exception as exc:
        _raise_http(exc)


@router.post("/settings")
async def post_settings(request: Request):
    try:
        await _require_profile_enabled()
        body = await _json(request)
        ttl_days = body.get("ttlDays")
        if ttl_days is None:
            ttl_days = body.get("defaultTtlDays")
        if ttl_days is None:
            raise HTTPException(400, "ttlDays/defaultTtlDays is required.")
        updated = await asyncio.to_thread(lambda: core.get_registry().update_settings(int(ttl_days)))
        _invalidate_api_cache()
        return {
            "ok": True,
            "defaultTtlDays": int(updated.get("ttlDays", ttl_days)),
            "settings": updated,
        }
    except Exception as exc:
        _raise_http(exc)


def _clean_title(message: str) -> str:
    import re as _re
    text = " ".join(str(message or "").split())
    text = _re.sub(r"@t3(?::|-)?[A-Za-z0-9_.-]*", "", text).strip()
    return text[:48].strip() or "Local Subagent"
