# T3Agents

**Version:** `0.9.3` · **Display Name:** `T3Agents` · **Toolset:** `t3_local`

T3Agents bridges **Hermes Agent** to third-party coding agents on your machine—powered by the local **T3 Code CLI**. Keep your primary workflow, long-term context, and daily operations anchored in Hermes while dispatching leading external CLI agents (Pi, Antigravity, Claude Code, Codex, OpenCode, and more) as managed subagents with per-task engine, model, and thinking-level control.

## Why T3Agents

AI providers take turns leading across different capabilities and stacks, forcing developers to juggle multiple agent CLIs. Repeatedly migrating prompts, context, and working habits across separate tools fractures productivity.

T3Agents solves the management and operational friction of working with third-party agents from Hermes:

- **Stay in Hermes, dispatch anywhere**: Keep one primary workspace and conversation while invoking the best installed CLI agent for each task via `@t3` / `@t3-<abbr>`, slash commands, the quick panel, or natural conversation.
- **Right engine, model, and reasoning level per task**: Pick the agent, model, and thinking/effort level dynamically—or inspect and adjust them live on an existing subagent without losing thread state.
- **Feed results back into Hermes**: Subagent runs don't end as isolated terminal logs. T3Agents brings outputs, key discoveries, and gotchas back to your main Hermes agent to verify and distill into durable **Memory** and reusable **Skills**, including a one-click read-only **Distill** flow on every subagent detail page.
- **Zero manual MCP setup**: If the `t3` CLI is installed locally, T3Agents automatically handles scoped local token issuance, renewal, browser pairing, and discovery of installed agent CLIs.

## What's Included

- **Desktop UI (`desktop/plugin.js`)**: `@t3` autocomplete, inline `::t3agents` cards, in-place drawer, full `/t3agents` console route, Hermes Portal-native styling (`--portal-*` tokens with `--ui-*` fallbacks), and a serif pixel `T₃` icon that inherits sidebar theme colors.
- **Backend API (`dashboard/plugin_api.py`)**: FastAPI router exposing `/state` (with `setupHints`), `/providers`, `/providers/scan`, `/service/ensure`, `/projects`, `/threads`, and `/thread/*` (including `/thread/configure`).
- **Agent Tools (`__init__.py`, `core.py`)**: Registers 7 tools in the `t3_local` toolset: `local_t3_dispatch`, `local_t3_configure`, `local_t3_send`, `local_t3_read`, `local_t3_list`, `local_t3_cleanup`, and `local_t3_providers`.
- **Slash Commands**: `/t3` (`/t3 list`, `/t3 help`, `/t3 <abbr|alias|task> [task]`) plus auto-registered `/t3-<abbr>` commands for agents currently installed on this machine (e.g., `/t3-pi`, `/t3-agy`).
- **Embedded Skill (`skills/t3agents/SKILL.md`)**: Auto-registered on plugin load with orchestration, verification, and distillation guidelines.
- **Plugin Manifests**: `plugin.yaml` and `dashboard/manifest.json` (version `0.9.3`).

## Quick Install (2 Steps · Zero Manual MCP Config)

