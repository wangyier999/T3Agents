"""t3agents Hermes Agent plugin — registers the `t3_local` toolset for dispatching,
configuring, messaging, reading, listing, and cleaning up local T3 Code sub-agents
(e.g. Pi / Claude Code / Codex), plus `/t3` / `/t3-<abbr>` slash shortcuts.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .core import (
    DEFAULT_TTL_DAYS,
    DRIVER_CLI_SPECS,
    WEB_BASE_URL,
    T3LocalError,
    _UNSET as THINKING_UNSET,
    _clean_agent_token,
    _provider_matches,
    agent_summary,
    build_orchestration_note,
    build_thread_configure_selection,
    call_tool_sync,
    current_hermes_session_id,
    describe_thread_config,
    discover_and_sync_local_clis,
    find_or_create_project_sync,
    format_providers,
    installed_agent_summary,
    is_t3_service_reachable,
    parse_thread_activity,
    provider_short_name,
    registry,
    resolve_agent_provider,
    resolve_dispatch_selection,
    resolve_session_workspace,
    set_plugin_context,
    thread_web_url,
    options_to_dict,
)

version = "0.9.3"
_TOOLSET = "t3_local"
_MISSING = object()
_PLUGIN_CTX: Any = None


def _safe_discover(force: bool = False) -> dict[str, Any]:
    """Best-effort local CLI discovery + T3 auto-enable (never raises)."""
    try:
        return discover_and_sync_local_clis(auto_enable=True, force=force)
    except Exception:
        return {
            "detected": None,
            "newlyEnabled": [],
            "settingsUpdated": False,
            "settingsPath": "",
            "installedDrivers": [],
        }


def _live_providers_sync(timeout: float = 60.0) -> list[dict[str, Any]]:
    """Fetch T3 capabilities enriched with cached local CLI detection."""
    scan = _safe_discover(force=False)
    caps = call_tool_sync("orchestrator_capabilities", {}, timeout=timeout)
    return format_providers(caps, detected_clis=scan.get("detected"))


def _json_ok(payload: dict[str, Any]) -> str:
    return json.dumps({"ok": True, **payload}, ensure_ascii=False)


def _json_err(exc: Exception) -> str:
    status = getattr(exc, "status_code", None)
    detail = getattr(exc, "detail", None)
    if isinstance(exc, T3LocalError) or (isinstance(status, int) and isinstance(detail, str)):
        payload: dict[str, Any] = {"ok": False, "status": status, "error": detail}
        extra = getattr(exc, "extra", None)
        if isinstance(extra, dict) and extra:
            merged = dict(extra)
            merged.update(payload)
            payload = merged
        return json.dumps(payload, ensure_ascii=False)
    return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)


def _card_directive(thread_id: str, alias: str) -> str:
    return f'::t3agents{{id="{thread_id}" alias="{alias}"}}'


def _str_arg(args: dict[str, Any], key: str, default: str = "") -> str:
    val = args.get(key)
    if isinstance(val, str):
        return val.strip()
    return default


def _first_str(args: dict[str, Any], keys: tuple[str, ...], default: Any = None) -> Any:
    """Return the first present key's string value (stripped); absent keys return default."""
    for key in keys:
        if key in args:
            val = args.get(key)
            if val is None:
                return None
            if isinstance(val, str):
                return val.strip()
            return val
    return default


def _sync_registry_sync() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    projs = call_tool_sync("t3_project_list", {}).get("projects") or []
    threads = call_tool_sync("t3_thread_list", {"allProjects": True, "includeSubagents": True, "limit": 100}).get("threads") or []
    registry.sync_from_t3(projs, threads)
    return projs, threads


def _resolve_target_sync(target: str) -> dict[str, Any]:
    entry = registry.resolve(target)
    if entry is not None:
        return entry
    _sync_registry_sync()
    entry = registry.resolve(target)
    if entry is None:
        raise T3LocalError(404, f"未找到本地子 Agent: '{target}'")
    return entry


def _wait_and_read_sync(thread_id: str, wait: bool, timeout_ms: int) -> dict[str, Any]:
    wait_res: dict[str, Any] = {}
    if wait:
        clamped = max(1000, min(int(timeout_ms), 45000))
        wait_res = call_tool_sync("t3_thread_wait", {"threadId": thread_id, "timeoutMs": clamped}, timeout=max(60.0, clamped / 1000.0 + 15.0))
    raw_read = call_tool_sync("t3_thread_read", {"threadId": thread_id, "view": "activity", "limit": 100, "maxCharsPerItem": 20000})
    parsed = parse_thread_activity(raw_read)
    if wait_res.get("status") and not parsed.get("status"):
        parsed["status"] = wait_res["status"]
    return parsed


