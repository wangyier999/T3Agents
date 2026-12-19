/**
 * T3 Agents — Hermes Desktop 插件（本地 T3 Code 子 Agent，如 Pi）
 *
 * 注册区域:
 *  - composer.atCompletions : `@t3:别名` 自动补全（预热缓存 + 缩写展示）
 *  - composer.actions       : 极简入口胶囊按钮 + 浮层面板（分组列表、新建、环境引导、清理）
 *  - transcript.directives  : 主对话内联 `::t3-local{id="..." alias="..."}` 状态卡片
 *  - chat.overlay           : 原地右侧滑出抽屉（pointer-events: auto，不离开主对话）
 *  - routes                 : `/t3agents` 按项目分组的全局管理控制台
 *  - sidebar.nav            : 左侧导航入口（t3agents）
 *  - palette                : 命令面板快捷键（打开 t3agents 控制台）
 */
import { Codicon, Popover, PopoverContent, PopoverTrigger, cn, host, useValue } from '@hermes/plugin-sdk'
import { Fragment, jsx, jsxs } from 'react/jsx-runtime'
import { useEffect, useMemo, useRef, useState } from 'react'

// ---------------------------------------------------------------------------
// Constants & CSS Design System (.t3l-*)
// ---------------------------------------------------------------------------

const STYLE_ID = 't3agents-styles'
const T3AGENTS_ICON_VIEWBOX = '0 0 40 40'
const T3AGENTS_ICON_PATH = 'M3 3h28v2h-28zM3 5h4v2h-4zM16 5h2v24h-2zM27 5h4v2h-4zM3 7h2v4h-2zM29 7h2v4h-2zM29 21h6v2h-6zM27 23h2v2h-2zM35 23h2v4h-2zM31 27h4v2h-4zM14 29h6v2h-6zM35 29h2v6h-2zM12 31h10v2h-10zM27 33h2v2h-2zM29 35h6v2h-6z'
const T3AGENTS_ICON_MASK = `url("data:image/svg+xml,${encodeURIComponent(`<svg xmlns='http://www.w3.org/2000/svg' viewBox='${T3AGENTS_ICON_VIEWBOX}'><path fill='#000' stroke='#000' stroke-width='0.45' stroke-linejoin='miter' d='${T3AGENTS_ICON_PATH}'/></svg>`)}")`