1. **Install and start the T3 Code CLI**
   - Install `t3` from [t3.codes](https://t3.codes), then run:
     ```bash
     t3 service install
     t3 service status
     ```
   - On startup (or when opening the console), T3Agents scans for locally installed agent CLIs (Pi, Antigravity, Claude Code, Codex, OpenCode, etc.) and enables them in local T3 settings. Providers that require independent sign-in (such as Antigravity) can be authenticated at `http://127.0.0.1:3773/settings/providers`.

2. **Install and enable T3Agents**
   - Install from **Hermes Market**, or place the `t3agents` folder in `$HERMES_HOME/plugins/t3agents` (on Windows: `%LOCALAPPDATA%\hermes\plugins\t3agents`).
   - Run:
     ```bash
     hermes plugins enable t3agents
     ```
   - Confirm the desktop toggle is enabled in **Hermes Market → Plugins**.
   - **No manual `T3-code-cli` MCP configuration needed**: T3Agents automatically issues a scoped 30-day local Bearer token via the local `t3` CLI and renews it within 24 hours of expiry or on HTTP 401. If you previously configured `T3-code-cli` MCP manually, it remains compatible and can safely be removed to save tool-context budget.

## Key Features (v0.9.3)

### Top-Level Panel & Subagent Detail Actions
- **Quick panel (`Mention` / `Archive` / `View`)**: Open the bottom-right `T3Agents` panel to manage active top-level subagents directly—insert `@t3:<alias>` into the main chat (`Mention`), archive finished threads (`Archive`), or open the in-place detail drawer (`View`).
- **Detail view `Distill` action**: Located on the bottom action bar next to `Mention`. Clicking **Distill** prefills a read-only retrospective prompt in the main Hermes composer (returning from the full-screen `/t3agents` console first if needed). When sent, composer middleware attaches a hidden `[t3agents-distill]` directive so the main agent only calls `local_t3_read` to summarize and distill findings into Memory or Skills—never accidentally messaging or spawning a subagent.

### Main-Agent Orchestration & Quality Guardrails
- **Composer middleware orchestration**: Typing `/t3-agy`, `/t3-pi`, `/t3 <abbr|alias|task>`, or `@t3-...` in Hermes Desktop lets the main agent parse the engine, model, and thinking level, craft a self-contained prompt (subagents have no parent conversation history and must not receive plaintext secrets/credentials), and dispatch via `local_t3_dispatch` instead of forwarding raw shorthand. `/t3`, `/t3 list`, and `/t3 help` stay instant.
- **Three quality rules**: Enforces explicit output language/format, verifiable reporting (file paths, exit codes, or IDs; main agent treats "done" claims as self-reported and verifies as needed), and permission boundaries (confirm irreversible or external publishing actions first).
- **Subagent nesting prevention & filtering**: Dispatches default to asking subagents not to spawn nested subagents. Top-level lists, switch menus, and `@t3:` autocomplete display only top-level subagents; child subagents appear inside the collapsible `Child Subagents (N)` section of their parent detail view.

### Smart Naming, Workspace Binding & Native UI
- **Task-based short aliases**: New subagents automatically receive concise kebab-case aliases derived from the task (e.g., `comm-test`, `fix-login-err`), stripping engine/model noise words and appending `-2`, `-3` on collision. Falls back to the short engine abbreviation (e.g., `agy-1`) when no useful keyword exists.
- **Automatic project/workspace binding**: When `workspace` is omitted, dispatches resolve in order: current Hermes project → session `cwd` (promoted to project root if inside a project) → `T3AGENTS_DEFAULT_WORKSPACE` → `terminal.cwd` → user home directory (default workspace), avoiding `No project` scratch threads.
- **Hermes Portal-native design**: Built with `--portal-*` surface, typography, radius, shadow, and button tokens (`--ui-*` fallbacks), safe Markdown rendering (bold, inline code, code blocks, quotes, lists, and `t3-thread://` links with no raw HTML injection), and a crisp serif pixel `T₃` icon (`viewBox="0 0 40 40"`, 15 merged integer rectangles) inheriting sidebar colors.
- **In-drawer switcher**: Switch between subagents inside the drawer or console detail view, grouped by **All / Current Session / Same Project** (search bar appears automatically with >6 threads).

### Automatic Local CLI Discovery & Browser Auto-Pairing
- **Filesystem-only CLI scan**: At startup, T3Agents detects installed CLIs (`pi`, `agy`, `claude`, `codex`, `opencode`, etc.) via filesystem checks and `shutil.which` (merging Windows registry `PATH` without spawning subprocesses) and writes `providerInstances` to `~/.t3/userdata/settings.json` (overridable via `T3CODE_HOME` / `T3AGENTS_SETTINGS_FILE`).
- **Respects manual disables**: Existing providers with `enabled: false` are never automatically re-enabled.
- **Manual rescan & statuses**: Trigger via `local_t3_providers(rescan=True)`, `POST /providers/scan`, or `GET /providers?rescan=true`. Each provider reports `installed`, `binaryPath`, `statusCode` (`ready`, `needs_auth`, `disabled_installed`, `not_installed`, `unavailable`), `statusLabel`, and `setupHint`.
- **30-day browser auto-pairing**: Clicking **Open in T3** or **Sign in in T3** detects whether your local browser is unpaired or within 24 hours of sliding-session expiry and invokes `t3 auth pairing create` to open a one-time pairing URL automatically. Hold **`Shift`** while clicking **Open in T3** to force re-pairing after clearing cookies or switching browsers.

## Usage Quick Reference

### Dispatch New Subagents (`@t3-<abbr>` / `/t3-<abbr>` / `/t3 <abbr>`)

- Mention in chat: `@t3-pi run the test suite`, `@t3-cc refactor this module`, `@t3-codex fix failing unit tests`, `@t3-agy inspect dependencies`.
- Slash command: `/t3-<abbr> <task>` or `/t3 <abbr> <task>`.
- `/t3 list` shows ready agents on this machine (with `@t3-<abbr>` / `/t3-<abbr>`, default model, and thinking level) plus active subagents.

### Common Abbreviations

| Agent / `driverKind` | Abbr | Dispatch Entry | Aliases |
| --- | --- | --- | --- |
| `antigravity` | `agy` | `@t3-agy` / `/t3-agy` / `/t3 agy` | `antigravity` |
| `claudeAgent` | `cc` | `@t3-cc` / `/t3-cc` / `/t3 cc` | `claude`, `claude-code`, `claudeagent` |
| `codex` | `codex` | `@t3-codex` / `/t3-codex` / `/t3 codex` | `cx`, `cod` |
| `pi` | `pi` | `@t3-pi` / `/t3-pi` / `/t3 pi` | — |
| `opencode` | `oc` | `@t3-oc` / `/t3-oc` / `/t3 oc` | `opencode` |
| `cursor` | `cursor` | `@t3-cursor` / `/t3-cursor` / `/t3 cursor` | `grok-build` |
| `grok` | `grok` | `@t3-grok` / `/t3-grok` / `/t3 grok` | — |
| `kiro` | `kiro` | `@t3-kiro` / `/t3-kiro` / `/t3 kiro` | — |
| `muse` | `muse` | `@t3-muse` / `/t3-muse` / `/t3 muse` | — |
| `fx` | `fx` | `@t3-fx` / `/t3-fx` / `/t3 fx` | — |
| `acpRegistry` | `acp` | `@t3-acp` / `/t3-acp` / `/t3 acp` | `acpregistry` |
| Reserved | `gmi` / `aider` / `cline` / `goose` / `amp` / `kimi` / `qwen` / `cop` / `droid` / `aug` | Reserved | `gemini`→`gmi`, `copilot`→`cop`, `auggie`→`aug` |

> Only agents currently installed and ready on this machine can be dispatched. Uninstalled or unauthenticated agents return HTTP 400 with `availableAgents` and `constraints`—never silently falling back to a different agent.

### Continue Existing Subagents (`@t3:<alias>` / `/t3 :<alias>`)

- Use `@t3:<alias>` (e.g., `@t3:pi-check`) or `/t3 :<alias> <task>` to continue an existing subagent thread without creating duplicates.
- Duplicate prefixes or backticks produced by Desktop chips are stripped automatically during parsing.

### Models & Thinking Levels

- Thinking levels map to model-level `options` (e.g., `thinking` for Pi, `effort` for Claude) inside `modelSelection: {instanceId, model, options?}`.
- Dispatch example: `local_t3_dispatch(agent="pi", model="<model-id>", thinking_level="high")` (accepts `thinkingLevel`, `effort`, `reasoning_effort`). Common synonyms normalize automatically (`normal`/`mid`/`med` → `medium`, `none`/`disabled` → `off`, `extra-high` → `xhigh`, `ultra` → `ultrathink`).
- Inspect or update an existing subagent: `local_t3_configure(target="@t3:<alias>")` (read-only), or pass `model`, `thinking_level`, `agent`, or `options` (merged with existing options; `thinking_level=""` or `null` resets to default). Manual configuration strictly validates and returns HTTP 400 on unsupported values.
- Defaults & fallbacks: If omitted, picks ready `pi` (otherwise the first ready agent) and its default/favorite model. Dispatch fallbacks are explicitly reported via `fallbackNotices` (`{code, field, requested, applied, message}`).

### Inline Cards & Cleanup

- Replies include inline cards rendered as `::t3agents{id="..." alias="..."}` (legacy `::t3-local` cards remain compatible).
- Click a card to open the in-place drawer for replies, collapsed steps, child threads, pending requests, follow-ups, interruption, and live model/thinking reconfiguration.
- Threads idle for 7 days are marked stale by default; clean up with custom windows via `local_t3_cleanup(older_than_days=30)`.

## Architecture Overview

```text
Hermes Desktop (desktop/plugin.js)
  ├─ Composer middleware (@t3 / /t3 / distill directives)
  ├─ Quick panel (Mention / Archive / View) & /t3agents console
  └─ Inline cards & in-place drawer (with Distill action)
          │
          ▼  (same-origin FastAPI routes)
Dashboard API (dashboard/plugin_api.py)  ◄──►  Toolset t3_local (__init__.py, core.py)
          │                                          │
          └──────────────────┬───────────────────────┘
                             ▼  (local Bearer token, loopback only)
                 http://127.0.0.1:3773/mcp  (local T3 Code CLI)
                             │
                             ▼
            Local third-party agent CLIs (Pi, Antigravity, Claude Code, Codex, OpenCode, …)
```

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `HERMES_HOME` | `%LOCALAPPDATA%\hermes` (Windows), `~/.hermes` (others) | Root directory for plugin data and local tokens |
| `T3AGENTS_MCP_URL` (compat: `T3_LOCAL_MCP_URL`) | `http://127.0.0.1:3773/mcp` | Local T3 MCP endpoint |
| `T3AGENTS_WEB_URL` (compat: `T3_LOCAL_WEB_URL`) | `http://127.0.0.1:3773` | Local T3 Web URL for browser links and pairing |
| `T3AGENTS_DEFAULT_WORKSPACE` | Unset (falls back to `terminal.cwd` / home) | Optional default workspace path for new subagents |
| `T3CODE_HOME` / `T3AGENTS_SETTINGS_FILE` | `~/.t3` / `~/.t3/userdata/settings.json` | Overrides for local T3 settings discovery and updates |

## Troubleshooting

- **`setupHints` returned by `/state`**: Follow the hints in order (service not installed → token expired → unreachable → no enabled provider).
- **Pi fails to start on Windows**: Ensure Pi uses a standard Git Bash installation (e.g., `C:\Program Files\Git\bin\bash.exe`), not the Microsoft Store `WindowsApps` alias.
- **Token expiration (30 days)**: Renews automatically within 24 hours of expiry or on HTTP 401 when the `t3` CLI is installed. You can also click **Start & Connect** on the onboarding card (`POST /service/ensure`).
- **Connection refused**: Check `t3 service status` and confirm local T3 is listening on `127.0.0.1:3773`.
- **Panel missing in Desktop**: Confirm `hermes plugins enable t3agents` ran and the desktop switch is turned on under **Hermes Market → Plugins**.
- **Browser shows `Pair with this environment`**: Auto-pairing triggers automatically when clicking **Open in T3** / **Sign in in T3**. Hold **`Shift`** while clicking **Open in T3** to force re-pairing, or run `t3 pair` in a terminal.

## Security & Behavior Disclosure

In accordance with Hermes Catalog disclosure standards:

- **Local third-party CLI detection & launch**: Scans for and dispatches locally installed third-party coding agent CLIs (such as Pi, Antigravity, Claude Code, Codex, and OpenCode). CLI scanning uses filesystem checks and `shutil.which` (plus Windows registry `PATH` lookup) without spawning subprocesses during scan.
- **Local `t3` CLI authentication**: Invokes the local `t3` CLI to issue and revoke scoped 30-day local Bearer tokens stored at `$HERMES_HOME/plugin-data/t3agents/mcp-token.json`, and to create one-time local browser pairing links (`t3 auth pairing create`) when needed.
- **Local T3 config & legacy token access**: Reads `~/.t3/userdata/environment-id` and `~/.t3/userdata/settings.json` (and writes `providerInstances` entries to auto-enable newly detected local CLIs while respecting manually disabled `enabled: false` providers). Falls back to reading legacy `$HERMES_HOME/mcp-tokens/T3-code-cli.json` if present.
- **Loopback-only networking**: All network requests are strictly restricted to the local loopback address `http://127.0.0.1:3773`. No data is uploaded to any external server.
- **Plugin data storage**: Reads and writes `$HERMES_HOME/plugin-data/t3agents/` for the local subagent registry, token file, and browser pairing metadata.
- **No telemetry**: Collects and sends no usage analytics, diagnostics, or telemetry.
- **No self-update**: Never downloads or modifies its own code at runtime.

---

## 中文概览

**T3Agents**（`v0.9.3`）将 **Hermes Agent** 与本机第三方编程 Agent（Pi、Antigravity、Claude Code、Codex、OpenCode 等）无缝连通，底层由本地 **T3 Code CLI** 驱动。

- **核心价值**：各家模型与 Agent 工具在不同赛道交替领先，反复迁移工作流和上下文会带来割裂。T3Agents 让你把主工作流、长期上下文与日常操作保留在 Hermes 中，按任务动态选择最合适的三方 CLI Agent、模型与思考等级；并通过 **详情页「总结沉淀（Distill）」** 只读复盘按钮与主 Agent 核验流程，把子 Agent 的产出、发现与踩坑经验反哺沉淀为 Hermes 的长期记忆（Memory）与可复用技能（Skills）。
- **零手动配置**：安装并启动 `t3` 服务后启用插件即可使用，自动扫描启用本机 CLI、签发并续签 30 天本地受限作用域令牌、支持浏览器 30 天自动配对。
- **v0.9.3 要点**：一级快捷面板支持 **点名 / 归档 / 查看**；二级详情页提供只读 **总结沉淀**；采用 Hermes Portal 原生风格与衬线像素 `T₃` 图标；严格仅通信本机回环 `http://127.0.0.1:3773`，**零遥测、无自更新**。
