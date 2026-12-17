// JSON API helpers. Every request bumps `inflight` (drives the top progress bar); a 401 flips to login.

import { authed, inflight } from './store'

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message) }
}

export type Q = Record<string, string | number | boolean | null | undefined | (string | number)[]>

export function qs(q?: Q) {
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(q || {})) {
    if (v == null || v === '' || v === false) continue
    if (Array.isArray(v)) v.forEach((x) => p.append(k, String(x)))
    else p.set(k, v === true ? '1' : String(v))
  }
  const s = p.toString()
  return s ? '?' + s : ''
}

async function request<T>(method: string, path: string, body?: unknown, signal?: AbortSignal, quiet = false): Promise<T> {
  const init: RequestInit = { method, credentials: 'same-origin', signal, headers: {} }
  if (body !== undefined) {
    init.body = JSON.stringify(body)
    ;(init.headers as Record<string, string>)['Content-Type'] = 'application/json'
  }
  if (!quiet) inflight.value++
  let res: Response
  try {
    res = await fetch(path, init)
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new ApiError(0, 'Network error. Check your connection.')
  } finally {
    if (!quiet) inflight.value--
  }
  if (res.status === 401 && path !== '/api/login') authed.value = false
  const ct = res.headers.get('content-type') || ''
  const data: any = ct.includes('json') ? await res.json().catch(() => ({})) : { error: (await res.text()).slice(0, 200) }
  if (!res.ok) throw new ApiError(res.status, data?.error || `Request failed (${res.status})`)
  return data as T
}

export const get = <T = any>(path: string, q?: Q, opt: { signal?: AbortSignal; quiet?: boolean } = {}) =>
  request<T>('GET', path + qs(q), undefined, opt.signal, opt.quiet)
export const post = <T = any>(path: string, body: unknown = {}) => request<T>('POST', path, body)

/** Streaming search (NDJSON): emits stage labels while waiting on the model/vector DB without triggering TopProgress. */
export async function streamSearch<T = any>(q: Q, onStage: (stage: string, label: string) => void, signal?: AbortSignal): Promise<T> {
  let res: Response
  try {
    res = await fetch('/api/search' + qs({ ...q, stream: 1 }), { credentials: 'same-origin', signal })
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new ApiError(0, 'Network error. Check your connection.')
  }
  if (res.status === 401) authed.value = false
  if (!res.ok) {
    const data: any = await res.json().catch(() => ({}))
    throw new ApiError(res.status, data?.error || `Request failed (${res.status})`)
  }
  const reader = res.body?.getReader()
  if (!reader) return (await res.json()) as T
  const dec = new TextDecoder()
  let buf = ''
  let result: T | null = null
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buf += dec.decode(value, { stream: true })
    let nl: number
    while ((nl = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, nl).trim()
      buf = buf.slice(nl + 1)
      if (!line) continue
      const ev = JSON.parse(line)
      if (ev.error) throw new ApiError(400, ev.error)
      if (ev.stage && ev.label) onStage(ev.stage, ev.label)
      if (ev.done) result = ev as T
    }
  }
  if (result === null) throw new ApiError(500, 'Search stream ended unexpectedly')
  return result
}

export const fileUrl = (id: number, inline = false) => `/api/file?id=${id}${inline ? '&inline=1' : ''}`
export const thumbUrl = (id: number, size = 320) => `/api/thumb?id=${id}&size=${size}`