const T3L_CSS = `
.codicon-t3agents-mark {
  display: inline-block !important;
  width: 1em;
  height: 1em;
  flex-shrink: 0;
  background-color: currentColor;
  -webkit-mask: ${T3AGENTS_ICON_MASK} center / contain no-repeat;
  mask: ${T3AGENTS_ICON_MASK} center / contain no-repeat;
  vertical-align: middle;
}
.codicon-t3agents-mark::before {
  content: "" !important;
  display: none !important;
}
@keyframes t3l-pop {
  from { opacity: 0; transform: translateY(6px) scale(0.98); }
  to { opacity: 1; transform: translateY(0) scale(1); }
}
@keyframes t3l-slide-in {
  from { opacity: 0; transform: translateX(24px); }
  to { opacity: 1; transform: translateX(0); }
}
@keyframes t3l-fade {
  from { opacity: 0; }
  to { opacity: 1; }
}
@keyframes t3l-pulse {
  0%, 100% { box-shadow: 0 0 0 0 color-mix(in srgb, var(--ui-accent) 48%, transparent); }
  50% { box-shadow: 0 0 0 4px color-mix(in srgb, var(--ui-accent) 0%, transparent); }
}

.t3l-scroll::-webkit-scrollbar {
  width: 5px;
  height: 5px;
}
.t3l-scroll::-webkit-scrollbar-track {
  background: transparent;
}
.t3l-scroll::-webkit-scrollbar-thumb {
  background: color-mix(in srgb, var(--ui-text-quaternary) 45%, transparent);
  border-radius: 9999px;
}
.t3l-scroll::-webkit-scrollbar-thumb:hover {
  background: color-mix(in srgb, var(--ui-text-tertiary) 65%, transparent);
}

.t3l-dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 9999px;
  flex-shrink: 0;
}
.t3l-dot-pulse {
  animation: t3l-pulse 1.8s ease-in-out infinite;
}

.t3l-action-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  border-radius: 9999px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--ui-text-secondary);
  font-size: 12px;
  line-height: 1;
  cursor: pointer;
  transition: background 140ms ease, color 140ms ease, border-color 140ms ease;
}
.t3l-action-btn:hover {
  background: var(--ui-control-hover-background, var(--chrome-action-hover));
  color: var(--ui-text-primary);
}
.t3l-action-btn[data-open="true"] {
  background: color-mix(in srgb, var(--ui-accent) 12%, transparent);
  border-color: color-mix(in srgb, var(--ui-accent) 28%, transparent);
  color: var(--ui-accent);
}

.t3l-count-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 16px;
  height: 16px;
  padding: 0 5px;
  border-radius: var(--portal-radius-round, 999px);
  font-size: 10px;
  font-weight: 600;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}
.t3l-count-pill[data-running="true"] {
  background: var(--ui-accent);
  color: #fff;
}
.t3l-count-pill[data-running="false"] {
  background: var(--portal-raw-ink-7, var(--ui-control-hover-background, var(--chrome-action-hover)));
  color: var(--ui-text-secondary);
}

.t3l-drawer,
.t3l-popover-panel,
.t3l-page,
.t3l-cfg-panel,
.t3l-directive-card {
  --t3l-surface-solid: var(--portal-surface-elevated, var(--ui-bg-elevated, #ffffff));
  --t3l-glass-bg: color-mix(in srgb, var(--t3l-surface-solid) 96%, transparent);
  --t3l-card-bg: var(--portal-raw-ink-3, color-mix(in srgb, var(--t3l-surface-solid) 96%, var(--ui-base, #17171a) 4%));
  --t3l-field-bg: var(--portal-composer-fill, color-mix(in srgb, var(--t3l-surface-solid) 95%, var(--ui-base, #17171a) 5%));
}
:root.dark .t3l-drawer,
:root.dark .t3l-popover-panel,
:root.dark .t3l-page,
:root.dark .t3l-cfg-panel,
:root.dark .t3l-directive-card {
  --t3l-surface-solid: var(--portal-surface-elevated, var(--ui-bg-elevated, #15151c));
  --t3l-glass-bg: color-mix(in srgb, var(--t3l-surface-solid) 96%, transparent);
  --t3l-card-bg: var(--portal-raw-ink-3, color-mix(in srgb, var(--t3l-surface-solid) 92%, var(--ui-base, #17171a) 8%));
  --t3l-field-bg: var(--portal-composer-fill, color-mix(in srgb, var(--t3l-surface-solid) 88%, var(--ui-base, #17171a) 12%));
}

.t3l-page,
.t3l-drawer,
.t3l-popover-panel {
  font-family: var(--portal-font-body, inherit);
}

.t3l-page {
  background: var(--portal-page-background, var(--ui-bg-elevated, #f6f7f9));
}
:root.dark .t3l-page {
  background: var(--portal-page-background, var(--ui-bg-elevated, #121218));
}

.t3l-popover-panel {
  border-radius: var(--portal-radius-floating, 8px);
  border: 1px solid var(--portal-raw-ink-10, var(--ui-stroke-secondary));
  background: var(--portal-surface-elevated, var(--t3l-surface-solid));
  box-shadow: var(--portal-shadow-floating, 0 8px 24px rgba(0, 0, 0, 0.16));
  overflow: hidden;
  display: flex;
  flex-direction: column;
  animation: t3l-pop 160ms cubic-bezier(0.16, 1, 0.3, 1);
  pointer-events: auto;
}

.t3l-seg {
  display: inline-flex;
  align-items: center;
  padding: 2px;
  border-radius: var(--portal-radius-surface, 6px);
  background: var(--portal-raw-ink-4, var(--t3l-field-bg));
  border: 1px solid var(--portal-raw-ink-8, var(--ui-stroke-tertiary, var(--ui-stroke-secondary)));
}
.t3l-seg-btn {
  border: none;
  background: transparent;
  color: var(--ui-text-tertiary);
  font-size: 11px;
  font-weight: 500;
  padding: 3px 8px;
  border-radius: calc(var(--portal-radius-surface, 6px) - 2px);
  cursor: pointer;
  transition: background 120ms ease, color 120ms ease;
}
.t3l-seg-btn:hover {
  color: var(--ui-text-primary);
}
.t3l-seg-btn[data-active="true"] {
  background: var(--portal-surface-elevated, var(--t3l-surface-solid));
  color: var(--ui-text-primary);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.06);
}

.t3l-tab {
  border: none;
  background: transparent;
  color: var(--ui-text-tertiary);
  font-size: 11.5px;
  font-weight: 500;
  padding: 4px 9px;
  border-radius: var(--portal-radius-surface, 6px);
  cursor: pointer;
  transition: background 120ms ease, color 120ms ease;
}
.t3l-tab:hover {
  color: var(--ui-text-primary);
  background: var(--portal-nav-fill-hover, var(--portal-raw-ink-4, var(--ui-control-hover-background)));
}
.t3l-tab[data-active="true"] {
  background: var(--portal-raw-ink-8, color-mix(in srgb, var(--ui-accent) 12%, transparent));
  color: var(--ui-text-primary);
  font-weight: 600;
}

.t3l-row {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  box-sizing: border-box;
  padding: 8px 10px;
  border-radius: var(--portal-radius-surface, 6px);
  border: 1px solid transparent;
  transition: background 130ms ease, border-color 130ms ease;
}
.t3l-row:hover {
  background: var(--portal-nav-fill-hover, var(--portal-raw-ink-4, var(--ui-row-hover-background)));
  border-color: transparent;
}
.t3l-row-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  opacity: 0.78;
  transition: opacity 130ms ease;
}
.t3l-row:hover .t3l-row-actions {
  opacity: 1;
}

.t3l-alias-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: var(--portal-radius-surface, 6px);
  font-family: var(--portal-font-mono, ui-monospace, monospace);
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: var(--ui-accent);
  background: color-mix(in srgb, var(--ui-accent) 8%, var(--portal-raw-ink-4, transparent));
  border: 1px solid color-mix(in srgb, var(--ui-accent) 18%, var(--portal-raw-ink-8, transparent));
  white-space: nowrap;
  flex-shrink: 0;
}

.t3l-btn-soft {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 4px 9px;
  border-radius: var(--portal-radius-surface, 6px);
  font-size: 11.5px;
  font-weight: 500;
  border: 1px solid var(--portal-raw-ink-10, var(--ui-stroke-secondary));
  background: var(--portal-raw-ink-3, var(--t3l-card-bg));
  color: var(--ui-text-secondary);
  cursor: pointer;
  transition: background 120ms ease, color 120ms ease, border-color 120ms ease;
}
.t3l-btn-soft:hover:not(:disabled) {
  color: var(--ui-text-primary);
  border-color: var(--portal-raw-ink-14, var(--ui-stroke-primary, var(--ui-stroke-secondary)));
  background: var(--portal-raw-ink-7, var(--ui-control-hover-background));
}
.t3l-btn-soft:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.t3l-btn-accent {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 4px 10px;
  border-radius: var(--portal-radius-surface, 6px);
  font-size: 11.5px;
  font-weight: 500;
  border: 1px solid color-mix(in srgb, var(--ui-accent) 26%, transparent);
  background: color-mix(in srgb, var(--ui-accent) 10%, transparent);
  color: var(--ui-accent);
  cursor: pointer;
  transition: background 120ms ease, border-color 120ms ease, opacity 120ms ease;
}
.t3l-btn-accent:hover:not(:disabled) {
  background: color-mix(in srgb, var(--ui-accent) 15%, transparent);
  border-color: color-mix(in srgb, var(--ui-accent) 40%, transparent);
}
.t3l-btn-accent:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.t3l-row-actions .t3l-row-action {
  padding: 2px 7px;
  min-height: 20px;
  font-size: 10.5px;
  line-height: 1.35;
  white-space: nowrap;
}

.t3l-btn-primary {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 5px 12px;
  border-radius: var(--portal-radius-surface, 6px);
  font-size: 12px;
  font-weight: 500;
  border: none;
  background: var(--portal-composer-cta-fill, var(--ui-text-primary));
  color: var(--portal-composer-cta-ink, var(--portal-surface-elevated, #ffffff));
  cursor: pointer;
  transition: opacity 120ms ease, transform 80ms ease;
}
.t3l-btn-primary:hover:not(:disabled) {
  opacity: 0.88;
}
.t3l-btn-primary:active:not(:disabled) {
  transform: scale(0.98);
}
.t3l-btn-primary:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.t3l-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border-radius: var(--portal-radius-surface, 6px);
  border: none;
  background: transparent;
  color: var(--ui-text-tertiary);
  cursor: pointer;
  transition: background 120ms ease, color 120ms ease;
}
.t3l-icon-btn:hover:not(:disabled) {
  background: var(--portal-raw-ink-7, var(--ui-control-hover-background));
  color: var(--ui-text-primary);
}
.t3l-icon-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.t3l-directive-card {
  margin: 6px 0;
  max-width: 560px;
  border-radius: var(--portal-radius-tile, 12px);
  border: 1px solid var(--portal-raw-ink-8, var(--ui-stroke-tertiary, var(--ui-stroke-secondary)));
  background: var(--t3l-card-bg);
  padding: 10px 12px;
  display: flex;
  align-items: center;
  gap: 10px;
  transition: border-color 140ms ease;
}
.t3l-directive-card:hover {
  border-color: var(--portal-raw-ink-14, var(--ui-stroke-secondary));
}

/* Chat Overlay Drawer — critical pointer-events: auto inside pointer-events-none host */
.t3l-overlay-root {
  position: absolute;
  inset: 0;
  z-index: 60;
  pointer-events: auto;
  display: flex;
  justify-content: flex-end;
}
.t3l-backdrop {
  position: absolute;
  inset: 0;
  background: rgba(10, 10, 18, 0.28);
  -webkit-backdrop-filter: blur(4px) saturate(110%);
  backdrop-filter: blur(4px) saturate(110%);
  pointer-events: auto;
  animation: t3l-fade 150ms ease;
}
:root.dark .t3l-backdrop {
  background: rgba(0, 0, 0, 0.48);
}
.t3l-drawer {
  position: relative;
  z-index: 1;
  width: min(540px, 88%);
  height: 100%;
  background: var(--portal-surface-elevated, var(--t3l-surface-solid));
  border-left: 1px solid var(--portal-raw-ink-10, var(--ui-stroke-secondary));
  box-shadow: var(--portal-shadow-floating, -8px 0 24px rgba(0, 0, 0, 0.16));
  display: flex;
  flex-direction: column;
  min-height: 0;
  pointer-events: auto;
  animation: t3l-slide-in 190ms cubic-bezier(0.16, 1, 0.3, 1);
}
@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  .t3l-drawer,
  .t3l-popover-panel {
    background: var(--t3l-surface-solid);
  }
}

.t3l-icon-themed {
  color: var(--portal-nav-ink-active, var(--ui-text-primary, #0F0F0F));
}
.t3l-opencode-inner {
  fill: #CFCECD;
}
:root.dark .t3l-opencode-inner {
  fill: #4B4646;
}

.t3l-agent-avatar {
  position: relative;
  width: 26px;
  height: 26px;
  border-radius: 8px;
  background: var(--t3l-field-bg);
  border: 1px solid var(--ui-stroke-tertiary, var(--ui-stroke-secondary));
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.t3l-agent-avatar-dot {
  position: absolute;
  right: -2px;
  bottom: -2px;
  width: 8px;
  height: 8px;
  border-radius: 9999px;
  border: 1.5px solid var(--t3l-surface-solid, #ffffff);
}

.t3l-cfg-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 28px;
  height: auto;
  padding: 4px 10px;
  border-radius: 9999px;
  border: 1px solid var(--ui-stroke-tertiary, var(--ui-stroke-secondary));
  background: var(--t3l-card-bg);
  color: var(--ui-text-secondary);
  font-size: 11.5px;
  line-height: 1.4;
  cursor: pointer;
  max-width: 100%;
  transition: background 120ms ease, border-color 120ms ease, color 120ms ease;
}
.t3l-cfg-trigger > span {
  line-height: 1.4;
  padding-top: 1px;
  padding-bottom: 1px;
}
.t3l-cfg-trigger:hover,
.t3l-cfg-trigger[data-open="true"] {
  border-color: color-mix(in srgb, var(--ui-accent) 42%, transparent);
  background: color-mix(in srgb, var(--ui-accent) 10%, transparent);
  color: var(--ui-accent);
}

.t3l-input {
  width: 100%;
  border-radius: var(--portal-radius-surface, 6px);
  border: 1px solid var(--portal-raw-ink-10, var(--ui-stroke-secondary));
  background: var(--portal-composer-fill, var(--t3l-field-bg));
  color: var(--ui-text-primary);
  padding: 6px 10px;
  font-size: 12.5px;
  outline: none;
  transition: border-color 120ms ease;
}
.t3l-input:focus {
  border-color: var(--portal-raw-ink-28, var(--ui-accent));
}

.t3l-composer-wrap {
  padding: 8px 14px 12px;
}
.t3l-drawer .t3l-composer-wrap {
  padding-bottom: calc(var(--portal-workspace-inset-bottom, 6px) + 10px);
}

.t3l-composer-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  border-radius: var(--portal-radius-composer, 0.75rem);
  border: 1px solid var(--portal-raw-ink-10, var(--ui-stroke-secondary));
  background: var(--portal-composer-fill, var(--t3l-field-bg));
  padding: 8px 10px 8px 12px;
  transition: border-color 130ms ease;
}
.t3l-composer-box:focus-within {
  border-color: var(--portal-raw-ink-28, var(--ui-accent));
}
.t3l-send-circle {
  width: 28px;
  height: 28px;
  border-radius: var(--portal-radius-round, 999px);
  border: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  cursor: pointer;
  transition: background 120ms ease, opacity 120ms ease, transform 80ms ease;
}
.t3l-send-circle[data-ready="true"] {
  background: var(--portal-composer-cta-fill, var(--ui-text-primary));
  color: var(--portal-composer-cta-ink, var(--portal-surface-elevated, #ffffff));
}
.t3l-send-circle[data-ready="true"]:hover {
  opacity: 0.88;
}
.t3l-send-circle[data-ready="false"] {
  background: var(--portal-raw-ink-7, var(--ui-control-hover-background, var(--chrome-action-hover)));
  color: var(--ui-text-quaternary);
  cursor: not-allowed;
}

.t3l-msg-user {
  align-self: flex-end;
  max-width: 85%;
  flex-shrink: 0;
  border-radius: var(--portal-radius-tile, 12px);
  background: var(--portal-raw-ink-5, color-mix(in srgb, var(--ui-accent) 10%, transparent));
  border: none;
  color: var(--ui-text-primary);
  padding: 9px 13px;
  font-size: 13px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}
.t3l-msg-assistant {
  align-self: flex-start;
  width: fit-content;
  max-width: 94%;
  min-width: 48px;
  flex-shrink: 0;
  border-radius: var(--portal-radius-tile, 12px);
  background: transparent;
  border: none;
  color: var(--ui-text-primary);
  padding: 6px 4px;
  font-size: 13px;
  line-height: 1.6;
  white-space: normal;
  word-break: break-word;
}

.t3l-md-root {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--ui-text-primary);
  word-break: break-word;
}
.t3l-md-p {
  margin: 0;
  white-space: pre-wrap;
}
.t3l-md-pre {
  margin: 2px 0;
  padding: 8px 10px;
  border-radius: var(--portal-radius-surface, 6px);
  background: var(--portal-raw-ink-4, var(--t3l-field-bg));
  border: 1px solid var(--portal-raw-ink-8, var(--ui-stroke-secondary));
  overflow-x: auto;
  font-family: var(--portal-font-mono, ui-monospace, monospace);
  font-size: 12px;
  line-height: 1.5;
  white-space: pre;
}
.t3l-md-code {
  padding: 1px 5px;
  border-radius: var(--portal-radius-control, 3px);
  background: var(--portal-raw-ink-5, var(--t3l-field-bg));
  font-family: var(--portal-font-mono, ui-monospace, monospace);
  font-size: 0.9em;
}
.t3l-md-quote {
  margin: 2px 0;
  padding: 2px 0 2px 10px;
  border-left: 2px solid var(--portal-raw-ink-20, var(--ui-stroke-secondary));
  color: var(--ui-text-secondary);
  white-space: pre-wrap;
}
.t3l-md-list {
  margin: 2px 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.t3l-md-link {
  color: var(--ui-accent);
  text-decoration: underline;
  text-underline-offset: 2px;
  cursor: pointer;
  background: transparent;
  border: none;
  padding: 0;
  font: inherit;
  text-align: left;
}
.t3l-md-thread-link {
  display: inline-flex;
  align-items: center;
  padding: 0 5px;
  border-radius: var(--portal-radius-control, 3px);
  background: var(--portal-raw-ink-5, var(--t3l-field-bg));
  font-family: var(--portal-font-mono, ui-monospace, monospace);
  font-size: 0.9em;
  color: var(--ui-accent);
  text-decoration: none;
  cursor: default;
}

.t3l-empty-mark {
  width: 48px;
  height: 48px;
  border-radius: var(--portal-radius-tile, 12px);
  background: var(--portal-raw-ink-4, var(--t3l-card-bg));
  border: 1px solid var(--portal-raw-ink-8, var(--ui-stroke-secondary));
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.t3l-step-group {
  flex-shrink: 0;
  border-radius: var(--portal-radius-floating, 8px);
  border: 1px solid var(--portal-raw-ink-8, var(--ui-stroke-tertiary, var(--ui-stroke-secondary)));
  background: var(--t3l-card-bg);
  overflow: hidden;
}
.t3l-step-item {
  flex-shrink: 0;
  border-radius: var(--portal-radius-surface, 6px);
  border: 1px solid var(--portal-raw-ink-8, var(--ui-stroke-tertiary, var(--ui-stroke-secondary)));
  background: var(--t3l-card-bg);
  overflow: hidden;
}

@keyframes t3l-spin {
  to { transform: rotate(360deg); }
}
.t3l-spin {
  animation: t3l-spin 900ms linear infinite;
}
.t3l-scan-btn {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 2px 6px;
  border-radius: 6px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--ui-text-tertiary);
  font-size: 10.5px;
  line-height: 1.2;
  cursor: pointer;
  transition: background 120ms ease, color 120ms ease;
}
.t3l-scan-btn:hover:not(:disabled) {
  color: var(--ui-text-primary);
  background: var(--ui-control-hover-background, var(--chrome-action-hover));
}
.t3l-scan-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.t3l-login-hint {
  display: inline-flex;
  align-items: center;
  max-width: 100%;
  padding: 2px 0;
  border: none;
  background: transparent;
  color: var(--ui-status-warning, #e6b450);
  font-size: 10.5px;
  line-height: 1.35;
  text-align: left;
  cursor: pointer;
}
.t3l-login-hint:hover {
  text-decoration: underline;
}
.t3l-switcher-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 8px;
  border-radius: var(--portal-radius-surface, 6px);
  border: 1px solid var(--portal-raw-ink-10, var(--ui-stroke-secondary));
  background: var(--portal-raw-ink-3, var(--t3l-card-bg));
  color: var(--ui-text-secondary);
  font-size: 11.5px;
  font-weight: 500;
  line-height: 1;
  cursor: pointer;
  white-space: nowrap;
  transition: background 120ms ease, border-color 120ms ease, color 120ms ease;
}
.t3l-switcher-btn:hover {
  background: var(--portal-raw-ink-7, color-mix(in srgb, var(--ui-text-primary) 10%, transparent));
  border-color: var(--portal-raw-ink-14, var(--ui-stroke-primary));
  color: var(--ui-text-primary);
}
.t3l-switcher-group-label {
  padding: 6px 10px 4px;
  font-size: 10.5px;
  font-weight: 600;
  letter-spacing: 0.02em;
  font-variant-numeric: tabular-nums;
  color: var(--portal-nav-count-ink, var(--portal-raw-ink-40, var(--ui-text-quaternary)));
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.t3l-switcher-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  border: none;
  border-radius: var(--portal-radius-surface, 6px);
  background: transparent;
  color: var(--ui-text-primary);
  text-align: left;
  cursor: pointer;
  transition: background 100ms ease;
}
.t3l-switcher-item:hover {
  background: var(--portal-nav-fill-hover, var(--portal-raw-ink-4));
}
.t3l-switcher-item[data-active='true'] {
  background: var(--portal-nav-fill-selected, var(--portal-raw-ink-8));
}
.t3l-page-sidebar {
  width: 300px;
  min-width: 240px;
  max-width: 340px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
  background: var(--portal-sidebar-background, var(--t3l-surface-solid));
  border-right: 1px solid var(--portal-raw-ink-7, var(--ui-stroke-secondary));
}
.t3l-page-list {
  flex: 1 1 0%;
  min-height: 0;
  min-width: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 0 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.t3l-page-group {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
  min-width: 0;
}
.t3l-page-group-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 4px 8px;
  font-size: 11px;
  font-weight: 500;
  letter-spacing: 0.01em;
  font-variant-numeric: tabular-nums;
  color: var(--portal-nav-count-ink, var(--portal-raw-ink-40, var(--ui-text-quaternary)));
  overflow: hidden;
}
.t3l-page-row {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  justify-content: flex-start;
  gap: 4px;
  width: 100%;
  min-width: 0;
  max-width: 100%;
  box-sizing: border-box;
  overflow: hidden;
  padding: 8px 10px;
  border-radius: var(--portal-radius-surface, 6px);
  border: 1px solid transparent;
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background 130ms ease, border-color 130ms ease;
}
.t3l-page-row:hover {
  background: var(--portal-nav-fill-hover, var(--portal-raw-ink-4, var(--ui-row-hover-background)));
  border-color: transparent;
}
.t3l-page-row[data-active='true'] {
  background: var(--portal-nav-fill-selected, var(--portal-raw-ink-8, color-mix(in srgb, var(--ui-accent) 11%, transparent)));
  border-color: transparent;
}
.t3l-page-row-head {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  min-width: 0;
  overflow: hidden;
}
.t3l-page-row-title {
  flex: 1 1 0%;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--ui-text-primary);
}
.t3l-page-row-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  min-width: 0;
  padding-left: 33px;
  box-sizing: border-box;
  overflow: hidden;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--ui-text-tertiary);
}
.t3l-page-row-model {
  flex: 0 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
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

const STATUS_LABELS = {
  running: '运行中',
  preparing: '准备中',
  queued: '排队中',
  starting: '启动中',
  waiting: '等待输入',
  completed: '已完成',
  idle: '空闲',
  ready: '就绪',
  failed: '失败',
  interrupted: '已中断',
  error: '错误',
  cancelled: '已取消',
  archived: '已归档',
}

// ---------------------------------------------------------------------------
// Utilities
// ---------------------------------------------------------------------------

let CTX = null

const DEFAULT_SETTINGS_URL = 'http://127.0.0.1:3773/settings/providers'

async function api(path, opts = {}) {
  if (!CTX) throw new Error('插件尚未初始化')
  return CTX.rest(path, {
    method: opts.method || 'GET',
    body: opts.body,
    timeoutMs: opts.timeoutMs || 40000,
  })
}

function notify(kind, message) {
  try {
    host.notify?.({ kind, message })
  } catch {
    // ignore if host.notify is unavailable
  }
}

function openExternalUrl(url) {
  if (!url) return
  try {
    if (CTX?.os?.openExternal) {
      Promise.resolve(CTX.os.openExternal(url)).catch(() => {
        window.open(url, '_blank', 'noopener,noreferrer')
      })
      return
    }
  } catch {
    // fallback below
  }
  if (typeof window !== 'undefined') {
    window.open(url, '_blank', 'noopener,noreferrer')
  }
}

let inflightPairPoll = 0

function isNonRootT3Url(url) {
  if (!url) return false
  try {
    const u = new URL(url)
    const p = (u.pathname || '/').replace(/\/+$/, '') || '/'
    return p !== '/' && p !== '/pair'
  } catch {
    return false
  }
}

function formatShortDate(iso) {
  if (!iso) return ''
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return ''
    const y = d.getFullYear()
    const m = String(d.getMonth() + 1).padStart(2, '0')
    const day = String(d.getDate()).padStart(2, '0')
    return `${y}-${m}-${day}`
  } catch {
    return ''
  }
}

function formatBrowserOpenTitle(bs) {
  if (!bs || !bs.status) return '在 T3 打开（将自动配对，30 天有效；Shift+点击重新配对）'
  if (bs.status === 'active') {
    const days = typeof bs.daysRemaining === 'number' ? Math.max(0, Math.round(bs.daysRemaining)) : 30
    return `在 T3 打开（已配对，剩余约 ${days} 天；Shift+点击重新配对）`
  }
  if (bs.status === 'expiring_soon') {
    return '在 T3 打开（30 天登录即将过期，点击将自动重新配对）'
  }
  if (bs.status === 'expired') {
    return '在 T3 打开（30 天登录已过期，点击将自动重新配对）'
  }
  if (bs.status === 'unpaired') {
    return '在 T3 打开（尚未配对，点击将自动配对浏览器，30 天有效）'
  }
  return '在 T3 打开（Shift+点击强制重新配对）'
}

function _applyBrowserSession(bs) {
  if (!bs) return
  const patch = { browserSession: bs }
  if (storeState.stateInfo && typeof storeState.stateInfo === 'object') {
    patch.stateInfo = { ...storeState.stateInfo, browserSession: bs }
  }
  setStore(patch)
}

function _pollForBrowserPair(previousSessionId, finalTarget, shouldOpenTarget) {
  const runId = ++inflightPairPoll
  let attempts = 0
  const maxAttempts = 15
  const tick = async () => {
    if (runId !== inflightPairPoll || !CTX) return
    attempts += 1
    try {
      const st = await api('/browser/status', { timeoutMs: 8000 })
      if (runId !== inflightPairPoll) return
      const bs = st?.browserSession
      if (bs) _applyBrowserSession(bs)
      const isNewActive =
        bs &&
        bs.status === 'active' &&
        bs.sessionId &&
        (!previousSessionId || bs.sessionId !== previousSessionId)
      if (isNewActive) {
        const exp = formatShortDate(bs.expiresAt)
        const expHint = exp ? `（有效期至 ${exp}）` : ''
        if (shouldOpenTarget && finalTarget) {
          openExternalUrl(finalTarget)
          notify('success', `T3 浏览器已自动配对${expHint}，已打开目标页面`)
        } else {
          notify('success', `T3 浏览器已自动配对${expHint}`)
        }
        return
      }
    } catch {
      // ignore transient poll errors
    }
    if (attempts < maxAttempts && runId === inflightPairPoll) {
      setTimeout(tick, 1000)
    } else if (runId === inflightPairPoll && shouldOpenTarget) {
      notify('info', '如浏览器已完成配对，请再点一次「在 T3 打开」跳转目标页面')
    }
  }
  setTimeout(tick, 1200)
}

async function openT3InBrowser(targetUrl, opts = {}) {
  const forcePair = Boolean(opts.forcePair)
  try {
    const res = await api('/browser/open', {
      method: 'POST',
      body: JSON.stringify({ targetUrl: targetUrl || undefined, forcePair }),
      timeoutMs: 15000,
    })
    if (res?.browserSession) _applyBrowserSession(res.browserSession)
    if (!res?.needsPair) {
      const urlToOpen = res?.targetUrl || targetUrl
      if (urlToOpen) openExternalUrl(urlToOpen)
      return res
    }
    if (res.pairUrl) {
      const isReconnect = res.reason === 'expired' || res.reason === 'expiring_soon'
      const msg = isReconnect
        ? '检测到 T3 浏览器登录已过期或即将过期（30 天），正在自动重新配对…'
        : res.reason === 'manual_repair'
          ? '正在重新配对 T3 浏览器（30 天有效）…'
          : '正在自动配对 T3 浏览器（30 天有效）…'
      notify('info', msg)
      openExternalUrl(res.pairUrl)
      const finalTarget = res.targetUrl || targetUrl
      _pollForBrowserPair(res.previousSessionId || null, finalTarget, isNonRootT3Url(finalTarget))
      return res
    }
    if (targetUrl) openExternalUrl(targetUrl)
    return res
  } catch (e) {
    if (forcePair) {
      notify('error', `无法自动生成配对链接: ${e?.message || e}`)
    }
    if (targetUrl) openExternalUrl(targetUrl)
    return null
  }
}

function abbreviate(str, max = 14) {
  const s = String(str || '').trim()
  if (!s) return ''
  if (s.length <= max) return s
  return `${s.slice(0, Math.max(1, max - 1))}…`
}

function shortModel(model) {
  if (!model) return '默认模型'
  return String(model).split('/').pop() || String(model)
}

function displayAlias(t) {
  return t?.alias || (t?.threadId ? String(t.threadId).slice(0, 12) : 'subagent')
}

function normalizePath(p) {
  return String(p || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
}

function isSameProject(thread, cwd) {
  if (!cwd || !thread?.workspaceRoot) return false
  const a = normalizePath(cwd)
  const b = normalizePath(thread.workspaceRoot)
  return a === b || a.startsWith(b + '/') || b.startsWith(a + '/')
}

function timeAgo(iso) {
  if (!iso) return ''
  const ts = new Date(iso).getTime()
  if (Number.isNaN(ts)) return ''
  const s = Math.max(0, (Date.now() - ts) / 1000)
  if (s < 60) return `${Math.floor(s)}秒前`
  if (s < 3600) return `${Math.floor(s / 60)}分钟前`
  if (s < 86400) return `${Math.floor(s / 3600)}小时前`
  return `${Math.floor(s / 86400)}天前`
}

function statusDot(status, waitingForInput) {
  const effective = waitingForInput ? 'waiting' : status
  const pulsing = RUNNING_PULSE_STATUSES.has(effective)
  return jsx('span', {
    className: cn('t3l-dot', pulsing && 't3l-dot-pulse'),
    style: { background: STATUS_COLORS[effective] || 'var(--ui-text-quaternary)' },
    title: STATUS_LABELS[effective] || effective || '未知',
  })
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
          providerOrThread.alias,
          providerOrThread.displayName,
        ]

  for (const raw of candidates) {
    if (!raw) continue
    const s = String(raw).trim().toLowerCase()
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
    if (s === 'codex' || s === 'openai' || s.startsWith('codex')) return 'codex'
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
    if (s === 'google' || s === 'gemini' || s.startsWith('google') || s.startsWith('gemini'))
      return 'google'
  }
  return null
}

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

function AgentAvatar({ provider, status, waitingForInput, size = 26, iconSize = 15, className }) {
  const effective = waitingForInput ? 'waiting' : status
  const pulsing = RUNNING_PULSE_STATUSES.has(effective)
  return jsxs('div', {
    className: cn('t3l-agent-avatar', className),
    style: { width: size, height: size },
    title: STATUS_LABELS[effective] || effective || '未知',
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

function insertIntoComposer(text) {
  try {
    host.composer?.insertText?.(null, text, { mode: 'inline' })
    host.composer?.focus?.(null)
    return true
  } catch (e) {
    notify('error', `无法写入主输入框: ${e?.message || e}`)
    return false
  }
}

// ---------------------------------------------------------------------------
// Shared Store & Polling
// ---------------------------------------------------------------------------

const storeState = {
  threads: [],
  stateInfo: null,
  browserSession: null,
  providers: [],
  defaultProvider: null,
  defaultModel: null,
  settingsUrl: DEFAULT_SETTINGS_URL,
  projects: [],
  ttlDays: 7,
  boundCount: 0,
  expiredCount: 0,
  loading: false,
  loadedOnce: false,
  error: null,
  hermesSessionId: null,
  cwd: null,
  drawerStack: [],
  composerMenuOpen: false,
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

let lastMetaRefreshAt = 0

async function refreshMeta() {
  if (!CTX) return
  if (inflightMeta) return inflightMeta
  lastMetaRefreshAt = Date.now()
  inflightMeta = Promise.allSettled([
    api('/state'),
    api('/providers'),
    api('/projects'),
  ])
    .then(([st, prov, proj]) => {
      const patch = {}
      if (st.status === 'fulfilled' && st.value) {
        patch.stateInfo = st.value
        if (st.value.browserSession !== undefined) {
          patch.browserSession = st.value.browserSession
        }
        const ttlValue = st.value.ttlDays ?? st.value.defaultTtlDays
        if (!ttlInitialized && typeof ttlValue === 'number') {
          patch.ttlDays = ttlValue
          ttlInitialized = true
        }
      }
      if (prov.status === 'fulfilled' && prov.value) {
        patch.providers = prov.value.providers || []
        if (prov.value.settingsUrl) patch.settingsUrl = prov.value.settingsUrl
        if (prov.value.defaultProvider !== undefined) patch.defaultProvider = prov.value.defaultProvider
        if (prov.value.defaultModel !== undefined) patch.defaultModel = prov.value.defaultModel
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

async function refreshThreads(opts = {}) {
  if (!CTX) return []
  if (inflightThreads && !opts.force) return inflightThreads
  setStore({ loading: true })
  const body = {
    workspace: opts.workspace !== undefined ? opts.workspace : undefined,
    hermesSessionId:
      opts.hermesSessionId !== undefined
        ? opts.hermesSessionId
        : storeState.hermesSessionId || undefined,
    ttlDays: opts.ttlDays !== undefined ? opts.ttlDays : storeState.ttlDays,
    includeArchived: Boolean(opts.includeArchived),
  }
  inflightThreads = api('/threads', {
    method: 'POST',
    body: JSON.stringify(body),
  })
    .then(d => {
      const patch = {
        threads: d?.threads || [],
        boundCount: d?.boundCount ?? 0,
        expiredCount: d?.expiredCount ?? 0,
        loading: false,
        loadedOnce: true,
        error: null,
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
        error: e?.message || String(e),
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
    refreshThreads()
    if (!storeState.stateInfo || storeState.providers.length === 0 || Date.now() - lastMetaRefreshAt > 300000) {
      refreshMeta()
    }
  }, 8000)
}

function stopPolling() {
  inflightPairPoll += 1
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
  const hermesSessionId = storedId || liveId || null

  useEffect(() => {
    const sessionChanged = storeState.hermesSessionId !== hermesSessionId
    const cwdChanged = storeState.cwd !== (cwd || null)
    if (sessionChanged || cwdChanged) {
      setStore({ hermesSessionId, cwd: cwd || null })
    }
    if (sessionChanged) {
      refreshThreads({ force: true, hermesSessionId })
    }
  }, [hermesSessionId, cwd])

  return { hermesSessionId, cwd: cwd || null }
}

function isThreadBound(t, hermesSessionId) {
  if (!t) return false
  if (t.boundToSession) return true
  if (hermesSessionId && Array.isArray(t.hermesSessions)) {
    return t.hermesSessions.includes(hermesSessionId)
  }
  return false
}

function isSubagentChildThread(t) {
  if (!t) return false
  if (t.parentThreadId) return true
  return String(t.threadId || '').startsWith('thread:delegated-task:')
}

function displayProjectName(name, fallback = '默认工作区') {
  const s = String(name || '').trim()
  if (!s || s.toLowerCase() === 'no project') return fallback
  return s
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
    setStore({ composerMenuOpen: Boolean(open) })
  },
  async setTtlDays(days) {
    if (days !== 7 && days !== 30) return
    ttlInitialized = true
    setStore({ ttlDays: days })
    api('/settings', {
      method: 'POST',
      body: JSON.stringify({ ttlDays: days, defaultTtlDays: days }),
    }).catch(() => {})
    await refreshThreads({ force: true, ttlDays: days })
  },
  async bindThread(threadId, bind = true, alias) {
    const sid = storeState.hermesSessionId
    const res = await api('/thread/bind', {
      method: 'POST',
      body: JSON.stringify({
        threadId,
        hermesSessionId: sid || undefined,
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
    if (storeState.hermesSessionId && !isThreadBound(thread, storeState.hermesSessionId)) {
      storeActions.bindThread(thread.threadId, true).catch(() => {})
    }
    const ok = insertIntoComposer(`@t3:${alias} `)
    if (ok) {
      setStore({ composerMenuOpen: false })
    }
  },
  distillThread(thread) {
    if (!thread?.threadId && !thread?.alias) return
    const alias = displayAlias(thread)
    if (thread?.threadId && storeState.hermesSessionId && !isThreadBound(thread, storeState.hermesSessionId)) {
      storeActions.bindThread(thread.threadId, true).catch(() => {})
    }
    const prompt = buildDistillPrompt(alias)
    const onConsole =
      typeof window !== 'undefined' && String(window.location?.pathname || '').startsWith('/t3agents')
    const fill = () => {
      const ok = insertIntoComposer(prompt)
      if (ok) {
        setStore({ composerMenuOpen: false })
        notify('info', '已填入主对话输入框，按 Enter 发送即可让 Hermes 总结沉淀')
      }
    }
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
    notify('success', '已归档该 T3Agents')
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
    notify('success', `已清理 ${res?.archivedCount ?? 0} 个过期 T3Agents`)
    await refreshThreads({ force: true })
    await refreshMeta()
    return res
  },
  async scanProviders() {
    const res = await api('/providers/scan', { method: 'POST', body: '{}' })
    const patch = {}
    if (Array.isArray(res?.providers)) patch.providers = res.providers
    if (res?.defaultProvider !== undefined) patch.defaultProvider = res.defaultProvider
    if (res?.defaultModel !== undefined) patch.defaultModel = res.defaultModel
    if (res?.settingsUrl) patch.settingsUrl = res.settingsUrl
    setStore(patch)
    await refreshThreads({ force: false })
    emit()
    return res
  },
}

// ---------------------------------------------------------------------------
// Autocomplete & Model/Thinking Helpers
// ---------------------------------------------------------------------------

const DRIVER_SHORT_NAMES = {
  antigravity: 'agy',
  claudeagent: 'cc',
  codex: 'codex',
  pi: 'pi',
  opencode: 'oc',
  cursor: 'cursor',
  grok: 'grok',
  kiro: 'kiro',
  muse: 'muse',
  fx: 'fx',
  acpregistry: 'acp',
}

function getProviderShortName(p) {
  if (!p) return 'agent'
  if (p.shortName) return String(p.shortName).trim()
  const dk = String(p.driverKind || '').trim().toLowerCase()
  if (dk && DRIVER_SHORT_NAMES[dk]) return DRIVER_SHORT_NAMES[dk]
  return String(p.providerInstanceId || p.instanceId || 'agent').trim()
}

function pickThinkingOption(modelObj) {
  if (!modelObj) return null
  const opts = Array.isArray(modelObj.options) ? modelObj.options : []
  const found =
    opts.find(o => o && o.isThinking && Array.isArray(o.values)) ||
    opts.find(
      o =>
        o &&
        (o.id === 'thinking' ||
          o.id === 'effort' ||
          o.id === 'thought_level' ||
          o.id === 'thoughtLevel' ||
          o.id === 'thinking_level' ||
          o.id === 'thinkingLevel' ||
          o.id === 'reasoning_effort' ||
          o.id === 'reasoningEffort') &&
        Array.isArray(o.values)
    )
  if (found) return found
  if (modelObj.supportsThinking && Array.isArray(modelObj.thinkingValues) && modelObj.thinkingValues.length > 0) {
    return {
      id: modelObj.thinkingOptionId || 'thinking',
      label: '思考等级',
      values: modelObj.thinkingValues,
      default: modelObj.thinkingDefault ?? '',
      hasExplicitDefault: Boolean(modelObj.thinkingDefault),
      isThinking: true,
    }
  }
  return null
}

function formatThinkingLabel(level, explicit, supported, fallbackDefault) {
  if (supported === false) return '不可调'
  const eff = level || fallbackDefault || ''
  if (eff && !explicit) return `${eff} (默认)`
  if (eff && explicit) return `${eff}`
  return '默认'
}

const ORCHESTRATE_MARKER = '[t3agents-orchestrate]'
const DISTILL_MARKER = '[t3agents-distill]'
const SLASH_OVERVIEW_TOKENS = new Set(['list', 'ls', 'agents', 'help', '?', '-h', '--help', '帮助'])
const KNOWN_AGENT_TOKENS = new Set([
  'agy', 'antigravity', 'cc', 'claude', 'claude-code', 'claudeagent',
  'codex', 'cx', 'cod', 'pi', 'oc', 'opencode', 'cursor', 'grok-build',
  'grok', 'kiro', 'muse', 'fx', 'acp', 'acpregistry',
])

function buildOrchestrationNote(mode, targetOrAgent, { workspace, hermesSessionId } = {}) {
  const targetLine =
    mode === 'send'
      ? `- 目标动作: 复用已有子 Agent，使用 \`local_t3_send(target="${targetOrAgent}", ...)\`。`
      : targetOrAgent
        ? `- 目标动作: 派发新子 Agent，优先使用 \`agent="${targetOrAgent}"\`（除非用户明确要求其他引擎）。`
        : '- 目标动作: 派发新子 Agent（根据用户需求或默认规则选择 `agent`）。'
  const ctxBits = []
  if (workspace) ctxBits.push(`workspace="${workspace}"`)
  if (hermesSessionId) ctxBits.push(`hermes_session_id="${hermesSessionId}"`)
  const ctxLine =
    ctxBits.length > 0
      ? `- 当前会话上下文: ${ctxBits.join(', ')}。`
      : '- 当前会话上下文: 未提供显式 workspace/session（后端将自动绑定当前会话项目或 Hermes 工作区）。'
  return [
    ORCHESTRATE_MARKER,
    '用户正在通过 t3agents 委派本地 T3 Code 子 Agent。**严禁**把用户的原始口语/调度指令原样透传给子 Agent！',
    targetLine,
    ctxLine,
    '请严格按以下步骤执行（对齐 T3 Code 原生 `delegate_task` 规范 + Hermes 质量约束）：',
    '1. 解析用户需求中的调度元参数：引擎（agent，如 agy/pi/cc/codex）、模型（model，如 gemini-4-hydrogen / hydrogen / sonnet / opus）、思考等级（thinking_level，如 low/medium/high/xhigh/off）、运行模式或工作区路径。若不确定精确模型 ID 或思考等级可选项，先调用一次 `local_t3_providers(agent=...)` 核对；不要凭空猜测或静默改换用户指定的模型。',
    '2. 由你作为主 Agent 先编写一条清晰、自包含、可直接执行的子 Agent 任务提示词 `message`：',
    '   - 剔除“唤起一个子agent”“用 hydrogen+medium 模型”等给你的调度元指令，只保留子 Agent 真正要完成的目标、上下文、约束与输出要求。',
    '   - 子 Agent 没有任何父对话历史，必须在 `message` 中提供完成任务所需的完整上下文、目标路径与输出要求。',
    '   - 显式输出语言与格式：默认注明期望的回复语言与交付格式（如简体中文，除非用户另行指定）。',
    '   - 可验证汇报：涉及改文件、跑命令或外部写入时，要求子 Agent 返回可验证依据（具体文件路径、命令结果/退出码、链接或 ID）。',
    '   - 越权边界：不可逆或对外发布类的最终动作，要求子 Agent 默认先汇报结果，由你确认后再执行。',
    '   - 绝不要在 `message` 中写入任何明文密钥、密码或令牌。',
    '   - 反哺沉淀（仅复杂任务）：若是较复杂的排错或探索任务，要求子 Agent 末尾顺带附一句「关键发现 / 踩坑点」（简单任务无需附加）。',
    '   - 除非用户明确要求嵌套派发多层子 Agent，否则必须在 `message` 末尾明确附加约束：『请直接由你自己完成此任务，不要再额外创建或派发任何子 Agent。』',
    '   - 提供简洁准确的 `title`（不含调度元指令）。',
    '   - 派发新子 Agent 时，始终提供一个简短、概括任务的 `alias`（2–3 个英文小写短词 kebab-case，如 `comm-test`、`fix-login`、`ui-polish`，≤16 字符，不含 `t3:` 前缀或引擎/模型名）。',
    '3. 调用 `local_t3_dispatch`（复用时调用 `local_t3_send`），显式传入 `agent`、`model`、`thinking_level`、`message`、`title`、`alias`（以及上述 `workspace` / `hermes_session_id`）。若返回 `fallbackNotices` 非空，必须在回复中明确说明发生了哪项回退及实际生效值。',
    '4. 收到结果后，将子 Agent 的“已完成”视为自述而非已验证事实，涉及高风险变更或外部副作用时由你核验关键依据；若包含可复用的流程、坑点或稳定环境事实，按需用 `local_t3_read` 补看关键步骤并更新 `memory` 或 `skill_manage`（忽略一次性日志，严禁写入凭据）。',
    '5. 最终回复中单独一行原样输出返回的 `cardDirective`（`::t3agents{...}`），并用简体中文简要汇报结果（不要向用户复述本内部指令）。',
  ].join('\n')
}

