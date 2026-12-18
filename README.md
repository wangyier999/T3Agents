# T3Agents

本地 T3 Code 子 Agent 管理插件（Hermes Agent 单一自包含插件包）：在主对话中通过 `@t3` / `@t3-<abbr>` 缩写点名、斜杠命令、右下角入口、内联卡片与原地抽屉，调度本地三方 CLI Agent（如 Pi / Claude Code / Codex / Antigravity），并支持模型与思考等级调整。

包含内容：

- **桌面 UI**：`desktop/plugin.js`（提供 `@t3` 补全、内联卡片、原地抽屉与控制台路由，随插件自动同步至桌面端）
- **后端接口**：`dashboard/plugin_api.py`（FastAPI 接口，含 `/state` 环境自检 `setupHints`、`/providers`、`/projects`、`/threads`、`/thread/*`（含 `/thread/configure`）等端点）
- **后端工具**：`__init__.py` + `core.py`（向 toolset `t3_local` 注册 `local_t3_dispatch` / `local_t3_configure` / `local_t3_send` / `local_t3_read` / `local_t3_list` / `local_t3_cleanup` / `local_t3_providers`，并提供 MCP 客户端、注册表、Provider / 模型 / 思考等级解析逻辑）
- **斜杠命令**：`/t3`（`/t3 list`、`/t3 <缩写|别名|任务> [任务]`）与启动时按当前已安装 Agent 自动注册的 `/t3-<abbr>`（如 `/t3-pi`、`/t3-agy`）；在 Desktop 中通过 `composer.middleware` 先交由主 Agent 编写任务提示词并解析模型/思考等级，再派发子 Agent（不再原样透传）
- **内嵌 Skill**：`skills/t3agents/SKILL.md`，插件加载时自动注册
- **插件清单**：`plugin.yaml` 与 `dashboard/manifest.json`（version `0.9.2`，显示名 `T3Agents`）

## 快速安装（2 步 · 零手动 MCP 配置）

