/**
 * T3Agents — Hermes Desktop plugin (local T3 Code sub-agents such as Pi).
 *
 * Registered surfaces:
 *  - composer.atCompletions : @t3:alias / @t3-<abbr> completion
 *  - composer.actions       : entry capsule button + popover panel
 *  - transcript.directives  : inline ::t3agents / ::t3-local status cards
 *  - chat.overlay           : in-place right-side drawer
 *  - routes                 : /t3agents management console
 *  - sidebar.nav            : left navigation entry
 *  - palette                : command palette shortcut
 */
import { Codicon, Popover, PopoverContent, PopoverTrigger, cn, host, usePluginI18n, useValue } from '@hermes/plugin-sdk'
import { Fragment, jsx, jsxs } from 'react/jsx-runtime'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'

// ---------------------------------------------------------------------------
// Pure logic (no SDK/DOM dependencies; covered by node tests)
// ---------------------------------------------------------------------------
// PURE_LOGIC_START
const PLUGIN_ID = 't3agents'
const T3AGENTS_ICON_VIEWBOX = '0 0 40 40'
const T3AGENTS_ICON_PATH = 'M3 3h28v2h-28zM3 5h4v2h-4zM16 5h2v24h-2zM27 5h4v2h-4zM3 7h2v4h-2zM29 7h2v4h-2zM29 21h6v2h-6zM27 23h2v2h-2zM35 23h2v4h-2zM31 27h4v2h-4zM14 29h6v2h-6zM35 29h2v6h-2zM12 31h10v2h-10zM27 33h2v2h-2zM29 35h6v2h-6z'

const EN_MESSAGES = {
  'status.running': 'Running',
  'status.preparing': 'Preparing',
  'status.queued': 'Queued',
  'status.starting': 'Starting',
  'status.waiting': 'Waiting for input',
  'status.completed': 'Completed',
  'status.idle': 'Idle',
  'status.ready': 'Ready',
  'status.failed': 'Failed',
  'status.interrupted': 'Interrupted',
  'status.error': 'Error',
  'status.cancelled': 'Cancelled',
  'status.archived': 'Archived',
  'status.unknown': 'Unknown',
  'common.cancel': 'Cancel',
  'common.close': 'Close',
  'common.save': 'Save',
  'common.saving': 'Saving...',
  'common.refresh': 'Refresh',
  'common.retry': 'Retry',
  'common.back': 'Back',
  'common.loading': 'Loading...',
  'common.copy': 'Copy',
  'common.collapse': 'Collapse',
  'common.expand': 'Expand',
  'common.confirm': 'Confirm',
  'common.enabled': 'Enabled',
  'common.disabled': 'Disabled',
  'common.on': 'On',
  'common.off': 'Off',
  'common.unknown': 'Unknown',
  'brand.name': 'T3Agents',
  'brand.entryTitle': 'T3Agents (mention @t3, create, view drawer)',
  'brand.consoleTitle': 'Open T3Agents console',
  'brand.distillHint': 'Run read-only distillation in the main chat immediately',
  'brand.applyHint': 'Fill the main composer with an explicit confirmation to write proposed memory/skill updates',
  'panel.new': 'New',
  'panel.hideNew': 'Hide form',
  'panel.cleanup': 'Clean expired',
  'panel.cleaning': 'Cleaning...',
  'panel.tab_current': 'Current session',
  'panel.tab_current_n': n => `Current session (${n})`,
  'panel.tab_project_n': n => `Project (${n})`,
  'panel.tab_agent_n': n => `Agent (${n})`,
  'panel.tab_all_n': n => `All (${n})`,
  'panel.tab_expired_n': n => `Expired (${n})`,
  'panel.empty_session': 'No sub-agent is bound to this conversation yet. Use New or mention @t3 in the composer.',
  'panel.empty_project': 'This session is not in a project folder, or there are no active sub-agents in this project.',
  'panel.empty_agent': 'No active sub-agents under this agent.',
  'panel.empty_other': 'No matching T3Agents sub-agents.',
  'panel.mention': 'Mention',
  'panel.archive': 'Archive',
  'panel.delete': 'Delete',
  'panel.view': 'View',
  'panel.archiving': 'Archiving...',
  'panel.deleting': 'Deleting...',
  'panel.mention_title': alias => `Mention @t3:${alias} (insert into main composer)`,
  'panel.archive_title': 'Archive this thread',
  'panel.delete_title': 'Delete this thread from T3',
  'panel.delete_confirm': alias => `Delete sub-agent @t3:${alias} permanently from T3 Code?`,
  'panel.view_title': 'View conversation',
  'panel.badge_needs_setup': 'Setup needed',
  'panel.ttl_label': ttl => `TTL ${ttl}d`,
  'panel.quick_panel': 'Open quick panel',
  'panel.sec_approval': 'Needs approval',
  'panel.sec_running': 'Running',
  'panel.sec_completed': 'Completed',
  'setup.title': 'Local T3 environment is not ready',
  'setup.issue_default': 'Local T3 service is not ready',
  'setup.no_providers': 'No ready local engine detected (such as Pi)',
  'setup.open_console': 'Open T3 console',
  'setup.rescan': 'Rescan',
  'setup.scanning': 'Checking...',
  'setup.connect': 'Start & Connect',
  'setup.connecting': 'Connecting...',
  'setup.hint_default_1': 'When T3 Code CLI is installed, Start & Connect starts the service, issues a scoped local token, and connects automatically.',
  'setup.hint_default_2': 'If T3 Code CLI is not installed yet, install it from t3.codes and click Rescan.',
  'hint.install_t3': 'Install T3 Code CLI from https://t3.codes.',
  'hint.start_service': 'Run `t3 service install` and retry.',
  'hint.service_not_running': 'Local T3 Code CLI found, but the background service is not running.',
  'hint.start_and_connect': 'Click Start & Connect to start the service and authenticate automatically.',
  'hint.token_missing': 'No local T3 token yet; click Start & Connect to issue one.',
  'hint.service_unreachable': 'Unable to reach the local T3 service; check `t3 service status`.',
  'hint.no_ready_providers': 'No ready local agent CLI yet. Open T3 provider settings and sign in or enable one.',
  'hint.pending_cli_enable': drivers => `Detected local CLIs not enabled in T3: ${drivers}. Click Scan CLIs, then confirm Enable.`,
  'hint.token_expiring': days => `T3 token expires in about ${days} days.`,
  'hint.invalid_endpoint': 'The configured T3 endpoint is not a valid loopback URL.',
  'launch.title': 'New T3Agents sub-agent',
  'launch.workspace': 'Workspace',
  'launch.workspace_placeholder': 'Defaults to the current session workspace',
  'launch.engine': 'Local engine',
  'launch.engine_auto': 'Auto (Pi if ready)',
  'launch.model': 'Model',
  'launch.model_placeholder': 'Default model',
  'launch.thinking': 'Thinking level (optional)',
  'launch.thinking_default': 'Default',
  'launch.thinking_default_named': name => `Default (${name})`,
  'launch.thinking_unsupported': 'This model does not support thinking level selection',
  'launch.runtime_mode': 'Runtime mode',
  'launch.runtime_mode_default': 'Default (profile setting)',
  'launch.runtime_mode_safe_only': 'Default (this engine only offers elevated runtime modes)',
  'launch.full_access_warning': 'Full-access grants broad local execution permissions; new sub-agents default to approval-required, and you can change the default in plugin settings or pick another mode for each launch.',
  'launch.full_access_confirm': 'I understand this grants full local access and I explicitly choose it for this launch.',
  'launch.alias': 'Alias (optional, used for @t3:alias)',
  'launch.alias_placeholder': 'Optional; derived from the task when left empty',
  'launch.prompt': 'Task prompt',
  'launch.prompt_placeholder': 'Describe the task for the sub-agent... (Ctrl+Enter to launch)',
  'launch.submit': 'Launch and open drawer',
  'launch.submitting': 'Launching...',
  'launch.badges': 'Badges',
  'detail.loading': 'Loading T3Agents conversation...',
  'detail.empty': 'No messages yet',
  'detail.pending_n': n => `${n} pending request(s) awaiting confirmation`,
  'detail.load_earlier': n => `Load earlier messages (${n})`,
  'detail.loading_earlier': 'Loading earlier messages...',
  'detail.children_n': n => `Child sub-agents (${n})`,
  'detail.bind_bound': 'Bound',
  'detail.bind_unbound': 'Bind current chat',
  'detail.bound_ok': alias => `Bound @t3:${alias} to the current conversation`,
  'detail.unbound_ok': 'Unbound from the current conversation',
  'detail.no_session_bind': 'No focused Hermes conversation; cannot bind',
  'detail.mention': 'Mention',
  'detail.distill': 'Distill',
  'detail.apply_proposals': 'Apply proposals',
  'detail.composer_placeholder': 'Send a message to this T3Agents sub-agent... (Enter sends, Shift+Enter newline)',
  'detail.stop': 'Stop',
  'detail.stopped': 'Stop requested',
  'detail.stop_failed': 'Stop failed',
  'detail.refresh': 'Refresh conversation',
  'detail.close_drawer': 'Close drawer',
  'detail.back': 'Back',
  'detail.open_t3': 'Open in T3',
  'detail.rename_title': alias => `Click to rename alias (${alias})`,
  'detail.rounds_n': n => `${n} rounds`,
  'detail.project_fallback': 'Local project',
  'detail.alias_conflict_hint': 'Alias is already in use or invalid',
  'detail.rename_ok': alias => `Renamed to @t3:${alias}`,
  'detail.rename_failed': 'Rename failed',
  'detail.send_failed': 'Send failed',
  'detail.distill_filled': 'Read-only review prompt inserted into the main composer. Review it and press Send.',
  'detail.distill_started': 'Started distillation in the main chat.',
  'detail.apply_filled': 'Explicit confirmation prompt inserted into the main composer. Review it and press Send to write proposals.',
  'detail.cfg_title': 'Model, thinking & permissions',
  'detail.cfg_open_title': 'Adjust engine, model, thinking level, and runtime permissions',
  'detail.cfg_runtime_mode': 'Runtime mode',
  'detail.cfg_elevated_warning': 'This thread runs in an elevated mode (full-access).',
  'detail.cfg_updated': 'Model, thinking, and runtime mode updated',
  'detail.cfg_update_failed': 'Update failed',
  'group.agent_fallback': 'Hermes',
  'group.unnamed_session': 'Unnamed session',
  'group.unassigned_session': 'Unbound session',
  'toolbar.sync_refresh': 'Refresh & sync',
  'toolbar.syncing': 'Refreshing...',
  'toolbar.synced': 'Refreshed threads, CLIs, and models',
  'models.updated': 'Model catalog changed; selections were reconciled.',
  'models.refresh': 'Refresh models',
  'models.refreshing': 'Refreshing...',
  'models.refreshed': 'Model list refreshed',
  'models.refresh_unavailable': 'T3 did not expose an RPC model refresh. Restart the T3 service explicitly if models are still stale.',
  'models.restart_t3': 'Restart T3',
  'models.restart_confirm': 'Restart the local T3 service now? Running sub-agents may be interrupted.',
  'models.restarted': 'T3 service restarted',
  'cli.scan': 'Scan CLIs',
  'cli.scanning': 'Scanning...',
  'cli.scan_done': n => `Detected ${n} installed CLI(s)`,
  'cli.scan_failed': 'CLI scan failed',
  'cli.pending_title': n => `${n} detected CLI(s) not enabled in T3`,
  'cli.enable_button': 'Enable in T3 settings...',
  'cli.enable_confirm': drivers => `Write these detected CLIs into ~/.t3/userdata/settings.json providerInstances? Affects local T3 across agents on this machine.\n\n${drivers}`,
  'cli.enabled_ok': list => `Enabled in T3: ${list}`,
  'cli.enable_failed': 'Failed to update T3 settings',
  'scan.summary': (installed, ready, enabled) => `Found ${installed} CLI(s), ${ready} ready${enabled && enabled.length ? `, enabled: ${enabled.join(', ')}` : ''}`,
  'switcher.title': 'Switch to another sub-agent in this session or project',
  'switcher.all_n': n => `All (${n})`,
  'switcher.session_n': n => `This session (${n})`,
  'switcher.project_n': n => `This project (${n})`,
  'switcher.search': 'Search alias, title, or project...',
  'switcher.empty': 'No matching sub-agents',
  'switcher.empty_group': 'No other sub-agents in this scope',
  'switcher.group_session': 'This session',
  'switcher.group_project': 'This project',
  'switcher.group_other': 'Other active',
  'switcher.button': n => (n > 1 ? `Switch (${n})` : 'Switch'),
  'console.title': 'T3Agents console',
  'console.description': 'Browse, clean up, and chat with all T3Agents (Pi, Antigravity, and more) by project, or mention @t3:alias in the main chat.',
  'console.new': '+ New T3Agents',
  'console.back': 'Back to main chat',
  'console.search': 'Search alias, title, or project...',
  'console.filter_active': 'Active',
  'console.filter_expired': 'Expired',
  'console.filter_archived': 'Archived',
  'console.filter_all': 'All',
  'console.empty': 'No matching T3Agents',
  'console.loading': 'Connecting to local T3 service...',
  'console.bound': 'Bound',
  'console.children_n': n => `${n} children`,
  'console.profile_label': profile => `Agent profile: ${profile}`,
  'console.disable_profile': 'Disable for this agent',
  'console.enable_profile': 'Enable for this agent',
  'console.confirm_disable': 'Disable T3Agents for this agent profile? Tool calls and panel actions will be blocked for this profile only.',
  'console.profile_disabled_ok': 'T3Agents disabled for this agent profile',
  'console.profile_enabled_ok': 'T3Agents enabled for this agent profile',
  'console.profile_update_failed': 'Failed to update profile setting',
  'console.allow_full_access_off': 'Allow full-access: Off',
  'console.allow_full_access_on': 'Allow full-access: On',
  'console.confirm_enable_full': 'Allow full-access mode to be selected for this agent profile? It still requires per-launch confirmation.',
  'console.full_access_updated': 'Full-access profile setting updated',
  'console.settings_title': 'Profile and CLI tools',
  'not_enabled.title': 'T3Agents is not enabled for this agent',
  'not_enabled.desc': profile => `The host has not enabled this plugin for agent profile "${profile}". Enable it in Settings → Plugins for this agent, or run: hermes plugins enable t3agents -p <profile>`,
  'disabled.title': 'T3Agents is disabled for this agent profile',
  'disabled.desc': 'Re-enable T3Agents for this profile to use its tools and panel.',
  'notify.success': 'Success',
  'notify.error': 'Error',
  'notify.info': 'Info',
  'notify.warning': 'Warning',
  'error.unknown': 'Unexpected error',
  'error.profile_disabled': 'T3Agents is disabled for this agent profile.',
  'error.elevated_mode_requires_opt_in': 'Selected runtime mode is not supported by this engine.',
  'error.not_found': 'Resource not found.',
  'error.invalid_endpoint': 'Only loopback http(s) endpoints are allowed.',
  'error.confirm_required': 'Explicit confirmation is required.',
  'error.confirm_restart_required': 'Restarting the T3 service requires explicit confirmation.',
  'error.agent_not_found': 'The requested local agent was not found.',
  'error.agent_not_ready': 'The requested local agent is not ready.',
  'error.agent_needs_auth': 'The requested local agent needs sign-in in T3.',
  'error.t3_cli_missing': 'Local t3 CLI was not found. Install it from https://t3.codes or set T3AGENTS_TOKEN.',
  'error.token_missing': 'No local T3 token yet; retry or set T3AGENTS_TOKEN.',
  'error.token_issue_failed': 'Failed to issue a local T3 token.',
  'error.t3_unreachable': 'Unable to reach the local T3 service.',
  'error.target_not_found': 'The requested sub-agent was not found.',
  'error.target_ambiguous': 'The target matches multiple sub-agents; use a longer alias or threadId.',
  'error.thread_archived': 'This sub-agent is archived; unarchive it before reuse.',
  'error.invalid_request': 'Invalid request.',
  'error.invalid_profile_setting': 'Invalid profile setting.',
  'error.limit_applied': 'Some read limits were clamped to T3 maximums.',
  'confirm.ovs': 'Confirm',
  'detail.send': 'Send',
  'detail.sending': 'Sending...',
  'time.seconds': n => `${n}s ago`,
  'time.minutes': n => `${n}m ago`,
  'time.hours': n => `${n}h ago`,
  'time.days': n => `${n}d ago`,
  'approval.pending_badge': 'Pending approval',
  'approval.pending_tooltip': n => `${n} sub-agent approval(s) waiting`,
  'approval.approve': 'Approve',
  'approval.decline': 'Deny',
  'approval.submitting': 'Submitting...',
  'approval.approved': 'Approval sent',
  'approval.declined': 'Request denied',
  'approval.notify_title': 'T3Agents approval required',
  'approval.notify_body': (alias, summary) => `@t3:${alias}: ${summary}`,
  'directive.approval_title': 'Approval required',
  'directive.allow_once': 'Allow once',
  'directive.allow_session': 'Allow for session',
  'directive.deny': 'Deny',
  'directive.approval_handled': 'Handled',
  'directive.batch_finished': (alias, done, total) => `@t3:${alias} finished (${done}/${total})`,
  'directive.batch_progress': (alias, done, total) => `@t3:${alias} running (${done}/${total})`,
  'notice.completed_title': 'T3Agents sub-agent finished',
  'notice.completed_body': (alias, text) => `@t3:${alias}: ${text}`,
  'notice.batch_title': 'T3Agents batch finished',
  'notice.batch_body': (alias, text) => `@t3:${alias}: ${text}`,
  'notice.generic_title': 'T3Agents update',
  'notice.generic_body': (alias, text) => `@t3:${alias}: ${text}`,
}

const ZH_MESSAGES = {
  'status.running': '运行中',
  'status.preparing': '准备中',
  'status.queued': '排队中',
  'status.starting': '启动中',
  'status.waiting': '等待输入',
  'status.completed': '已完成',
  'status.idle': '空闲',
  'status.ready': '就绪',
  'status.failed': '失败',
  'status.interrupted': '已中断',
  'status.error': '错误',
  'status.cancelled': '已取消',
  'status.archived': '已归档',
  'status.unknown': '未知',
  'common.cancel': '取消',
  'common.close': '关闭',
  'common.save': '保存',
  'common.saving': '保存中…',
  'common.refresh': '刷新',
  'common.retry': '重试',
  'common.back': '返回',
  'common.loading': '加载中…',
  'common.copy': '复制',
  'common.collapse': '收起',
  'common.expand': '展开',
  'common.confirm': '确认',
  'common.enabled': '已启用',
  'common.disabled': '已禁用',
  'common.on': '开',
  'common.off': '关',
  'common.unknown': '未知',
  'brand.name': 'T3Agents',
  'brand.entryTitle': 'T3Agents（@t3 点名复用 / 新建 / 查看抽屉）',
  'brand.consoleTitle': '打开 T3Agents 控制台',
  'brand.distillHint': '直接在主对话中运行只读总结沉淀',
  'brand.applyHint': '在主输入框填入显式确认提示词，以写入建议的记忆/技能更新',
  'panel.new': '新建',
  'panel.hideNew': '收起',
  'panel.cleanup': '清理过期',
  'panel.cleaning': '清理中…',
  'panel.tab_current': '当前会话',
  'panel.tab_current_n': n => `当前会话 (${n})`,
  'panel.tab_project_n': n => `项目 (${n})`,
  'panel.tab_agent_n': n => `智能体 (${n})`,
  'panel.tab_all_n': n => `全部 (${n})`,
  'panel.tab_expired_n': n => `已过期 (${n})`,
  'panel.empty_session': '当前会话尚未绑定 T3Agents 子 Agent，可点「新建」或在主输入框输入 @t3。',
  'panel.empty_project': '当前会话未关联项目文件夹，或该项目下暂无活跃子 Agent。',
  'panel.empty_agent': '当前智能体下暂无活跃子 Agent。',
  'panel.empty_other': '暂无匹配的 T3Agents 子 Agent。',
  'panel.mention': '点名',
  'panel.archive': '归档',
  'panel.delete': '删除',
  'panel.view': '查看',
  'panel.archiving': '归档中…',
  'panel.deleting': '删除中…',
  'panel.mention_title': alias => `点名 @t3:${alias}（插入主输入框）`,
  'panel.archive_title': '归档该线程',
  'panel.delete_title': '从 T3 中永久删除该对话',
  'panel.delete_confirm': alias => `确定从 T3 Code 中永久删除子 Agent @t3:${alias} 吗？`,
  'panel.view_title': '查看对话',
  'panel.badge_needs_setup': '需配置',
  'panel.ttl_label': ttl => `TTL ${ttl}天`,
  'panel.quick_panel': '打开快捷面板',
  'panel.sec_approval': '需要审批',
  'panel.sec_running': '正在运行',
  'panel.sec_completed': '已完成',
  'setup.title': '本地 T3 环境尚未就绪',
  'setup.issue_default': '本地 T3 服务未就绪',
  'setup.no_providers': '未检测到已就绪的本地引擎（如 Pi）',
  'setup.open_console': '打开 T3 控制台',
  'setup.rescan': '重新检测',
  'setup.scanning': '检测中…',
  'setup.connect': '一键启动并连接',
  'setup.connecting': '连接中…',
  'setup.hint_default_1': '只要已安装 T3 Code CLI，点击「一键启动并连接」即可自动启动服务、签发本地受限令牌并连接。',
  'setup.hint_default_2': '若尚未安装 T3 Code CLI，请先从 t3.codes 安装后点击「重新检测」。',
  'hint.install_t3': '请先从 https://t3.codes 安装 T3 Code CLI。',
  'hint.start_service': '请运行 `t3 service install` 后重试。',
  'hint.service_not_running': '已检测到本地 T3 Code CLI，但后台服务尚未运行。',
  'hint.start_and_connect': '点击「一键启动并连接」即可启动服务并自动完成鉴权。',
  'hint.token_missing': '尚未生成本地 T3 访问令牌，点击「一键启动并连接」即可签发。',
  'hint.service_unreachable': '无法连接本地 T3 服务，请检查 `t3 service status`。',
  'hint.no_ready_providers': '尚无已就绪的本地 Agent CLI，请打开 T3 Provider 设置页登录或启用。',
  'hint.pending_cli_enable': drivers => `检测到尚未在 T3 启用的本地 CLI：${drivers}。点击「扫描 CLI」后再确认启用。`,
  'hint.token_expiring': days => `本地 T3 令牌剩余约 ${days} 天过期。`,
  'hint.invalid_endpoint': '配置的 T3 端点不是合法的回环地址 URL。',
  'launch.title': '新建 T3Agents 子 Agent',
  'launch.workspace': '工作目录',
  'launch.workspace_placeholder': '默认使用当前会话工作目录',
  'launch.engine': '本地引擎',
  'launch.engine_auto': '自动选择（优先 Pi）',
  'launch.model': '模型',
  'launch.model_placeholder': '默认模型',
  'launch.thinking': '思考等级（可选）',
  'launch.thinking_default': '默认',
  'launch.thinking_default_named': name => `默认 (${name})`,
  'launch.thinking_unsupported': '该模型不支持调整思考等级',
  'launch.runtime_mode': '运行模式',
  'launch.runtime_mode_default': '默认（跟随配置）',
  'launch.runtime_mode_safe_only': '默认（该引擎仅支持高权限模式）',
  'launch.full_access_warning': 'full-access 会授予较宽的本地执行权限；新建子 Agent 默认使用 approval-required，你可以在插件配置中更改默认值，或在每次新建时选择其他模式。',
  'launch.full_access_confirm': '我已了解 full-access 会授予完整本地访问权限，并明确为本次派发选择它。',
  'launch.alias': '别名（可选，用于 @t3:别名）',
  'launch.alias_placeholder': '可选，留空将按任务自动生成简短别名',
  'launch.prompt': '首条任务指令',
  'launch.prompt_placeholder': '描述要交给 T3Agents 执行的任务…（Ctrl+Enter 派发）',
  'launch.submit': '派发并打开抽屉',
  'launch.submitting': '派发中…',
  'launch.badges': '标记',
  'detail.loading': '正在加载 T3Agents 对话…',
  'detail.empty': '（暂无消息）',
  'detail.pending_n': n => `有 ${n} 个待处理请求 / 等待确认`,
  'detail.load_earlier': n => `加载更早消息 (${n})`,
  'detail.loading_earlier': '正在加载更早消息…',
  'detail.children_n': n => `二级子 Agent (${n})`,
  'detail.bind_bound': '已绑定',
  'detail.bind_unbound': '绑定当前对话',
  'detail.bound_ok': alias => `已绑定 @t3:${alias} 到当前对话`,
  'detail.unbound_ok': '已解除绑定',
  'detail.no_session_bind': '当前未聚焦具体 Hermes 对话，无法绑定',
  'detail.mention': '点名',
  'detail.distill': '总结沉淀',
  'detail.apply_proposals': '应用建议',
  'detail.composer_placeholder': '直接向该 T3Agents 发消息…（Enter 发送，Shift+Enter 换行）',
  'detail.stop': '停止',
  'detail.stopped': '已发送停止指令',
  'detail.stop_failed': '停止失败',
  'detail.refresh': '刷新对话',
  'detail.close_drawer': '关闭抽屉',
  'detail.back': '返回上一级',
  'detail.open_t3': '在 T3 打开',
  'detail.rename_title': alias => `点击修改别名 (${alias})`,
  'detail.rounds_n': n => `${n} 轮`,
  'detail.project_fallback': '本地项目',
  'detail.alias_conflict_hint': '别名已被占用或无效',
  'detail.rename_ok': alias => `已重命名为 @t3:${alias}`,
  'detail.rename_failed': '改名失败',
  'detail.send_failed': '发送失败',
  'detail.distill_filled': '已将只读复盘提示词填入主输入框，请检查后按发送键。',
  'detail.distill_started': '已在主对话中启动总结沉淀。',
  'detail.apply_filled': '已将显式确认提示词填入主输入框，请检查后按发送键写入建议。',
  'detail.cfg_title': '模型、思考与运行权限',
  'detail.cfg_open_title': '调整引擎、模型、思考等级与运行权限',
  'detail.cfg_runtime_mode': '运行模式',
  'detail.cfg_elevated_warning': '该线程正在使用高权限运行模式（full-access）。',
  'detail.cfg_updated': '已更新模型、思考等级与运行权限',
  'detail.cfg_update_failed': '更新失败',
  'group.agent_fallback': 'Hermes',
  'group.unnamed_session': '未命名会话',
  'group.unassigned_session': '未关联会话',
  'toolbar.sync_refresh': '刷新同步',
  'toolbar.syncing': '刷新中…',
  'toolbar.synced': '已刷新线程、CLI 与模型列表',
  'models.updated': '模型目录已变化，已校正当前选择。',
  'models.refresh': '刷新模型',
  'models.refreshing': '刷新中…',
  'models.refreshed': '模型列表已刷新',
  'models.refresh_unavailable': 'T3 未提供 RPC 模型刷新；若模型仍为旧列表，请显式重启 T3 服务。',
  'models.restart_t3': '重启 T3 服务',
  'models.restart_confirm': '立即重启本地 T3 服务？运行中的子 Agent 可能被中断。',
  'models.restarted': 'T3 服务已重启',
  'cli.scan': '扫描 CLI',
  'cli.scanning': '扫描中…',
  'cli.scan_done': n => `发现 ${n} 个已安装 CLI`,
  'cli.scan_failed': '扫描 CLI 失败',
  'cli.pending_title': n => `发现 ${n} 个尚未在 T3 启用的 CLI`,
  'cli.enable_button': '在 T3 设置中启用…',
  'cli.enable_confirm': drivers => `将以下检测到的 CLI 写入 ~/.t3/userdata/settings.json 的 providerInstances？会影响本机所有使用 T3 的智能体。\n\n${drivers}`,
  'cli.enabled_ok': list => `已在 T3 启用：${list}`,
  'cli.enable_failed': '更新 T3 设置失败',
  'scan.summary': (installed, ready, enabled) => `发现 ${installed} 个 CLI（${ready} 个已就绪${enabled && enabled.length ? `，已启用: ${enabled.join('、')}` : ''}）`,
  'switcher.title': '切换同会话或同项目下的其他子 Agent',
  'switcher.all_n': n => `全部 (${n})`,
  'switcher.session_n': n => `本会话 (${n})`,
  'switcher.project_n': n => `同项目 (${n})`,
  'switcher.search': '搜索别名、标题或项目…',
  'switcher.empty': '没有匹配的子 Agent',
  'switcher.empty_group': '当前分组暂无其他子 Agent',
  'switcher.group_session': '当前会话',
  'switcher.group_project': '同项目',
  'switcher.group_other': '其他活跃',
  'switcher.button': n => (n > 1 ? `切换 (${n})` : '切换'),
  'console.title': 'T3Agents 控制台',
  'console.description': '按项目查看、清理和直接对话所有 T3Agents（如 Pi / Antigravity），或在主对话中通过 @t3:别名 点名复用。',
  'console.new': '+ 新建 T3Agents',
  'console.back': '返回主对话',
  'console.search': '搜索别名、标题或项目…',
  'console.filter_active': '活跃',
  'console.filter_expired': '已过期',
  'console.filter_archived': '已归档',
  'console.filter_all': '全部',
  'console.empty': '暂无符合条件的 T3Agents',
  'console.loading': '正在连接本地 T3 服务…',
  'console.bound': '已绑定',
  'console.children_n': n => `${n} 子`,
  'console.profile_label': profile => `智能体配置：${profile}`,
  'console.disable_profile': '为此智能体关闭',
  'console.enable_profile': '为此智能体启用',
  'console.confirm_disable': '为此智能体配置关闭 T3Agents？仅影响当前配置的工具与面板操作。',
  'console.profile_disabled_ok': '已为此智能体配置关闭 T3Agents',
  'console.profile_enabled_ok': '已为此智能体配置启用 T3Agents',
  'console.profile_update_failed': '更新配置失败',
  'console.allow_full_access_off': '允许 full-access：关',
  'console.allow_full_access_on': '允许 full-access：开',
  'console.confirm_enable_full': '允许此智能体配置选择 full-access 模式？每次派发仍需显式确认。',
  'console.full_access_updated': 'full-access 配置已更新',
  'console.settings_title': '配置与 CLI 工具',
  'not_enabled.title': '当前智能体未启用 T3Agents',
  'not_enabled.desc': profile => `宿主尚未为智能体配置“${profile}”启用本插件。请在设置 → 插件中为此智能体启用，或运行：hermes plugins enable t3agents -p <profile>`,
  'disabled.title': '当前智能体配置已关闭 T3Agents',
  'disabled.desc': '重新为此配置启用 T3Agents 后即可使用工具与面板。',
  'notify.success': '成功',
  'notify.error': '错误',
  'notify.info': '提示',
  'notify.warning': '警告',
  'error.unknown': '发生未知错误',
  'error.profile_disabled': '当前智能体配置已关闭 T3Agents。',
  'error.elevated_mode_requires_opt_in': '所选运行模式不被当前引擎支持。',
  'error.not_found': '未找到资源。',
  'error.invalid_endpoint': '仅允许回环 http(s) 地址。',
  'error.confirm_required': '需要显式确认。',
  'error.confirm_restart_required': '重启 T3 服务需要显式确认。',
  'error.agent_not_found': '未找到指定的本地 Agent。',
  'error.agent_not_ready': '指定的本地 Agent 未就绪。',
  'error.agent_needs_auth': '指定的本地 Agent 需要在 T3 中登录。',
  'error.t3_cli_missing': '未找到本地 t3 CLI，请安装 https://t3.codes 或设置 T3AGENTS_TOKEN。',
  'error.token_missing': '尚无本地 T3 令牌，请重试或设置 T3AGENTS_TOKEN。',
  'error.token_issue_failed': '签发本地 T3 令牌失败。',
  'error.t3_unreachable': '无法连接本地 T3 服务。',
  'error.target_not_found': '未找到指定子 Agent。',
  'error.target_ambiguous': '目标匹配到多个子 Agent，请使用更长的别名或 threadId。',
  'error.thread_archived': '该子 Agent 已归档，请先取消归档再复用。',
  'error.invalid_request': '请求无效。',
  'error.invalid_profile_setting': '配置项无效。',
  'error.limit_applied': '部分读取上限已收敛到 T3 最大值。',
  'confirm.ovs': '确认',
  'detail.send': '发送',
  'detail.sending': '发送中…',
  'time.seconds': n => `${n}秒前`,
  'time.minutes': n => `${n}分钟前`,
  'time.hours': n => `${n}小时前`,
  'time.days': n => `${n}天前`,
  'approval.pending_badge': '待审批',
  'approval.pending_tooltip': n => `有 ${n} 项子 Agent 操作待审批`,
  'approval.approve': '允许',
  'approval.decline': '拒绝',
  'approval.submitting': '提交中…',
  'approval.approved': '已允许',
  'approval.declined': '已拒绝',
  'approval.notify_title': 'T3Agents 子 Agent 需要审批',
  'approval.notify_body': (alias, summary) => `@t3:${alias}：${summary}`,
  'directive.approval_title': '需要审批',
  'directive.allow_once': '仅本次允许',
  'directive.allow_session': '本会话内允许',
  'directive.deny': '拒绝',
  'directive.approval_handled': '已处理',
  'directive.batch_finished': (alias, done, total) => `@t3:${alias} 已完成 (${done}/${total})`,
  'directive.batch_progress': (alias, done, total) => `@t3:${alias} 进行中 (${done}/${total})`,
  'notice.completed_title': 'T3Agents 子 Agent 已完成',
  'notice.completed_body': (alias, text) => `@t3:${alias}：${text}`,
  'notice.batch_title': 'T3Agents 批次已完成',
  'notice.batch_body': (alias, text) => `@t3:${alias}：${text}`,
  'notice.generic_title': 'T3Agents 更新',
  'notice.generic_body': (alias, text) => `@t3:${alias}：${text}`,
}