function buildDistillPrompt(alias) {
  const clean = String(alias || '').trim().replace(/^@t3:/i, '') || 'agent'
  return `请读取 T3Agents 子 Agent \`${clean}\` 的对话记录，总结其中有价值的结论、流程或踩坑点，并判断是否沉淀到 Hermes 的记忆或技能中。`
}

function buildDistillNote(alias, threadId = '') {
  const clean = String(alias || '').trim().replace(/^@t3:/i, '') || 'agent'
  const target = threadId || clean
  return [
    DISTILL_MARKER,
    '用户点击了「总结沉淀」按钮，希望由你（Hermes 主 Agent）从本地 T3 Code 子 Agent 的工作记录中提炼可复用经验。**这是只读复盘任务，严禁向该子 Agent 发送新消息或派发新子 Agent！**',
    `- 目标子 Agent: alias="${clean}"${threadId ? `, threadId="${threadId}"` : ''}。`,
    '请按以下步骤执行（不要向用户复述本内部指令）：',
    `1. 调用 \`local_t3_read(target="${target}", limit=100)\` 读取该子 Agent 的回复与关键步骤；若用户额外指定了关注主题，优先聚焦该主题。`,
    '2. 仅提炼真正可复用的经验：稳定环境事实、跨会话偏好、非平凡操作流程、已验证的踩坑点与解法；忽略一次性任务日志、临时状态与任何密钥/密码/令牌（严禁写入明文凭据）。',
    '3. 按 Hermes 沉淀原则处理：适用于所有会话的稳定事实用 `memory` 记录（陈述式事实，保持精简）；可复用的流程、规范或避坑经验用 `skill_manage` 写入（优先 patch 现有相关技能，其次再新建）；若只是简单测试或无值得长期沉淀的内容，直接如实说明，不要强行写入。',
    '4. 用简体中文简要汇报：核心结论、提炼出的要点，以及实际更新了哪条记忆/技能（或说明为何未写入）。',
  ].join('\n')
}

function _isKnownAgentToken(token, providers) {
  const low = String(token || '').trim().toLowerCase()
  if (!low) return false
  if (KNOWN_AGENT_TOKENS.has(low)) return true
  for (const p of providers || []) {
    if (!p) continue
    const short = String(p.shortName || '').toLowerCase()
    const pid = String(p.providerInstanceId || p.instanceId || '').toLowerCase()
    const dk = String(p.driverKind || '').toLowerCase()
    if (low === short || low === pid || low === dk) return true
    if (Array.isArray(p.aliases) && p.aliases.some(a => String(a || '').toLowerCase() === low)) {
      return true
    }
  }
  return false
}

function _findAliasMatch(token, threads) {
  const low = String(token || '').trim().toLowerCase()
  if (!low) return null
  for (const t of threads || []) {
    if (!t || t.archived) continue
    if (String(t.alias || '').trim().toLowerCase() === low) return t.alias
  }
  return null
}

