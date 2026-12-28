import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const pluginPath = path.resolve(__dirname, '..', 'desktop', 'plugin.js')
const src = fs.readFileSync(pluginPath, 'utf8')
const start = src.indexOf('// PURE_LOGIC_START')
const end = src.indexOf('// PURE_LOGIC_END')
assert.ok(start >= 0 && end > start, 'pure logic markers present')
const pure = src.slice(start, end)
const factory = new Function(`${pure}; return {
  EN_MESSAGES, ZH_MESSAGES, HOST_EN_MESSAGES, HOST_ZH_MESSAGES, toNestedMessages,
  PROVIDER_ICONS, resolveProviderIconKey, translateForLocale, localeResourceKey, isElevatedMode, isLoopbackUrl,
  normalizePath, isSameProjectPath, isSubagentChildThread, isThreadBound, classifyThreadView,
  mergeActivityEntries, diffModelSignature, reconcileSelection, buildDistillPrompt,
  buildApplyProposalPrompt, buildOrchestrationRewrite, pickDefaultModelId, timeAgo, statusLabel,
  groupThreadsByProjectOrSession, buildThreeLevelGroups, pendingApprovalCountOf
}`)
const api = factory()

// i18n key parity and behavior
const enKeys = Object.keys(api.EN_MESSAGES).sort()
const zhKeys = Object.keys(api.ZH_MESSAGES).sort()
assert.deepEqual(zhKeys, enKeys, 'EN and ZH message keys must match')
assert.equal(enKeys.length, 249, 'expected 249 message keys')
assert.equal(api.translateForLocale('en', 'panel.tab_current'), 'Current session')
assert.equal(api.translateForLocale('zh', 'panel.tab_current'), '当前会话')
assert.equal(api.translateForLocale('zh-CN', 'panel.tab_current'), '当前会话')
assert.equal(api.translateForLocale('zh-Hans', 'panel.tab_current'), '当前会话')
assert.equal(api.translateForLocale('fr', 'panel.tab_current'), 'Current session')
assert.equal(api.translateForLocale('ja', 'missing.key'), 'missing.key')
assert.equal(api.translateForLocale('zh-CN', 'panel.tab_current_n', 3), '当前会话 (3)')
assert.equal(api.translateForLocale('en', 'panel.tab_current_n', 3), 'Current session (3)')
assert.equal(api.translateForLocale('zh-CN', 'panel.tab_agent_n', 4), '智能体 (4)')
assert.equal(api.translateForLocale('en', 'panel.tab_agent_n', 4), 'Agent (4)')

// host browser-transport resolves nested trees by dot-path; every flat key must resolve
const resolveDotPath = (tree, key) =>
  String(key).split('.').reduce((node, part) => (node && typeof node === 'object' ? node[part] : undefined), tree)
for (const [label, tree] of [['en', api.HOST_EN_MESSAGES], ['zh', api.HOST_ZH_MESSAGES]]) {
  for (const key of enKeys) {
    const raw = resolveDotPath(tree, key)
    assert.notEqual(raw, undefined, `${label} nested tree missing ${key}`)
    const value = typeof raw === 'function' ? raw(3, ['x'], ['pi']) : raw
    assert.equal(typeof value, 'string', `${label} ${key} must resolve to string`)
    assert.ok(value.length > 0, `${label} ${key} must be non-empty`)
    assert.notEqual(value, key, `${label} ${key} must not fall back to raw key`)
  }
}