function toNestedMessages(flat) {
  const nested = {}
  for (const [key, value] of Object.entries(flat || {})) {
    const parts = String(key).split('.')
    let node = nested
    for (let i = 0; i < parts.length - 1; i += 1) {
      const part = parts[i]
      if (!node[part] || typeof node[part] !== 'object') node[part] = {}
      node = node[part]
    }
    node[parts[parts.length - 1]] = value
  }
  return nested
}

const HOST_EN_MESSAGES = toNestedMessages(EN_MESSAGES)
const HOST_ZH_MESSAGES = toNestedMessages(ZH_MESSAGES)

const STATUS_COLORS = {
  running: 'var(--ui-accent)',
  preparing: 'var(--ui-accent)',
  queued: 'var(--ui-accent)',
  starting: 'var(--ui-accent)',
  waiting: 'var(--ui-status-warning, #e6b450)',
  completed: 'var(--ui-success, #3fb950)',
  idle: 'var(--ui-success, #3fb950)',
  ready: 'var(--ui-success, #3fb950)',
  failed: 'var(--ui-red, #e06c75)',
  interrupted: 'var(--ui-red, #e06c75)',
  error: 'var(--ui-red, #e06c75)',
  cancelled: 'var(--ui-text-quaternary)',
  archived: 'var(--ui-text-quaternary)',
}

const ACTIVE_STATUSES = new Set(['running', 'preparing', 'queued', 'starting', 'waiting'])
const RUNNING_PULSE_STATUSES = new Set(['running', 'preparing', 'queued', 'starting'])
const ELEVATED_MODES = new Set(['full-access', 'unrestricted', 'yolo', 'full_access'])
const TEMPLATE_LOCALE_KEYS = ['en', 'zh', 'zh-CN', 'zh-Hans']

function localeResourceKey(locale) {
  const raw = String(locale || 'en').trim().replace('_', '-').toLowerCase()
  if (raw === 'zh' || raw === 'zh-cn' || raw === 'zh-hans' || raw.startsWith('zh-cn') || raw.startsWith('zh-hans')) return 'zh'
  return 'en'
}

function translateForLocale(locale, key, ...args) {
  const res = localeResourceKey(locale)
  const dict = res === 'zh' ? ZH_MESSAGES : EN_MESSAGES
  let val = dict[key]
  if (val === undefined) val = EN_MESSAGES[key]
  if (val === undefined) return key
  return typeof val === 'function' ? String(val(...args)) : String(val)
}

function isElevatedMode(mode) {
  return ELEVATED_MODES.has(String(mode || '').trim().toLowerCase())
}

function isLoopbackUrl(rawUrl) {
  if (!rawUrl) return false
  try {
    const u = new URL(String(rawUrl))
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return false
    if (u.username || u.password) return false
    const host = String(u.hostname || '').toLowerCase().replace(/^\[|\]$/g, '')
    if (host === 'localhost') return true
    if (host === '::1') return true
    if (/^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(host)) {
      return host.split('.').every((part, idx) => idx === 0 || (Number(part) >= 0 && Number(part) <= 255))
    }
    return false
  } catch {
    return false
  }
}

function normalizePath(p) {
  return String(p || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
}

function isScratchPath(p) {
  const n = normalizePath(p)
  return Boolean(n && (n.endsWith('/.t3/scratch') || n.includes('/.t3/scratch/')))
}

function isSameProjectPath(thread, cwd) {
  if (!cwd || !thread?.workspaceRoot) return false
  if (isScratchPath(cwd) || isScratchPath(thread.workspaceRoot)) return false
  const a = normalizePath(cwd)
  const b = normalizePath(thread.workspaceRoot)
  return a === b || a.startsWith(b + '/') || b.startsWith(a + '/')
}

function isSubagentChildThread(t) {
  if (!t) return false
  if (t.parentThreadId) return true
  return String(t.threadId || '').startsWith('thread:delegated-task:')
}

function isThreadBound(t, ids) {
  if (!t) return false
  const list = Array.isArray(ids) ? ids : (ids ? [ids] : [])
  if (list.length === 0) return false
  const sessions = Array.isArray(t.hermesSessions) ? t.hermesSessions : []
  return sessions.some(s => list.includes(s))
}

function classifyThreadView(t, { sessionIds = [], cwd = null, projectId = null, ttlDays = 14 } = {}) {
  if (!t) return 'other'
  const known = ['current', 'project', 'other', 'expired', 'archived', 'child']
  if (typeof t.category === 'string' && known.includes(t.category)) return t.category
  if (t.archived) return 'archived'
  if (isSubagentChildThread(t)) return 'child'
  if (t.expired) return 'expired'
  if (isThreadBound(t, sessionIds)) return 'current'
  if ((projectId && t.projectId && t.projectId === projectId) || isSameProjectPath(t, cwd)) return 'project'
  return 'other'
}

function displayAlias(t) {
  return t?.alias || (t?.threadId ? String(t.threadId).slice(0, 12) : 'subagent')
}

function pendingApprovalCountOf(item) {
  if (!item) return 0
  const n = Number(item.pendingApprovalCount)
  if (Number.isFinite(n) && n > 0) return n
  if (Array.isArray(item.pendingApprovals)) return item.pendingApprovals.length
  return item.waitingForApproval ? 1 : 0
}

function displayProjectName(name, fallback) {
  const s = String(name || '').trim()
  if (!s || s.toLowerCase() === 'no project') return fallback
  return s
}

function shorten(value, max = 14) {
  const s = String(value || '').trim()
  if (!s) return ''
  if (s.length <= max) return s
  return `${s.slice(0, Math.max(1, max - 1))}…`
}

function shortModel(model) {
  if (!model) return 'default'
  return String(model).split('/').pop() || String(model)
}

function formatShortDate(iso) {
  if (!iso) return ''
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return ''
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  } catch {
    return ''
  }
}

function _messageValue(locale, key, ...args) {
  return translateForLocale(locale, key, ...args)
}

function timeAgo(iso, locale = 'en') {
  if (!iso) return ''
  const ts = new Date(iso).getTime()
  if (Number.isNaN(ts)) return ''
  const s = Math.max(0, (Date.now() - ts) / 1000)
  if (s < 60) return translateForLocale(locale, 'time.seconds', Math.floor(s))
  if (s < 3600) return translateForLocale(locale, 'time.minutes', Math.floor(s / 60))
  if (s < 86400) return translateForLocale(locale, 'time.hours', Math.floor(s / 3600))
  return translateForLocale(locale, 'time.days', Math.floor(s / 86400))
}

function statusLabel(status, locale = 'en') {
  const key = `status.${status || 'unknown'}`
  const out = translateForLocale(locale, key)
  return out === key ? String(status || translateForLocale(locale, 'status.unknown')) : out
}

function mergeActivityEntries(existing, incoming) {
  const out = []
  const seen = new Map()
  for (const item of [...(existing || []), ...(incoming || [])]) {
    if (!item) continue
    const key = item.id != null
      ? `id:${item.id}`
      : `k:${item.position}|${item.kind}|${item.timestamp}|${String(item.text || '').slice(0, 80)}`
    if (seen.has(key)) {
      out[seen.get(key)] = item
    } else {
      seen.set(key, out.length)
      out.push(item)
    }
  }
  out.sort((a, b) => {
    const pa = typeof a.position === 'number' ? a.position : Number.MAX_SAFE_INTEGER
    const pb = typeof b.position === 'number' ? b.position : Number.MAX_SAFE_INTEGER
    if (pa !== pb) return pa - pb
    return String(a.timestamp || '').localeCompare(String(b.timestamp || ''))
  })
  return out
}

function diffModelSignature(oldSig, newSig) {
  return Boolean(oldSig && newSig && oldSig !== newSig)
}

function reconcileSelection(selection, providers, defaultRuntimeMode = 'approval-required') {
  const next = { ...(selection || {}) }
  const provider = (providers || []).find(p => (p.instanceId || p.providerInstanceId) === next.providerId)
  if (next.providerId && !provider && providers && providers.length > 0) {
    next.providerId = ''
  }
  const active = provider || (providers || [])[0] || null
  const models = active?.models || []
  if (next.model && !models.some(m => m.id === next.model)) {
    next.model = models.find(m => m.id !== 'default')?.id || models[0]?.id || ''
    next.modelChanged = true
  }
  const modelObj = models.find(m => m.id === next.model)
  const values = modelObj?.thinkingValues || []
  if (next.thinkingLevel && values.length > 0 && !values.map(String).includes(String(next.thinkingLevel))) {
    next.thinkingLevel = ''
    next.thinkingChanged = true
  }
  const modes = active?.runtimeModes || []
  if (!next.runtimeMode && modes.length > 0) {
    const pref = defaultRuntimeMode || 'approval-required'
    if (modes.includes(pref)) {
      next.runtimeMode = pref
    } else {
      next.runtimeMode = modes[0]
    }
  }
  return next
}

const ORCHESTRATE_MARKER = 'T3Agents dispatch guidance (visible instructions):'
const DISTILL_MARKER = '[t3agents-distill]'

function buildDistillPrompt(alias) {
  const clean = String(alias || '').trim().replace(/^@?t3:/i, '') || 'agent'
  return [
    `Please read the T3Agents sub-agent \`${clean}\` transcript with local_t3_read(target="@t3:${clean}", limit=100).`,
    'This is a READ-ONLY review step: summarize key findings and PROPOSE candidate memory/skill entries only.',
    'Do NOT call memory or skill_manage in this step. Wait for explicit user confirmation before writing anything.',
  ].join(' ')
}

function buildApplyProposalPrompt(alias) {
  const clean = String(alias || '').trim().replace(/^@?t3:/i, '') || 'agent'
  return [
    `I explicitly confirm writing the proposed memory/skill updates from the T3Agents sub-agent @t3:${clean}.`,
    'Please read the transcript again if needed, then call memory or skill_manage to write only the proposals shown above.',
    'Do not write credentials, secrets, or unrelated temporary logs.',
  ].join(' ')
}

function buildOrchestrationRewrite(rawText, opts = {}) {
  const text = typeof rawText === 'string' ? rawText : ''
  if (!text) return null
  if (text.includes(DISTILL_MARKER)) return null
  const trimmed = text.trim()
  if (!trimmed) return null
  if (trimmed.startsWith('Please read the T3Agents sub-agent') || trimmed.startsWith('I explicitly confirm writing the proposed')) return null

  const slashAgent = /^\/t3-([a-z0-9][a-z0-9_-]*)(?:\s+([\s\S]+))?$/i.exec(trimmed)
  if (slashAgent) {
    const abbr = slashAgent[1].toLowerCase()
    const rest = (slashAgent[2] || '').trim()
    if (!rest) return null
    const next = `@t3-${abbr} ${rest}`
    return { text: next, userText: next, changed: next !== text }
  }

  const slashRoot = /^\/t3(?:\s+([\s\S]*))?$/i.exec(trimmed)
  if (slashRoot) {
    const args = (slashRoot[1] || '').trim()
    if (!args) return null
    const first = args.split(/\s+/)[0]
    const low = first.toLowerCase()
    if (['list', 'ls', 'agents', 'help', '?', '-h', '--help'].includes(low)) return null
    const rest = args.slice(first.length).trim()
    if (first.startsWith(':') || low.startsWith('@t3:')) {
      if (!rest) return null
      const alias = first.replace(/^(@t3:|:)/i, '').trim()
      const next = `@t3:${alias} ${rest}`
      return { text: next, userText: next, changed: next !== text }
    }
    const next = `@t3 ${args}`
    return { text: next, userText: next, changed: next !== text }
  }

  const atAgent = /(^|\s)@t3-([a-z0-9][a-z0-9_-]*)/i.exec(text)
  if (atAgent) {
    const normalized = text.replace(atAgent[0], `${atAgent[1]}@t3-${atAgent[2].toLowerCase()}`)
    return { text: normalized, userText: normalized, changed: normalized !== text }
  }
  const atReuse = /(^|\s)@t3:([a-z0-9][a-z0-9_.:-]*)/i.exec(text)
  if (atReuse) {
    const normalized = text.replace(atReuse[0], `${atReuse[1]}@t3:${atReuse[2].toLowerCase()}`)
    return { text: normalized, userText: normalized, changed: normalized !== text }
  }
  return null
}

function isModelPresetMissing(models, current) {
  if (!current) return false
  return !(models || []).some(m => m.id === current)
}

function pickDefaultModelId(models) {
  if (!Array.isArray(models) || models.length === 0) return ''
  const preferred = models.find(m => m && m.id === 'magpie/group/deepseek-v4.1-flash')
  if (preferred) return preferred.id
  const nonDefault = models.find(m => m && m.id && m.id !== 'default')
  return nonDefault?.id || models[0]?.id || ''
}
const PROVIDER_ICONS = {
  "pi": {
    "kind": "svg",
    "viewBox": "165.29 165.29 469.43 469.43",
    "themed": true,
    "fillLight": "#0F0F0F",
    "fillDark": "#F5F5F5",
    "paths": [
      {
        "d": "M165.29 165.29H517.36V400H400V517.36H282.65V634.72H165.29ZM282.65 282.65V400H400V282.65Z",
        "fillRule": "evenodd"
      },
      {
        "d": "M517.36 400H634.72V634.72H517.36Z"
      }
    ]
  },
  "claudeAgent": {
    "kind": "svg",
    "viewBox": "0 0 256 257",
    "fill": "#d97757",
    "paths": [
      {
        "d": "m50.228 170.321 50.357-28.257.843-2.463-.843-1.361h-2.462l-8.426-.518-28.775-.778-24.952-1.037-24.175-1.296-6.092-1.297L0 125.796l.583-3.759 5.12-3.434 7.324.648 16.202 1.101 24.304 1.685 17.629 1.037 26.118 2.722h4.148l.583-1.685-1.426-1.037-1.101-1.037-25.147-17.045-27.22-18.017-14.258-10.37-7.713-5.25-3.888-4.925-1.685-10.758 7-7.713 9.397.649 2.398.648 9.527 7.323 20.35 15.75L94.817 91.9l3.889 3.24 1.555-1.102.195-.777-1.75-2.917-14.453-26.118-15.425-26.572-6.87-11.018-1.814-6.61c-.648-2.723-1.102-4.991-1.102-7.778l7.972-10.823L71.42 0 82.05 1.426l4.472 3.888 6.61 15.101 10.694 23.786 16.591 32.34 4.861 9.592 2.592 8.879.973 2.722h1.685v-1.556l1.36-18.211 2.528-22.36 2.463-28.776.843-8.1 4.018-9.722 7.971-5.25 6.222 2.981 5.12 7.324-.713 4.73-3.046 19.768-5.962 30.98-3.889 20.739h2.268l2.593-2.593 10.499-13.934 17.628-22.036 7.778-8.749 9.073-9.657 5.833-4.601h11.018l8.1 12.055-3.628 12.443-11.342 14.388-9.398 12.184-13.48 18.147-8.426 14.518.778 1.166 2.01-.194 30.46-6.481 16.462-2.982 19.637-3.37 8.88 4.148.971 4.213-3.5 8.62-20.998 5.184-24.628 4.926-36.682 8.685-.454.324.519.648 16.526 1.555 7.065.389h17.304l32.21 2.398 8.426 5.574 5.055 6.805-.843 5.184-12.962 6.611-17.498-4.148-40.83-9.721-14-3.5h-1.944v1.167l11.666 11.406 21.387 19.314 26.767 24.887 1.36 6.157-3.434 4.86-3.63-.518-23.526-17.693-9.073-7.972-20.545-17.304h-1.36v1.814l4.73 6.935 25.017 37.59 1.296 11.536-1.814 3.76-6.481 2.268-7.13-1.297-14.647-20.544-15.1-23.138-12.185-20.739-1.49.843-7.194 77.448-3.37 3.953-7.778 2.981-6.48-4.925-3.436-7.972 3.435-15.749 4.148-20.544 3.37-16.333 3.046-20.285 1.815-6.74-.13-.454-1.49.194-15.295 20.999-23.267 31.433-18.406 19.702-4.407 1.75-7.648-3.954.713-7.064 4.277-6.286 25.47-32.405 15.36-20.092 9.917-11.6-.065-1.686h-.583L44.07 198.125l-12.055 1.555-5.185-4.86.648-7.972 2.463-2.593 20.35-13.999-.064.065Z"
      }
    ]
  },
  "codex": {
    "kind": "svg",
    "viewBox": "100 100 411 411",
    "fillRule": "evenodd",
    "paths": [
      {
        "d": "M252.794 108.802C289.191 99.0484 326.265 110.305 351.148 135.135C385.113 126.072 422.85 134.862 449.492 161.505C476.136 188.149 484.925 225.888 475.862 259.85V259.854C500.696 284.735 511.95 321.81 502.198 358.207C492.447 394.602 464.161 421.084 430.215 430.217C421.083 464.162 394.603 492.448 358.206 502.199C321.812 511.951 284.734 500.693 259.852 475.864C225.887 484.927 188.15 476.137 161.507 449.495C134.864 422.851 126.073 385.111 135.136 351.149C110.304 326.266 99.0496 289.192 108.801 252.795C118.552 216.4 146.84 189.918 180.784 180.785C189.917 146.841 216.396 118.553 252.794 108.802ZM374.292 407.145C374.292 411.271 372.092 415.086 368.517 417.148L283.723 466.102C302.487 480.585 327.555 486.459 352.217 479.852C386.997 470.532 410.068 439.312 410.555 405.006V317.717C410.555 315.08 409.125 312.621 406.843 311.303L374.292 292.509V407.145ZM251.868 415.897C248.296 417.959 243.893 417.959 240.317 415.897L155.526 366.942C152.366 390.436 159.811 415.08 177.866 433.136H177.863C203.325 458.594 241.896 462.962 271.85 446.232L347.449 402.586C349.735 401.268 351.148 398.8 351.148 396.163V358.579L251.868 415.897ZM368.602 220.628C366.319 219.309 363.474 219.318 361.191 220.637L328.641 239.431L427.921 296.749C431.496 298.811 433.697 302.627 433.697 306.752V404.661C455.622 395.654 473.244 376.881 479.851 352.218C489.169 317.442 473.668 281.85 444.201 264.274L368.602 220.628ZM177.303 206.34C155.377 215.348 137.756 234.122 131.148 258.783C121.832 293.561 137.331 329.153 166.799 346.727L242.398 390.373C244.68 391.692 247.525 391.684 249.807 390.366L282.357 371.572L183.078 314.253C179.504 312.189 177.303 308.375 177.303 304.251V206.34ZM259.849 279.145V331.858L305.5 358.213L351.15 331.858V279.145L305.5 252.789L259.849 279.145ZM327.276 144.9C308.512 130.418 283.445 124.543 258.782 131.15C224.002 140.471 200.931 171.691 200.445 205.995V293.286C200.445 295.923 201.875 298.381 204.158 299.7L236.707 318.493V203.856C236.707 199.731 238.909 195.916 242.483 193.853L327.276 144.9ZM433.137 177.867C407.675 152.407 369.103 148.038 339.149 164.769L263.55 208.415C261.265 209.734 259.852 212.202 259.852 214.838V252.423L359.132 195.105C362.703 193.041 367.108 193.041 370.682 195.105L455.473 244.06C458.635 220.567 451.189 195.922 433.135 177.867H433.137Z"
      }
    ]
  },
  "antigravity": {
    "kind": "image",
    "viewBox": "0 0 128 128",
    "dataUrl": "data:image/png;base64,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"
  },
  "opencode": {
    "kind": "svg",
    "viewBox": "0 0 32 40",
    "themed": true,
    "fillLight": "#211E1E",
    "fillDark": "#F1ECEC",
    "paths": [
      {
        "d": "M24 32H8V16H24V32Z",
        "fillLight": "#CFCECD",
        "fillDark": "#4B4646"
      },
      {
        "d": "M24 8H8V32H24V8ZM32 40H0V0H32V40Z"
      }
    ]
  },
  "cursor": {
    "kind": "svg",
    "viewBox": "0 0 466.73 532.09",
    "themed": true,
    "fillLight": "#0F0F0F",
    "fillDark": "#F5F5F5",
    "paths": [
      {
        "d": "M457.43,125.94L244.42,2.96c-6.84-3.95-15.28-3.95-22.12,0L9.3,125.94c-5.75,3.32-9.3,9.46-9.3,16.11v247.99c0,6.65,3.55,12.79,9.3,16.11l213.01,122.98c6.84,3.95,15.28,3.95,22.12,0l213.01-122.98c5.75-3.32,9.3-9.46,9.3-16.11v-247.99c0-6.65-3.55-12.79-9.3-16.11h-.01ZM444.05,151.99l-205.63,356.16c-1.39,2.4-5.06,1.42-5.06-1.36v-233.21c0-4.66-2.49-8.97-6.53-11.31L24.87,145.67c-2.4-1.39-1.42-5.06,1.36-5.06h411.26c5.84,0,9.49,6.33,6.57,11.39h-.01Z"
      }
    ]
  },
  "grok": {
    "kind": "svg",
    "viewBox": "0 0 24 24",
    "themed": true,
    "fillLight": "#0F0F0F",
    "fillDark": "#F5F5F5",
    "paths": [
      {
        "d": "M9.26905 15.284L17.2479 9.36086C17.6391 9.07047 18.1981 9.18374 18.3845 9.63478C19.3655 12.0135 18.9272 14.8721 16.9755 16.8349C15.0238 18.7976 12.3082 19.228 9.8261 18.2477L7.1146 19.5102C11.0037 22.1834 15.7263 21.5223 18.6774 18.5525C21.0182 16.1985 21.7432 12.9897 21.0653 10.0961L21.0714 10.1023C20.0884 5.85143 21.3131 4.15233 23.8218 0.677913C23.8812 0.595532 23.9406 0.513151 24 0.428711L20.6987 3.74866V3.73836L9.267 15.2861"
      },
      {
        "d": "M7.62249 16.7237C4.83113 14.0422 5.3124 9.89222 7.69417 7.49905C9.45541 5.72786 12.341 5.00497 14.86 6.06768L17.5653 4.81138C17.0779 4.45714 16.4533 4.07613 15.7365 3.80839C12.4966 2.46764 8.6178 3.13492 5.98413 5.78141C3.45081 8.32904 2.65415 12.2463 4.02219 15.5889C5.04412 18.0871 3.36889 19.8541 1.68137 21.6377C1.08337 22.2699 0.483318 22.9022 0 23.5716L7.62045 16.7257"
      }
    ]
  },
  "kiro": {
    "kind": "svg",
    "viewBox": "0 0 1200 1200",
    "fill": "#9046FF",
    "paths": [
      {
        "d": "M260 0H940A260 260 0 0 1 1200 260V940A260 260 0 0 1 940 1200H260A260 260 0 0 1 0 940V260A260 260 0 0 1 260 0ZM398.554 818.914C316.315 1001.03 491.477 1046.74 620.672 940.156C658.687 1059.66 801.052 970.473 852.234 877.795C964.787 673.567 919.318 465.357 907.64 422.374C827.637 129.443 427.623 128.946 358.8 423.865C342.651 475.544 342.402 534.18 333.458 595.051C328.986 625.86 325.507 645.488 313.83 677.785C306.873 696.424 297.68 712.819 282.773 740.645C259.915 783.881 269.604 867.113 387.87 823.883L399.051 818.914H398.554ZM636.123 549.353C603.328 549.353 598.359 510.097 598.359 486.742C598.359 465.623 602.086 448.977 609.293 438.293C615.504 428.852 624.697 424.131 636.123 424.131C647.555 424.131 657.492 428.852 664.447 438.541C672.398 449.474 676.623 466.12 676.623 486.742C676.623 525.998 661.471 549.353 636.375 549.353H636.123ZM771.24 549.353C738.445 549.353 733.477 510.097 733.477 486.742C733.477 465.623 737.203 448.977 744.41 438.293C750.621 428.852 759.814 424.131 771.24 424.131C782.672 424.131 792.609 428.852 799.564 438.541C807.516 449.474 811.74 466.12 811.74 486.742C811.74 525.998 796.588 549.353 771.492 549.353H771.24Z",
        "fillRule": "evenodd"
      },
      {
        "d": "M398.554 818.914C316.315 1001.03 491.477 1046.74 620.672 940.156C658.687 1059.66 801.052 970.473 852.234 877.795C964.787 673.567 919.318 465.357 907.64 422.374C827.637 129.443 427.623 128.946 358.8 423.865C342.651 475.544 342.402 534.18 333.458 595.051C328.986 625.86 325.507 645.488 313.83 677.785C306.873 696.424 297.68 712.819 282.773 740.645C259.915 783.881 269.604 867.113 387.87 823.883L399.051 818.914H398.554Z",
        "fill": "#FFFFFF"
      },
      {
        "d": "M636.123 549.353C603.328 549.353 598.359 510.097 598.359 486.742C598.359 465.623 602.086 448.977 609.293 438.293C615.504 428.852 624.697 424.131 636.123 424.131C647.555 424.131 657.492 428.852 664.447 438.541C672.398 449.474 676.623 466.12 676.623 486.742C676.623 525.998 661.471 549.353 636.375 549.353H636.123Z",
        "fill": "#000000"
      },
      {
        "d": "M771.24 549.353C738.445 549.353 733.477 510.097 733.477 486.742C733.477 465.623 737.203 448.977 744.41 438.293C750.621 428.852 759.814 424.131 771.24 424.131C782.672 424.131 792.609 428.852 799.564 438.541C807.516 449.474 811.74 466.12 811.74 486.742C811.74 525.998 796.588 549.353 771.492 549.353H771.24Z",
        "fill": "#000000"
      }
    ]
  },
  "muse": {
    "kind": "svg",
    "viewBox": "0 0 287.56 191",
    "fill": "#0081fb",
    "paths": [
      {
        "d": "m31.06,125.96c0,10.98 2.41,19.41 5.56,24.51 4.13,6.68 10.29,9.51 16.57,9.51 8.1,0 15.51-2.01 29.79-21.76 11.44-15.83 24.92-38.05 33.99-51.98l15.36-23.6c10.67-16.39 23.02-34.61 37.18-46.96 11.56-10.08 24.03-15.68 36.58-15.68 21.07,0 41.14,12.21 56.5,35.11 16.81,25.08 24.97,56.67 24.97,89.27 0,19.38-3.82,33.62-10.32,44.87-6.28,10.88-18.52,21.75-39.11,21.75l0-31.02c17.63,0 22.03-16.2 22.03-34.74 0-26.42-6.16-55.74-19.73-76.69-9.63-14.86-22.11-23.94-35.84-23.94-14.85,0-26.8,11.2-40.23,31.17-7.14,10.61-14.47,23.54-22.7,38.13l-9.06,16.05c-18.2,32.27-22.81,39.62-31.91,51.75-15.95,21.24-29.57,29.29-47.5,29.29-21.27,0-34.72-9.21-43.05-23.09-6.8-11.31-10.14-26.15-10.14-43.06z"
      },
      {
        "d": "m24.49,37.3c14.24-21.95 34.79-37.3 58.36-37.3 13.65,0 27.22,4.04 41.39,15.61 15.5,12.65 32.02,33.48 52.63,67.81l7.39,12.32c17.84,29.72 27.99,45.01 33.93,52.22 7.64,9.26 12.99,12.02 19.94,12.02 17.63,0 22.03-16.2 22.03-34.74l27.4-.86c0,19.38-3.82,33.62-10.32,44.87-6.28,10.88-18.52,21.75-39.11,21.75-12.8,0-24.14-2.78-36.68-14.61-9.64-9.08-20.91-25.21-29.58-39.71l-25.79-43.08c-12.94-21.62-24.81-37.74-31.68-45.04-7.39-7.85-16.89-17.33-32.05-17.33-12.27,0-22.69,8.61-31.41,21.78z"
      },
      {
        "d": "m82.35,31.23c-12.27,0-22.69,8.61-31.41,21.78-12.33,18.61-19.88,46.33-19.88,72.95 0,10.98 2.41,19.41 5.56,24.51l-26.48,17.44c-6.8-11.31-10.14-26.15-10.14-43.06 0-30.75 8.44-62.8 24.49-87.55 14.24-21.95 34.79-37.3 58.36-37.3z"
      }
    ]
  },
  "fx": {
    "kind": "svg",
    "viewBox": "166.241 0 155.861 156",
    "themed": true,
    "fillLight": "#0F0F0F",
    "fillDark": "#F5F5F5",
    "paths": [
      {
        "d": "M237.89 0C243.18 0 249.38 1.42 253.03 3.07L255.09 4.01L250.08 18.63L247.68 17.75C244.9 16.72 241.94 15.8 238.49 15.8C234.98 15.8 232.79 16.56 231.08 18.32C229.23 20.23 227.63 23.64 226.23 29.76L226.23 29.76L226.23 29.76L225.14 34.85H241.67L260.43 34.95L260.69 34.95L260.84 35.17L278.85 61.63L296.74 34.95H320.87L291.68 76.74L322.1 119.75H299.33L299.18 119.55L241.14 40.48L239.35 49.4H222.07L205.69 127.21C203.93 135.71 201.19 142.84 196.78 147.87C192.27 153.01 186.2 155.75 178.34 155.75C174.18 155.75 170.75 155.11 167.91 154.11L166.24 153.52V137.18L166.9 137.4L169.53 138.28C172.18 139.16 174.41 139.8 177.14 139.8C178.53 139.8 179.7 139.53 180.73 138.98C181.76 138.43 182.68 137.6 183.52 136.44C185.3 133.99 186.72 130.13 187.9 124.67L203.76 49.4H189.87L191.76 39.44L192.04 39.35L206.82 34.47L208.15 28.64C210.52 18.21 213.77 10.94 218.71 6.32C223.74 1.61 230.13 0 237.89 0ZM273.99 99.08L260.07 120.25H234.54L261 82.02L273.99 99.08Z"
      }
    ]
  },
  "google": {
    "kind": "svg",
    "viewBox": "0 0 24 24",
    "paths": [
      {
        "d": "M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z",
        "fill": "#4285F4"
      },
      {
        "d": "M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z",
        "fill": "#34A853"
      },
      {
        "d": "M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l3.66-2.84z",
        "fill": "#FBBC05"
      },
      {
        "d": "M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z",
        "fill": "#EA4335"
      }
    ]
  }
}

function resolveProviderIconKey(providerOrThread) {
  if (!providerOrThread) return null
  const candidates =
    typeof providerOrThread === 'string'
      ? [providerOrThread]
      : [
          providerOrThread.driverKind,
          providerOrThread.shortName,
          providerOrThread.providerInstanceId,
          providerOrThread.instanceId,
          providerOrThread.modelSelection?.providerInstanceId,
          providerOrThread.modelSelection?.instanceId,
          providerOrThread.providerId,
          providerOrThread.alias,
          providerOrThread.displayName,
        ]

  for (const raw of candidates) {
    if (!raw) continue
    let s = String(raw).trim().toLowerCase()
    if (!s) continue
    s = s.replace(/^@?t3(?::|-)/, '')
    if (!s) continue
    if (s === 'pi' || s.startsWith('pi-') || s.startsWith('pi_') || s.startsWith('pi:')) return 'pi'
    if (
      s === 'claudeagent' ||
      s === 'claude' ||
      s === 'cc' ||
      s.startsWith('claude') ||
      s.startsWith('cc-') ||
      s.startsWith('cc_')
    )
      return 'claudeAgent'
    if (s === 'codex' || s === 'openai' || s === 'cx' || s === 'cod' || s.startsWith('codex')) return 'codex'
    if (
      s === 'antigravity' ||
      s === 'agy' ||
      s.startsWith('antigravity') ||
      s.startsWith('agy')
    )
      return 'antigravity'
    if (s === 'opencode' || s === 'oc' || s.startsWith('opencode') || s.startsWith('oc-'))
      return 'opencode'
    if (s === 'cursor' || s.startsWith('cursor')) return 'cursor'
    if (s === 'grok' || s === 'xai' || s.startsWith('grok')) return 'grok'
    if (s === 'kiro' || s.startsWith('kiro')) return 'kiro'
    if (s === 'muse' || s.startsWith('muse')) return 'muse'
    if (s === 'fx' || s.startsWith('fx')) return 'fx'
    if (s === 'google' || s === 'gemini' || s === 'gmi' || s.startsWith('google') || s.startsWith('gemini'))
      return 'google'
  }
  return null
}

