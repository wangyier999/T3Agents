"""FastAPI backend for the t3agents standalone desktop plugin."""
from __future__ import annotations

import asyncio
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
    core.registry.sync_from_t3(projs, threads)
    return projs, threads


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, core.T3LocalError):
        raise HTTPException(exc.status_code, exc.detail)
    raise HTTPException(500, str(exc))


def _safe_discover(force: bool = False) -> dict[str, Any]:
    """Best-effort local CLI discovery + T3 auto-enable (never raises)."""
    try:
        return core.discover_and_sync_local_clis(auto_enable=True, force=force)
    except Exception:
        return {
            "detected": None,
            "newlyEnabled": [],
            "settingsUpdated": False,
            "settingsPath": "",
            "installedDrivers": [],
        }


def _providers_response(
    caps: dict[str, Any],
    scan: dict[str, Any],
    *,
    agent_filter: str = "",
) -> dict[str, Any]:
    providers = [
        {**p, "instanceId": p.get("instanceId") or p.get("providerInstanceId", "")}
        for p in core.format_providers(caps, detected_clis=scan.get("detected"))
    ]
    ready_agents = [core.agent_summary(p) for p in providers if p.get("ready")]
    installed_agents = [
        core.installed_agent_summary(p)
        for p in providers
        if p.get("statusCode") in ("ready", "needs_auth")
    ]
    default_selection = None
    if any(p.get("ready") for p in providers):
        try:
            default_selection = core.resolve_dispatch_selection(providers)
        except core.T3LocalError:
            default_selection = None
    filtered = providers
    if agent_filter:
        token = core._clean_agent_token(agent_filter)
        filtered = [p for p in providers if core._provider_matches(p, token)]
    return {
        "providers": filtered,
        "readyCount": sum(1 for p in providers if p["ready"]),
        "readyAgents": ready_agents,
        "installedAgents": installed_agents,
        "installedDrivers": scan.get("installedDrivers") or [],
        "newlyEnabled": scan.get("newlyEnabled") or [],
        "settingsUpdated": bool(scan.get("settingsUpdated")),
        "settingsUrl": core.WEB_BASE_URL + "/settings/providers",
        "defaultSelection": default_selection,
        "defaultProvider": core.DEFAULT_PROVIDER_ID,
        "defaultModel": core.DEFAULT_MODEL_ID,
    }


