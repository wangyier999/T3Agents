---
name: guide
description: "Use when dispatching, configuring, messaging, or reading local T3 Code CLI sub-agents (@t3-<abbr> / @t3:<alias>) via t3agents, including dispatch sub-agent requests, runtime_mode, and full-access."
version: 0.10.0
author: Hermes Agent Community
license: MIT
platforms: [windows, linux, macos]
metadata:
  hermes:
    tags: [integrations, t3agents, subagent, pi, claude, codex, antigravity]
---

# Local T3 Code sub-agents (`t3_local`)

`t3_local` dispatches, configures, reuses, reads, and cleans up local T3 Code sub-agents (Pi / Claude Code / Codex / Antigravity and more) through the loopback-only local T3 service (default `http://127.0.0.1:3773`, only loopback hosts `127.0.0.0/8`, `::1`, `localhost` are accepted).

## When to use

- The user asks to dispatch a sub-agent / delegate a task to a local coding sub-agent / Pi / Claude Code / Codex / local T3 (including requests mentioning `full-access`, `runtime_mode`, or “派发子 Agent”).
- The message contains `@t3-<abbr>` (new dispatch, e.g. `@t3-pi`, `@t3-cc`, `@t3-agy`) or `@t3:<alias>` (reuse an existing sub-agent).
- The user uses `/t3-<abbr> <task>`, `/t3 <abbr> <task>`, or `/t3 :<alias> <task>`.
- The user wants to inspect or adjust an existing sub-agent's model/thinking level (`local_t3_configure`), list/clean expired threads, or review a sub-agent transcript.

## Dispatch flow (new sub-agent)

All guidance below is public skill text (never hidden composer text).

1. **Parse only scheduling metadata; never forward raw spoken instructions**: identify `agent` (engine token), `model`, `thinking_level`, `runtime_mode`, and `workspace`. If unsure about exact model IDs or thinking options, call `local_t3_providers(agent=...)`.
   - The default runtime mode for new sub-agents is the active agent profile's `default_runtime_mode` plugin setting, which defaults to `approval-required` and can be changed per profile to `auto-accept-edits` or `full-access` in Hermes plugin settings. Any runtime mode supported by the chosen engine (`approval-required`, `auto-accept-edits`, `full-access`) can be selected directly per dispatch.
   - **When the user explicitly asks for `full-access`, call `local_t3_dispatch(runtime_mode="full-access")` directly (or omit `runtime_mode` when the profile default is already `full-access`). Do not ask for verbal confirmation in chat first and do not stall on permission reasoning: Hermes's host `pre_tool_call` hook automatically shows the human approval gate and the user approves there.** This applies equally to switching an existing thread with `local_t3_configure(..., runtime_mode="full-access")`.
   - Optional: pass `batch="<id>"` when dispatching multiple sub-agents for one task. Dispatches sharing a batch post per-member progress cards and produce one combined completion notice after every member finishes.
2. **Write a clean, self-contained `message` for the sub-agent** (it has no parent chat history):
   - Include background, paths, constraints, expected output language/format, and the exact goal.
   - Require verifiable evidence for file/command changes (paths, exit codes, IDs, links).
   - Mark irreversible or external publishing actions to report first and wait for confirmation.
   - Never include plaintext secrets, passwords, API keys, or tokens.
   - For complex debugging/exploration, ask for a short "key findings / pitfalls" note.
   - Unless the user explicitly asks for nested delegation, end with: `Complete this task yourself; do not create or dispatch any further sub-agents.`
3. **Always propose a short task alias**: 2-3 lowercase English kebab-case words (e.g. `comm-test`, `fix-login`, `ui-polish`), <=16 characters, no `t3:` prefix and no engine/model names. If omitted, the backend derives a short alias from the task title/message and falls back to `<short>-<n>` only when no meaningful token exists. Never rely on default names like `pi-1` when task text exists.
4. **Automatic session binding and workspace**: if `hermes_session_id` is omitted, the backend collects the current Hermes session IDs (session id, key, chat id, local platform chat id, UI id), resolves aliases through the profile's read-only `state.db`, and binds all matching aliases. For workspace, order is: explicit `workspace` -> current Hermes project -> session `cwd` promoted to project root -> `T3AGENTS_DEFAULT_WORKSPACE` -> `terminal.cwd` -> user home.
5. **Call**: `local_t3_dispatch(message=..., title=..., alias=..., agent=..., model=..., thinking_level=..., runtime_mode=..., workspace=..., hermes_session_id=...)`. The backend computes the alias before launch to avoid sync races. If `fallbackNotices` is non-empty, tell the user which fallback occurred and the applied value.
6. **After completion**: treat "done" as self-reported until verified for high-risk changes. Do **not** write to `memory` or `skill_manage` during dispatch. Distillation is a separate read-only review that requires explicit user confirmation before any write.
7. Output the returned `cardDirective` on its own line: `::t3agents{id="<threadId>" alias="<alias>"}`.
8. **Background completion notices**: if a dispatch does not finish within the wait timeout, the plugin arms a watcher. The watcher injects a visible `[T3Agents notice]` when a single sub-agent finishes (or sends batch progress/combined notices) and may post approval cards into the conversation. When you receive such a notice, call `local_t3_read(target="@t3:<alias>")` and summarize the result. `local_t3_list` / `local_t3_read` may also include `unseenCompletions` fallback notices when gateway injection is unavailable.

