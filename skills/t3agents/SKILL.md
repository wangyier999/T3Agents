---
name: t3agents
description: "Use when dispatching, configuring, messaging, or reading local T3 Code CLI sub-agents (@t3-<abbr> / @t3:<alias>) via t3agents."
version: 0.9.3
author: Hermes Agent Community
license: MIT
platforms: [windows, linux, macos]
metadata:
  hermes:
    tags: [integrations, t3agents, subagent, pi, claude, codex, antigravity]
---

# 本地 T3 Code 子 Agent (`t3_local`)

`t3_local` 让 Hermes 调度、配置、复用、查看并清理运行在 `http://127.0.0.1:3773` 的本地 T3 Code 子 Agent（Pi / Claude Code / Codex / Antigravity 等）。

## 何时使用

- 用户要求把任务委派给本地编码子 Agent / Pi / Claude Code / Codex / 本地 T3。
- 用户消息中出现 `@t3-<abbr>`（派发新子 Agent，如 `@t3-pi`、`@t3-cc`、`@t3-codex`、`@t3-agy`）或 `@t3:<alias>`（复用已有子 Agent）。
- 用户使用 `/t3-<abbr> <任务>`、`/t3 <abbr> <任务>` 或 `/t3 :<alias> <任务>` 斜杠命令。
- 用户想调整已有子 Agent 的模型 / 思考等级（`local_t3_configure`）。
- 用户想列出、查看或清理过期的本地子 Agent；或历史格式 `[调用本地子 Agent ...]`、`[本地子 Agent 同步: @t3:<alias> ...]`。

## 派发入口（新子 Agent）

用户消息里出现以下任一形式，表示**派发新的子 Agent**：

- `@t3-<abbr> <任务>`（如 `@t3-pi 帮我检查测试`、`@t3-agy ...`、`@t3-cc 重构这个模块`）
- `/t3-<abbr> <任务>`（如 `/t3-pi ...`、`/t3-agy ...`）
- `/t3 <abbr> <任务>` 或 `/t3 <任务>`（如 `/t3 pi ...`）

处理方式（**v0.9.1 主 Agent 编排规范，对齐 T3 Code 原生 `delegate_task` 规范 + Hermes 质量约束**）：

1. **严禁直接透传原始口语/调度指令**：先由当前会话主 Agent 解析用户需求中的调度元参数——`agent`（引擎缩写）、`model`（模型 ID 或唯一简称，如 `hydrogen` → `gemini-4-hydrogen`）、`thinking_level`（思考等级，如 `low`/`medium`/`high`/`xhigh`/`off`）、`runtime_mode` 与 `workspace`。若不确定精确模型或思考等级选项，先调用一次 `local_t3_providers(agent=...)` 核对；不要凭空猜测或静默改换用户指定的模型。
2. **先编写清晰、自包含的子 Agent 提示词 `message`**：
   - **子 Agent 没有任何父对话历史**：必须在 `message` 中提供完成任务所需的完整背景、路径、约束与输出要求。
   - 剔除“帮我唤起一个子agent”“用 hydrogen+medium 模型”等给主 Agent 的调度元指令，只保留子 Agent 真正需要执行的目标。
   - **显式输出语言与格式**：默认在 `message` 中注明期望的回复语言与交付格式（如简体中文，除非用户另行指定）。
   - **可验证汇报**：涉及修改文件、执行命令或外部写入时，要求子 Agent 返回可验证的事实依据（具体文件路径、命令结果/退出码、链接或 ID）。
   - **越权边界**：不可逆或对外发布类的最终动作，要求子 Agent 默认先汇报结果，由主 Agent 确认后再执行。
   - **严禁在 `message` 中写入任何明文密钥、密码、API key 或令牌**。
   - **反哺沉淀（仅复杂任务）**：若是较复杂的排错或探索任务，要求子 Agent 在末尾顺带附一句「关键发现 / 踩坑点」（简单任务无需附加）。
   - **防止误触发二级子 Agent**：除非用户明确要求嵌套派发，否则必须在 `message` 末尾加上：`请直接由你自己完成此任务，不要再额外创建或派发任何子 Agent。`
   - **简洁标题与任务别名**：给出简洁准确的 `title`（不含调度元指令），并始终提供一个简短、概括任务的 `alias`（2–3 个英文小写短词 kebab-case，如 `comm-test`、`fix-login`、`ui-polish`，≤16 字符，不含 `t3:` 前缀或引擎/模型名；若省略，后端也会按 `title`/`message` 自动生成简短唯一别名，冲突时自动追加 `-2`、`-3`）。
