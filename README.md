# T3Agents

**Version:** `0.10.0` · **Display Name:** `T3Agents` · **Toolset:** `t3_local`

T3Agents bridges **Hermes Agent** to third-party coding agents on your machine through the local **T3 Code CLI**. Keep your primary workflow and context in Hermes while dispatching local CLI agents (Pi, Antigravity, Claude Code, Codex, OpenCode, and more) as managed sub-agents with per-task engine, model, and thinking-level control.

## Highlights (v0.10.0)

- **Profile isolation**: state paths, registry, auto-issued token, and browser pairing are resolved dynamically per active Hermes profile (`$HERMES_HOME/plugin-data/t3agents/`). Each agent profile can enable/disable T3Agents and set its own default access mode through Hermes plugin settings (`config_schema`: `enabled`, `default_runtime_mode`), read by the backend via `ctx.get_config` merged with `profile.json`; `GET/PUT /profile` remains available for legacy/API callers. Host-level per-agent install/enable/disable uses `hermes plugins enable/disable t3agents -p <profile>`. Note: the Desktop renderer half is app-level in Hermes (one shared copy across profiles); the plugin reacts to the active profile, resets its cached state on profile change, and shows a clear notice when a profile has the plugin disabled or unavailable.
- **Default access mode (`approval-required`, configurable)**: new sub-agents default to `approval-required`. Change the default per agent profile with the `default_runtime_mode` plugin setting (`approval-required` / `auto-accept-edits` / `full-access`), or pick any mode supported by the selected engine in the launch form. Choosing `full-access` (as a launch or by switching an existing thread) is gated by Hermes's host `pre_tool_call` approval hook, so the user explicitly approves elevated access.
- **Completion watcher and batch summary (v0.10.0)**: a daemon watcher (profile-scoped file lock, 4s default poll while watched threads are active, low-frequency idle) polls `t3_thread_list` and pending approvals. A single finished sub-agent injects a visible `[T3Agents notice]` message; dispatches tagged with `batch` post per-member progress cards and one combined completion notice after all members finish (2s debounce). Fallback notices are stored in the registry (bounded to 50) and returned as `unseenCompletions` by `local_t3_list` / `local_t3_read`.
- **Approval cards in the conversation (v0.10.0)**: newly detected pending sub-agent approvals are posted into the Hermes conversation through `ctx.post_card` (`capabilities: [conversation.cards]`, directive name `t3agents`, mode `approval`) with `requestId` deduplication. When cards are unavailable or rate-limited, the approval is recorded as a registry notice; uncertain card results never fall back to `inject_message`. Completion wake messages use `ctx.inject_message` and requires `plugins.entries.t3agents.allow_gateway_injection: true` in the profile config.
- **Model catalog refresh**: lightweight provider signature polling detects model changes; **Refresh models** invokes a best-effort local T3 refresh RPC if exposed, otherwise tells you to explicitly confirm a T3 service restart. CLI discovery cache is invalidated on refresh.
- **Unified classification**: sub-agents are classified as mutually exclusive `current` / `project` / `other` / `expired` / `archived` / `children`, with consistent counts across tabs (`current + project + other == all`).
- **Full content + pagination**: the drawer and console no longer truncate messages at 8000 chars. Reads support `before_position` / `after_position` pages, `item_id` / `text_offset` chunk reads, and automatic chunk completion for very long items (T3 maxima: limit 100, maxCharsPerItem 20000).
- **Task-based aliases**: new dispatches compute a short alias from the task before launch (ASCII technical words preferred, then a broad Chinese task-concept map), avoiding sync races and generic `pi-1` defaults. Aliases are case-insensitive, support history/unique prefixes/titles/threadIds, and strip chat wrappers/trailing punctuation.
- **Stable entry button**: each composer action button owns component-local Popover open state (no shared global open flag across mounted composer instances); `pointer-events:auto`, modal=false, no auto-focus stealing, menu variant, `side:'top'`, `align:'end'`, and a shared close nonce to dismiss them on drawer/profile actions.
- **i18n**: Desktop UI ships English by default and follows Hermes user language via `ctx.i18n.register` + `usePluginI18n('t3agents')` (`zh` / `zh-CN` / `zh-Hans` -> Simplified Chinese; other locales fall back to English).
- **Per-profile session binding**: tool and API handlers collect all current session IDs (session id, key, chat id, local chat id, UI id) and expand aliases via read-only `state.db` lookup so direct natural-language dispatches appear under Current.