function groupThreadsByProjectOrSession(items, opts = {}) {
  const unnamedSession = opts.unnamedSession || 'Unnamed session'
  const unassignedSession = opts.unassignedSession || 'Unbound session'
  const groups = new Map()
  for (const item of items || []) {
    if (!item) continue
    let kind = item.groupKind || ''
    let gid = item.groupId || ''
    let label = item.groupLabel || ''
    if (!kind) {
      if (item.hermesProjectId || item.hermesProjectName) {
        kind = 'project'
        gid = `project:${item.hermesProjectId || item.hermesProjectName}`
        label = item.hermesProjectName || item.hermesProjectId
      } else if (Array.isArray(item.hermesSessions) && item.hermesSessions.length > 0) {
        const sid = String(item.hermesSessions[0])
        kind = 'session'
        gid = `session:${sid}`
        label = item.hermesSessionTitle || (sid.length > 18 ? `${sid.slice(0, 10)}...${sid.slice(-4)}` : sid)
      } else {
        kind = 'unassigned'
        gid = 'unassigned'
        label = ''
      }
    }
    if (kind === 'session' && !label) label = unnamedSession
    if (kind === 'unassigned' && !label) label = unassignedSession
    const key = gid || `${kind}:${label}`
    const ts = new Date(item.updatedAt || item.lastActiveAt || 0).getTime() || 0
    if (!groups.has(key)) {
      groups.set(key, { key, kind, label, items: [], latestTs: ts })
    }
    const bucket = groups.get(key)
    bucket.items.push(item)
    if (ts > bucket.latestTs) bucket.latestTs = ts
  }
  const kindOrder = { project: 0, session: 1, unassigned: 2 }
  return Array.from(groups.values()).sort((a, b) => {
    const ko = (kindOrder[a.kind] ?? 3) - (kindOrder[b.kind] ?? 3)
    if (ko !== 0) return ko
    return b.latestTs - a.latestTs
  })
}
function buildThreeLevelGroups(items, opts = {}) {
  const agentFallback = opts.agentFallback || 'Hermes'
  const unnamedSession = opts.unnamedSession || 'Unnamed session'
  const unassignedSession = opts.unassignedSession || 'Unbound session'
  const agents = new Map()

  for (const item of items || []) {
    if (!item) continue
    const ts = new Date(item.updatedAt || item.lastActiveAt || 0).getTime() || 0

    // Level 1: Agent (required)
    const rawAgentId = item.agentGroupId || `agent:${item.hermesProfile || 'default'}`
    const agentLabel = item.agentGroupLabel || (item.hermesProfile && item.hermesProfile !== 'default' ? item.hermesProfile : agentFallback)
    if (!agents.has(rawAgentId)) {
      agents.set(rawAgentId, { key: rawAgentId, label: agentLabel, projects: new Map(), latestTs: ts, total: 0 })
    }
    const agentNode = agents.get(rawAgentId)
    if (ts > agentNode.latestTs) agentNode.latestTs = ts
    agentNode.total += 1

    // Level 2: Project (optional — empty label means no project heading)
    const projId = item.projectGroupId || (item.hermesProjectId ? `project:${item.hermesProjectId}` : '')
    const projLabel = item.projectGroupLabel || item.hermesProjectName || ''
    const projPath = item.hermesProjectPath || ''
    const hasProject = Boolean(projId && projLabel)
    const projKey = hasProject ? projId : '__no_project__'
    if (!agentNode.projects.has(projKey)) {
      agentNode.projects.set(projKey, {
        key: `${rawAgentId}::${projKey}`,
        hasProject,
        label: hasProject ? projLabel : '',
        path: hasProject ? projPath : '',
        sessions: new Map(),
        latestTs: ts,
        total: 0,
      })
    }
    const projNode = agentNode.projects.get(projKey)
    if (ts > projNode.latestTs) projNode.latestTs = ts
    projNode.total += 1

    // Level 3: Session (required)
    const boundSid = Array.isArray(item.hermesSessions) && item.hermesSessions.length > 0 ? String(item.hermesSessions[0]) : ''
    const sessId = item.sessionGroupId || (boundSid ? `session:${boundSid}` : 'session:__unbound__')
    const isUnbound = sessId === 'session:__unbound__'
    let sessLabel = item.sessionGroupLabel || item.hermesSessionTitle || ''
    if (!sessLabel) {
      if (isUnbound) sessLabel = unassignedSession
      else if (boundSid) sessLabel = boundSid.length > 18 ? `${boundSid.slice(0, 10)}...${boundSid.slice(-4)}` : boundSid
      else sessLabel = unnamedSession
    }
    if (!projNode.sessions.has(sessId)) {
      projNode.sessions.set(sessId, {
        key: `${projNode.key}::${sessId}`,
        label: sessLabel,
        unbound: isUnbound,
        items: [],
        latestTs: ts,
      })
    }
    const sessNode = projNode.sessions.get(sessId)
    sessNode.items.push(item)
    if (ts > sessNode.latestTs) sessNode.latestTs = ts
  }

  return Array.from(agents.values())
    .sort((a, b) => b.latestTs - a.latestTs)
    .map(ag => ({
      key: ag.key,
      label: ag.label,
      total: ag.total,
      latestTs: ag.latestTs,
      projects: Array.from(ag.projects.values())
        .sort((a, b) => {
          if (a.hasProject !== b.hasProject) return a.hasProject ? -1 : 1
          return b.latestTs - a.latestTs
        })
        .map(pr => ({
          key: pr.key,
          hasProject: pr.hasProject,
          label: pr.label,
          path: pr.path,
          total: pr.total,
          latestTs: pr.latestTs,
          sessions: Array.from(pr.sessions.values()).sort((a, b) => b.latestTs - a.latestTs),
        })),
    }))
}

function groupCurrentSessionThreads(items) {
  const approval = []
  const running = []
  const completed = []
  for (const item of items || []) {
    if (!item) continue
    const needsApproval = Boolean(item.waitingForApproval) || pendingApprovalCountOf(item) > 0
    if (needsApproval) {
      approval.push(item)
      continue
    }
    const st = String(item.status || '').toLowerCase()
    const isRun =
      st === 'running' ||
      st === 'preparing' ||
      st === 'starting' ||
      st === 'queued' ||
      st === 'working' ||
      st === 'busy' ||
      st === 'in_progress' ||
      Boolean(item.waitingForInput)
    if (isRun) {
      running.push(item)
    } else {
      completed.push(item)
    }
  }
  const sections = []
  if (approval.length > 0) sections.push({ key: 'approval', labelKey: 'panel.sec_approval', items: approval })
  if (running.length > 0) sections.push({ key: 'running', labelKey: 'panel.sec_running', items: running })
  if (completed.length > 0) sections.push({ key: 'completed', labelKey: 'panel.sec_completed', items: completed })
  return sections
}

// #24: scope isolation / state derivation / poll backoff helpers
const POLL_BASE_MS = 8000
const POLL_MAX_MS = 60000
const ONBOARDING_STATUSES = ['loading', 'ready', 'stale', 'unhealthy']

function buildScopeKey(connectionId, profile) {
  const conn = String(connectionId || 'local').trim() || 'local'
  const prof = String(profile || 'default').trim() || 'default'
  return `${conn}::${prof}`
}

function isTransientApiError(err) {
  if (!err) return false
  const status = Number(err.status ?? err.statusCode ?? 0)
  if (status === 408 || status === 502 || status === 503 || status === 504) return true
  const code = String(err.code || '')
  const message = typeof err === 'string' ? err : String(err.message || '')
  const text = `${code} ${message}`.toLowerCase()
  if (!text.trim()) return false
  return /timeout|timed out|gateway_not_ready|superseded|econn|etimedout|enotfound|network|failed to fetch|fetch failed|unreachable|socket hang up|aborted/.test(text)
}

function deriveStateStatus(stateInfo, prevStatus, isError, isTransient) {
  const prev = ONBOARDING_STATUSES.includes(prevStatus) ? prevStatus : 'loading'
  if (stateInfo && typeof stateInfo === 'object') {
    const raw = stateInfo.stateStatus
    if (raw === 'stale' || stateInfo.stale === true || stateInfo.probeTimeout === true) return 'stale'
    if (raw === 'unhealthy') return 'unhealthy'
    if (raw === 'ok' || raw === 'ready' || raw === 'healthy') return 'ready'
    return stateInfo.healthy === true ? 'ready' : 'unhealthy'
  }
  if (isError) {
    if (isTransient) {
      if (prev === 'unhealthy') return 'unhealthy'
      return 'stale'
    }
    return 'unhealthy'
  }
  if (prev === 'ready' || prev === 'stale' || prev === 'unhealthy') return prev
  return 'loading'
}

function shouldShowOnboarding(stateStatus, stateInfo) {
  if (stateStatus === 'loading' || stateStatus === 'stale') return false
  if (stateStatus === 'unhealthy') return true
  if (stateStatus === 'ready') return stateInfo?.readyProviders === 0
  return false
}

function nextPollDelayMs(consecutiveFailures, baseMs = POLL_BASE_MS) {
  const base = Number(baseMs) > 0 ? Number(baseMs) : POLL_BASE_MS
  const fails = Math.max(0, Math.floor(Number(consecutiveFailures) || 0))
  if (fails <= 0) return Math.min(base, POLL_MAX_MS)
  const ladder = [base, base * 2, Math.max(base * 2, 30000), POLL_MAX_MS]
  return Math.min(ladder[Math.min(fails, ladder.length - 1)], POLL_MAX_MS)
}
// PURE_LOGIC_END

// ---------------------------------------------------------------------------
// Host bridge / i18n fallbacks
// ---------------------------------------------------------------------------

const STYLE_ID = 't3agents-styles'
const DEFAULT_LOOPBACK_BASE = 'http://127.0.0.1:3773'
const DEFAULT_SETTINGS_URL = `${DEFAULT_LOOPBACK_BASE}/settings/providers`
let CTX = null
let activeLocale = null

function resolveHostLocale() {
  try {
    const api = CTX?.i18n
    const maybe = api?.locale || (typeof api?.getLocale === 'function' ? api.getLocale() : null)
    if (typeof maybe === 'string' && maybe) return maybe
  } catch {
    // ignore
  }
  try {
    const probe = CTX?.i18n?.t?.('panel.tab_current')
    if (probe === ZH_MESSAGES['panel.tab_current']) return 'zh'
  } catch {
    // ignore
  }
  try {
    const lang = typeof document !== 'undefined' ? document.documentElement?.lang : ''
    if (typeof lang === 'string' && lang) return lang
  } catch {
    // ignore
  }
  return activeLocale || 'en'
}

function tr(key, ...args) {
  try {
    const api = CTX?.i18n
    if (api && typeof api.t === 'function') {
      const out = api.t(key, ...args)
      if (out !== undefined && out !== null && out !== key) return String(out)
    }
  } catch {
    // fall through to local dictionary
  }
  const locale = activeLocale || resolveHostLocale()
  return translateForLocale(locale, key, ...args)
}

function useT() {
  const hostT = usePluginI18n(PLUGIN_ID)
  if (typeof hostT !== 'function') return (key, ...args) => tr(key, ...args)
  return (key, ...args) => {
    try {
      const out = hostT(key, ...args)
      if (out !== undefined && out !== null && out !== key) return String(out)
    } catch {
      // fall back to local dictionary
    }
    return tr(key, ...args)
  }
}

function notify(kind, message) {
  try {
    host.notify?.({ kind, message })
  } catch {
    // ignore when host.notify is unavailable
  }
}

const seenApprovalIds = new Set()

function notifyPendingApprovals(threads) {
  let changed = false
  for (const item of threads || []) {
    const approvals = Array.isArray(item?.pendingApprovals) ? item.pendingApprovals : []
    for (const ap of approvals) {
      const rid = String(ap?.requestId || '').trim()
      if (!rid || seenApprovalIds.has(rid)) continue
      seenApprovalIds.add(rid)
      changed = true
      const alias = displayAlias(item)
      const summary = ap.summary || ap.command || ap.kind || rid
      const title = tr('approval.notify_title')
      const body = tr('approval.notify_body', alias, summary)
      let sent = false
      try {
        if (typeof CTX?.os?.notify === 'function') {
          const out = CTX.os.notify(title, body)
          if (out && typeof out.catch === 'function') out.catch(() => {})
          sent = true
        }
      } catch {
        // best-effort desktop notification
      }
      if (!sent) notify('warning', `${title}: ${body}`)
    }
  }
  if (changed && seenApprovalIds.size > 500) {
    const keep = Array.from(seenApprovalIds).slice(-400)
    seenApprovalIds.clear()
    for (const id of keep) seenApprovalIds.add(id)
  }
}

function openExternalUrl(url) {
  if (!url) return false
  if (!isLoopbackUrl(url)) {
    notify('error', tr('error.invalid_endpoint'))
    return false
  }
  try {
    if (CTX?.os?.openExternal) {
      Promise.resolve(CTX.os.openExternal(url)).catch(() => {
        if (typeof window !== 'undefined') window.open(url, '_blank', 'noopener,noreferrer')
      })
      return true
    }
  } catch {
    // fallback below
  }
  if (typeof window !== 'undefined') {
    window.open(url, '_blank', 'noopener,noreferrer')
  }
  return true
}

function normalizeApiError(raw, fallback = null) {
  let message = raw?.message || (typeof raw === 'string' ? raw : '') || fallback || tr('error.unknown')
  let code = raw?.code || null
  let status = raw?.status || raw?.statusCode || null
  const detailCandidate = raw?.detail
  const parseObj = obj => {
    if (!obj || typeof obj !== 'object') return
    if (obj.code) code = obj.code
    if (obj.message) message = obj.message
    if (obj.status) status = obj.status
  }
  parseObj(detailCandidate)
  if (!detailCandidate) {
    try {
      const parsed = JSON.parse(message)
      if (parsed && typeof parsed === 'object') {
        parseObj(parsed.detail || parsed)
      }
    } catch {
      // plain message
    }
  }
  const err = new Error(message)
  err.code = code
  err.status = status
  return err
}

function localizedError(err, t) {
  const code = err?.code
  if (code) {
    const key = `error.${code}`
    const msg = t(key)
    if (msg && msg !== key) return msg
  }
  return err?.message || t('error.unknown')
}

async function api(path, opts = {}) {
  if (!CTX) throw normalizeApiError(null, 'Plugin not initialized')
  try {
    const res = await CTX.rest(path, {
      method: opts.method || 'GET',
      body: opts.body,
      timeoutMs: opts.timeoutMs || 40000,
    })
    if (res && typeof res === 'object' && res.ok === false) {
      throw normalizeApiError(res)
    }
    return res
  } catch (raw) {
    const err = normalizeApiError(raw)
    throw err
  }
}

// ---------------------------------------------------------------------------
// CSS
// ---------------------------------------------------------------------------

const T3L_CSS = `
.codicon-t3agents-mark { display:inline-block !important; width:1em; height:1em; flex-shrink:0; background-color:currentColor; -webkit-mask: url("data:image/svg+xml,${encodeURIComponent(`<svg xmlns='http://www.w3.org/2000/svg' viewBox='${T3AGENTS_ICON_VIEWBOX}'><path fill='#000' d='${T3AGENTS_ICON_PATH}'/></svg>`)}") center / contain no-repeat; mask: url("data:image/svg+xml,${encodeURIComponent(`<svg xmlns='http://www.w3.org/2000/svg' viewBox='${T3AGENTS_ICON_VIEWBOX}'><path fill='#000' d='${T3AGENTS_ICON_PATH}'/></svg>`)}") center / contain no-repeat; vertical-align:middle; }
.codicon-t3agents-mark::before { content:"" !important; display:none !important; }
@keyframes t3l-pop { from { opacity:0; transform:translateY(6px) scale(.98); } to { opacity:1; transform:translateY(0) scale(1); } }
@keyframes t3l-slide-in { from { opacity:0; transform:translateX(24px); } to { opacity:1; transform:translateX(0); } }
@keyframes t3l-fade { from { opacity:0; } to { opacity:1; } }
@keyframes t3l-pulse { 0%,100% { box-shadow:0 0 0 0 color-mix(in srgb, var(--ui-accent) 48%, transparent); } 50% { box-shadow:0 0 0 4px color-mix(in srgb, var(--ui-accent) 0%, transparent); } }
@keyframes t3l-spin { to { transform:rotate(360deg); } }
.t3l-spin { animation: t3l-spin 900ms linear infinite; }
.t3l-scroll::-webkit-scrollbar { width:6px; height:6px; }
.t3l-scroll::-webkit-scrollbar-track { background:transparent; }
.t3l-scroll::-webkit-scrollbar-thumb { background: color-mix(in srgb, var(--ui-text-quaternary) 45%, transparent); border-radius:9999px; }
.t3l-dot { display:inline-block; width:7px; height:7px; border-radius:9999px; flex-shrink:0; }
.t3l-dot-pulse { animation: t3l-pulse 1.8s ease-in-out infinite; }
.t3l-action-btn { display:inline-flex; align-items:center; gap:6px; height:28px; padding:0 10px; border-radius:9999px; border:1px solid transparent; background:transparent; color:var(--ui-text-secondary); font-size:12px; line-height:1; cursor:pointer; pointer-events:auto; position:relative; z-index:2; touch-action:manipulation; transition:background 140ms ease,color 140ms ease,border-color 140ms ease; }
.t3l-action-btn:hover { background:var(--ui-control-hover-background,var(--chrome-action-hover)); color:var(--ui-text-primary); }
.t3l-action-btn[data-open="true"] { background: color-mix(in srgb, var(--ui-accent) 12%, transparent); border-color: color-mix(in srgb, var(--ui-accent) 28%, transparent); color:var(--ui-accent); }
.t3l-count-pill { display:inline-flex; align-items:center; justify-content:center; min-width:16px; height:16px; padding:0 5px; border-radius:9999px; font-size:10px; font-weight:600; line-height:1; }
.t3l-count-pill[data-running="true"] { background:var(--ui-accent); color:#fff; }
.t3l-count-pill[data-running="false"] { background:var(--ui-control-hover-background,var(--chrome-action-hover)); color:var(--ui-text-secondary); }
.t3l-page { background:var(--portal-page-background,var(--ui-bg-elevated,#f6f7f9)); font-family:var(--portal-font-body,inherit); }
:root.dark .t3l-page { background:var(--portal-page-background,var(--ui-bg-elevated,#121218)); }
.t3l-popover-panel { border-radius:var(--portal-radius-floating,8px); border:1px solid var(--portal-raw-ink-10,var(--ui-stroke-secondary)); background:var(--portal-surface-elevated,var(--ui-bg-elevated,#fff)); box-shadow:var(--portal-shadow-floating,0 8px 24px rgba(0,0,0,.16)); overflow:hidden; display:flex; flex-direction:column; animation:t3l-pop 160ms cubic-bezier(.16,1,.3,1); pointer-events:auto; z-index:140; }
.t3l-drawer { background:var(--portal-surface-elevated,var(--ui-bg-elevated,#fff)); }
.t3l-overlay-root { position:absolute; inset:0; z-index:60; pointer-events:auto; display:flex; justify-content:flex-end; }
.t3l-backdrop { position:absolute; inset:0; background:rgba(10,10,18,.28); backdrop-filter:blur(4px); pointer-events:auto; animation:t3l-fade 150ms ease; }
.t3l-drawer { position:relative; z-index:1; width:min(560px,92%); height:100%; background:var(--portal-surface-elevated,var(--ui-bg-elevated,#fff)); border-left:1px solid var(--portal-raw-ink-10,var(--ui-stroke-secondary)); box-shadow:var(--portal-shadow-floating,-8px 0 24px rgba(0,0,0,.16)); display:flex; flex-direction:column; min-height:0; pointer-events:auto; animation:t3l-slide-in 190ms cubic-bezier(.16,1,.3,1); }
.t3l-tab { border:none; background:transparent; color:var(--ui-text-tertiary); font-size:11.5px; font-weight:500; padding:4px 9px; border-radius:6px; cursor:pointer; white-space:nowrap; }
.t3l-tab:hover { color:var(--ui-text-primary); background:var(--ui-control-hover-background); }
.t3l-tab[data-active="true"] { background:color-mix(in srgb, var(--ui-accent) 12%, transparent); color:var(--ui-text-primary); font-weight:600; }
.t3l-row { display:flex; align-items:center; gap:10px; min-width:0; box-sizing:border-box; padding:8px 10px; border-radius:6px; border:1px solid transparent; transition:background 130ms ease; }
.t3l-row:hover { background:var(--ui-control-hover-background); }
.t3l-row-actions { display:flex; align-items:center; gap:4px; flex-shrink:0; }
.t3l-row-actions .t3l-row-action { padding:2px 7px; min-height:20px; font-size:10.5px; white-space:nowrap; }
.t3l-alias-badge { display:inline-flex; align-items:center; padding:1px 6px; border-radius:6px; font-family:var(--portal-font-mono,ui-monospace,monospace); font-size:11px; font-weight:600; color:var(--ui-accent); background:color-mix(in srgb, var(--ui-accent) 8%, transparent); border:1px solid color-mix(in srgb, var(--ui-accent) 18%, transparent); white-space:nowrap; flex-shrink:0; }
.t3l-btn-soft { display:inline-flex; align-items:center; justify-content:center; gap:4px; padding:4px 9px; border-radius:6px; font-size:11.5px; font-weight:500; border:1px solid var(--ui-stroke-secondary); background:color-mix(in srgb, var(--ui-text-primary) 3%, transparent); color:var(--ui-text-secondary); cursor:pointer; pointer-events:auto; }
.t3l-btn-soft:hover:not(:disabled) { color:var(--ui-text-primary); background:var(--ui-control-hover-background); }
.t3l-btn-soft:disabled { opacity:.45; cursor:not-allowed; }
.t3l-btn-accent { display:inline-flex; align-items:center; justify-content:center; gap:4px; padding:4px 10px; border-radius:6px; font-size:11.5px; font-weight:500; border:1px solid color-mix(in srgb, var(--ui-accent) 26%, transparent); background:color-mix(in srgb, var(--ui-accent) 10%, transparent); color:var(--ui-accent); cursor:pointer; }
.t3l-btn-accent:hover:not(:disabled) { background:color-mix(in srgb, var(--ui-accent) 15%, transparent); }
.t3l-btn-accent:disabled { opacity:.45; cursor:not-allowed; }
.t3l-btn-primary { display:inline-flex; align-items:center; justify-content:center; gap:5px; padding:5px 12px; border-radius:6px; font-size:12px; font-weight:500; border:none; background:var(--portal-composer-cta-fill,var(--ui-text-primary)); color:var(--portal-composer-cta-ink,var(--ui-bg-elevated,#fff)); cursor:pointer; }
.t3l-btn-primary:disabled { opacity:.4; cursor:not-allowed; }
.t3l-icon-btn { display:inline-flex; align-items:center; justify-content:center; width:26px; height:26px; border-radius:6px; border:none; background:transparent; color:var(--ui-text-tertiary); cursor:pointer; }
.t3l-icon-btn:hover:not(:disabled) { background:var(--ui-control-hover-background); color:var(--ui-text-primary); }
.t3l-icon-btn:disabled { opacity:.4; cursor:not-allowed; }
.t3l-input { width:100%; box-sizing:border-box; border-radius:6px; border:1px solid var(--ui-stroke-secondary); background:var(--portal-composer-fill,var(--ui-bg-elevated,#fff)); color:var(--ui-text-primary); padding:6px 10px; font-size:12.5px; outline:none; }
.t3l-input:focus { border-color:var(--ui-accent); }
.t3l-agent-avatar { position:relative; width:26px; height:26px; border-radius:8px; background:color-mix(in srgb, var(--ui-text-primary) 5%, transparent); border:1px solid var(--ui-stroke-secondary); display:inline-flex; align-items:center; justify-content:center; flex-shrink:0; color:var(--ui-text-secondary); }
.t3l-agent-avatar-dot { position:absolute; right:-2px; bottom:-2px; width:8px; height:8px; border-radius:9999px; border:1.5px solid var(--ui-bg-elevated,#fff); }
.t3l-icon-themed { color: var(--portal-nav-ink-active, var(--ui-text-primary, #0F0F0F)); }
.t3l-opencode-inner { fill: #CFCECD; }
:root.dark .t3l-opencode-inner { fill: #4B4646; }
.t3l-composer-wrap { padding:8px 14px 12px; }
.t3l-composer-box { display:flex; flex-direction:column; gap:6px; border-radius:.75rem; border:1px solid var(--ui-stroke-secondary); background:var(--portal-composer-fill,var(--ui-bg-elevated,#fff)); padding:8px 10px 8px 12px; }
.t3l-send-circle { width:28px; height:28px; border-radius:9999px; border:none; display:inline-flex; align-items:center; justify-content:center; flex-shrink:0; cursor:pointer; }
.t3l-send-circle[data-ready="true"] { background:var(--portal-composer-cta-fill,var(--ui-text-primary)); color:var(--portal-composer-cta-ink,var(--ui-bg-elevated,#fff)); }
.t3l-send-circle[data-ready="false"] { background:var(--ui-control-hover-background); color:var(--ui-text-quaternary); cursor:not-allowed; }
.t3l-msg-user { align-self:flex-end; max-width:88%; flex-shrink:0; border-radius:12px; background:color-mix(in srgb, var(--ui-accent) 10%, transparent); color:var(--ui-text-primary); padding:9px 13px; font-size:13px; line-height:1.55; white-space:pre-wrap; word-break:break-word; }
.t3l-msg-assistant { align-self:flex-start; width:fit-content; max-width:96%; min-width:48px; flex-shrink:0; border-radius:12px; background:transparent; color:var(--ui-text-primary); padding:6px 4px; font-size:13px; line-height:1.6; word-break:break-word; }
.t3l-md-root { display:flex; flex-direction:column; gap:6px; font-size:13px; line-height:1.6; color:var(--ui-text-primary); word-break:break-word; }
.t3l-md-p { margin:0; white-space:pre-wrap; }
.t3l-md-pre { margin:2px 0; padding:8px 10px; border-radius:6px; background:color-mix(in srgb, var(--ui-text-primary) 5%, transparent); border:1px solid var(--ui-stroke-secondary); overflow-x:auto; font-family:var(--portal-font-mono,ui-monospace,monospace); font-size:12px; line-height:1.5; white-space:pre; }
.t3l-md-code { padding:1px 5px; border-radius:3px; background:color-mix(in srgb, var(--ui-text-primary) 6%, transparent); font-family:var(--portal-font-mono,ui-monospace,monospace); font-size:.9em; }
.t3l-md-quote { margin:2px 0; padding:2px 0 2px 10px; border-left:2px solid var(--ui-stroke-secondary); color:var(--ui-text-secondary); white-space:pre-wrap; }
.t3l-md-list { margin:2px 0; padding-left:18px; display:flex; flex-direction:column; gap:2px; }
.t3l-step-item { flex-shrink:0; border-radius:6px; border:1px solid var(--ui-stroke-secondary); background:color-mix(in srgb, var(--ui-text-primary) 3%, transparent); overflow:hidden; }
.t3l-step-group { flex-shrink:0; border-radius:8px; border:1px solid var(--ui-stroke-secondary); background:color-mix(in srgb, var(--ui-text-primary) 2%, transparent); overflow:hidden; }
.t3l-cfg-trigger { display:inline-flex; align-items:center; gap:5px; min-height:28px; padding:4px 10px; border-radius:9999px; border:1px solid var(--ui-stroke-secondary); background:color-mix(in srgb, var(--ui-text-primary) 3%, transparent); color:var(--ui-text-secondary); font-size:11.5px; cursor:pointer; max-width:100%; }
.t3l-switcher-btn { display:inline-flex; align-items:center; gap:4px; height:26px; padding:0 8px; border-radius:6px; border:1px solid var(--ui-stroke-secondary); background:transparent; color:var(--ui-text-secondary); font-size:11.5px; font-weight:500; cursor:pointer; white-space:nowrap; }
.t3l-switcher-item { width:100%; display:flex; align-items:center; gap:8px; padding:7px 10px; border:none; border-radius:6px; background:transparent; color:var(--ui-text-primary); text-align:left; cursor:pointer; }
.t3l-switcher-item:hover { background:var(--ui-control-hover-background); }
.t3l-switcher-item[data-active="true"] { background:color-mix(in srgb, var(--ui-accent) 10%, transparent); }
.t3l-switcher-group-label { width:100%; box-sizing:border-box; padding:5px 8px; border:none; border-radius:6px; background:transparent; font-size:10.5px; font-weight:600; color:var(--ui-text-tertiary); display:flex; align-items:center; justify-content:space-between; text-align:left; cursor:pointer; }
.t3l-switcher-group-label:hover { background:var(--ui-control-hover-background); color:var(--ui-text-primary); }
.t3l-page-sidebar { width:310px; min-width:250px; max-width:350px; flex-shrink:0; display:flex; flex-direction:column; min-height:0; overflow:hidden; background:var(--portal-sidebar-background,var(--ui-bg-elevated,#fff)); border-right:1px solid var(--ui-stroke-secondary); }
.t3l-page-list { flex:1 1 0%; min-height:0; overflow-y:auto; overflow-x:hidden; padding:0 10px 12px; display:flex; flex-direction:column; gap:12px; }
.t3l-page-group { display:flex; flex-direction:column; gap:2px; min-width:0; }
.t3l-page-group-label { display:flex; align-items:center; justify-content:space-between; gap:6px; padding:4px 8px; font-size:11px; color:var(--ui-text-tertiary); }
.t3l-hier-agent { width:100%; box-sizing:border-box; border:none; border-radius:6px; background:transparent; text-align:left; cursor:pointer; display:flex; align-items:center; justify-content:space-between; gap:6px; padding:4px 8px; font-size:11.5px; font-weight:600; color:var(--ui-text-secondary); }
.t3l-hier-agent:hover { background:var(--ui-control-hover-background); color:var(--ui-text-primary); }
.t3l-hier-project { width:100%; box-sizing:border-box; border:none; border-radius:6px; background:transparent; text-align:left; cursor:pointer; display:flex; align-items:center; justify-content:space-between; gap:6px; padding:3px 8px 3px 14px; font-size:11px; font-weight:600; color:var(--ui-text-tertiary); }
.t3l-hier-project:hover { background:var(--ui-control-hover-background); color:var(--ui-text-primary); }
.t3l-hier-project-path { font-size:10px; font-weight:400; color:var(--ui-text-quaternary); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.t3l-hier-session { width:100%; box-sizing:border-box; border:none; border-radius:6px; background:transparent; text-align:left; cursor:pointer; display:flex; align-items:center; justify-content:space-between; gap:6px; padding:3px 8px 3px 22px; font-size:10.5px; font-weight:500; color:var(--ui-text-quaternary); }
.t3l-hier-session:hover { background:var(--ui-control-hover-background); color:var(--ui-text-secondary); }
.t3l-hier-session[data-flat="true"] { padding-left:14px; }
.t3l-page-row { display:flex; flex-direction:column; gap:4px; width:100%; min-width:0; box-sizing:border-box; overflow:hidden; padding:8px 10px; border-radius:6px; border:1px solid transparent; background:transparent; text-align:left; cursor:pointer; }
.t3l-page-row:hover { background:var(--ui-control-hover-background); }
.t3l-page-row[data-active="true"] { background:color-mix(in srgb, var(--ui-accent) 10%, transparent); }
.t3l-page-row-head { display:flex; align-items:center; gap:7px; width:100%; min-width:0; overflow:hidden; }
.t3l-page-row-title { flex:1 1 0%; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:12.5px; font-weight:500; color:var(--ui-text-primary); }
.t3l-page-row-del { width:22px; height:22px; flex-shrink:0; opacity:0; transition:opacity 120ms ease, color 120ms ease, background 120ms ease; }
.t3l-page-row:hover .t3l-page-row-del, .t3l-page-row[data-active="true"] .t3l-page-row-del, .t3l-page-row-del:focus-visible { opacity:1; }
.t3l-page-row-del:hover:not(:disabled) { color:var(--ui-red, #e06c75); }
.t3l-page-row-meta { display:flex; align-items:center; gap:6px; width:100%; min-width:0; padding-left:33px; font-size:11px; color:var(--ui-text-tertiary); overflow:hidden; }
.t3l-page-row-model { flex:0 1 auto; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.t3l-directive-card { margin:6px 0; max-width:560px; border-radius:12px; border:1px solid var(--ui-stroke-secondary); background:color-mix(in srgb, var(--ui-text-primary) 3%, transparent); padding:10px 12px; display:flex; align-items:center; gap:10px; }
.t3l-directive-card[data-mode="approval"] { align-items:flex-start; border-color:color-mix(in srgb, var(--ui-status-warning, #e6b450) 32%, var(--ui-stroke-secondary)); background:color-mix(in srgb, var(--ui-status-warning, #e6b450) 6%, transparent); }
.t3l-directive-card[data-handled="true"] { border-color:var(--ui-stroke-secondary); background:color-mix(in srgb, var(--ui-text-primary) 3%, transparent); }
.t3l-directive-card-approval-actions { display:flex; align-items:center; gap:6px; flex-wrap:wrap; }
.t3l-directive-batch { margin:4px 0; max-width:560px; border-radius:9px; border:1px solid var(--ui-stroke-secondary); background:color-mix(in srgb, var(--ui-text-primary) 2%, transparent); padding:5px 10px; display:flex; align-items:center; gap:8px; font-size:11.5px; color:var(--ui-text-tertiary); }
.t3l-directive-batch-text { flex:1 1 0%; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; color:var(--ui-text-secondary); }
.t3l-directive-handled-tag { display:inline-flex; align-items:center; padding:1px 6px; border-radius:6px; font-size:10px; font-weight:500; color:var(--ui-text-tertiary); background:color-mix(in srgb, var(--ui-text-primary) 5%, transparent); }
.t3l-empty-mark { width:48px; height:48px; border-radius:12px; background:color-mix(in srgb, var(--ui-text-primary) 5%, transparent); border:1px solid var(--ui-stroke-secondary); display:inline-flex; align-items:center; justify-content:center; flex-shrink:0; }
.t3l-scan-btn { display:inline-flex; align-items:center; gap:3px; padding:2px 6px; border-radius:6px; border:1px solid transparent; background:transparent; color:var(--ui-text-tertiary); font-size:10.5px; cursor:pointer; }
.t3l-scan-btn:hover:not(:disabled) { color:var(--ui-text-primary); background:var(--ui-control-hover-background); }
.t3l-scan-btn:disabled { opacity:.5; cursor:not-allowed; }
.t3l-login-hint { display:inline-flex; align-items:center; max-width:100%; padding:2px 0; border:none; background:transparent; color:var(--ui-status-warning,#e6b450); font-size:10.5px; text-align:left; cursor:pointer; }
.t3l-login-hint:hover { text-decoration:underline; }
`