@router.get("/state")
async def get_state():
    tok = await asyncio.to_thread(core.token_status)
    settings = core.registry.get_settings()
    ttl_days = int(settings.get("ttlDays", core.DEFAULT_TTL_DAYS))
    healthy = False
    health_error = None
    ready_providers = 0
    cli_found = bool(tok.get("t3CliFound"))
    auto_auth = bool(tok.get("autoAuthSupported"))
    service_running = await asyncio.to_thread(core.is_t3_service_reachable, 1.0)

    # Zero-config auto-mint: if local t3 service is already running and CLI is available,
    # automatically obtain/refresh a scoped bearer token without requiring manual setup.
    if service_running and not tok["ok"] and auto_auth:
        try:
            await asyncio.to_thread(core.ensure_token, False, allow_issue=True)
            tok = await asyncio.to_thread(core.token_status)
        except core.T3LocalError as exc:
            health_error = exc.detail
        except Exception as exc:
            health_error = str(exc)

    if tok["ok"] and service_running:
        try:
            caps = await core.call_tool_async("orchestrator_capabilities", {}, timeout=10.0)
            provs = core.format_providers(caps)
            ready_providers = sum(1 for p in provs if p["ready"])
            healthy = True
            # Re-read token status in case a 401 triggered automatic renewal.
            tok = await asyncio.to_thread(core.token_status)
            try:
                await _sync_from_t3_async()
            except Exception:
                pass
        except core.T3LocalError as exc:
            health_error = exc.detail
        except Exception as exc:
            health_error = str(exc)
    elif not service_running:
        health_error = (
            "本地 T3 Code 后台服务尚未启动。"
            if cli_found
            else "未检测到本地 T3 Code CLI，请先安装 https://t3.codes。"
        )
    elif not health_error:
        health_error = tok.get("error")

    listed = core.registry.list_entries(ttl_days=ttl_days, include_archived=False)
    active_count = len(listed["items"])
    expired_count = listed["expiredCount"]

    setup_hints: list[str] = []
    if not cli_found and not tok["ok"]:
        setup_hints.append("1. 请先安装 T3 Code CLI（https://t3.codes）。")
        setup_hints.append("2. 安装完成后启动服务（t3 service install），再点击「重新检测」即可自动连接，无需手动配置 MCP。")
    elif cli_found and not service_running:
        setup_hints.append("已检测到本地 T3 Code CLI，但后台服务尚未运行。")
        setup_hints.append("点击「一键启动并连接」即可自动启动服务并完成鉴权，无需手动配置 MCP。")
    elif cli_found and not tok["ok"]:
        setup_hints.append("已检测到本地 T3 Code CLI，点击「一键启动并连接」即可自动签发本地访问令牌并连接。")
    elif not tok["ok"]:
        setup_hints.append("本地 T3 授权令牌已过期或无效，请安装本地 t3 CLI 或重新授权 T3-code-cli。")
    elif not healthy:
        setup_hints.append(
            f"无法连接到本地 T3 服务 ({core.WEB_BASE_URL})，请点击「一键启动并连接」或运行 t3 service status 检查。"
        )
    if healthy and ready_providers == 0:
        setup_hints.append(
            f"本地 T3 服务已连接，但尚未启用任何本地 Agent CLI（如 Pi / Codex / Claude / Antigravity），请打开 {core.WEB_BASE_URL}/settings/providers 添加并启用。"
        )

    browser_session: dict[str, Any] = {
        "paired": False,
        "status": "unavailable",
        "t3CliFound": cli_found,
    }
    try:
        browser_session = await asyncio.to_thread(core.get_browser_pairing_status)
    except Exception:
        pass
    mcp_days = browser_session.get("mcpDaysRemaining")
    if tok["ok"] and not auto_auth and isinstance(mcp_days, (int, float)) and mcp_days <= 3:
        setup_hints.append(
            f"本地 T3 授权令牌剩余约 {max(0, round(mcp_days))} 天过期，建议及时续期。"
        )

    default_ws_info = core.resolve_session_workspace()
    return {
        "healthy": healthy,
        "ok": healthy,
        "error": health_error,
        "setupHints": setup_hints,
        "mcpUrl": core.MCP_URL,
        "webBaseUrl": core.WEB_BASE_URL,
        "serverUrl": core.WEB_BASE_URL,
        "t3CliFound": cli_found,
        "autoAuthSupported": auto_auth,
        "serviceRunning": service_running,
        "tokenOk": tok["ok"],
        "tokenExists": tok["exists"],
        "tokenSource": tok.get("source"),
        "tokenError": tok.get("error"),
        "sessionActive": core.any_session_active(),
        "browserSession": browser_session,
        "defaultWorkspace": default_ws_info.get("workspace") or "",
        "defaultWorkspaceSource": default_ws_info.get("source") or "",
        "readyProviders": ready_providers,
        "activeCount": active_count,
        "totalCount": active_count,
        "expiredCount": expired_count,
        "ttlDays": ttl_days,
        "defaultTtlDays": ttl_days,
    }