def _summarize_steps(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for e in entries:
        kind = e.get("kind")
        if kind == "thinking":
            steps.append({"kind": "thinking", "summary": e.get("summary", "")})
        elif kind == "tool_call":
            steps.append({
                "kind": "tool_call",
                "toolName": e.get("toolName", ""),
                "status": e.get("status", ""),
                "argsSummary": e.get("argsSummary", ""),
                "resultSummary": e.get("resultSummary", ""),
            })
        elif kind == "subagent":
            steps.append({"kind": "subagent", "threadId": e.get("threadId", ""), "summary": e.get("summary", "")})
    return steps


def _cfg_fields(thread_id: str, cfg: dict[str, Any], providers: list[dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    info = describe_thread_config(cfg or {}, providers or [])
    ms = info.get("modelSelection") or {}
    return {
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


def _merge_cfg_into_registry(thread_id: str, fields: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    ms = fields.get("modelSelection") if isinstance(fields.get("modelSelection"), dict) else {}
    updated = registry.merge_thread_fields(thread_id, {
        "providerInstanceId": fields.get("providerInstanceId") or "",
        "model": fields.get("model") or "",
        "runtimeMode": fields.get("runtimeMode") or "",
        "interactionMode": fields.get("interactionMode") or "",
        "modelOptions": options_to_dict(ms.get("options")),
        "thinkingOptionId": fields.get("thinkingOptionId") or "",
        "thinkingLevel": fields.get("thinkingLevel") or "",
        "thinkingSupported": bool(fields.get("thinkingSupported")),
    })
    if updated:
        return {**updated, "webUrl": updated.get("webUrl") or thread_web_url(thread_id)}
    return meta


def _handle_dispatch(args: dict[str, Any], **_kw) -> str:
    try:
        message = (args.get("message") or "").strip()
        if not message:
            return _json_err(T3LocalError(400, "message 不能为空"))

        alias = (args.get("alias") or "").strip() or None
        workspace = (args.get("workspace") or "").strip() or None
        project_id = (args.get("project_id") or "").strip() or None
        hermes_session_id = (args.get("hermes_session_id") or "").strip() or current_hermes_session_id()
        title = (args.get("title") or "").strip() or None
        agent = _str_arg(args, "agent") or _str_arg(args, "provider") or _str_arg(args, "providerInstanceId") or ""
        model = _str_arg(args, "model") or ""
        thinking_raw = _first_str(args, ("thinking_level", "thinkingLevel", "effort", "reasoning_effort"), default=None)
        thinking_level = thinking_raw if isinstance(thinking_raw, str) and thinking_raw.strip() else None
        runtime_mode = _str_arg(args, "runtime_mode") or _str_arg(args, "runtimeMode") or ""
        wait = bool(args.get("wait", True))
        timeout_ms = int(args.get("timeout_ms") or 45000)

        # If alias already exists in registry and caller is not explicitly creating a new
        # titled thread (or explicitly set reuse=True), reuse that active thread directly.
        if alias and (bool(args.get("reuse")) or not title):
            existing = registry.resolve(alias)
            if existing is None:
                _sync_registry_sync()
                existing = registry.resolve(alias)
            if existing is not None and not existing.get("archived"):
                tid = existing["threadId"]
                call_tool_sync("t3_thread_send", {"threadId": tid, "message": message, "mode": "auto"})
                registry.touch(tid, hermes_session_id=hermes_session_id)
                parsed = _wait_and_read_sync(tid, wait=wait, timeout_ms=timeout_ms)
                return _json_ok({
                    "reused": True,
                    "alias": existing["alias"],
                    "threadId": tid,
                    "projectId": existing.get("projectId", ""),
                    "projectName": existing.get("projectName", ""),
                    "workspaceRoot": existing.get("workspaceRoot", ""),
                    "providerInstanceId": existing.get("providerInstanceId", ""),
                    "model": existing.get("model", ""),
                    "status": parsed.get("status", "idle"),
                    "reply": parsed.get("latestAssistantText", ""),
                    "steps": _summarize_steps(parsed.get("entries") or [])[-12:],
                    "children": parsed.get("children") or [],
                    "pendingRequests": parsed.get("pendingRequests") or [],
                    "webUrl": thread_web_url(tid),
                    "cardDirective": _card_directive(tid, existing["alias"]),
                })

        caps = call_tool_sync("orchestrator_capabilities", {})
        scan = _safe_discover(force=False)
        providers = format_providers(caps, detected_clis=scan.get("detected"))
        selection = resolve_dispatch_selection(
            providers,
            agent=agent or None,
            model=model or None,
            thinking_level=thinking_level,
            runtime_mode=runtime_mode or None,
        )
        model_sel = selection["modelSelection"]
        chosen_mode = selection["runtimeMode"]

        proj_name = ""
        ws_info = resolve_session_workspace(workspace=workspace, hermes_session_id=hermes_session_id)
        ws_root = ws_info.get("workspace") or workspace or ""
        if not project_id and ws_root:
            try:
                proj = find_or_create_project_sync(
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
            "title": title or (message[:48].replace("\n", " ").strip() or "Local Subagent"),
            "modelSelection": model_sel,
            "runtimeMode": chosen_mode,
            "message": message,
        }
        if project_id:
            launch_args["projectId"] = project_id
        else:
            launch_args["scratch"] = True

        launched = call_tool_sync("t3_thread_launch", launch_args)
        tid = launched.get("threadId") or (launched.get("thread") or {}).get("threadId") or ""
        if not tid:
            return _json_err(T3LocalError(502, f"t3_thread_launch 未返回 threadId: {launched}"))

        launched_thread = launched.get("thread") if isinstance(launched.get("thread"), dict) else {}
        interaction_mode = launched_thread.get("interactionMode") or launched.get("interactionMode") or "default"
        entry = registry.upsert_thread(
            tid,
            alias=alias,
            project_id=project_id or launched.get("projectId", ""),
            project_name=proj_name or launched.get("projectTitle", ""),
            workspace_root=ws_root,
            provider_id=model_sel["instanceId"],
            model=model_sel["model"],
            title=launch_args["title"],
            message=message,
            hermes_session_id=hermes_session_id,
            runtime_mode=chosen_mode,
            interaction_mode=interaction_mode,
            model_options=model_sel.get("options") or {},
            thinking_option_id=selection.get("thinkingOptionId") or "",
            thinking_level=selection.get("thinkingLevel") or "",
            thinking_supported=bool(selection.get("thinkingSupported")),
        )

        parsed = _wait_and_read_sync(tid, wait=wait, timeout_ms=timeout_ms)
        return _json_ok({
            "reused": False,
            "alias": entry["alias"],
            "threadId": tid,
            "projectId": entry.get("projectId", ""),
            "projectName": entry.get("projectName", ""),
            "workspaceRoot": entry.get("workspaceRoot", ""),
            "workspaceSource": ws_info.get("source", ""),
            "providerInstanceId": selection["providerInstanceId"],
            "shortName": selection["shortName"],
            "displayName": selection["displayName"],
            "model": selection["model"],
            "runtimeMode": chosen_mode,
            "thinkingOptionId": selection.get("thinkingOptionId"),
            "thinkingLevel": selection.get("thinkingLevel"),
            "thinkingSupported": bool(selection.get("thinkingSupported")),
            "fallbackNotices": selection.get("fallbackNotices") or [],
            "status": parsed.get("status", "idle"),
            "reply": parsed.get("latestAssistantText", ""),
            "steps": _summarize_steps(parsed.get("entries") or [])[-12:],
            "children": parsed.get("children") or [],
            "pendingRequests": parsed.get("pendingRequests") or [],
            "webUrl": thread_web_url(tid),
            "cardDirective": _card_directive(tid, entry["alias"]),
        })
    except Exception as exc:
        return _json_err(exc)


def _handle_configure(args: dict[str, Any], **_kw) -> str:
    try:
        target = (args.get("target") or "").strip()
        if not target:
            return _json_err(T3LocalError(400, "target 不能为空"))
        entry = _resolve_target_sync(target)
        tid = entry["threadId"]

        agent = _str_arg(args, "agent") or _str_arg(args, "provider") or _str_arg(args, "providerInstanceId") or ""
        model = _str_arg(args, "model") or ""
        thinking_raw = _first_str(
            args,
            ("thinking_level", "thinkingLevel", "effort", "reasoning_effort"),
            default=_MISSING,
        )
        has_thinking = thinking_raw is not _MISSING
        if isinstance(thinking_raw, str):
            thinking_raw = thinking_raw.strip()
        options = args.get("options")
        if isinstance(options, str):
            try:
                options = json.loads(options)
            except (json.JSONDecodeError, ValueError):
                options = None
        if not isinstance(options, dict):
            options = None

        current_cfg = call_tool_sync("t3_thread_configure", {"threadId": tid})
        providers: list[dict[str, Any]] = []
        try:
            providers = _live_providers_sync()
        except Exception:
            providers = []

        has_mods = bool(agent or model or has_thinking or (options is not None and len(options) > 0))
        if not has_mods:
            meta = dict(entry)
            meta["webUrl"] = meta.get("webUrl") or thread_web_url(tid)
            fields = _cfg_fields(tid, current_cfg, providers, meta)
            fields["readOnly"] = True
            return _json_ok(fields)

        built = build_thread_configure_selection(
            current_cfg,
            providers,
            agent=agent or None,
            model=model or None,
            thinking_level=(thinking_raw if has_thinking else THINKING_UNSET),
            options=options,
        )
        call_tool_sync("t3_thread_configure", {"threadId": tid, "modelSelection": built["modelSelection"]})
        cfg_after = call_tool_sync("t3_thread_configure", {"threadId": tid})

        meta = dict(entry)
        meta["webUrl"] = meta.get("webUrl") or thread_web_url(tid)
        fields = _cfg_fields(tid, cfg_after, providers, meta)
        fields["meta"] = _merge_cfg_into_registry(tid, fields, meta)
        return _json_ok(fields)
    except Exception as exc:
        return _json_err(exc)


def _handle_send(args: dict[str, Any], **_kw) -> str:
    try:
        target = (args.get("target") or "").strip()
        message = (args.get("message") or "").strip()
        if not target or not message:
            return _json_err(T3LocalError(400, "target 和 message 不能为空"))

        entry = _resolve_target_sync(target)
        tid = entry["threadId"]
        mode = (args.get("mode") or "auto").strip()
        hermes_session_id = (args.get("hermes_session_id") or "").strip() or current_hermes_session_id()
        wait = bool(args.get("wait", True))
        timeout_ms = int(args.get("timeout_ms") or 45000)

        call_tool_sync("t3_thread_send", {"threadId": tid, "message": message, "mode": mode})
        registry.touch(tid, hermes_session_id=hermes_session_id)
        parsed = _wait_and_read_sync(tid, wait=wait, timeout_ms=timeout_ms)

        return _json_ok({
            "alias": entry["alias"],
            "threadId": tid,
            "status": parsed.get("status", "idle"),
            "reply": parsed.get("latestAssistantText", ""),
            "steps": _summarize_steps(parsed.get("entries") or [])[-12:],
            "children": parsed.get("children") or [],
            "pendingRequests": parsed.get("pendingRequests") or [],
            "webUrl": thread_web_url(tid),
            "cardDirective": _card_directive(tid, entry["alias"]),
        })
    except Exception as exc:
        return _json_err(exc)


def _handle_read(args: dict[str, Any], **_kw) -> str:
    try:
        target = (args.get("target") or "").strip()
        if not target:
            return _json_err(T3LocalError(400, "target 不能为空"))

        entry = _resolve_target_sync(target)
        tid = entry["threadId"]
        limit = min(int(args.get("limit") or 100), 100)
        raw_read = call_tool_sync("t3_thread_read", {"threadId": tid, "view": "activity", "limit": limit, "maxCharsPerItem": 20000})
        parsed = parse_thread_activity(raw_read)

        pending = parsed.get("pendingRequests") or []
        if not pending:
            try:
                p_res = call_tool_sync("t3_pending_request", {"action": "list", "threadId": tid})
                pending = p_res.get("requests") or p_res.get("pendingRequests") or []
            except Exception:
                pass

        return _json_ok({
            "alias": entry["alias"],
            "threadId": tid,
            "title": entry.get("title", ""),
            "projectName": entry.get("projectName", ""),
            "workspaceRoot": entry.get("workspaceRoot", ""),
            "providerInstanceId": parsed.get("providerInstanceId") or entry.get("providerInstanceId", ""),
            "model": parsed.get("model") or entry.get("model", ""),
            "runtimeMode": parsed.get("runtimeMode") or entry.get("runtimeMode", ""),
            "interactionMode": parsed.get("interactionMode") or entry.get("interactionMode", ""),
            "status": parsed.get("status", "idle"),
            "reply": parsed.get("latestAssistantText", ""),
            "steps": _summarize_steps(parsed.get("entries") or []),
            "children": parsed.get("children") or [],
            "parent": parsed.get("parent"),
            "pendingRequests": pending,
            "webUrl": thread_web_url(tid),
            "cardDirective": _card_directive(tid, entry["alias"]),
        })
    except Exception as exc:
        return _json_err(exc)


def _handle_list(args: dict[str, Any], **_kw) -> str:
    try:
        _sync_registry_sync()
        workspace = (args.get("workspace") or "").strip() or None
        hermes_session_id = (args.get("hermes_session_id") or "").strip() or current_hermes_session_id()
        ttl_days = int(args["ttl_days"]) if args.get("ttl_days") is not None else DEFAULT_TTL_DAYS
        include_archived = bool(args.get("include_archived", False))
        only_bound = bool(args.get("only_bound", False))

        res = registry.list_entries(
            workspace=workspace,
            hermes_session_id=hermes_session_id,
            ttl_days=ttl_days,
            include_archived=include_archived,
            only_bound=only_bound,
        )
        return _json_ok({
            "threads": res["items"],
            "total": len(res["items"]),
            "expiredCount": res["expiredCount"],
            "boundCount": res["boundCount"],
            "ttlDays": res["ttlDays"],
        })
    except Exception as exc:
        return _json_err(exc)


def _handle_cleanup(args: dict[str, Any], **_kw) -> str:
    try:
        _sync_registry_sync()
        older_than_days = int(args.get("older_than_days") if args.get("older_than_days") is not None else DEFAULT_TTL_DAYS)
        dry_run = bool(args.get("dry_run", False))
        targets = args.get("targets") or []

        to_archive: list[dict[str, Any]] = []
        if targets:
            for t in targets:
                entry = registry.resolve(str(t))
                if entry and not entry.get("archived"):
                    to_archive.append(entry)
        else:
            listed = registry.list_entries(ttl_days=older_than_days, include_archived=False)
            to_archive = [item for item in listed["items"] if item.get("expired")]

        archived_ids: list[str] = []
        errors: list[dict[str, str]] = []
        if not dry_run:
            for item in to_archive:
                tid = item["threadId"]
                try:
                    call_tool_sync("t3_thread_organize", {"threadId": tid, "action": "archive"})
                    archived_ids.append(tid)
                except Exception as exc:
                    errors.append({"threadId": tid, "error": str(exc)})
            if archived_ids:
                registry.mark_archived(archived_ids, archived=True)

        return _json_ok({
            "dryRun": dry_run,
            "olderThanDays": older_than_days,
            "candidates": [{"alias": x["alias"], "threadId": x["threadId"], "ageDays": x.get("ageDays")} for x in to_archive],
            "archivedCount": len(archived_ids),
            "archivedIds": archived_ids,
            "errors": errors,
        })
    except Exception as exc:
        return _json_err(exc)


def _handle_providers(args: dict[str, Any], **_kw) -> str:
    try:
        rescan = bool(args.get("rescan", False))
        scan = _safe_discover(force=rescan)
        if scan.get("settingsUpdated"):
            time.sleep(1.0)
        caps = call_tool_sync("orchestrator_capabilities", {})
        providers = format_providers(caps, detected_clis=scan.get("detected"))
        ready = [p for p in providers if p.get("ready")]
        ready_agents = [agent_summary(p) for p in ready]
        installed_agents = [
            installed_agent_summary(p)
            for p in providers
            if p.get("statusCode") in ("ready", "needs_auth")
        ]
        default_selection = None
        if ready:
            try:
                default_selection = resolve_dispatch_selection(providers)
            except T3LocalError:
                default_selection = None

        agent_filter = _str_arg(args, "agent")
        filtered = providers
        if agent_filter:
            token = _clean_agent_token(agent_filter)
            filtered = [p for p in providers if _provider_matches(p, token)]

        return _json_ok({
            "providers": filtered,
            "readyCount": len(ready),
            "readyAgents": ready_agents,
            "installedAgents": installed_agents,
            "installedDrivers": scan.get("installedDrivers") or [],
            "newlyEnabled": scan.get("newlyEnabled") or [],
            "settingsUpdated": bool(scan.get("settingsUpdated")),
            "settingsUrl": WEB_BASE_URL + "/settings/providers",
            "defaultSelection": default_selection,
            "agentFilter": agent_filter or None,
        })
    except Exception as exc:
        return _json_err(exc)


# ---------------------------------------------------------------------------
# Slash commands (/t3, /t3-<abbr>)
# ---------------------------------------------------------------------------

def _slash_overview(session_id: str | None = None) -> str:
    lines: list[str] = ["本地 T3 Code 子 Agent"]
    try:
        providers = _live_providers_sync(timeout=10.0)
        ready = [p for p in providers if p.get("ready")]
        pending_auth = [p for p in providers if p.get("statusCode") == "needs_auth"]
        if ready:
            lines.append("当前设备已就绪 Agent:")
            for p in ready:
                short = p.get("shortName") or provider_short_name(p)
                token = p.get("dispatchToken") or f"t3-{short}"
                dm = p.get("defaultModel") or ""
                think_bits = ""
                if p.get("supportsThinking"):
                    model_items = [m for m in (p.get("models") or []) if m.get("id") == dm]
                    if model_items:
                        vals = model_items[0].get("thinkingValues") or []
                        dflt = model_items[0].get("thinkingDefault")
                        think_bits = f" · 思考等级: {dflt or '未指定'}" + (f" ({'/'.join(vals)})" if vals else "")
                lines.append(f"- {p.get('displayName')} (`{p.get('providerInstanceId')}`) → @{token} / /{token} · 默认模型: {dm}{think_bits}")
        elif not pending_auth:
            lines.append(f"当前设备没有已就绪的本地 Agent（请在 {WEB_BASE_URL}/settings/providers 启用）")
        for p in pending_auth:
            short = p.get("shortName") or provider_short_name(p)
            token = p.get("dispatchToken") or f"t3-{short}"
            lines.append(
                f"- 待在 T3 登录：{p.get('displayName') or short} (@{token} / /{token})"
                f" — 请打开 {WEB_BASE_URL}/settings/providers 登录后使用"
            )
    except Exception as exc:
        lines.append(f"(无法读取本地 T3 Provider: {exc})")

    try:
        _sync_registry_sync()
        listed = registry.list_entries(hermes_session_id=session_id, include_archived=False)
        items = listed["items"]
        lines.append("")
        if items:
            lines.append("活跃子 Agent:")
            for e in items[:30]:
                lines.append(
                    f"- @t3:{e.get('alias')} · threadId={e.get('threadId')} · 状态={e.get('status', '')}"
                    f" · 模型={e.get('model', '')} · 项目={e.get('projectName', '')}"
                )
        else:
            lines.append("活跃子 Agent: 无")
    except Exception as exc:
        lines.append(f"(无法读取本地子 Agent 列表: {exc})")

    lines.append("")
    lines.append("用法: /t3 <缩写|别名|任务> [任务]  ·  例: /t3 agy 检查测试 或 /t3 :pi-1 继续  ·  /t3 list")
    lines.append("提示: 派发命令会先交由当前会话主 Agent 解析模型/思考等级并编写任务提示词，再调用 T3 Code 派发。")
    return "\n".join(lines)


def _slash_handoff_to_main_agent(
    mode: str,
    display: str,
    target_or_agent: str | None,
    session_id: str | None,
    session_key: str | None = None,
) -> str:
    """Route a slash dispatch/send request through the current session's main Agent instead of raw pass-through."""
    eff_sid = (session_id or "").strip() or current_hermes_session_id()
    eff_skey = (session_key or "").strip() or None
    ws_info = resolve_session_workspace(hermes_session_id=eff_sid, session_key=eff_skey)
    note = build_orchestration_note(
        mode,
        target_or_agent,
        workspace=ws_info.get("workspace"),
        hermes_session_id=eff_sid,
    )
    payload = f"{display}\n\n{note}"

    ctx = _PLUGIN_CTX
    if ctx is not None and hasattr(ctx, "inject_message"):
        try:
            ok = False
            if eff_skey:
                ok = bool(ctx.inject_message(payload, role="user", session_key=eff_skey))
            if not ok:
                ok = bool(ctx.inject_message(payload, role="user"))
            if ok:
                return "已转交当前会话主 Agent：将先根据你的需求编写任务提示词并解析模型/思考等级，再派发子 Agent。"
        except Exception:
            pass

    return "\n".join([
        "为避免将原始提示词直接透传给 T3 Code，请直接发送以下消息，由当前会话主 Agent 先编写任务提示词并解析模型/思考等级后再派发：",
        display,
        "（提示：在 Hermes Desktop 中输入 /t3 或 /t3-<abbr> 会自动交由主 Agent 编排；若在 CLI/消息端使用，可在 config.yaml 启用 plugins.entries.t3agents.allow_gateway_injection: true。）",
    ])


def _slash_send_entry(entry: dict[str, Any], message: str, session_id: str | None) -> str:
    tid = entry["threadId"]
    call_tool_sync("t3_thread_send", {"threadId": tid, "message": message, "mode": "auto"})
    registry.touch(tid, hermes_session_id=session_id)
    alias = entry["alias"]
    return "\n".join([
        f"已发送给 @t3:{alias}（threadId={tid}）",
        f"查看进展: local_t3_read(target=\"@t3:{alias}\") 或等待卡片更新",
        _card_directive(tid, alias),
    ])


def _slash_dispatch_with_selection(selection: dict[str, Any], message: str, session_id: str | None) -> str:
    model_sel = selection["modelSelection"]
    title = message[:48].replace("\n", " ").strip() or "Local Subagent"
    launch_args: dict[str, Any] = {
        "title": title,
        "modelSelection": model_sel,
        "runtimeMode": selection["runtimeMode"],
        "message": message,
        "scratch": True,
    }
    launched = call_tool_sync("t3_thread_launch", launch_args, timeout=30.0)
    tid = launched.get("threadId") or (launched.get("thread") or {}).get("threadId") or ""
    if not tid:
        raise T3LocalError(502, f"t3_thread_launch 未返回 threadId: {launched}")
    lthread = launched.get("thread") if isinstance(launched.get("thread"), dict) else {}
    entry = registry.upsert_thread(
        tid,
        project_id=launched.get("projectId", ""),
        project_name=launched.get("projectTitle", ""),
        provider_id=model_sel["instanceId"],
        model=model_sel["model"],
        title=title,
        hermes_session_id=session_id,
        runtime_mode=selection["runtimeMode"],
        interaction_mode=lthread.get("interactionMode") or launched.get("interactionMode") or "default",
        model_options=model_sel.get("options") or {},
        thinking_option_id=selection.get("thinkingOptionId") or "",
        thinking_level=selection.get("thinkingLevel") or "",
        thinking_supported=bool(selection.get("thinkingSupported")),
    )
    alias = entry["alias"]
    lines = [
        f"已派发给 {selection.get('displayName')} → @t3:{alias}（threadId={tid}）",
        f"模型: {selection.get('model')} · 思考等级: {selection.get('thinkingLevel') or '默认'} · 运行模式: {selection.get('runtimeMode')}",
    ]
    notices = selection.get("fallbackNotices") or []
    if notices:
        lines.append("回退提示:")
        for n in notices:
            lines.append(f"- {n.get('message')}")
    lines.append(f"查看进展: local_t3_read(target=\"@t3:{alias}\")")
    lines.append(_card_directive(tid, alias))
    return "\n".join(lines)


def _slash_help_hint(token: str, providers: list[dict[str, Any]] | None = None) -> str:
    ready = [p for p in (providers or []) if p.get("ready")]
    lines = [f"未找到匹配的 Agent、缩写或别名: '{token}'"]
    if ready:
        lines.append("当前已就绪 Agent: " + ", ".join(
            f"{p.get('shortName')} (@{p.get('dispatchToken')})" for p in ready
        ))
    lines.append("用法: /t3 <缩写|别名> <任务> · /t3 list 查看已就绪 Agent 与活跃子 Agent · /t3 :<alias> <任务> 复用已有子 Agent")
    return "\n".join(lines)


def _handle_slash_t3(raw_args: str, **kwargs) -> str:
    session_id = kwargs.get("session_id") or kwargs.get("sessionId")
    session_key = kwargs.get("session_key") or kwargs.get("sessionKey")
    text = (raw_args or "").strip()
    if not text:
        return _slash_overview(session_id)

    parts = text.split(None, 1)
    first = parts[0]
    remainder = parts[1].strip() if len(parts) > 1 else ""

    explicit_thread = first.startswith(":") or first.lower().startswith("@t3:")

    token = first
    changed = True
    while changed and token:
        changed = False
        for pfx in ("@t3:", "@t3-", "t3:", "t3-", "@", ":", "-"):
            if token.lower().startswith(pfx):
                token = token[len(pfx):]
                changed = True
                break
    token = token.strip()

    if not explicit_thread and token.lower() in {"list", "ls", "agents", "help", "?", "-h", "--help", "帮助"}:
        return _slash_overview(session_id)

    if not token:
        return _slash_overview(session_id)

    try:
        # 1) Thread alias addressing: explicit ':' / '@t3:' or existing alias in local registry
        entry = registry.resolve(token)
        if entry is not None:
            if not remainder:
                return f"请提供要发送给 @t3:{entry['alias']} 的内容，例如：/t3 :{entry['alias']} 继续"
            return _slash_handoff_to_main_agent(
                "send", f"@t3:{entry['alias']} {remainder}", f"@t3:{entry['alias']}", session_id, session_key
            )
        if explicit_thread:
            try:
                _sync_registry_sync()
            except Exception:
                pass
            entry = registry.resolve(token)
            if entry is None:
                return f"未找到本地子 Agent 别名 '{token}'。使用 /t3 list 查看活跃子 Agent。"
            if not remainder:
                return f"请提供要发送给 @t3:{entry['alias']} 的内容，例如：/t3 :{entry['alias']} 继续"
            return _slash_handoff_to_main_agent(
                "send", f"@t3:{entry['alias']} {remainder}", f"@t3:{entry['alias']}", session_id, session_key
            )

        # 2) Agent shorthand → hand off to main Agent for prompt crafting & model/thinking resolution
        try:
            providers = _live_providers_sync()
        except Exception:
            providers = []
        matched_provider = None
        if providers:
            try:
                matched_provider = resolve_agent_provider(providers, token)
            except Exception as agent_exc:
                if not (isinstance(agent_exc, T3LocalError) or (type(agent_exc).__name__ == "T3LocalError" and hasattr(agent_exc, "detail"))):
                    raise
                # Last chance: maybe the alias was created in T3 after our last registry load.
                try:
                    _sync_registry_sync()
                except Exception:
                    pass
                entry = registry.resolve(token)
                if entry is not None:
                    if not remainder:
                        return f"请提供要发送给 @t3:{entry['alias']} 的内容，例如：/t3 :{entry['alias']} 继续"
                    return _slash_handoff_to_main_agent(
                        "send", f"@t3:{entry['alias']} {remainder}", f"@t3:{entry['alias']}", session_id, session_key
                    )
                # If the user specifically named a known-but-not-ready agent (e.g. needs_auth / not_installed), surface that error.
                extra = getattr(agent_exc, "extra", None)
                extra = extra if isinstance(extra, dict) else {}
                if extra.get("statusCode") in ("needs_auth", "disabled_installed", "not_installed", "unavailable"):
                    return f"{agent_exc.detail}\n\n{_slash_help_hint(token, providers)}"
                matched_provider = None

        if matched_provider is not None:
            short = matched_provider.get("shortName") or provider_short_name(matched_provider)
            display_name = matched_provider.get("displayName") or short
            if not remainder:
                return f"请提供要交给 {display_name} (@t3-{short}) 的任务，例如：/t3 {short} 你的任务"
            return _slash_handoff_to_main_agent("dispatch", f"@t3-{short} {remainder}", short, session_id, session_key)

        # 3) Plain natural-language `/t3 <task>` → let the main Agent pick agent/model/prompt
        return _slash_handoff_to_main_agent("dispatch", f"@t3 {text}", None, session_id, session_key)
    except T3LocalError as exc:
        return exc.detail
    except Exception as exc:
        return f"/t3 执行失败: {exc}"


def _make_agent_command_handler(short: str):
    def _handler(raw_args: str, **kwargs) -> str:
        session_id = kwargs.get("session_id") or kwargs.get("sessionId")
        session_key = kwargs.get("session_key") or kwargs.get("sessionKey")
        message = (raw_args or "").strip()
        try:
            providers = _live_providers_sync()
            selection = resolve_dispatch_selection(providers, agent=short)
            if not message:
                return f"请提供要交给 {selection.get('displayName')} (@t3-{selection.get('shortName')}) 的任务。"
            eff_short = selection.get("shortName") or short
            return _slash_handoff_to_main_agent("dispatch", f"@t3-{eff_short} {message}", eff_short, session_id, session_key)
        except T3LocalError as exc:
            return exc.detail
        except Exception as exc:
            return f"/t3-{short} 执行失败: {exc}"

    return _handler


_TOOLS: dict[str, tuple[Any, str, dict[str, Any], list[str]]] = {
    "local_t3_dispatch": (
        _handle_dispatch,
        "派发新的本地 T3 Code 子 Agent（支持 agent 缩写如 pi/cc/codex/agy、模型与思考等级；默认优先 Pi + deepseek-v4.1-flash，full-access），或复用已有 alias 继续对话。调用前主 Agent 应先编写清晰自包含的任务提示词 `message`（剔除“帮我唤起子agent/用某模型”等元指令，除非用户明确要求嵌套否则附加“不要再创建子 Agent”的约束），切勿把用户原始调度口语直接透传。未传 `workspace` 时自动绑定当前会话所属项目路径或 Hermes 默认工作区。",
        {
            "message": {"type": "string", "description": "主 Agent 编写好的清晰、自包含子 Agent 任务提示词（不含调度元指令）。"},
            "alias": {"type": "string", "description": "可选简短任务别名（2–3 个英文小写短词 kebab-case，如 comm-test、fix-login，≤16 字符，不含 t3: 前缀或引擎/模型名）；留空则按任务自动生成。复用已有线程请优先调用 local_t3_send（仅在未传 title 或显式 reuse=true 时复用同名活跃线程）。"},
            "reuse": {"type": "boolean", "description": "可选：为 true 且命中已有同名活跃 alias 时直接复用该线程；默认 false（传了 title 时将新建线程并自动追加数字后缀避免冲突）。"},
            "agent": {"type": "string", "description": "可选指定 Agent（缩写/别名/driverKind/providerInstanceId，如 pi、cc、codex、agy；也可用 provider 兼容字段）。"},
            "provider": {"type": "string", "description": "兼容字段：可选指定 Provider（如 pi）。"},
            "model": {"type": "string", "description": "可选指定模型 ID 或唯一简称（如 gemini-4-hydrogen、hydrogen、magpie/group/deepseek-v4.1-flash）。"},
            "thinking_level": {"type": "string", "description": "可选思考等级（如 off/low/medium/high/xhigh/max，自动匹配 thinking/effort/thought_level；也可用 thinkingLevel/effort/reasoning_effort）。"},
            "thinkingLevel": {"type": "string", "description": "thinking_level 的驼峰兼容字段。"},
            "effort": {"type": "string", "description": "thinking_level 的兼容别名。"},
            "reasoning_effort": {"type": "string", "description": "thinking_level 的兼容别名。"},
            "workspace": {"type": "string", "description": "可选项目工作区路径；省略时自动绑定当前会话所属 Hermes 项目路径，无项目则绑定 Hermes 智能体工作区。"},
            "project_id": {"type": "string", "description": "可选本地 T3 projectId。"},
            "hermes_session_id": {"type": "string", "description": "可选当前 Hermes 主会话 ID，用于绑定。"},
            "title": {"type": "string", "description": "可选新线程标题。"},
            "runtime_mode": {"type": "string", "description": "可选运行模式，默认 full-access。"},
            "wait": {"type": "boolean", "description": "是否等待本轮完成并读取结果，默认 true。"},
            "timeout_ms": {"type": "integer", "description": "等待超时毫秒数（最大 45000），默认 45000。"},
        },
        ["message"],
    ),
    "local_t3_configure": (
        _handle_configure,
        "查看或调整已有本地 T3 子 Agent（@t3:<alias> / alias / threadId）的模型、思考等级与模型 options；不传修改字段时只读返回当前配置，显式传入不支持的思考等级会返回 400 并列出可选值。",
        {
            "target": {"type": "string", "description": "子 Agent 标识：@t3:<alias>、alias 或 threadId。"},
            "agent": {"type": "string", "description": "可选切换 Agent（缩写/别名/driverKind，如 pi、cc）；也可用 provider/providerInstanceId。"},
            "provider": {"type": "string", "description": "兼容字段：可选切换 Provider。"},
            "model": {"type": "string", "description": "可选切换模型 ID。"},
            "thinking_level": {"type": "string", "description": "可选思考等级；传空字符串或 null 表示清除思考等级设置、恢复模型默认。"},
            "thinkingLevel": {"type": "string", "description": "thinking_level 的驼峰兼容字段。"},
            "options": {"type": "object", "description": "可选额外 modelSelection.options 键值（与现有 options 合并，保留其他键）。"},
        },
        ["target"],
    ),
    "local_t3_send": (
        _handle_send,
        "向已有本地 T3 子 Agent（支持 @t3:<alias>、alias 或 threadId）发送续聊消息并自动绑定当前会话。",
        {
            "target": {"type": "string", "description": "子 Agent 标识：@t3:<alias>、alias 或 threadId。"},
            "message": {"type": "string", "description": "发送给子 Agent 的续聊内容。"},
            "mode": {"type": "string", "enum": ["auto", "queue", "steer", "restart"], "description": "发送模式，默认 auto。"},
            "hermes_session_id": {"type": "string", "description": "可选当前 Hermes 主会话 ID。"},
            "wait": {"type": "boolean", "description": "是否等待执行完成，默认 true。"},
            "timeout_ms": {"type": "integer", "description": "等待超时毫秒数（最大 45000），默认 45000。"},
        },
        ["target", "message"],
    ),
    "local_t3_read": (
        _handle_read,
        "读取本地 T3 子 Agent（@t3:<alias> / alias / threadId）的最新干净回复、状态、折叠步骤摘要、子线程与待处理请求。",
        {
            "target": {"type": "string", "description": "子 Agent 标识：@t3:<alias>、alias 或 threadId。"},
            "limit": {"type": "integer", "description": "读取的 activity 条目数上限，默认 100。"},
        },
        ["target"],
    ),
    "local_t3_list": (
        _handle_list,
        "列出当前项目或全局的本地 T3 子 Agent，含别名、绑定状态与 TTL 过期状态。",
        {
            "workspace": {"type": "string", "description": "可选项目路径过滤。"},
            "hermes_session_id": {"type": "string", "description": "可选当前 Hermes 会话 ID，用于标记 boundToSession。"},
            "ttl_days": {"type": "integer", "description": "过期判定天数，默认 7（传 0 表示不过期）。"},
            "include_archived": {"type": "boolean", "description": "是否包含已归档线程，默认 false。"},
            "only_bound": {"type": "boolean", "description": "是否只列出绑定到当前会话的线程，默认 false。"},
        },
        [],
    ),
    "local_t3_cleanup": (
        _handle_cleanup,
        "归档超过指定天数未活跃的本地 T3 子 Agent，或归档指定目标列表。",
        {
            "older_than_days": {"type": "integer", "description": "未活跃超过多少天视为过期，默认 7。"},
            "dry_run": {"type": "boolean", "description": "仅预览候选列表而不实际归档，默认 false。"},
            "targets": {"type": "array", "items": {"type": "string"}, "description": "可选显式指定要归档的 @t3:<alias> / alias / threadId 列表。"},
        },
        [],
    ),
    "local_t3_providers": (
        _handle_providers,
        "查看本地 T3 Code 可用的 Provider、Agent 缩写、默认选择与模型/思考等级列表；返回 installed/statusCode/statusLabel/setupHint 与 installedAgents，支持可选 agent 过滤与 rescan 重新扫描本机 CLI 并自动启用。",
        {
            "agent": {"type": "string", "description": "可选按 Agent 缩写/别名/driverKind 过滤 Provider。"},
            "rescan": {"type": "boolean", "description": "可选强制重新扫描本机已安装 CLI 并同步启用状态，默认 false（使用 60 秒缓存）。"},
        },
        [],
    ),
}


def register(ctx) -> None:
    """Register all 7 local T3 tools, the t3agents skill, and /t3 / /t3-<abbr> slash commands."""
    global _PLUGIN_CTX
    _PLUGIN_CTX = ctx
    try:
        set_plugin_context(ctx)
    except Exception:
        pass
    for name, (handler, description, properties, required) in _TOOLS.items():
        parameters: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            parameters["required"] = required
        ctx.register_tool(
            name=name,
            toolset=_TOOLSET,
            schema={"name": name, "description": description, "parameters": parameters},
            handler=handler,
            is_async=False,
            description=description,
            emoji="🤖",
        )
    if hasattr(ctx, "register_skill"):
        try:
            ctx.register_skill(
                "t3agents",
                Path(__file__).resolve().parent / "skills" / "t3agents" / "SKILL.md",
                description="Use when dispatching, configuring, messaging, or reading local T3 Code CLI sub-agents (@t3-<abbr> / @t3:<alias>) via t3agents.",
            )
        except Exception:
            pass

    if hasattr(ctx, "register_command"):
        try:
            ctx.register_command(
                "t3",
                handler=_handle_slash_t3,
                description="本地 T3 Code 子 Agent：/t3 list 查看已就绪 Agent 与活跃子 Agent；/t3 <缩写> <任务> 派发；/t3 :<alias> <任务> 复用。",
                args_hint="<list|缩写|别名> [任务]",
                argument_mode="text",
                busy_policy="dispatch",
            )
        except Exception:
            pass

        # Startup auto-discovery: scan installed local CLIs, auto-enable them in T3 settings,
        # then register /t3-<shortName> for every ready or needs-auth (installed) provider.
        # Best-effort only: never block or crash gateway startup.
        scan: dict[str, Any] = {}
        try:
            scan = discover_and_sync_local_clis(auto_enable=True, force=True)
            if scan.get("settingsUpdated"):
                try:
                    time.sleep(1.0)
                except Exception:
                    pass
        except Exception:
            scan = {}
        detected = scan.get("detected") if isinstance(scan.get("detected"), dict) else None
        installed_drivers = [str(d) for d in (scan.get("installedDrivers") or []) if d]

        providers: list[dict[str, Any]] = []
        if is_t3_service_reachable(timeout=1.0):
            try:
                caps = call_tool_sync("orchestrator_capabilities", {}, timeout=2.5)
                providers = format_providers(caps, detected_clis=detected)
            except Exception:
                providers = []

        cmd_targets: list[tuple[str, str]] = []
        seen_shorts: set[str] = set()
        if providers:
            for p in providers:
                if p.get("statusCode") not in ("ready", "needs_auth"):
                    continue
                short = p.get("shortName") or provider_short_name(p)
                if not short or short in seen_shorts:
                    continue
                seen_shorts.add(short)
                cmd_targets.append((short, p.get("displayName") or short))
        else:
            # T3 temporarily unreachable/unhelpful: fall back to locally detected CLIs.
            for driver in installed_drivers:
                short = provider_short_name(driver)
                if not short or short in seen_shorts:
                    continue
                seen_shorts.add(short)
                display = (DRIVER_CLI_SPECS.get(driver) or {}).get("displayName") or driver
                cmd_targets.append((short, display))

        for short, display in cmd_targets:
            cmd_name = f"t3-{short}"
            try:
                ctx.register_command(
                    cmd_name,
                    handler=_make_agent_command_handler(short),
                    description=f"用 {display}（@t3-{short}）快速派发本地 T3 Code 子 Agent 任务。",
                    args_hint="<任务>",
                    argument_mode="text",
                    busy_policy="dispatch",
                )
            except Exception:
                pass