function injectStyles() {
  if (typeof document === 'undefined' || !document.head) return null
  let el = document.getElementById(STYLE_ID)
  if (!el) {
    el = document.createElement('style')
    el.id = STYLE_ID
    el.textContent = T3L_CSS
    document.head.appendChild(el)
  } else {
    el.textContent = T3L_CSS
  }
  return el
}

// ---------------------------------------------------------------------------
// Store & polling
// ---------------------------------------------------------------------------

const storeState = {
  scopeKey: 'local::default',
  connectionId: 'local',
  profile: 'default',
  profileKey: null,
  profileLabel: 'default',
  profileEnabled: true,
  profileUnavailable: false,
  allowFullAccess: false,
  defaultRuntimeMode: 'approval-required',
  stateStatus: 'loading',
  threads: [],
  stateInfo: null,
  browserSession: null,
  providers: [],
  defaultProvider: null,
  defaultModel: null,
  settingsUrl: DEFAULT_SETTINGS_URL,
  projects: [],
  ttlDays: 14,
  counts: { current: 0, project: 0, hermesProject: 0, agent: 0, other: 0, all: 0, allNonArchived: 0, active: 0, expired: 0, archived: 0, children: 0 },
  boundCount: 0,
  expiredCount: 0,
  loading: false,
  loadedOnce: false,
  error: null,
  hermesSessionId: null,
  sessionIds: [],
  cwd: null,
  drawerStack: [],
  composerMenuOpen: false,
  composerMenuAnchor: null,
  modelSignature: null,
  providersUpdatedAt: null,
  pendingEnable: [],
  lastScan: null,
}

const listeners = new Set()
let pollTimer = null
let pollGeneration = 0
let pollFailures = 0
let pollRounds = 0
let visibilityBound = false
let ttlInitialized = false

// #24: per-scope snapshot cache + monotonic epoch/seq guards against stale responses
let scopeEpoch = 0
const inflight = { state: null, profile: null, providers: null, projects: null, threads: null }
const resourceSeq = { state: 0, profile: 0, providers: 0, projects: 0, threads: 0 }
const snapshotsByScope = new Map()
const lastLoadedAtByScope = new Map()

// #21/#22: /notices dedupe + cursor
const seenNoticeIds = new Set()
let lastNoticeSince = null
let noticeFetchSeq = 0

function defaultCounts() {
  return { current: 0, project: 0, hermesProject: 0, agent: 0, other: 0, all: 0, allNonArchived: 0, active: 0, expired: 0, archived: 0, children: 0 }
}

function captureScopeSnapshot() {
  const key = storeState.scopeKey
  if (!key) return
  snapshotsByScope.set(key, {
    threads: storeState.threads,
    counts: storeState.counts,
    stateInfo: storeState.stateInfo,
    providers: storeState.providers,
    projects: storeState.projects,
    loadedOnce: storeState.loadedOnce,
    lastLoadedAt: lastLoadedAtByScope.get(key) || 0,
    stateStatus: storeState.stateStatus,
    profileUnavailable: storeState.profileUnavailable,
    profileEnabled: storeState.profileEnabled,
    profileLabel: storeState.profileLabel,
    profileKey: storeState.profileKey,
    allowFullAccess: storeState.allowFullAccess,
    defaultRuntimeMode: storeState.defaultRuntimeMode,
    settingsUrl: storeState.settingsUrl,
    defaultProvider: storeState.defaultProvider,
    defaultModel: storeState.defaultModel,
    ttlDays: storeState.ttlDays,
    modelSignature: storeState.modelSignature,
    boundCount: storeState.boundCount,
    expiredCount: storeState.expiredCount,
  })
}

function isSameData(a, b) {
  if (a === b) return true
  if (a == null || b == null) return false
  if (typeof a === 'object' || typeof b === 'object') {
    try {
      return JSON.stringify(a) === JSON.stringify(b)
    } catch {
      return false
    }
  }
  return false
}

function emit() {
  for (const fn of listeners) {
    try {
      fn()
    } catch {
      // ignore subscriber errors
    }
  }
}

function setStore(patch) {
  Object.assign(storeState, patch)
  captureScopeSnapshot()
  emit()
}

// Only emit when the snapshot fields actually changed; avoids needless full re-renders on poll.
function applyPatch(patch) {
  const changed = {}
  let any = false
  for (const key of Object.keys(patch || {})) {
    if (!isSameData(storeState[key], patch[key])) {
      changed[key] = patch[key]
      any = true
    }
  }
  if (!any) return false
  Object.assign(storeState, changed)
  captureScopeSnapshot()
  emit()
  return true
}

function isProfileBlocked() {
  return Boolean(storeState.profileUnavailable || storeState.profileEnabled === false)
}

const META_TIMEOUTS = { state: 15000, profile: 12000, providers: 12000, projects: 10000, threads: 15000 }

function switchScope(connectionId, profile) {
  const conn = String(connectionId || 'local')
  const nextKey = buildScopeKey(conn, profile)
  if (nextKey === storeState.scopeKey && conn === storeState.connectionId && profile === storeState.profile) return false
  captureScopeSnapshot()
  scopeEpoch += 1
  noticeFetchSeq += 1
  pollFailures = 0
  pollRounds = 0
  lastNoticeSince = null
  for (const key of Object.keys(inflight)) inflight[key] = null
  for (const key of Object.keys(resourceSeq)) resourceSeq[key] += 1
  const snap = snapshotsByScope.get(nextKey)
  const base = {
    scopeKey: nextKey,
    connectionId: conn,
    profile,
    drawerStack: [],
    composerMenuOpen: false,
    composerMenuAnchor: null,
    error: null,
    loading: false,
  }
  if (snap) {
    if (typeof snap.ttlDays === 'number') ttlInitialized = true
    setStore({
      ...base,
      threads: snap.threads || [],
      counts: snap.counts || defaultCounts(),
      stateInfo: snap.stateInfo || null,
      providers: snap.providers || [],
      projects: snap.projects || [],
      loadedOnce: Boolean(snap.loadedOnce),
      stateStatus: snap.stateStatus || 'loading',
      profileUnavailable: Boolean(snap.profileUnavailable),
      profileEnabled: snap.profileEnabled !== false,
      profileLabel: snap.profileLabel || profile,
      profileKey: snap.profileKey || null,
      allowFullAccess: Boolean(snap.allowFullAccess),
      defaultRuntimeMode: snap.defaultRuntimeMode || 'approval-required',
      settingsUrl: snap.settingsUrl || DEFAULT_SETTINGS_URL,
      defaultProvider: snap.defaultProvider ?? null,
      defaultModel: snap.defaultModel ?? null,
      ttlDays: snap.ttlDays || 14,
      modelSignature: snap.modelSignature ?? null,
      boundCount: snap.boundCount ?? 0,
      expiredCount: snap.expiredCount ?? 0,
    })
  } else {
    ttlInitialized = false
    setStore({
      ...base,
      threads: [],
      providers: [],
      projects: [],
      stateInfo: null,
      browserSession: null,
      counts: defaultCounts(),
      loadedOnce: false,
      stateStatus: 'loading',
      profileUnavailable: false,
      profileEnabled: true,
      profileLabel: profile,
      profileKey: null,
      allowFullAccess: false,
      defaultRuntimeMode: 'approval-required',
      settingsUrl: DEFAULT_SETTINGS_URL,
      defaultProvider: null,
      defaultModel: null,
      ttlDays: 14,
      modelSignature: null,
      providersUpdatedAt: null,
      pendingEnable: [],
      lastScan: null,
      boundCount: 0,
      expiredCount: 0,
    })
  }
  return true
}

function applyStateValue(val) {
  if (!val || typeof val !== 'object') return
  const patch = {}
  patch.stateInfo = val
  patch.stateStatus = deriveStateStatus(val, storeState.stateStatus, false, false)
  patch.profileUnavailable = false
  if (val.browserSession !== undefined) patch.browserSession = val.browserSession
  const ttlValue = val.ttlDays ?? val.defaultTtlDays
  if (!ttlInitialized && typeof ttlValue === 'number') {
    patch.ttlDays = ttlValue
    ttlInitialized = true
  }
  if (val.counts) patch.counts = val.counts
  if (typeof val.boundCount === 'number') patch.boundCount = val.boundCount
  if (typeof val.expiredCount === 'number') patch.expiredCount = val.expiredCount
  if (val.modelSignature) patch.modelSignature = val.modelSignature
  if (val.providersUpdatedAt) patch.providersUpdatedAt = val.providersUpdatedAt
  if (Array.isArray(val.pendingEnable)) patch.pendingEnable = val.pendingEnable
  if (typeof val.webBaseUrl === 'string' && isLoopbackUrl(val.webBaseUrl)) {
    patch.settingsUrl = val.webBaseUrl.replace(/\/+$/, '') + '/settings/providers'
  }
  if (typeof val.profileEnabled === 'boolean') patch.profileEnabled = val.profileEnabled
  if (typeof val.profileKey === 'string') patch.profileKey = val.profileKey
  if (typeof val.profileLabel === 'string') patch.profileLabel = val.profileLabel
  if (typeof val.allowFullAccess === 'boolean') patch.allowFullAccess = val.allowFullAccess
  if (typeof val.defaultRuntimeMode === 'string') patch.defaultRuntimeMode = val.defaultRuntimeMode
  lastLoadedAtByScope.set(storeState.scopeKey, Date.now())
  applyPatch(patch)
}

function applyStateError(err) {
  if (!err) return
  const status = Number(err.status || 0)
  const patch = {}
  if (status === 404) patch.profileUnavailable = true
  if (status === 423 || err.code === 'profile_disabled') patch.profileEnabled = false
  patch.stateStatus = deriveStateStatus(null, storeState.stateStatus, true, isTransientApiError(err))
  applyPatch(patch)
}

function applyProviderError(err) {
  if (!err) return
  const status = Number(err.status || 0)
  if (status === 423 || err.code === 'profile_disabled') applyPatch({ profileEnabled: false })
}

function refreshStateResource(force = false) {
  if (!CTX) return Promise.resolve(false)
  if (inflight.state && !force) return inflight.state
  const epoch = scopeEpoch
  const seq = ++resourceSeq.state
  const p = api('/state', { timeoutMs: META_TIMEOUTS.state })
    .then(res => {
      if (epoch !== scopeEpoch || seq !== resourceSeq.state) return false
      applyStateValue(res)
      return true
    })
    .catch(err => {
      if (epoch !== scopeEpoch || seq !== resourceSeq.state) return false
      applyStateError(err)
      return false
    })
    .finally(() => {
      if (inflight.state === p) inflight.state = null
    })
  inflight.state = p
  return p
}

function refreshProfileResource(force = false) {
  if (!CTX) return Promise.resolve(false)
  if (inflight.profile && !force) return inflight.profile
  const epoch = scopeEpoch
  const seq = ++resourceSeq.profile
  const p = api('/profile', { timeoutMs: META_TIMEOUTS.profile })
    .then(pv => {
      if (epoch !== scopeEpoch || seq !== resourceSeq.profile) return false
      if (!pv || typeof pv !== 'object') return true
      const patch = {}
      if (typeof pv.enabled === 'boolean') patch.profileEnabled = pv.enabled
      if (typeof pv.profileKey === 'string') patch.profileKey = pv.profileKey
      if (typeof pv.profileLabel === 'string') patch.profileLabel = pv.profileLabel
      if (typeof pv.allowFullAccess === 'boolean') patch.allowFullAccess = pv.allowFullAccess
      if (typeof pv.defaultRuntimeMode === 'string') patch.defaultRuntimeMode = pv.defaultRuntimeMode
      if (Object.keys(patch).length > 0) patch.profileUnavailable = false
      if (Object.keys(patch).length > 0) applyPatch(patch)
      else if (storeState.profileUnavailable) applyPatch({ profileUnavailable: false })
      return true
    })
    .catch(err => {
      if (epoch !== scopeEpoch || seq !== resourceSeq.profile) return false
      if (err) {
        const status = Number(err.status || 0)
        if (status === 404) applyPatch({ profileUnavailable: true })
        if (status === 423 || err.code === 'profile_disabled') applyPatch({ profileEnabled: false })
      }
      return false
    })
    .finally(() => {
      if (inflight.profile === p) inflight.profile = null
    })
  inflight.profile = p
  return p
}

function applyProvidersValue(pv) {
  if (!pv || typeof pv !== 'object') return
  const oldSig = storeState.modelSignature
  const newSig = pv.modelSignature || null
  const patch = { providers: pv.providers || [], profileUnavailable: false }
  if (pv.settingsUrl && isLoopbackUrl(pv.settingsUrl)) patch.settingsUrl = pv.settingsUrl
  if (pv.defaultProvider !== undefined) patch.defaultProvider = pv.defaultProvider
  if (pv.defaultModel !== undefined) patch.defaultModel = pv.defaultModel
  if (newSig) patch.modelSignature = newSig
  if (pv.refreshedAt) patch.providersUpdatedAt = pv.refreshedAt
  if (Array.isArray(pv.pendingEnable)) patch.pendingEnable = pv.pendingEnable
  lastLoadedAtByScope.set(storeState.scopeKey, Date.now())
  applyPatch(patch)
  if (diffModelSignature(oldSig, newSig)) {
    notify('info', tr('models.updated'))
  }
}

function refreshProvidersResource(force = false, path = '/providers') {
  if (!CTX) return Promise.resolve(false)
  if (inflight.providers && !force) return inflight.providers
  const epoch = scopeEpoch
  const seq = ++resourceSeq.providers
  const p = api(path, { timeoutMs: META_TIMEOUTS.providers })
    .then(pv => {
      if (epoch !== scopeEpoch || seq !== resourceSeq.providers) return false
      applyProvidersValue(pv)
      return true
    })
    .catch(err => {
      if (epoch !== scopeEpoch || seq !== resourceSeq.providers) return false
      applyProviderError(err)
      return false
    })
    .finally(() => {
      if (inflight.providers === p) inflight.providers = null
    })
  inflight.providers = p
  return p
}

function refreshProjectsResource(force = false) {
  if (!CTX) return Promise.resolve(false)
  if (inflight.projects && !force) return inflight.projects
  const epoch = scopeEpoch
  const seq = ++resourceSeq.projects
  const p = api('/projects', { timeoutMs: META_TIMEOUTS.projects })
    .then(res => {
      if (epoch !== scopeEpoch || seq !== resourceSeq.projects) return false
      const patch = { projects: res?.projects || [] }
      if (storeState.profileUnavailable) patch.profileUnavailable = false
      lastLoadedAtByScope.set(storeState.scopeKey, Date.now())
      applyPatch(patch)
      return true
    })
    .catch(err => {
      if (epoch !== scopeEpoch || seq !== resourceSeq.projects) return false
      applyProviderError(err)
      return false
    })
    .finally(() => {
      if (inflight.projects === p) inflight.projects = null
    })
  inflight.projects = p
  return p
}

function refreshMeta(opts = {}) {
  if (!CTX) return Promise.resolve([])
  const force = opts.force === true
  // Each endpoint lands independently so one slow/timed-out probe never blocks the rest.
  return Promise.all([
    refreshStateResource(force),
    refreshProfileResource(force),
    refreshProvidersResource(force),
    refreshProjectsResource(force),
  ])
}

function refreshProvidersLight(opts = {}) {
  if (!CTX || isProfileBlocked()) return Promise.resolve(false)
  return refreshProvidersResource(opts.force === true, '/providers?refresh=false')
}

function refreshThreads(opts = {}) {
  if (!CTX) return Promise.resolve([])
  const force = opts.force === true
  const background = opts.background === true
  if (inflight.threads && !force) return inflight.threads
  const epoch = scopeEpoch
  const seq = ++resourceSeq.threads
  if (!background) applyPatch({ loading: true })
  const sessionIds = opts.sessionIds !== undefined ? opts.sessionIds : storeState.sessionIds
  const hermesSessionId = opts.hermesSessionId !== undefined ? opts.hermesSessionId : storeState.hermesSessionId
  const body = {
    workspace: opts.workspace !== undefined ? opts.workspace : undefined,
    hermesSessionId: hermesSessionId || undefined,
    hermesSessionIds: Array.isArray(sessionIds) ? sessionIds : undefined,
    cwd: opts.cwd !== undefined ? opts.cwd : (storeState.cwd || undefined),
    ttlDays: opts.ttlDays !== undefined ? opts.ttlDays : storeState.ttlDays,
    includeArchived: false,
  }
  const p = api('/threads', {
    method: 'POST',
    body: JSON.stringify(body),
    timeoutMs: META_TIMEOUTS.threads,
  })
    .then(d => {
      if (epoch !== scopeEpoch || seq !== resourceSeq.threads) return storeState.threads
      const patch = {
        threads: d?.threads || [],
        counts: d?.counts || storeState.counts,
        boundCount: d?.boundCount ?? 0,
        expiredCount: d?.expiredCount ?? 0,
        loading: false,
        loadedOnce: true,
        error: null,
        profileUnavailable: false,
      }
      const ttlValue = d?.ttlDays ?? d?.defaultTtlDays
      if (!ttlInitialized && typeof ttlValue === 'number') {
        patch.ttlDays = ttlValue
        ttlInitialized = true
      }
      lastLoadedAtByScope.set(storeState.scopeKey, Date.now())
      applyPatch(patch)
      notifyPendingApprovals(patch.threads)
      return patch.threads
    })
    .catch(e => {
      if (epoch !== scopeEpoch || seq !== resourceSeq.threads) return storeState.threads
      const patch = { loading: false, loadedOnce: true }
      if (!isTransientApiError(e)) patch.error = localizedError(e, tr)
      if (Number(e?.status || 0) === 423 || e?.code === 'profile_disabled') patch.profileEnabled = false
      applyPatch(patch)
      return null
    })
    .finally(() => {
      if (inflight.threads === p) inflight.threads = null
    })
  inflight.threads = p
  return p
}

function announceNotice(n) {
  if (!n) return
  const kind = String(n.kind || '').toLowerCase()
  const alias = n.alias || (n.threadId ? displayAlias({ threadId: n.threadId }) : '?')
  const detail = n.summary || n.title || n.batchId || ''
  if (kind === 'approval') {
    notify('warning', `${tr('approval.notify_title')}: ${tr('approval.notify_body', alias, detail)}`)
    return
  }
  if (kind === 'batch') {
    notify('success', `${tr('notice.batch_title')}: ${tr('notice.batch_body', alias, detail)}`)
    return
  }
  if (kind === 'completed' || kind === 'done' || kind === 'finished') {
    notify('success', `${tr('notice.completed_title')}: ${tr('notice.completed_body', alias, detail)}`)
    return
  }
  notify('info', `${tr('notice.generic_title')}: ${tr('notice.generic_body', alias, detail)}`)
}

async function refreshNotices() {
  if (!CTX || isProfileBlocked()) return true
  const epoch = scopeEpoch
  const seq = ++noticeFetchSeq
  try {
    const qs = lastNoticeSince ? `?since=${encodeURIComponent(lastNoticeSince)}` : ''
    const res = await api(`/notices${qs}`, { timeoutMs: 8000 })
    if (epoch !== scopeEpoch || seq !== noticeFetchSeq) return true
    const list = Array.isArray(res?.notices) ? res.notices : []
    const fresh = []
    for (const n of list) {
      const id = String(n?.id || '').trim()
      if (!id || seenNoticeIds.has(id)) continue
      seenNoticeIds.add(id)
      fresh.push(n)
      const ts = String(n?.createdAt || '')
      if (ts && (!lastNoticeSince || ts > lastNoticeSince)) lastNoticeSince = ts
    }
    for (const n of fresh) announceNotice(n)
    if (fresh.length > 0) {
      const ids = fresh.map(n => String(n.id))
      try {
        await api('/notices/ack', { method: 'POST', body: JSON.stringify({ ids }), timeoutMs: 8000 })
      } catch {
        // legacy backend without /notices/ack
      }
    }
    if (seenNoticeIds.size > 500) {
      const keep = Array.from(seenNoticeIds).slice(-400)
      seenNoticeIds.clear()
      for (const id of keep) seenNoticeIds.add(id)
    }
    return true
  } catch {
    // 404 / unsupported endpoint on older backends: silently ignore
    return true
  }
}

function schedulePoll(delay) {
  if (pollTimer) clearTimeout(pollTimer)
  const gen = pollGeneration
  pollTimer = setTimeout(() => {
    pollTimer = null
    if (gen !== pollGeneration) return
    pollTick()
  }, Math.max(1000, Number(delay) || POLL_BASE_MS))
}

function onVisibilityChange() {
  if (typeof document === 'undefined' || document.hidden) return
  pollFailures = 0
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
  refreshMeta()
  refreshThreads()
  refreshNotices()
  schedulePoll(nextPollDelayMs(0, POLL_BASE_MS))
}

async function pollTick() {
  if (!CTX) {
    schedulePoll(nextPollDelayMs(0, POLL_BASE_MS))
    return
  }
  if (typeof document !== 'undefined' && document.hidden) {
    schedulePoll(nextPollDelayMs(0, POLL_BASE_MS))
    return
  }
  const epoch = scopeEpoch
  pollRounds += 1
  let ok = true
  try {
    const jobs = []
    if (!isProfileBlocked()) {
      jobs.push(refreshThreads({ background: true }))
      if (pollRounds % 3 === 0) jobs.push(refreshProvidersLight())
      jobs.push(refreshNotices())
    }
    if (storeState.stateStatus !== 'ready') {
      jobs.push(refreshStateResource())
    }
    const results = await Promise.all(jobs)
    ok = results.every(Boolean)
  } catch {
    ok = false
  }
  if (epoch !== scopeEpoch) {
    pollFailures = 0
  } else if (ok) {
    pollFailures = 0
  } else {
    pollFailures += 1
  }
  schedulePoll(nextPollDelayMs(pollFailures, POLL_BASE_MS))
}

function ensurePolling() {
  if (pollTimer) return
  if (!visibilityBound && typeof document !== 'undefined' && document.addEventListener) {
    document.addEventListener('visibilitychange', onVisibilityChange)
    visibilityBound = true
  }
  pollGeneration += 1
  pollRounds = 0
  pollFailures = 0
  refreshMeta()
  refreshThreads()
  refreshNotices()
  schedulePoll(nextPollDelayMs(0, POLL_BASE_MS))
}

function stopPolling() {
  pollGeneration += 1
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
  if (visibilityBound && typeof document !== 'undefined' && document.removeEventListener) {
    document.removeEventListener('visibilitychange', onVisibilityChange)
    visibilityBound = false
  }
}

function useStore() {
  const [, setTick] = useState(0)
  useEffect(() => {
    const fn = () => setTick(t => t + 1)
    listeners.add(fn)
    ensurePolling()
    return () => listeners.delete(fn)
  }, [])
  return storeState
}

function useHostSignalValue(signal) {
  if (signal === undefined || signal === null) return undefined
  if (typeof signal !== 'object' && typeof signal !== 'function') return signal
  return useValue(signal)
}

function useHostContext() {
  const storedId = useValue(host.state.focusedStoredSessionId)
  const liveId = useValue(host.state.focusedSessionId)
  const cwd = useValue(host.state.cwd)
  const profile = useValue(host.state.profile)
  const focusedProfile = useValue(host.state.focusedSessionProfile)
  const hostState = host.state || {}
  const connectionIdRaw = useHostSignalValue(hostState.connectionId)
  const gatewayRaw = useHostSignalValue(hostState.gateway)
  const connectionFallback =
    typeof hostState.connectionId === 'string' ? hostState.connectionId :
    typeof hostState.gateway === 'string' ? hostState.gateway : 'local'
  const connectionId = String(connectionIdRaw || gatewayRaw || connectionFallback || 'local')
  const effectiveProfile = String(focusedProfile || profile || 'default')
  const scopeKey = buildScopeKey(connectionId, effectiveProfile)
  const sessionIds = useMemo(() => {
    const list = []
    for (const val of [storedId, liveId]) {
      if (val && !list.includes(val)) list.push(val)
    }
    return list
  }, [storedId, liveId])
  const hermesSessionId = sessionIds.length > 0 ? sessionIds[0] : null
  const sessionKey = sessionIds.join('|')
  const switchTimerRef = useRef(null)
  const sessionTimerRef = useRef(null)
  const lastScopeRef = useRef(storeState.scopeKey)

  // Debounce (connection, profile, session) switches into one refresh burst; restore
  // cached scope snapshots immediately so the UI never flashes "Setup needed".
  useEffect(() => {
    if (storeState.scopeKey === scopeKey && storeState.profile === effectiveProfile && storeState.connectionId === connectionId) return
    switchScope(connectionId, effectiveProfile)
    if (switchTimerRef.current) clearTimeout(switchTimerRef.current)
    switchTimerRef.current = setTimeout(() => {
      switchTimerRef.current = null
      refreshMeta({ force: true })
      refreshThreads({ force: true, hermesSessionId, sessionIds, cwd: cwd || null })
      refreshNotices()
    }, 180)
    return () => {
      if (switchTimerRef.current) {
        clearTimeout(switchTimerRef.current)
        switchTimerRef.current = null
      }
    }
  }, [scopeKey])

  useEffect(() => {
    const sessionChanged = storeState.hermesSessionId !== hermesSessionId
    const cwdChanged = storeState.cwd !== (cwd || null)
    const idsChanged = storeState.sessionIds.join('|') !== sessionKey
    if (sessionChanged || cwdChanged || idsChanged) {
      setStore({ hermesSessionId, sessionIds, cwd: cwd || null })
    }
    const scopeChanged = lastScopeRef.current !== scopeKey
    lastScopeRef.current = scopeKey
    if ((sessionChanged || idsChanged) && !scopeChanged) {
      if (sessionTimerRef.current) clearTimeout(sessionTimerRef.current)
      sessionTimerRef.current = setTimeout(() => {
        sessionTimerRef.current = null
        refreshThreads({ force: true, hermesSessionId, sessionIds, cwd: cwd || null })
      }, 180)
    }
    return () => {
      if (sessionTimerRef.current) {
        clearTimeout(sessionTimerRef.current)
        sessionTimerRef.current = null
      }
    }
  }, [sessionKey, cwd, scopeKey])

  return { hermesSessionId, sessionIds, cwd: cwd || null, profile: effectiveProfile, connectionId, scopeKey }
}

const storeActions = {
  openDrawer(threadId) {
    if (!threadId) return
    setStore({ drawerStack: [threadId], composerMenuOpen: false, composerMenuAnchor: null })
  },
  pushDrawer(threadId) {
    if (!threadId) return
    const cur = storeState.drawerStack
    if (cur[cur.length - 1] === threadId) return
    setStore({ drawerStack: [...cur, threadId] })
  },
  replaceDrawer(threadId) {
    if (!threadId) return
    const cur = storeState.drawerStack
    if (cur.length === 0) {
      setStore({ drawerStack: [threadId], composerMenuOpen: false, composerMenuAnchor: null })
      return
    }
    if (cur[cur.length - 1] === threadId) return
    setStore({ drawerStack: [...cur.slice(0, -1), threadId] })
  },
  popDrawer() {
    setStore({ drawerStack: storeState.drawerStack.slice(0, -1) })
  },
  closeDrawer() {
    setStore({ drawerStack: [] })
  },
  toggleComposerMenu(anchor = null) {
    if (storeState.composerMenuOpen) {
      setStore({ composerMenuOpen: false, composerMenuAnchor: null })
    } else {
      setStore({ composerMenuOpen: true, composerMenuAnchor: anchor || null, drawerStack: [] })
    }
  },
  closeComposerMenu() {
    if (!storeState.composerMenuOpen && !storeState.composerMenuAnchor) return
    setStore({ composerMenuOpen: false, composerMenuAnchor: null })
  },
  closeAllMenus() {
    setStore({ composerMenuOpen: false, composerMenuAnchor: null })
  },
  async setTtlDays(days) {
    if (days !== 7 && days !== 30) return
    ttlInitialized = true
    setStore({ ttlDays: days })
    try {
      await api('/settings', { method: 'POST', body: JSON.stringify({ ttlDays: days, defaultTtlDays: days }) })
    } catch {
      // ignore; explicit settings action
    }
    await refreshThreads({ force: true, ttlDays: days })
  },
  async bindThread(threadId, bind = true, alias) {
    const sid = storeState.hermesSessionId
    const res = await api('/thread/bind', {
      method: 'POST',
      body: JSON.stringify({
        threadId,
        hermesSessionId: sid || undefined,
        hermesSessionIds: storeState.sessionIds || undefined,
        bind,
        alias: alias || undefined,
      }),
    })
    await refreshThreads({ force: true })
    return res
  },
  async mentionThread(thread) {
    if (!thread?.threadId) return
    const alias = displayAlias(thread)
    if (!isThreadBound(thread, storeState.sessionIds) && storeState.hermesSessionId) {
      try {
        await storeActions.bindThread(thread.threadId, true)
      } catch {
        // continue insertion; backend still resolves by alias
      }
    }
    const ok = insertIntoComposer(`@t3:${alias} `)
    if (ok) storeActions.closeAllMenus()
  },
  distillThread(thread) {
    if (!thread?.threadId && !thread?.alias) return
    const alias = displayAlias(thread)
    if (thread?.threadId && storeState.hermesSessionId && !isThreadBound(thread, storeState.sessionIds)) {
      storeActions.bindThread(thread.threadId, true).catch(() => {})
    }
    const prompt = buildDistillPrompt(alias)
    const run = () => {
      const res = submitToComposer(prompt)
      if (res.ok) {
        storeActions.closeAllMenus()
        storeActions.closeDrawer()
        notify('info', tr(res.submitted ? 'detail.distill_started' : 'detail.distill_filled'))
      }
    }
    const onConsole =
      typeof window !== 'undefined' &&
      (String(window.location?.pathname || '').startsWith('/t3agents') ||
        String(window.location?.hash || '').startsWith('#/t3agents'))
    if (onConsole) {
      const target = storeState.hermesSessionId ? `/${encodeURIComponent(storeState.hermesSessionId)}` : '/'
      host.navigate(target)
      setTimeout(run, 180)
    } else {
      run()
    }
  },
  async archiveThread(threadId) {
    if (!threadId) return null
    const res = await api('/thread/archive', {
      method: 'POST',
      body: JSON.stringify({ threadId }),
    })
    const stack = storeState.drawerStack || []
    if (stack.includes(threadId)) {
      setStore({ drawerStack: stack.filter(id => id !== threadId) })
    }
    notify('success', tr('notify.success'))
    await refreshThreads({ force: true })
    await refreshMeta()
    return res
  },
  async deleteThread(threadId) {
    if (!threadId) return null
    const res = await api('/thread/delete', {
      method: 'POST',
      body: JSON.stringify({ threadId }),
    })
    const stack = storeState.drawerStack || []
    if (stack.includes(threadId)) {
      setStore({ drawerStack: stack.filter(id => id !== threadId) })
    }
    notify('success', tr('notify.success'))
    await refreshThreads({ force: true })
    await refreshMeta()
    return res
  },
  async archiveExpired(olderThanDays) {
    const days = Number(olderThanDays) > 0 ? Number(olderThanDays) : 14
    const res = await api('/thread/archive', {
      method: 'POST',
      body: JSON.stringify({ olderThanDays: days }),
    })
    notify('success', tr('notify.success'))
    await refreshThreads({ force: true })
    await refreshMeta()
    return res
  },
  async refreshModels(opts = {}) {
    const body = { refreshModels: true, restartService: Boolean(opts.restartService), confirmRestart: Boolean(opts.confirmRestart) }
    const res = await api('/providers/refresh', { method: 'POST', body: JSON.stringify(body), timeoutMs: 60000 })
    const patch = { providers: res?.providers || [] }
    if (res?.modelSignature) patch.modelSignature = res.modelSignature
    if (res?.refreshedAt) patch.providersUpdatedAt = res.refreshedAt
    setStore(patch)
    return res
  },
  async scanProviders() {
    // Read-only scan: never writes T3 settings; callers confirm before applying.
    const res = await api('/providers/scan', {
      method: 'POST',
      body: JSON.stringify({ apply: false }),
      timeoutMs: 60000,
    })
    const patch = { lastScan: res }
    if (Array.isArray(res?.providers)) patch.providers = res.providers
    if (res?.modelSignature) patch.modelSignature = res.modelSignature
    if (Array.isArray(res?.pendingEnable)) patch.pendingEnable = res.pendingEnable
    if (res?.settingsUrl && isLoopbackUrl(res.settingsUrl)) patch.settingsUrl = res.settingsUrl
    setStore(patch)
    return res
  },
  async applyPendingClis(drivers, opts = {}) {
    const body = { apply: true, confirm: true, drivers }
    if (opts && opts.enableDisabled) body.enableDisabled = true
    const res = await api('/providers/scan', {
      method: 'POST',
      body: JSON.stringify(body),
      timeoutMs: 60000,
    })
    const patch = { lastScan: res }
    if (Array.isArray(res?.providers)) patch.providers = res.providers
    if (Array.isArray(res?.pendingEnable)) patch.pendingEnable = res.pendingEnable
    setStore(patch)
    return res
  },
  async updateProfile(patch) {
    const res = await api('/profile', { method: 'PUT', body: JSON.stringify(patch) })
    const next = {}
    if (typeof res?.enabled === 'boolean') next.profileEnabled = res.enabled
    if (typeof res?.allowFullAccess === 'boolean') next.allowFullAccess = res.allowFullAccess
    if (typeof res?.defaultRuntimeMode === 'string') next.defaultRuntimeMode = res.defaultRuntimeMode
    setStore(next)
    if (res?.enabled === false) setStore({ composerMenuOpen: false, composerMenuAnchor: null, drawerStack: [] })
    return res
  },
  respondApproval(threadId, requestId, decision) {
    return respondThreadApproval(threadId, requestId, decision, tr)
  },
}