@router.post("/service/ensure")
async def post_service_ensure():
    res = await asyncio.to_thread(core.ensure_t3_service_and_auth)
    healthy = False
    ready_providers = 0
    err = res.get("error")
    tok_src = res.get("tokenSource")
    if res.get("ok"):
        if res.get("newlyEnabled"):
            await asyncio.sleep(1.0)
        try:
            caps = await core.call_tool_async("orchestrator_capabilities", {}, timeout=10.0)
            provs = core.format_providers(caps)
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
        except Exception as exc:
            err = str(exc)
    return {
        "ok": bool(res.get("ok") and healthy),
        "healthy": healthy,
        "t3CliFound": bool(res.get("t3CliFound")),
        "serviceRunning": bool(res.get("serviceRunning")),
        "startedService": bool(res.get("startedService")),
        "tokenOk": bool(res.get("tokenOk")),
        "tokenSource": tok_src,
        "readyProviders": ready_providers,
        "newlyEnabled": list(res.get("newlyEnabled") or []),
        "error": err,
    }


@router.get("/browser/status")
async def get_browser_status():
    try:
        bs = await asyncio.to_thread(core.get_browser_pairing_status, True)
        return {"ok": True, "browserSession": bs}
    except Exception as exc:
        _raise_http(exc)


@router.post("/browser/open")
async def post_browser_open(request: Request):
    try:
        body = await _json(request)
        target_url = str(body.get("targetUrl") or body.get("url") or "").strip()
        force_pair = bool(body.get("forcePair") or body.get("force"))
        return await asyncio.to_thread(core.prepare_browser_open, target_url, force_pair)
    except Exception as exc:
        _raise_http(exc)


@router.get("/providers")
async def get_providers(rescan: bool = False):
    try:
        scan = _safe_discover(force=rescan)
        if scan.get("settingsUpdated"):
            await asyncio.sleep(1.0)
        caps = await core.call_tool_async("orchestrator_capabilities", {})
        return _providers_response(caps, scan)
    except Exception as exc:
        _raise_http(exc)


@router.post("/providers/scan")
async def post_providers_scan():
    try:
        scan = _safe_discover(force=True)
        if scan.get("settingsUpdated"):
            await asyncio.sleep(1.2)
        caps = await core.call_tool_async("orchestrator_capabilities", {})
        return {"ok": True, **_providers_response(caps, scan)}
    except Exception as exc:
        _raise_http(exc)


@router.get("/projects")
async def get_projects():
    try:
        res = await core.call_tool_async("t3_project_list", {})
        projs = []
        for p in res.get("projects") or []:
            if isinstance(p, dict):
                pid = p.get("projectId") or p.get("id") or ""
                projs.append({**p, "projectId": pid, "id": pid})
        return {"projects": projs}
    except Exception as exc:
        _raise_http(exc)


@router.post("/threads")
async def post_threads(request: Request):
    try:
        body = await _json(request)
        await _sync_from_t3_async()
        ttl_raw = body.get("ttlDays")
        ttl_days = int(ttl_raw) if ttl_raw is not None else None
        res = core.registry.list_entries(
            workspace=body.get("workspace") or None,
            hermes_session_id=body.get("hermesSessionId") or None,
            ttl_days=ttl_days,
            include_archived=bool(body.get("includeArchived", False)),
            only_bound=bool(body.get("onlyBound", False)),
            search=body.get("search") or None,
        )
        return {
            "threads": res["items"],
            "total": len(res["items"]),
            "expiredCount": res["expiredCount"],
            "boundCount": res["boundCount"],
            "ttlDays": res["ttlDays"],
        }
    except Exception as exc:
        _raise_http(exc)