// provider icon resolution (no text '?' fallback)
assert.equal(api.resolveProviderIconKey({ providerInstanceId: 'pi' }), 'pi')
assert.equal(api.resolveProviderIconKey({ providerInstanceId: 'antigravity' }), 'antigravity')
assert.equal(api.resolveProviderIconKey({ providerInstanceId: 'claudeAgent' }), 'claudeAgent')
assert.equal(api.resolveProviderIconKey({ modelSelection: { instanceId: 'codex' } }), 'codex')
assert.equal(api.resolveProviderIconKey({ providerInstanceId: '@t3:pi' }), 'pi')
assert.equal(api.resolveProviderIconKey({ providerInstanceId: 't3-gmi' }), 'google')
assert.equal(api.resolveProviderIconKey({}), null)
assert.equal(Object.keys(api.PROVIDER_ICONS).length, 11, 'all 11 provider icons present')
assert.equal(api.PROVIDER_ICONS.antigravity.kind, 'image')
assert.match(api.PROVIDER_ICONS.antigravity.dataUrl, /^data:image\/png;base64,/)

// #15: composer action button toggles a single overlay-mounted floating panel
// (no Radix Popover / DismissableLayer on composer trigger, so no dual-pane ghost
// popups and no mousemove/focus-outside auto-dismissal)
assert.equal(src.includes('onPointerDown'), false, 'no onPointerDown blocker on composer trigger')
assert.ok(src.includes('function ComposerActionButton()'), 'ComposerActionButton present')
assert.ok(src.includes('function ComposerMenuPanel()'), 'ComposerMenuPanel extracted for overlay rendering')
assert.ok(src.includes('composerMenuOpen: false'), 'composerMenuOpen store flag initialised')
assert.ok(src.includes('composerMenuAnchor: null'), 'composerMenuAnchor store rect initialised')
assert.ok(src.includes('toggleComposerMenu('), 'toggleComposerMenu action present')
assert.ok(src.includes('t3l-menu-overlay-root'), 'floating panel rendered in chat.overlay')
assert.ok(src.includes('t3l-menu-backdrop'), 'explicit click-outside backdrop closes menu')

// #16: redundant console profile buttons removed; no full-access confirmation gate in launch form
assert.equal(src.includes('ProfileControls'), false, 'ProfileControls removed from console')
assert.equal(src.includes("t('console.disable_profile')"), false, 'disable-for-agent button not rendered')
assert.equal(src.includes("t('console.allow_full_access_off')"), false, 'allow-full-access button not rendered')
assert.equal(src.includes('confirmFullAccess'), false, 'launch form no longer blocks on confirmFullAccess')
assert.equal(api.translateForLocale('en', 'approval.pending_badge'), 'Pending approval')
assert.equal(api.translateForLocale('zh', 'approval.pending_badge'), '待审批')
assert.equal(api.translateForLocale('en', 'approval.pending_tooltip', 2), '2 sub-agent approval(s) waiting')
assert.equal(api.translateForLocale('zh', 'approval.pending_tooltip', 2), '有 2 项子 Agent 操作待审批')
assert.equal(api.translateForLocale('en', 'approval.approve'), 'Approve')
assert.equal(api.translateForLocale('zh', 'approval.decline'), '拒绝')
assert.equal(api.translateForLocale('en', 'approval.notify_body', 'pi', 'run ls'), '@t3:pi: run ls')
assert.equal(api.translateForLocale('zh', 'approval.notify_body', 'pi', 'run ls'), '@t3:pi：run ls')
assert.equal(api.pendingApprovalCountOf({ pendingApprovalCount: 2 }), 2)
assert.equal(api.pendingApprovalCountOf({ pendingApprovals: [{ requestId: 'r1' }] }), 1)
assert.equal(api.pendingApprovalCountOf({ waitingForApproval: true }), 1)
assert.equal(api.pendingApprovalCountOf({}), 0)
assert.ok(src.includes("t('approval.pending_badge')"), 'approval badge wired in UI')
assert.ok(src.includes("t('approval.approve')") && src.includes("t('approval.decline')"), 'inline approve/deny buttons wired')
assert.ok(src.includes("'/thread/approval/respond'"), 'approval respond endpoint wired')
assert.ok(src.includes('pendingApprovalCountOf'), 'pending approval count helper used')
assert.ok(src.includes("defaultRuntimeMode: 'approval-required'"), 'store default runtime mode is approval-required')
// CLI scan is read-only first, then asks a native confirm before enabling pending + disabled CLIs
assert.ok(src.includes('JSON.stringify({ apply: false })'), 'scanProviders performs a read-only scan first')
assert.ok(src.includes("t('cli.enable_confirm', toEnable.join(', '))"), 'scan prompts native confirm before enabling CLIs')
assert.ok(src.includes('applyPendingClis(toEnable, { enableDisabled: true })'), 'confirmed scan enables pending and disabled CLIs')

