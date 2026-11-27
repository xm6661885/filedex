// Global state (signals). Data versions are bumped after mutations so every view that shows
// that data refetches: that's how the editor, list and sidebar stay in sync.

import { signal } from '@preact/signals'
import { get } from './api'
import type { FavTag, Status, StorageInfo, TagListItem } from './types'

export const authed = signal<boolean | null>(null)
export const inflight = signal(0)             // running API requests (top progress bar)
export const status = signal<Status | null>(null)
export const storageInfo = signal<StorageInfo | null>(null)
export const tagNames = signal<TagListItem[]>([])
export const favTags = signal<FavTag[]>([])   // favorite tags in their saved order (offered first when tagging)

export const tagsVer = signal(0)   // tag tree / file tags changed
export const filesVer = signal(0)  // files moved / renamed / uploaded / deleted
export const refreshVer = signal(0) // user pressed refresh

export function bumpTags() { tagsVer.value++; loadTagNames() }
export function bumpFiles() { filesVer.value++; loadStorage() }
export function refreshAll() { refreshVer.value++; bumpFiles(); bumpTags(); pollStatus() }

export async function loadStorage() {
  try { storageInfo.value = await get<StorageInfo>('/api/storage', undefined, { quiet: true }) } catch { /* shown elsewhere */ }
}
export async function loadTagNames() {
  try {
    const [names, favs] = await Promise.all([get<TagListItem[]>('/api/tags', { limit: 5000 }, { quiet: true }), get<FavTag[]>('/api/tags/favorites', undefined, { quiet: true })])
    tagNames.value = names; favTags.value = favs
  } catch { /* ignore */ }
}

// ---------- toasts
export interface Toast { id: number; text: string; kind: 'info' | 'error' | 'ok'; action?: { label: string; fn: () => void } }
export const toasts = signal<Toast[]>([])
let seq = 0
export function toast(text: string, kind: Toast['kind'] = 'info', opt: { action?: Toast['action']; ms?: number } = {}) {
  const id = ++seq
  toasts.value = [...toasts.value, { id, text, kind, action: opt.action }].slice(-4)
  setTimeout(() => dismiss(id), opt.ms ?? (opt.action ? 8000 : kind === 'error' ? 6000 : 3200))
  return id
}
export function dismiss(id: number) { toasts.value = toasts.value.filter((t) => t.id !== id) }
export function toastError(e: unknown) {
  if ((e as Error)?.name === 'AbortError') return
  toast(e instanceof Error ? e.message : String(e), 'error')
}

/** Run a mutation with a "working" toast that turns into success/error: visible feedback on slow links. */
export async function act<T>(label: string, fn: () => Promise<T>, done?: string | ((r: T) => string)): Promise<T | undefined> {
  let busyToast = 0
  const t = setTimeout(() => { busyToast = toast(label + '…', 'info', { ms: 60000 }) }, 300)
  try {
    const r = await fn()
    if (done) toast(typeof done === 'function' ? done(r) : done, 'ok')
    return r
  } catch (e) {
    toastError(e)
    return undefined
  } finally {
    clearTimeout(t)
    if (busyToast) dismiss(busyToast)
  }
}

// ---------- status polling (job chip, extraction progress, soft refresh when extraction moves)
let timer: number | undefined
let lastPending: number | null = null
export async function pollStatus() {
  clearTimeout(timer)
  if (!authed.value || document.hidden) return
  try {
    const s = await get<Status>('/api/status', undefined, { quiet: true })
    if (lastPending != null && s.pending < lastPending) filesVer.value++
    lastPending = s.pending
    status.value = s
  } catch { /* offline */ }
  timer = window.setTimeout(pollStatus, status.value?.busy ? 3000 : 10000)
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) pollStatus() })