3. **自动绑定工作区**：调用 `local_t3_dispatch(message=<编写后的提示词>, title=<简洁标题>, alias=<简短别名>, agent=<abbr>, model=..., thinking_level=..., workspace=..., hermes_session_id=...)`。若省略 `workspace`，后端会自动按 **当前会话所属 Hermes 项目路径 → 会话 `cwd`（如在项目内则提升至项目根） → `terminal.cwd` / `T3AGENTS_DEFAULT_WORKSPACE` → 用户主目录（Hermes 默认工作区）** 绑定并在 T3 中匹配/创建项目，不再落入 `No project` 临时区。
4. **复核与轻度沉淀**：将子 Agent 的“已完成”视为自述而非已验证事实，涉及高风险变更或外部副作用时由主 Agent 核验关键依据；若结果包含可复用的流程、坑点或稳定环境事实，按需用 `local_t3_read` 补看关键步骤并更新 `memory` 或 `skill_manage`（忽略一次性日志，严禁写入明文凭据）。
5. 返回结果中若 `fallbackNotices` 非空，**必须在回复中明确告知用户已发生回退**（例如模型不支持已回退默认模型、思考等级不支持已回退默认等级、Agent 不支持该运行模式等），并说明回退后的实际值。
6. 回复中输出返回的 `cardDirective`（单独一行，不要加反引号或改动属性）：`::t3agents{id="<threadId>" alias="<alias>"}`。

## 总结沉淀（只读复盘）

当用户点击详情页的 **「总结沉淀」** 按钮（或要求读取某个子 Agent 的对话记录来总结经验）时：

- **只读复盘**：仅调用 `local_t3_read(target=..., limit=100)`，**不要**向该子 Agent 发送新消息或派发新子 Agent。
- **精选沉淀**：跨会话稳定事实写入 `memory`（陈述式、精简）；可复用的流程、规范或避坑经验写入 `skill_manage`（优先 `patch` 现有相关技能）。忽略一次性日志，严禁写入任何密钥、密码或令牌；若无值得长期沉淀的内容，直接如实说明。

### 通用缩写表

| Agent / driverKind | 缩写 | 派发入口 | 兼容别名 |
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
| 未来兼容 | `gmi` / `aider` / `cline` / `goose` / `amp` / `kimi` / `qwen` / `cop` / `droid` / `aug` | 预留 | `gemini`→`gmi`, `copilot`→`cop`, `auggie`→`aug` |

> **重要：只能点名当前设备已就绪的 Agent。** T3 只有 `constraints=[]` 且 `models` 非空的 Provider 才算就绪。指定未安装 / 未启用的 Agent 时，`local_t3_dispatch` 会返回 400（附带 `availableAgents` 与 `constraints` 原因），**绝不会静默回退到其他 Agent**；此时应告知用户该 Agent 未就绪，并列出可用缩写（可先调用 `local_t3_providers`）。

## 自动检测本机 CLI 与登录状态（v0.6.0）

- 启动 Hermes 时，`t3agents` 会自动扫描本机已安装的 CLI（如 `pi`、`agy`、`claude`、`codex`、`opencode` 等），并在本地 T3 Code 的 `settings.json`（`providerInstances`）中自动启用，无需手动到 T3 设置页添加。
- 已被用户手动禁用（`enabled: false`）的 Provider **不会**被自动改回启用。
- 需要重新扫描（例如刚安装新 CLI）：调用 `local_t3_providers(rescan=True)`（或 `POST /providers/scan`、`GET /providers?rescan=true`）。
- 每个 Provider 会返回 `installed`、`binaryPath`、`statusCode`、`statusLabel`、`setupHint`：
  - `ready`：已就绪（`statusLabel="已就绪"`）
  - `needs_auth`：已安装但待登录（`已安装 · 待登录` 或 `待登录`）
  - `disabled_installed`：已安装 · 已禁用
  - `not_installed`：未安装
  - `unavailable`：未就绪
- 若某个 Agent 状态为 `needs_auth`（典型如 **Antigravity**：`agy` 已安装并启用，但尚未在 T3 Code 内独立登录时返回 `Provider is not authenticated` 且暂无模型），**应直接告知用户**前往 `http://127.0.0.1:3773/settings/providers` 点击 **Sign in** 完成登录（或运行 `agy acp --login`）。登录后 T3 会自动加载模型，`/t3-agy` 无需重启 Hermes 即可使用。
- 未安装的 Agent（`statusCode="not_installed"`）不会注册 `/t3-<abbr>` 斜杠命令，也不要点名派发。

## 复用入口（已有子 Agent）