// no CJK outside ZH_MESSAGES bundle
const zhStart = src.indexOf('const ZH_MESSAGES = {')
const zhEnd = src.indexOf('const STATUS_COLORS = {')
const outside = src.slice(0, zhStart) + src.slice(zhEnd)
assert.equal(/[\u4e00-\u9fff]/.test(outside), false, 'no hardcoded CJK outside ZH_MESSAGES')

// loopback URL validation
for (const url of ['http://127.0.0.1:3773/mcp', 'http://localhost:8080', 'http://[::1]:4000', 'https://127.0.0.2/x']) {
  assert.equal(api.isLoopbackUrl(url), true, url)
}
for (const url of ['http://evil.com', 'http://127.0.0.1@evil.com', 'file:///C:/x', 'javascript:alert(1)', 'http://0.0.0.0:3773', '']) {
  assert.equal(api.isLoopbackUrl(url), false, url)
}

// visible middleware rewrites: text === userText, no hidden markers
const r1 = api.buildOrchestrationRewrite('/t3-cc fix login', {})
assert.equal(r1.text, '@t3-cc fix login')
assert.equal(r1.userText, r1.text)
assert.equal(r1.text.includes('t3agents-orchestrate'), false)
const r2 = api.buildOrchestrationRewrite('/t3 :foo continue', {})
assert.equal(r2.text, '@t3:foo continue')
assert.equal(r2.userText, r2.text)
assert.equal(api.buildOrchestrationRewrite('/t3 list', {}), null)
const r3 = api.buildOrchestrationRewrite('@t3-AGY check tests', {})
assert.equal(r3.text, '@t3-agy check tests')
assert.equal(r3.userText, r3.text)
assert.equal(api.buildOrchestrationRewrite('legacy [t3agents-distill] note', {}), null)

// read-only distillation prompts (visible; no hidden writes)
const distill = api.buildDistillPrompt('fix-login')
assert.match(distill, /local_t3_read/)
assert.match(distill, /READ-ONLY/i)
assert.match(distill, /Do NOT call memory or skill_manage/i)
assert.equal(/local_t3_send/.test(distill), false)
const applyPrompt = api.buildApplyProposalPrompt('fix-login')
assert.match(applyPrompt, /explicitly confirm/i)
assert.match(applyPrompt, /memory or skill_manage/)
assert.equal(/t3agents-/.test(applyPrompt), false)

// classification and binding
const thread = {
  threadId: 't1', alias: 'fix-login', hermesSessions: ['stored-1'], workspaceRoot: 'C:/proj/sub',
  archived: false, expired: false,
}
assert.equal(api.isThreadBound(thread, ['stored-1', 'key-1']), true)
assert.equal(api.isThreadBound(thread, ['other']), false)
assert.equal(api.classifyThreadView(thread, { sessionIds: ['stored-1'], cwd: 'C:/proj' }), 'current')
assert.equal(api.classifyThreadView({ ...thread, hermesSessions: [] }, { sessionIds: ['stored-1'], cwd: 'C:/proj' }), 'project')
assert.equal(api.classifyThreadView({ ...thread, hermesSessions: [], workspaceRoot: 'D:/x' }, { sessionIds: ['stored-1'], cwd: 'C:/proj' }), 'other')
assert.equal(api.classifyThreadView({ ...thread, expired: true }, { sessionIds: ['stored-1'], cwd: 'C:/proj' }), 'expired')
assert.equal(api.classifyThreadView({ ...thread, archived: true }, { sessionIds: ['stored-1'], cwd: 'C:/proj' }), 'archived')
assert.equal(api.classifyThreadView({ ...thread, parentThreadId: 'p' }, { sessionIds: ['stored-1'], cwd: 'C:/proj' }), 'child')
assert.equal(api.classifyThreadView({ ...thread, category: 'project' }, { sessionIds: ['stored-1'], cwd: 'C:/proj' }), 'project')