function insertIntoComposer(text) {
  try {
    host.composer?.insertText?.(null, text, { mode: 'inline' })
    host.composer?.focus?.(null)
    return true
  } catch (e) {
    notify('error', e?.message || tr('error.unknown'))
    return false
  }
}

function submitToComposer(text) {
  try {
    if (typeof host.composer?.submit === 'function') {
      const submitted = host.composer.submit(null, text)
      if (submitted !== false) return { ok: true, submitted: true }
    }
  } catch {
    // fallback to insertIntoComposer below
  }
  const inserted = insertIntoComposer(text)
  return { ok: inserted, submitted: false }
}

// #22 shared approval responder used by ThreadDetail and inline DirectiveCard.
async function respondThreadApproval(threadId, requestId, decision, t) {
  if (!threadId || !requestId || !decision) return false
  const translate = typeof t === 'function' ? t : tr
  try {
    await api('/thread/approval/respond', {
      method: 'POST',
      body: JSON.stringify({ threadId, requestId, decision }),
    })
    notify('success', decision === 'decline' ? translate('approval.declined') : translate('approval.approved'))
    await refreshThreads({ force: true })
    return true
  } catch (e) {
    notify('error', localizedError(e, translate))
    return false
  }
}

// ---------------------------------------------------------------------------
// Shared UI pieces
// ---------------------------------------------------------------------------

function T3AgentsIcon({ size = 16, className, style }) {
  return jsx('svg', {
    viewBox: T3AGENTS_ICON_VIEWBOX,
    width: size,
    height: size,
    fill: 'currentColor',
    className: cn('shrink-0', className),
    style,
    'aria-hidden': 'true',
    children: jsx('path', {
      d: T3AGENTS_ICON_PATH,
      stroke: 'currentColor',
      strokeWidth: 0.45,
      strokeLinejoin: 'miter',
    }),
  })
}

function ProviderIcon({ provider, size = 16, className }) {
  const key = resolveProviderIconKey(provider)
  const icon = key ? PROVIDER_ICONS[key] : null
  if (!icon) {
    return jsx(T3AgentsIcon, {
      size,
      className: cn('t3l-icon-themed', className),
    })
  }
  if (icon.kind === 'image') {
    return jsx('img', {
      src: icon.dataUrl,
      alt: key,
      width: size,
      height: size,
      className: cn('shrink-0 rounded-sm object-contain', className),
      style: { width: size, height: size },
    })
  }
  const useThemed = Boolean(icon.themed || (!icon.fill && !icon.paths?.some(p => p.fill)))
  return jsx('svg', {
    viewBox: icon.viewBox,
    width: size,
    height: size,
    fill: useThemed ? 'currentColor' : icon.fill || 'none',
    fillRule: icon.fillRule || undefined,
    className: cn('shrink-0', useThemed && 't3l-icon-themed', className),
    'aria-hidden': 'true',
    children: (icon.paths || []).map((p, idx) =>
      jsx(
        'path',
        {
          d: p.d,
          fill: p.fill || undefined,
          fillRule: p.fillRule || undefined,
          className: p.fillLight && p.fillDark ? 't3l-opencode-inner' : undefined,
        },
        idx
      )
    ),
  })
}

function statusDot(status, waitingForInput, t) {
  const effective = waitingForInput ? 'waiting' : status
  const pulsing = RUNNING_PULSE_STATUSES.has(effective)
  return jsx('span', {
    className: cn('t3l-dot', pulsing && 't3l-dot-pulse'),
    style: { background: STATUS_COLORS[effective] || 'var(--ui-text-quaternary)' },
    title: t ? t(`status.${effective || 'unknown'}`) : statusLabel(effective),
  })
}

function ApprovalBadge({ t }) {
  return jsx('span', {
    className: 'text-[10px] px-1.5 py-0.5 rounded shrink-0 font-medium',
    style: {
      color: 'var(--ui-status-warning, #e6b450)',
      background: 'color-mix(in srgb, var(--ui-status-warning, #e6b450) 12%, transparent)',
    },
    children: t('approval.pending_badge'),
  })
}

function AgentAvatar({ provider, status, waitingForInput, size = 26, iconSize = 15, className, t }) {
  const effective = waitingForInput ? 'waiting' : status
  const pulsing = RUNNING_PULSE_STATUSES.has(effective)
  return jsxs('div', {
    className: cn('t3l-agent-avatar', className),
    style: { width: size, height: size },
    title: t ? t(`status.${effective || 'unknown'}`) : statusLabel(effective),
    children: [
      jsx(ProviderIcon, { provider, size: iconSize }),
      effective
        ? jsx('span', {
            className: cn('t3l-agent-avatar-dot', pulsing && 't3l-dot-pulse'),
            style: { background: STATUS_COLORS[effective] || 'var(--ui-text-quaternary)' },
          })
        : null,
    ],
  })
}

function bestProviderFor(providers, defaultProvider) {
  const ready = (providers || []).filter(p => p && p.ready !== false)
  const pool = ready.length > 0 ? ready : (providers || [])
  return (
    pool.find(p => (p.instanceId || p.providerInstanceId) === 'pi' || p.shortName === 'pi') ||
    pool.find(p => (p.instanceId || p.providerInstanceId) === defaultProvider) ||
    pool[0] ||
    null
  )
}

function providerIdOf(p) {
  return p?.instanceId || p?.providerInstanceId || ''
}

function HintsList({ stateInfo, t }) {
  const codes = Array.isArray(stateInfo?.setupHintCodes) ? stateInfo.setupHintCodes : []
  const hints = Array.isArray(stateInfo?.setupHints) ? stateInfo.setupHints : []
  if (codes.length > 0) {
    return codes.map((entry, idx) => {
      const key = `hint.${entry?.code}`
      const localized = t(key, ...(entry?.params?.drivers || (entry?.params?.days != null ? [entry.params.days] : [])))
      const text = localized && localized !== key ? localized : entry?.params?.message || hints[idx] || key
      return jsx('li', { children: text }, idx)
    })
  }
  if (hints.length > 0) return hints.map((h, idx) => jsx('li', { children: h }, idx))
  return [
    jsx('li', { children: t('setup.hint_default_1') }, 'd1'),
    jsx('li', { children: t('setup.hint_default_2') }, 'd2'),
  ]
}

function ProviderTools({ compact = false, includeThreads = false, t }) {
  const snap = useStore()
  const [refreshing, setRefreshing] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [applying, setApplying] = useState(false)
  const [restarting, setRestarting] = useState(false)

  const syncRefresh = async () => {
    if (refreshing) return
    setRefreshing(true)
    try {
      const jobs = [storeActions.refreshModels({})]
      if (includeThreads) {
        jobs.push(refreshThreads({ force: true }))
        jobs.push(refreshMeta())
      }
      const [res] = await Promise.all(jobs)
      if (includeThreads) {
        notify('success', t('toolbar.synced'))
      } else {
        notify('success', t('models.refreshed'))
      }
    } catch (e) {
      notify('error', localizedError(e, t))
    } finally {
      setRefreshing(false)
    }
  }

  const scan = async () => {
    if (scanning) return
    setScanning(true)
    try {
      let res = await storeActions.scanProviders()
      const pending = Array.isArray(res?.pendingEnable) ? res.pendingEnable : []
      const disabled = Array.isArray(res?.disabledInstalled) ? res.disabledInstalled : []
      const toEnable = Array.from(new Set([...pending, ...disabled]))
      let applied = null
      if (
        toEnable.length > 0 &&
        typeof window !== 'undefined' &&
        window.confirm(t('cli.enable_confirm', toEnable.join(', ')))
      ) {
        applied = await storeActions.applyPendingClis(toEnable, { enableDisabled: true })
      }
      if (applied) res = applied
      const installed = (res?.installedAgents || []).length || (res?.installedDrivers || []).length
      const newlyEnabled = applied?.applied?.newlyEnabled || applied?.newlyEnabled || res?.newlyEnabled || []
      notify('success', t('scan.summary', installed, res?.readyCount || 0, newlyEnabled))
    } catch (e) {
      notify('error', `${t('cli.scan_failed')}: ${localizedError(e, t)}`)
    } finally {
      setScanning(false)
    }
  }

  const restartT3 = async () => {
    if (restarting) return
    if (typeof window !== 'undefined' && !window.confirm(t('models.restart_confirm'))) return
    setRestarting(true)
    try {
      await storeActions.refreshModels({ restartService: true, confirmRestart: true })
      if (includeThreads) {
        await Promise.all([refreshThreads({ force: true }), refreshMeta()])
      }
      notify('success', t('models.restarted'))
    } catch (e) {
      notify('error', localizedError(e, t))
    } finally {
      setRestarting(false)
    }
  }

  const apply = async () => {
    if (applying) return
    const drivers = snap.pendingEnable || []
    if (drivers.length === 0) return
    if (typeof window !== 'undefined' && !window.confirm(t('cli.enable_confirm', drivers.join(', ')))) return
    setApplying(true)
    try {
      const res = await storeActions.applyPendingClis(drivers)
      notify('success', t('cli.enabled_ok', (res?.newlyEnabled || drivers).join(', ')))
    } catch (e) {
      notify('error', `${t('cli.enable_failed')}: ${localizedError(e, t)}`)
    } finally {
      setApplying(false)
    }
  }

  return jsxs('div', {
    className: cn('flex flex-col gap-1.5', compact ? 'items-start' : 'w-full'),
    children: [
      jsxs('div', {
        className: 'flex items-center gap-1.5 flex-wrap',
        children: includeThreads
          ? [
              jsxs('button', {
                type: 'button',
                onClick: syncRefresh,
                disabled: refreshing || restarting,
                className: 't3l-scan-btn',
                title: t('toolbar.sync_refresh'),
                children: [
                  jsx(Codicon, { name: refreshing ? 'loading' : 'sync', className: cn('text-[11px]', refreshing && 't3l-spin') }),
                  jsx('span', { children: refreshing ? t('toolbar.syncing') : t('toolbar.sync_refresh') }),
                ],
              }),
              jsxs('button', {
                type: 'button',
                onClick: restartT3,
                disabled: restarting || refreshing,
                className: 't3l-scan-btn',
                title: t('models.restart_t3'),
                children: [
                  jsx(Codicon, { name: restarting ? 'loading' : 'debug-restart', className: cn('text-[11px]', restarting && 't3l-spin') }),
                  jsx('span', { children: t('models.restart_t3') }),
                ],
              }),
            ]
          : [
              jsxs('button', {
                type: 'button',
                onClick: syncRefresh,
                disabled: refreshing || restarting,
                className: 't3l-scan-btn',
                title: t('models.refresh'),
                children: [
                  jsx(Codicon, { name: refreshing ? 'loading' : 'cloud-download', className: cn('text-[11px]', refreshing && 't3l-spin') }),
                  jsx('span', { children: refreshing ? t('models.refreshing') : t('models.refresh') }),
                ],
              }),
              jsxs('button', {
                type: 'button',
                onClick: scan,
                disabled: scanning || restarting,
                className: 't3l-scan-btn',
                title: t('cli.scan'),
                children: [
                  jsx(Codicon, { name: scanning ? 'loading' : 'search', className: cn('text-[11px]', scanning && 't3l-spin') }),
                  jsx('span', { children: scanning ? t('cli.scanning') : t('cli.scan') }),
                ],
              }),
              jsxs('button', {
                type: 'button',
                onClick: restartT3,
                disabled: restarting || refreshing,
                className: 't3l-scan-btn',
                title: t('models.restart_t3'),
                children: [
                  jsx(Codicon, { name: restarting ? 'loading' : 'debug-restart', className: cn('text-[11px]', restarting && 't3l-spin') }),
                  jsx('span', { children: t('models.restart_t3') }),
                ],
              }),
            ],
      }),
      (snap.pendingEnable || []).length > 0
        ? jsxs('div', {
            className: 'flex flex-col gap-1 text-[10.5px]',
            style: { color: 'var(--ui-status-warning, #e6b450)' },
            children: [
              jsx('div', { children: t('cli.pending_title', snap.pendingEnable.length) }),
              jsx('button', {
                type: 'button',
                onClick: apply,
                disabled: applying,
                className: 't3l-btn-soft self-start',
                children: applying ? t('common.saving') : t('cli.enable_button'),
              }),
            ],
          })
        : null,
    ],
  })
}

function EnvironmentSetupCard({ stateInfo, compact = false, t }) {
  const [retrying, setRetrying] = useState(false)
  const [ensuring, setEnsuring] = useState(false)
  const canConnect = Boolean(stateInfo?.t3CliFound && (!stateInfo?.healthy || !stateInfo?.tokenOk))

  const retry = async () => {
    if (retrying || ensuring) return
    setRetrying(true)
    try {
      await Promise.all([refreshMeta({ force: true }), refreshThreads({ force: true })])
    } finally {
      setRetrying(false)
    }
  }

  const ensure = async () => {
    if (ensuring || retrying) return
    setEnsuring(true)
    try {
      const res = await api('/service/ensure', { method: 'POST', body: '{}', timeoutMs: 60000 })
      await Promise.all([refreshMeta({ force: true }), refreshThreads({ force: true })])
      if (res?.ok && res?.healthy) {
        notify('success', t('setup.title'))
      } else {
        notify('error', localizedError(res || {}, t))
      }
    } catch (e) {
      notify('error', localizedError(e, t))
    } finally {
      setEnsuring(false)
    }
  }

  const base = (() => {
    if (stateInfo?.webBaseUrl && isLoopbackUrl(stateInfo.webBaseUrl)) return stateInfo.webBaseUrl
    if (stateInfo?.serverUrl && isLoopbackUrl(stateInfo.serverUrl)) return stateInfo.serverUrl
    return DEFAULT_LOOPBACK_BASE
  })()

  const issue = stateInfo?.error || stateInfo?.tokenError || (stateInfo?.readyProviders === 0 ? t('setup.no_providers') : t('setup.issue_default'))
  return jsxs('div', {
    className: cn('rounded-xl flex flex-col gap-2.5', compact ? 'p-3' : 'p-4'),
    style: {
      background: 'color-mix(in srgb, var(--ui-text-primary) 3%, transparent)',
      border: '1px solid var(--ui-stroke-secondary)',
      borderRadius: '12px',
    },
    children: [
      jsxs('div', {
        className: 'flex items-center gap-2',
        children: [
          jsx('span', { className: 't3l-dot', style: { background: 'var(--ui-status-warning, #e6b450)' } }),
          jsx('span', { className: 'text-[12.5px] font-semibold', style: { color: 'var(--ui-text-primary)' }, children: t('setup.title') }),
        ],
      }),
      jsx('div', { className: 'text-[11.5px] break-words', style: { color: 'var(--ui-red, #e06c75)' }, children: issue }),
      jsx('ul', {
        className: 'flex flex-col gap-1 pl-4 m-0 list-disc text-[11.5px]',
        style: { color: 'var(--ui-text-secondary)' },
        children: jsx(HintsList, { stateInfo, t }),
      }),
      jsxs('div', {
        className: 'flex items-center justify-end gap-2 pt-1 flex-wrap',
        children: [
          jsx('button', {
            type: 'button',
            onClick: e => openExternalUrl(base.replace(/\/+$/, '') + '/settings/providers'),
            className: 't3l-btn-soft',
            children: t('setup.open_console'),
          }),
          jsx('button', {
            type: 'button',
            onClick: retry,
            disabled: retrying || ensuring,
            className: canConnect ? 't3l-btn-soft' : 't3l-btn-accent',
            children: retrying ? t('setup.scanning') : t('setup.rescan'),
          }),
          canConnect
            ? jsx('button', {
                type: 'button',
                onClick: ensure,
                disabled: ensuring || retrying,
                className: 't3l-btn-primary',
                children: ensuring ? t('setup.connecting') : t('setup.connect'),
              })
            : null,
        ],
      }),
    ],
  })
}

function ScanHint({ providers, settingsUrl, t }) {
  const pending = (providers || []).filter(p => p && p.statusCode === 'needs_auth')
  if (pending.length === 0) return null
  const names = pending.map(p => p.displayName || p.shortName || providerIdOf(p)).join(', ')
  const target = settingsUrl && isLoopbackUrl(settingsUrl) ? settingsUrl : DEFAULT_SETTINGS_URL
  return jsx('button', {
    type: 'button',
    onClick: e => openExternalUrl(target),
    className: 't3l-login-hint',
    children: `${names} ->`,
  })
}