- `@t3:<alias>`（如 `@t3:pi-check`）或 `/t3 :<alias> <任务>`，或聊天中仅命中已有 alias。
- **兼容前端 chip 包装**：Hermes Desktop 可能把 `@t3:<alias>` 序列化成 `@t3:@t3:<alias>` 或带反引号 `` `@t3:pi-check` ``，解析时会自动剥离重复前缀与反引号；直接把收到的目标原样传给 `local_t3_send(target=...)` / `local_t3_read(target=...)` 即可。
- 复用规则：直接调用 `local_t3_send(target="@t3:<alias>", message=...)` 续聊，或 `local_t3_read(target="@t3:<alias>")` 读取最新状态与回复；不要新建重复线程。`target` 也可直接传 `alias` 或完整 `threadId`。

## 派发默认与回退规则

- **默认选择**：未指定 Agent 时优先已就绪的 `pi`，否则取第一个已就绪的 Agent；默认模型为 `pi` 的 `magpie/group/deepseek-v4.1-flash`（否则取 favorite / 首个非 `default` 模型）；默认运行模式为 `full-access`（Provider 不支持时取 `runtimeModes[0]`）。
- **思考等级**：T3 的思考等级是模型级选项（Pi 为 `thinking`，Claude 为 `effort`，Antigravity 为 `thought_level`），不是顶层字段。未指定时使用模型默认（如 deepseek-v4.1-flash 默认 `medium`）；支持同义词（`normal`/`mid`/`med` → `medium`，`none`/`disabled` → `off`，`extra-high` → `xhigh`，`ultra` → `ultrathink`）。
- **派发时的回退**：`local_t3_dispatch` 遇到不支持的模型 / 思考等级 / 运行模式时会回退到默认值，并在 `fallbackNotices` 中逐条返回 `{code, field, requested, applied, message}`。**必须在回复中明确告诉用户发生了回退及实际生效的值**。
- **人工配置不退让**：`local_t3_configure` 是显式人工修改，不静默回退——不支持的思考等级或模型会直接报错（400）并列出可选值（`supportedValues`）。

## 调整模型与思考等级（`local_t3_configure`）

- **只读查看**：`local_t3_configure(target="@t3:<alias>")` — 只读调用 `t3_thread_configure` 返回当前模型、思考等级（`thinkingLevel` / `thinkingLevelExplicit`）、可选值、默认值、运行模式等。
- **调整**：`local_t3_configure(target="@t3:<alias>", model="...", thinking_level="high")` 或 `agent="cc"` 切换 Agent；可传 `options={...}` 合并额外 `modelSelection.options`（保留 `ultracode` / `fastMode` 等已有键）。
- **恢复模型默认思考等级**：`thinking_level=""` 或 `null` 表示清除 thinking key。
- 返回会重新只读回查并给出写入后的实际配置；若 T3 未原样回显会如实反映。

## 核心规则

1. **内联卡片**：派发或复用后，把返回的 `cardDirective` **单独一行**输出在回复中，不要加反引号或改动属性：
   `::t3agents{id="<threadId>" alias="<alias>"}`
   旧对话里遗留的 `::t3-local{...}` 卡片仍可兼容渲染。
2. **列表与清理**：
   - `local_t3_list(workspace=..., ttl_days=7)` 列出活跃/过期线程。
   - `local_t3_cleanup(older_than_days=7, dry_run=...)` 归档过期线程（默认 7 天，也可传 30 天等）。
   - `local_t3_providers(agent=...)` 查看 Provider、Agent 缩写（`shortName` / `dispatchToken` / `aliases`）、`readyAgents`、`defaultSelection` 以及每个模型的思考等级字段（`thinkingOptionId` / `thinkingValues` / `thinkingDefault`）。
3. **斜杠命令**：`/t3 list` 查看当前设备已就绪 Agent 与活跃子 Agent；`/t3 <缩写|别名> <任务>` 派发或复用；`/t3-<abbr> <任务>` 快速派发。

## 未连接本地 T3 时

插件内置**零手动 MCP 配置**鉴权：只要本机已安装 T3 Code CLI，首次访问或服务运行时会自动通过 `t3` CLI 签发受限作用域（30 天有效期）的本地访问令牌，并在剩余不足 24 小时或收到 401 时自动续签。如果仍提示未连接：

1. 确认已安装 T3 Code CLI（https://t3.codes）。
2. 在插件引导卡中点击 **「一键启动并连接」**，或在终端运行 `t3 service install`（查看状态：`t3 service status`）。
3. 如仍无法连接或无可用引擎，打开 `http://127.0.0.1:3773/settings/providers` 确认至少启用并登录了一个本地 Agent CLI（如 Pi / Antigravity / Codex / Claude）。