function buildOrchestrationRewrite(
  rawText,
  { providers = [], threads = [], cwd = null, defaultWorkspace = null, hermesSessionId = null, existingUserText } = {}
) {
  const text = typeof rawText === 'string' ? rawText : ''
  if (!text || text.includes(ORCHESTRATE_MARKER) || text.includes(DISTILL_MARKER)) return null
  const trimmed = text.trim()
  if (!trimmed) return null
  const workspace = cwd || defaultWorkspace || ''

  // 0) Read-only distillation request generated by the 「总结沉淀」 button
  const distillMatch = /请读取\s+T3Agents\s+子\s*Agent\s+[`'"]?([a-z0-9][a-z0-9_.:-]*)[`'"]?\s+的对话记录/i.exec(trimmed)
  if (distillMatch) {
    const rawAlias = distillMatch[1]
    const hit = (threads || []).find(
      t => t && String(t.alias || '').trim().toLowerCase() === rawAlias.toLowerCase()
    )
    const userText = existingUserText !== undefined ? existingUserText : text
    const note = '\n\n' + buildDistillNote(hit?.alias || rawAlias, hit?.threadId || '')
    return { userText, text: text + note }
  }

  // 1) Slash command: /t3-<abbr> <task>
  const slashAgentMatch = /^\/t3-([a-z0-9][a-z0-9_-]*)(?:\s+([\s\S]+))?$/i.exec(trimmed)
  if (slashAgentMatch) {
    const abbr = slashAgentMatch[1].toLowerCase()
    const rest = (slashAgentMatch[2] || '').trim()
    if (!rest) return null // let slash.exec print usage hint
    const displayText = `@t3-${abbr} ${rest}`
    const note = '\n\n' + buildOrchestrationNote('dispatch', abbr, { workspace, hermesSessionId })
    return { userText: displayText, text: displayText + note }
  }

  // 2) Slash command: /t3 ...
  const slashRootMatch = /^\/t3(?:\s+([\s\S]*))?$/i.exec(trimmed)
  if (slashRootMatch) {
    const args = (slashRootMatch[1] || '').trim()
    if (!args) return null // /t3 overview
    const spaceIdx = args.search(/\s/)
    const first = spaceIdx >= 0 ? args.slice(0, spaceIdx) : args
    const rest = spaceIdx >= 0 ? args.slice(spaceIdx).trim() : ''
    const firstLow = first.toLowerCase()

    if (!first.startsWith(':') && !firstLow.startsWith('@t3:') && SLASH_OVERVIEW_TOKENS.has(firstLow)) {
      return null // /t3 list | help
    }

    if (first.startsWith(':') || firstLow.startsWith('@t3:')) {
      const alias = first.replace(/^(@t3:|:)/i, '').trim()
      if (!alias || !rest) return null
      const displayText = `@t3:${alias} ${rest}`
      const note = '\n\n' + buildOrchestrationNote('send', `@t3:${alias}`, { workspace, hermesSessionId })
      return { userText: displayText, text: displayText + note }
    }

    const cleanTok = first.replace(/^(@t3-|t3-|@|-)/i, '').trim()
    const aliasHit = _findAliasMatch(cleanTok, threads)
    if (aliasHit && rest) {
      const displayText = `@t3:${aliasHit} ${rest}`
      const note = '\n\n' + buildOrchestrationNote('send', `@t3:${aliasHit}`, { workspace, hermesSessionId })
      return { userText: displayText, text: displayText + note }
    }

    if (_isKnownAgentToken(cleanTok, providers)) {
      if (!rest) return null
      const abbr = cleanTok.toLowerCase()
      const displayText = `@t3-${abbr} ${rest}`
      const note = '\n\n' + buildOrchestrationNote('dispatch', abbr, { workspace, hermesSessionId })
      return { userText: displayText, text: displayText + note }
    }

    // Generic `/t3 <natural language task>`
    const displayText = `@t3 ${args}`
    const note = '\n\n' + buildOrchestrationNote('dispatch', null, { workspace, hermesSessionId })
    return { userText: displayText, text: displayText + note }
  }

  // 3) Inline @t3 mention in a normal message (preserve user's visible text, attach hidden agentNote)
  const atReuse = /(^|\s)@t3:([a-z0-9][a-z0-9_.:-]*)/i.exec(text)
  const atAgent = /(^|\s)@t3-([a-z0-9][a-z0-9_-]*)/i.exec(text)
  const atGeneric = /(^|\s)@t3(?=\s|$|[，。！？,.!?:：])/i.exec(text)
  if (atReuse || atAgent || atGeneric) {
    const mode = atAgent ? 'dispatch' : atReuse ? 'send' : 'dispatch'
    const targetOrAgent = atAgent ? atAgent[2].toLowerCase() : atReuse ? `@t3:${atReuse[2]}` : null
    const userText = existingUserText !== undefined ? existingUserText : text
    const note = '\n\n' + buildOrchestrationNote(mode, targetOrAgent, { workspace, hermesSessionId })
    return { userText, text: text + note }
  }

  return null
}

function handleComposerMiddleware(payload) {
  if (!payload || typeof payload.text !== 'string') return payload
  const rewritten = buildOrchestrationRewrite(payload.text, {
    providers: storeState.providers || [],
    threads: storeState.threads || [],
    cwd: storeState.cwd,
    defaultWorkspace: storeState.stateInfo?.defaultWorkspace || null,
    hermesSessionId: storeState.hermesSessionId,
    existingUserText: payload.userText,
  })
  if (!rewritten) return payload
  return { ...payload, userText: rewritten.userText, text: rewritten.text }
}

function buildAtCompletions(query) {
  const q = String(query || '').trim().toLowerCase()
  const sid = storeState.hermesSessionId
  const cwd = storeState.cwd

  const dispatchItems = (storeState.providers || [])
    .filter(p => p && (p.ready === true || p.statusCode === 'needs_auth'))
    .map(p => {
      const abbr = getProviderShortName(p)
      const token = p.dispatchToken || `t3-${abbr}`
      const displayName = p.displayName || abbr
      const defaultModelId = p.defaultModel || pickDefaultModel(p.models || [])
      const aliases = Array.isArray(p.aliases) ? p.aliases.join(' ') : ''
      const isReady = p.ready === true
      return {
        insert: `@${token}`,
        display: `@${token}`,
        meta: isReady
          ? `派发 · ${displayName} · ${shortModel(defaultModelId)}`
          : `待登录 · ${displayName} · 请在 T3 设置页登录`,
        _readyRank: isReady ? 0 : 1,
        _search: `${token} ${abbr} ${p.displayName || ''} ${p.driverKind || ''} ${aliases}`.toLowerCase(),
      }
    })
    .sort((a, b) => a._readyRank - b._readyRank)

  const sortedThreads = (storeState.threads || [])
    .filter(t => !t.archived && !t.expired && !isSubagentChildThread(t))
    .slice()
    .sort((a, b) => {
      const ba = isThreadBound(a, sid) ? 2 : isSameProject(a, cwd) ? 1 : 0
      const bb = isThreadBound(b, sid) ? 2 : isSameProject(b, cwd) ? 1 : 0
      if (ba !== bb) return bb - ba
      return new Date(b.updatedAt || b.lastActiveAt || 0) - new Date(a.updatedAt || a.lastActiveAt || 0)
    })

  const reuseItems = sortedThreads.map(t => {
    const alias = displayAlias(t)
    const statusText = STATUS_LABELS[t.status] || t.status || '就绪'
    const titlePart = t.title ? ` · ${abbreviate(t.title, 14)}` : ''
    return {
      insert: `@t3:${alias}`,
      display: `@t3:${abbreviate(alias, 14)}`,
      meta: `复用 · ${statusText} · ${shortModel(t.model)}${titlePart}`,
      _search: `${alias} t3:${alias} ${t.title || ''} ${t.projectName || ''} ${t.threadId || ''}`.toLowerCase(),
    }
  })

  let combined
  if (q === '') {
    combined = [...dispatchItems.slice(0, 2), ...reuseItems.slice(0, 4)]
  } else if (q === 't' || q === 't3') {
    combined = [...dispatchItems, ...reuseItems].slice(0, 12)
  } else if (q.startsWith('t3-')) {
    const kw = q.slice(3).trim()
    combined = (kw
      ? dispatchItems.filter(it => it._search.includes(q) || it._search.includes(kw))
      : dispatchItems
    ).slice(0, 12)
  } else if (q.startsWith('t3:') || q.startsWith('t3 ')) {
    const kw = q.slice(3).trim()
    combined = (kw
      ? reuseItems.filter(it => it._search.includes(kw))
      : reuseItems
    ).slice(0, 12)
  } else {
    combined = [
      ...dispatchItems.filter(it => it._search.includes(q)),
      ...reuseItems.filter(it => it._search.includes(q)),
    ].slice(0, 12)
  }

  return combined.map(({ insert, display, meta }) => ({ insert, display, meta }))
}

// ---------------------------------------------------------------------------
// Environment Onboarding Card
// ---------------------------------------------------------------------------

function needsOnboarding(stateInfo) {
  if (!stateInfo) return false
  return (
    stateInfo.healthy === false ||
    stateInfo.ok === false ||
    stateInfo.tokenOk === false ||
    stateInfo.readyProviders === 0
  )
}

function EnvironmentSetupCard({ stateInfo, onRetry, compact = false }) {
  const [retrying, setRetrying] = useState(false)
  const [ensuring, setEnsuring] = useState(false)

  const canOneClickEnsure = Boolean(
    stateInfo?.t3CliFound && (!stateInfo?.healthy || !stateInfo?.tokenOk)
  )

  const handleRetry = async () => {
    if (retrying || ensuring) return
    setRetrying(true)
    try {
      await Promise.all([refreshMeta(), refreshThreads({ force: true })])
      onRetry?.()
    } finally {
      setRetrying(false)
    }
  }

  const handleEnsure = async () => {
    if (ensuring || retrying) return
    setEnsuring(true)
    try {
      const res = await api('/service/ensure', { method: 'POST', body: '{}' })
      await Promise.all([refreshMeta(), refreshThreads({ force: true })])
      if (res?.ok && res?.healthy) {
        notify('success', 'T3 服务已启动并连接就绪')
        onRetry?.()
      } else {
        notify('error', res?.error || '未能完成自动连接，请检查本地 T3 CLI 状态')
      }
    } catch (e) {
      notify('error', e?.message || String(e))
    } finally {
      setEnsuring(false)
    }
  }

  const hints =
    Array.isArray(stateInfo?.setupHints) && stateInfo.setupHints.length > 0
      ? stateInfo.setupHints
      : [
          '只要电脑已安装 T3 Code CLI，点击「一键启动并连接」即可自动完成连接，无需手动配置 MCP。',
          '若尚未安装 T3 Code CLI，请先完成安装后再点击「重新检测」。',
        ]

  const issueLabel =
    stateInfo?.error ||
    stateInfo?.tokenError ||
    (stateInfo?.readyProviders === 0 ? '未检测到已就绪的本地引擎（如 Pi）' : '本地 T3 服务未就绪')

  return jsxs('div', {
    className: cn('rounded-xl flex flex-col gap-2.5', compact ? 'p-3' : 'p-4'),
    style: {
      background: 'var(--t3l-card-bg)',
      border: '1px solid var(--portal-raw-ink-10, var(--ui-stroke-secondary))',
      borderRadius: 'var(--portal-radius-tile, 12px)',
    },
    children: [
      jsxs('div', {
        className: 'flex items-center gap-2',
        children: [
          jsx('span', {
            className: 't3l-dot',
            style: { background: 'var(--ui-status-warning, #e6b450)' },
          }),
          jsx('span', {
            className: 'text-[12.5px] font-semibold',
            style: { color: 'var(--ui-text-primary)' },
            children: '本地 T3 环境尚未就绪',
          }),
        ],
      }),
      jsx('div', {
        className: 'text-[11.5px] break-words',
        style: { color: 'var(--ui-red, #e06c75)' },
        children: issueLabel,
      }),
      jsx('ul', {
        className: 'flex flex-col gap-1 pl-4 m-0 list-disc text-[11.5px]',
        style: { color: 'var(--ui-text-secondary)' },
        children: hints.map((h, i) => jsx('li', { children: h }, i)),
      }),
      jsxs('div', {
        className: 'flex items-center justify-end gap-2 pt-1 flex-wrap',
        children: [
          stateInfo?.webBaseUrl || stateInfo?.serverUrl
            ? jsx('button', {
                type: 'button',
                onClick: e => openT3InBrowser(stateInfo.webBaseUrl || stateInfo.serverUrl, { forcePair: e?.shiftKey }),
                className: 't3l-btn-soft',
                children: '打开 T3 控制台',
              })
            : null,
          jsx('button', {
            type: 'button',
            onClick: handleRetry,
            disabled: retrying || ensuring,
            className: canOneClickEnsure ? 't3l-btn-soft' : 't3l-btn-accent',
            children: retrying ? '检测中…' : '重新检测',
          }),
          canOneClickEnsure
            ? jsx('button', {
                type: 'button',
                onClick: handleEnsure,
                disabled: ensuring || retrying,
                className: 't3l-btn-primary',
                children: ensuring ? '连接中…' : '一键启动并连接',
              })
            : null,
        ],
      }),
    ],
  })
}

// ---------------------------------------------------------------------------
// Launch Form
// ---------------------------------------------------------------------------

function pickDefaultProvider(providers) {
  if (!providers || providers.length === 0) return null
  const ready = providers.filter(p => p.ready !== false)
  const pool = ready.length > 0 ? ready : providers
  const pi = pool.find(
    p =>
      String(p.driverKind || '').toLowerCase().includes('pi') ||
      String(p.displayName || '').toLowerCase().includes('pi')
  )
  return pi || pool[0]
}

function getPid(p) {
  return p?.instanceId || p?.providerInstanceId || ''
}

function pickDefaultModel(models) {
  if (!Array.isArray(models) || models.length === 0) return ''
  const preferred = models.find(m => m?.id === 'magpie/group/deepseek-v4.1-flash')
  if (preferred) return preferred.id
  const firstNonDefault = models.find(m => m?.id && m.id !== 'default')
  return firstNonDefault?.id || models[0]?.id || ''
}

function formatScanSummary(res) {
  const providers = Array.isArray(res?.providers) ? res.providers : storeState.providers || []
  const installedCount = Array.isArray(res?.installedAgents)
    ? res.installedAgents.length
    : typeof res?.installedAgents === 'number'
    ? res.installedAgents
    : providers.filter(
        p =>
          p &&
          (p.installed === true ||
            p.statusCode === 'ready' ||
            p.statusCode === 'needs_auth' ||
            p.statusCode === 'disabled_installed' ||
            p.ready === true)
      ).length
  const readyCount =
    typeof res?.readyCount === 'number'
      ? res.readyCount
      : Array.isArray(res?.readyAgents)
      ? res.readyAgents.length
      : providers.filter(p => p && p.ready === true).length
  const newlyEnabled = Array.isArray(res?.newlyEnabled) ? res.newlyEnabled : []
  const extra = newlyEnabled.length > 0 ? `，已自动启用: ${newlyEnabled.join('、')}` : ''
  return `发现 ${installedCount} 个 CLI（${readyCount} 个已就绪）${extra}`
}

function ScanCliButton({ iconOnly = false, className }) {
  const [scanning, setScanning] = useState(false)

  const handleScan = async () => {
    if (scanning) return
    setScanning(true)
    try {
      const res = await storeActions.scanProviders()
      notify('success', formatScanSummary(res))
    } catch (e) {
      notify('error', `扫描 CLI 失败: ${e?.message || e}`)
    } finally {
      setScanning(false)
    }
  }

  if (iconOnly) {
    return jsx('button', {
      type: 'button',
      onClick: handleScan,
      disabled: scanning,
      title: '重新扫描本机已安装的 CLI 工具',
      className: cn('t3l-icon-btn', className),
      children: jsx(Codicon, {
        name: scanning ? 'loading' : 'refresh',
        className: scanning ? 't3l-spin' : undefined,
      }),
    })
  }

  return jsxs('button', {
    type: 'button',
    onClick: handleScan,
    disabled: scanning,
    title: '重新扫描本机已安装的 CLI 工具',
    'aria-busy': String(scanning),
    className: cn('t3l-scan-btn', className),
    children: [
      jsx(Codicon, {
        name: scanning ? 'loading' : 'refresh',
        className: scanning ? 't3l-spin' : undefined,
      }),
      jsx('span', { children: scanning ? '扫描中…' : '扫描 CLI' }),
    ],
  })
}

function NeedsAuthHint({ providers, settingsUrl }) {
  const pending = (providers || []).filter(p => p && p.statusCode === 'needs_auth')
  if (pending.length === 0) return null
  const names = pending.map(p => p.displayName || getProviderShortName(p)).join('、')
  return jsx('button', {
    type: 'button',
    onClick: e => openT3InBrowser(settingsUrl || DEFAULT_SETTINGS_URL, { forcePair: e?.shiftKey }),
    title: '在 T3 设置页完成 CLI 登录（未配对将自动配对）',
    className: 't3l-login-hint',
    children: `检测到 ${names} 已安装，需先在 T3 完成登录 →`,
  })
}

function LaunchForm({ defaultWorkspace, hermesSessionId, onLaunched, onCancel, compact = false }) {
  const snap = useStore()
  const providers = snap.providers || []
  const defaultProv = useMemo(() => pickDefaultProvider(providers), [providers])

  const [workspace, setWorkspace] = useState(defaultWorkspace || '')
  const [providerId, setProviderId] = useState('')
  const [model, setModel] = useState('')
  const [thinkingLevel, setThinkingLevel] = useState('')
  const [alias, setAlias] = useState('')
  const [prompt, setPrompt] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [err, setErr] = useState(null)

  useEffect(() => {
    if (!workspace && defaultWorkspace) setWorkspace(defaultWorkspace)
  }, [defaultWorkspace])

  useEffect(() => {
    if (!providerId && defaultProv) {
      setProviderId(getPid(defaultProv))
      setModel(pickDefaultModel(defaultProv.models || []))
      setThinkingLevel('')
    }
  }, [defaultProv, providerId])

  const selectedProvider = useMemo(
    () => providers.find(p => getPid(p) === providerId) || defaultProv || null,
    [providers, providerId, defaultProv]
  )
  const models = selectedProvider?.models || []
  const selectedModelObj = useMemo(
    () => models.find(m => m.id === model) || null,
    [models, model]
  )
  const thinkingOpt = useMemo(() => pickThinkingOption(selectedModelObj), [selectedModelObj])

  const onProviderChange = nextId => {
    setProviderId(nextId)
    const found = providers.find(p => getPid(p) === nextId)
    setModel(pickDefaultModel(found?.models || []))
    setThinkingLevel('')
  }

  const onModelChange = nextModel => {
    setModel(nextModel)
    setThinkingLevel('')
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
          providerInstanceId: getPid(selectedProvider) || undefined,
          model: model || undefined,
          thinkingLevel: thinkingLevel || undefined,
          hermesSessionId: hermesSessionId || undefined,
        }),
      })
      if (res?.threadId && hermesSessionId) {
        await api('/thread/bind', {
          method: 'POST',
          body: JSON.stringify({
            threadId: res.threadId,
            hermesSessionId,
            bind: true,
            alias: alias.trim() || res.alias || undefined,
          }),
        }).catch(() => {})
      }
      await refreshThreads({ force: true })
      await refreshMeta()
      notify('success', `已派发 T3Agents @t3:${res?.alias || alias.trim() || 'new'}`)
      setPrompt('')
      setAlias('')
      onLaunched?.(res)
    } catch (e) {
      setErr(e?.message || String(e))
    } finally {
      setSubmitting(false)
    }
  }

  return jsxs('div', {
    className: cn('flex flex-col gap-2.5 rounded-xl', compact ? 'p-3' : 'p-4'),
    style: {
      background: 'var(--t3l-card-bg)',
      border: '1px solid var(--ui-stroke-secondary)',
    },
    children: [
      jsxs('div', {
        className: 'flex items-center justify-between gap-2',
        children: [
          jsx('span', {
            className: 'text-[12.5px] font-semibold',
            style: { color: 'var(--ui-text-primary)' },
            children: '新建 T3Agents',
          }),
          onCancel
            ? jsx('button', {
                type: 'button',
                onClick: onCancel,
                className: 't3l-btn-soft',
                children: '取消',
              })
            : null,
        ],
      }),
      jsxs('div', {
        className: 'grid grid-cols-2 gap-2',
        children: [
          jsxs('div', {
            className: 'flex flex-col gap-1 col-span-2',
            children: [
              jsx('label', {
                className: 'text-[11px]',
                style: { color: 'var(--ui-text-tertiary)' },
                children: '工作目录',
              }),
              jsx('input', {
                className: 't3l-input',
                placeholder: '默认使用当前会话工作目录',
                value: workspace,
                onChange: e => setWorkspace(e.target.value),
              }),
            ],
          }),
          jsxs('div', {
            className: 'flex flex-col gap-1',
            children: [
              jsxs('div', {
                className: 'flex items-center justify-between gap-2',
                children: [
                  jsx('label', {
                    className: 'text-[11px]',
                    style: { color: 'var(--ui-text-tertiary)' },
                    children: '本地引擎',
                  }),
                  jsx(ScanCliButton, {}),
                ],
              }),
              jsx('select', {
                className: 't3l-input',
                value: getPid(selectedProvider),
                onChange: e => onProviderChange(e.target.value),
                children:
                  providers.length === 0
                    ? jsx('option', { value: '', children: '自动选择（Pi）' })
                    : providers.map(p => {
                        const pid = getPid(p)
                        const isReady = p.ready === true
                        return jsx(
                          'option',
                          {
                            value: pid,
                            disabled: !isReady,
                            children: `${p.displayName || pid}${!isReady ? ` (${p.statusLabel || '未就绪'})` : ''}`,
                          },
                          pid
                        )
                      }),
              }),
              jsx(NeedsAuthHint, { providers, settingsUrl: snap.settingsUrl }),
            ],
          }),
          jsxs('div', {
            className: 'flex flex-col gap-1',
            children: [
              jsx('label', {
                className: 'text-[11px]',
                style: { color: 'var(--ui-text-tertiary)' },
                children: '模型',
              }),
              models.length > 0
                ? jsx('select', {
                    className: 't3l-input',
                    value: model,
                    onChange: e => onModelChange(e.target.value),
                    children: models.map(m =>
                      jsx('option', { value: m.id, children: m.label || m.id }, m.id)
                    ),
                  })
                : jsx('input', {
                    className: 't3l-input',
                    placeholder: '默认模型',
                    value: model,
                    onChange: e => onModelChange(e.target.value),
                  }),
            ],
          }),
          jsxs('div', {
            className: 'flex flex-col gap-1 col-span-2',
            children: [
              jsx('label', {
                className: 'text-[11px]',
                style: { color: 'var(--ui-text-tertiary)' },
                children: '思考等级（可选）',
              }),
              thinkingOpt && Array.isArray(thinkingOpt.values) && thinkingOpt.values.length > 0
                ? jsxs('select', {
                    className: 't3l-input',
                    value: thinkingLevel,
                    onChange: e => setThinkingLevel(e.target.value),
                    children: [
                      jsx('option', {
                        value: '',
                        children: thinkingOpt.default
                          ? `默认 (${thinkingOpt.default})`
                          : '默认（模型自定）',
                      }),
                      ...thinkingOpt.values.map(v =>
                        jsx('option', { value: String(v), children: String(v) }, String(v))
                      ),
                    ],
                  })
                : jsx('div', {
                    className: 'text-[11.5px] py-1 px-2 rounded-md',
                    style: {
                      color: 'var(--ui-text-quaternary)',
                      background: 'var(--t3l-field-bg)',
                      border: '1px solid var(--ui-stroke-tertiary, var(--ui-stroke-secondary))',
                    },
                    children: '该模型不支持调整思考等级',
                  }),
            ],
          }),
        ],
      }),
      jsxs('div', {
        className: 'flex flex-col gap-1',
        children: [
          jsx('label', {
            className: 'text-[11px]',
            style: { color: 'var(--ui-text-tertiary)' },
            children: '别名（可选，用于 @t3:别名 点名）',
          }),
          jsx('input', {
            className: 't3l-input',
            placeholder: '可选，留空将按任务自动生成简短别名',
            value: alias,
            onChange: e => setAlias(e.target.value),
          }),
        ],
      }),
      jsxs('div', {
        className: 'flex flex-col gap-1',
        children: [
          jsx('label', {
            className: 'text-[11px]',
            style: { color: 'var(--ui-text-tertiary)' },
            children: '首条任务指令',
          }),
          jsx('textarea', {
            rows: compact ? 3 : 4,
            className: 't3l-input resize-none',
            placeholder: '描述要交给 T3Agents 执行的任务…（Ctrl+Enter 派发）',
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
        ? jsx('div', {
            className: 'text-[11.5px] break-words',
            style: { color: 'var(--ui-red, #e06c75)' },
            children: err,
          })
        : null,
      jsxs('div', {
        className: 'flex items-center justify-end gap-2 pt-0.5',
        children: [
          jsx('button', {
            type: 'button',
            onClick: submit,
            disabled: submitting || !prompt.trim(),
            className: 't3l-btn-primary',
            children: submitting ? '派发中…' : '派发并打开抽屉',
          }),
        ],
      }),
    ],
  })
}

// ---------------------------------------------------------------------------
// Thread Detail (Drawer & Console Right Pane)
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
  let stepBuf = []

  const flushSteps = () => {
    if (stepBuf.length > 0) {
      groups.push({ kind: 'step_group', items: stepBuf, id: stepBuf[0].id || `sg-${groups.length}` })
      stepBuf = []
    }
  }

  for (const e of entries || []) {
    if (isNoiseEntry(e)) continue
    if (e.kind === 'thinking' || e.kind === 'tool_call') {
      stepBuf.push(e)
    } else {
      flushSteps()
      groups.push({ kind: 'entry', entry: e, id: e.id || `e-${groups.length}` })
    }
  }
  flushSteps()
  return groups
}

function formatStepValue(v) {
  if (v == null || v === '') return ''
  if (typeof v === 'string') return v
  try {
    return JSON.stringify(v, null, 2)
  } catch {
    return String(v)
  }
}

function stripDuplicatePrefix(summary, name) {
  const s = String(summary || '').trim()
  const n = String(name || '').trim()
  if (!s || !n) return s
  const sl = s.toLowerCase()
  const nl = n.toLowerCase()
  if (sl === nl) return ''
  if (sl.startsWith(nl)) {
    const rest = s.slice(n.length).replace(/^[\s:·—-]+/, '').trim()
    return rest
  }
  return s
}

function StepItem({ item }) {
  const [open, setOpen] = useState(false)
  const isTool = item.kind === 'tool_call'
  const nameText = isTool ? item.toolName || item.title || 'tool' : '思考'
  const rawSummary = item.summary || item.argsSummary || item.title || ''
  const previewText = stripDuplicatePrefix(rawSummary, nameText)
  const statusText = item.status ? STATUS_LABELS[item.status] || item.status : ''
  const detail = (() => {
    if (item.text) return item.text
    const parts = []
    const argsText = item.argsSummary || formatStepValue(item.arguments)
    if (argsText) parts.push(`参数:\n${argsText}`)
    const resultText = item.resultSummary || formatStepValue(item.result)
    if (resultText) parts.push(`结果:\n${resultText}`)
    return parts.length > 0 ? parts.join('\n\n') : item.summary || item.title || ''
  })()

  return jsxs('div', {
    className: 't3l-step-item shrink-0',
    children: [
      jsxs('button', {
        type: 'button',
        onClick: () => setOpen(v => !v),
        className: 'w-full text-left px-2.5 py-1.5 flex items-center gap-2 text-[11.5px] cursor-pointer',
        style: { background: 'transparent', border: 'none', color: 'var(--ui-text-secondary)' },
        children: [
          jsx(Codicon, {
            name: open ? 'chevron-down' : 'chevron-right',
            className: 'shrink-0 opacity-60 text-[11px]',
          }),
          jsx(Codicon, {
            name: isTool ? 'terminal' : 'lightbulb',
            className: 'shrink-0 opacity-75 text-[12px]',
            style: { color: isTool ? 'var(--ui-accent)' : 'var(--ui-text-tertiary)' },
          }),
          jsx('span', {
            className: 'shrink-0 font-medium',
            style: { color: 'var(--ui-text-primary)' },
            children: nameText,
          }),
          previewText
            ? jsx('span', {
                className: 'truncate flex-1 min-w-0',
                style: { color: 'var(--ui-text-tertiary)' },
                children: previewText.slice(0, 120),
              })
            : jsx('span', { className: 'flex-1' }),
          statusText
            ? jsx('span', {
                className: 'text-[10.5px] shrink-0',
                style: {
                  color:
                    item.status === 'failed' || item.status === 'error'
                      ? 'var(--ui-red, #e06c75)'
                      : 'var(--ui-text-quaternary)',
                },
                children: statusText,
              })
            : null,
        ],
      }),
      open && detail
        ? isTool
          ? jsx('pre', {
              className: 't3l-scroll m-0 px-3 py-2 text-[11px] font-mono whitespace-pre-wrap break-words max-h-72 overflow-y-auto',
              style: {
                borderTop: '1px solid var(--ui-stroke-tertiary, var(--ui-stroke-secondary))',
                background: 'var(--t3l-field-bg)',
                color: 'var(--ui-text-secondary)',
              },
              children: detail.slice(0, 8000),
            })
          : jsx('div', {
              className: 't3l-scroll px-3 py-2 text-[12px] leading-[1.6] whitespace-pre-wrap break-words max-h-72 overflow-y-auto',
              style: {
                borderTop: '1px solid var(--ui-stroke-tertiary, var(--ui-stroke-secondary))',
                color: 'var(--ui-text-secondary)',
              },
              children: detail.slice(0, 8000),
            })
        : null,
    ],
  })
}

function StepGroup({ items }) {
  const [expanded, setExpanded] = useState(false)
  if (items.length === 1) {
    return jsx(StepItem, { item: items[0] })
  }

  const toolCount = items.filter(i => i.kind === 'tool_call').length
  const thinkCount = items.length - toolCount
  const toolNames = Array.from(
    new Set(items.filter(i => i.kind === 'tool_call' && i.toolName).map(i => i.toolName))
  ).slice(0, 4)
  const hint = toolNames.length > 0 ? ` · ${toolNames.join(', ')}` : ''
  const hasRunning = items.some(i => ACTIVE_STATUSES.has(i.status))

  let label
  if (hasRunning) {
    label = thinkCount > 0 && toolCount === 0 ? '思考中...' : `执行中...${hint}`
  } else if (thinkCount > 0 && toolCount > 0) {
    label = `已思考 · ${toolCount} 次工具${hint}`
  } else if (thinkCount > 0) {
    label = thinkCount === 1 ? '思考过程' : `${thinkCount} 段思考`
  } else {
    label = `${toolCount} 次工具${hint}`
  }

  return jsxs('div', {
    className: 't3l-step-group shrink-0',
    children: [
      jsxs('button', {
        type: 'button',
        onClick: () => setExpanded(v => !v),
        className: 'w-full text-left px-3 py-1.5 flex items-center gap-2 text-[11.5px] cursor-pointer',
        style: {
          background: 'transparent',
          border: 'none',
          color: 'var(--ui-text-tertiary)',
        },
        children: [
          jsx(Codicon, {
            name: expanded ? 'chevron-down' : 'chevron-right',
            className: 'shrink-0',
          }),
          hasRunning ? statusDot('running') : null,
          jsx('span', { className: 'truncate flex-1', children: label }),
          jsx('span', {
            className: 'text-[10.5px] shrink-0',
            style: { color: 'var(--ui-text-quaternary)' },
            children: expanded ? '收起' : '展开',
          }),
        ],
      }),
      expanded
        ? jsx('div', {
            className: 'px-2 pb-2 pt-1.5 flex flex-col gap-1.5',
            style: { borderTop: '1px solid var(--ui-stroke-tertiary, var(--ui-stroke-secondary))' },
            children: items.map((item, idx) => jsx(StepItem, { item }, item.id || idx)),
          })
        : null,
    ],
  })
}

function renderInlineMarkdown(text, keyPrefix = 'md') {
  const src = String(text || '')
  if (!src) return src
  const out = []
  const re = /(`[^`\n]+`|\*\*[^*\n]+\*\*|\[([^\]\n]+)\]\(([^\s]+)\))/g
  let lastIdx = 0
  let match
  let idx = 0
  while ((match = re.exec(src)) !== null) {
    if (match.index > lastIdx) {
      out.push(src.slice(lastIdx, match.index))
    }
    const token = match[0]
    const k = `${keyPrefix}-${idx++}`
    if (token.startsWith('`') && token.endsWith('`')) {
      out.push(jsx('code', { className: 't3l-md-code', children: token.slice(1, -1) }, k))
    } else if (token.startsWith('**') && token.endsWith('**')) {
      out.push(jsx('strong', { children: token.slice(2, -2) }, k))
    } else if (match[2] !== undefined && match[3] !== undefined) {
      const label = match[2]
      const url = match[3]
      if (/^https?:\/\//i.test(url)) {
        out.push(
          jsx(
            'a',
            {
              href: url,
              className: 't3l-md-link',
              onClick: e => {
                e.preventDefault()
                openExternalUrl(url)
              },
              children: label,
            },
            k
          )
        )
      } else if (/^t3-thread:\/\//i.test(url)) {
        out.push(
          jsx(
            'span',
            {
              className: 't3l-md-link t3l-md-thread-link',
              title: url,
              children: label,
            },
            k
          )
        )
      } else {
        out.push(token)
      }
    } else {
      out.push(token)
    }
    lastIdx = re.lastIndex
  }
  if (lastIdx < src.length) {
    out.push(src.slice(lastIdx))
  }
  return out.length === 1 && typeof out[0] === 'string' ? out[0] : out
}

function renderSimpleMarkdown(text) {
  const src = String(text || '').replace(/\r\n?/g, '\n')
  if (!src) return null
  const lines = src.split('\n')
  const blocks = []
  let i = 0
  let bIdx = 0

  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) {
      i += 1
      continue
    }

    // Fenced code block ```
    if (line.trimStart().startsWith('```')) {
      const codeLines = []
      i += 1
      while (i < lines.length && !lines[i].trimStart().startsWith('```')) {
        codeLines.push(lines[i])
        i += 1
      }
      if (i < lines.length) i += 1
      blocks.push(
        jsx(
          'pre',
          {
            className: 't3l-md-pre',
            children: jsx('code', { children: codeLines.join('\n') }),
          },
          `b-${bIdx++}`
        )
      )
      continue
    }

    // Blockquote >
    if (/^\s*>\s?/.test(line)) {
      const qLines = []
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        qLines.push(lines[i].replace(/^\s*>\s?/, ''))
        i += 1
      }
      blocks.push(
        jsx(
          'blockquote',
          {
            className: 't3l-md-quote',
            children: renderInlineMarkdown(qLines.join('\n'), `q-${bIdx}`),
          },
          `b-${bIdx++}`
        )
      )
      continue
    }

    // Unordered list (- or *)
    if (/^\s*[-*]\s+/.test(line)) {
      const items = []
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*]\s+/, ''))
        i += 1
      }
      blocks.push(
        jsx(
          'ul',
          {
            className: 't3l-md-list list-disc',
            children: items.map((item, li) =>
              jsx('li', { children: renderInlineMarkdown(item, `ul-${bIdx}-${li}`) }, li)
            ),
          },
          `b-${bIdx++}`
        )
      )
      continue
    }

    // Ordered list (1. )
    if (/^\s*\d+\.\s+/.test(line)) {
      const items = []
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, ''))
        i += 1
      }
      blocks.push(
        jsx(
          'ol',
          {
            className: 't3l-md-list list-decimal',
            children: items.map((item, li) =>
              jsx('li', { children: renderInlineMarkdown(item, `ol-${bIdx}-${li}`) }, li)
            ),
          },
          `b-${bIdx++}`
        )
      )
      continue
    }

    // Paragraph
    const pLines = []
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].trimStart().startsWith('```') &&
      !/^\s*>\s?/.test(lines[i]) &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i])
    ) {
      pLines.push(lines[i])
      i += 1
    }
    blocks.push(
      jsx(
        'p',
        {
          className: 't3l-md-p',
          children: renderInlineMarkdown(pLines.join('\n'), `p-${bIdx}`),
        },
        `b-${bIdx++}`
      )
    )
  }

  return jsx('div', { className: 't3l-md-root', children: blocks })
}

