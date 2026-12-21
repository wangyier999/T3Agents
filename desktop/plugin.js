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
import { useEffect, useMemo, useRef, useState } from 'react'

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
  'brand.distillHint': 'Fill the main composer with a read-only review prompt',
  'brand.applyHint': 'Fill the main composer with an explicit confirmation to write proposed memory/skill updates',
  'panel.new': 'New',
  'panel.hideNew': 'Hide form',
  'panel.cleanup': 'Clean expired',
  'panel.cleaning': 'Cleaning...',
  'panel.tab_current': 'Current',
  'panel.tab_current_n': n => `Current (${n})`,
  'panel.tab_project_n': n => `This project (${n})`,
  'panel.tab_all_n': n => `All (${n})`,
  'panel.tab_expired_n': n => `Expired (${n})`,
  'panel.empty_session': 'No sub-agent is bound to this conversation yet. Use New or mention @t3 in the composer.',
  'panel.empty_other': 'No matching T3Agents sub-agents.',
  'panel.mention': 'Mention',
  'panel.archive': 'Archive',
  'panel.view': 'View',
  'panel.archiving': 'Archiving...',
  'panel.mention_title': alias => `Mention @t3:${alias} (insert into main composer)`,
  'panel.archive_title': 'Archive this thread',
  'panel.view_title': 'View conversation',
  'panel.badge_needs_setup': 'Setup needed',
  'panel.ttl_label': ttl => `TTL ${ttl}d`,
  'panel.quick_panel': 'Open quick panel',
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
  'launch.runtime_mode_default': 'Default (approval-required)',
  'launch.runtime_mode_safe_only': 'This provider only offers elevated runtime modes; explicit confirmation in settings is required.',
  'launch.full_access_warning': 'Full-access grants broad local execution permissions. Only select it when you explicitly trust this task.',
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
  'detail.apply_filled': 'Explicit confirmation prompt inserted into the main composer. Review it and press Send to write proposals.',
  'detail.cfg_title': 'Model and thinking settings',
  'detail.cfg_open_title': 'Adjust engine, model, and thinking level',
  'detail.cfg_runtime_mode': 'Runtime mode',
  'detail.cfg_elevated_warning': 'This thread runs in an elevated mode (full-access).',
  'detail.cfg_updated': 'Model and thinking level updated',
  'detail.cfg_update_failed': 'Update failed',
  'models.updated': 'Model catalog changed; selections were reconciled.',
  'models.refresh': 'Refresh models',
  'models.refreshing': 'Refreshing...',
  'models.refreshed': 'Model list refreshed',
  'models.refresh_unavailable': 'T3 did not expose an RPC model refresh. Restart the T3 service explicitly if models are still stale.',
  'models.restart_t3': 'Restart T3 service...',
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
  'error.elevated_mode_requires_opt_in': 'Full-access mode requires explicit user confirmation and the profile Allow full-access setting.',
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
  'brand.distillHint': '在主输入框填入只读复盘提示词',
  'brand.applyHint': '在主输入框填入显式确认提示词，以写入建议的记忆/技能更新',
  'panel.new': '新建',
  'panel.hideNew': '收起',
  'panel.cleanup': '清理过期',
  'panel.cleaning': '清理中…',
  'panel.tab_current': '当前',
  'panel.tab_current_n': n => `当前 (${n})`,
  'panel.tab_project_n': n => `本项目 (${n})`,
  'panel.tab_all_n': n => `全部 (${n})`,
  'panel.tab_expired_n': n => `已过期 (${n})`,
  'panel.empty_session': '当前对话尚未绑定 T3Agents 子 Agent，可点「新建」或在主输入框输入 @t3。',
  'panel.empty_other': '暂无匹配的 T3Agents 子 Agent。',
  'panel.mention': '点名',
  'panel.archive': '归档',
  'panel.view': '查看',
  'panel.archiving': '归档中…',
  'panel.mention_title': alias => `点名 @t3:${alias}（插入主输入框）`,
  'panel.archive_title': '归档该线程',
  'panel.view_title': '查看对话',
  'panel.badge_needs_setup': '需配置',
  'panel.ttl_label': ttl => `TTL ${ttl}天`,
  'panel.quick_panel': '打开快捷面板',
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
  'launch.runtime_mode_default': '默认（approval-required）',
  'launch.runtime_mode_safe_only': '该 Provider 仅提供高权限运行模式，需在设置中显式授权并确认。',
  'launch.full_access_warning': 'full-access 会授予较宽的本地执行权限，仅在你明确信任本次任务时选择。',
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
  'detail.apply_filled': '已将显式确认提示词填入主输入框，请检查后按发送键写入建议。',
  'detail.cfg_title': '模型与思考设置',
  'detail.cfg_open_title': '调整引擎、模型与思考等级',
  'detail.cfg_runtime_mode': '运行模式',
  'detail.cfg_elevated_warning': '该线程正在使用高权限运行模式（full-access）。',
  'detail.cfg_updated': '已更新模型与思考等级',
  'detail.cfg_update_failed': '更新失败',
  'models.updated': '模型目录已变化，已校正当前选择。',
  'models.refresh': '刷新模型',
  'models.refreshing': '刷新中…',
  'models.refreshed': '模型列表已刷新',
  'models.refresh_unavailable': 'T3 未提供 RPC 模型刷新；若模型仍为旧列表，请显式重启 T3 服务。',
  'models.restart_t3': '重启 T3 服务…',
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
  'error.elevated_mode_requires_opt_in': 'full-access 需要显式用户确认，并开启配置中的“允许 full-access”。',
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
}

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