@router.get("/thread/{thread_id:path}")
async def get_thread(thread_id: str, limit: int = 100, view: str = "activity"):
    try:
        entry = core.registry.resolve(thread_id)
        if entry is None:
            await _sync_from_t3_async()
            entry = core.registry.resolve(thread_id)

        real_tid = entry["threadId"] if entry else thread_id
        raw = await core.call_tool_async(
            "t3_thread_read",
            {"threadId": real_tid, "view": view, "limit": min(max(limit, 1), 100), "maxCharsPerItem": 20000},
        )
        parsed = core.parse_thread_activity(raw)

        pending = parsed.get("pendingRequests") or []
        if not pending:
            try:
                p_res = await core.call_tool_async("t3_pending_request", {"action": "list", "threadId": real_tid})
                pending = p_res.get("requests") or p_res.get("pendingRequests") or []
            except Exception:
                pass

        meta = dict(entry) if entry else {"threadId": real_tid, "alias": real_tid, "webUrl": core.thread_web_url(real_tid)}
        if "webUrl" not in meta:
            meta["webUrl"] = core.thread_web_url(real_tid)
        if entry:
            meta.update(core.registry.compute_ttl(entry))

        cfg_res, caps_res = await asyncio.gather(
            core.call_tool_async("t3_thread_configure", {"threadId": real_tid}, timeout=10.0),
            core.call_tool_async("orchestrator_capabilities", {}, timeout=10.0),
            return_exceptions=True,
        )
        providers: list[dict[str, Any]] | None = None
        if isinstance(caps_res, dict):
            try:
                providers = core.format_providers(caps_res)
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
            core.registry.merge_thread_fields(real_tid, {
                "providerInstanceId": config_info.get("providerInstanceId") or meta.get("providerInstanceId") or "",
                "model": config_info.get("model") or meta.get("model") or "",
                "runtimeMode": config_info.get("runtimeMode") or "",
                "interactionMode": config_info.get("interactionMode") or "",
                "modelOptions": effective_options,
                "thinkingOptionId": config_info.get("thinkingOptionId") or "",
                "thinkingLevel": config_info.get("thinkingLevel") or "",
                "thinkingSupported": bool(config_info.get("thinkingSupported")),
            })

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
            "interactionMode": config_info.get("interactionMode") or meta.get("interactionMode"),
            "projectId": meta.get("projectId"),
            "projectName": meta.get("projectName"),
            "workspaceRoot": meta.get("workspaceRoot"),
            "runCount": parsed.get("runCount") or meta.get("runCount") or 0,
            "waitingForInput": bool(parsed.get("waitingForInput") or pending),
            "webUrl": meta.get("webUrl") or core.thread_web_url(real_tid),
            "parentThreadId": parsed.get("parent") or meta.get("parentThreadId"),
            "hermesSessions": meta.get("hermesSessions") or [],
        }

        return {
            "threadId": real_tid,
            "status": parsed.get("status", "idle"),
            "entries": parsed.get("entries") or [],
            "messages": parsed.get("messages") or [],
            "latestAssistantText": parsed.get("latestAssistantText", ""),
            "children": parsed.get("children") or [],
            "parent": parsed.get("parent"),
            "pendingRequests": pending,
            "meta": meta,
            "thread": thread_obj,
        }
    except Exception as exc:
        _raise_http(exc)


def _config_payload(thread_id: str, cfg: dict[str, Any], providers: list[dict[str, Any]] | None, meta: dict[str, Any]) -> dict[str, Any]:
    info = core.describe_thread_config(cfg, providers or [])
    ms = info.get("modelSelection") or (cfg.get("modelSelection") if isinstance(cfg.get("modelSelection"), dict) else {})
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
        "runtimeMode": info.get("runtimeMode"),
        "interactionMode": info.get("interactionMode"),
        "meta": meta,
    }