## Security review fixes (v0.10.0)

1. **No legacy MCP token fallback**: T3Agents never reads Hermes MCP credential files, `.env` files, T3 secret files, or other tools' login state. Auth is delegated to the local `t3` CLI (`t3 auth session issue` with a profile-scoped label) or an optional profile secret `T3AGENTS_TOKEN` read via Hermes `get_secret`.
2. **Loopback enforced**: all endpoints (`T3AGENTS_MCP_URL` / `T3AGENTS_WEB_URL` and legacy `T3_LOCAL_*` aliases) are validated at runtime; only loopback HTTP(S) URLs are accepted (`127.0.0.0/8`, `::1`, `localhost`; no userinfo/query/fragment). Invalid configuration surfaces a configuration error instead of silently connecting elsewhere. Browser links and external-open calls are also loopback-checked.
3. **No hidden composer instructions**: composer middleware only normalizes visible text; `text === userText` for every rewrite. Delegate/distill guidance lives in the public skill and visible tool descriptions. Distill fills a visible read-only prompt; a separate visible **Apply proposals** prompt requires explicit user confirmation before any memory/skill write.
4. **Configurable default access mode and persistent writes**: new sub-agents default to `approval-required`, configurable per agent profile via `default_runtime_mode` (`approval-required`, `auto-accept-edits`, `full-access`) and selectable per launch from the engine-supported modes. Any elevated `full-access` launch/send/switch is gated by Hermes's `pre_tool_call` hook, which requests explicit human approval before the tool runs. Startup, scans, status polling, and provider refresh never modify `~/.t3/userdata/settings.json`; T3 settings are written only after native confirmation in the UI (`POST /providers/scan` with `apply: false` to scan, then `apply: true, confirm: true` after `window.confirm`), preserving existing entries including `enabled: false`, which are only flipped after the same explicit confirmation (`enableDisabled: true`).
5. **English-default UI following Hermes language**: all Desktop strings live in `en`/`zh` bundles with identical keys; no hardcoded Chinese outside the Chinese bundle. Backend errors include stable machine codes consumable by `t()`.

## What's included

- **Desktop UI (`desktop/plugin.js`)**: `@t3` autocomplete, inline `::t3agents` cards, in-place drawer, full `/t3agents` console, refresh/scan/apply tools, per-launch runtime-mode selector (defaults to the profile default, `approval-required` out of the box), Distill / Apply proposals, and paginated full-content history. Per-agent enable/disable and default access mode are configured in Hermes plugin settings rather than console buttons.
- **Backend API (`dashboard/plugin_api.py`)**: `/state`, `/profile`, `/providers`, `/providers/refresh`, `/providers/scan`, `/providers/apply-sync`, `/service/ensure`, `/browser/*`, `/projects`, `/threads`, `/thread/*`, `/settings`.
- **Tools (`__init__.py`, `core.py`)**: `local_t3_dispatch` (optional `batch`), `local_t3_configure`, `local_t3_send`, `local_t3_read`, `local_t3_list`, `local_t3_cleanup`, `local_t3_providers` (7 tools in `t3_local`).
- **Slash commands**: `/t3` and `/t3-<abbr>`.
- **Skill (`t3agents:guide` / `skills/guide/SKILL.md`)**: visible orchestration, verification, pagination, and read-only distillation rules.

## Quick start

