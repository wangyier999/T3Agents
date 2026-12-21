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
  EN_MESSAGES, ZH_MESSAGES, translateForLocale, localeResourceKey, isElevatedMode, isLoopbackUrl,
  normalizePath, isSameProjectPath, isSubagentChildThread, isThreadBound, classifyThreadView,
  mergeActivityEntries, diffModelSignature, reconcileSelection, buildDistillPrompt,
  buildApplyProposalPrompt, buildOrchestrationRewrite, pickDefaultModelId, timeAgo, statusLabel
}`)
const api = factory()

// i18n key parity and behavior
const enKeys = Object.keys(api.EN_MESSAGES).sort()
const zhKeys = Object.keys(api.ZH_MESSAGES).sort()
assert.deepEqual(zhKeys, enKeys, 'EN and ZH message keys must match')
assert.equal(api.translateForLocale('en', 'panel.tab_current'), 'Current')
assert.equal(api.translateForLocale('zh', 'panel.tab_current'), '当前')
assert.equal(api.translateForLocale('zh-CN', 'panel.tab_current'), '当前')
assert.equal(api.translateForLocale('zh-Hans', 'panel.tab_current'), '当前')
assert.equal(api.translateForLocale('fr', 'panel.tab_current'), 'Current')
assert.equal(api.translateForLocale('ja', 'missing.key'), 'missing.key')
assert.equal(api.translateForLocale('zh-CN', 'panel.tab_current_n', 3), '当前 (3)')
assert.equal(api.translateForLocale('en', 'panel.tab_current_n', 3), 'Current (3)')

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
assert.equal(rec.needsConfirm, true)

// no raw DOM/banned constructs in desktop plugin
for (const banned of ['dangerouslySetInnerHTML', 'react-dom', 'window.hermesDesktop', 'new Function(', 'eval(']) {
  assert.equal(src.includes(banned), false, `banned construct: ${banned}`)
}
console.log('frontend pure-logic tests PASS')