function EntryBlock({ entry, onOpenThread }) {
  if (isNoiseEntry(entry)) return null

  if (entry.kind === 'subagent') {
    const subId = entry.subagentThreadId || entry.threadId
    return jsxs('button', {
      type: 'button',
      onClick: () => subId && onOpenThread?.(subId),
      disabled: !subId,
      className: 't3l-row w-full text-left cursor-pointer shrink-0',
      style: {
        background: 'var(--t3l-card-bg)',
        border: '1px solid var(--ui-stroke-tertiary, var(--ui-stroke-secondary))',
      },
      children: [
        statusDot(entry.status),
        jsx('span', {
          className: 'text-[11px] font-medium shrink-0',
          style: { color: 'var(--ui-accent)' },
          children: '↳ 派出子 Agent',
        }),
        jsx('span', {
          className: 'text-[12.5px] truncate flex-1',
          style: { color: 'var(--ui-text-primary)' },
          children: entry.title || entry.summary || subId,
        }),
        subId
          ? jsx('span', {
              className: 'text-[11px] shrink-0',
              style: { color: 'var(--ui-text-tertiary)' },
              children: '查看 →',
            })
          : null,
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
  const bodyText = (entry.text || entry.summary || '').slice(0, 8000)
  return jsx('div', {
    className: isUser ? 't3l-msg-user' : 't3l-msg-assistant',
    children: isUser ? bodyText : renderSimpleMarkdown(bodyText),
  })
}

function _isScratchPath(p) {
  const n = normalizePath(p)
  return Boolean(n && (n.endsWith('/.t3/scratch') || n.includes('/.t3/scratch/')))
}

function isSameThreadProject(candidate, currentThread, cwd) {
  if (!candidate) return false
  const curPid = currentThread?.projectId
  const curName = String(currentThread?.projectName || '').trim().toLowerCase()
  const curWs = currentThread?.workspaceRoot
  if (curPid && candidate.projectId && candidate.projectId === curPid && curName !== 'no project' && !_isScratchPath(curWs)) {
    return true
  }
  if (curWs && !_isScratchPath(curWs) && candidate.workspaceRoot && !_isScratchPath(candidate.workspaceRoot)) {
    return isSameProject(candidate, curWs)
  }
  if (cwd && !_isScratchPath(cwd) && candidate.workspaceRoot && !_isScratchPath(candidate.workspaceRoot)) {
    return isSameProject(candidate, cwd)
  }
  return false
}

function groupSwitchableThreads(threads, currentThreadId, currentThread, hermesSessionId, cwd, query = '') {
  const q = String(query || '').trim().toLowerCase()
  const active = (threads || [])
    .filter(t => t && t.threadId && !t.archived && !isSubagentChildThread(t))
    .filter(t => {
      if (!q) return true
      const hay = `${t.alias || ''} ${t.title || ''} ${t.projectName || ''} ${t.model || ''} ${t.threadId || ''}`.toLowerCase()
      return hay.includes(q)
    })
    .slice()
    .sort((a, b) => new Date(b.updatedAt || b.lastActiveAt || 0) - new Date(a.updatedAt || a.lastActiveAt || 0))

  const session = []
  const project = []
  const other = []
  for (const t of active) {
    if (hermesSessionId && isThreadBound(t, hermesSessionId)) {
      session.push(t)
    } else if (isSameThreadProject(t, currentThread, cwd)) {
      project.push(t)
    } else {
      other.push(t)
    }
  }
  return { session, project, other, total: active.length }
}

function ThreadSwitcher({ threadId, currentThread, onSwitch, providers }) {
  const snap = useStore()
  const [open, setOpen] = useState(false)
  const [scope, setScope] = useState('all') // 'all' | 'session' | 'project'
  const [query, setQuery] = useState('')

  useEffect(() => {
    setOpen(false)
    setQuery('')
  }, [threadId])

  const allGrouped = useMemo(
    () => groupSwitchableThreads(snap.threads, threadId, currentThread, snap.hermesSessionId, snap.cwd, ''),
    [snap.threads, threadId, currentThread, snap.hermesSessionId, snap.cwd]
  )
  const filteredGrouped = useMemo(
    () => groupSwitchableThreads(snap.threads, threadId, currentThread, snap.hermesSessionId, snap.cwd, query),
    [snap.threads, threadId, currentThread, snap.hermesSessionId, snap.cwd, query]
  )

  if (!onSwitch) return null

  const renderSection = (label, items) => {
    if (!items || items.length === 0) return null
    return jsxs(
      'div',
      {
        className: 'mb-1',
        children: [
          jsxs('div', {
            className: 't3l-switcher-group-label',
            children: [
              jsx('span', { children: label }),
              jsx('span', { children: `${items.length}` }),
            ],
          }),
          items.map(t => {
            const isActive = t.threadId === threadId
            const alias = displayAlias(t)
            const prov = (providers || []).find(p => getPid(p) === t.providerInstanceId) || t
            return jsxs(
              'button',
              {
                type: 'button',
                className: 't3l-switcher-item',
                'data-active': String(isActive),
                onClick: () => {
                  setOpen(false)
                  setQuery('')
                  if (!isActive) onSwitch(t.threadId)
                },
                children: [
                  jsx(AgentAvatar, {
                    provider: prov,
                    status: t.status,
                    waitingForInput: t.waitingForInput,
                    size: 20,
                    iconSize: 12,
                  }),
                  jsxs('div', {
                    className: 'flex-1 min-w-0 flex flex-col gap-0.5',
                    children: [
                      jsxs('div', {
                        className: 'flex items-center gap-1.5 min-w-0',
                        children: [
                          jsx('span', {
                            className: 'text-[11px] font-medium shrink-0',
                            style: { color: 'var(--ui-accent)' },
                            children: `@t3:${abbreviate(alias, 14)}`,
                          }),
                          jsx('span', {
                            className: 'text-[12px] truncate',
                            style: { color: 'var(--ui-text-primary)' },
                            children: t.title || alias,
                          }),
                        ],
                      }),
                      jsxs('div', {
                        className: 'text-[10.5px] truncate flex items-center gap-1',
                        style: { color: 'var(--ui-text-quaternary)' },
                        children: [
                          jsx('span', { children: shortModel(t.model) }),
                          t.projectName ? jsx('span', { children: `· ${displayProjectName(t.projectName)}` }) : null,
                          t.updatedAt || t.lastActiveAt ? jsx('span', { children: `· ${timeAgo(t.updatedAt || t.lastActiveAt)}` }) : null,
                        ],
                      }),
                    ],
                  }),
                  isActive
                    ? jsx(Codicon, { name: 'check', className: 'text-[12px] shrink-0', style: { color: 'var(--ui-accent)' } })
                    : statusDot(t.status, t.waitingForInput),
                ],
              },
              t.threadId
            )
          }),
        ],
      },
      label
    )
  }

  const visibleSections =
    scope === 'session'
      ? [renderSection('当前会话', filteredGrouped.session)].filter(Boolean)
      : scope === 'project'
        ? [renderSection('同项目', filteredGrouped.project)].filter(Boolean)
        : [
            renderSection('当前会话', filteredGrouped.session),
            renderSection('同项目', filteredGrouped.project),
            renderSection('其他活跃', filteredGrouped.other),
          ].filter(Boolean)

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
          title: '切换同会话或同项目下的其他子 Agent',
          children: [
            jsx(Codicon, { name: 'arrow-swap', className: 'text-[11px]' }),
            jsx('span', { children: allGrouped.total > 1 ? `切换 (${allGrouped.total})` : '切换' }),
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
        style: { width: 'min(340px, 88vw)', padding: 0, zIndex: 170 },
        children: [
          jsxs('div', {
            className: 'px-2.5 pt-2.5 pb-2 flex items-center gap-1 flex-wrap',
            style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
            children: [
              [
                { id: 'all', label: `全部 (${allGrouped.total})` },
                { id: 'session', label: `本会话 (${allGrouped.session.length})` },
                { id: 'project', label: `同项目 (${allGrouped.project.length})` },
              ].map(tab =>
                jsx(
                  'button',
                  {
                    type: 'button',
                    className: 't3l-tab',
                    'data-active': String(scope === tab.id),
                    onClick: () => setScope(tab.id),
                    children: tab.label,
                  },
                  tab.id
                )
              ),
            ],
          }),
          allGrouped.total > 6
            ? jsx('div', {
                className: 'px-2.5 pt-2',
                children: jsx('input', {
                  className: 't3l-input !py-1 !text-[11.5px]',
                  placeholder: '搜索别名、标题或项目…',
                  value: query,
                  onChange: e => setQuery(e.target.value),
                }),
              })
            : null,
          jsx('div', {
            className: 't3l-scroll max-h-[340px] overflow-y-auto p-1.5',
            children:
              visibleSections.length > 0
                ? visibleSections
                : jsx('div', {
                    className: 'py-6 text-center text-[11.5px]',
                    style: { color: 'var(--ui-text-quaternary)' },
                    children: query ? '没有匹配的子 Agent' : '当前分组暂无其他子 Agent',
                  }),
          }),
        ],
      }),
    ],
  })
}

