// Upload queue: always into Inbox (folders keep their relative layout there). Two at a time,
// per-file progress, live speed/ETA, cancel, retry. The server waits for a running scan/move itself;
// a 409 (still busy after that, e.g. a long sync) backs off and retries. Name clashes get "name (2).ext".

import { signal } from '@preact/signals'
import { authed, bumpFiles, status, toast } from './store'
import { go, href } from './router'

export interface Up {
  id: number
  file: File
  dir: string
  state: 'queued' | 'uploading' | 'done' | 'error' | 'cancelled' | 'waiting'
  loaded: number
  error?: string
  xhr?: XMLHttpRequest
  tries: number
  savedAs?: string // final name when the Inbox already had one with this name
  tags: string[] // folder uploads: tags for the top folder (inherited by its contents)
  after?: string // folder uploads: '' = stay in Inbox, category name or 'split' = file it once all its files are in
}
/** Folder upload choices from the dialog (null = cancelled). */
export interface FolderPlan { tags: string[]; after: string }
export type FolderInfo = { name: string; files: number; bytes: number; hidden: number }

export const uploads = signal<Up[]>([])
export const upOpen = signal(false)
export const upSpeed = signal(0) // bytes/s across active uploads (smoothed)

const MAX = 2
let seq = 0
let samples: { t: number; b: number }[] = []
let sentTotal = 0

const set = (u: Up, patch: Partial<Up>) => {
  Object.assign(u, patch)
  uploads.value = [...uploads.value]
}

// Set by the app: asks for tags when a batch contains folders. null = cancelled.
export const folderTags: { ask: (folders: FolderInfo[]) => Promise<FolderPlan | null> } = { ask: async () => ({ tags: [], after: '' }) }

export async function enqueue(items: { file: File; dir: string }[]) {
  if (status.value?.storage_available === false) {
    toast('Storage is disconnected — cannot upload right now', 'error')
    return
  }
  const hiddenOf = (x: { file: File; dir: string }) => x.file.name.startsWith('.') || x.dir.split('/').some((s) => s.startsWith('.'))
  const ok = items.filter((x) => !hiddenOf(x))
  if (!ok.length) { toast(items.length ? `Nothing to upload: all ${items.length} files are hidden (name starts with .)` : 'No files to upload'); return }
  const info = new Map<string, FolderInfo>()
  for (const x of items) {
    if (!x.dir) continue
    const top = x.dir.split('/')[0], f = info.get(top) || { name: top, files: 0, bytes: 0, hidden: 0 }
    if (hiddenOf(x)) f.hidden++; else { f.files++; f.bytes += x.file.size }
    info.set(top, f)
  }
  const folders = [...info.values()].filter((f) => f.files)
  const plan = folders.length ? await folderTags.ask(folders) : { tags: [], after: '' }
  if (plan === null) return
  // earlier rows (running, finished, failed) stay until the user clears them
  uploads.value = [...uploads.value, ...ok.map((x) => ({ id: ++seq, file: x.file, dir: x.dir, state: 'queued' as const, loaded: 0, tries: 0,
    tags: x.dir ? plan.tags : [], after: x.dir ? plan.after : undefined }))]
  upOpen.value = true
  pump()
}

function pump() {
  const list = uploads.value
  let active = list.filter((u) => u.state === 'uploading').length
  for (const u of list) {
    if (active >= MAX) break
    if (u.state === 'queued') { active++; start(u) }
  }
  if (!list.some((u) => u.state === 'queued' || u.state === 'uploading' || u.state === 'waiting')) finished()
}

function start(u: Up) {
  const p = new URLSearchParams({ name: u.file.name })
  if (u.dir) p.set('dir', u.dir)
  for (const t of u.tags) p.append('tag', t)
  const x = new XMLHttpRequest()
  x.open('POST', '/api/upload?' + p)
  x.setRequestHeader('Content-Type', 'application/octet-stream')
  let last = 0
  x.upload.onprogress = (e) => {
    sentTotal += e.loaded - last; last = e.loaded
    sample()
    set(u, { loaded: e.loaded })
  }
  x.onload = () => {
    if (x.status === 401) { authed.value = false; set(u, { state: 'error', error: 'Signed out' }); return pump() }
    if (x.status === 409 && u.tries < 30) {  // a scan or bulk move is still running: wait and retry
      set(u, { state: 'waiting', loaded: 0, tries: u.tries + 1, error: 'Waiting for a sync or move to finish…' })
      setTimeout(() => { if (u.state === 'waiting') { set(u, { state: 'queued' }); pump() } }, 5000)
      return pump()
    }
    if (x.status >= 300) {
      let err = 'HTTP ' + x.status
      try { err = JSON.parse(x.responseText).error || err } catch { /* not json */ }
      set(u, { state: 'error', error: err })
    } else {
      let saved: string | undefined
      try { const r = JSON.parse(x.responseText); if (r.renamed) saved = String(r.path).split('/').pop() } catch { /* ignore */ }
      set(u, { state: 'done', loaded: u.file.size, error: undefined, savedAs: saved })
    }
    pump()
  }
  x.onerror = () => { set(u, { state: 'error', error: 'Network error' }); pump() }
  x.onabort = () => { set(u, { state: 'cancelled' }); pump() }
  set(u, { state: 'uploading', loaded: 0, xhr: x, error: undefined })
  x.send(u.file)
}