function classifyThreadView(t, { sessionIds = [], cwd = null, projectId = null, ttlDays = 7 } = {}) {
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
    const safePrefs = [defaultRuntimeMode, 'approval-required', 'auto-accept-edits', 'ask', 'default']
    const safe = safePrefs.find(m => modes.includes(m))
    if (safe) next.runtimeMode = safe
  }
  if (next.runtimeMode && isElevatedMode(next.runtimeMode) && !next.confirmFullAccess) {
    next.needsConfirm = true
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
// PURE_LOGIC_END

// ---------------------------------------------------------------------------
// Host bridge / i18n fallbacks
// ---------------------------------------------------------------------------

const STYLE_ID = 't3agents-styles'
const DEFAULT_LOOPBACK_BASE = 'http://127.0.0.1:3773'
const DEFAULT_SETTINGS_URL = `${DEFAULT_LOOPBACK_BASE}/settings/providers`
let CTX = null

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
  let locale = 'en'
  try {
    const maybe = CTX?.i18n?.locale || CTX?.i18n?.getLocale?.()
    if (typeof maybe === 'string') locale = maybe
  } catch {
    locale = 'en'
  }
  return translateForLocale(locale, key, ...args)
}

function useT() {
  const t = usePluginI18n(PLUGIN_ID)
  return typeof t === 'function' ? t : (key, ...args) => tr(key, ...args)
}

