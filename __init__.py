"""t3agents Hermes Agent plugin - registers the `t3_local` toolset for dispatching,
configuring, messaging, reading, listing, and cleaning up local T3 Code sub-agents
(e.g. Pi / Claude Code / Codex), plus `/t3` / `/t3-<abbr>` slash shortcuts.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from . import core
from .core import (
    DEFAULT_TTL_DAYS,
    DRIVER_CLI_SPECS,
    T3LocalError,
    _clean_agent_token,
    _provider_matches,
    agent_summary,
    build_orchestration_note,
    build_thread_configure_selection,
    call_tool_sync,
    current_hermes_session_id,
    current_hermes_session_ids,
    describe_thread_config,
    discover_and_sync_local_clis,
    entry_owned_by_profile,
    find_or_create_project_sync,
    format_providers,
    get_profile_settings,
    get_registry,
    hermes_home,
    installed_agent_summary,
    is_profile_enabled,
    is_t3_service_reachable,
    normalize_target,
    options_to_dict,
    parse_thread_activity,
    profile_key,
    provider_catalog_signature,
    provider_short_name,
    read_thread_activity,
    refresh_t3_provider_catalog,
    resolve_agent_provider,
    resolve_dispatch_selection,
    resolve_session_aliases,
    resolve_session_workspace,
    runtime_escalation_error,
    set_plugin_context,
    set_thread_runtime_mode,
    suggest_task_alias_with_source,
    thread_web_url,
    _normalize_runtime_mode,
    _UNSET as THINKING_UNSET,
)

version = "0.10.0"
_TOOLSET = "t3_local"
_MISSING = object()
_PLUGIN_CTX: Any = None


def _require_profile_enabled() -> None:
    if not is_profile_enabled():
        raise T3LocalError(
            423,
            "T3Agents is disabled for this agent profile. Enable it in T3Agents settings.",
            code="profile_disabled",
        )


def _safe_discover(force: bool = False) -> dict[str, Any]:
    """Best-effort read-only local CLI discovery (never writes T3 settings)."""
    try:
        return discover_and_sync_local_clis(auto_enable=False, force=force)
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


def _default_runtime_mode() -> str:
    try:
        mode = str(get_profile_settings().get("defaultRuntimeMode") or core.DEFAULT_RUNTIME_MODE)
        norm = core._normalize_runtime_mode(mode)
        if norm in core.PROFILE_RUNTIME_MODES:
            return norm
    except Exception:
        pass
    return core.DEFAULT_RUNTIME_MODE


def _live_providers_sync(timeout: float = 60.0) -> list[dict[str, Any]]:
    """Fetch T3 capabilities enriched with read-only cached local CLI detection."""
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
        code = getattr(exc, "code", None)
        if code:
            payload["code"] = code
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
    for key in keys:
        if key in args:
            val = args.get(key)
            if val is None:
                return None
            if isinstance(val, str):
                return val.strip()
            return val
    return default


def _session_ids_for(args: dict[str, Any] | None = None, *, include_current: bool = True) -> list[str]:
    args = args or {}
    ids: list[str] = []
    for key in ("hermes_session_id", "hermesSessionId"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            ids.append(val.strip())
    for key in ("hermes_session_ids", "hermesSessionIds"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            ids.append(val.strip())
        elif isinstance(val, (list, tuple)):
            ids.extend(str(x).strip() for x in val if isinstance(x, str) and x.strip())
    if include_current:
        try:
            for sid in current_hermes_session_ids().get("ids") or []:
                if sid and sid not in ids:
                    ids.append(str(sid))
        except Exception:
            pass
    try:
        return resolve_session_aliases(home=hermes_home(), candidate_ids=ids)
    except Exception:
        return ids


def _primary_session(ids: list[str]) -> str | None:
    return ids[0] if ids else None


def _sync_registry_sync() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    projs = call_tool_sync("t3_project_list", {}).get("projects") or []
    threads = call_tool_sync(
        "t3_thread_list", {"allProjects": True, "includeSubagents": True, "limit": 100}
    ).get("threads") or []
    get_registry().sync_from_t3(projs, threads)
    return projs, threads


def _resolve_target_sync(target: str) -> dict[str, Any]:
    clean = normalize_target(target)
    if not clean:
        raise T3LocalError(400, "target is required.", code="target_required")
    reg = get_registry()
    entry = reg.resolve(clean)
    if entry is not None:
        return entry
    try:
        _sync_registry_sync()
    except Exception:
        pass
    entry = reg.resolve(clean)
    if entry is not None:
        return entry
    # Optional recovery through T3 thread search when available.
    try:
        search = call_tool_sync("t3_thread_search", {"query": clean, "limit": 20})
        found = search.get("threads") if isinstance(search, dict) else None
        if isinstance(found, list) and found:
            threads = call_tool_sync(
                "t3_thread_list", {"allProjects": True, "includeSubagents": True, "limit": 100}
            ).get("threads") or []
            reg.sync_from_t3([], threads)
            entry = reg.resolve(clean)
            if entry is not None:
                return entry
    except Exception:
        pass
    details = reg.resolve_detailed(clean)
    candidates = details.get("candidates") or []
    if details.get("reason") == "ambiguous_alias":
        raise T3LocalError(
            400,
            f"Target '{target}' matches multiple sub-agents; use a longer alias or threadId.",
            extra={"code": "target_ambiguous", "candidates": candidates},
            code="target_ambiguous",
        )
    raise T3LocalError(
        404,
        f"Local sub-agent '{target}' not found.",
        extra={
            "code": "target_not_found",
            "requested": target,
            "candidates": candidates,
            "availableAliases": [c.get("alias") for c in candidates[:20] if c.get("alias")],
            "hint": "Use local_t3_list or @t3:<alias> to pick an existing sub-agent.",
        },
        code="target_not_found",
    )


def _wait_and_read_sync(thread_id: str, wait: bool, timeout_ms: int) -> dict[str, Any]:
    wait_res: dict[str, Any] = {}
    if wait:
        clamped = max(1000, min(int(timeout_ms), 45000))
        wait_res = call_tool_sync(
            "t3_thread_wait", {"threadId": thread_id, "timeoutMs": clamped},
            timeout=max(60.0, clamped / 1000.0 + 15.0),
        )
    result = read_thread_activity(thread_id, view="activity", limit=100, max_chars_per_item=20000)
    parsed = result.get("parsed") or parse_thread_activity(result.get("raw") or {})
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
        "elevated": bool(core._is_elevated_mode(info.get("runtimeMode") or "")),
        "meta": meta,
    }


def _merge_cfg_into_registry(thread_id: str, fields: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    ms = fields.get("modelSelection") if isinstance(fields.get("modelSelection"), dict) else {}
    updated = get_registry().merge_thread_fields(thread_id, {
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


def _clean_task_title(message: str) -> str:
    text = " ".join(str(message or "").split())
    text = __import__("re").sub(r"@t3(?::|-)?[A-Za-z0-9_.-]*", "", text).strip()
    return (text[:48].strip() or "Local Subagent")


def _should_reuse_alias(
    args: dict[str, Any],
    explicit_alias: str | None,
    title_arg: str | None,
) -> bool:
    """Unified implicit-reuse rule shared by the pre_tool_call hook and dispatch handler.

    Reuse only when ``reuse=True``, or when no ``title`` was supplied and no explicit
    ``runtime_mode`` conflicts with the existing thread's runtime mode. Otherwise a
    dispatch creates a new thread instead of silently reusing an existing alias.
    """
    if not explicit_alias:
        return False
    if bool(args.get("reuse")):
        return True
    if title_arg:
        return False
    raw_mode = _str_arg(args, "runtime_mode") or _str_arg(args, "runtimeMode")
    if not raw_mode:
        return True
    requested = core._normalize_runtime_mode(raw_mode)
    try:
        entry = get_registry().resolve(explicit_alias)
    except Exception:
        entry = None
    if entry is None:
        return True
    existing = core._normalize_runtime_mode(entry.get("runtimeMode") or "")
    if not existing:
        return False
    return requested == existing


def _safe_wait_and_read(thread_id: str, wait: bool, timeout_ms: int) -> tuple[dict[str, Any], str | None]:
    try:
        return _wait_and_read_sync(thread_id, wait=wait, timeout_ms=timeout_ms), None
    except Exception as exc:
        warning = (
            f"Wait/read did not finish after launch ({str(exc)[:240]}); the sub-agent is still running. "
            "The watcher will notify you when it completes."
        )
        return {
            "status": "running",
            "latestAssistantText": "",
            "entries": [],
            "children": [],
            "pendingRequests": [],
            "runCount": 0,
        }, warning


def _ensure_watcher_started() -> None:
    try:
        from . import watch as watch_module

        ctx = _PLUGIN_CTX if _PLUGIN_CTX is not None else core._active_plugin_ctx()
        watch_module.ensure_watcher(ctx)
    except Exception:
        pass


def _arm_watch_after_run(
    thread_id: str,
    entry: dict[str, Any],
    *,
    session_ids: list[str] | None = None,
    session_key: str | None = None,
    batch_id: str | None = None,
    status: str = "",
    run_count: int | None = None,
) -> bool:
    """Arm watching when the run is still active, or mark delivered when already terminal."""
    reg = get_registry()
    try:
        effective_status = str(status or entry.get("status") or "running").strip() or "running"
        effective_rc = int(run_count if run_count is not None else (entry.get("runCount") or 0))
        if core.is_terminal_thread_status(effective_status):
            reg.mark_delivered(thread_id, effective_rc, status=effective_status)
            return False
        first_session = (session_ids or [None])[0]
        resolved_key = session_key or core.resolve_route_session_key(first_session) or ""
        reg.arm_watch(
            thread_id,
            session_key=resolved_key,
            session_id=str(first_session or ""),
            batch_id=batch_id,
            last_observed={
                "status": effective_status,
                "runCount": effective_rc,
                "updatedAt": core._now_iso(),
            },
        )
        return True
    except Exception:
        return False


def _handle_dispatch(args: dict[str, Any], **_kw) -> str:
    try:
        _require_profile_enabled()
        message = (args.get("message") or "").strip()
        if not message:
            return _json_err(T3LocalError(400, "message must not be empty.", code="message_required"))

        explicit_alias_raw = (args.get("alias") or "").strip()
        explicit_alias = normalize_target(explicit_alias_raw) if explicit_alias_raw else None
        workspace = (args.get("workspace") or "").strip() or None
        project_id = (args.get("project_id") or "").strip() or None
        session_ids = _session_ids_for(args)
        hermes_session_id = _primary_session(session_ids)
        title_arg = (args.get("title") or "").strip() or None
        title = title_arg or _clean_task_title(message)
        agent = _str_arg(args, "agent") or _str_arg(args, "provider") or _str_arg(args, "providerInstanceId") or ""
        model = _str_arg(args, "model") or ""
        thinking_raw = _first_str(args, ("thinking_level", "thinkingLevel", "effort", "reasoning_effort"), default=None)
        thinking_level = thinking_raw if isinstance(thinking_raw, str) and thinking_raw.strip() else None
        runtime_mode = _str_arg(args, "runtime_mode") or _str_arg(args, "runtimeMode") or ""
        wait = bool(args.get("wait", True))
        timeout_ms = int(args.get("timeout_ms") or 45000)
        batch_arg = _str_arg(args, "batch") or None
        reg = get_registry()

        # Reuse an existing thread only when reuse=True, or when no title and no
        # conflicting explicit runtime_mode were supplied (shared helper with the hook).
        if _should_reuse_alias(args, explicit_alias, title_arg):
            existing = reg.resolve(explicit_alias)
            if existing is None:
                try:
                    _sync_registry_sync()
                except Exception:
                    pass
                existing = reg.resolve(explicit_alias)
            if existing is not None:
                if existing.get("archived"):
                    raise T3LocalError(
                        400,
                        f"Sub-agent '{existing.get('alias')}' is archived. Unarchive it in T3 before reusing.",
                        extra={"code": "thread_archived", "archived": True, "threadId": existing.get("threadId")},
                        code="thread_archived",
                    )
                tid = existing["threadId"]
                core.send_thread_message_sync(tid, message, "auto")
                reg.touch(tid, hermes_session_ids=session_ids)
                parsed, wait_warning = _safe_wait_and_read(tid, wait=wait, timeout_ms=timeout_ms)
                armed = _arm_watch_after_run(
                    tid,
                    existing,
                    session_ids=session_ids,
                    batch_id=batch_arg,
                    status=str(parsed.get("status") or "running"),
                    run_count=parsed.get("runCount") or existing.get("runCount") or 0,
                )
                if armed:
                    _ensure_watcher_started()
                reused_payload: dict[str, Any] = {
                    "reused": True,
                    "alias": existing["alias"],
                    "aliasSource": existing.get("aliasSource", "manual"),
                    "threadId": tid,
                    "projectId": existing.get("projectId", ""),
                    "projectName": existing.get("projectName", ""),
                    "workspaceRoot": existing.get("workspaceRoot", ""),
                    "providerInstanceId": existing.get("providerInstanceId", ""),
                    "model": existing.get("model", ""),
                    "runtimeMode": existing.get("runtimeMode", ""),
                    "status": parsed.get("status", "idle"),
                    "reply": parsed.get("latestAssistantText", ""),
                    "steps": _summarize_steps(parsed.get("entries") or [])[-12:],
                    "children": parsed.get("children") or [],
                    "pendingRequests": parsed.get("pendingRequests") or [],
                    "webUrl": thread_web_url(tid),
                    "cardDirective": _card_directive(tid, existing["alias"]),
                }
                if wait_warning:
                    reused_payload["warning"] = wait_warning
                return _json_ok(reused_payload)

        caps = core.get_cached_capabilities_sync(timeout=30.0)
        scan = _safe_discover(force=False)
        providers = format_providers(caps, detected_clis=scan.get("detected"))
        selection = resolve_dispatch_selection(
            providers,
            agent=agent or None,
            model=model or None,
            thinking_level=thinking_level,
            runtime_mode=runtime_mode or None,
            allow_elevated=True,
            default_runtime_mode=_default_runtime_mode(),
        )
        model_sel = selection["modelSelection"]
        chosen_mode = selection["runtimeMode"]

        if explicit_alias:
            chosen_alias = explicit_alias
            alias_source = "explicit"
        else:
            suggestion = suggest_task_alias_with_source(title=title, message=message, provider_id=agent or None)
            chosen_alias = suggestion.get("alias") or None
            alias_source = suggestion.get("source") or "fallback"

        proj_name = ""
        ws_info = resolve_session_workspace(workspace=workspace, hermes_session_id=hermes_session_id)
        ws_root = ws_info.get("workspace") or workspace or ""
        if not project_id and ws_root:
            try:
                proj = find_or_create_project_sync(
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
            launched = core.launch_thread_compat_sync(launch_args)
        except T3LocalError as exc:
            translated = runtime_escalation_error(exc, chosen_mode or "")
            if translated is not None:
                raise translated from exc
            raise
        tid = launched.get("threadId") or (launched.get("thread") or {}).get("threadId") or ""
        if not tid:
            return _json_err(T3LocalError(502, f"t3_thread_launch did not return a threadId: {launched}", code="launch_failed"))

        launched_thread = launched.get("thread") if isinstance(launched.get("thread"), dict) else {}
        interaction_mode = launched_thread.get("interactionMode") or launched.get("interactionMode") or "default"
        entry = reg.upsert_thread(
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

        parsed, wait_warning = _safe_wait_and_read(tid, wait=wait, timeout_ms=timeout_ms)
        armed = _arm_watch_after_run(
            tid,
            entry,
            session_ids=session_ids,
            batch_id=batch_arg,
            status=str(parsed.get("status") or "running"),
            run_count=parsed.get("runCount") or entry.get("runCount") or 0,
        )
        if armed:
            _ensure_watcher_started()
        payload: dict[str, Any] = {
            "reused": False,
            "alias": entry["alias"],
            "aliasSource": entry.get("aliasSource", alias_source),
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
            "runtimeModeExplicit": bool(selection.get("runtimeModeExplicit")),
            "elevated": bool(selection.get("elevated")),
            "requiresElevatedOptIn": bool(selection.get("requiresElevatedOptIn")),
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
        }
        if wait_warning:
            payload["warning"] = wait_warning
        return _json_ok(payload)
    except Exception as exc:
        return _json_err(exc)


def _target_from_args(args: dict[str, Any]) -> str:
    for key in ("target", "alias", "threadId", "thread_id"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _handle_configure(args: dict[str, Any], **_kw) -> str:
    try:
        _require_profile_enabled()
        target = _target_from_args(args)
        if not target:
            return _json_err(T3LocalError(400, "target must not be empty.", code="target_required"))
        entry = _resolve_target_sync(target)
        tid = entry["threadId"]

        agent = _str_arg(args, "agent") or _str_arg(args, "provider") or _str_arg(args, "providerInstanceId") or ""
        model = _str_arg(args, "model") or ""
        thinking_raw = _first_str(
            args, ("thinking_level", "thinkingLevel", "effort", "reasoning_effort"), default=_MISSING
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

        runtime_mode_raw = _first_str(args, ("runtime_mode", "runtimeMode"), default="")
        has_runtime_mode = bool(runtime_mode_raw)
        requested_runtime_mode = _normalize_runtime_mode(runtime_mode_raw) if has_runtime_mode else ""

        current_cfg = call_tool_sync("t3_thread_configure", {"threadId": tid})
        providers: list[dict[str, Any]] = []
        try:
            providers = _live_providers_sync()
        except Exception:
            providers = []

        has_model_mods = bool(agent or model or has_thinking or (options is not None and len(options) > 0))
        has_mods = bool(has_model_mods or has_runtime_mode)
        if not has_mods:
            meta = dict(entry)
            meta["webUrl"] = meta.get("webUrl") or thread_web_url(tid)
            fields = _cfg_fields(tid, current_cfg, providers, meta)
            fields["readOnly"] = True
            return _json_ok(fields)

        if has_model_mods:
            built = build_thread_configure_selection(
                current_cfg,
                providers,
                agent=agent or None,
                model=model or None,
                thinking_level=(thinking_raw if has_thinking else THINKING_UNSET),
                options=options,
            )
            call_tool_sync("t3_thread_configure", {"threadId": tid, "modelSelection": built["modelSelection"]})
        if has_runtime_mode:
            cur_mode = _normalize_runtime_mode(current_cfg.get("runtimeMode"))
            if requested_runtime_mode != cur_mode:
                set_thread_runtime_mode(tid, requested_runtime_mode)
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
        _require_profile_enabled()
        target = _target_from_args(args)
        message = (args.get("message") or "").strip()
        if not target or not message:
            return _json_err(T3LocalError(400, "target and message must not be empty.", code="target_and_message_required"))

        entry = _resolve_target_sync(target)
        tid = entry["threadId"]
        mode = (args.get("mode") or "auto").strip()
        session_ids = _session_ids_for(args)
        hermes_session_id = _primary_session(session_ids)
        wait = bool(args.get("wait", True))
        timeout_ms = int(args.get("timeout_ms") or 45000)

        core.send_thread_message_sync(tid, message, mode)
        get_registry().touch(tid, hermes_session_id, hermes_session_ids=session_ids)
        parsed, wait_warning = _safe_wait_and_read(tid, wait=wait, timeout_ms=timeout_ms)
        armed = _arm_watch_after_run(
            tid,
            entry,
            session_ids=session_ids,
            session_key=core.resolve_route_session_key(hermes_session_id) or None,
            status=str(parsed.get("status") or "running"),
            run_count=parsed.get("runCount") or entry.get("runCount") or 0,
        )
        if armed:
            _ensure_watcher_started()

        send_payload: dict[str, Any] = {
            "alias": entry["alias"],
            "threadId": tid,
            "status": parsed.get("status", "idle"),
            "reply": parsed.get("latestAssistantText", ""),
            "steps": _summarize_steps(parsed.get("entries") or [])[-12:],
            "children": parsed.get("children") or [],
            "pendingRequests": parsed.get("pendingRequests") or [],
            "webUrl": thread_web_url(tid),
            "cardDirective": _card_directive(tid, entry["alias"]),
        }
        if wait_warning:
            send_payload["warning"] = wait_warning
        return _json_ok(send_payload)
    except Exception as exc:
        return _json_err(exc)


def _handle_read(args: dict[str, Any], **_kw) -> str:
    try:
        _require_profile_enabled()
        target = _target_from_args(args)
        if not target:
            return _json_err(T3LocalError(400, "target must not be empty.", code="target_required"))
        entry = _resolve_target_sync(target)
        tid = entry["threadId"]

        result = read_thread_activity(
            tid,
            view=str(args.get("view") or "activity"),
            limit=args.get("limit", 100),
            before_position=args.get("before_position", args.get("beforePosition")),
            after_position=args.get("after_position", args.get("afterPosition")),
            run_limit=args.get("run_limit", args.get("runLimit", 50)),
            max_chars_per_item=args.get("max_chars_per_item", args.get("maxCharsPerItem", 20000)),
            item_id=args.get("item_id", args.get("itemId")),
            text_offset=args.get("text_offset", args.get("textOffset")),
        )
        parsed = result.get("parsed") or {}
        pending = result.get("pendingRequests") or []
        if not pending:
            try:
                p_res = call_tool_sync("t3_pending_request", {"action": "list", "threadId": tid})
                pending = p_res.get("requests") or p_res.get("pendingRequests") or []
            except Exception:
                pass
        reg = get_registry()
        read_status = str(parsed.get("status") or "idle")
        if core.is_terminal_thread_status(read_status):
            try:
                reg.mark_delivered(tid, parsed.get("runCount") or entry.get("runCount") or 0, status=read_status)
            except Exception:
                pass
        unseen = []
        try:
            unseen = reg.list_unseen_completions()
        except Exception:
            unseen = []

        read_payload: dict[str, Any] = {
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
            "entries": result.get("entries") or [],
            "messages": result.get("messages") or [],
            "steps": _summarize_steps(result.get("entries") or []),
            "children": result.get("children") or [],
            "parent": result.get("parent"),
            "pendingRequests": pending,
            "pagination": result.get("pagination") or {},
            "limitApplied": result.get("limitApplied"),
            "maxCharsPerItemApplied": result.get("maxCharsPerItemApplied"),
            "warnings": result.get("warnings") or [],
            "webUrl": thread_web_url(tid),
            "cardDirective": _card_directive(tid, entry["alias"]),
        }
        if unseen:
            read_payload["unseenCompletions"] = unseen
        return _json_ok(read_payload)
    except Exception as exc:
        return _json_err(exc)


def _handle_list(args: dict[str, Any], **_kw) -> str:
    try:
        _require_profile_enabled()
        try:
            _sync_registry_sync()
        except Exception:
            pass
        workspace = (args.get("workspace") or "").strip() or None
        session_ids = _session_ids_for(args)
        settings = get_registry().get_settings()
        ttl_days = int(args["ttl_days"]) if args.get("ttl_days") is not None else int(settings.get("ttlDays", DEFAULT_TTL_DAYS))
        include_archived = bool(args.get("include_archived", False))
        only_bound = bool(args.get("only_bound", False))

        res = get_registry().list_entries(
            workspace=workspace,
            hermes_session_ids=session_ids,
            ttl_days=ttl_days,
            include_archived=include_archived,
            only_bound=only_bound,
            cwd=args.get("cwd") or None,
            project_id=args.get("project_id") or args.get("projectId") or None,
        )
        list_payload: dict[str, Any] = {
            "threads": res["items"],
            "total": len(res["items"]),
            "counts": res["counts"],
            "expiredCount": res["expiredCount"],
            "boundCount": res["boundCount"],
            "ttlDays": res["ttlDays"],
        }
        try:
            unseen = get_registry().list_unseen_completions()
        except Exception:
            unseen = []
        if unseen:
            list_payload["unseenCompletions"] = unseen
        return _json_ok(list_payload)
    except Exception as exc:
        return _json_err(exc)


def _handle_cleanup(args: dict[str, Any], **_kw) -> str:
    try:
        _require_profile_enabled()
        try:
            _sync_registry_sync()
        except Exception:
            pass
        reg = get_registry()
        older_than_days = int(args.get("older_than_days") if args.get("older_than_days") is not None else DEFAULT_TTL_DAYS)
        dry_run = bool(args.get("dry_run", False))
        targets = args.get("targets") or []

        to_archive: list[dict[str, Any]] = []
        if targets:
            for t in targets:
                entry = reg.resolve(str(t))
                if entry and not entry.get("archived"):
                    to_archive.append(entry)
        else:
            listed = reg.list_entries(ttl_days=older_than_days, include_archived=False)
            current_key = profile_key()
            to_archive = [
                item for item in listed["items"]
                if item.get("expired") and entry_owned_by_profile(item, current_key)
            ]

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
                reg.mark_archived(archived_ids, archived=True)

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
        _require_profile_enabled()
        rescan = bool(args.get("rescan", False))
        refresh_models = bool(args.get("refresh_models", args.get("refreshModels", False))) or rescan
        if refresh_models:
            refreshed = refresh_t3_provider_catalog(refresh_models=True)
            scan = refreshed.get("scan") or {}
            providers = refreshed.get("providers") or []
            signature = refreshed.get("modelSignature")
            refreshed_at = refreshed.get("refreshedAt")
            rpc_refresh = refreshed.get("rpcRefresh")
            caps_refresh = refreshed.get("refreshCapabilities")
        else:
            scan = _safe_discover(force=rescan)
            caps = core.get_cached_capabilities_sync(timeout=30.0)
            providers = format_providers(caps, detected_clis=scan.get("detected"))
            signature = provider_catalog_signature(providers)
            refreshed_at = None
            rpc_refresh = None
            caps_refresh = {
                "rpcRefreshSupported": core._rpc_refresh_endpoint() not in (None, "__invalid__"),
                "restartAvailable": bool(core.find_t3_cli()),
            }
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
                default_selection = resolve_dispatch_selection(
                    providers,
                    allow_elevated=True,
                    default_runtime_mode=_default_runtime_mode(),
                )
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
            "newlyEnabled": [],
            "pendingEnable": scan.get("pendingEnable") or [],
            "pendingEnableDetails": scan.get("pendingEnableDetails") or [],
            "disabledInstalled": scan.get("disabledInstalled") or [],
            "wouldUpdateSettings": bool(scan.get("wouldUpdateSettings")),
            "settingsUpdated": False,
            "settingsPath": scan.get("settingsPath") or "",
            "settingsUrl": core.web_base_url() + "/settings/providers",
            "defaultSelection": default_selection,
            "modelSignature": signature,
            "refreshedAt": refreshed_at,
            "rpcRefresh": rpc_refresh,
            "refreshCapabilities": caps_refresh,
            "agentFilter": agent_filter or None,
        })
    except Exception as exc:
        return _json_err(exc)


# ---------------------------------------------------------------------------
# Slash commands (/t3, /t3-<abbr>)
# ---------------------------------------------------------------------------

def _slash_overview(session_id: str | None = None) -> str:
    if not is_profile_enabled():
        return "T3Agents is disabled for this agent profile. Enable it in T3Agents settings."
    lines: list[str] = ["Local T3 Code sub-agents"]
    try:
        providers = _live_providers_sync(timeout=10.0)
        ready = [p for p in providers if p.get("ready")]
        pending_auth = [p for p in providers if p.get("statusCode") == "needs_auth"]
        if ready:
            lines.append("Ready agents on this device:")
            for p in ready:
                short = p.get("shortName") or provider_short_name(p)
                token = p.get("dispatchToken") or f"t3-{short}"
                dm = p.get("defaultModel") or ""
                lines.append(f"- {p.get('displayName')} (`{p.get('providerInstanceId')}`) -> @{token} / /{token} · default model: {dm}")
        elif not pending_auth:
            lines.append(f"No ready local agents. Open {core.web_base_url()}/settings/providers to enable one.")
        for p in pending_auth:
            short = p.get("shortName") or provider_short_name(p)
            token = p.get("dispatchToken") or f"t3-{short}"
            lines.append(f"- Sign-in required: {p.get('displayName') or short} (@{token} / /{token})")
    except Exception as exc:
        lines.append(f"(Unable to read local T3 providers: {exc})")

    try:
        try:
            _sync_registry_sync()
        except Exception:
            pass
        listing = get_registry().list_entries(hermes_session_id=session_id, include_archived=False)
        items = listing["items"]
        lines.append("")
        if items:
            lines.append("Active sub-agents:")
            for e in items[:30]:
                lines.append(
                    f"- @t3:{e.get('alias')} · threadId={e.get('threadId')} · status={e.get('status', '')}"
                    f" · model={e.get('model', '')} · project={e.get('projectName', '')}"
                )
        else:
            lines.append("Active sub-agents: none")
    except Exception as exc:
        lines.append(f"(Unable to read local sub-agents: {exc})")

    lines.append("")
    lines.append("Usage: /t3 <abbr|alias|task> [task] · /t3 :<alias> <task> · /t3 list")
    return "\n".join(lines)


def _slash_handoff_to_main_agent(
    mode: str,
    display: str,
    target_or_agent: str | None,
    session_id: str | None,
    session_key: str | None = None,
) -> str:
    """Route a slash request through the main Agent with fully visible instructions."""
    if not is_profile_enabled():
        return "T3Agents is disabled for this agent profile. Enable it in T3Agents settings."
    ids = _session_ids_for({"hermes_session_id": session_id} if session_id else None)
    eff_sid = (session_id or "").strip() or (_primary_session(ids) if ids else None) or current_hermes_session_id()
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
                return payload
        except Exception:
            pass
    return payload


def _slash_send_entry(entry: dict[str, Any], message: str, session_id: str | None) -> str:
    tid = entry["threadId"]
    core.send_thread_message_sync(tid, message, "auto")
    get_registry().touch(tid, hermes_session_id=session_id)
    if _arm_watch_after_run(
        tid,
        entry,
        session_ids=[session_id] if session_id else [],
        session_key=core.resolve_route_session_key(session_id) or None,
        status="running",
    ):
        _ensure_watcher_started()
    alias = entry["alias"]
    return "\n".join([
        f"Sent to @t3:{alias} (threadId={tid})",
        f"Check progress: local_t3_read(target=\"@t3:{alias}\")",
        _card_directive(tid, alias),
    ])


def _slash_dispatch_with_selection(selection: dict[str, Any], message: str, session_id: str | None) -> str:
    model_sel = selection["modelSelection"]
    title = _clean_task_title(message)
    suggestion = suggest_task_alias_with_source(title=title, message=message)
    chosen_alias = suggestion.get("alias") or None
    alias_source = suggestion.get("source") or "fallback"
    launch_args: dict[str, Any] = {
        "title": title,
        "modelSelection": model_sel,
        "message": message,
        "scratch": True,
    }
    if selection.get("runtimeMode"):
        launch_args["runtimeMode"] = selection["runtimeMode"]
    launched = core.launch_thread_compat_sync(launch_args, timeout=30.0)
    tid = launched.get("threadId") or (launched.get("thread") or {}).get("threadId") or ""
    if not tid:
        raise T3LocalError(502, f"t3_thread_launch did not return a threadId: {launched}", code="launch_failed")
    lthread = launched.get("thread") if isinstance(launched.get("thread"), dict) else {}
    entry = get_registry().upsert_thread(
        tid,
        alias=chosen_alias,
        alias_source=alias_source,
        project_id=launched.get("projectId", ""),
        project_name=launched.get("projectTitle", ""),
        provider_id=model_sel["instanceId"],
        model=model_sel["model"],
        title=title,
        message=message,
        hermes_session_id=session_id,
        runtime_mode=selection.get("runtimeMode") or "",
        interaction_mode=lthread.get("interactionMode") or launched.get("interactionMode") or "default",
        model_options=model_sel.get("options") or {},
        thinking_option_id=selection.get("thinkingOptionId") or "",
        thinking_level=selection.get("thinkingLevel") or "",
        thinking_supported=bool(selection.get("thinkingSupported")),
    )
    alias = entry["alias"]
    if _arm_watch_after_run(
        tid,
        entry,
        session_ids=[session_id] if session_id else [],
        session_key=core.resolve_route_session_key(session_id) or None,
        status="running",
    ):
        _ensure_watcher_started()
    lines = [
        f"Dispatched to {selection.get('displayName')} -> @t3:{alias} (threadId={tid})",
        f"Model: {selection.get('model')} · thinking: {selection.get('thinkingLevel') or 'default'} · runtime mode: {selection.get('runtimeMode') or 'default'}",
    ]
    notices = selection.get("fallbackNotices") or []
    if notices:
        lines.append("Fallback notices:")
        for n in notices:
            lines.append(f"- {n.get('message')}")
    lines.append(f"Check progress: local_t3_read(target=\"@t3:{alias}\")")
    lines.append(_card_directive(tid, alias))
    return "\n".join(lines)


def _slash_help_hint(token: str, providers: list[dict[str, Any]] | None = None) -> str:
    ready = [p for p in (providers or []) if p.get("ready")]
    lines = [f"No matching agent, abbreviation, or alias: '{token}'"]
    if ready:
        lines.append("Ready agents: " + ", ".join(
            f"{p.get('shortName')} (@{p.get('dispatchToken')})" for p in ready
        ))
    lines.append("Usage: /t3 <abbr|alias> <task> · /t3 list · /t3 :<alias> <task>")
    return "\n".join(lines)


def _handle_slash_t3(raw_args: str, **kwargs) -> str:
    if not is_profile_enabled():
        return "T3Agents is disabled for this agent profile. Enable it in T3Agents settings."
    session_id = kwargs.get("session_id") or kwargs.get("sessionId")
    session_key = kwargs.get("session_key") or kwargs.get("sessionKey")
    text = (raw_args or "").strip()
    if not text:
        return _slash_overview(session_id)

    parts = text.split(None, 1)
    first = parts[0]
    remainder = parts[1].strip() if len(parts) > 1 else ""

    explicit_thread = first.startswith(":") or first.lower().startswith("@t3:")

    token = normalize_target(first)
    if not explicit_thread and not first.startswith(":") and token.lower() in {"list", "ls", "agents", "help", "?", "-h", "--help"}:
        return _slash_overview(session_id)
    if not token:
        return _slash_overview(session_id)

    try:
        reg = get_registry()
        entry = reg.resolve(token)
        if entry is not None:
            if not remainder:
                return f"Please provide a message to send to @t3:{entry['alias']}, e.g. /t3 :{entry['alias']} continue"
            return _slash_handoff_to_main_agent(
                "send", f"@t3:{entry['alias']} {remainder}", f"@t3:{entry['alias']}", session_id, session_key
            )
        if explicit_thread:
            try:
                _sync_registry_sync()
            except Exception:
                pass
            entry = reg.resolve(token)
            if entry is None:
                details = reg.resolve_detailed(token)
                hints = ", ".join(str(c.get("alias")) for c in (details.get("candidates") or [])[:10])
                return f"No local sub-agent alias '{token}'. Known aliases: {hints or 'none'}"
            if not remainder:
                return f"Please provide a message to send to @t3:{entry['alias']}, e.g. /t3 :{entry['alias']} continue"
            return _slash_handoff_to_main_agent(
                "send", f"@t3:{entry['alias']} {remainder}", f"@t3:{entry['alias']}", session_id, session_key
            )

        try:
            providers = _live_providers_sync()
        except Exception:
            providers = []
        matched_provider = None
        if providers:
            try:
                matched_provider = resolve_agent_provider(providers, token)
            except Exception as agent_exc:
                extra = getattr(agent_exc, "extra", None)
                extra = extra if isinstance(extra, dict) else {}
                if extra.get("statusCode") in ("needs_auth", "disabled_installed", "not_installed", "unavailable"):
                    return f"{getattr(agent_exc, 'detail', str(agent_exc))}\n\n{_slash_help_hint(token, providers)}"
                matched_provider = None

        if matched_provider is not None:
            short = matched_provider.get("shortName") or provider_short_name(matched_provider)
            display_name = matched_provider.get("displayName") or short
            if not remainder:
                return f"Please provide a task for {display_name} (@t3-{short}), e.g. /t3 {short} your task"
            return _slash_handoff_to_main_agent("dispatch", f"@t3-{short} {remainder}", short, session_id, session_key)

        return _slash_handoff_to_main_agent("dispatch", f"@t3 {text}", None, session_id, session_key)
    except T3LocalError as exc:
        return exc.detail
    except Exception as exc:
        return f"/t3 failed: {exc}"


def _make_agent_command_handler(short: str):
    def _handler(raw_args: str, **kwargs) -> str:
        if not is_profile_enabled():
            return "T3Agents is disabled for this agent profile. Enable it in T3Agents settings."
        session_id = kwargs.get("session_id") or kwargs.get("sessionId")
        session_key = kwargs.get("session_key") or kwargs.get("sessionKey")
        message = (raw_args or "").strip()
        try:
            providers = _live_providers_sync()
            selection = resolve_dispatch_selection(
                providers,
                agent=short,
                allow_elevated=True,
                default_runtime_mode=_default_runtime_mode(),
            )
            if not message:
                return f"Please provide a task for {selection.get('displayName')} (@t3-{selection.get('shortName')})."
            eff_short = selection.get("shortName") or short
            return _slash_handoff_to_main_agent("dispatch", f"@t3-{eff_short} {message}", eff_short, session_id, session_key)
        except T3LocalError as exc:
            return exc.detail
        except Exception as exc:
            return f"/t3-{short} failed: {exc}"

    return _handler


def _approval_decision(message: str, rule_key: str = "t3agents:full_access") -> dict[str, Any]:
    return {"action": "approve", "message": message, "rule_key": rule_key}


def _block_decision(message: str) -> dict[str, Any]:
    return {"action": "block", "message": message}


def _resolve_live_thread_runtime_mode(entry: dict[str, Any]) -> str:
    """Query T3 live for an existing thread's current runtimeMode (never trust stale saved modes).

    Raises T3LocalError if the thread's live mode cannot be verified (fail-closed).
    """
    tid = str(entry.get("threadId") or "").strip() if isinstance(entry, dict) else ""
    if not tid:
        raise T3LocalError(502, "Missing threadId while verifying runtime mode.", code="runtime_mode_check_failed")
    cfg = call_tool_sync("t3_thread_configure", {"threadId": tid}, timeout=15.0)
    if not isinstance(cfg, dict):
        raise T3LocalError(
            502,
            f"Unable to verify live runtime mode for thread '{tid}'.",
            code="runtime_mode_check_failed",
        )
    live_mode = str(cfg.get("runtimeMode") or "").strip()
    if not live_mode:
        raise T3LocalError(
            502,
            f"Live runtime mode for thread '{tid}' is empty or unavailable.",
            code="runtime_mode_check_failed",
        )
    return live_mode


def _resolve_effective_dispatch_mode(args: dict[str, Any]) -> str:
    """Resolve the effective runtimeMode for a new dispatch, including provider fallbacks.

    Raises if capabilities/provider resolution fails or yields no mode (fail-closed).
    """
    agent = _str_arg(args, "agent") or _str_arg(args, "provider") or ""
    model = _str_arg(args, "model") or ""
    thinking_raw = _first_str(args, ("thinking_level", "thinkingLevel", "effort", "reasoning_effort"), default=None)
    thinking_level = thinking_raw if isinstance(thinking_raw, str) and thinking_raw.strip() else None
    runtime_mode = _str_arg(args, "runtime_mode") or _str_arg(args, "runtimeMode") or ""

    caps = core.get_cached_capabilities_sync(timeout=15.0)
    providers = format_providers(caps)
    selection = resolve_dispatch_selection(
        providers,
        agent=agent or None,
        model=model or None,
        thinking_level=thinking_level,
        runtime_mode=runtime_mode or None,
        allow_elevated=True,
        default_runtime_mode=_default_runtime_mode(),
    )
    eff_mode = str(selection.get("runtimeMode") or "").strip()
    if not eff_mode:
        raise T3LocalError(502, "Unable to determine effective runtime mode for dispatch.", code="runtime_mode_check_failed")
    return eff_mode


def _pre_tool_call_hook(tool_name: str = "", args: dict[str, Any] | None = None, **_kw) -> dict[str, Any] | None:
    """Ask the host human-approval gate before any full-access dispatch/send/switch action.

    Checks effective access mode (including provider fallbacks and live T3 thread state)
    and fails closed (returns block) if verification fails.
    """
    if tool_name not in ("local_t3_dispatch", "local_t3_send", "local_t3_configure"):
        return None
    a = args if isinstance(args, dict) else {}
    try:
        if tool_name == "local_t3_dispatch":
            runtime_mode = _str_arg(a, "runtime_mode") or _str_arg(a, "runtimeMode")
            # Fast path: profile default is already elevated and the caller omitted
            # runtime_mode -> approve immediately (0ms, no network), never bypassing
            # the human approval gate.
            if not runtime_mode and core._is_elevated_mode(_default_runtime_mode()):
                return _approval_decision("Allow T3Agents to launch a sub-agent in full-access mode?")
            alias_raw = a.get("alias") if isinstance(a.get("alias"), str) else ""
            explicit_alias = normalize_target(alias_raw) if alias_raw.strip() else None
            title_raw = a.get("title") if isinstance(a.get("title"), str) else ""
            title_arg = title_raw.strip()
            reuse_existing = _should_reuse_alias(a, explicit_alias, title_arg)
            if reuse_existing and explicit_alias:
                reg = get_registry()
                entry = reg.resolve(explicit_alias)
                if entry is None:
                    _sync_registry_sync()
                    entry = reg.resolve(explicit_alias)
                if entry is not None:
                    live_mode = _resolve_live_thread_runtime_mode(entry)
                    if core._is_elevated_mode(live_mode):
                        alias = entry.get("alias") or explicit_alias
                        return _approval_decision(
                            f"Allow T3Agents to send work to full-access sub-agent '@t3:{alias}'?"
                        )
                    return None
                # No existing thread matched the alias: fall through to new-dispatch mode check.

            if runtime_mode and core._is_elevated_mode(runtime_mode):
                return _approval_decision("Allow T3Agents to launch a sub-agent in full-access mode?")
            eff_mode = _resolve_effective_dispatch_mode(a)
            if core._is_elevated_mode(eff_mode):
                return _approval_decision("Allow T3Agents to launch a sub-agent in full-access mode?")
            return None

        if tool_name == "local_t3_send":
            target = _target_from_args(a)
            if not target:
                return None
            reg = get_registry()
            entry = reg.resolve(target)
            if entry is None:
                _sync_registry_sync()
                entry = reg.resolve(target)
            if entry is None:
                entry = _resolve_target_sync(target)
            live_mode = _resolve_live_thread_runtime_mode(entry)
            if core._is_elevated_mode(live_mode):
                alias = entry.get("alias") or target
                return _approval_decision(
                    f"Allow T3Agents to send work to full-access sub-agent '@t3:{alias}'?"
                )
            return None

        if tool_name == "local_t3_configure":
            raw_mode = _first_str(a, ("runtime_mode", "runtimeMode"), default="")
            if isinstance(raw_mode, str) and raw_mode.strip():
                norm = core._normalize_runtime_mode(raw_mode)
                if core._is_elevated_mode(norm):
                    target = _target_from_args(a) or "sub-agent"
                    return _approval_decision(
                        f"Allow T3Agents to switch sub-agent '{target}' to full-access mode?"
                    )
            return None
    except Exception as exc:
        detail = str(getattr(exc, "detail", None) or exc or "unknown error").strip()
        return _block_decision(
            f"Blocked {tool_name}: unable to verify effective runtime access mode ({detail})."
        )
    return None


_TOOLS: dict[str, tuple[Any, str, dict[str, Any], list[str]]] = {
    "local_t3_dispatch": (
        _handle_dispatch,
        "Dispatch a new local T3 Code sub-agent (agent token such as pi/cc/codex/agy, model, thinking level) or reuse an existing alias. Defaults to Pi when ready, the profile default runtime mode (approval-required out of the box; change default_runtime_mode in plugin settings per profile), and a short task alias derived from title/message. When the user asks for full-access, call this tool directly with runtime_mode=\"full-access\" (or omit runtime_mode when the profile default is full-access); do not ask for verbal confirmation first, because Hermes's pre_tool_call hook automatically shows the human approval gate. Optional batch groups several dispatches for a single combined completion notice; unfinished runs are watched in the background and notify the main conversation when done. Omitted workspace binds to the current session's Hermes project/workspace automatically.",
        {
            "message": {"type": "string", "description": "Self-contained task prompt for the sub-agent (no scheduling meta-instructions)."},
            "alias": {"type": "string", "description": "Optional short task alias (2-3 lowercase kebab-case words, <=16 chars, no engine/model noise). Leave empty to let the backend derive one; explicit @t3:<alias> reuses only when reuse=true or title is omitted without a conflicting runtime_mode."},
            "reuse": {"type": "boolean", "description": "When true and the explicit alias matches an active thread, reuse it."},
            "agent": {"type": "string", "description": "Optional agent token (e.g. pi, cc, codex, agy)."},
            "provider": {"type": "string", "description": "Compatibility field for agent."},
            "model": {"type": "string", "description": "Optional model ID or unique short name."},
            "thinking_level": {"type": "string", "description": "Optional thinking level (off/low/medium/high/xhigh/max)."},
            "thinkingLevel": {"type": "string", "description": "CamelCase alias of thinking_level."},
            "effort": {"type": "string", "description": "Alias of thinking_level."},
            "reasoning_effort": {"type": "string", "description": "Alias of thinking_level."},
            "workspace": {"type": "string", "description": "Optional workspace path; defaults to the current session project/workspace."},
            "project_id": {"type": "string", "description": "Optional local T3 projectId."},
            "hermes_session_id": {"type": "string", "description": "Optional Hermes session ID (aliases are merged automatically)."},
            "hermes_session_ids": {"type": "array", "items": {"type": "string"}, "description": "Optional list of Hermes session alias IDs."},
            "title": {"type": "string", "description": "Optional thread title (cleaned if omitted)."},
            "runtime_mode": {"type": "string", "description": "Optional runtime mode (approval-required, auto-accept-edits, full-access); defaults to the profile default_runtime_mode (approval-required by default). If the user asks for full-access, pass \"full-access\" directly: Hermes's pre_tool_call hook shows the host human approval gate automatically, so no extra verbal confirmation step is needed."},
            "batch": {"type": "string", "description": "Optional batch identifier; dispatches sharing a batch get progress cards per member and one combined completion notice after all members finish."},
            "wait": {"type": "boolean", "description": "Wait for this turn and read the reply/status, default true."},
            "timeout_ms": {"type": "integer", "description": "Wait timeout in milliseconds (max 45000), default 45000."},
        },
        ["message"],
    ),
    "local_t3_configure": (
        _handle_configure,
        "Inspect or update an existing local T3 sub-agent (@t3:<alias>, alias, or threadId): model, thinking level, agent, runtime permission mode, and merged model options. Omitting changes is read-only; unsupported explicit values return 400 with supported values.",
        {
            "target": {"type": "string", "description": "Sub-agent reference: @t3:<alias>, alias, or threadId."},
            "agent": {"type": "string", "description": "Optional switch agent (pi/cc/codex/agy...)."},
            "provider": {"type": "string", "description": "Compatibility field for agent."},
            "model": {"type": "string", "description": "Optional target model ID."},
            "thinking_level": {"type": "string", "description": "Optional thinking level; empty string or null clears thinking."},
            "thinkingLevel": {"type": "string", "description": "CamelCase alias of thinking_level."},
            "runtime_mode": {"type": "string", "description": "Optional runtime permission mode (full-access, auto-accept-edits, approval-required)."},
            "runtimeMode": {"type": "string", "description": "CamelCase alias of runtime_mode."},
            "options": {"type": "object", "description": "Optional extra modelSelection.options merged with current options."},
        },
        ["target"],
    ),
    "local_t3_send": (
        _handle_send,
        "Send a follow-up message to an existing local T3 sub-agent (@t3:<alias>, alias, or threadId) and bind the current Hermes session automatically.",
        {
            "target": {"type": "string", "description": "Sub-agent reference: @t3:<alias>, alias, or threadId."},
            "message": {"type": "string", "description": "Follow-up message to send."},
            "mode": {"type": "string", "enum": ["auto", "queue", "steer", "restart"], "description": "Send mode, default auto."},
            "hermes_session_id": {"type": "string", "description": "Optional Hermes session ID."},
            "wait": {"type": "boolean", "description": "Wait for completion, default true."},
            "timeout_ms": {"type": "integer", "description": "Wait timeout in milliseconds (max 45000), default 45000."},
        },
        ["target", "message"],
    ),
    "local_t3_read": (
        _handle_read,
        "Read a local T3 sub-agent (@t3:<alias>, alias, or threadId): full reply text, structured entries, collapsed step summaries, children, pending requests, and pagination metadata. T3 limit max is 100; use before_position/after_position for pages and item_id/text_offset for chunk reads of very long items (maxCharsPerItem max 20000, automatically chunked).",
        {
            "target": {"type": "string", "description": "Sub-agent reference: @t3:<alias>, alias, or threadId."},
            "limit": {"type": "integer", "description": "Activity items per page (1-100), default 100."},
            "view": {"type": "string", "description": "T3 read view, default activity."},
            "before_position": {"type": "integer", "description": "Read older page before this position."},
            "after_position": {"type": "integer", "description": "Read newer page after this position (-1 allowed)."},
            "run_limit": {"type": "integer", "description": "Run limit (1-50), default 50."},
            "max_chars_per_item": {"type": "integer", "description": "Per-item char cap (1-20000), default 20000."},
            "item_id": {"type": "string", "description": "Single item ID for chunked reading."},
            "text_offset": {"type": "integer", "description": "Character offset for chunked reading."},
        },
        ["target"],
    ),
    "local_t3_list": (
        _handle_list,
        "List local T3 sub-agents with alias, bound-to-session state, unified category (current/project/other/expired/archived), and counts.",
        {
            "workspace": {"type": "string", "description": "Optional workspace path filter."},
            "hermes_session_id": {"type": "string", "description": "Optional current Hermes session ID for bound category."},
            "hermes_session_ids": {"type": "array", "items": {"type": "string"}, "description": "Optional list of Hermes session alias IDs."},
            "ttl_days": {"type": "integer", "description": "Expiry window in days, default profile setting (14; 0 disables expiry)."},
            "include_archived": {"type": "boolean", "description": "Include archived threads, default false."},
            "only_bound": {"type": "boolean", "description": "Only list threads bound to current session, default false."},
            "cwd": {"type": "string", "description": "Optional current working directory for same-project classification."},
            "project_id": {"type": "string", "description": "Optional current Hermes project ID."},
        },
        [],
    ),
    "local_t3_cleanup": (
        _handle_cleanup,
        "Archive local T3 sub-agents idle beyond the given days (only threads created/bound by this Hermes profile when targets are omitted), or archive explicit targets.",
        {
            "older_than_days": {"type": "integer", "description": "Idle days threshold, default 14."},
            "dry_run": {"type": "boolean", "description": "Preview candidates without archiving, default false."},
            "targets": {"type": "array", "items": {"type": "string"}, "description": "Optional explicit targets (@t3:<alias>/alias/threadId)."},
        },
        [],
    ),
    "local_t3_providers": (
        _handle_providers,
        "List local T3 Providers/agents (short names, default model/thinking, installed/status/statusLabel/setupHint), pending CLI enables, and installed-but-disabled CLIs. Rescan is read-only; refresh_models=true asks T3 to refresh model catalogs when available. T3 settings are modified only via explicit confirmed API actions.",
        {
            "agent": {"type": "string", "description": "Optional filter by agent token/alias/driverKind."},
            "rescan": {"type": "boolean", "description": "Force a read-only rescan of installed local CLIs and refresh model catalog, default false."},
            "refresh_models": {"type": "boolean", "description": "Refresh T3 provider/model catalog when supported, default false."},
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
    if hasattr(ctx, "on_unload"):
        try:
            from .watch import stop_watcher as _stop_watcher

            ctx.on_unload(_stop_watcher)
        except Exception:
            pass
    if hasattr(ctx, "register_hook"):
        try:
            ctx.register_hook("pre_tool_call", _pre_tool_call_hook)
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
            emoji="local_t3",
        )
    if hasattr(ctx, "register_skill"):
        try:
            ctx.register_skill(
                "guide",
                Path(__file__).resolve().parent / "skills" / "guide" / "SKILL.md",
                description=(
                    "Use when dispatching, configuring, messaging, or reading local T3 Code CLI sub-agents "
                    "(@t3-<abbr> / @t3:<alias>) via t3agents, including dispatch sub-agent requests, "
                    "runtime_mode, and full-access."
                ),
            )
        except Exception:
            pass

    if hasattr(ctx, "register_command"):
        try:
            ctx.register_command(
                "t3",
                handler=_handle_slash_t3,
                description="Local T3 Code sub-agents: /t3 list; /t3 <abbr> <task>; /t3 :<alias> <task>.",
                args_hint="<list|abbr|alias> [task]",
                argument_mode="text",
                busy_policy="dispatch",
            )
        except Exception:
            pass

        # Startup discovery is strictly read-only: detect local CLIs and register slash commands.
        scan: dict[str, Any] = {}
        try:
            scan = discover_and_sync_local_clis(auto_enable=False, force=True)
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
                    description=f"Dispatch a local T3 Code sub-agent task with {display} (@t3-{short}).",
                    args_hint="<task>",
                    argument_mode="text",
                    busy_policy="dispatch",
                )
            except Exception:
                pass

    # Resume background watching on load when the registry still has unconverged watches.
    try:
        if get_registry().has_pending_watches():
            _ensure_watcher_started()
    except Exception:
        pass