// merge and reconcile
const merged = api.mergeActivityEntries(
  [{ id: 'a', position: 2, text: 'old' }, { id: 'b', position: 1, text: 'b' }],
  [{ id: 'a', position: 2, text: 'new' }, { id: 'c', position: 3, text: 'c' }],
)
assert.deepEqual(merged.map(x => x.id), ['b', 'a', 'c'])
assert.equal(merged[1].text, 'new')
assert.equal(api.diffModelSignature('aaaa', 'bbbb'), true)
assert.equal(api.diffModelSignature('aaaa', 'aaaa'), false)
const rec = api.reconcileSelection(
  { providerId: 'pi', model: 'removed-model', thinkingLevel: 'high', runtimeMode: 'full-access' },
  [{ instanceId: 'pi', models: [{ id: 'm1', thinkingValues: ['low'] }], runtimeModes: ['approval-required', 'full-access'] }],
  'approval-required',
)
assert.equal(rec.model, 'm1')
assert.equal(rec.modelChanged, true)
assert.equal(rec.thinkingLevel, '')
assert.equal(rec.needsConfirm, undefined)
const recDefault = api.reconcileSelection(
  { providerId: 'pi' },
  [{ instanceId: 'pi', models: [{ id: 'm1' }], runtimeModes: ['approval-required', 'full-access'] }],
)
assert.equal(recDefault.runtimeMode, 'approval-required')
const recFallback = api.reconcileSelection(
  { providerId: 'pi' },
  [{ instanceId: 'pi', models: [{ id: 'm1' }], runtimeModes: ['auto-accept-edits'] }],
  'full-access',
)
assert.equal(recFallback.runtimeMode, 'auto-accept-edits')

// project-or-session grouping (Hermes Project folder first, otherwise bound Hermes session)
const grouped = api.groupThreadsByProjectOrSession([
  { threadId: 's1', groupKind: 'session', groupId: 'session:sess-a', groupLabel: 'Session A', lastActiveAt: '2026-12-22T10:00:00Z' },
  { threadId: 'p1', groupKind: 'project', groupId: 'project:proj-1', groupLabel: 'My Project', lastActiveAt: '2026-12-22T09:00:00Z' },
  { threadId: 's2', groupKind: 'session', groupId: 'session:sess-b', groupLabel: 'Session B', lastActiveAt: '2026-12-22T11:00:00Z' },
  { threadId: 'p2', groupKind: 'project', groupId: 'project:proj-1', groupLabel: 'My Project', lastActiveAt: '2026-12-22T08:00:00Z' },
  { threadId: 'u1', groupKind: 'unassigned', groupId: 'unassigned', groupLabel: '', lastActiveAt: '2026-12-22T07:00:00Z' },
], { unnamedSession: 'Unnamed', unassignedSession: 'Unbound' })
assert.deepEqual(grouped.map(g => [g.kind, g.label, g.items.length]), [
  ['project', 'My Project', 2],
  ['session', 'Session B', 1],
  ['session', 'Session A', 1],
  ['unassigned', 'Unbound', 1],
])