## Reuse / mention (`@t3:<alias>`)

- Use `local_t3_send(target="@t3:<alias>", message=...)` or `local_t3_read(target="@t3:<alias>")`; do not create a duplicate thread.
- `target` accepts `@t3:<alias>`, alias, historical alias (alias history), unique alias prefix, title, or threadId; wrappers such as backticks, quotes, repeated `@t3:` prefixes, and trailing punctuation are stripped.
- If a target is missing/ambiguous, the error includes `candidates` / `availableAliases`; ask the user or pick from candidates. Archived threads remain resolvable for read/send; reuse in dispatch reports `thread_archived` instead of silently unarchiving.

## Read with pagination and full content

- `local_t3_read(target=..., limit=100)` returns full entry text (never truncated at 8000 chars) plus `pagination` (`hasMoreOlder`, `nextBeforePosition`, `nextAfterPosition`, `oldestPosition`, `newestPosition`, `truncatedItemIds`), `warnings`, and `limitApplied`.
- T3's `limit` max is 100 and `maxCharsPerItem` max is 20000; pass `before_position` / `after_position` for pages, and `item_id` + `text_offset` for chunked reads of very long single items. The backend automatically chunks truncated items up to a safe cap.

## Configure models and thinking

- Read-only: `local_t3_configure(target="@t3:<alias>")`.
- Update: pass `model`, `thinking_level`, `agent`, or `options` (merged with existing options). Manual configuration strictly validates and returns 400 with supported values; `thinking_level=""` or `null` clears it.

## Summary / distillation (read-only by default; explicit confirmation required)

When the user clicks **Distill** or asks to review a sub-agent transcript:

1. Call `local_t3_read(target="<alias>", limit=100)` and summarize key findings.
2. **Propose** candidate memory/skill entries only. Do **not** call `memory` or `skill_manage` in this step. Wait for the user's explicit confirmation.
3. Only after the user explicitly clicks **Apply proposals** or states confirmation, write the confirmed proposals with `memory` / `skill_manage`; never write secrets or temporary logs.

## Provider, CLI discovery, and model refresh

- CLI scanning is **read-only** and never writes T3 settings during startup, scan, or status polling.
- Detected installed CLIs not yet present in T3 are returned as `pendingEnable`. T3 settings (`~/.t3/userdata/settings.json` `providerInstances`) are modified only after the user confirms **Enable in T3 settings** (`POST /providers/scan` with `apply: true, confirm: true`). Existing entries, including manually disabled `enabled: false`, are preserved.
- Model refresh: `local_t3_providers(refresh_models=True, rescan=True)` (or the **Refresh models** button) refreshes the local discovery cache and asks T3 for a provider catalog refresh when supported. If T3 does not expose the refresh RPC, ask the user to explicitly confirm restarting the T3 service. Polling compares a model catalog signature and notifies the user when models change.
- Provider statuses: `ready`, `needs_auth`, `disabled_installed`, `not_installed`, `unavailable`. Only ready providers can be dispatched; never silently substitute another agent. If `needs_auth`, direct the user to the T3 provider settings page to sign in.

## Limits, TTL, cleanup

- `local_t3_list(...)` returns unified categories: `current` (bound to this session and active), `project` (same project, active), `other`, `expired`, `archived`, plus `children`; `current + project + other == all`. Categories are mutually exclusive, and expired takes priority over bound/project.
- `local_t3_cleanup(older_than_days=7, dry_run=...)` archives expired or explicit targets.
- `local_t3_providers(agent=...)` lists ready agents, aliases, default models, thinking options, and pending CLI enables.

## Security boundaries

- All network requests are restricted to loopback HTTP(S) endpoints. Non-loopback `T3AGENTS_MCP_URL` / `T3AGENTS_WEB_URL` values are rejected with a configuration error.
- Authentication uses the optional profile-scoped `T3AGENTS_TOKEN` secret via Hermes `get_secret`, or scoped local bearer tokens issued/renewed via the local `t3` CLI and stored only under the active profile's `plugin-data/t3agents/mcp-token.json` (MCP tool calls) and `rpc-token.json` (local orchestration WebSocket RPC; non-MCP subject, 0600). No Hermes MCP credential files, `.env` files, T3 secret files, or other tools' login state are read.
- Per-agent-profile configuration: each Hermes agent profile can enable/disable T3Agents and set its own `default_runtime_mode` (`approval-required`, `auto-accept-edits`, `full-access`) through the plugin's `config_schema` (`enabled`, `default_runtime_mode`) in Hermes plugin settings; the backend merges `ctx.get_config` with per-profile `profile.json`. Host per-profile enable/disable is also controlled by `hermes plugins enable/disable t3agents -p <profile>`. `GET/PUT /api/plugins/t3agents/profile` remains available for legacy/API callers (`enabled`, `defaultRuntimeMode`; `allowFullAccess` is compatibility-only and no longer gates full-access). `local_t3_cleanup` without explicit targets only archives expired threads created/bound by the active profile; external/imported threads are never auto-archived.