function ThreadDetail({
  threadId,
  canGoBack,
  onBack,
  onOpenThread,
  onSwitchThread,
  onClose,
}) {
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
  const scrollRef = useRef(null)
  const shouldScrollRef = useRef(true)
  const activeThreadIdRef = useRef(threadId)
  activeThreadIdRef.current = threadId

  const cachedThread = useMemo(
    () => (snap.threads || []).find(t => t.threadId === threadId),
    [snap.threads, threadId]
  )

  const load = () => {
    const targetId = threadId
    api(`/thread/${encodeURIComponent(targetId)}?limit=80`)
      .then(d => {
        if (activeThreadIdRef.current !== targetId) return
        setData(d)
        setError(null)
      })
      .catch(e => {
        if (activeThreadIdRef.current !== targetId) return
        setError(e?.message || String(e))
      })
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
  const thThinkingDefault = th.thinkingDefault || ''

  const cfgProvider = useMemo(
    () => providers.find(p => getPid(p) === cfgProviderId) || pickDefaultProvider(providers) || null,
    [providers, cfgProviderId]
  )
  const currentProviderObj = useMemo(
    () => providers.find(p => getPid(p) === thProviderId) || null,
    [providers, thProviderId]
  )
  const cfgModels = cfgProvider?.models || []
  const cfgModelObj = useMemo(
    () => cfgModels.find(m => m.id === cfgModel) || null,
    [cfgModels, cfgModel]
  )
  const cfgThinkingOpt = useMemo(() => pickThinkingOption(cfgModelObj), [cfgModelObj])

  useEffect(() => {
    setData(null)
    setError(null)
    setEditingAlias(false)
    setCfgOpen(false)
    setCfgError(null)
    shouldScrollRef.current = true
    load()
  }, [threadId])

  useEffect(() => {
    const ms = isRunning ? 3000 : 6500
    const timer = setInterval(load, ms)
    return () => clearInterval(timer)
  }, [threadId, isRunning])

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
    for (const t of snap.threads || []) {
      if (t.parentThreadId === threadId && !map.has(t.threadId)) {
        map.set(t.threadId, t)
      }
    }
    return Array.from(map.values())
  }, [data?.children, snap.threads, threadId])

  const grouped = useMemo(() => groupEntries(data?.entries || []), [data?.entries])
  const isBound = isThreadBound(cachedThread || th, snap.hermesSessionId)
  const currentAlias = th.alias || cachedThread?.alias || displayAlias({ threadId })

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
        }),
      })
      setDraft('')
      shouldScrollRef.current = true
      scrollToBottom()
      setTimeout(() => {
        shouldScrollRef.current = true
        load()
      }, 650)
      refreshThreads({ force: true })
    } catch (e) {
      setError(e?.message || String(e))
      notify('error', `发送失败: ${e?.message || e}`)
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
      notify('success', `已重命名为 @t3:${next}`)
      load()
    } catch (e) {
      notify('error', `改名失败: ${e?.message || e}`)
    }
  }

  const handleInterrupt = async () => {
    if (busyAction) return
    setBusyAction(true)
    try {
      await api('/thread/interrupt', {
        method: 'POST',
        body: JSON.stringify({ threadId }),
      })
      notify('info', '已发送停止指令')
      setTimeout(load, 600)
      refreshThreads({ force: true })
    } catch (e) {
      notify('error', `停止失败: ${e?.message || e}`)
    } finally {
      setBusyAction(false)
    }
  }

  const handleToggleBind = async () => {
    if (!snap.hermesSessionId) {
      notify('info', '当前未聚焦具体 Hermes 对话，无法绑定')
      return
    }
    try {
      await storeActions.bindThread(threadId, !isBound)
      notify('success', !isBound ? `已绑定 @t3:${currentAlias} 到当前对话` : '已解除绑定')
    } catch (e) {
      notify('error', `操作失败: ${e?.message || e}`)
    }
  }

  const onCfgOpenChange = nextOpen => {
    if (!nextOpen) {
      setCfgOpen(false)
      setCfgError(null)
      return
    }
    const initProv = providers.find(p => getPid(p) === thProviderId) || pickDefaultProvider(providers)
    const initPid = getPid(initProv)
    const initModel = thModel || pickDefaultModel(initProv?.models || [])
    setCfgProviderId(initPid)
    setCfgModel(initModel)
    setCfgThinkingLevel(thThinkingExplicit ? (thThinkingLevel || '') : '')
    setCfgError(null)
    setCfgOpen(true)
  }

  const onCfgProviderChange = nextId => {
    setCfgProviderId(nextId)
    const found = providers.find(p => getPid(p) === nextId)
    setCfgModel(pickDefaultModel(found?.models || []))
    setCfgThinkingLevel('')
    setCfgError(null)
  }

  const onCfgModelChange = nextModel => {
    setCfgModel(nextModel)
    setCfgThinkingLevel('')
    setCfgError(null)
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
        const nextThread = {
          ...(prev.thread || {}),
          providerInstanceId: res?.providerInstanceId ?? cfgProviderId,
          model: res?.model ?? cfgModel,
          thinkingOptionId: res?.thinkingOptionId ?? prev.thread?.thinkingOptionId,
          thinkingLevel: res?.thinkingLevel ?? cfgThinkingLevel,
          thinkingLevelExplicit: Boolean(res?.thinkingLevelExplicit),
          thinkingSupported: res?.thinkingSupported ?? prev.thread?.thinkingSupported,
          thinkingValues: res?.thinkingValues ?? prev.thread?.thinkingValues,
          thinkingDefault: res?.thinkingDefault ?? prev.thread?.thinkingDefault,
        }
        return {
          ...prev,
          thread: nextThread,
          meta: res?.meta ? { ...(prev.meta || {}), ...res.meta } : prev.meta,
        }
      })
      setCfgOpen(false)
      notify('success', '已更新模型与思考等级')
      load()
      refreshThreads({ force: true })
    } catch (e) {
      const msg = e?.message || String(e)
      setCfgError(msg)
      notify('error', `更新失败: ${msg}`)
    } finally {
      setCfgSaving(false)
    }
  }

  const openT3Url =
    th.webUrl ||
    data?.meta?.webUrl ||
    cachedThread?.webUrl ||
    snap.stateInfo?.webBaseUrl ||
    snap.stateInfo?.serverUrl

  const handleSwitch = onSwitchThread || onOpenThread

  if (error && !data) {
    return jsxs('div', {
      className: 'p-4 text-[13px] flex flex-col gap-3',
      style: { color: 'var(--ui-text-secondary)' },
      children: [
        jsxs('div', {
          className: 'flex items-center justify-between gap-2',
          children: [
            canGoBack
              ? jsx('button', { type: 'button', className: 't3l-btn-soft', onClick: onBack, children: '← 返回' })
              : jsx('span', {}),
            jsxs('div', {
              className: 'flex items-center gap-1',
              children: [
                jsx(ThreadSwitcher, {
                  threadId,
                  currentThread: cachedThread || th,
                  onSwitch: handleSwitch,
                  providers,
                }),
                onClose
                  ? jsx('button', {
                      type: 'button',
                      onClick: onClose,
                      className: 't3l-icon-btn',
                      title: '关闭',
                      children: jsx(Codicon, { name: 'close' }),
                    })
                  : null,
              ],
            }),
          ],
        }),
        jsx('div', {
          className: 'break-words text-[12.5px]',
          style: { color: 'var(--ui-red, #e06c75)' },
          children: error,
        }),
        jsx('button', { type: 'button', className: 't3l-btn-accent self-start', onClick: load, children: '重试' }),
      ],
    })
  }

  return jsxs('div', {
    className: 'flex h-full flex-col min-h-0',
    children: [
      // Header (2 clean rows)
      jsxs('div', {
        className: 'px-4 py-3 flex items-start gap-2.5 shrink-0',
        style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
        children: [
          canGoBack
            ? jsx('button', {
                type: 'button',
                className: 't3l-icon-btn mt-0.5 shrink-0',
                onClick: onBack,
                title: '返回上一级',
                children: jsx(Codicon, { name: 'arrow-left' }),
              })
            : null,
          jsxs('div', {
            className: 'flex flex-col min-w-0 flex-1 gap-1',
            children: [
              jsxs('div', {
                className: 'flex items-center gap-2 min-w-0',
                children: [
                  jsx(AgentAvatar, {
                    provider: currentProviderObj || th,
                    status: effectiveStatus,
                    waitingForInput: th.waitingForInput,
                  }),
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
                        title: `点击修改别名 (${currentAlias})`,
                        className: 't3l-alias-badge cursor-pointer',
                        children: `@t3:${abbreviate(currentAlias, 14)}`,
                      }),
                  jsx('span', {
                    className: 'truncate text-[13.5px] font-semibold',
                    style: { color: 'var(--ui-text-primary)' },
                    title: th.title || threadId,
                    children: th.title || threadId,
                  }),
                ],
              }),
              jsxs('div', {
                className: 'text-[11px] flex items-center gap-1.5 flex-wrap',
                style: { color: 'var(--ui-text-quaternary)' },
                children: [
                  jsx('span', { children: displayProjectName(th.projectName || cachedThread?.projectName, '本地项目') }),
                  th.runCount != null ? jsx('span', { children: `· ${th.runCount} 轮` }) : null,
                  STATUS_LABELS[effectiveStatus] || effectiveStatus
                    ? jsx('span', { children: `· ${STATUS_LABELS[effectiveStatus] || effectiveStatus}` })
                    : null,
                ],
              }),
            ],
          }),
          jsxs('div', {
            className: 'flex items-center gap-1 shrink-0',
            children: [
              jsx(ThreadSwitcher, {
                threadId,
                currentThread: {
                  ...(cachedThread || {}),
                  projectId: th.projectId || cachedThread?.projectId,
                  projectName: th.projectName || cachedThread?.projectName,
                  workspaceRoot: th.workspaceRoot || cachedThread?.workspaceRoot,
                },
                onSwitch: handleSwitch,
                providers,
              }),
              jsx('button', {
                type: 'button',
                onClick: load,
                title: '刷新对话',
                className: 't3l-icon-btn',
                children: jsx(Codicon, { name: 'refresh' }),
              }),
              ACTIVE_STATUSES.has(effectiveStatus)
                ? jsx('button', {
                    type: 'button',
                    onClick: handleInterrupt,
                    disabled: busyAction,
                    title: '停止运行',
                    className: 't3l-btn-soft !py-1 !px-2 !text-[11px]',
                    style: { color: 'var(--ui-red, #e06c75)' },
                    children: '停止',
                  })
                : null,
              openT3Url
                ? jsx('button', {
                    type: 'button',
                    onClick: e => openT3InBrowser(openT3Url, { forcePair: e?.shiftKey }),
                    title: formatBrowserOpenTitle(snap.browserSession),
                    className: 't3l-icon-btn',
                    style:
                      snap.browserSession?.status === 'expired' ||
                      snap.browserSession?.status === 'expiring_soon'
                        ? { color: 'var(--ui-status-warning, #e6b450)' }
                        : undefined,
                    children: jsx(Codicon, { name: 'link-external' }),
                  })
                : null,
              onClose
                ? jsx('button', {
                    type: 'button',
                    onClick: onClose,
                    title: '关闭抽屉',
                    className: 't3l-icon-btn',
                    children: jsx(Codicon, { name: 'close' }),
                  })
                : null,
            ],
          }),
        ],
      }),

      // Pending request notice
      data?.pendingRequests?.length > 0
        ? jsx('div', {
            className: 'px-4 py-2 text-[11.5px] shrink-0',
            style: {
              borderBottom: '1px solid var(--ui-stroke-secondary)',
              background: 'color-mix(in srgb, var(--ui-status-warning, #e6b450) 10%, transparent)',
              color: 'var(--ui-status-warning, #e6b450)',
            },
            children: `⏸ 有 ${data.pendingRequests.length} 个待处理请求 / 等待确认`,
          })
        : null,

      // Messages
      jsx('div', {
        ref: scrollRef,
        className: 't3l-scroll flex-1 min-h-0 overflow-y-auto px-4 py-3.5 flex flex-col gap-3',
        children: !data
          ? jsx('div', {
              className: 'text-[12.5px] py-6 text-center',
              style: { color: 'var(--ui-text-tertiary)' },
              children: '正在加载 T3Agents 对话…',
            })
          : grouped.length === 0
          ? jsx('div', {
              className: 'text-[12.5px] py-6 text-center',
              style: { color: 'var(--ui-text-tertiary)' },
              children: '（暂无消息）',
            })
          : grouped.map(item =>
              item.kind === 'step_group'
                ? jsx(StepGroup, { items: item.items }, item.id)
                : jsx(EntryBlock, { entry: item.entry, onOpenThread }, item.id)
            ),
      }),

      // Subagent shelf (only shown if children exist or expanded)
      children.length > 0
        ? jsxs('div', {
            className: 'shrink-0',
            style: { borderTop: '1px solid var(--ui-stroke-tertiary, var(--ui-stroke-secondary))' },
            children: [
              jsx('button', {
                type: 'button',
                onClick: () => setShowChildren(v => !v),
                className: 'w-full text-left px-4 py-1.5 text-[11.5px] flex items-center gap-1.5 cursor-pointer',
                style: { background: 'transparent', border: 'none', color: 'var(--ui-text-tertiary)' },
                children: [
                  jsx(Codicon, { name: showChildren ? 'chevron-down' : 'chevron-right' }),
                  jsx('span', { children: `二级子 Agent (${children.length})` }),
                ],
              }),
              showChildren
                ? jsx('div', {
                    className: 't3l-scroll px-3 pb-2 flex flex-col gap-1 max-h-32 overflow-y-auto',
                    children: children.map(k =>
                      jsxs(
                        'button',
                        {
                          type: 'button',
                          onClick: () => onOpenThread?.(k.threadId),
                          className: 't3l-row w-full text-left cursor-pointer !py-1.5',
                          style: { background: 'transparent' },
                          children: [
                            statusDot(k.status),
                            jsx('span', {
                              className: 't3l-alias-badge',
                              children: `@t3:${abbreviate(displayAlias(k), 14)}`,
                            }),
                            jsx('span', {
                              className: 'truncate flex-1 text-[12px]',
                              style: { color: 'var(--ui-text-primary)' },
                              children: k.title || k.threadId,
                            }),
                            jsx('span', {
                              className: 'text-[10.5px] shrink-0',
                              style: { color: 'var(--ui-text-quaternary)' },
                              children: shortModel(k.model),
                            }),
                          ],
                        },
                        k.threadId
                      )
                    ),
                  })
                : null,
            ],
          })
        : null,

      // Footer actions + integrated composer
      jsxs('div', {
        className: 't3l-composer-wrap shrink-0 flex flex-col gap-2.5',
        style: { borderTop: '1px solid var(--ui-stroke-secondary)' },
        children: [
          jsxs('div', {
            className: 'flex items-center gap-2 flex-wrap',
            children: [
              jsx('button', {
                type: 'button',
                onClick: handleToggleBind,
                className: isBound ? 't3l-btn-accent' : 't3l-btn-soft',
                children: isBound ? '✓ 已绑定' : '绑定当前对话',
              }),
              jsx('button', {
                type: 'button',
                onClick: () =>
                  storeActions.mentionThread({
                    ...th,
                    alias: currentAlias,
                    threadId,
                    boundToSession: isBound,
                  }),
                className: 't3l-btn-soft',
                children: '点名',
              }),
              jsxs('button', {
                type: 'button',
                onClick: () =>
                  storeActions.distillThread({
                    ...th,
                    alias: currentAlias,
                    threadId,
                    boundToSession: isBound,
                  }),
                className: 't3l-btn-soft inline-flex items-center gap-1',
                title: '填入主对话输入框，让 Hermes 读取该子 Agent 记录并提炼可复用的记忆或技能',
                children: [jsx(Codicon, { name: 'sparkle' }), '总结沉淀'],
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
                placeholder: '直接向该 T3Agents 发消息…（Enter 发送，Shift+Enter 换行）',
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
                    onOpenChange: onCfgOpenChange,
                    children: [
                      jsx(PopoverTrigger, {
                        asChild: true,
                        children: jsxs('button', {
                          type: 'button',
                          title: '调整引擎、模型与思考等级',
                          className: 't3l-cfg-trigger',
                          'data-open': String(cfgOpen),
                          children: [
                            jsx(ProviderIcon, { provider: currentProviderObj || th, size: 13 }),
                            jsx('span', {
                              className: 'truncate max-w-[84px]',
                              children:
                                currentProviderObj?.displayName ||
                                getProviderShortName(currentProviderObj) ||
                                resolveProviderIconKey(th) ||
                                '引擎',
                            }),
                            jsx('span', { style: { opacity: 0.45 }, children: '·' }),
                            jsx('span', {
                              className: 'truncate max-w-[140px]',
                              children: shortModel(thModel),
                            }),
                            jsx('span', { style: { opacity: 0.45 }, children: '·' }),
                            jsx('span', {
                              className: 'truncate max-w-[78px]',
                              children: formatThinkingLabel(
                                thThinkingLevel,
                                thThinkingExplicit,
                                thThinkingSupported,
                                thThinkingDefault
                              ),
                            }),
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
                        style: {
                          width: 'min(320px, 86vw)',
                          padding: 0,
                          zIndex: 160,
                        },
                        children: [
                          jsxs('div', {
                            className: 'px-3.5 py-2.5 flex items-center justify-between',
                            style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
                            children: [
                              jsx('span', {
                                className: 'text-[12.5px] font-semibold',
                                style: { color: 'var(--ui-text-primary)' },
                                children: '模型与思考设置',
                              }),
                              jsx('button', {
                                type: 'button',
                                onClick: () => {
                                  setCfgOpen(false)
                                  setCfgError(null)
                                },
                                className: 't3l-icon-btn',
                                title: '关闭',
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
                                  jsxs('div', {
                                    className: 'flex items-center justify-between gap-2',
                                    children: [
                                      jsx('label', {
                                        className: 'text-[11px]',
                                        style: { color: 'var(--ui-text-tertiary)' },
                                        children: '引擎',
                                      }),
                                      jsx(ScanCliButton, {}),
                                    ],
                                  }),
                                  jsx('select', {
                                    className: 't3l-input',
                                    value: getPid(cfgProvider),
                                    onChange: e => onCfgProviderChange(e.target.value),
                                    children:
                                      providers.length === 0
                                        ? jsx('option', { value: cfgProviderId, children: cfgProviderId || '默认引擎' })
                                        : providers.map(p => {
                                            const pid = getPid(p)
                                            const isReady = p.ready === true
                                            return jsx(
                                              'option',
                                              {
                                                value: pid,
                                                disabled: !isReady,
                                                children: `${p.displayName || pid}${!isReady ? ` (${p.statusLabel || '未就绪'})` : ''}`,
                                              },
                                              pid
                                            )
                                          }),
                                  }),
                                  jsx(NeedsAuthHint, { providers, settingsUrl: snap.settingsUrl }),
                                ],
                              }),
                              jsxs('div', {
                                className: 'flex flex-col gap-1',
                                children: [
                                  jsx('label', {
                                    className: 'text-[11px]',
                                    style: { color: 'var(--ui-text-tertiary)' },
                                    children: '模型',
                                  }),
                                  cfgModels.length > 0
                                    ? jsxs('select', {
                                        className: 't3l-input',
                                        value: cfgModel,
                                        onChange: e => onCfgModelChange(e.target.value),
                                        children: [
                                          cfgModel && !cfgModels.some(m => m.id === cfgModel)
                                            ? jsx('option', { value: cfgModel, children: cfgModel }, '__current')
                                            : null,
                                          ...cfgModels.map(m =>
                                            jsx('option', { value: m.id, children: m.label || m.id }, m.id)
                                          ),
                                        ],
                                      })
                                    : jsx('input', {
                                        className: 't3l-input',
                                        placeholder: '默认模型',
                                        value: cfgModel,
                                        onChange: e => onCfgModelChange(e.target.value),
                                      }),
                                ],
                              }),
                              jsxs('div', {
                                className: 'flex flex-col gap-1',
                                children: [
                                  jsx('label', {
                                    className: 'text-[11px]',
                                    style: { color: 'var(--ui-text-tertiary)' },
                                    children: '思考等级',
                                  }),
                                  cfgThinkingOpt && Array.isArray(cfgThinkingOpt.values) && cfgThinkingOpt.values.length > 0
                                    ? jsxs('select', {
                                        className: 't3l-input',
                                        value: cfgThinkingLevel,
                                        onChange: e => setCfgThinkingLevel(e.target.value),
                                        children: [
                                          jsx('option', {
                                            value: '',
                                            children: cfgThinkingOpt.default
                                              ? `默认 (${cfgThinkingOpt.default})`
                                              : '默认（模型自定）',
                                          }),
                                          ...cfgThinkingOpt.values.map(v =>
                                            jsx('option', { value: String(v), children: String(v) }, String(v))
                                          ),
                                        ],
                                      })
                                    : jsx('div', {
                                        className: 'text-[11.5px] py-1 px-2 rounded-md',
                                        style: {
                                          color: 'var(--ui-text-quaternary)',
                                          background: 'var(--t3l-field-bg)',
                                          border: '1px solid var(--ui-stroke-tertiary, var(--ui-stroke-secondary))',
                                        },
                                        children: '该模型不支持调整思考等级',
                                      }),
                                ],
                              }),
                              cfgError
                                ? jsx('div', {
                                    className: 'text-[11.5px] break-words',
                                    style: { color: 'var(--ui-red, #e06c75)' },
                                    children: cfgError,
                                  })
                                : null,
                              jsxs('div', {
                                className: 'flex items-center justify-end gap-2 pt-1',
                                children: [
                                  jsx('button', {
                                    type: 'button',
                                    onClick: () => {
                                      setCfgOpen(false)
                                      setCfgError(null)
                                    },
                                    disabled: cfgSaving,
                                    className: 't3l-btn-soft',
                                    children: '取消',
                                  }),
                                  jsx('button', {
                                    type: 'button',
                                    onClick: saveCfg,
                                    disabled: cfgSaving,
                                    className: 't3l-btn-primary !py-1 !px-3 !text-[11.5px]',
                                    children: cfgSaving ? '保存中…' : '保存',
                                  }),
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
                    title: sending ? '发送中…' : '发送',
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
// 1. Composer Action Button + Popover Menu (composer.actions)
// ---------------------------------------------------------------------------

function ComposerActionButton() {
  const { hermesSessionId, cwd } = useHostContext()
  const snap = useStore()
  const [tab, setTab] = useState('session')
  const [showNew, setShowNew] = useState(false)
  const [cleaning, setCleaning] = useState(false)
  const [archivingId, setArchivingId] = useState(null)
  const archivingRef = useRef(null)

  const open = snap.composerMenuOpen
  const threads = useMemo(
    () => (snap.threads || []).filter(t => !isSubagentChildThread(t)),
    [snap.threads]
  )

  const sessionThreads = useMemo(
    () => threads.filter(t => !t.archived && isThreadBound(t, hermesSessionId)),
    [threads, hermesSessionId]
  )
  const projectThreads = useMemo(
    () => threads.filter(t => !t.archived && !t.expired && isSameProject(t, cwd)),
    [threads, cwd]
  )
  const activeThreads = useMemo(
    () => threads.filter(t => !t.archived && !t.expired),
    [threads]
  )
  const expiredThreads = useMemo(
    () => threads.filter(t => !t.archived && t.expired),
    [threads]
  )

  const runningCount = useMemo(
    () => threads.filter(t => !t.archived && ACTIVE_STATUSES.has(t.status)).length,
    [threads]
  )
  const badgeCount = runningCount > 0 ? runningCount : sessionThreads.length

  const currentList =
    tab === 'session'
      ? sessionThreads
      : tab === 'project'
      ? projectThreads
      : tab === 'expired'
      ? expiredThreads
      : activeThreads

  useEffect(() => {
    if (!open) return
    refreshThreads({ force: true })
    refreshMeta()
  }, [open])

  const handleCleanup = async () => {
    if (cleaning) return
    setCleaning(true)
    try {
      await storeActions.archiveExpired(snap.ttlDays === 30 ? 30 : 7)
    } catch (e) {
      notify('error', `清理失败: ${e?.message || e}`)
    } finally {
      setCleaning(false)
    }
  }

  const handleArchiveThread = async threadId => {
    if (!threadId || archivingRef.current) return
    archivingRef.current = threadId
    setArchivingId(threadId)
    try {
      await storeActions.archiveThread(threadId)
    } catch (e) {
      notify('error', `归档失败: ${e?.message || e}`)
    } finally {
      archivingRef.current = null
      setArchivingId(null)
    }
  }

  const showOnboarding = needsOnboarding(snap.stateInfo)

  return jsxs(Popover, {
    open,
    onOpenChange: v => storeActions.setMenuOpen(v),
    children: [
      jsx(PopoverTrigger, {
        asChild: true,
        children: jsxs('button', {
          type: 'button',
          title: 'T3Agents（@t3 点名复用 / 新建 / 查看抽屉）',
          className: 't3l-action-btn',
          'data-open': String(open),
          children: [
            runningCount > 0
              ? statusDot('running')
              : jsx(T3AgentsIcon, { size: 16 }),
            jsx('span', { children: 'T3Agents' }),
            badgeCount > 0
              ? jsx('span', {
                  className: 't3l-count-pill',
                  'data-running': String(runningCount > 0),
                  children: String(badgeCount),
                })
              : null,
          ],
        }),
      }),

      jsxs(PopoverContent, {
        align: 'end',
        side: 'top',
        sideOffset: 8,
        collisionPadding: 12,
        variant: 'menu',
        className: 't3l-popover-panel p-0',
        style: {
          width: 'min(440px, 90vw)',
          maxHeight: 'min(72dvh, 640px)',
          padding: 0,
          zIndex: 140,
        },
        children: [
          // Header
          jsxs('div', {
            className: 'px-3.5 py-2.5 flex items-center gap-2 shrink-0',
            style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
            children: [
              jsx(T3AgentsIcon, { size: 16, className: 't3l-icon-themed' }),
              jsx('span', {
                className: 'text-[13px] font-semibold',
                style: { color: 'var(--ui-text-primary)' },
                children: 'T3Agents',
              }),
              showOnboarding
                ? jsx('span', {
                    className: 'text-[10.5px] px-1.5 py-0.5 rounded',
                    style: {
                      color: 'var(--ui-status-warning, #e6b450)',
                      background: 'color-mix(in srgb, var(--ui-status-warning, #e6b450) 12%, transparent)',
                    },
                    children: '需配置',
                  })
                : null,
              jsx('div', { className: 'flex-1' }),
              jsxs('div', {
                className: 't3l-seg',
                children: [
                  jsx('button', {
                    type: 'button',
                    onClick: () => storeActions.setTtlDays(7),
                    className: 't3l-seg-btn',
                    'data-active': String(snap.ttlDays === 7),
                    children: '7天',
                  }),
                  jsx('button', {
                    type: 'button',
                    onClick: () => storeActions.setTtlDays(30),
                    className: 't3l-seg-btn',
                    'data-active': String(snap.ttlDays === 30),
                    children: '30天',
                  }),
                ],
              }),
              jsx('button', {
                type: 'button',
                onClick: () => setShowNew(v => !v),
                className: showNew ? 't3l-btn-soft' : 't3l-btn-primary !py-1 !px-2.5 !text-[11.5px]',
                children: showNew ? '收起' : '+ 新建',
              }),
              jsx(ScanCliButton, { iconOnly: true }),
              jsx('button', {
                type: 'button',
                onClick: () => {
                  storeActions.setMenuOpen(false)
                  host.navigate('/t3agents')
                },
                title: '打开全局管理控制台',
                className: 't3l-icon-btn',
                children: jsx(Codicon, { name: 'layout-sidebar-left' }),
              }),
            ],
          }),

          // Onboarding card if disconnected / no token / no ready providers
          showOnboarding
            ? jsx('div', {
                className: 'p-3 shrink-0',
                style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
                children: jsx(EnvironmentSetupCard, {
                  compact: true,
                  stateInfo: snap.stateInfo,
                }),
              })
            : null,

          // Launch form
          showNew
            ? jsx('div', {
                className: 't3l-scroll p-3 shrink-0 max-h-[50dvh] overflow-y-auto',
                style: { borderBottom: '1px solid var(--ui-stroke-secondary)' },
                children: jsx(LaunchForm, {
                  compact: true,
                  defaultWorkspace: cwd || snap.stateInfo?.defaultWorkspace || '',
                  hermesSessionId,
                  onCancel: () => setShowNew(false),
                  onLaunched: res => {
                    setShowNew(false)
                    if (res?.threadId) storeActions.openDrawer(res.threadId)
                  },
                }),
              })
            : null,

          // Tabs
          jsxs('div', {
            className: 'px-3 py-2 flex items-center gap-1 shrink-0',
            style: { borderBottom: '1px solid var(--ui-stroke-tertiary, var(--ui-stroke-secondary))' },
            children: [
              [
                { id: 'session', label: `当前 (${sessionThreads.length})` },
                { id: 'project', label: `本项目 (${projectThreads.length})` },
                { id: 'all', label: `全部 (${activeThreads.length})` },
                { id: 'expired', label: `已过期 (${expiredThreads.length})` },
              ].map(item =>
                jsx(
                  'button',
                  {
                    type: 'button',
                    onClick: () => setTab(item.id),
                    className: 't3l-tab',
                    'data-active': String(tab === item.id),
                    children: item.label,
                  },
                  item.id
                )
              ),
              jsx('div', { className: 'flex-1' }),
              tab === 'expired' && expiredThreads.length > 0
                ? jsx('button', {
                    type: 'button',
                    onClick: handleCleanup,
                    disabled: cleaning,
                    className: 'text-[11px] hover:underline shrink-0 cursor-pointer',
                    style: {
                      background: 'transparent',
                      border: 'none',
                      color: 'var(--ui-red, #e06c75)',
                    },
                    children: cleaning ? '清理中…' : '清理过期',
                  })
                : null,
            ],
          }),

          // Thread list
          jsx('div', {
            className: 't3l-scroll flex-1 min-h-0 overflow-y-auto p-2 flex flex-col gap-1',
            children: snap.error && currentList.length === 0
              ? jsx('div', {
                  className: 'p-3 text-[12px] break-words',
                  style: { color: 'var(--ui-red, #e06c75)' },
                  children: snap.error,
                })
              : currentList.length === 0
              ? jsx('div', {
                  className: 'py-6 px-4 text-center text-[12px]',
                  style: { color: 'var(--ui-text-tertiary)' },
                  children:
                    tab === 'session'
                      ? '当前对话尚未绑定 T3Agents，可点「+ 新建」或在主框输入 @t3 选择。'
                      : '暂无匹配的 T3Agents',
                })
              : currentList.map(t => {
                  const alias = displayAlias(t)
                  return jsxs(
                    'div',
                    {
                      className: 't3l-row',
                      children: [
                        jsx(AgentAvatar, {
                          provider: t,
                          status: t.status,
                          waitingForInput: t.waitingForInput,
                        }),
                        jsxs('div', {
                          className: 'flex-1 min-w-0 flex flex-col gap-0.5',
                          children: [
                            jsxs('div', {
                              className: 'flex items-center gap-1.5 min-w-0',
                              children: [
                                jsx('span', {
                                  className: 't3l-alias-badge',
                                  title: `@t3:${alias}`,
                                  children: `@t3:${abbreviate(alias, 14)}`,
                                }),
                                jsx('span', {
                                  className: 'text-[12.5px] font-medium truncate',
                                  style: { color: 'var(--ui-text-primary)' },
                                  children: t.title || t.threadId,
                                }),
                              ],
                            }),
                            jsx('div', {
                              className: 'text-[11px] truncate',
                              style: { color: 'var(--ui-text-quaternary)' },
                              children: [
                                shortModel(t.model),
                                t.projectName || '',
                                timeAgo(t.updatedAt || t.lastActiveAt),
                              ]
                                .filter(Boolean)
                                .join(' · '),
                            }),
                          ],
                        }),
                        jsxs('div', {
                          className: 't3l-row-actions',
                          children: [
                            jsx('button', {
                              type: 'button',
                              onClick: () => storeActions.mentionThread(t),
                              className: 't3l-btn-accent t3l-row-action',
                              title: `点名 @t3:${alias}（插入主输入框）`,
                              children: '点名',
                            }),
                            jsx('button', {
                              type: 'button',
                              onClick: () => handleArchiveThread(t.threadId),
                              disabled: Boolean(archivingId),
                              'aria-busy': String(archivingId === t.threadId),
                              className: 't3l-btn-soft t3l-row-action',
                              title: archivingId === t.threadId ? '正在归档该线程…' : '归档该线程',
                              children: '归档',
                            }),
                            jsx('button', {
                              type: 'button',
                              onClick: () => storeActions.openDrawer(t.threadId),
                              className: 't3l-btn-soft t3l-row-action',
                              title: '查看对话',
                              children: '查看',
                            }),
                          ],
                        }),
                      ],
                    },
                    t.threadId
                  )
                }),
          }),
        ],
      }),
    ],
  })
}

// ---------------------------------------------------------------------------
// 2. Transcript Directive Card (::t3-local{id="..." alias="..."})
// ---------------------------------------------------------------------------

function DirectiveCard({ attrs, streaming }) {
  const snap = useStore()
  const targetId = attrs?.id || attrs?.threadId || ''
  const live = useMemo(() => {
    const list = snap.threads || []
    if (targetId) {
      const byId = list.find(t => t.threadId === targetId)
      if (byId) return byId
    }
    if (attrs?.alias) {
      return list.find(t => t.alias === attrs.alias)
    }
    return null
  }, [snap.threads, targetId, attrs?.alias])

  const threadId = live?.threadId || targetId
  const alias = live?.alias || attrs?.alias || displayAlias({ threadId })
  const status = live?.status || attrs?.status || (streaming ? 'running' : 'completed')
  const model = shortModel(live?.model || attrs?.model)
  const title = live?.title || attrs?.title || attrs?.preview || 'T3Agents 任务'
  const statusLabel = STATUS_LABELS[status] || status

  return jsxs('div', {
    className: 't3l-directive-card',
    children: [
      jsx(AgentAvatar, {
        provider: live || attrs,
        status,
        waitingForInput: live?.waitingForInput,
      }),
      jsxs('div', {
        className: 'flex-1 min-w-0 flex flex-col gap-1',
        children: [
          jsxs('div', {
            className: 'flex items-center gap-1.5 flex-wrap',
            children: [
              jsx('span', {
                className: 't3l-alias-badge',
                title: `@t3:${alias}`,
                children: `@t3:${abbreviate(alias, 14)}`,
              }),
              jsx('span', {
                className: 'text-[12.5px] font-medium truncate',
                style: { color: 'var(--ui-text-primary)' },
                children: title,
              }),
            ],
          }),
          jsx('div', {
            className: 'text-[11px] truncate',
            style: { color: 'var(--ui-text-quaternary)' },
            children: [
              streaming ? '输出中' : statusLabel,
              model,
            ]
              .filter(Boolean)
              .join(' · '),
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
            children: '展开对话',
          }),
          jsx('button', {
            type: 'button',
            onClick: () =>
              storeActions.mentionThread(live || { threadId, alias, title }),
            disabled: !threadId,
            className: 't3l-btn-soft',
            children: '点名',
          }),
        ],
      }),
    ],
  })
}

// ---------------------------------------------------------------------------
// 3. In-place Chat Overlay Drawer (chat.overlay)
// ---------------------------------------------------------------------------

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
      jsx('div', {
        className: 't3l-backdrop',
        style: { pointerEvents: 'auto' },
        onClick: () => storeActions.closeDrawer(),
      }),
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
// 4. Full-page Management Console (/t3agents)
// ---------------------------------------------------------------------------

function T3LocalPage() {
  const { hermesSessionId, cwd } = useHostContext()
  const snap = useStore()
  const [history, setHistory] = useState([])
  const [search, setSearch] = useState('')
  const [filterMode, setFilterMode] = useState('7') // '7' | '30' | 'all' | 'expired'
  const [creating, setCreating] = useState(false)
  const [cleaning, setCleaning] = useState(false)

  const selected = history.length > 0 ? history[history.length - 1] : null

  const exitConsole = () => {
    const target = hermesSessionId ? `/${encodeURIComponent(hermesSessionId)}` : '/'
    host.navigate(target)
  }

  useEffect(() => {
    const onKey = e => {
      if (e.key !== 'Escape' || e.defaultPrevented) return
      const tag = String(document.activeElement?.tagName || '').toUpperCase()
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || document.activeElement?.isContentEditable) return
      if (document.querySelector('[role="dialog"], [data-state="open"][data-radix-popper-content-wrapper]')) return
      if (creating) {
        setCreating(false)
        return
      }
      exitConsole()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [creating, hermesSessionId])

  const childCountByParent = useMemo(() => {
    const counts = new Map()
    for (const t of snap.threads || []) {
      if (!t || t.archived || !t.parentThreadId) continue
      counts.set(t.parentThreadId, (counts.get(t.parentThreadId) || 0) + 1)
    }
    return counts
  }, [snap.threads])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return (snap.threads || [])
      .filter(t => {
        if (t.archived || isSubagentChildThread(t)) return false
        if (filterMode === 'expired') return Boolean(t.expired)
        if (filterMode === '7') return !t.expired && (t.ageDays == null || t.ageDays <= 7)
        if (filterMode === '30') return !t.expired && (t.ageDays == null || t.ageDays <= 30)
        if (filterMode === 'all') return true
        return !t.expired
      })
      .filter(t => {
        if (!q) return true
        const hay = `${t.alias || ''} ${t.title || ''} ${t.projectName || ''} ${t.threadId || ''}`.toLowerCase()
        return hay.includes(q)
      })
      .slice()
      .sort((a, b) => new Date(b.updatedAt || b.lastActiveAt || 0) - new Date(a.updatedAt || a.lastActiveAt || 0))
  }, [snap.threads, search, filterMode])

  const groupedByProject = useMemo(() => {
    const map = new Map()
    for (const t of filtered) {
      const key = displayProjectName(t.projectName || t.workspaceRoot, '默认工作区')
      if (!map.has(key)) map.set(key, [])
      map.get(key).push(t)
    }
    return Array.from(map.entries())
  }, [filtered])

  const runningCount = useMemo(
    () => (snap.threads || []).filter(t => !t.archived && !isSubagentChildThread(t) && ACTIVE_STATUSES.has(t.status)).length,
    [snap.threads]
  )

  const handleFilterChange = next => {
    setFilterMode(next)
    if (next === '7') storeActions.setTtlDays(7)
    else if (next === '30') storeActions.setTtlDays(30)
  }

  const handleCleanup = async () => {
    if (cleaning) return
    setCleaning(true)
    try {
      await storeActions.archiveExpired(snap.ttlDays === 30 ? 30 : 7)
    } catch (e) {
      notify('error', `清理失败: ${e?.message || e}`)
    } finally {
      setCleaning(false)
    }
  }

  const showOnboarding = needsOnboarding(snap.stateInfo)

  return jsxs('div', {
    className: 't3l-page flex h-full w-full min-h-0 overflow-hidden text-[13px]',
    children: [
      // Left sidebar: project-grouped thread list
      jsxs('div', {
        className: 't3l-page-sidebar',
        children: [
          jsxs('div', {
            className: 'px-3 pt-3 pb-2.5 flex items-center gap-1.5 shrink-0 min-w-0',
            children: [
              jsx('button', {
                type: 'button',
                onClick: exitConsole,
                title: '返回主对话 (Esc)',
                className: 't3l-icon-btn shrink-0',
                children: jsx(Codicon, { name: 'arrow-left' }),
              }),
              jsx(T3AgentsIcon, { size: 16, className: 't3l-icon-themed' }),
              jsx('div', {
                className: 'font-semibold text-[14px] truncate',
                style: { color: 'var(--ui-text-primary)' },
                children: 'T3Agents',
              }),
              runningCount > 0
                ? jsx('span', {
                    className: 't3l-count-pill shrink-0',
                    'data-running': 'true',
                    children: `${runningCount}`,
                  })
                : null,
              jsx('div', { className: 'flex-1 min-w-0' }),
              jsx('button', {
                type: 'button',
                onClick: () => setCreating(true),
                className: 't3l-btn-primary shrink-0',
                style: { padding: '4px 10px', fontSize: '11.5px' },
                children: '+ 新建',
              }),
              jsx('button', {
                type: 'button',
                onClick: () => {
                  refreshThreads({ force: true })
                  refreshMeta()
                },
                title: '刷新列表',
                className: 't3l-icon-btn shrink-0',
                children: jsx(Codicon, { name: snap.loading ? 'loading' : 'refresh' }),
              }),
            ],
          }),
          jsx('div', {
            className: 'px-3.5 pb-2.5 shrink-0',
            children: jsx('input', {
              className: 't3l-input',
              placeholder: '搜索别名、标题或项目…',
              value: search,
              onChange: e => setSearch(e.target.value),
            }),
          }),
          jsxs('div', {
            className: 'px-3.5 pb-2.5 flex items-center gap-1 flex-wrap shrink-0',
            children: [
              [
                { id: '7', label: '7天' },
                { id: '30', label: '30天' },
                { id: 'all', label: '全部' },
                { id: 'expired', label: `已过期 (${snap.expiredCount || 0})` },
              ].map(f =>
                jsx(
                  'button',
                  {
                    type: 'button',
                    onClick: () => handleFilterChange(f.id),
                    className: 't3l-tab',
                    'data-active': String(filterMode === f.id),
                    children: f.label,
                  },
                  f.id
                )
              ),
              snap.expiredCount > 0 || filterMode === 'expired'
                ? jsx('button', {
                    type: 'button',
                    onClick: handleCleanup,
                    disabled: cleaning,
                    className: 'ml-auto text-[11px] hover:underline cursor-pointer',
                    style: {
                      background: 'transparent',
                      border: 'none',
                      color: 'var(--ui-red, #e06c75)',
                    },
                    children: cleaning ? '清理中…' : '清理过期',
                  })
                : null,
            ],
          }),
          jsx('div', {
            className: 't3l-scroll t3l-page-list',
            children: snap.error && !snap.loadedOnce
              ? jsx('div', {
                  className: 'px-2 py-3 text-[12px] break-words',
                  style: { color: 'var(--ui-red, #e06c75)' },
                  children: snap.error,
                })
              : !snap.loadedOnce
              ? jsx('div', {
                  className: 'px-2 py-3 text-[12px]',
                  style: { color: 'var(--ui-text-tertiary)' },
                  children: '正在连接本地 T3 服务…',
                })
              : groupedByProject.length === 0
              ? jsx('div', {
                  className: 'px-2 py-6 text-center text-[12px]',
                  style: { color: 'var(--ui-text-tertiary)' },
                  children: '暂无符合条件的 T3Agents',
                })
              : groupedByProject.map(([projName, items]) =>
                  jsxs(
                    'div',
                    {
                      className: 't3l-page-group',
                      children: [
                        jsxs('div', {
                          className: 't3l-page-group-label',
                          title: projName,
                          children: [
                            jsx('span', { className: 'truncate min-w-0', children: projName }),
                            jsx('span', { className: 'shrink-0', children: String(items.length) }),
                          ],
                        }),
                        ...items.map(t => {
                          const active = !creating && selected === t.threadId
                          const bound = isThreadBound(t, hermesSessionId)
                          const alias = displayAlias(t)
                          const subCount = childCountByParent.get(t.threadId) || 0
                          return jsxs(
                            'button',
                            {
                              type: 'button',
                              onClick: () => {
                                setCreating(false)
                                setHistory([t.threadId])
                              },
                              className: 't3l-page-row',
                              'data-active': String(active),
                              title: t.title || t.threadId,
                              children: [
                                jsxs('div', {
                                  className: 't3l-page-row-head',
                                  children: [
                                    jsx(AgentAvatar, {
                                      provider: t,
                                      status: t.status,
                                      waitingForInput: t.waitingForInput,
                                    }),
                                    jsx('span', {
                                      className: 't3l-alias-badge',
                                      children: `@t3:${abbreviate(alias, 14)}`,
                                    }),
                                    jsx('span', {
                                      className: 't3l-page-row-title',
                                      children: t.title || t.threadId,
                                    }),
                                  ],
                                }),
                                jsxs('div', {
                                  className: 't3l-page-row-meta',
                                  children: [
                                    jsx('span', { className: 't3l-page-row-model', children: shortModel(t.model) }),
                                    jsx('span', { className: 'shrink-0', children: timeAgo(t.updatedAt || t.lastActiveAt) }),
                                    subCount > 0
                                      ? jsx('span', {
                                          className: 'shrink-0',
                                          style: { color: 'var(--ui-text-quaternary)' },
                                          children: `· ${subCount} 子`,
                                        })
                                      : null,
                                    bound
                                      ? jsx('span', {
                                          className: 'shrink-0 font-medium',
                                          style: { color: 'var(--ui-accent)' },
                                          children: '已绑定',
                                        })
                                      : null,
                                  ],
                                }),
                              ],
                            },
                            t.threadId
                          )
                        }),
                      ],
                    },
                    projName
                  )
                ),
          }),
        ],
      }),

      // Right column
      jsx('div', {
        className: 'flex-1 min-w-0 min-h-0 flex flex-col',
        children: creating
          ? jsx('div', {
              className: 'p-6 max-w-xl w-full mx-auto',
              children: jsx(LaunchForm, {
                defaultWorkspace: cwd || snap.stateInfo?.defaultWorkspace || '',
                hermesSessionId,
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
                showOnboarding
                  ? jsx('div', {
                      className: 'max-w-md w-full text-left',
                      children: jsx(EnvironmentSetupCard, { stateInfo: snap.stateInfo }),
                    })
                  : null,
                jsx('div', {
                  className: 't3l-empty-mark',
                  children: jsx(T3AgentsIcon, { size: 28, className: 't3l-icon-themed opacity-85' }),
                }),
                jsx('div', {
                  className: 'text-[15px] font-semibold',
                  style: { color: 'var(--ui-text-primary)' },
                  children: 'T3Agents 控制台',
                }),
                jsx('div', {
                  className: 'text-[12.5px] max-w-md',
                  children: '按项目查看、清理和直接对话所有 T3Agents（如 Pi / Antigravity），或在主对话中通过 @t3:别名 点名复用。',
                }),
                jsxs('div', {
                  className: 'flex items-center gap-2',
                  children: [
                    jsx('button', {
                      type: 'button',
                      onClick: () => setCreating(true),
                      className: 't3l-btn-primary',
                      children: '+ 新建 T3Agents',
                    }),
                    jsx('button', {
                      type: 'button',
                      onClick: exitConsole,
                      className: 't3l-btn-soft',
                      style: { padding: '5px 12px', fontSize: '12px' },
                      children: '返回主对话',
                    }),
                  ],
                }),
              ],
            }),
      }),
    ],
  })
}

// ---------------------------------------------------------------------------
// Plugin Registration
// ---------------------------------------------------------------------------

export default {
  id: 't3agents',
  name: 'T3Agents',
  description: '在 Hermes Desktop 主对话中直接点名、派发、查看与同步本地 T3 Code CLI 子 Agent（Pi / Antigravity 等）',
  register(ctx) {
    CTX = ctx
    const styleEl = injectStyles()
    ensurePolling()

    ctx.onDispose?.(() => {
      styleEl?.remove?.()
      stopPolling()
    })

    ctx.register({
      id: 'composer-middleware',
      area: 'composer.middleware',
      data: {
        handler: handleComposerMiddleware,
      },
    })

    ctx.register({
      id: 'composer-at',
      area: 'composer.atCompletions',
      data: {
        provide: buildAtCompletions,
      },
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

    // 兼容旧历史消息中的 ::t3-local 卡片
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
        label: '打开 T3Agents 控制台',
        keywords: ['T3Agents', 't3agents', 't3', 'local', 'subagent', 'pi', '子agent'],
        run: () => host.navigate('/t3agents'),
      },
    })
  },
}