// 3-level hierarchy grouping: Agent (required) -> Project (optional/empty if none) -> Session (required)
const tree = api.buildThreeLevelGroups([
  {
    threadId: 't1',
    agentGroupId: 'agent:default',
    agentGroupLabel: 'Hermes',
    projectGroupId: 'project:p1',
    projectGroupLabel: 'Alpha',
    hermesProjectPath: 'D:/work/alpha',
    sessionGroupId: 'session:s1',
    sessionGroupLabel: 'Alpha Chat',
    lastActiveAt: '2026-12-22T10:00:00Z',
  },
  {
    threadId: 't2',
    agentGroupId: 'agent:default',
    agentGroupLabel: 'Hermes',
    projectGroupId: '',
    projectGroupLabel: '',
    hermesProjectPath: '',
    sessionGroupId: 'session:s2',
    sessionGroupLabel: 'Solo Chat',
    lastActiveAt: '2026-12-22T11:00:00Z',
  },
  {
    threadId: 't3',
    agentGroupId: 'agent:karman',
    agentGroupLabel: 'karman',
    projectGroupId: '',
    projectGroupLabel: '',
    hermesProjectPath: '',
    sessionGroupId: 'session:s3',
    sessionGroupLabel: 'Remote Chat',
    lastActiveAt: '2026-12-22T09:00:00Z',
  },
], { agentFallback: 'Hermes', unnamedSession: 'Unnamed', unassignedSession: 'Unbound' })
assert.equal(tree.length, 2, '2 top-level agents')
assert.equal(tree[0].label, 'Hermes')
assert.equal(tree[0].projects.length, 2, 'Hermes has 1 project bucket + 1 no-project bucket')
assert.equal(tree[0].projects[0].hasProject, true)
assert.equal(tree[0].projects[0].label, 'Alpha')
assert.equal(tree[0].projects[0].path, 'D:/work/alpha')
assert.equal(tree[0].projects[1].hasProject, false)
assert.equal(tree[0].projects[1].label, '', 'no-project bucket has empty level-2 title')
assert.equal(tree[0].projects[1].sessions[0].label, 'Solo Chat')
assert.equal(tree[1].label, 'karman')

// sub-agent detail runtime permission selector, direct-submit distill, removed apply button, unified tabs
assert.ok(src.includes('cfgRuntimeMode'), 'ThreadDetail includes runtimeMode selector state')
assert.ok(src.includes('runtimeMode: cfgRuntimeMode || undefined'), 'saveCfg sends runtimeMode')
assert.ok(src.includes('submitToComposer(prompt)'), 'distill submits directly to main chat')
assert.equal(src.includes("t('detail.apply_proposals')"), false, 'Apply proposals button removed')
assert.ok(src.includes("t('panel.tab_agent_n', counts.agent)"), 'composer panel has Agent tab')
assert.equal(src.includes("id: 'archived'"), false, 'console archived tab removed')
assert.ok(src.includes("t('toolbar.sync_refresh')"), 'consolidated refresh & sync button present')
assert.ok(src.includes("t('models.refresh')") && src.includes("t('cli.scan')"), 'launch/config form exposes Refresh models and Scan CLIs')
assert.ok(src.includes('includeThreads: true'), 'console footer toolbar refreshes threads & models together')
assert.ok(src.includes('toggleCollapse(ag.key)'), 'console agent groups are collapsible')
assert.ok(src.includes('toggleCollapse(pr.key)'), 'project groups are collapsible')
assert.ok(src.includes('toggleCollapse(sess.key)'), 'session groups are collapsible')
assert.ok(src.includes("api('/thread/delete'"), 'deleteThread calls /thread/delete endpoint')
assert.ok(src.includes("t('panel.delete')"), 'composer panel replaces Archive with Delete')
assert.ok(src.includes('t3l-page-row-del'), 'console subagent card has delete button')

// no raw DOM/banned constructs in desktop plugin
for (const banned of ['dangerouslySetInnerHTML', 'react-dom', 'window.hermesDesktop', 'new Function(', 'eval(']) {
  assert.equal(src.includes(banned), false, `banned construct: ${banned}`)
}
console.log('frontend pure-logic tests PASS')