@router.post("/thread/configure")
async def post_thread_configure(request: Request):
    try:
        body = await _json(request)
        target = (body.get("threadId") or body.get("target") or "").strip()
        if not target:
            raise HTTPException(400, "threadId 不能为空")

        entry = core.registry.resolve(target)
        if entry is None:
            await _sync_from_t3_async()
            entry = core.registry.resolve(target)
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
        has_mods = bool(agent or model or has_thinking or (options is not None and len(options) > 0))

        if not has_mods:
            cfg = await core.call_tool_async("t3_thread_configure", {"threadId": real_tid})
            return {**cfg, "ok": True, "readOnly": True, "threadId": cfg.get("threadId") or real_tid}

        caps = await core.call_tool_async("orchestrator_capabilities", {})
        scan = _safe_discover(force=False)
        providers = core.format_providers(caps, detected_clis=scan.get("detected"))
        current_cfg = await core.call_tool_async("t3_thread_configure", {"threadId": real_tid})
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
        cfg_after = await core.call_tool_async("t3_thread_configure", {"threadId": real_tid})

        meta = dict(entry) if entry else {"threadId": real_tid, "alias": real_tid}
        meta["webUrl"] = meta.get("webUrl") or core.thread_web_url(real_tid)
        payload = _config_payload(real_tid, cfg_after, providers, meta)
        if entry:
            updated = core.registry.merge_thread_fields(real_tid, {
                "providerInstanceId": payload.get("providerInstanceId") or "",
                "model": payload.get("model") or "",
                "runtimeMode": payload.get("runtimeMode") or "",
                "interactionMode": payload.get("interactionMode") or "",
                "modelOptions": core.options_to_dict(payload["modelSelection"].get("options")),
                "thinkingOptionId": payload.get("thinkingOptionId") or "",
                "thinkingLevel": payload.get("thinkingLevel") or "",
                "thinkingSupported": bool(payload.get("thinkingSupported")),
            })
            if updated:
                payload["meta"] = {**updated, "webUrl": updated.get("webUrl") or core.thread_web_url(real_tid)}
        return payload
    except Exception as exc:
        _raise_http(exc)


@router.post("/thread/launch")
async def post_thread_launch(request: Request):
    try:
        body = await _json(request)
        message = (body.get("message") or body.get("prompt") or "").strip()
        if not message:
            raise HTTPException(400, "message/prompt 不能为空")

        alias = (body.get("alias") or "").strip() or None
        workspace = (body.get("workspace") or "").strip() or None
        project_id = (body.get("projectId") or "").strip() or None
        hermes_session_id = (body.get("hermesSessionId") or "").strip() or None
        title = (body.get("title") or "").strip() or (message[:48].replace("\n", " ").strip() or "Local Subagent")
        agent_raw = body.get("agent") or body.get("providerInstanceId") or body.get("provider") or ""
        agent = agent_raw.strip() if isinstance(agent_raw, str) else ""
        model_raw = body.get("model")
        model = model_raw.strip() if isinstance(model_raw, str) else ""
        thinking_raw = body.get("thinkingLevel") if "thinkingLevel" in body else body.get("thinking_level")
        thinking_level = thinking_raw.strip() if isinstance(thinking_raw, str) else None
        runtime_mode_raw = body.get("runtimeMode") or body.get("runtime_mode") or ""
        runtime_mode = runtime_mode_raw.strip() if isinstance(runtime_mode_raw, str) else None
        wait = bool(body.get("wait", False))

        caps = await core.call_tool_async("orchestrator_capabilities", {})
        scan = _safe_discover(force=False)
        providers = core.format_providers(caps, detected_clis=scan.get("detected"))
        selection = core.resolve_dispatch_selection(
            providers,
            agent=agent or None,
            model=model or None,
            thinking_level=thinking_level or None,
            runtime_mode=runtime_mode or None,
        )
        model_sel = selection["modelSelection"]
        chosen_mode = selection["runtimeMode"]

        proj_name = ""
        ws_info = core.resolve_session_workspace(workspace=workspace, hermes_session_id=hermes_session_id)
        ws_root = ws_info.get("workspace") or workspace or ""
        if not project_id and ws_root:
            try:
                proj = await core.find_or_create_project_async(
                    ws_root,
                    create_if_missing=True,
                    title_hint=ws_info.get("projectName"),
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
            "runtimeMode": chosen_mode,
            "message": message,
        }
        if project_id:
            launch_args["projectId"] = project_id
        else:
            launch_args["scratch"] = True

        launched = await core.call_tool_async("t3_thread_launch", launch_args)
        tid = launched.get("threadId") or (launched.get("thread") or {}).get("threadId") or ""
        if not tid:
            raise HTTPException(502, f"t3_thread_launch 未返回 threadId: {launched}")

        launched_thread = launched.get("thread") if isinstance(launched.get("thread"), dict) else {}
        interaction_mode = launched_thread.get("interactionMode") or launched.get("interactionMode") or "default"
        entry = core.registry.upsert_thread(
            tid,
            alias=alias,
            project_id=project_id or launched.get("projectId", ""),
            project_name=proj_name or launched.get("projectTitle", ""),
            workspace_root=ws_root,
            provider_id=model_sel["instanceId"],
            model=model_sel["model"],
            title=title,
            message=message,
            hermes_session_id=hermes_session_id,
            runtime_mode=chosen_mode,
            interaction_mode=interaction_mode,
            model_options=model_sel.get("options") or {},
            thinking_option_id=selection.get("thinkingOptionId") or "",
            thinking_level=selection.get("thinkingLevel") or "",
            thinking_supported=bool(selection.get("thinkingSupported")),
        )

        wait_res = None
        if wait:
            timeout_ms = min(max(int(body.get("timeoutMs", 45000)), 1000), 45000)
            wait_res = await core.call_tool_async("t3_thread_wait", {"threadId": tid, "timeoutMs": timeout_ms}, timeout=60.0)

        launch_status = (
            launched_thread.get("status")
            or launched.get("status")
            or "running"
        )
        return {
            "threadId": tid,
            "alias": entry["alias"],
            "title": title,
            "status": launch_status,
            "providerInstanceId": selection["providerInstanceId"],
            "shortName": selection["shortName"],
            "model": selection["model"],
            "modelSelection": model_sel,
            "runtimeMode": chosen_mode,
            "thinkingOptionId": selection.get("thinkingOptionId"),
            "thinkingLevel": selection.get("thinkingLevel"),
            "thinkingSupported": bool(selection.get("thinkingSupported")),
            "fallbackNotices": selection.get("fallbackNotices") or [],
            "meta": {**entry, "webUrl": core.thread_web_url(tid), "boundToSession": bool(hermes_session_id)},
            "launch": launched,
            "wait": wait_res,
        }
    except Exception as exc:
        _raise_http(exc)