function notify(kind, message) {
  try {
    host.notify?.({ kind, message })
  } catch {
    // ignore when host.notify is unavailable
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
    if (err.status === 404) setStore({ profileUnavailable: true })
    if (err.code === 'profile_disabled' || err.status === 423) setStore({ profileEnabled: false })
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
.t3l-agent-avatar { position:relative; width:26px; height:26px; border-radius:8px; background:color-mix(in srgb, var(--ui-text-primary) 5%, transparent); border:1px solid var(--ui-stroke-secondary); display:inline-flex; align-items:center; justify-content:center; flex-shrink:0; font-size:10px; font-weight:700; color:var(--ui-text-secondary); }
.t3l-agent-avatar-dot { position:absolute; right:-2px; bottom:-2px; width:8px; height:8px; border-radius:9999px; border:1.5px solid var(--ui-bg-elevated,#fff); }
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
.t3l-switcher-group-label { padding:6px 10px 4px; font-size:10.5px; font-weight:600; color:var(--ui-text-tertiary); display:flex; align-items:center; justify-content:space-between; }
.t3l-page-sidebar { width:310px; min-width:250px; max-width:350px; flex-shrink:0; display:flex; flex-direction:column; min-height:0; overflow:hidden; background:var(--portal-sidebar-background,var(--ui-bg-elevated,#fff)); border-right:1px solid var(--ui-stroke-secondary); }
.t3l-page-list { flex:1 1 0%; min-height:0; overflow-y:auto; overflow-x:hidden; padding:0 10px 12px; display:flex; flex-direction:column; gap:12px; }
.t3l-page-group { display:flex; flex-direction:column; gap:2px; min-width:0; }
.t3l-page-group-label { display:flex; align-items:center; justify-content:space-between; gap:6px; padding:4px 8px; font-size:11px; color:var(--ui-text-tertiary); }
.t3l-page-row { display:flex; flex-direction:column; gap:4px; width:100%; min-width:0; box-sizing:border-box; overflow:hidden; padding:8px 10px; border-radius:6px; border:1px solid transparent; background:transparent; text-align:left; cursor:pointer; }
.t3l-page-row:hover { background:var(--ui-control-hover-background); }
.t3l-page-row[data-active="true"] { background:color-mix(in srgb, var(--ui-accent) 10%, transparent); }
.t3l-page-row-head { display:flex; align-items:center; gap:7px; width:100%; min-width:0; overflow:hidden; }
.t3l-page-row-title { flex:1 1 0%; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:12.5px; font-weight:500; color:var(--ui-text-primary); }
.t3l-page-row-meta { display:flex; align-items:center; gap:6px; width:100%; min-width:0; padding-left:33px; font-size:11px; color:var(--ui-text-tertiary); overflow:hidden; }
.t3l-page-row-model { flex:0 1 auto; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.t3l-directive-card { margin:6px 0; max-width:560px; border-radius:12px; border:1px solid var(--ui-stroke-secondary); background:color-mix(in srgb, var(--ui-text-primary) 3%, transparent); padding:10px 12px; display:flex; align-items:center; gap:10px; }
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
  profile: 'default',
  profileKey: null,
  profileLabel: 'default',
  profileEnabled: true,
  profileUnavailable: false,
  allowFullAccess: false,
  defaultRuntimeMode: 'approval-required',
  threads: [],
  stateInfo: null,
  browserSession: null,
  providers: [],
  defaultProvider: null,
  defaultModel: null,
  settingsUrl: DEFAULT_SETTINGS_URL,
  projects: [],
  ttlDays: 7,
  counts: { current: 0, project: 0, other: 0, all: 0, expired: 0, archived: 0, children: 0 },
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
  modelSignature: null,
  providersUpdatedAt: null,
  pendingEnable: [],
  lastScan: null,
}

const listeners = new Set()
let inflightThreads = null
let inflightMeta = null
let pollTimer = null
let ttlInitialized = false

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
  emit()
}

function isProfileBlocked() {
  return Boolean(storeState.profileUnavailable || storeState.profileEnabled === false)
}

async function refreshMeta() {
  if (!CTX) return
  if (inflightMeta) return inflightMeta
  inflightMeta = Promise.allSettled([
    api('/state'),
    api('/profile'),
    api('/providers'),
    api('/projects'),
  ])
    .then(([st, prof, prov, proj]) => {
      const patch = {}
      if (st.status === 'fulfilled' && st.value) {
        const val = st.value
        patch.stateInfo = val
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
      }
      if (prof.status === 'fulfilled' && prof.value) {
        const p = prof.value
        if (typeof p.enabled === 'boolean') patch.profileEnabled = p.enabled
        if (typeof p.profileKey === 'string') patch.profileKey = p.profileKey
        if (typeof p.profileLabel === 'string') patch.profileLabel = p.profileLabel
        if (typeof p.allowFullAccess === 'boolean') patch.allowFullAccess = p.allowFullAccess
        if (typeof p.defaultRuntimeMode === 'string') patch.defaultRuntimeMode = p.defaultRuntimeMode
      }
      if (prov.status === 'fulfilled' && prov.value) {
        const pv = prov.value
        const oldSig = storeState.modelSignature
        const newSig = pv.modelSignature || null
        patch.providers = pv.providers || []
        if (pv.settingsUrl && isLoopbackUrl(pv.settingsUrl)) patch.settingsUrl = pv.settingsUrl
        if (pv.defaultProvider !== undefined) patch.defaultProvider = pv.defaultProvider
        if (pv.defaultModel !== undefined) patch.defaultModel = pv.defaultModel
        if (newSig) patch.modelSignature = newSig
        if (pv.refreshedAt) patch.providersUpdatedAt = pv.refreshedAt
        if (Array.isArray(pv.pendingEnable)) patch.pendingEnable = pv.pendingEnable
        if (diffModelSignature(oldSig, newSig)) {
          notify('info', tr('models.updated'))
        }
      }
      if (proj.status === 'fulfilled' && proj.value) {
        patch.projects = proj.value.projects || []
      }
      if (Object.keys(patch).length > 0) setStore(patch)
    })
    .finally(() => {
      inflightMeta = null
    })
  return inflightMeta
}

async function refreshProvidersLight() {
  if (!CTX || isProfileBlocked()) return
  try {
    const oldSig = storeState.modelSignature
    const pv = await api('/providers?refresh=false')
    if (!pv) return
    const newSig = pv.modelSignature || null
    const patch = { providers: pv.providers || [] }
    if (pv.settingsUrl && isLoopbackUrl(pv.settingsUrl)) patch.settingsUrl = pv.settingsUrl
    if (newSig) patch.modelSignature = newSig
    if (pv.refreshedAt) patch.providersUpdatedAt = pv.refreshedAt
    if (Array.isArray(pv.pendingEnable)) patch.pendingEnable = pv.pendingEnable
    setStore(patch)
    if (diffModelSignature(oldSig, newSig)) {
      notify('info', tr('models.updated'))
    }
  } catch {
    // transient poll error; api() already handled 404/profile-disabled state
  }
}

async function refreshThreads(opts = {}) {
  if (!CTX) return []
  if (inflightThreads && !opts.force) return inflightThreads
  setStore({ loading: true })
  const sessionIds = opts.sessionIds !== undefined ? opts.sessionIds : storeState.sessionIds
  const hermesSessionId = opts.hermesSessionId !== undefined ? opts.hermesSessionId : storeState.hermesSessionId
  const body = {
    workspace: opts.workspace !== undefined ? opts.workspace : undefined,
    hermesSessionId: hermesSessionId || undefined,
    hermesSessionIds: Array.isArray(sessionIds) ? sessionIds : undefined,
    cwd: opts.cwd !== undefined ? opts.cwd : (storeState.cwd || undefined),
    ttlDays: opts.ttlDays !== undefined ? opts.ttlDays : storeState.ttlDays,
    includeArchived: true,
  }
  inflightThreads = api('/threads', {
    method: 'POST',
    body: JSON.stringify(body),
  })
    .then(d => {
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
      setStore(patch)
      return patch.threads
    })
    .catch(e => {
      setStore({
        loading: false,
        loadedOnce: true,
        error: localizedError(e, tr),
      })
      return storeState.threads
    })
    .finally(() => {
      inflightThreads = null
    })
  return inflightThreads
}

function ensurePolling() {
  if (pollTimer) return
  refreshMeta()
  refreshThreads()
  pollTimer = setInterval(() => {
    refreshThreads({ force: false })
    refreshProvidersLight()
  }, 8000)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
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

function useHostContext() {
  const storedId = useValue(host.state.focusedStoredSessionId)
  const liveId = useValue(host.state.focusedSessionId)
  const cwd = useValue(host.state.cwd)
  const profile = useValue(host.state.profile)
  const focusedProfile = useValue(host.state.focusedSessionProfile)
  const effectiveProfile = String(focusedProfile || profile || 'default')
  const sessionIds = useMemo(() => {
    const list = []
    for (const val of [storedId, liveId]) {
      if (val && !list.includes(val)) list.push(val)
    }
    return list
  }, [storedId, liveId])
  const hermesSessionId = sessionIds.length > 0 ? sessionIds[0] : null
  const sessionKey = sessionIds.join('|')

  useEffect(() => {
    if (storeState.profile !== effectiveProfile) {
      ttlInitialized = false
      setStore({
        profile: effectiveProfile,
        threads: [],
        providers: [],
        stateInfo: null,
        browserSession: null,
        drawerStack: [],
        composerMenuOpen: false,
        error: null,
        loadedOnce: false,
        counts: { current: 0, project: 0, other: 0, all: 0, expired: 0, archived: 0, children: 0 },
        modelSignature: null,
        profileUnavailable: false,
        profileEnabled: true,
      })
      refreshMeta()
      refreshThreads({ force: true, hermesSessionId, sessionIds, cwd: cwd || null })
    }
  }, [effectiveProfile])

  useEffect(() => {
    const sessionChanged = storeState.hermesSessionId !== hermesSessionId
    const cwdChanged = storeState.cwd !== (cwd || null)
    const idsChanged = storeState.sessionIds.join('|') !== sessionKey
    if (sessionChanged || cwdChanged || idsChanged) {
      setStore({ hermesSessionId, sessionIds, cwd: cwd || null })
    }
    if (sessionChanged || idsChanged) {
      refreshThreads({ force: true, hermesSessionId, sessionIds, cwd: cwd || null })
    }
  }, [sessionKey, cwd])

  return { hermesSessionId, sessionIds, cwd: cwd || null, profile: effectiveProfile }
}

const storeActions = {
  openDrawer(threadId) {
    if (!threadId) return
    setStore({ drawerStack: [threadId], composerMenuOpen: false })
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
      setStore({ drawerStack: [threadId], composerMenuOpen: false })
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
  setMenuOpen(open) {
    const next = Boolean(open)
    if (next) {
      setStore({ composerMenuOpen: true, drawerStack: [] })
    } else {
      setStore({ composerMenuOpen: false })
    }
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
    if (ok) setStore({ composerMenuOpen: false })
  },
  distillThread(thread, opts = {}) {
    if (!thread?.threadId && !thread?.alias) return
    const alias = displayAlias(thread)
    if (thread?.threadId && storeState.hermesSessionId && !isThreadBound(thread, storeState.sessionIds)) {
      storeActions.bindThread(thread.threadId, true).catch(() => {})
    }
    const prompt = opts.apply ? buildApplyProposalPrompt(alias) : buildDistillPrompt(alias)
    const fill = () => {
      const ok = insertIntoComposer(prompt)
      if (ok) {
        setStore({ composerMenuOpen: false })
        notify('info', tr(opts.apply ? 'detail.apply_filled' : 'detail.distill_filled'))
      }
    }
    const onConsole =
      typeof window !== 'undefined' && String(window.location?.pathname || '').startsWith('/t3agents')
    if (onConsole) {
      const target = storeState.hermesSessionId ? `/${encodeURIComponent(storeState.hermesSessionId)}` : '/'
      host.navigate(target)
      setTimeout(fill, 150)
    } else {
      fill()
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
  async archiveExpired(olderThanDays) {
    const days = olderThanDays === 30 ? 30 : 7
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
    const res = await api('/providers/scan', { method: 'POST', body: '{}', timeoutMs: 60000 })
    const patch = { lastScan: res }
    if (Array.isArray(res?.providers)) patch.providers = res.providers
    if (res?.modelSignature) patch.modelSignature = res.modelSignature
    if (Array.isArray(res?.pendingEnable)) patch.pendingEnable = res.pendingEnable
    if (res?.settingsUrl && isLoopbackUrl(res.settingsUrl)) patch.settingsUrl = res.settingsUrl
    setStore(patch)
    return res
  },
  async applyPendingClis(drivers) {
    const res = await api('/providers/scan', {
      method: 'POST',
      body: JSON.stringify({ apply: true, confirm: true, drivers }),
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
    if (res?.enabled === false) setStore({ composerMenuOpen: false, drawerStack: [] })
    return res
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

function ProviderIcon({ provider, size = 13, className }) {
  const short = provider?.shortName || provider?.driverKind || provider?.displayName || '?'
  return jsx('span', {
    className: cn('shrink-0 inline-flex items-center justify-center rounded', className),
    style: { width: size, height: size, fontSize: Math.max(8, size - 4), fontWeight: 700 },
    children: String(short).slice(0, 2).toUpperCase(),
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

function AgentAvatar({ provider, status, waitingForInput, size = 26, t }) {
  const effective = waitingForInput ? 'waiting' : status
  const pulsing = RUNNING_PULSE_STATUSES.has(effective)
  return jsxs('div', {
    className: 't3l-agent-avatar',
    style: { width: size, height: size },
    title: t ? t(`status.${effective || 'unknown'}`) : statusLabel(effective),
    children: [
      jsx(ProviderIcon, { provider, size: Math.max(10, size - 8) }),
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

function ProviderTools({ compact = false, t }) {
  const snap = useStore()
  const [refreshing, setRefreshing] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [applying, setApplying] = useState(false)
  const [restarting, setRestarting] = useState(false)

  const refresh = async () => {
    if (refreshing) return
    setRefreshing(true)
    try {
      const res = await storeActions.refreshModels({})
      if (res?.refreshNoticeCode === 'model_refresh_unavailable' || (res?.rpcRefresh && res.rpcRefresh.supported === false)) {
        notify('warning', t('models.refresh_unavailable'))
      } else {
        notify('success', t('models.refreshed'))
      }
    } catch (e) {
      notify('error', localizedError(e, t))
    } finally {
      setRefreshing(false)
    }
  }

  const restartT3 = async () => {
    if (restarting) return
    if (typeof window !== 'undefined' && !window.confirm(t('models.restart_confirm'))) return
    setRestarting(true)
    try {
      await storeActions.refreshModels({ restartService: true, confirmRestart: true })
      notify('success', t('models.restarted'))
    } catch (e) {
      notify('error', localizedError(e, t))
    } finally {
      setRestarting(false)
    }
  }

  const scan = async () => {
    if (scanning) return
    setScanning(true)
    try {
      const res = await storeActions.scanProviders()
      const installed = (res?.installedAgents || []).length || (res?.installedDrivers || []).length
      notify('success', t('scan.summary', installed, res?.readyCount || 0, []))
    } catch (e) {
      notify('error', `${t('cli.scan_failed')}: ${localizedError(e, t)}`)
    } finally {
      setScanning(false)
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

  const refreshCap = snap.providers?.[0]?.ready === true
  return jsxs('div', {
    className: cn('flex flex-col gap-1.5', compact ? 'items-start' : 'w-full'),
    children: [
      jsxs('div', {
        className: 'flex items-center gap-1 flex-wrap',
        children: [
          jsxs('button', {
            type: 'button',
            onClick: refresh,
            disabled: refreshing,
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
            disabled: scanning,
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
            disabled: restarting,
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
      await Promise.all([refreshMeta(), refreshThreads({ force: true })])
    } finally {
      setRetrying(false)
    }
  }

  const ensure = async () => {
    if (ensuring || retrying) return
    setEnsuring(true)
    try {
      const res = await api('/service/ensure', { method: 'POST', body: '{}', timeoutMs: 60000 })
      await Promise.all([refreshMeta(), refreshThreads({ force: true })])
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
  const [confirmFullAccess, setConfirmFullAccess] = useState(false)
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
    const safePrefs = [snap.defaultRuntimeMode, 'approval-required', 'auto-accept-edits', 'ask', 'default']
    if (!runtimeMode || !runtimeModes.includes(runtimeMode)) {
      const safe = safePrefs.find(m => runtimeModes.includes(m))
      setRuntimeMode(safe || '')
      setConfirmFullAccess(false)
    }
  }, [runtimeModes.join('|'), snap.defaultRuntimeMode])

  const elevated = isElevatedMode(runtimeMode)
  const onlyElevated = runtimeModes.length > 0 && runtimeModes.every(m => isElevatedMode(m))

  const onProviderChange = nextId => {
    setProviderId(nextId)
    const found = providers.find(p => providerIdOf(p) === nextId)
    setModel(pickDefaultModelId(found?.models || []))
    setThinkingLevel('')
    setRuntimeMode('')
    setConfirmFullAccess(false)
    setErr(null)
  }

  const submit = async () => {
    const cleanPrompt = prompt.trim()
    if (!cleanPrompt || submitting) return
    if (elevated && !confirmFullAccess) {
      setErr(t('launch.full_access_warning'))
      return
    }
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
          confirmFullAccess: elevated ? confirmFullAccess : undefined,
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
                    onChange: e => {
                      setRuntimeMode(e.target.value)
                      setConfirmFullAccess(false)
                    },
                    children: [
                      onlyElevated ? jsx('option', { value: '', children: t('launch.runtime_mode_safe_only') }) : null,
                      ...(onlyElevated ? [] : [jsx('option', { value: '', children: t('launch.runtime_mode_default') }, '__default')]),
                      ...runtimeModes.map(m => jsx('option', { value: m, children: m }, m)),
                    ],
                  })
                : jsx('div', { className: 'text-[11.5px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('launch.runtime_mode_default') }),
              elevated
                ? jsxs('div', {
                    className: 'flex flex-col gap-1.5 mt-1 p-2 rounded-md text-[11px]',
                    style: {
                      color: 'var(--ui-status-warning, #e6b450)',
                      background: 'color-mix(in srgb, var(--ui-status-warning, #e6b450) 10%, transparent)',
                      border: '1px solid color-mix(in srgb, var(--ui-status-warning, #e6b450) 30%, transparent)',
                    },
                    children: [
                      jsx('div', { children: t('launch.full_access_warning') }),
                      jsxs('label', {
                        className: 'flex items-start gap-1.5 cursor-pointer',
                        children: [
                          jsx('input', {
                            type: 'checkbox',
                            checked: confirmFullAccess,
                            onChange: e => setConfirmFullAccess(e.target.checked),
                          }),
                          jsx('span', { children: t('launch.full_access_confirm') }),
                        ],
                      }),
                    ],
                  })
                : null,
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
          disabled: submitting || !prompt.trim() || (elevated && !confirmFullAccess),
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
  const [showChildren, setShowChildren] = useState(false)
  const [editingAlias, setEditingAlias] = useState(false)
  const [aliasInput, setAliasInput] = useState('')
  const [cfgOpen, setCfgOpen] = useState(false)
  const [cfgProviderId, setCfgProviderId] = useState('')
  const [cfgModel, setCfgModel] = useState('')
  const [cfgThinkingLevel, setCfgThinkingLevel] = useState('')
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

  const cfgProvider = useMemo(
    () => providers.find(p => providerIdOf(p) === cfgProviderId) || bestProviderFor(providers, snap.defaultProvider),
    [providers, cfgProviderId, snap.defaultProvider]
  )
  const currentProviderObj = useMemo(() => providers.find(p => providerIdOf(p) === thProviderId) || null, [providers, thProviderId])
  const cfgModels = cfgProvider?.models || []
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

      pendingCount > 0
        ? jsx('div', {
            className: 'px-4 py-2 text-[11.5px] shrink-0',
            style: {
              borderBottom: '1px solid var(--ui-stroke-secondary)',
              background: 'color-mix(in srgb, var(--ui-status-warning, #e6b450) 10%, transparent)',
              color: 'var(--ui-status-warning, #e6b450)',
            },
            children: t('detail.pending_n', pendingCount),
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
              jsx('button', {
                type: 'button',
                onClick: () => storeActions.distillThread({ ...th, alias: currentAlias, threadId }, { apply: true }),
                className: 't3l-btn-soft',
                title: t('brand.applyHint'),
                children: t('detail.apply_proposals'),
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
                              isElevatedMode(th.runtimeMode)
                                ? jsx('div', {
                                    className: 'text-[11.5px] p-2 rounded-md',
                                    style: {
                                      color: 'var(--ui-status-warning, #e6b450)',
                                      background: 'color-mix(in srgb, var(--ui-status-warning, #e6b450) 10%, transparent)',
                                    },
                                    children: `${t('detail.cfg_runtime_mode')}: ${th.runtimeMode}. ${t('detail.cfg_elevated_warning')}`,
                                  })
                                : null,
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
  const { hermesSessionId, sessionIds, cwd } = useHostContext()
  const snap = useStore()
  const [tab, setTab] = useState('current')
  const [showNew, setShowNew] = useState(false)
  const [cleaning, setCleaning] = useState(false)
  const [archivingId, setArchivingId] = useState(null)
  const archivingRef = useRef(null)

  const open = snap.composerMenuOpen
  const blocked = isProfileBlocked()

  const threads = useMemo(
    () => (snap.threads || []).filter(x => x && !isSubagentChildThread(x) && !x.archived),
    [snap.threads]
  )
  const withCategory = useMemo(
    () => threads.map(x => ({ ...x, _cat: classifyThreadView(x, { sessionIds, cwd, ttlDays: snap.ttlDays }) })),
    [threads, sessionIds, cwd, snap.ttlDays]
  )
  const currentThreads = useMemo(() => withCategory.filter(x => x._cat === 'current'), [withCategory])
  const projectThreads = useMemo(() => withCategory.filter(x => x._cat === 'project'), [withCategory])
  const activeThreads = useMemo(() => withCategory.filter(x => ['current', 'project', 'other'].includes(x._cat)), [withCategory])
  const expiredThreads = useMemo(() => withCategory.filter(x => x._cat === 'expired'), [withCategory])
  const counts = {
    current: snap.counts?.current ?? currentThreads.length,
    project: snap.counts?.project ?? projectThreads.length,
    all: snap.counts?.all ?? activeThreads.length,
    expired: snap.counts?.expired ?? expiredThreads.length,
  }
  const currentList =
    tab === 'current' ? currentThreads :
    tab === 'project' ? projectThreads :
    tab === 'expired' ? expiredThreads :
    activeThreads
  const runningCount = threads.filter(x => ACTIVE_STATUSES.has(x.status)).length
  const badgeCount = runningCount > 0 ? runningCount : counts.current

  useEffect(() => {
    if (!open) return
    refreshThreads({ force: true })
    refreshProvidersLight()
  }, [open])

  if (blocked) return null

  const notifyError = e => notify('error', localizedError(e, t))

  const cleanup = async () => {
    if (cleaning) return
    setCleaning(true)
    try {
      await storeActions.archiveExpired(snap.ttlDays === 30 ? 30 : 7)
    } catch (e) {
      notifyError(e)
    } finally {
      setCleaning(false)
    }
  }

  const archiveThread = async threadId => {
    if (!threadId || archivingRef.current) return
    archivingRef.current = threadId
    setArchivingId(threadId)
    try {
      await storeActions.archiveThread(threadId)
    } catch (e) {
      notifyError(e)
    } finally {
      archivingRef.current = null
      setArchivingId(null)
    }
  }

  const showOnboarding = !snap.stateInfo || snap.stateInfo.healthy === false || snap.stateInfo.ok === false || snap.stateInfo.readyProviders === 0
  const toggleMenu = e => {
    e?.preventDefault?.()
    e?.stopPropagation?.()
    storeActions.setMenuOpen(!storeState.composerMenuOpen)
  }

  return jsxs(Popover, {
    open,
    onOpenChange: v => storeActions.setMenuOpen(v),
    modal: false,
    children: [
      jsx(PopoverTrigger, {
        asChild: true,
        children: jsxs('button', {
          type: 'button',
          title: t('brand.entryTitle'),
          className: 't3l-action-btn',
          'data-open': String(open),
          'aria-haspopup': 'dialog',
          'aria-expanded': String(open),
          style: { pointerEvents: 'auto' },
          onPointerDown: e => e.stopPropagation(),
          onClick: toggleMenu,
          children: [
            runningCount > 0 ? statusDot('running', false, t) : jsx(T3AgentsIcon, { size: 16 }),
            jsx('span', { children: t('brand.name') }),
            badgeCount > 0
              ? jsx('span', { className: 't3l-count-pill', 'data-running': String(runningCount > 0), children: String(badgeCount) })
              : null,
          ],
        }),
      }),
      jsxs(PopoverContent, {
        align: 'end',
        side: 'top',
        sideOffset: 8,
        collisionPadding: 12,
        className: 't3l-popover-panel p-0',
        onOpenAutoFocus: e => e.preventDefault(),
        style: {
          width: 'min(450px, 90vw)',
          maxHeight: 'min(72dvh, 660px)',
          padding: 0,
          zIndex: 140,
          pointerEvents: 'auto',
        },
        children: [
          jsxs('div', {
            className: 'px-3.5 py-2.5 flex items-center gap-2 shrink-0 flex-wrap',
            style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
            children: [
              jsx(T3AgentsIcon, { size: 16 }),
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
                  storeActions.setMenuOpen(false)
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
              jsx('button', { type: 'button', onClick: () => setTab('all'), className: 't3l-tab', 'data-active': String(tab === 'all'), children: t('panel.tab_all_n', counts.all) }),
              jsx('button', { type: 'button', onClick: () => setTab('expired'), className: 't3l-tab', 'data-active': String(tab === 'expired'), children: t('panel.tab_expired_n', counts.expired) }),
              jsx('div', { className: 'flex-1' }),
              tab === 'expired' && expiredThreads.length > 0
                ? jsx('button', {
                    type: 'button',
                    onClick: cleanup,
                    disabled: cleaning,
                    className: 't3l-btn-soft',
                    children: cleaning ? t('panel.cleaning') : t('panel.cleanup'),
                  })
                : null,
            ],
          }),
          jsx('div', {
            className: 't3l-scroll flex-1 min-h-0 overflow-y-auto p-2 flex flex-col gap-1',
            children: currentList.length === 0
              ? jsx('div', {
                  className: 'py-6 px-4 text-center text-[12px]',
                  style: { color: 'var(--ui-text-tertiary)' },
                  children: tab === 'current' ? t('panel.empty_session') : t('panel.empty_other'),
                })
              : currentList.map(item => {
                  const alias = displayAlias(item)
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
                          jsx('div', {
                            className: 'text-[11px] truncate',
                            style: { color: 'var(--ui-text-quaternary)' },
                            children: [shortModel(item.model), item.projectName || '', timeAgo(item.updatedAt || item.lastActiveAt, CTX?.i18n?.locale || 'en')].filter(Boolean).join(' · '),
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
                            onClick: () => archiveThread(item.threadId),
                            disabled: Boolean(archivingId),
                            className: 't3l-btn-soft t3l-row-action',
                            title: t('panel.archive_title'),
                            children: archivingId === item.threadId ? t('panel.archiving') : t('panel.archive'),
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
                }),
          }),
        ],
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
  const targetId = attrs?.id || attrs?.threadId || ''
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
          jsx('div', {
            className: 'text-[11px] truncate',
            style: { color: 'var(--ui-text-quaternary)' },
            children: [t(`status.${status}`), model].filter(Boolean).join(' · '),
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

  useEffect(() => {
    if (!currentId) return
    const onKey = e => {
      if (e.key === 'Escape') storeActions.closeDrawer()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [currentId])

  if (!currentId) return null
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

// ---------------------------------------------------------------------------
// Console page (/t3agents)
// ---------------------------------------------------------------------------

function ProfileControls({ t }) {
  const snap = useStore()
  const [busy, setBusy] = useState(false)
  const toggleEnabled = async () => {
    if (busy) return
    if (snap.profileEnabled) {
      if (typeof window !== 'undefined' && !window.confirm(t('console.confirm_disable'))) return
    }
    setBusy(true)
    try {
      await storeActions.updateProfile({ enabled: !snap.profileEnabled })
      notify('success', t(snap.profileEnabled ? 'console.profile_disabled_ok' : 'console.profile_enabled_ok'))
      refreshMeta()
    } catch (e) {
      notify('error', `${t('console.profile_update_failed')}: ${localizedError(e, t)}`)
    } finally {
      setBusy(false)
    }
  }
  const toggleFullAccess = async () => {
    if (busy) return
    if (!snap.allowFullAccess) {
      if (typeof window !== 'undefined' && !window.confirm(t('console.confirm_enable_full'))) return
    }
    setBusy(true)
    try {
      await storeActions.updateProfile({ allowFullAccess: !snap.allowFullAccess })
      notify('success', t('console.full_access_updated'))
    } catch (e) {
      notify('error', localizedError(e, t))
    } finally {
      setBusy(false)
    }
  }
  return jsxs('div', {
    className: 'px-3.5 pb-2.5 flex items-center gap-1.5 flex-wrap shrink-0 text-[10.5px]',
    style: { color: 'var(--ui-text-tertiary)' },
    children: [
      jsx('span', { className: 'min-w-0 truncate', children: t('console.profile_label', snap.profileLabel || snap.profile || 'default') }),
      jsx('button', {
        type: 'button',
        onClick: toggleEnabled,
        disabled: busy,
        className: 't3l-btn-soft',
        children: snap.profileEnabled === false ? t('console.enable_profile') : t('console.disable_profile'),
      }),
      jsx('button', {
        type: 'button',
        onClick: toggleFullAccess,
        disabled: busy,
        className: snap.allowFullAccess ? 't3l-btn-accent' : 't3l-btn-soft',
        children: snap.allowFullAccess ? t('console.allow_full_access_on') : t('console.allow_full_access_off'),
      }),
    ],
  })
}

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
      jsx(T3AgentsIcon, { size: 32 }),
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
      .filter(x => x && !isSubagentChildThread(x))
      .filter(x => {
        const cat = classifyThreadView(x, { sessionIds, cwd, ttlDays: snap.ttlDays })
        if (filterMode === 'active') return cat !== 'expired' && cat !== 'archived'
        if (filterMode === 'expired') return cat === 'expired'
        if (filterMode === 'archived') return cat === 'archived' || Boolean(x.archived)
        return true
      })
      .filter(x => {
        if (!q) return true
        return `${x.alias || ''} ${x.title || ''} ${x.projectName || ''} ${x.threadId || ''}`.toLowerCase().includes(q)
      })
      .sort((a, b) => new Date(b.updatedAt || b.lastActiveAt || 0) - new Date(a.updatedAt || a.lastActiveAt || 0))
  }, [snap.threads, search, filterMode, sessionIds, cwd, snap.ttlDays])

  const groupedByProject = useMemo(() => {
    const map = new Map()
    for (const x of filtered) {
      const key = displayProjectName(x.projectName || x.workspaceRoot, t('detail.project_fallback'))
      if (!map.has(key)) map.set(key, [])
      map.get(key).push(x)
    }
    return Array.from(map.entries())
  }, [filtered, t])

  const runningCount = useMemo(
    () => (snap.threads || []).filter(x => x && !x.archived && !isSubagentChildThread(x) && ACTIVE_STATUSES.has(x.status)).length,
    [snap.threads]
  )

  const cleanup = async () => {
    if (cleaning) return
    setCleaning(true)
    try {
      await storeActions.archiveExpired(snap.ttlDays === 30 ? 30 : 7)
    } catch (e) {
      notify('error', localizedError(e, t))
    } finally {
      setCleaning(false)
    }
  }

  const showOnboarding = !snap.stateInfo || snap.stateInfo.healthy === false || snap.stateInfo.ok === false || snap.stateInfo.readyProviders === 0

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
              jsx(T3AgentsIcon, { size: 16 }),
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
              jsx('button', {
                type: 'button',
                onClick: () => { refreshThreads({ force: true }); refreshMeta() },
                title: t('common.refresh'),
                className: 't3l-icon-btn shrink-0',
                children: jsx(Codicon, { name: snap.loading ? 'loading' : 'refresh', className: snap.loading ? 't3l-spin' : undefined }),
              }),
            ],
          }),
          jsx(ProfileControls, { t }),
          jsx('div', {
            className: 'px-3.5 pb-2 shrink-0',
            children: jsx(ProviderTools, { compact: true, t }),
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
                { id: 'archived', label: `${t('console.filter_archived')} (${snap.counts?.archived ?? 0})` },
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
                  : groupedByProject.length === 0
                    ? jsx('div', { className: 'px-2 py-6 text-center text-[12px]', style: { color: 'var(--ui-text-tertiary)' }, children: t('console.empty') })
                    : groupedByProject.map(([projName, items]) => jsxs('div', {
                        className: 't3l-page-group',
                        children: [
                          jsxs('div', {
                            className: 't3l-page-group-label',
                            children: [
                              jsx('span', { className: 'truncate min-w-0', children: projName }),
                              jsx('span', { className: 'shrink-0', children: String(items.length) }),
                            ],
                          }),
                          ...items.map(item => {
                            const active = !creating && selected === item.threadId
                            const bound = isThreadBound(item, sessionIds)
                            const alias = displayAlias(item)
                            const subCount = item.childCount || 0
                            return jsxs('button', {
                              type: 'button',
                              onClick: () => {
                                setCreating(false)
                                setHistory([item.threadId])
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
                                  ],
                                }),
                                jsxs('div', {
                                  className: 't3l-page-row-meta',
                                  children: [
                                    jsx('span', { className: 't3l-page-row-model', children: shortModel(item.model) }),
                                    jsx('span', { className: 'shrink-0', children: timeAgo(item.updatedAt || item.lastActiveAt, CTX?.i18n?.locale || 'en') }),
                                    subCount > 0 ? jsx('span', { className: 'shrink-0', children: `· ${t('console.children_n', subCount)}` }) : null,
                                    bound ? jsx('span', { className: 'shrink-0 font-medium', style: { color: 'var(--ui-accent)' }, children: t('console.bound') }) : null,
                                  ],
                                }),
                              ],
                            }, item.threadId)
                          }),
                        ],
                      }, projName)),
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
                    jsx('div', { className: 't3l-empty-mark', children: jsx(T3AgentsIcon, { size: 28, className: 'opacity-85' }) }),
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
    try {
      ctx.i18n?.register?.({
        en: EN_MESSAGES,
        zh: ZH_MESSAGES,
        'zh-CN': ZH_MESSAGES,
        'zh-Hans': ZH_MESSAGES,
      })
    } catch {
      // Older host without plugin i18n falls back to local English strings.
    }
    const styleEl = injectStyles()
    ensurePolling()
    ctx.onDispose?.(() => {
      styleEl?.remove?.()
      stopPolling()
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