1. Install `t3` from [t3.codes](https://t3.codes) and run `t3 service install` / `t3 service status`.
2. Install the plugin (Hermes Market or `$HERMES_HOME/plugins/t3agents`), then `hermes plugins enable t3agents` (add `-p <profile>` for a named agent profile).
3. Open the T3 provider settings page and sign in / enable at least one local CLI.
4. Optional: set the profile secret `T3AGENTS_TOKEN` through Hermes settings if you prefer not to auto-issue a token via the local `t3` CLI.

## Environment variables

| Variable | Default | Description |
| --- | --- | --- |
| `HERMES_HOME` | Platform default Hermes home | Active profile root; plugin data lives in `$HERMES_HOME/plugin-data/t3agents/` |
| `T3AGENTS_MCP_URL` (compat: `T3_LOCAL_MCP_URL`) | `http://127.0.0.1:3773/mcp` | Loopback-only MCP endpoint; non-loopback values are rejected |
| `T3AGENTS_WEB_URL` (compat: `T3_LOCAL_WEB_URL`) | `http://127.0.0.1:3773` | Loopback-only T3 web URL for links/pairing |
| `T3AGENTS_DEFAULT_WORKSPACE` | unset | Optional default workspace path |
| `T3CODE_HOME` / `T3AGENTS_SETTINGS_FILE` | `~/.t3` / `~/.t3/userdata/settings.json` | Local T3 settings location used for read-only detection and explicit confirmed enable |
| `T3AGENTS_TOKEN` | unset | Optional profile-scoped bearer token secret (read via `get_secret`) |
| `T3AGENTS_LOCAL_RPC_URL` (optional) | unset | Loopback-only local RPC endpoint for best-effort provider refresh |

## Security & Behavior Disclosure

- **Network**: loopback-only HTTP(S) to the local T3 service (`127.0.0.1` / `localhost` / `::1`; loopback address range). No external network connections, no telemetry, no self-update.
- **Local CLIs**: scanning uses filesystem checks and `shutil.which` (with Windows registry PATH lookup) without spawning processes. Dispatching launches threads through the local T3 service. The local `t3` CLI is invoked for service start/status, scoped token issue/renew/revoke, browser pairing, and (only after explicit confirmation) service restart. Provider refresh may use an optional loopback-only internal RPC endpoint when configured/exposed.
- **Local files**: reads `~/.t3/userdata/environment-id`, `~/.t3/userdata/settings.json` (read-only unless explicitly confirmed), and Hermes profile read-only project/session metadata (`state.db`, `projects.db`). Stores registry, profile settings, token, and browser pairing metadata under the active profile's `$HERMES_HOME/plugin-data/t3agents/` (token file 0600). Does **not** read Hermes MCP credential files, `.env` files, T3 secret files, or other tools' credentials.
- **Credentials**: optional `T3AGENTS_TOKEN` secret read through Hermes `get_secret`, or automatically issued scoped local token via `t3 auth session issue` with a profile-scoped label. Tokens are never printed or logged.
- **Default access mode**: new sub-agents default to `approval-required`. Users can change the default per agent profile with the `default_runtime_mode` plugin setting (`approval-required`, `auto-accept-edits`, `full-access`) or choose any mode supported by the engine for each launch; elevated `full-access` actions are gated by Hermes's `pre_tool_call` approval hook. Each agent profile can also enable/disable the plugin independently through its plugin settings.
- **Loopback URL validation**: endpoint URLs are loopback-only and reject query strings and fragments; the only exception is the local browser pairing link `#token=...` fragment, accepted solely when explicitly validated for pairing links.
- **Persistent writes**: T3 settings are modified only after explicit user confirmation (`apply: true, confirm: true`); existing entries including manual disables are preserved. No automatic memory or skill writes: distillation is read-only and proposes drafts; writing requires explicit confirmation.
- **Data isolation**: all plugin state is scoped to the active Hermes profile. The Desktop renderer copy is app-level per Hermes architecture; the plugin resets cached state on profile change and honors per-profile enable/disable.
- **Conversation cards and gateway injection**: The manifest declares `capabilities: [conversation.cards]`. With that capability granted, pending approvals and batch progress can be posted as display-only conversation cards via `ctx.post_card`; cards never reach the model as prompts. Completion wake notices use `ctx.inject_message` and requires `plugins.entries.t3agents.allow_gateway_injection: true` in the profile config; without it, notices stay in the local registry as fallback. A background watcher thread polls `t3_thread_list` and pending approvals every 4 seconds only while watched threads are active (profile-scoped file lock prevents duplicate notifications across processes) and stores at most 50 notices in the profile registry.
- **No legacy credential fallback**: authentication is delegated to T3 or the optional profile secret only.