function LaunchForm({ defaultWorkspace, hermesSessionId, sessionIds, onLaunched, onCancel, compact = false }) {
  const t = useT()
  const snap = useStore()
  const providers = snap.providers || []
  const defaultProv = useMemo(() => bestProviderFor(providers, snap.defaultProvider), [providers, snap.defaultProvider])

  const [workspace, setWorkspace] = useState(defaultWorkspace || '')
  const [providerId, setProviderId] = useState('')
  const [model, setModel] = useState('')
  const [thinkingLevel, setThinkingLevel] = useState('')
  const [runtimeMode, setRuntimeMode] = useState('')
  const [alias, setAlias] = useState('')
  const [prompt, setPrompt] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [err, setErr] = useState(null)

  useEffect(() => {
    if (!workspace && defaultWorkspace) setWorkspace(defaultWorkspace)
  }, [defaultWorkspace])

  useEffect(() => {
    if (!providerId && defaultProv) {
      const pid = providerIdOf(defaultProv)
      const rec = reconcileSelection({ providerId: pid, model: '', thinkingLevel: '', runtimeMode: '' }, providers, snap.defaultRuntimeMode)
      setProviderId(rec.providerId || pid)
      setModel(rec.model || pickDefaultModelId(defaultProv.models || []))
      setThinkingLevel('')
      setRuntimeMode(rec.runtimeMode || '')
    }
  }, [defaultProv, providerId, providers, snap.defaultRuntimeMode])

  const selectedProvider = useMemo(
    () => providers.find(p => providerIdOf(p) === providerId) || defaultProv || null,
    [providers, providerId, defaultProv]
  )
  const models = selectedProvider?.models || []
  const selectedModelObj = useMemo(() => models.find(m => m.id === model) || null, [models, model])
  const thinkingOpt = useMemo(() => {
    if (!selectedModelObj) return null
    const opts = Array.isArray(selectedModelObj.options) ? selectedModelObj.options : []
    const found = opts.find(o => o && o.isThinking && Array.isArray(o.values))
    if (found) return found
    if (selectedModelObj.supportsThinking && Array.isArray(selectedModelObj.thinkingValues) && selectedModelObj.thinkingValues.length > 0) {
      return {
        id: selectedModelObj.thinkingOptionId || 'thinking',
        values: selectedModelObj.thinkingValues,
        default: selectedModelObj.thinkingDefault ?? '',
      }
    }
    return null
  }, [selectedModelObj])

  // Reconcile selections whenever the provider model catalog changes.
  useEffect(() => {
    if (!selectedProvider) return
    if (model && isModelPresetMissing(models, model)) {
      const nextModel = pickDefaultModelId(models)
      setModel(nextModel)
      setThinkingLevel('')
      notify('info', t('models.updated'))
      return
    }
    if (!model && models.length > 0) setModel(pickDefaultModelId(models))
    if (thinkingOpt && thinkingLevel && !(thinkingOpt.values || []).map(String).includes(String(thinkingLevel))) {
      setThinkingLevel('')
    }
  }, [models, model, selectedProvider, thinkingOpt, thinkingLevel, t])

  const runtimeModes = selectedProvider?.runtimeModes || []
  useEffect(() => {
    if (runtimeModes.length === 0) return
    if (!runtimeMode || !runtimeModes.includes(runtimeMode)) {
      const pref = snap.defaultRuntimeMode || 'approval-required'
      const next = runtimeModes.includes(pref) ? pref : runtimeModes[0]
      setRuntimeMode(next || '')
    }
  }, [runtimeModes.join('|'), snap.defaultRuntimeMode])

  const onlyElevated = runtimeModes.length > 0 && runtimeModes.every(m => isElevatedMode(m))

  const onProviderChange = nextId => {
    setProviderId(nextId)
    const found = providers.find(p => providerIdOf(p) === nextId)
    setModel(pickDefaultModelId(found?.models || []))
    setThinkingLevel('')
    setRuntimeMode('')
    setErr(null)
  }

  const submit = async () => {
    const cleanPrompt = prompt.trim()
    if (!cleanPrompt || submitting) return
    setSubmitting(true)
    setErr(null)
    try {
      const res = await api('/thread/launch', {
        method: 'POST',
        body: JSON.stringify({
          message: cleanPrompt,
          prompt: cleanPrompt,
          alias: alias.trim() || undefined,
          workspace: workspace.trim() || undefined,
          agent: providerId || undefined,
          providerInstanceId: providerId || undefined,
          model: model || undefined,
          thinkingLevel: thinkingLevel || undefined,
          runtimeMode: runtimeMode || undefined,
          hermesSessionId: hermesSessionId || undefined,
          hermesSessionIds: sessionIds || undefined,
        }),
        timeoutMs: 60000,
      })
      await refreshThreads({ force: true })
      await refreshMeta()
      notify('success', `@t3:${res?.alias || alias.trim() || 'new'}`)
      setPrompt('')
      setAlias('')
      onLaunched?.(res)
    } catch (e) {
      setErr(localizedError(e, t))
    } finally {
      setSubmitting(false)
    }
  }

  return jsxs('div', {
    className: cn('flex flex-col gap-2.5 rounded-xl', compact ? 'p-3' : 'p-4'),
    style: {
      background: 'color-mix(in srgb, var(--ui-text-primary) 3%, transparent)',
      border: '1px solid var(--ui-stroke-secondary)',
    },
    children: [
      jsxs('div', {
        className: 'flex items-center justify-between gap-2',
        children: [
          jsx('span', { className: 'text-[12.5px] font-semibold', style: { color: 'var(--ui-text-primary)' }, children: t('launch.title') }),
          onCancel
            ? jsx('button', { type: 'button', onClick: onCancel, className: 't3l-btn-soft', children: t('common.cancel') })
            : null,
        ],
      }),
      jsxs('div', {
        className: 'grid grid-cols-2 gap-2',
        children: [
          jsxs('div', {
            className: 'flex flex-col gap-1 col-span-2',
            children: [
              jsx('label', { className: 'text-[11px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('launch.workspace') }),
              jsx('input', {
                className: 't3l-input',
                placeholder: t('launch.workspace_placeholder'),
                value: workspace,
                onChange: e => setWorkspace(e.target.value),
              }),
            ],
          }),
          jsxs('div', {
            className: 'flex flex-col gap-1',
            children: [
              jsx('label', { className: 'text-[11px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('launch.engine') }),
              jsx('select', {
                className: 't3l-input',
                value: providerId,
                onChange: e => onProviderChange(e.target.value),
                children:
                  providers.length === 0
                    ? jsx('option', { value: '', children: t('launch.engine_auto') })
                    : providers.map(p => {
                        const pid = providerIdOf(p)
                        const isReady = p.ready === true
                        return jsx(
                          'option',
                          {
                            value: pid,
                            disabled: !isReady,
                            children: `${p.displayName || pid}${!isReady ? ` (${p.statusLabel || statusLabel(p.statusCode)})` : ''}`,
                          },
                          pid
                        )
                      }),
              }),
              jsx(ScanHint, { providers, settingsUrl: snap.settingsUrl, t }),
            ],
          }),
          jsxs('div', {
            className: 'flex flex-col gap-1',
            children: [
              jsx('label', { className: 'text-[11px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('launch.model') }),
              models.length > 0
                ? jsx('select', {
                    className: 't3l-input',
                    value: model,
                    onChange: e => {
                      setModel(e.target.value)
                      setThinkingLevel('')
                    },
                    children: models.map(m => jsx('option', { value: m.id, children: m.label || m.id }, m.id)),
                  })
                : jsx('input', {
                    className: 't3l-input',
                    placeholder: t('launch.model_placeholder'),
                    value: model,
                    onChange: e => setModel(e.target.value),
                  }),
            ],
          }),
          jsxs('div', {
            className: 'flex flex-col gap-1 col-span-2',
            children: [
              jsx('label', { className: 'text-[11px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('launch.thinking') }),
              thinkingOpt && Array.isArray(thinkingOpt.values) && thinkingOpt.values.length > 0
                ? jsxs('select', {
                    className: 't3l-input',
                    value: thinkingLevel,
                    onChange: e => setThinkingLevel(e.target.value),
                    children: [
                      jsx('option', {
                        value: '',
                        children: thinkingOpt.default ? t('launch.thinking_default_named', thinkingOpt.default) : t('launch.thinking_default'),
                      }),
                      ...thinkingOpt.values.map(v => jsx('option', { value: String(v), children: String(v) }, String(v))),
                    ],
                  })
                : jsx('div', { className: 'text-[11.5px] py-1 px-2 rounded-md', style: { color: 'var(--ui-text-quaternary)' }, children: t('launch.thinking_unsupported') }),
            ],
          }),
          jsxs('div', {
            className: 'flex flex-col gap-1 col-span-2',
            children: [
              jsx('label', { className: 'text-[11px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('launch.runtime_mode') }),
              runtimeModes.length > 0
                ? jsx('select', {
                    className: 't3l-input',
                    value: runtimeMode,
                    onChange: e => setRuntimeMode(e.target.value),
                    children: [
                      onlyElevated ? jsx('option', { value: '', children: t('launch.runtime_mode_safe_only') }) : null,
                      ...(onlyElevated ? [] : [jsx('option', { value: '', children: t('launch.runtime_mode_default') }, '__default')]),
                      ...runtimeModes.map(m => jsx('option', { value: m, children: m }, m)),
                    ],
                  })
                : jsx('div', { className: 'text-[11.5px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('launch.runtime_mode_default') }),
              jsx(ProviderTools, { compact: true, t }),
            ],
          }),
        ],
      }),
      jsxs('div', {
        className: 'flex flex-col gap-1',
        children: [
          jsx('label', { className: 'text-[11px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('launch.alias') }),
          jsx('input', {
            className: 't3l-input',
            placeholder: t('launch.alias_placeholder'),
            value: alias,
            onChange: e => setAlias(e.target.value),
          }),
        ],
      }),
      jsxs('div', {
        className: 'flex flex-col gap-1',
        children: [
          jsx('label', { className: 'text-[11px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('launch.prompt') }),
          jsx('textarea', {
            rows: compact ? 3 : 4,
            className: 't3l-input resize-none',
            placeholder: t('launch.prompt_placeholder'),
            value: prompt,
            onChange: e => setPrompt(e.target.value),
            onKeyDown: e => {
              if (e.nativeEvent?.isComposing || e.keyCode === 229) return
              if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
                e.preventDefault()
                submit()
              }
            },
          }),
        ],
      }),
      err
        ? jsx('div', { className: 'text-[11.5px] break-words', style: { color: 'var(--ui-red, #e06c75)' }, children: err })
        : null,
      jsx('div', {
        className: 'flex items-center justify-end gap-2 pt-0.5',
        children: jsx('button', {
          type: 'button',
          onClick: submit,
          disabled: submitting || !prompt.trim(),
          className: 't3l-btn-primary',
          children: submitting ? t('launch.submitting') : t('launch.submit'),
        }),
      }),
    ],
  })
}

// ---------------------------------------------------------------------------
// Thread detail (drawer + console right pane)
// ---------------------------------------------------------------------------

function isNoiseEntry(e) {
  if (!e) return true
  if (e.rawKind === 'checkpoint') return true
  if (e.kind === 'other' || e.kind === 'system') {
    const txt = String(e.text || e.summary || e.title || '').trim()
    if (!txt || txt === '[]' || txt === '{}' || txt === 'null') return true
  }
  return false
}

function groupEntries(entries) {
  const groups = []
  let buf = []
  const flush = () => {
    if (buf.length > 0) {
      groups.push({ kind: 'step_group', items: buf, id: buf[0].id || `sg-${groups.length}` })
      buf = []
    }
  }
  for (const e of entries || []) {
    if (isNoiseEntry(e)) continue
    if (e.kind === 'thinking' || e.kind === 'tool_call') {
      buf.push(e)
    } else {
      flush()
      groups.push({ kind: 'entry', entry: e, id: e.id || `e-${groups.length}` })
    }
  }
  flush()
  return groups
}

function StepItem({ item, t }) {
  const [open, setOpen] = useState(false)
  const isTool = item.kind === 'tool_call'
  const nameText = isTool ? item.toolName || item.title || 'tool' : t('launch.thinking').split(' ')[0]
  const statusText = item.status ? t(`status.${item.status}`) : ''
  const detail = (() => {
    if (item.text) return item.text
    const parts = []
    if (item.argsSummary) parts.push(item.argsSummary)
    if (item.resultSummary) parts.push(item.resultSummary)
    return parts.length > 0 ? parts.join('\n\n') : item.summary || item.title || ''
  })()
  const preview = String(item.summary || item.argsSummary || '').slice(0, 120)

  return jsxs('div', {
    className: 't3l-step-item shrink-0',
    children: [
      jsxs('button', {
        type: 'button',
        onClick: () => setOpen(v => !v),
        className: 'w-full text-left px-2.5 py-1.5 flex items-center gap-2 text-[11.5px] cursor-pointer',
        style: { background: 'transparent', border: 'none', color: 'var(--ui-text-secondary)' },
        children: [
          jsx(Codicon, { name: open ? 'chevron-down' : 'chevron-right', className: 'shrink-0 opacity-60 text-[11px]' }),
          jsx(Codicon, { name: isTool ? 'terminal' : 'lightbulb', className: 'shrink-0 opacity-75 text-[12px]' }),
          jsx('span', { className: 'shrink-0 font-medium', style: { color: 'var(--ui-text-primary)' }, children: nameText }),
          preview ? jsx('span', { className: 'truncate flex-1 min-w-0', style: { color: 'var(--ui-text-tertiary)' }, children: preview }) : jsx('span', { className: 'flex-1' }),
          statusText ? jsx('span', { className: 'text-[10.5px] shrink-0', style: { color: 'var(--ui-text-quaternary)' }, children: statusText }) : null,
        ],
      }),
      open && detail
        ? jsx('pre', {
            className: 't3l-scroll m-0 px-3 py-2 text-[11px] font-mono whitespace-pre-wrap break-words max-h-[60dvh] overflow-y-auto',
            style: {
              borderTop: '1px solid var(--ui-stroke-secondary)',
              background: 'color-mix(in srgb, var(--ui-text-primary) 4%, transparent)',
              color: 'var(--ui-text-secondary)',
            },
            children: detail,
          })
        : null,
    ],
  })
}

function StepGroup({ items, t }) {
  const [expanded, setExpanded] = useState(false)
  if (items.length === 1) return jsx(StepItem, { item: items[0], t })
  const toolCount = items.filter(i => i.kind === 'tool_call').length
  const thinkCount = items.length - toolCount
  const hasRunning = items.some(i => ACTIVE_STATUSES.has(i.status))
  const label = hasRunning
    ? `${thinkCount > 0 && toolCount === 0 ? 'thinking' : 'running'}...`
    : `${thinkCount} think / ${toolCount} tools`
  return jsxs('div', {
    className: 't3l-step-group shrink-0',
    children: [
      jsxs('button', {
        type: 'button',
        onClick: () => setExpanded(v => !v),
        className: 'w-full text-left px-3 py-1.5 flex items-center gap-2 text-[11.5px] cursor-pointer',
        style: { background: 'transparent', border: 'none', color: 'var(--ui-text-tertiary)' },
        children: [
          jsx(Codicon, { name: expanded ? 'chevron-down' : 'chevron-right', className: 'shrink-0' }),
          hasRunning ? statusDot('running', false, t) : null,
          jsx('span', { className: 'truncate flex-1', children: label }),
          jsx('span', { className: 'text-[10.5px] shrink-0', style: { color: 'var(--ui-text-quaternary)' }, children: expanded ? t('common.collapse') : t('common.expand') }),
        ],
      }),
      expanded
        ? jsx('div', {
            className: 't3l-scroll px-2 pb-2 pt-1.5 flex flex-col gap-1.5 max-h-[60dvh] overflow-y-auto',
            style: { borderTop: '1px solid var(--ui-stroke-secondary)' },
            children: items.map((item, idx) => jsx(StepItem, { item, t }, item.id || idx)),
          })
        : null,
    ],
  })
}

function renderInlineMarkdown(text) {
  const src = String(text || '')
  if (!src) return src
  const out = []
  const re = /(`[^`\n]+`|\*\*[^*\n]+\*\*|\[([^\]\n]+)\]\(([^\s]+)\))/g
  let last = 0
  let match
  let idx = 0
  while ((match = re.exec(src)) !== null) {
    if (match.index > last) out.push(src.slice(last, match.index))
    const token = match[0]
    const k = `md-${idx++}`
    if (token.startsWith('`') && token.endsWith('`')) {
      out.push(jsx('code', { className: 't3l-md-code', children: token.slice(1, -1) }, k))
    } else if (token.startsWith('**') && token.endsWith('**')) {
      out.push(jsx('strong', { children: token.slice(2, -2) }, k))
    } else if (match[2] !== undefined && match[3] !== undefined) {
      const label = match[2]
      const url = match[3]
      if (/^https?:\/\//i.test(url) && isLoopbackUrl(url)) {
        out.push(jsx('a', {
          href: url,
          className: 't3l-md-link',
          onClick: e => {
            e.preventDefault()
            openExternalUrl(url)
          },
          children: label,
        }, k))
      } else {
        out.push(token)
      }
    } else {
      out.push(token)
    }
    last = re.lastIndex
  }
  if (last < src.length) out.push(src.slice(last))
  return out.length === 1 && typeof out[0] === 'string' ? out[0] : out
}

function renderSimpleMarkdown(text) {
  const src = String(text || '').replace(/\r\n?/g, '\n')
  if (!src) return null
  const lines = src.split('\n')
  const blocks = []
  let i = 0
  let b = 0
  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) {
      i += 1
      continue
    }
    if (line.trimStart().startsWith('```')) {
      const code = []
      i += 1
      while (i < lines.length && !lines[i].trimStart().startsWith('```')) {
        code.push(lines[i])
        i += 1
      }
      if (i < lines.length) i += 1
      blocks.push(jsx('pre', { className: 't3l-md-pre', children: jsx('code', { children: code.join('\n') }) }, `b-${b++}`))
      continue
    }
    if (/^\s*>\s?/.test(line)) {
      const q = []
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        q.push(lines[i].replace(/^\s*>\s?/, ''))
        i += 1
      }
      blocks.push(jsx('blockquote', { className: 't3l-md-quote', children: renderInlineMarkdown(q.join('\n')) }, `b-${b++}`))
      continue
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const items = []
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*]\s+/, ''))
        i += 1
      }
      blocks.push(jsx('ul', { className: 't3l-md-list list-disc', children: items.map((it, li) => jsx('li', { children: renderInlineMarkdown(it) }, li)) }, `b-${b++}`))
      continue
    }
    if (/^\s*\d+\.\s+/.test(line)) {
      const items = []
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, ''))
        i += 1
      }
      blocks.push(jsx('ol', { className: 't3l-md-list list-decimal', children: items.map((it, li) => jsx('li', { children: renderInlineMarkdown(it) }, li)) }, `b-${b++}`))
      continue
    }
    const pLines = []
    while (
      i < lines.length && lines[i].trim() &&
      !lines[i].trimStart().startsWith('```') &&
      !/^\s*>\s?/.test(lines[i]) &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i])
    ) {
      pLines.push(lines[i])
      i += 1
    }
    blocks.push(jsx('p', { className: 't3l-md-p', children: renderInlineMarkdown(pLines.join('\n')) }, `b-${b++}`))
  }
  return jsx('div', { className: 't3l-md-root', children: blocks })
}

function EntryBlock({ entry, onOpenThread, t }) {
  if (isNoiseEntry(entry)) return null
  if (entry.kind === 'subagent') {
    const subId = entry.subagentThreadId || entry.threadId
    return jsxs('button', {
      type: 'button',
      onClick: () => subId && onOpenThread?.(subId),
      disabled: !subId,
      className: 't3l-row w-full text-left cursor-pointer shrink-0',
      style: { background: 'color-mix(in srgb, var(--ui-text-primary) 3%, transparent)', border: '1px solid var(--ui-stroke-secondary)' },
      children: [
        statusDot(entry.status, false, t),
        jsx('span', { className: 'text-[11px] font-medium shrink-0', style: { color: 'var(--ui-accent)' }, children: 'subagent' }),
        jsx('span', { className: 'text-[12.5px] truncate flex-1', style: { color: 'var(--ui-text-primary)' }, children: entry.title || entry.summary || subId }),
        subId ? jsx('span', { className: 'text-[11px] shrink-0', style: { color: 'var(--ui-text-tertiary)' }, children: '->' }) : null,
      ],
    })
  }
  const isSystem = entry.kind === 'other' || entry.kind === 'system'
  if (isSystem) {
    return jsx('div', {
      className: 'text-[11px] px-1 py-0.5 whitespace-pre-wrap break-words shrink-0',
      style: { color: 'var(--ui-text-quaternary)' },
      children: entry.text || entry.summary || entry.title || '',
    })
  }
  const isUser = entry.kind === 'user_message' || entry.kind === 'user'
  const fullText = entry.text || entry.summary || ''
  return jsx('div', {
    className: isUser ? 't3l-msg-user' : 't3l-msg-assistant',
    children: isUser ? fullText : renderSimpleMarkdown(fullText),
  })
}

function ThreadSwitcher({ threadId, onSwitch, t }) {
  const snap = useStore()
  const [open, setOpen] = useState(false)
  const [scope, setScope] = useState('all')
  const [query, setQuery] = useState('')

  const activeThreads = useMemo(() => {
    return (snap.threads || [])
      .filter(x => x && !x.archived && !x.expired && !isSubagentChildThread(x))
      .filter(x => {
        if (!query.trim()) return true
        return `${x.alias || ''} ${x.title || ''} ${x.projectName || ''} ${x.model || ''}`.toLowerCase().includes(query.trim().toLowerCase())
      })
  }, [snap.threads, query])

  const grouped = useMemo(() => {
    const out = { session: [], project: [], other: [] }
    for (const x of activeThreads) {
      const cat = classifyThreadView(x, { sessionIds: snap.sessionIds, cwd: snap.cwd, ttlDays: snap.ttlDays })
      if (cat === 'current') out.session.push(x)
      else if (cat === 'project') out.project.push(x)
      else out.other.push(x)
    }
    return out
  }, [activeThreads, snap.sessionIds, snap.cwd, snap.ttlDays])

  const total = activeThreads.length
  const renderSection = (label, items) => {
    if (items.length === 0) return null
    return jsxs('div', {
      className: 'mb-1',
      children: [
        jsxs('div', {
          className: 't3l-switcher-group-label',
          children: [jsx('span', { children: label }), jsx('span', { children: String(items.length) })],
        }),
        ...items.map(item => {
          const prov = (snap.providers || []).find(p => providerIdOf(p) === item.providerInstanceId) || item
          return jsxs('button', {
            type: 'button',
            className: 't3l-switcher-item',
            'data-active': String(item.threadId === threadId),
            onClick: () => {
              setOpen(false)
              setQuery('')
              if (item.threadId !== threadId) onSwitch(item.threadId)
            },
            children: [
              jsx(AgentAvatar, { provider: prov, status: item.status, waitingForInput: item.waitingForInput, size: 20, t }),
              jsxs('div', {
                className: 'flex-1 min-w-0 flex flex-col gap-0.5',
                children: [
                  jsxs('div', {
                    className: 'flex items-center gap-1.5 min-w-0',
                    children: [
                      jsx('span', { className: 't3l-alias-badge', children: `@t3:${shorten(displayAlias(item), 14)}` }),
                      jsx('span', { className: 'text-[12px] truncate', style: { color: 'var(--ui-text-primary)' }, children: item.title || displayAlias(item) }),
                    ],
                  }),
                  jsxs('div', {
                    className: 'text-[10.5px] truncate flex items-center gap-1',
                    style: { color: 'var(--ui-text-quaternary)' },
                    children: [
                      jsx('span', { children: shortModel(item.model) }),
                      item.projectName ? jsx('span', { children: `· ${displayProjectName(item.projectName, t('detail.project_fallback'))}` }) : null,
                    ],
                  }),
                ],
              }),
              item.threadId === threadId ? jsx(Codicon, { name: 'check', className: 'text-[12px] shrink-0' }) : statusDot(item.status, item.waitingForInput, t),
            ],
          }, item.threadId)
        }),
      ],
    })
  }

  const sections = scope === 'session'
    ? [renderSection(t('switcher.group_session'), grouped.session)].filter(Boolean)
    : scope === 'project'
      ? [renderSection(t('switcher.group_project'), grouped.project)].filter(Boolean)
      : [
          renderSection(t('switcher.group_session'), grouped.session),
          renderSection(t('switcher.group_project'), grouped.project),
          renderSection(t('switcher.group_other'), grouped.other),
        ].filter(Boolean)

  if (!onSwitch) return null
  return jsxs(Popover, {
    open,
    onOpenChange: next => {
      setOpen(next)
      if (next) refreshThreads({ force: false })
    },
    children: [
      jsx(PopoverTrigger, {
        asChild: true,
        children: jsxs('button', {
          type: 'button',
          className: 't3l-switcher-btn',
          title: t('switcher.title'),
          children: [
            jsx(Codicon, { name: 'arrow-swap', className: 'text-[11px]' }),
            jsx('span', { children: t('switcher.button', total) }),
            jsx(Codicon, { name: 'chevron-down', className: 'text-[10px] opacity-75' }),
          ],
        }),
      }),
      jsxs(PopoverContent, {
        side: 'bottom',
        align: 'end',
        sideOffset: 6,
        collisionPadding: 12,
        className: 't3l-popover-panel p-0',
        style: { width: 'min(360px, 88vw)', padding: 0, zIndex: 170 },
        children: [
          jsx('div', {
            className: 'px-2.5 pt-2.5 pb-2 flex items-center gap-1 flex-wrap',
            style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
            children: [
              { id: 'all', label: t('switcher.all_n', total) },
              { id: 'session', label: t('switcher.session_n', grouped.session.length) },
              { id: 'project', label: t('switcher.project_n', grouped.project.length) },
            ].map(tab => jsx('button', {
              type: 'button',
              className: 't3l-tab',
              'data-active': String(scope === tab.id),
              onClick: () => setScope(tab.id),
              children: tab.label,
            }, tab.id)),
          }),
          total > 6
            ? jsx('div', {
                className: 'px-2.5 pt-2',
                children: jsx('input', {
                  className: 't3l-input !py-1 !text-[11.5px]',
                  placeholder: t('switcher.search'),
                  value: query,
                  onChange: e => setQuery(e.target.value),
                }),
              })
            : null,
          jsx('div', {
            className: 't3l-scroll max-h-[420px] overflow-y-auto p-1.5',
            children: sections.length > 0
              ? sections
              : jsx('div', {
                  className: 'py-6 text-center text-[11.5px]',
                  style: { color: 'var(--ui-text-quaternary)' },
                  children: query ? t('switcher.empty') : t('switcher.empty_group'),
                }),
          }),
        ],
      }),
    ],
  })
}

function ThreadDetail({ threadId, canGoBack, onBack, onOpenThread, onSwitchThread, onClose }) {
  const t = useT()
  const snap = useStore()
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)
  const [busyAction, setBusyAction] = useState(false)
  const [respondingApproval, setRespondingApproval] = useState(null)
  const [showChildren, setShowChildren] = useState(false)
  const [editingAlias, setEditingAlias] = useState(false)
  const [aliasInput, setAliasInput] = useState('')
  const [cfgOpen, setCfgOpen] = useState(false)
  const [cfgProviderId, setCfgProviderId] = useState('')
  const [cfgModel, setCfgModel] = useState('')
  const [cfgThinkingLevel, setCfgThinkingLevel] = useState('')
  const [cfgRuntimeMode, setCfgRuntimeMode] = useState('')
  const [cfgSaving, setCfgSaving] = useState(false)
  const [cfgError, setCfgError] = useState(null)
  const [olderLoading, setOlderLoading] = useState(false)
  const [olderHasMore, setOlderHasMore] = useState(false)
  const [olderNextBefore, setOlderNextBefore] = useState(null)
  const [olderCount, setOlderCount] = useState(0)
  const scrollRef = useRef(null)
  const shouldScrollRef = useRef(true)
  const activeThreadIdRef = useRef(threadId)
  const olderEntriesRef = useRef([])
  const olderHasMoreRef = useRef(false)
  const olderNextBeforeRef = useRef(null)
  activeThreadIdRef.current = threadId

  const cachedThread = useMemo(() => (snap.threads || []).find(x => x.threadId === threadId), [snap.threads, threadId])

  const fetchPage = async (params = {}) => {
    const qs = new URLSearchParams()
    qs.set('limit', '100')
    qs.set('maxCharsPerItem', '20000')
    if (params.beforePosition != null) qs.set('before_position', String(params.beforePosition))
    if (params.afterPosition != null) qs.set('after_position', String(params.afterPosition))
    return api(`/thread/${encodeURIComponent(threadId)}?${qs.toString()}`)
  }

  const mergeWithOlder = d => {
    if (!d) return d
    const incoming = d.entries || []
    if (olderEntriesRef.current.length === 0) return d
    const merged = mergeActivityEntries(olderEntriesRef.current, incoming)
    const pag = {
      ...(d.pagination || {}),
      hasMoreOlder: olderHasMoreRef.current,
      nextBeforePosition: olderNextBeforeRef.current ?? d.pagination?.nextBeforePosition,
    }
    return { ...d, entries: merged, pagination: pag }
  }

  const load = async (opts = {}) => {
    const targetId = threadId
    const initial = opts.initial === true
    try {
      const d = await fetchPage()
      if (activeThreadIdRef.current !== targetId) return
      const finalD = initial ? d : mergeWithOlder(d)
      setData(finalD)
      setError(null)
      if (initial) {
        olderEntriesRef.current = []
        olderHasMoreRef.current = Boolean(d.pagination?.hasMoreOlder)
        olderNextBeforeRef.current = d.pagination?.nextBeforePosition ?? d.pagination?.oldestPosition ?? null
        setOlderHasMore(Boolean(d.pagination?.hasMoreOlder))
        setOlderNextBefore(d.pagination?.nextBeforePosition ?? d.pagination?.oldestPosition ?? null)
        setOlderCount(Number(d.pagination?.olderCount ?? (d.pagination?.hasMoreOlder ? 1 : 0)) || 0)
      }
    } catch (e) {
      if (activeThreadIdRef.current !== targetId) return
      setError(localizedError(e, t))
    }
  }

  const loadEarlier = async () => {
    if (olderLoading) return
    const before = olderNextBeforeRef.current ?? data?.pagination?.nextBeforePosition ?? data?.pagination?.oldestPosition
    if (before == null) return
    setOlderLoading(true)
    try {
      const el = scrollRef.current
      const prevHeight = el ? el.scrollHeight : 0
      const prevTop = el ? el.scrollTop : 0
      const olderData = await fetchPage({ beforePosition: before })
      const combined = mergeActivityEntries(
        [...(olderEntriesRef.current || []), ...(olderData.entries || [])],
        data?.entries || []
      )
      olderEntriesRef.current = mergeActivityEntries(olderEntriesRef.current || [], olderData.entries || [])
      olderHasMoreRef.current = Boolean(olderData.pagination?.hasMoreOlder)
      olderNextBeforeRef.current = olderData.pagination?.nextBeforePosition ?? olderData.pagination?.oldestPosition ?? null
      setOlderHasMore(olderHasMoreRef.current)
      setOlderNextBefore(olderNextBeforeRef.current)
      setOlderCount(c => c + 1)
      setData(prev => prev ? {
        ...prev,
        entries: combined,
        pagination: {
          ...(prev.pagination || {}),
          hasMoreOlder: olderHasMoreRef.current,
          nextBeforePosition: olderNextBeforeRef.current,
        },
      } : prev)
      requestAnimationFrame(() => {
        const node = scrollRef.current
        if (node) node.scrollTop = prevTop + (node.scrollHeight - prevHeight)
      })
    } catch (e) {
      notify('error', localizedError(e, t))
    } finally {
      setOlderLoading(false)
    }
  }

  const th = data?.thread || data?.meta || cachedThread || {}
  const effectiveStatus = data?.thread?.status || data?.status || cachedThread?.status || 'idle'
  const isRunning = ACTIVE_STATUSES.has(effectiveStatus) || Boolean(th.waitingForInput)
  const providers = snap.providers || []
  const thProviderId = th.providerInstanceId || th.modelSelection?.providerInstanceId || cachedThread?.providerInstanceId || ''
  const thModel = th.model || th.modelSelection?.model || cachedThread?.model || ''
  const thThinkingLevel = th.thinkingLevel ?? ''
  const thThinkingExplicit = Boolean(th.thinkingLevelExplicit)
  const thThinkingSupported = th.thinkingSupported
  const thRuntimeMode = th.runtimeMode || cachedThread?.runtimeMode || ''

  const cfgProvider = useMemo(
    () => providers.find(p => providerIdOf(p) === cfgProviderId) || bestProviderFor(providers, snap.defaultProvider),
    [providers, cfgProviderId, snap.defaultProvider]
  )
  const currentProviderObj = useMemo(() => providers.find(p => providerIdOf(p) === thProviderId) || null, [providers, thProviderId])
  const cfgModels = cfgProvider?.models || []
  const cfgRuntimeModes = useMemo(() => {
    const list = Array.isArray(cfgProvider?.runtimeModes) && cfgProvider.runtimeModes.length > 0
      ? cfgProvider.runtimeModes
      : ['full-access', 'auto-accept-edits', 'approval-required']
    if (cfgRuntimeMode && !list.includes(cfgRuntimeMode)) return [cfgRuntimeMode, ...list]
    return list
  }, [cfgProvider, cfgRuntimeMode])
  const cfgModelObj = useMemo(() => cfgModels.find(m => m.id === cfgModel) || null, [cfgModels, cfgModel])
  const cfgThinkingOpt = useMemo(() => {
    if (!cfgModelObj) return null
    const opts = Array.isArray(cfgModelObj.options) ? cfgModelObj.options : []
    const found = opts.find(o => o && o.isThinking && Array.isArray(o.values))
    if (found) return found
    if (cfgModelObj.supportsThinking && Array.isArray(cfgModelObj.thinkingValues)) {
      return { id: cfgModelObj.thinkingOptionId || 'thinking', values: cfgModelObj.thinkingValues, default: cfgModelObj.thinkingDefault ?? '' }
    }
    return null
  }, [cfgModelObj])

  useEffect(() => {
    setData(null)
    setError(null)
    setEditingAlias(false)
    setCfgOpen(false)
    setCfgError(null)
    olderEntriesRef.current = []
    olderHasMoreRef.current = false
    olderNextBeforeRef.current = null
    setOlderHasMore(false)
    setOlderNextBefore(null)
    setOlderCount(0)
    shouldScrollRef.current = true
    load({ initial: true })
  }, [threadId])

  useEffect(() => {
    const ms = isRunning ? 3000 : 6500
    const timer = setInterval(() => load({ initial: false }), ms)
    return () => clearInterval(timer)
  }, [threadId, isRunning])

  useEffect(() => {
    if (cfgOpen && cfgModel && cfgModels.length > 0 && isModelPresetMissing(cfgModels, cfgModel)) {
      setCfgModel(pickDefaultModelId(cfgModels))
      setCfgThinkingLevel('')
      notify('info', t('models.updated'))
    }
  }, [cfgOpen, cfgModels, cfgModel, t])

  const scrollToBottom = () => {
    const el = scrollRef.current
    if (!el) return
    requestAnimationFrame(() => {
      el.scrollTop = el.scrollHeight
    })
  }

  useEffect(() => {
    if (data && shouldScrollRef.current) {
      shouldScrollRef.current = false
      scrollToBottom()
    }
  }, [data?.entries?.length])

  const children = useMemo(() => {
    const map = new Map()
    for (const c of data?.children || []) {
      if (c?.threadId) map.set(c.threadId, c)
    }
    for (const x of snap.threads || []) {
      if (x.parentThreadId === threadId && !map.has(x.threadId)) map.set(x.threadId, x)
    }
    return Array.from(map.values())
  }, [data?.children, snap.threads, threadId])

  const grouped = useMemo(() => groupEntries(data?.entries || []), [data?.entries])
  const isBound = isThreadBound(cachedThread || th, snap.sessionIds)
  const currentAlias = th.alias || cachedThread?.alias || displayAlias({ threadId })
  const pendingCount = (data?.pendingRequests || []).length
  const pendingApprovals = Array.isArray(data?.pendingApprovals) ? data.pendingApprovals : []

  const send = async () => {
    const text = draft.trim()
    if (!text || sending) return
    setSending(true)
    try {
      await api('/thread/send', {
        method: 'POST',
        body: JSON.stringify({
          threadId,
          message: text,
          hermesSessionId: snap.hermesSessionId || undefined,
          hermesSessionIds: snap.sessionIds || undefined,
        }),
      })
      setDraft('')
      shouldScrollRef.current = true
      scrollToBottom()
      setTimeout(() => load({ initial: false }), 650)
      refreshThreads({ force: true })
    } catch (e) {
      const msg = localizedError(e, t)
      setError(msg)
      notify('error', `${t('detail.send_failed')}: ${msg}`)
    } finally {
      setSending(false)
    }
  }

  const saveAlias = async () => {
    const next = aliasInput.trim().replace(/^@?(t3:)?/, '')
    setEditingAlias(false)
    if (!next || next === currentAlias) return
    try {
      await storeActions.bindThread(threadId, isBound, next)
      notify('success', t('detail.rename_ok', next))
      load({ initial: false })
    } catch (e) {
      notify('error', `${t('detail.rename_failed')}: ${localizedError(e, t)}`)
    }
  }

  const handleInterrupt = async () => {
    if (busyAction) return
    setBusyAction(true)
    try {
      await api('/thread/interrupt', { method: 'POST', body: JSON.stringify({ threadId }) })
      notify('info', t('detail.stopped'))
      setTimeout(() => load({ initial: false }), 600)
      refreshThreads({ force: true })
    } catch (e) {
      notify('error', `${t('detail.stop_failed')}: ${localizedError(e, t)}`)
    } finally {
      setBusyAction(false)
    }
  }

  const toggleBind = async () => {
    if (!snap.hermesSessionId) {
      notify('info', t('detail.no_session_bind'))
      return
    }
    try {
      await storeActions.bindThread(threadId, !isBound)
      notify('success', !isBound ? t('detail.bound_ok', currentAlias) : t('detail.unbound_ok'))
    } catch (e) {
      notify('error', localizedError(e, t))
    }
  }

  const openCfg = nextOpen => {
    if (!nextOpen) {
      setCfgOpen(false)
      setCfgError(null)
      return
    }
    const initProv = providers.find(p => providerIdOf(p) === thProviderId) || bestProviderFor(providers, snap.defaultProvider)
    const initialRec = reconcileSelection(
      { providerId: providerIdOf(initProv), model: thModel || pickDefaultModelId(initProv?.models || []), thinkingLevel: thThinkingExplicit ? (thThinkingLevel || '') : '' },
      providers,
      snap.defaultRuntimeMode
    )
    setCfgProviderId(initialRec.providerId || providerIdOf(initProv))
    setCfgModel(thModel || pickDefaultModelId(initProv?.models || []))
    setCfgThinkingLevel(thThinkingExplicit ? (thThinkingLevel || '') : '')
    setCfgRuntimeMode(thRuntimeMode || initialRec.runtimeMode || snap.defaultRuntimeMode || 'approval-required')
    setCfgError(null)
    setCfgOpen(true)
  }

  const saveCfg = async () => {
    if (cfgSaving) return
    setCfgSaving(true)
    setCfgError(null)
    try {
      const res = await api('/thread/configure', {
        method: 'POST',
        body: JSON.stringify({
          threadId,
          providerInstanceId: cfgProviderId || undefined,
          model: cfgModel || undefined,
          thinkingLevel: cfgThinkingLevel,
          runtimeMode: cfgRuntimeMode || undefined,
        }),
      })
      setData(prev => {
        if (!prev) return prev
        return {
          ...prev,
          thread: {
            ...(prev.thread || {}),
            providerInstanceId: res?.providerInstanceId ?? cfgProviderId,
            model: res?.model ?? cfgModel,
            runtimeMode: res?.runtimeMode ?? cfgRuntimeMode,
            thinkingOptionId: res?.thinkingOptionId ?? prev.thread?.thinkingOptionId,
            thinkingLevel: res?.thinkingLevel ?? cfgThinkingLevel,
            thinkingLevelExplicit: Boolean(res?.thinkingLevelExplicit),
            thinkingSupported: res?.thinkingSupported ?? prev.thread?.thinkingSupported,
            thinkingValues: res?.thinkingValues ?? prev.thread?.thinkingValues,
            thinkingDefault: res?.thinkingDefault ?? prev.thread?.thinkingDefault,
          },
          meta: res?.meta ? { ...(prev.meta || {}), ...res.meta } : prev.meta,
        }
      })
      setCfgOpen(false)
      notify('success', t('detail.cfg_updated'))
      load({ initial: false })
      refreshThreads({ force: true })
    } catch (e) {
      const msg = localizedError(e, t)
      setCfgError(msg)
      notify('error', `${t('detail.cfg_update_failed')}: ${msg}`)
    } finally {
      setCfgSaving(false)
    }
  }

  const respondApproval = async (ap, decision) => {
    const rid = ap?.requestId
    if (!rid || respondingApproval) return
    setRespondingApproval(rid)
    try {
      const ok = await storeActions.respondApproval(threadId, rid, decision)
      if (ok) await load({ initial: false })
    } finally {
      setRespondingApproval(null)
    }
  }

  const openT3Url = th.webUrl || data?.meta?.webUrl || cachedThread?.webUrl || snap.stateInfo?.webBaseUrl || null
  const handleSwitch = onSwitchThread || onOpenThread
  const hasMoreOlder = Boolean(olderHasMore || data?.pagination?.hasMoreOlder)

  if (error && !data) {
    return jsxs('div', {
      className: 'p-4 text-[13px] flex flex-col gap-3',
      style: { color: 'var(--ui-text-secondary)' },
      children: [
        jsx('button', { type: 'button', className: 't3l-btn-soft self-start', onClick: () => load({ initial: true }), children: t('common.retry') }),
        jsx('div', { className: 'break-words text-[12.5px]', style: { color: 'var(--ui-red, #e06c75)' }, children: error }),
      ],
    })
  }

  return jsxs('div', {
    className: 'flex h-full flex-col min-h-0',
    children: [
      jsxs('div', {
        className: 'px-4 py-3 flex items-start gap-2.5 shrink-0',
        style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
        children: [
          canGoBack
            ? jsx('button', { type: 'button', className: 't3l-icon-btn mt-0.5 shrink-0', onClick: onBack, title: t('detail.back'), children: jsx(Codicon, { name: 'arrow-left' }) })
            : null,
          jsxs('div', {
            className: 'flex flex-col min-w-0 flex-1 gap-1',
            children: [
              jsxs('div', {
                className: 'flex items-center gap-2 min-w-0',
                children: [
                  jsx(AgentAvatar, { provider: currentProviderObj || th, status: effectiveStatus, waitingForInput: th.waitingForInput, t }),
                  editingAlias
                    ? jsx('input', {
                        autoFocus: true,
                        className: 't3l-input !w-36 !py-0.5 !px-2 !text-[12px]',
                        value: aliasInput,
                        onChange: e => setAliasInput(e.target.value),
                        onBlur: saveAlias,
                        onKeyDown: e => {
                          if (e.nativeEvent?.isComposing || e.keyCode === 229) return
                          if (e.key === 'Enter') saveAlias()
                          if (e.key === 'Escape') setEditingAlias(false)
                        },
                      })
                    : jsx('button', {
                        type: 'button',
                        onClick: () => {
                          setAliasInput(currentAlias)
                          setEditingAlias(true)
                        },
                        title: t('detail.rename_title', currentAlias),
                        className: 't3l-alias-badge cursor-pointer',
                        children: `@t3:${shorten(currentAlias, 14)}`,
                      }),
                  jsx('span', { className: 'truncate text-[13.5px] font-semibold', style: { color: 'var(--ui-text-primary)' }, title: th.title || threadId, children: th.title || threadId }),
                ],
              }),
              jsxs('div', {
                className: 'text-[11px] flex items-center gap-1.5 flex-wrap',
                style: { color: 'var(--ui-text-quaternary)' },
                children: [
                  jsx('span', { children: displayProjectName(th.projectName || cachedThread?.projectName, t('detail.project_fallback')) }),
                  th.runCount != null ? jsx('span', { children: `· ${t('detail.rounds_n', th.runCount)}` }) : null,
                  jsx('span', { children: `· ${t(`status.${effectiveStatus || 'unknown'}`)}` }),
                ],
              }),
            ],
          }),
          jsxs('div', {
            className: 'flex items-center gap-1 shrink-0',
            children: [
              jsx(ThreadSwitcher, { threadId, onSwitch: handleSwitch, t }),
              jsx('button', { type: 'button', onClick: () => load({ initial: true }), title: t('detail.refresh'), className: 't3l-icon-btn', children: jsx(Codicon, { name: 'refresh' }) }),
              ACTIVE_STATUSES.has(effectiveStatus)
                ? jsx('button', { type: 'button', onClick: handleInterrupt, disabled: busyAction, className: 't3l-btn-soft', children: t('detail.stop') })
                : null,
              openT3Url
                ? jsx('button', {
                    type: 'button',
                    onClick: () => openT3InBrowser(openT3Url),
                    title: t('detail.open_t3'),
                    className: 't3l-icon-btn',
                    children: jsx(Codicon, { name: 'link-external' }),
                  })
                : null,
              onClose
                ? jsx('button', { type: 'button', onClick: onClose, title: t('detail.close_drawer'), className: 't3l-icon-btn', children: jsx(Codicon, { name: 'close' }) })
                : null,
            ],
          }),
        ],
      }),

      pendingCount > 0 || pendingApprovals.length > 0
        ? jsx('div', {
            className: 'px-4 py-2 text-[11.5px] shrink-0',
            style: {
              borderBottom: '1px solid var(--ui-stroke-secondary)',
              background: 'color-mix(in srgb, var(--ui-status-warning, #e6b450) 10%, transparent)',
              color: 'var(--ui-status-warning, #e6b450)',
            },
            children: pendingApprovals.length === 0
              ? t('detail.pending_n', pendingCount)
              : jsxs('div', {
                  className: 'flex flex-col gap-1.5',
                  children: [
                    pendingCount > 0 ? jsx('div', { children: t('detail.pending_n', pendingCount) }) : null,
                    ...pendingApprovals.map(ap => jsxs('div', {
                      className: 'flex items-center gap-2 flex-wrap',
                      children: [
                        jsxs('div', {
                          className: 'flex-1 min-w-0 flex flex-col gap-0.5',
                          children: [
                            jsx('span', {
                              className: 'truncate font-medium',
                              title: ap.command || ap.summary || ap.requestId,
                              children: ap.summary || ap.command || ap.kind || ap.requestId,
                            }),
                            ap.command && ap.command !== ap.summary
                              ? jsx('span', { className: 'truncate text-[10.5px] opacity-80', title: ap.command, children: ap.command })
                              : null,
                          ],
                        }),
                        jsx('button', {
                          type: 'button',
                          className: 't3l-btn-accent',
                          disabled: respondingApproval != null,
                          onClick: () => respondApproval(ap, 'accept'),
                          children: respondingApproval === ap.requestId ? t('approval.submitting') : t('approval.approve'),
                        }),
                        jsx('button', {
                          type: 'button',
                          className: 't3l-btn-soft',
                          disabled: respondingApproval != null,
                          onClick: () => respondApproval(ap, 'decline'),
                          children: t('approval.decline'),
                        }),
                      ],
                    }, ap.requestId)),
                  ],
                }),
          })
        : null,

      hasMoreOlder
        ? jsx('div', {
            className: 'px-4 py-1.5 flex items-center justify-center shrink-0',
            style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
            children: jsx('button', {
              type: 'button',
              onClick: loadEarlier,
              disabled: olderLoading,
              className: 't3l-btn-soft',
              children: olderLoading ? t('detail.loading_earlier') : t('detail.load_earlier', olderCount || 1),
            }),
          })
        : null,

      jsx('div', {
        ref: scrollRef,
        className: 't3l-scroll flex-1 min-h-0 overflow-y-auto px-4 py-3.5 flex flex-col gap-3',
        children: !data
          ? jsx('div', { className: 'text-[12.5px] py-6 text-center', style: { color: 'var(--ui-text-tertiary)' }, children: t('detail.loading') })
          : grouped.length === 0
            ? jsx('div', { className: 'text-[12.5px] py-6 text-center', style: { color: 'var(--ui-text-tertiary)' }, children: t('detail.empty') })
            : grouped.map(item =>
                item.kind === 'step_group'
                  ? jsx(StepGroup, { items: item.items, t }, item.id)
                  : jsx(EntryBlock, { entry: item.entry, onOpenThread, t }, item.id)
              ),
      }),

      children.length > 0
        ? jsxs('div', {
            className: 'shrink-0',
            style: { borderTop: '1px solid var(--ui-stroke-secondary)' },
            children: [
              jsx('button', {
                type: 'button',
                onClick: () => setShowChildren(v => !v),
                className: 'w-full text-left px-4 py-1.5 text-[11.5px] flex items-center gap-1.5 cursor-pointer',
                style: { background: 'transparent', border: 'none', color: 'var(--ui-text-tertiary)' },
                children: [
                  jsx(Codicon, { name: showChildren ? 'chevron-down' : 'chevron-right' }),
                  jsx('span', { children: t('detail.children_n', children.length) }),
                ],
              }),
              showChildren
                ? jsx('div', {
                    className: 't3l-scroll px-3 pb-2 flex flex-col gap-1 max-h-[40dvh] overflow-y-auto',
                    children: children.map(k => jsxs('button', {
                      type: 'button',
                      onClick: () => onOpenThread?.(k.threadId),
                      className: 't3l-row w-full text-left cursor-pointer !py-1.5',
                      style: { background: 'transparent' },
                      children: [
                        statusDot(k.status, false, t),
                        jsx('span', { className: 't3l-alias-badge', children: `@t3:${shorten(displayAlias(k), 14)}` }),
                        jsx('span', { className: 'truncate flex-1 text-[12px]', style: { color: 'var(--ui-text-primary)' }, children: k.title || k.threadId }),
                        jsx('span', { className: 'text-[10.5px] shrink-0', style: { color: 'var(--ui-text-quaternary)' }, children: shortModel(k.model) }),
                      ],
                    }, k.threadId)),
                  })
                : null,
            ],
          })
        : null,

      jsxs('div', {
        className: 't3l-composer-wrap shrink-0 flex flex-col gap-2.5',
        style: { borderTop: '1px solid var(--ui-stroke-secondary)' },
        children: [
          jsxs('div', {
            className: 'flex items-center gap-2 flex-wrap',
            children: [
              jsx('button', {
                type: 'button',
                onClick: toggleBind,
                className: isBound ? 't3l-btn-accent' : 't3l-btn-soft',
                children: isBound ? t('detail.bind_bound') : t('detail.bind_unbound'),
              }),
              jsx('button', {
                type: 'button',
                onClick: () => storeActions.mentionThread({ ...th, alias: currentAlias, threadId }),
                className: 't3l-btn-soft',
                children: t('detail.mention'),
              }),
              jsxs('button', {
                type: 'button',
                onClick: () => storeActions.distillThread({ ...th, alias: currentAlias, threadId }),
                className: 't3l-btn-soft inline-flex items-center gap-1',
                title: t('brand.distillHint'),
                children: [jsx(Codicon, { name: 'sparkle' }), t('detail.distill')],
              }),
            ],
          }),
          jsxs('div', {
            className: 't3l-composer-box',
            children: [
              jsx('textarea', {
                rows: 2,
                className: 't3l-scroll w-full min-w-0 resize-none border-0 bg-transparent text-[13px] outline-none leading-snug',
                style: { color: 'var(--ui-text-primary)' },
                placeholder: t('detail.composer_placeholder'),
                value: draft,
                onChange: e => setDraft(e.target.value),
                onKeyDown: e => {
                  if (e.nativeEvent?.isComposing || e.keyCode === 229) return
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    send()
                  }
                },
              }),
              jsxs('div', {
                className: 'flex items-center justify-end gap-1.5 flex-wrap',
                children: [
                  jsxs(Popover, {
                    open: cfgOpen,
                    onOpenChange: openCfg,
                    children: [
                      jsx(PopoverTrigger, {
                        asChild: true,
                        children: jsxs('button', {
                          type: 'button',
                          title: t('detail.cfg_open_title'),
                          className: 't3l-cfg-trigger',
                          'data-open': String(cfgOpen),
                          children: [
                            jsx(ProviderIcon, { provider: currentProviderObj || th, size: 13 }),
                            jsx('span', { className: 'truncate max-w-[84px]', children: currentProviderObj?.displayName || thProviderId || t('launch.engine') }),
                            jsx('span', { style: { opacity: 0.45 }, children: '·' }),
                            jsx('span', { className: 'truncate max-w-[140px]', children: shortModel(thModel) }),
                            jsx('span', { style: { opacity: 0.45 }, children: '·' }),
                            jsx('span', { className: 'truncate max-w-[78px]', children: thThinkingLevel ? (thThinkingExplicit ? thThinkingLevel : `${thThinkingLevel}*`) : t('launch.thinking_default') }),
                            thRuntimeMode
                              ? jsxs(Fragment, {
                                  children: [
                                    jsx('span', { style: { opacity: 0.45 }, children: '·' }),
                                    jsx('span', { className: 'truncate max-w-[96px]', children: thRuntimeMode }),
                                  ],
                                })
                              : null,
                            jsx(Codicon, { name: 'chevron-down', className: 'text-[10px] opacity-75 shrink-0' }),
                          ],
                        }),
                      }),
                      jsxs(PopoverContent, {
                        side: 'top',
                        align: 'end',
                        sideOffset: 8,
                        collisionPadding: 12,
                        className: 't3l-popover-panel p-0',
                        style: { width: 'min(340px, 88vw)', padding: 0, zIndex: 160 },
                        children: [
                          jsxs('div', {
                            className: 'px-3.5 py-2.5 flex items-center justify-between',
                            style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
                            children: [
                              jsx('span', { className: 'text-[12.5px] font-semibold', style: { color: 'var(--ui-text-primary)' }, children: t('detail.cfg_title') }),
                              jsx('button', {
                                type: 'button',
                                onClick: () => openCfg(false),
                                className: 't3l-icon-btn',
                                title: t('common.close'),
                                children: jsx(Codicon, { name: 'close' }),
                              }),
                            ],
                          }),
                          jsxs('div', {
                            className: 'p-3.5 flex flex-col gap-2.5',
                            children: [
                              jsxs('div', {
                                className: 'flex flex-col gap-1',
                                children: [
                                  jsx('label', { className: 'text-[11px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('launch.engine') }),
                                  jsx('select', {
                                    className: 't3l-input',
                                    value: cfgProviderId,
                                    onChange: e => {
                                      setCfgProviderId(e.target.value)
                                      const found = providers.find(p => providerIdOf(p) === e.target.value)
                                      setCfgModel(pickDefaultModelId(found?.models || []))
                                      setCfgThinkingLevel('')
                                      const modes = Array.isArray(found?.runtimeModes) ? found.runtimeModes : []
                                      if (modes.length > 0 && !modes.includes(cfgRuntimeMode)) {
                                        setCfgRuntimeMode(modes.includes(snap.defaultRuntimeMode) ? snap.defaultRuntimeMode : modes[0])
                                      }
                                    },
                                    children: providers.length === 0
                                      ? jsx('option', { value: cfgProviderId, children: t('launch.engine_auto') })
                                      : providers.map(p => {
                                          const pid = providerIdOf(p)
                                          const isReady = p.ready === true
                                          return jsx('option', {
                                            value: pid,
                                            disabled: !isReady,
                                            children: `${p.displayName || pid}${!isReady ? ` (${p.statusLabel || statusLabel(p.statusCode)})` : ''}`,
                                          }, pid)
                                        }),
                                  }),
                                  jsx(ScanHint, { providers, settingsUrl: snap.settingsUrl, t }),
                                  jsx(ProviderTools, { compact: true, t }),
                                ],
                              }),
                              jsxs('div', {
                                className: 'flex flex-col gap-1',
                                children: [
                                  jsx('label', { className: 'text-[11px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('launch.model') }),
                                  cfgModels.length > 0
                                    ? jsxs('select', {
                                        className: 't3l-input',
                                        value: cfgModel,
                                        onChange: e => {
                                          setCfgModel(e.target.value)
                                          setCfgThinkingLevel('')
                                        },
                                        children: [
                                          cfgModel && isModelPresetMissing(cfgModels, cfgModel)
                                            ? jsx('option', { value: cfgModel, children: cfgModel }, '__current')
                                            : null,
                                          ...cfgModels.map(m => jsx('option', { value: m.id, children: m.label || m.id }, m.id)),
                                        ],
                                      })
                                    : jsx('input', { className: 't3l-input', placeholder: t('launch.model_placeholder'), value: cfgModel, onChange: e => setCfgModel(e.target.value) }),
                                ],
                              }),
                              jsxs('div', {
                                className: 'flex flex-col gap-1',
                                children: [
                                  jsx('label', { className: 'text-[11px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('launch.thinking') }),
                                  cfgThinkingOpt && Array.isArray(cfgThinkingOpt.values) && cfgThinkingOpt.values.length > 0
                                    ? jsxs('select', {
                                        className: 't3l-input',
                                        value: cfgThinkingLevel,
                                        onChange: e => setCfgThinkingLevel(e.target.value),
                                        children: [
                                          jsx('option', {
                                            value: '',
                                            children: cfgThinkingOpt.default ? t('launch.thinking_default_named', cfgThinkingOpt.default) : t('launch.thinking_default'),
                                          }),
                                          ...cfgThinkingOpt.values.map(v => jsx('option', { value: String(v), children: String(v) }, String(v))),
                                        ],
                                      })
                                    : jsx('div', { className: 'text-[11.5px] py-1 px-2 rounded-md', style: { color: 'var(--ui-text-quaternary)' }, children: t('launch.thinking_unsupported') }),
                                ],
                              }),
                              jsxs('div', {
                                className: 'flex flex-col gap-1',
                                children: [
                                  jsx('label', { className: 'text-[11px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('launch.runtime_mode') }),
                                  jsx('select', {
                                    className: 't3l-input',
                                    value: cfgRuntimeMode,
                                    onChange: e => setCfgRuntimeMode(e.target.value),
                                    children: cfgRuntimeModes.map(m => jsx('option', { value: m, children: m }, m)),
                                  }),
                                ],
                              }),
                              cfgError
                                ? jsx('div', { className: 'text-[11.5px] break-words', style: { color: 'var(--ui-red, #e06c75)' }, children: cfgError })
                                : null,
                              jsxs('div', {
                                className: 'flex items-center justify-end gap-2 pt-1',
                                children: [
                                  jsx('button', { type: 'button', onClick: () => openCfg(false), disabled: cfgSaving, className: 't3l-btn-soft', children: t('common.cancel') }),
                                  jsx('button', { type: 'button', onClick: saveCfg, disabled: cfgSaving, className: 't3l-btn-primary', children: cfgSaving ? t('common.saving') : t('common.save') }),
                                ],
                              }),
                            ],
                          }),
                        ],
                      }),
                    ],
                  }),
                  jsx('button', {
                    type: 'button',
                    onClick: send,
                    disabled: sending || !draft.trim(),
                    title: sending ? t('detail.sending') : t('detail.send'),
                    className: 't3l-send-circle',
                    'data-ready': String(Boolean(draft.trim() && !sending)),
                    children: jsx(Codicon, { name: sending ? 'loading' : 'arrow-up' }),
                  }),
                ],
              }),
            ],
          }),
        ],
      }),
    ],
  })
}

// ---------------------------------------------------------------------------
// Composer action button + popover
// ---------------------------------------------------------------------------

function ComposerActionButton() {
  const t = useT()
  const { sessionIds, cwd } = useHostContext()
  const snap = useStore()
  const blocked = isProfileBlocked()

  const threads = useMemo(
    () =>
      (snap.threads || []).filter(
        x => x && !isSubagentChildThread(x) && !x.archived && !x.expired && x.inCurrentAgent !== false
      ),
    [snap.threads]
  )
  const currentCount = useMemo(
    () => threads.filter(x => classifyThreadView(x, { sessionIds, cwd, ttlDays: snap.ttlDays }) === 'current').length,
    [threads, sessionIds, cwd, snap.ttlDays]
  )
  const runningCount = threads.filter(x => ACTIVE_STATUSES.has(x.status)).length
  const pendingApprovalTotal = useMemo(
    () => threads.reduce((sum, x) => sum + pendingApprovalCountOf(x), 0),
    [threads]
  )
  const hasPendingApproval = pendingApprovalTotal > 0
  const badgeCount = runningCount > 0 ? runningCount : (snap.counts?.current ?? currentCount)

  if (blocked) return null

  const open = Boolean(snap.composerMenuOpen)
  const handleToggle = e => {
    e.stopPropagation()
    const rect = e.currentTarget?.getBoundingClientRect?.()
    const anchor = rect && rect.width > 0
      ? { top: rect.top, right: rect.right, bottom: rect.bottom, left: rect.left, width: rect.width, height: rect.height }
      : null
    storeActions.toggleComposerMenu(anchor)
  }

  return jsxs('button', {
    type: 'button',
    title: hasPendingApproval ? t('approval.pending_tooltip', pendingApprovalTotal) : t('brand.entryTitle'),
    className: 't3l-action-btn',
    'data-open': String(open),
    'aria-haspopup': 'dialog',
    'aria-expanded': String(open),
    style: { pointerEvents: 'auto' },
    onClick: handleToggle,
    children: [
      runningCount > 0
        ? statusDot(hasPendingApproval ? 'waiting' : 'running', false, t)
        : jsx(T3AgentsIcon, { size: 16, className: 't3l-icon-themed', style: hasPendingApproval ? { color: 'var(--ui-status-warning, #e6b450)' } : undefined }),
      jsx('span', { children: t('brand.name') }),
      badgeCount > 0
        ? jsx('span', {
            className: 't3l-count-pill',
            'data-running': String(runningCount > 0),
            style: hasPendingApproval ? { background: 'var(--ui-status-warning, #e6b450)', color: '#fff' } : undefined,
            children: String(badgeCount),
          })
        : null,
    ],
  })
}

function ComposerMenuPanel() {
  const t = useT()
  const { hermesSessionId, sessionIds, cwd } = useHostContext()
  const snap = useStore()
  const [tab, setTab] = useState('current')
  const [showNew, setShowNew] = useState(false)
  const [archivingId, setArchivingId] = useState(null)
  const [collapsed, setCollapsed] = useState({})
  const archivingRef = useRef(null)
  const toggleCollapse = key => setCollapsed(prev => ({ ...prev, [key]: !prev[key] }))

  const activeThreads = useMemo(
    () => (snap.threads || []).filter(x => {
      if (!x || isSubagentChildThread(x) || x.archived) return false
      if (x.expired) return false
      return classifyThreadView(x, { sessionIds, cwd, ttlDays: 14 }) !== 'expired'
    }),
    [snap.threads, sessionIds, cwd]
  )
  const currentThreads = useMemo(
    () => activeThreads.filter(x => Boolean(x.boundToSession) || isThreadBound(x, sessionIds)),
    [activeThreads, sessionIds]
  )
  const projectThreads = useMemo(
    () => activeThreads.filter(x => Boolean(x.inCurrentProject)),
    [activeThreads]
  )
  const agentThreads = useMemo(
    () => activeThreads.filter(x => x.inCurrentAgent !== false),
    [activeThreads]
  )
  const counts = {
    current: currentThreads.length,
    project: projectThreads.length,
    agent: agentThreads.length,
  }
  const currentList =
    tab === 'current' ? currentThreads :
    tab === 'project' ? projectThreads :
    agentThreads

  const groupOpts = useMemo(() => ({
    agentFallback: t('group.agent_fallback'),
    unnamedSession: t('group.unnamed_session'),
    unassignedSession: t('group.unassigned_session'),
  }), [t])

  const projectTree = useMemo(
    () => (tab === 'project' ? buildThreeLevelGroups(projectThreads, groupOpts) : []),
    [tab, projectThreads, groupOpts]
  )
  const agentTree = useMemo(
    () => (tab === 'agent' ? buildThreeLevelGroups(agentThreads, groupOpts) : []),
    [tab, agentThreads, groupOpts]
  )

  useEffect(() => {
    const last = lastLoadedAtByScope.get(storeState.scopeKey) || 0
    const stale = !storeState.loadedOnce || Date.now() - last > 5000
    if (stale) {
      refreshThreads({ force: true })
      refreshProvidersLight()
    }
  }, [])

  const notifyError = e => notify('error', localizedError(e, t))

  const deleteThread = async (threadId, alias) => {
    if (!threadId || archivingRef.current) return
    if (typeof window !== 'undefined' && !window.confirm(t('panel.delete_confirm', alias || threadId))) return
    archivingRef.current = threadId
    setArchivingId(threadId)
    try {
      await storeActions.deleteThread(threadId)
    } catch (e) {
      notifyError(e)
    } finally {
      archivingRef.current = null
      setArchivingId(null)
    }
  }

  const showOnboarding = shouldShowOnboarding(snap.stateStatus, snap.stateInfo)

  return jsxs(Fragment, {
    children: [
      jsxs('div', {
        className: 'px-3.5 py-2.5 flex items-center gap-2 shrink-0 flex-wrap',
        style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
        children: [
          jsx(T3AgentsIcon, { size: 16, className: 't3l-icon-themed' }),
          jsx('span', { className: 'text-[13px] font-semibold', style: { color: 'var(--ui-text-primary)' }, children: t('brand.name') }),
          showOnboarding
            ? jsx('span', {
                className: 'text-[10.5px] px-1.5 py-0.5 rounded',
                style: {
                  color: 'var(--ui-status-warning, #e6b450)',
                  background: 'color-mix(in srgb, var(--ui-status-warning, #e6b450) 12%, transparent)',
                },
                children: t('panel.badge_needs_setup'),
              })
            : null,
          jsx('div', { className: 'flex-1' }),
          jsx('button', {
            type: 'button',
            onClick: () => setShowNew(v => !v),
            className: showNew ? 't3l-btn-soft' : 't3l-btn-primary !py-1 !px-2.5 !text-[11.5px]',
            children: showNew ? t('panel.hideNew') : `+ ${t('panel.new')}`,
          }),
          jsx('button', {
            type: 'button',
            onClick: () => {
              storeActions.closeComposerMenu()
              host.navigate('/t3agents')
            },
            title: t('brand.consoleTitle'),
            className: 't3l-icon-btn',
            children: jsx(Codicon, { name: 'layout-sidebar-left' }),
          }),
        ],
      }),
      showOnboarding
        ? jsx('div', {
            className: 'p-3 shrink-0',
            style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
            children: jsx(EnvironmentSetupCard, { compact: true, stateInfo: snap.stateInfo, t }),
          })
        : null,
      showNew
        ? jsx('div', {
            className: 't3l-scroll p-3 shrink-0 max-h-[52dvh] overflow-y-auto',
            style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
            children: jsx(LaunchForm, {
              compact: true,
              defaultWorkspace: cwd || snap.stateInfo?.defaultWorkspace || '',
              hermesSessionId,
              sessionIds,
              onCancel: () => setShowNew(false),
              onLaunched: res => {
                setShowNew(false)
                if (res?.threadId) storeActions.openDrawer(res.threadId)
              },
            }),
          })
        : null,
      jsxs('div', {
        className: 'px-3 py-2 flex items-center gap-1 shrink-0 flex-wrap',
        style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
        children: [
          jsx('button', { type: 'button', onClick: () => setTab('current'), className: 't3l-tab', 'data-active': String(tab === 'current'), children: t('panel.tab_current_n', counts.current) }),
          jsx('button', { type: 'button', onClick: () => setTab('project'), className: 't3l-tab', 'data-active': String(tab === 'project'), children: t('panel.tab_project_n', counts.project) }),
          jsx('button', { type: 'button', onClick: () => setTab('agent'), className: 't3l-tab', 'data-active': String(tab === 'agent'), children: t('panel.tab_agent_n', counts.agent) }),
        ],
      }),
      jsx('div', {
        className: 't3l-scroll flex-1 min-h-0 overflow-y-auto p-2 flex flex-col gap-1',
        children: currentList.length === 0
          ? jsx('div', {
              className: 'py-6 px-4 text-center text-[12px]',
              style: { color: 'var(--ui-text-tertiary)' },
              children: tab === 'current' ? t('panel.empty_session') : tab === 'project' ? t('panel.empty_project') : t('panel.empty_agent'),
            })
          : (() => {
              const renderRow = item => {
                const alias = displayAlias(item)
                const needsApproval = Boolean(item.waitingForApproval || pendingApprovalCountOf(item) > 0)
                const metaText = [shortModel(item.model), item.hermesProjectName || item.sessionGroupLabel || '', timeAgo(item.updatedAt || item.lastActiveAt, activeLocale || CTX?.i18n?.locale || 'en')].filter(Boolean).join(' · ')
                return jsxs('div', {
                  className: 't3l-row',
                  children: [
                    jsx(AgentAvatar, { provider: item, status: item.status, waitingForInput: item.waitingForInput, t }),
                    jsxs('div', {
                      className: 'flex-1 min-w-0 flex flex-col gap-0.5',
                      children: [
                        jsxs('div', {
                          className: 'flex items-center gap-1.5 min-w-0',
                          children: [
                            jsx('span', { className: 't3l-alias-badge', title: `@t3:${alias}`, children: `@t3:${shorten(alias, 14)}` }),
                            jsx('span', { className: 'text-[12.5px] font-medium truncate', style: { color: 'var(--ui-text-primary)' }, children: item.title || item.threadId }),
                          ],
                        }),
                        needsApproval
                          ? jsxs('div', {
                              className: 'text-[11px] flex items-center gap-1.5 min-w-0',
                              style: { color: 'var(--ui-text-quaternary)' },
                              children: [
                                jsx('span', { className: 'truncate', children: metaText }),
                                jsx(ApprovalBadge, { t }),
                              ],
                            })
                          : jsx('div', {
                              className: 'text-[11px] truncate',
                              style: { color: 'var(--ui-text-quaternary)' },
                              children: metaText,
                            }),
                      ],
                    }),
                    jsxs('div', {
                      className: 't3l-row-actions',
                      children: [
                        jsx('button', {
                          type: 'button',
                          onClick: () => storeActions.mentionThread(item),
                          className: 't3l-btn-accent t3l-row-action',
                          title: t('panel.mention_title', alias),
                          children: t('panel.mention'),
                        }),
                        jsx('button', {
                          type: 'button',
                          onClick: () => deleteThread(item.threadId, alias),
                          disabled: Boolean(archivingId),
                          className: 't3l-btn-soft t3l-row-action',
                          title: t('panel.delete_title'),
                          children: archivingId === item.threadId ? t('panel.deleting') : t('panel.delete'),
                        }),
                        jsx('button', {
                          type: 'button',
                          onClick: () => storeActions.openDrawer(item.threadId),
                          className: 't3l-btn-soft t3l-row-action',
                          title: t('panel.view_title'),
                          children: t('panel.view'),
                        }),
                      ],
                    }),
                  ],
                }, item.threadId)
              }
              if (tab === 'current') {
                const sections = groupCurrentSessionThreads(currentList)
                return sections.map((sec, idx) =>
                  jsxs('div', {
                    className: 'flex flex-col gap-0.5',
                    style: idx > 0
                      ? { marginTop: '6px', paddingTop: '6px', borderTop: '1px solid var(--ui-border-subtle)' }
                      : undefined,
                    children: [
                      jsxs('div', {
                        className: 't3l-switcher-group-label',
                        style: { cursor: 'default', pointerEvents: 'none' },
                        children: [
                          jsx('span', { className: 'truncate', children: t(sec.labelKey) }),
                          jsx('span', { className: 'shrink-0', children: String(sec.items.length) }),
                        ],
                      }),
                      ...sec.items.map(renderRow),
                    ],
                  }, `cur-sec-${sec.key}`)
                )
              }
              if (tab === 'project') {
                const sessions = projectTree.flatMap(ag => ag.projects.flatMap(pr => pr.sessions))
                return sessions.map(sess => {
                  const sessCollapsed = Boolean(collapsed[sess.key])
                  return jsxs('div', {
                    className: 'flex flex-col gap-0.5 mb-1.5',
                    children: [
                      jsxs('button', {
                        type: 'button',
                        onClick: () => toggleCollapse(sess.key),
                        'aria-expanded': String(!sessCollapsed),
                        className: 't3l-switcher-group-label',
                        children: [
                          jsxs('span', {
                            className: 'inline-flex items-center gap-1.5 min-w-0 truncate',
                            children: [
                              jsx(Codicon, { name: sessCollapsed ? 'chevron-right' : 'chevron-down', className: 'text-[10.5px] shrink-0 opacity-70' }),
                              jsx(Codicon, { name: sess.unbound ? 'circle-outline' : 'comment-discussion', className: 'text-[11px] shrink-0 opacity-80' }),
                              jsx('span', { className: 'truncate', children: sess.label }),
                            ],
                          }),
                          jsx('span', { className: 'shrink-0', children: String(sess.items.length) }),
                        ],
                      }),
                      ...(sessCollapsed ? [] : sess.items.map(renderRow)),
                    ],
                  }, sess.key)
                })
              }
              // tab === 'agent': Level 2 (Project path, optional) -> Level 3 (Session)
              const projects = agentTree.flatMap(ag => ag.projects)
              return projects.map(pr => {
                const projCollapsed = pr.hasProject && Boolean(collapsed[pr.key])
                return jsxs('div', {
                  className: 'flex flex-col gap-0.5 mb-2',
                  children: [
                    pr.hasProject
                      ? jsxs('button', {
                          type: 'button',
                          onClick: () => toggleCollapse(pr.key),
                          'aria-expanded': String(!projCollapsed),
                          className: 't3l-switcher-group-label',
                          title: pr.path || pr.label,
                          children: [
                            jsxs('span', {
                              className: 'inline-flex items-center gap-1.5 min-w-0 truncate',
                              children: [
                                jsx(Codicon, { name: projCollapsed ? 'chevron-right' : 'chevron-down', className: 'text-[10.5px] shrink-0 opacity-70' }),
                                jsx(Codicon, { name: 'folder', className: 'text-[11px] shrink-0 opacity-80' }),
                                jsx('span', { className: 'truncate', children: pr.label }),
                                pr.path ? jsx('span', { className: 't3l-hier-project-path', children: pr.path }) : null,
                              ],
                            }),
                            jsx('span', { className: 'shrink-0', children: String(pr.total) }),
                          ],
                        })
                      : null,
                    ...(projCollapsed
                      ? []
                      : pr.sessions.map(sess => {
                          const sessCollapsed = Boolean(collapsed[sess.key])
                          return jsxs('div', {
                            className: 'flex flex-col gap-0.5 mb-1',
                            children: [
                              jsxs('button', {
                                type: 'button',
                                onClick: () => toggleCollapse(sess.key),
                                'aria-expanded': String(!sessCollapsed),
                                className: 't3l-hier-session',
                                'data-flat': String(!pr.hasProject),
                                children: [
                                  jsxs('span', {
                                    className: 'inline-flex items-center gap-1.5 min-w-0 truncate',
                                    children: [
                                      jsx(Codicon, { name: sessCollapsed ? 'chevron-right' : 'chevron-down', className: 'text-[10px] shrink-0 opacity-70' }),
                                      jsx(Codicon, { name: sess.unbound ? 'circle-outline' : 'comment-discussion', className: 'text-[10.5px] shrink-0 opacity-80' }),
                                      jsx('span', { className: 'truncate', children: sess.label }),
                                    ],
                                  }),
                                  jsx('span', { className: 'shrink-0', children: String(sess.items.length) }),
                                ],
                              }),
                              ...(sessCollapsed ? [] : sess.items.map(renderRow)),
                            ],
                          }, sess.key)
                        })),
                  ],
                }, pr.key)
              })
            })(),
      }),
    ],
  })
}

// ---------------------------------------------------------------------------
// Directive card / overlay drawer
// ---------------------------------------------------------------------------

function DirectiveCard({ attrs, streaming }) {
  const t = useT()
  const snap = useStore()
  const mode = attrs?.mode || 'thread'
  const targetId = attrs?.id || attrs?.threadId || ''
  const approvalId = String(attrs?.approval || attrs?.requestId || '')
  const [handledDecision, setHandledDecision] = useState(null)
  const [responding, setResponding] = useState(null)
  useEffect(() => {
    setHandledDecision(null)
    setResponding(null)
  }, [approvalId])
  const live = useMemo(() => {
    const list = snap.threads || []
    if (targetId) {
      const byId = list.find(x => x.threadId === targetId)
      if (byId) return byId
    }
    if (attrs?.alias) return list.find(x => x.alias === attrs.alias)
    return null
  }, [snap.threads, targetId, attrs?.alias])
  const threadId = live?.threadId || targetId
  const alias = live?.alias || attrs?.alias || displayAlias({ threadId })
  const status = live?.status || attrs?.status || (streaming ? 'running' : 'completed')
  const model = shortModel(live?.model || attrs?.model)
  const title = live?.title || attrs?.title || attrs?.preview || t('brand.name')

  if (mode === 'batch') {
    const done = Number(attrs?.done) || 0
    const total = Number(attrs?.total) || 0
    const rawStatus = String(attrs?.status || live?.status || '').toLowerCase()
    const finished = rawStatus === 'completed' || rawStatus === 'done' || rawStatus === 'finished' || (total > 0 && done >= total)
    const text = finished
      ? t('directive.batch_finished', alias, done, total)
      : t('directive.batch_progress', alias, done, total)
    return jsxs('div', {
      className: 't3l-directive-batch',
      'data-finished': String(finished),
      children: [
        jsx('span', { className: 't3l-dot', style: { background: finished ? 'var(--ui-success, #3fb950)' : 'var(--ui-accent)' } }),
        jsx('span', { className: 't3l-directive-batch-text', title: text, children: text }),
        threadId
          ? jsx('button', { type: 'button', className: 't3l-scan-btn', onClick: () => storeActions.openDrawer(threadId), children: t('panel.view') })
          : null,
      ],
    })
  }

  if (mode === 'approval') {
    const liveApproval = (Array.isArray(live?.pendingApprovals) ? live.pendingApprovals : []).find(ap => String(ap?.requestId || '') === approvalId) || null
    const liveApprovals = Array.isArray(live?.pendingApprovals) ? live.pendingApprovals : null
    const storeHasPending = liveApprovals
      ? liveApprovals.some(ap => String(ap?.requestId || '') === approvalId)
      : Boolean(live?.waitingForApproval || pendingApprovalCountOf(live) > 0)
    const processedByStore = Boolean(live) && Boolean(approvalId) && !storeHasPending
    const processed = Boolean(handledDecision) || processedByStore
    const summary = attrs?.summary || liveApproval?.summary || liveApproval?.command || attrs?.kind || approvalId || t('directive.approval_title')
    const kindLabel = attrs?.kind || liveApproval?.kind || ''
    const busy = Boolean(responding)
    const respond = async decision => {
      if (busy || processed || !approvalId || !threadId) return
      setResponding(decision)
      try {
        const ok = await storeActions.respondApproval(threadId, approvalId, decision)
        if (ok) setHandledDecision(decision)
      } finally {
        setResponding(null)
      }
    }
    const disabled = processed || busy || !approvalId || !threadId
    return jsxs('div', {
      className: 't3l-directive-card',
      'data-mode': 'approval',
      'data-handled': String(processed),
      children: [
        jsx(AgentAvatar, {
          provider: live || attrs,
          status: processed ? 'completed' : (live?.status || attrs?.status || 'waiting'),
          waitingForInput: live?.waitingForInput,
          t,
        }),
        jsxs('div', {
          className: 'flex-1 min-w-0 flex flex-col gap-1.5',
          children: [
            jsxs('div', {
              className: 'flex items-center gap-1.5 flex-wrap',
              children: [
                jsx('span', { className: 't3l-alias-badge', children: `@t3:${shorten(alias, 14)}` }),
                jsx('span', { className: 'text-[12.5px] font-medium truncate', style: { color: 'var(--ui-text-primary)' }, children: t('directive.approval_title') }),
                kindLabel
                  ? jsx('span', { className: 'text-[10.5px]', style: { color: 'var(--ui-text-quaternary)' }, children: kindLabel })
                  : null,
                processed
                  ? jsx('span', {
                      className: 't3l-directive-handled-tag',
                      children: handledDecision === 'decline' ? t('approval.declined') : t('directive.approval_handled'),
                    })
                  : null,
              ],
            }),
            jsx('div', {
              className: 'text-[11.5px] break-words',
              style: { color: 'var(--ui-text-secondary)' },
              title: String(summary),
              children: String(summary),
            }),
            jsxs('div', {
              className: 't3l-directive-card-approval-actions',
              children: [
                jsx('button', {
                  type: 'button',
                  className: 't3l-btn-accent',
                  disabled,
                  onClick: () => respond('accept'),
                  children: responding === 'accept' ? t('approval.submitting') : t('directive.allow_once'),
                }),
                jsx('button', {
                  type: 'button',
                  className: 't3l-btn-soft',
                  disabled,
                  onClick: () => respond('acceptForSession'),
                  children: responding === 'acceptForSession' ? t('approval.submitting') : t('directive.allow_session'),
                }),
                jsx('button', {
                  type: 'button',
                  className: 't3l-btn-soft',
                  disabled,
                  onClick: () => respond('decline'),
                  children: t('directive.deny'),
                }),
                jsx('button', {
                  type: 'button',
                  className: 't3l-btn-soft ml-auto',
                  disabled: !threadId,
                  onClick: () => threadId && storeActions.openDrawer(threadId),
                  title: t('panel.view_title'),
                  children: t('panel.view'),
                }),
              ],
            }),
          ],
        }),
      ],
    })
  }

  const needsApproval = Boolean(live?.waitingForApproval || pendingApprovalCountOf(live) > 0)
  const metaText = [t(`status.${status}`), model].filter(Boolean).join(' · ')
  return jsxs('div', {
    className: 't3l-directive-card',
    children: [
      jsx(AgentAvatar, { provider: live || attrs, status, waitingForInput: live?.waitingForInput, t }),
      jsxs('div', {
        className: 'flex-1 min-w-0 flex flex-col gap-1',
        children: [
          jsxs('div', {
            className: 'flex items-center gap-1.5 flex-wrap',
            children: [
              jsx('span', { className: 't3l-alias-badge', children: `@t3:${shorten(alias, 14)}` }),
              jsx('span', { className: 'text-[12.5px] font-medium truncate', style: { color: 'var(--ui-text-primary)' }, children: title }),
            ],
          }),
          needsApproval
            ? jsxs('div', {
                className: 'text-[11px] flex items-center gap-1.5 min-w-0',
                style: { color: 'var(--ui-text-quaternary)' },
                children: [
                  jsx('span', { className: 'truncate', children: metaText }),
                  jsx(ApprovalBadge, { t }),
                ],
              })
            : jsx('div', {
                className: 'text-[11px] truncate',
                style: { color: 'var(--ui-text-quaternary)' },
                children: metaText,
              }),
        ],
      }),
      jsxs('div', {
        className: 'flex items-center gap-1.5 shrink-0',
        children: [
          jsx('button', {
            type: 'button',
            onClick: () => threadId && storeActions.openDrawer(threadId),
            disabled: !threadId,
            className: 't3l-btn-accent',
            children: t('panel.view'),
          }),
          jsx('button', {
            type: 'button',
            onClick: () => storeActions.mentionThread(live || { threadId, alias, title }),
            disabled: !threadId,
            className: 't3l-btn-soft',
            children: t('panel.mention'),
          }),
        ],
      }),
    ],
  })
}

function ChatDrawerOverlay() {
  useHostContext()
  const snap = useStore()
  const stack = snap.drawerStack || []
  const currentId = stack.length > 0 ? stack[stack.length - 1] : null
  const menuOpen = Boolean(snap.composerMenuOpen) && !currentId && !isProfileBlocked()
  const overlayRef = useRef(null)
  const [menuLayout, setMenuLayout] = useState({ visible: true, right: 16, bottom: 72 })

  useEffect(() => {
    if (!currentId && !menuOpen) return
    const onKey = e => {
      if (e.key !== 'Escape') return
      if (currentId) storeActions.closeDrawer()
      else if (menuOpen) storeActions.closeComposerMenu()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [currentId, menuOpen])

  useLayoutEffect(() => {
    if (!menuOpen) return
    const recompute = () => {
      const el = overlayRef.current
      if (!el || typeof el.getBoundingClientRect !== 'function') return
      const box = el.getBoundingClientRect()
      if (!box || box.width <= 0 || box.height <= 0) {
        setMenuLayout({ visible: false, right: 16, bottom: 72 })
        return
      }
      const anchor = snap.composerMenuAnchor
      if (anchor && typeof anchor.right === 'number' && typeof anchor.left === 'number') {
        if (anchor.right < box.left - 60 || anchor.left > box.right + 60) {
          setMenuLayout({ visible: false, right: 16, bottom: 72 })
          return
        }
        const right = Math.max(12, Math.min(Math.max(12, Math.round(box.width - 320)), Math.round(box.right - anchor.right)))
        const bottom = Math.max(12, Math.min(Math.max(12, Math.round(box.height - 200)), Math.round(box.bottom - anchor.top + 8)))
        setMenuLayout({ visible: true, right, bottom })
        return
      }
      setMenuLayout({ visible: true, right: 16, bottom: 72 })
    }
    recompute()
    window.addEventListener('resize', recompute)
    return () => window.removeEventListener('resize', recompute)
  }, [menuOpen, snap.composerMenuAnchor])

  if (currentId) {
    return jsxs('div', {
      className: 't3l-overlay-root',
      style: { position: 'absolute', inset: 0, zIndex: 60, pointerEvents: 'auto' },
      children: [
        jsx('div', { className: 't3l-backdrop', style: { pointerEvents: 'auto' }, onClick: () => storeActions.closeDrawer() }),
        jsx('div', {
          className: 't3l-drawer',
          style: { pointerEvents: 'auto' },
          onClick: e => e.stopPropagation(),
          onMouseDown: e => e.stopPropagation(),
          children: jsx(ThreadDetail, {
            threadId: currentId,
            canGoBack: stack.length > 1,
            onBack: () => storeActions.popDrawer(),
            onOpenThread: id => storeActions.pushDrawer(id),
            onSwitchThread: id => storeActions.replaceDrawer(id),
            onClose: () => storeActions.closeDrawer(),
          }),
        }),
      ],
    })
  }

  if (!menuOpen) return null

  return jsxs('div', {
    ref: overlayRef,
    className: 't3l-menu-overlay-root',
    style: {
      position: 'absolute',
      inset: 0,
      zIndex: 70,
      pointerEvents: menuLayout.visible ? 'auto' : 'none',
    },
    children: menuLayout.visible
      ? [
          jsx('div', {
            className: 't3l-menu-backdrop',
            style: { position: 'absolute', inset: 0, background: 'transparent', pointerEvents: 'auto' },
            onMouseDown: e => {
              e.stopPropagation()
              storeActions.closeComposerMenu()
            },
          }),
          jsx('div', {
            role: 'dialog',
            'aria-label': 'T3Agents',
            className: 't3l-popover-panel p-0',
            style: {
              position: 'absolute',
              right: `${menuLayout.right}px`,
              bottom: `${menuLayout.bottom}px`,
              width: 'min(450px, calc(100% - 24px))',
              maxHeight: 'min(72dvh, calc(100% - 88px), 660px)',
              padding: 0,
              zIndex: 1,
              pointerEvents: 'auto',
            },
            onMouseDown: e => e.stopPropagation(),
            onClick: e => e.stopPropagation(),
            children: jsx(ComposerMenuPanel, {}),
          }),
        ]
      : null,
  })
}

// ---------------------------------------------------------------------------
// Console page (/t3agents)
// ---------------------------------------------------------------------------

function ConsoleDisabledNotice({ t }) {
  const snap = useStore()
  const [busy, setBusy] = useState(false)
  const enableProfile = async () => {
    if (busy) return
    setBusy(true)
    try {
      await storeActions.updateProfile({ enabled: true })
      await refreshMeta()
      await refreshThreads({ force: true })
      notify('success', t('console.profile_enabled_ok'))
    } catch (e) {
      notify('error', localizedError(e, t))
    } finally {
      setBusy(false)
    }
  }
  const unavailable = Boolean(snap.profileUnavailable)
  return jsxs('div', {
    className: 'flex-1 flex flex-col items-center justify-center gap-3 px-6 text-center',
    children: [
      jsx(T3AgentsIcon, { size: 32, className: 't3l-icon-themed' }),
      jsx('div', { className: 'text-[15px] font-semibold', style: { color: 'var(--ui-text-primary)' }, children: unavailable ? t('not_enabled.title') : t('disabled.title') }),
      jsx('div', {
        className: 'text-[12.5px] max-w-md break-words',
        style: { color: 'var(--ui-text-secondary)' },
        children: unavailable ? t('not_enabled.desc', snap.profileLabel || snap.profile || 'default') : t('disabled.desc'),
      }),
      jsxs('div', {
        className: 'flex items-center gap-2',
        children: [
          unavailable
            ? jsx('button', { type: 'button', onClick: () => { refreshMeta(); refreshThreads({ force: true }) }, className: 't3l-btn-primary', children: t('common.refresh') })
            : jsx('button', { type: 'button', onClick: enableProfile, disabled: busy, className: 't3l-btn-primary', children: busy ? t('common.saving') : t('console.enable_profile') }),
          jsx('button', { type: 'button', onClick: () => host.navigate('/'), className: 't3l-btn-soft', children: t('console.back') }),
        ],
      }),
    ],
  })
}

function T3LocalPage() {
  const t = useT()
  const { hermesSessionId, sessionIds, cwd } = useHostContext()
  const snap = useStore()
  const [history, setHistory] = useState([])
  const [search, setSearch] = useState('')
  const [filterMode, setFilterMode] = useState('active')
  const [creating, setCreating] = useState(false)
  const [cleaning, setCleaning] = useState(false)
  const [collapsed, setCollapsed] = useState({})
  const toggleCollapse = key => setCollapsed(prev => ({ ...prev, [key]: !prev[key] }))

  const selected = history.length > 0 ? history[history.length - 1] : null
  const blocked = isProfileBlocked()
  const exitConsole = () => {
    const target = hermesSessionId ? `/${encodeURIComponent(hermesSessionId)}` : '/'
    host.navigate(target)
  }

  useEffect(() => {
    const onKey = e => {
      if (e.key !== 'Escape' || e.defaultPrevented) return
      const tag = String(document.activeElement?.tagName || '').toUpperCase()
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || document.activeElement?.isContentEditable) return
      if (creating) {
        setCreating(false)
        return
      }
      exitConsole()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [creating, hermesSessionId])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return (snap.threads || [])
      .filter(x => x && !isSubagentChildThread(x) && !x.archived)
      .filter(x => {
        const cat = classifyThreadView(x, { sessionIds, cwd, ttlDays: 14 })
        if (cat === 'archived') return false
        if (filterMode === 'active') return cat !== 'expired' && !x.expired
        if (filterMode === 'expired') return cat === 'expired' || Boolean(x.expired)
        return true
      })
      .filter(x => {
        if (!q) return true
        return `${x.alias || ''} ${x.title || ''} ${x.projectName || ''} ${x.agentGroupLabel || ''} ${x.projectGroupLabel || ''} ${x.hermesProjectPath || ''} ${x.sessionGroupLabel || ''} ${x.groupLabel || ''} ${x.hermesSessionTitle || ''} ${x.threadId || ''}`.toLowerCase().includes(q)
      })
      .sort((a, b) => new Date(b.updatedAt || b.lastActiveAt || 0) - new Date(a.updatedAt || a.lastActiveAt || 0))
  }, [snap.threads, search, filterMode, sessionIds, cwd])

  const groupedTree = useMemo(
    () => buildThreeLevelGroups(filtered, {
      agentFallback: t('group.agent_fallback'),
      unnamedSession: t('group.unnamed_session'),
      unassignedSession: t('group.unassigned_session'),
    }),
    [filtered, t]
  )

  const runningCount = useMemo(
    () => (snap.threads || []).filter(x => x && !x.archived && !isSubagentChildThread(x) && ACTIVE_STATUSES.has(x.status)).length,
    [snap.threads]
  )

  const [deletingId, setDeletingId] = useState(null)

  const deleteConsoleThread = async (threadId, alias) => {
    if (!threadId || deletingId) return
    if (typeof window !== 'undefined' && !window.confirm(t('panel.delete_confirm', alias || threadId))) return
    setDeletingId(threadId)
    try {
      await storeActions.deleteThread(threadId)
      setHistory(prev => prev.filter(id => id !== threadId))
    } catch (e) {
      notify('error', localizedError(e, t))
    } finally {
      setDeletingId(null)
    }
  }

  const cleanup = async () => {
    if (cleaning) return
    setCleaning(true)
    try {
      await storeActions.archiveExpired(14)
    } catch (e) {
      notify('error', localizedError(e, t))
    } finally {
      setCleaning(false)
    }
  }

  const showOnboarding = shouldShowOnboarding(snap.stateStatus, snap.stateInfo)

  return jsxs('div', {
    className: 't3l-page flex h-full w-full min-h-0 overflow-hidden text-[13px]',
    children: [
      jsxs('div', {
        className: 't3l-page-sidebar',
        children: [
          jsxs('div', {
            className: 'px-3 pt-3 pb-2.5 flex items-center gap-1.5 shrink-0 min-w-0',
            children: [
              jsx('button', { type: 'button', onClick: exitConsole, title: `${t('common.back')} (Esc)`, className: 't3l-icon-btn shrink-0', children: jsx(Codicon, { name: 'arrow-left' }) }),
              jsx(T3AgentsIcon, { size: 16, className: 't3l-icon-themed' }),
              jsx('div', { className: 'font-semibold text-[14px] truncate', style: { color: 'var(--ui-text-primary)' }, children: t('console.title') }),
              runningCount > 0
                ? jsx('span', { className: 't3l-count-pill shrink-0', 'data-running': 'true', children: String(runningCount) })
                : null,
              jsx('div', { className: 'flex-1 min-w-0' }),
              jsx('button', {
                type: 'button',
                onClick: () => setCreating(true),
                disabled: blocked,
                className: 't3l-btn-primary shrink-0',
                style: { padding: '4px 10px', fontSize: '11.5px' },
                children: `+ ${t('panel.new')}`,
              }),
            ],
          }),
          jsx('div', {
            className: 'px-3.5 pb-2.5 shrink-0',
            children: jsx('input', {
              className: 't3l-input',
              placeholder: t('console.search'),
              value: search,
              onChange: e => setSearch(e.target.value),
            }),
          }),
          jsxs('div', {
            className: 'px-3.5 pb-2.5 flex items-center gap-1 flex-wrap shrink-0',
            children: [
              [
                { id: 'active', label: t('console.filter_active') },
                { id: 'expired', label: `${t('console.filter_expired')} (${snap.counts?.expired ?? snap.expiredCount ?? 0})` },
                { id: 'all', label: t('console.filter_all') },
              ].map(f => jsx('button', {
                type: 'button',
                onClick: () => setFilterMode(f.id),
                className: 't3l-tab',
                'data-active': String(filterMode === f.id),
                children: f.label,
              }, f.id)),
              snap.counts?.expired > 0 && filterMode === 'expired'
                ? jsx('button', {
                    type: 'button',
                    onClick: cleanup,
                    disabled: cleaning,
                    className: 'ml-auto t3l-btn-soft',
                    children: cleaning ? t('panel.cleaning') : t('panel.cleanup'),
                  })
                : null,
            ],
          }),
          jsx('div', {
            className: 't3l-scroll t3l-page-list',
            children: blocked
              ? null
              : snap.error && !snap.loadedOnce
                ? jsx('div', { className: 'px-2 py-3 text-[12px] break-words', style: { color: 'var(--ui-red, #e06c75)' }, children: snap.error })
                : !snap.loadedOnce
                  ? jsx('div', { className: 'px-2 py-3 text-[12px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('console.loading') })
                  : filtered.length === 0
                    ? jsx('div', { className: 'px-2 py-6 text-center text-[12px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('console.empty') })
                    : (() => {
                        const renderConsoleRow = item => {
                          const active = !creating && selected === item.threadId
                          const bound = isThreadBound(item, sessionIds)
                          const alias = displayAlias(item)
                          const subCount = item.childCount || 0
                          const selectRow = () => {
                            setCreating(false)
                            setHistory([item.threadId])
                          }
                          return jsxs('div', {
                            role: 'button',
                            tabIndex: 0,
                            onClick: selectRow,
                            onKeyDown: e => {
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault()
                                selectRow()
                              }
                            },
                            className: 't3l-page-row',
                            'data-active': String(active),
                            title: item.title || item.threadId,
                            children: [
                              jsxs('div', {
                                className: 't3l-page-row-head',
                                children: [
                                  jsx(AgentAvatar, { provider: item, status: item.status, waitingForInput: item.waitingForInput, t }),
                                  jsx('span', { className: 't3l-alias-badge', children: `@t3:${shorten(alias, 14)}` }),
                                  jsx('span', { className: 't3l-page-row-title', children: item.title || item.threadId }),
                                  jsx('button', {
                                    type: 'button',
                                    onClick: e => {
                                      e.stopPropagation()
                                      deleteConsoleThread(item.threadId, alias)
                                    },
                                    disabled: Boolean(deletingId),
                                    title: t('panel.delete_title'),
                                    className: 't3l-icon-btn t3l-page-row-del',
                                    children: jsx(Codicon, {
                                      name: deletingId === item.threadId ? 'loading' : 'trash',
                                      className: cn('text-[12px]', deletingId === item.threadId && 't3l-spin'),
                                    }),
                                  }),
                                ],
                              }),
                              jsxs('div', {
                                className: 't3l-page-row-meta',
                                children: [
                                  jsx('span', { className: 't3l-page-row-model', children: shortModel(item.model) }),
                                  jsx('span', { className: 'shrink-0', children: timeAgo(item.updatedAt || item.lastActiveAt, activeLocale || CTX?.i18n?.locale || 'en') }),
                                  subCount > 0 ? jsx('span', { className: 'shrink-0', children: `· ${t('console.children_n', subCount)}` }) : null,
                                  bound ? jsx('span', { className: 'shrink-0 font-medium', style: { color: 'var(--ui-accent)' }, children: t('console.bound') }) : null,
                                  item.waitingForApproval || pendingApprovalCountOf(item) > 0 ? jsx(ApprovalBadge, { t }) : null,
                                ],
                              }),
                            ],
                          }, item.threadId)
                        }
                        return groupedTree.map(ag => {
                          const agCollapsed = Boolean(collapsed[ag.key])
                          return jsxs('div', {
                            className: 't3l-page-group',
                            children: [
                              jsxs('button', {
                                type: 'button',
                                onClick: () => toggleCollapse(ag.key),
                                'aria-expanded': String(!agCollapsed),
                                className: 't3l-hier-agent',
                                children: [
                                  jsxs('span', {
                                    className: 'inline-flex items-center gap-1.5 truncate min-w-0',
                                    children: [
                                      jsx(Codicon, { name: agCollapsed ? 'chevron-right' : 'chevron-down', className: 'text-[11px] shrink-0 opacity-70' }),
                                      jsx(Codicon, { name: 'hubot', className: 'text-[12px] shrink-0 opacity-85' }),
                                      jsx('span', { className: 'truncate', children: ag.label }),
                                    ],
                                  }),
                                  jsx('span', { className: 'shrink-0', children: String(ag.total) }),
                                ],
                              }),
                              ...(agCollapsed
                                ? []
                                : ag.projects.map(pr => {
                                    const projCollapsed = pr.hasProject && Boolean(collapsed[pr.key])
                                    return jsxs('div', {
                                      className: 'flex flex-col gap-0.5',
                                      children: [
                                        pr.hasProject
                                          ? jsxs('button', {
                                              type: 'button',
                                              onClick: () => toggleCollapse(pr.key),
                                              'aria-expanded': String(!projCollapsed),
                                              className: 't3l-hier-project',
                                              title: pr.path || pr.label,
                                              children: [
                                                jsxs('span', {
                                                  className: 'inline-flex items-center gap-1.5 truncate min-w-0',
                                                  children: [
                                                    jsx(Codicon, { name: projCollapsed ? 'chevron-right' : 'chevron-down', className: 'text-[10.5px] shrink-0 opacity-70' }),
                                                    jsx(Codicon, { name: 'folder', className: 'text-[11px] shrink-0 opacity-80' }),
                                                    jsx('span', { className: 'truncate', children: pr.label }),
                                                    pr.path ? jsx('span', { className: 't3l-hier-project-path', children: pr.path }) : null,
                                                  ],
                                                }),
                                                jsx('span', { className: 'shrink-0', children: String(pr.total) }),
                                              ],
                                            })
                                          : null,
                                        ...(projCollapsed
                                          ? []
                                          : pr.sessions.map(sess => {
                                              const sessCollapsed = Boolean(collapsed[sess.key])
                                              return jsxs('div', {
                                                className: 'flex flex-col gap-0.5',
                                                children: [
                                                  jsxs('button', {
                                                    type: 'button',
                                                    onClick: () => toggleCollapse(sess.key),
                                                    'aria-expanded': String(!sessCollapsed),
                                                    className: 't3l-hier-session',
                                                    'data-flat': String(!pr.hasProject),
                                                    children: [
                                                      jsxs('span', {
                                                        className: 'inline-flex items-center gap-1.5 truncate min-w-0',
                                                        children: [
                                                          jsx(Codicon, { name: sessCollapsed ? 'chevron-right' : 'chevron-down', className: 'text-[10px] shrink-0 opacity-70' }),
                                                          jsx(Codicon, { name: sess.unbound ? 'circle-outline' : 'comment-discussion', className: 'text-[10.5px] shrink-0 opacity-80' }),
                                                          jsx('span', { className: 'truncate', children: sess.label }),
                                                        ],
                                                      }),
                                                      jsx('span', { className: 'shrink-0', children: String(sess.items.length) }),
                                                    ],
                                                  }),
                                                  ...(sessCollapsed ? [] : sess.items.map(renderConsoleRow)),
                                                ],
                                              }, sess.key)
                                            })),
                                      ],
                                    }, pr.key)
                                  })),
                            ],
                          }, ag.key)
                        })
                      })(),
          }),
          jsx('div', {
            className: 'px-3 py-2 shrink-0',
            style: { borderTop: '1px solid var(--ui-stroke-secondary)' },
            children: jsx(ProviderTools, { compact: true, includeThreads: true, t }),
          }),
        ],
      }),
      jsx('div', {
        className: 'flex-1 min-w-0 min-h-0 flex flex-col',
        children: blocked
          ? jsx(ConsoleDisabledNotice, { t })
          : creating
            ? jsx('div', {
                className: 'p-6 max-w-xl w-full mx-auto',
                children: jsx(LaunchForm, {
                  defaultWorkspace: cwd || snap.stateInfo?.defaultWorkspace || '',
                  hermesSessionId,
                  sessionIds,
                  onCancel: () => setCreating(false),
                  onLaunched: res => {
                    setCreating(false)
                    if (res?.threadId) setHistory([res.threadId])
                  },
                }),
              })
            : selected
              ? jsx(ThreadDetail, {
                  threadId: selected,
                  canGoBack: history.length > 1,
                  onBack: () => setHistory(prev => prev.slice(0, -1)),
                  onOpenThread: id => setHistory(prev => [...prev, id]),
                  onSwitchThread: id => setHistory([id]),
                })
              : jsxs('div', {
                  className: 'flex-1 flex flex-col items-center justify-center gap-3.5 px-6 text-center',
                  style: { color: 'var(--ui-text-tertiary)' },
                  children: [
                    showOnboarding ? jsx('div', { className: 'max-w-md w-full text-left', children: jsx(EnvironmentSetupCard, { stateInfo: snap.stateInfo, t }) }) : null,
                    jsx('div', { className: 't3l-empty-mark', children: jsx(T3AgentsIcon, { size: 28, className: 't3l-icon-themed opacity-85' }) }),
                    jsx('div', { className: 'text-[15px] font-semibold', style: { color: 'var(--ui-text-primary)' }, children: t('console.title') }),
                    jsx('div', { className: 'text-[12.5px] max-w-md', children: t('console.description') }),
                    jsxs('div', {
                      className: 'flex items-center gap-2',
                      children: [
                        jsx('button', { type: 'button', onClick: () => setCreating(true), className: 't3l-btn-primary', children: t('console.new') }),
                        jsx('button', { type: 'button', onClick: exitConsole, className: 't3l-btn-soft', children: t('console.back') }),
                      ],
                    }),
                  ],
                }),
      }),
    ],
  })
}

// ---------------------------------------------------------------------------
// Composer middleware / autocomplete / browser helper
// ---------------------------------------------------------------------------

function handleComposerMiddleware(payload) {
  if (!payload || typeof payload.text !== 'string') return payload
  if (isProfileBlocked()) return payload
  const rewritten = buildOrchestrationRewrite(payload.text, {})
  if (!rewritten) return payload
  // Visible text and sent text are identical: never append hidden instructions.
  return { ...payload, userText: rewritten.userText, text: rewritten.text }
}

function buildAtCompletions(query) {
  if (isProfileBlocked()) return []
  const q = String(query || '').trim().toLowerCase()
  const dispatchItems = (storeState.providers || [])
    .filter(p => p && (p.ready === true || p.statusCode === 'needs_auth'))
    .map(p => {
      const short = p.shortName || p.driverKind || p.instanceId || 'agent'
      const token = p.dispatchToken || `t3-${short}`
      return {
        insert: `@${token}`,
        display: `@${token}`,
        meta: `${p.displayName || short} · ${shortModel(p.defaultModel || pickDefaultModelId(p.models || []))}`,
        _search: `${token} ${short} ${p.displayName || ''} ${p.driverKind || ''}`.toLowerCase(),
      }
    })
  const reuseItems = (storeState.threads || [])
    .filter(t => t && !t.archived && !t.expired && !isSubagentChildThread(t))
    .map(t => {
      const alias = displayAlias(t)
      return {
        insert: `@t3:${alias}`,
        display: `@t3:${shorten(alias, 14)}`,
        meta: `${t.title ? shorten(t.title, 18) : ''} · ${shortModel(t.model)}`,
        _search: `${alias} t3:${alias} ${t.title || ''} ${t.projectName || ''}`.toLowerCase(),
      }
    })
  if (!q) return [...dispatchItems.slice(0, 2), ...reuseItems.slice(0, 4)].map(({ insert, display, meta }) => ({ insert, display, meta }))
  const combined = [...dispatchItems, ...reuseItems].filter(x => x._search.includes(q))
  return combined.slice(0, 12).map(({ insert, display, meta }) => ({ insert, display, meta }))
}

async function openT3InBrowser(targetUrl) {
  const safeTarget = targetUrl && isLoopbackUrl(targetUrl) ? targetUrl : DEFAULT_LOOPBACK_BASE
  try {
    const res = await api('/browser/open', {
      method: 'POST',
      body: JSON.stringify({ targetUrl: safeTarget, forcePair: false }),
      timeoutMs: 15000,
    })
    if (res?.browserSession) {
      setStore({
        browserSession: res.browserSession,
        stateInfo: storeState.stateInfo ? { ...storeState.stateInfo, browserSession: res.browserSession } : storeState.stateInfo,
      })
    }
    if (!res?.needsPair) {
      openExternalUrl(res?.targetUrl || safeTarget)
      return res
    }
    if (res.pairUrl && isLoopbackUrl(res.pairUrl)) {
      notify('info', tr('setup.connecting'))
      openExternalUrl(res.pairUrl)
      return res
    }
    openExternalUrl(safeTarget)
    return res
  } catch (e) {
    notify('error', localizedError(e, tr))
    return null
  }
}

// ---------------------------------------------------------------------------
// Plugin registration
// ---------------------------------------------------------------------------

export default {
  id: PLUGIN_ID,
  name: 'T3Agents',
  description: 'Local T3 Code sub-agents for Hermes: dispatch, configure, read, and reuse local coding-agent threads with per-task model/thinking control, profile-isolated state, and loopback-only networking.',
  register(ctx) {
    CTX = ctx
    activeLocale = resolveHostLocale()
    let disposeLocale = null
    try {
      if (typeof ctx.i18n?.onLocaleChange === 'function') {
        const off = ctx.i18n.onLocaleChange(locale => {
          if (typeof locale === 'string' && locale) activeLocale = locale
          else activeLocale = resolveHostLocale()
        })
        if (typeof off === 'function') disposeLocale = off
      }
    } catch {
      // Older host without locale change subscription.
    }
    try {
      ctx.i18n?.register?.({
        en: HOST_EN_MESSAGES,
        zh: HOST_ZH_MESSAGES,
        'zh-CN': HOST_ZH_MESSAGES,
        'zh-Hans': HOST_ZH_MESSAGES,
      })
    } catch {
      // Older host without plugin i18n falls back to local English strings.
    }
    const styleEl = injectStyles()
    ensurePolling()
    ctx.onDispose?.(() => {
      styleEl?.remove?.()
      stopPolling()
      try { disposeLocale?.() } catch { /* ignore */ }
    })

    ctx.register({
      id: 'composer-middleware',
      area: 'composer.middleware',
      data: { handler: handleComposerMiddleware },
    })
    ctx.register({
      id: 'composer-at',
      area: 'composer.atCompletions',
      data: { provide: buildAtCompletions },
    })
    ctx.register({
      id: 'composer-actions',
      area: 'composer.actions',
      render: () => jsx(ComposerActionButton, {}),
    })
    ctx.register({
      id: 'transcript-directive',
      area: 'transcript.directives',
      data: {
        name: 't3agents',
        render: ({ attrs, streaming }) => jsx(DirectiveCard, { attrs, streaming }),
      },
    })
    ctx.register({
      id: 'transcript-directive-legacy',
      area: 'transcript.directives',
      data: {
        name: 't3-local',
        render: ({ attrs, streaming }) => jsx(DirectiveCard, { attrs, streaming }),
      },
    })
    ctx.register({
      id: 'chat-overlay',
      area: 'chat.overlay',
      render: () => jsx(ChatDrawerOverlay, {}),
    })
    ctx.register({
      id: 'route',
      area: 'routes',
      title: 'T3Agents',
      data: { path: '/t3agents' },
      render: () => jsx(T3LocalPage, {}),
    })
    ctx.register({
      id: 'nav',
      area: 'sidebar.nav',
      data: { path: '/t3agents', label: 'T3Agents', codicon: 't3agents-mark' },
    })
    ctx.register({
      id: 'open-cmd',
      area: 'palette',
      data: {
        id: 't3agents.open',
        label: 'Open T3Agents console',
        keywords: ['T3Agents', 't3agents', 't3', 'local', 'subagent', 'pi'],
        run: () => host.navigate('/t3agents'),
      },
    })
  },
}