function sample() {
  const now = performance.now()
  samples.push({ t: now, b: sentTotal })
  while (samples.length > 2 && now - samples[0].t > 4000) samples.shift()
  const a = samples[0], z = samples[samples.length - 1]
  upSpeed.value = z.t > a.t ? ((z.b - a.b) * 1000) / (z.t - a.t) : 0
}

export function cancel(u: Up) {
  if (u.state === 'uploading') u.xhr?.abort()
  else if (u.state === 'queued' || u.state === 'waiting') { set(u, { state: 'cancelled' }); pump() }
}
export function cancelAll() { uploads.value.forEach(cancel) }
export function retry(u: Up) { set(u, { state: 'queued', tries: 0, loaded: 0, error: undefined }); pump() }
export function retryFailed() { uploads.value.filter((u) => u.state === 'error').forEach((u) => set(u, { state: 'queued', tries: 0, loaded: 0 })); pump() }
export function clearDone() { uploads.value = uploads.value.filter((u) => u.state !== 'done' && u.state !== 'cancelled') ; if (!uploads.value.length) upOpen.value = false }

export const busy = () => uploads.value.some((u) => u.state === 'uploading' || u.state === 'queued' || u.state === 'waiting')
window.addEventListener('beforeunload', (e) => { if (busy()) { e.preventDefault(); e.returnValue = '' } })

const reported = new Set<number>()
let lastFailed = 0
/** Runs when no upload is active: files each fully uploaded folder per its plan. Set by App. */
export const folderDone: { run: (top: string, after: string) => Promise<void> } = { run: async () => {} }
const settled = new Set<string>()
function finished() {
  samples = []; upSpeed.value = 0
  const tops = new Map<string, Up[]>()
  for (const u of uploads.value) if (u.dir && u.state !== 'cancelled') { const t = u.dir.split('/')[0]; tops.set(t, [...(tops.get(t) || []), u]) }
  for (const [t, us] of tops) {
    const key = t + ':' + us[0].id
    if (settled.has(key) || us.some((u) => u.state !== 'done')) continue
    settled.add(key)
    folderDone.run(t, us[0].after || '')
  }
  // the list accumulates across batches, so report only files not announced yet
  const list = uploads.value
  const fresh = list.filter((u) => u.state === 'done' && !reported.has(u.id))
  const done = fresh.length
  const failed = list.filter((u) => u.state === 'error').length
  const renamed = fresh.filter((u) => u.savedAs).length
  if (!done && failed === lastFailed) return
  fresh.forEach((u) => reported.add(u.id))
  lastFailed = failed
  bumpFiles()
  if (done) toast(`Uploaded ${done} file${done === 1 ? '' : 's'} to Inbox` + (renamed ? `, ${renamed} renamed (name already taken)` : '') + (failed ? `, ${failed} failed` : ''), failed ? 'error' : 'ok',
    { action: { label: 'Open Inbox', fn: () => go(href('files', { cat: 'Inbox' })) } })
  else if (failed) toast(`${failed} upload${failed === 1 ? '' : 's'} failed`, 'error')
}

// ---------- folder drops: walk FileSystemEntry trees (readEntries returns batches of ~100)
async function walk(entry: any, dir: string, out: { file: File; dir: string }[]) {
  if (entry.isFile) { out.push({ file: await new Promise<File>((ok, no) => entry.file(ok, no)), dir }); return }
  if (!entry.isDirectory || entry.name.startsWith('.')) return
  const sub = dir ? dir + '/' + entry.name : entry.name
  const rd = entry.createReader()
  for (;;) {
    const batch: any[] = await new Promise((ok, no) => rd.readEntries(ok, no))
    if (!batch.length) break
    for (const e of batch) await walk(e, sub, out)
  }
}
export async function fromDrop(dt: DataTransfer) {
  const ents = [...dt.items].map((i) => (i as any).webkitGetAsEntry?.()).filter(Boolean)
  if (!ents.length) return enqueue([...dt.files].map((file) => ({ file, dir: '' })))
  const out: { file: File; dir: string }[] = []
  for (const e of ents) await walk(e, '', out)
  enqueue(out)
}
export function fromPicker(files: FileList | null, folder: boolean) {
  const fs = [...(files || [])]
  enqueue(fs.map((file) => ({ file, dir: folder ? ((file as any).webkitRelativePath || file.name).split('/').slice(0, -1).join('/') : '' })))
}