@router.post("/thread/send")
async def post_thread_send(request: Request):
    try:
        body = await _json(request)
        target = (body.get("threadId") or body.get("target") or "").strip()
        message = (body.get("message") or "").strip()
        if not target or not message:
            raise HTTPException(400, "threadId/target 和 message 不能为空")

        entry = core.registry.resolve(target)
        if entry is None:
            await _sync_from_t3_async()
            entry = core.registry.resolve(target)
        tid = entry["threadId"] if entry else target

        mode = (body.get("mode") or "auto").strip()
        hermes_session_id = (body.get("hermesSessionId") or "").strip() or None
        wait = bool(body.get("wait", False))

        res = await core.call_tool_async("t3_thread_send", {"threadId": tid, "message": message, "mode": mode})
        core.registry.touch(tid, hermes_session_id=hermes_session_id)

        wait_res = None
        if wait:
            timeout_ms = min(max(int(body.get("timeoutMs", 45000)), 1000), 45000)
            wait_res = await core.call_tool_async("t3_thread_wait", {"threadId": tid, "timeoutMs": timeout_ms}, timeout=60.0)

        return {
            "ok": True,
            "threadId": tid,
            "alias": entry["alias"] if entry else tid,
            "result": res,
            "wait": wait_res,
        }
    except Exception as exc:
        _raise_http(exc)