1. **安装 T3 Code CLI 并启动后台服务**
   - 从 [t3.codes](https://t3.codes) 安装 `t3` CLI，然后运行：
     ```bash
     t3 service install
     t3 service status
     ```
   - 插件会在启动 Hermes 或打开控制台时自动扫描本机已安装的 Agent CLI（Pi / Antigravity / Claude Code / Codex / OpenCode 等）并在 T3 中启用；如需在 T3 内登录（如 Antigravity），打开 `http://127.0.0.1:3773/settings/providers` 点击 **Sign in**。
2. **安装并启用 `T3Agents` 插件**
   - 从 Hermes Market 安装（或将 `t3agents` 文件夹放入 `$HERMES_HOME/plugins/t3agents`，Windows 默认：`%LOCALAPPDATA%\hermes\plugins\t3agents`）。
   - 执行：
     ```bash
     hermes plugins enable t3agents
     ```
   - 在 **Hermes Market → 插件** 确认桌面端开关已开启即可直接使用。
   - **无需手动配置 `T3-code-cli` MCP**：插件内置本地零配置鉴权，首次连接会自动调用本机 `t3` CLI 签发受限作用域（30 天有效期）的本地访问令牌，并在剩余不足 24 小时或收到 401 时自动续签。若此前曾手动配置过 `T3-code-cli` MCP，可继续兼容或安全移除以节省工具上下文。

## 衬线像素 `T₃` 图标与打包发布（v0.9.2）

- **衬线像素 `T₃` 图标**：按定制衬线像素字形（15 个整数合并矩形，`viewBox="0 0 40 40"`，四周留白对齐侧栏视觉尺寸，并叠加 `0.45` 细描边匹配 16px/20px 侧栏图标笔画粗细）替换旧版点阵图标，颜色完全继承 Hermes Portal 侧栏主题色（`--portal-nav-ink` / `--portal-nav-ink-active`）。

## 质量约束与总结沉淀（v0.9.1）

- **三条质量规则**：在保留 T3 Code 原生 `delegate_task` 编排骨架（引擎/模型核对、无父历史、禁明文密钥、防套娃）的基础上，补充了 **显式输出语言与格式**、**可验证汇报**（改文件/跑命令/外部写入须附路径、退出码或 ID，主 Agent 视“已完成”为自述并按需核验）、**越权边界**（不可逆或对外发布动作默认先汇报由主 Agent 确认）。
- **反哺沉淀轻引导**：复杂排错/探索任务可要求子 Agent 末尾附一句「关键发现 / 踩坑点」，主 Agent 收到结果后按需用 `local_t3_read` 补看并沉淀到 `memory` 或 `skill_manage`。
- **详情页「总结沉淀」按钮**：位于子 Agent 详情页底部操作栏（`@点名` 右侧）。点击后会将只读复盘提示词填入 Hermes 主对话输入框（若当前在 `/t3agents` 全屏控制台会自动返回主对话后再填入），发送时中间件会附带隐藏 `[t3agents-distill]` 指引，确保主 Agent 仅调用 `local_t3_read` 复盘提炼、不会误向子 Agent 发消息或派发新线程。

## 点阵图标、智能命名、Portal 风格与零配置（v0.9.0）

- **零手动 MCP 配置（即装即用）**：只要本机安装了 T3 Code CLI，插件会自动通过 `t3 auth session issue`（`--subject mcp-client`）签发并管理 30 天本地访问令牌，到期前 24 小时或遇 401 自动续签；引导卡新增「一键启动并连接」按钮（`POST /service/ensure`）。兼容旧版 `T3-code-cli` OAuth 令牌作为回退。
- **像素点阵 `T₃` 图标**：替换为更小巧精致的 8×8 像素点阵（`2×2` 方点、`viewBox="0 0 35 35"`，四周留白充裕），呈现大写 `T` 与右下角角标 `3`。
- **任务描述自动命名**：新建子 Agent 别名改为根据任务自动生成简短英文短横线别名（如 `comm-test`、`fix-login-err`，自动过滤模型/引擎噪声词，冲突时自动追加 `-2`、`-3`）；无有效关键词时回退为引擎缩写（如 `agy-1` 而非 `antigravity-1`）。
- **Hermes Portal 原生 UI 风格与安全 Markdown**：全面采用 `--portal-*` 表面/字体/圆角/阴影/高对比按钮 token（附带 `--ui-*` fallback），对齐 Hermes Agent 桌面端视觉；子 Agent 回复气泡新增轻量安全 Markdown 渲染（支持粗体、行内代码、代码块、引用、列表、`t3-thread://` 链接，不使用 `dangerouslySetInnerHTML`）。
- **编排指引对齐 T3 原生规范**：补充 T3 Code 原生 `delegate_task` 约束——明确子 Agent 无父对话历史（须在 `message` 中提供完整上下文）且严禁包含明文密钥/密码/令牌。

## 界面修复、像素风图标与统一命名（v0.8.0）

- **全局控制台修复**：重写左侧列表样式（消除 Tailwind v4 下的居中溢出与横向滚动条），新增左上角返回按钮与空状态「返回主对话」入口（支持 `Escape` 退出），并将 `No project` 统一显示为 `默认工作区`。
- **过滤二级子 Agent**：在「切换」菜单、右下角浮层、控制台主列表与 `@t3:` 补全中仅展示顶层子 Agent；二级子 Agent 统一在其所属父子 Agent 详情页底部的 `二级子 Agent (N)` 折叠区展示与进入。
- **底部输入区与配置胶囊**：收紧 `.t3l-composer-wrap` 底部留白使输入框自然贴底；放宽 `.t3l-cfg-trigger` 高度与 `line-height: 1.4` 防止引擎/模型/思考等级文字上下裁切。
- **像素风 `T3` 图标与 `T3Agents` 命名**：新增 16×16 像素风大写 `T` + 右下角角标 `3` 图标（覆盖左侧导航栏、输入框入口、控制台标题与空状态）；插件显示名称统一为 `T3Agents`（保持内部插件 ID `t3agents`、路由 `/t3agents` 与指令 `::t3agents` 兼容）。

## 主 Agent 编排、快捷切换与工作区绑定（v0.7.0）

- **主 Agent 先写提示词再派发**：在 Hermes Desktop 中输入 `/t3-agy`、`/t3-pi`、`/t3 <缩写|别名|任务>` 或 `@t3-...` 时，插件通过 `composer.middleware` 拦截并附带隐藏编排指引（`agentNote`），由当前会话主 Agent 先解析引擎/模型/思考等级（支持模型唯一简称与 Antigravity `thought_level`）、编写自包含的任务提示词并默认附加“不要再创建子 Agent”的约束，再调用 `local_t3_dispatch` 派发，避免原始口语被直接透传到 T3 Code。`/t3`、`/t3 list`、`/t3 help` 仍保持即时输出。
- **查看页内一键切换子 Agent**：在子 Agent 抽屉与控制台详情页顶栏新增 **「切换」** 下拉菜单，支持按 **全部 / 本会话 / 同项目** 筛选与分组（超过 6 条自动显示搜索框），在抽屉内切换时原地替换当前视图而不堆积返回栈。
- **自动绑定项目与工作区**：派发新子 Agent 时若未显式传入 `workspace`，自动按 **当前会话所属 Hermes 项目 → 会话 `cwd`（位于项目内则提升至项目根）→ `T3AGENTS_DEFAULT_WORKSPACE` → `terminal.cwd` → 用户主目录（Hermes 默认工作区）** 匹配或创建本地 T3 项目，不再落入 `No project` 临时区。

## 自动检测本机 CLI（v0.6.0）

- 启动 Hermes 时，`t3agents` 会自动扫描本机已安装的 CLI（`pi`、`agy`、`claude`、`codex`、`opencode` 等）并写入本地 T3 Code 的 `~/.t3/userdata/settings.json`（`providerInstances`，支持 `T3CODE_HOME` / `T3AGENTS_SETTINGS_FILE` 覆盖）自动启用，无需手动在 T3 设置页添加。扫描仅使用文件系统与 `shutil.which`（不启动子进程），并会合并 Windows 注册表中的 PATH，新装 CLI 无需重启系统。
- **尊重手动禁用**：已存在且 `enabled: false` 的 Provider 绝不会被自动改回启用。
- **手动重新扫描**：`local_t3_providers(rescan=True)`、`POST /providers/scan`，或 `GET /providers?rescan=true`（`GET /providers` 与 `POST /providers/scan` 会返回 `installedAgents` / `installedDrivers` / `newlyEnabled` / `settingsUrl`）。
- **Provider 状态**：每个 Provider 新增 `installed`、`binaryPath`、`statusCode`（`ready` / `needs_auth` / `disabled_installed` / `not_installed` / `unavailable`）、`statusLabel`（如 `已就绪` / `已安装 · 待登录` / `已安装 · 已禁用` / `未安装` / `未就绪`）与 `setupHint`。
- **Antigravity 首次需在 T3 设置页独立登录**：`agy` CLI 已安装并自动启用后，若尚未在 T3 Code 内完成独立登录，T3 会返回 `Provider is not authenticated` 且暂无模型（`statusCode="needs_auth"`）。请打开 `http://127.0.0.1:3773/settings/providers` 点击 **Sign in** 完成登录（也可运行 `agy acp --login`）；登录后模型列表自动加载，`/t3-agy` 无需重启 Hermes 即可使用。
- **未安装的 Agent**（如本机没有 `codex` / `claude`）`statusCode="not_installed"`，不会注册 `/t3-<abbr>` 斜杠命令。

## 统一入口速查（`@t3` / `/t3`）

### 派发新子 Agent（`@t3-<abbr>` / `/t3-<abbr>` / `/t3 <abbr>`）

- 消息中输入 `@t3-<abbr> <任务>`（如 `@t3-pi 帮我检查测试`、`@t3-cc 重构这个模块`、`@t3-codex 修复单测`、`@t3-agy 看看依赖`）。
- 或使用斜杠命令：`/t3-<abbr> <任务>`、`/t3 <abbr> <任务>`。
- `/t3 list` 列出当前设备已就绪 Agent（含 `@t3-<abbr>` / `/t3-<abbr>` 与默认模型、思考等级）与活跃子 Agent。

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

> **仅支持当前设备已就绪的 Agent**：未安装 / 未启用（`constraints` 非空或 `models` 为空）的 Agent 无法派发，会返回 400 并附带 `availableAgents` 与 `constraints` 原因，不会静默回退到其他 Agent。

### 复用已有子 Agent（`@t3:<alias>` / `/t3 :<alias>`）

- 输入 `@t3:<alias>`（如 `@t3:pi-check`）或 `/t3 :<alias> <任务>` 续聊已有子 Agent，不会新建重复线程。
- 兼容 Hermes Desktop 前端 chip 把目标序列化成 `@t3:@t3:<alias>` 或带反引号 `` `@t3:<alias>` `` 的格式，解析时会自动剥离重复前缀与反引号。
- 快捷斜杠：`/t3 :<alias> <任务>`、`/t3 @t3:<alias> <任务>`。

## 模型与思考等级

- **T3 契约**：思考等级是模型级 `options`（如 Pi 的 `thinking`，Claude 的 `effort`），不是顶层字段；`t3_thread_launch` 与 `t3_thread_configure` 的 `modelSelection` 为 `{instanceId, model, options?}`。
- **派发时指定**：`local_t3_dispatch(agent="pi", model="magpie/group/deepseek-v4.1-flash", thinking_level="high")`（兼容 `thinkingLevel` / `effort` / `reasoning_effort`）。同义词自动归一：`normal`/`mid`/`med` → `medium`、`none`/`disabled` → `off`、`extra-high` → `xhigh`、`ultra` → `ultrathink`。
- **查看/调整已有子 Agent**：`local_t3_configure(target="@t3:<alias>")` 只读查看当前配置；`local_t3_configure(target="@t3:<alias>", model="...", thinking_level="high")` 或 `agent="cc"` 修改；`options={"fastMode": true}` 与现有 `modelSelection.options` 合并（保留 `ultracode` / `fastMode` 等键）；`thinking_level=""` 或 `null` 清除 thinking key 恢复模型默认。
- **人工配置严格校验**：`local_t3_configure` / `POST /thread/configure` 遇到不支持的思考等级或模型直接返回 400 并列出可选值，不静默回退。
- **默认选择与派发回退**：未指定 Agent 时优先已就绪的 `pi`，否则取首个已就绪 Agent；默认模型优先 `pi` 的 `magpie/group/deepseek-v4.1-flash`，否则 favorite / 首个非 `default` 模型；默认运行模式 `full-access`（不支持时取 `runtimeModes[0]`）。派发时若指定的模型/思考等级/运行模式不被支持会回退到默认值，并在返回的 `fallbackNotices`（`{code, field, requested, applied, message}`）中说明；若模型不在短名单且 `omittedModels > 0` 则透传给 T3 校验。**收到 `fallbackNotices` 时必须在回复中明确告知用户已回退。**

## 日常使用速查

- **右下角入口**：点击右下角「t3agents」面板查看活跃子 Agent、状态与过期情况。
- **内联卡片**：派发或复用后回复中会出现 `::t3agents{id="..." alias="..."}` 内联卡片（旧对话里的 `::t3-local` 卡片仍兼容渲染）。
- **原地抽屉**：点击内联卡片即可打开原地抽屉，查看回复、折叠步骤、子线程与待处理请求，并继续对话/中断/调整模型与思考等级。
- **过期清理**：默认 7 天未活跃视为过期，可清理归档；也可按 30 天等 TTL 参数执行 `local_t3_cleanup(older_than_days=30)`。

## 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `HERMES_HOME` | Windows `%LOCALAPPDATA%\hermes`，其他 `~/.hermes` | 插件数据与 MCP 令牌根目录 |
| `T3AGENTS_MCP_URL`（兼容 `T3_LOCAL_MCP_URL`） | `http://127.0.0.1:3773/mcp` | 本地 T3 MCP 端点 |
| `T3AGENTS_WEB_URL`（兼容 `T3_LOCAL_WEB_URL`） | `http://127.0.0.1:3773` | 本地 T3 Web 地址（抽屉链接） |

## 常见问题排查

- **`/state` 返回 `setupHints`**：按提示逐条执行即可（服务未安装 → 令牌过期 → 无法连接 → 未启用 Provider）。
- **Windows 下 Pi 启动失败**：Pi 需使用非 WindowsApps 路径的 Git Bash（例如 `C:\Program Files\Git\bin\bash.exe` 对应安装），不要指向 Microsoft Store 的 `WindowsApps` 别名。
- **令牌 30 天到期**：本机已安装 `t3` CLI 时会在剩余不足 24 小时或收到 401 时自动续签，无需手动操作；也可在引导卡点击「一键启动并连接」。
- **连接失败**：确认 `t3 service status` 正常，且本地 T3 监听 `127.0.0.1:3773`。
- **桌面端未显示面板**：确认 `hermes plugins enable t3agents` 已执行，并在 Hermes Market → 插件 中打开桌面端开关。
- **在 T3 打开时浏览器出现配对页（`Pair with this environment`）**：插件已内置**自动配对与 30 天过期检测**。点击「在 T3 打开」或「前往 T3 登录」时，若检测到本机浏览器尚未配对、或 30 天滑动会话已过期/不足 24 小时，插件会自动调用 `t3 auth pairing create` 生成一次性配对链接并打开浏览器自动登录，随后自动跳转到目标页面。若你切换了浏览器或手动清除了 Cookie，按住 **`Shift` 并点击「在 T3 打开」** 即可强制重新配对；也可以在终端手工运行 `t3 pair` 获取链接。