@router.post("/thread/bind")
async def post_thread_bind(request: Request):
    try:
        body = await _json(request)
        target = (body.get("threadId") or body.get("target") or "").strip()
        if not target:
            raise HTTPException(400, "threadId 或 target 不能为空")

        if core.registry.resolve(target) is None:
            await _sync_from_t3_async()

        hermes_session_id = (body.get("hermesSessionId") or "").strip() or None
        bind = bool(body.get("bind", True))
        new_alias = body.get("alias")
        if new_alias is not None:
            new_alias = str(new_alias).strip()

        new_title = (body.get("title") or "").strip() or None
        entry = core.registry.bind_session(target, hermes_session_id, bind=bind, new_alias=new_alias)

        if new_title:
            await core.call_tool_async("t3_thread_update", {"threadId": entry["threadId"], "action": "rename", "title": new_title})
            entry = core.registry.upsert_thread(entry["threadId"], title=new_title)

        return {
            "ok": True,
            "meta": {
                **entry,
                "boundToSession": bool(hermes_session_id and hermes_session_id in (entry.get("hermesSessions") or [])),
                "webUrl": core.thread_web_url(entry["threadId"]),
            },
        }
    except Exception as exc:
        _raise_http(exc)


@router.post("/thread/interrupt")
async def post_thread_interrupt(request: Request):
    try:
        body = await _json(request)
        target = (body.get("threadId") or body.get("target") or "").strip()
        if not target:
            raise HTTPException(400, "threadId 不能为空")
        entry = core.registry.resolve(target)
        tid = entry["threadId"] if entry else target
        stop = bool(body.get("stop", True))
        res = await core.call_tool_async("t3_thread_interrupt", {"threadId": tid, "stop": stop})
        return {"ok": True, "threadId": tid, "result": res}
    except Exception as exc:
        _raise_http(exc)


@router.post("/thread/archive")
async def post_thread_archive(request: Request):
    try:
        body = await _json(request)
        target = (body.get("threadId") or body.get("target") or "").strip() or None
        targets = body.get("targets") or []
        older_than_days = body.get("olderThanDays")
        dry_run = bool(body.get("dryRun", False))

        to_archive: list[str] = []
        if target:
            entry = core.registry.resolve(target)
            to_archive.append(entry["threadId"] if entry else target)
        elif targets:
            for t in targets:
                entry = core.registry.resolve(str(t))
                to_archive.append(entry["threadId"] if entry else str(t))
        elif older_than_days is not None:
            await _sync_from_t3_async()
            listed = core.registry.list_entries(ttl_days=int(older_than_days), include_archived=False)
            to_archive = [item["threadId"] for item in listed["items"] if item.get("expired")]
        else:
            raise HTTPException(400, "请提供 threadId/targets 或 olderThanDays")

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
                core.registry.mark_archived(archived_ids, archived=True)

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


@router.post("/thread/sync-summary")
async def post_thread_sync_summary(request: Request):
    try:
        body = await _json(request)
        target = (body.get("threadId") or body.get("target") or "").strip()
        if not target:
            raise HTTPException(400, "threadId 或 target 不能为空")

        entry = core.registry.resolve(target)
        if entry is None:
            await _sync_from_t3_async()
            entry = core.registry.resolve(target)
        tid = entry["threadId"] if entry else target
        meta = dict(entry) if entry else {"threadId": tid, "alias": tid}

        raw = await core.call_tool_async(
            "t3_thread_read",
            {"threadId": tid, "view": "activity", "limit": 100, "maxCharsPerItem": 20000},
        )
        parsed = core.parse_thread_activity(raw)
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
        body = await _json(request)
        ttl_days = body.get("ttlDays")
        if ttl_days is None:
            ttl_days = body.get("defaultTtlDays")
        if ttl_days is None:
            raise HTTPException(400, "ttlDays/defaultTtlDays 不能为空")
        updated = core.registry.update_settings(int(ttl_days))
        return {
            "ok": True,
            "defaultTtlDays": int(updated.get("ttlDays", ttl_days)),
            "settings": updated,
        }
    except Exception as exc:
        _raise_http(exc)
