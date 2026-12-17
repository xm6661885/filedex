// Hash router: #search?q=…  #files?cat=Pictures&tag=a&page=2&open=12  #tags  #settings/llm  #agent
// Preview/edit state lives in the hash too, so Back closes them.

import { signal } from '@preact/signals'

export type View = 'search' | 'dashboard' | 'files' | 'tags' | 'settings' | 'agent'
const VIEWS: View[] = ['search', 'dashboard', 'files', 'tags', 'settings', 'agent']

export interface Route { view: View; sub: string; params: URLSearchParams }

function parse(): Route {
  const h = location.hash.slice(1)
  const [path, q] = h.split('?')
  const [v, ...sub] = decodeURIComponent(path || '').split('/')
  return { view: (VIEWS as string[]).includes(v) ? (v as View) : 'search', sub: sub.join('/'), params: new URLSearchParams(q || '') }
}

export const route = signal<Route>(parse())
window.addEventListener('hashchange', () => { route.value = parse() })

export function href(view: View, params?: Record<string, any> | URLSearchParams, sub = '') {
  const p = params instanceof URLSearchParams ? params : new URLSearchParams()
  if (!(params instanceof URLSearchParams)) {
    for (const [k, v] of Object.entries(params || {})) {
      if (v == null || v === '' || v === false) continue
      if (Array.isArray(v)) v.forEach((x) => p.append(k, String(x)))
      else p.set(k, v === true ? '1' : String(v))
    }
  }
  const s = p.toString()
  return '#' + view + (sub ? '/' + sub : '') + (s ? '?' + s : '')
}

export function go(h: string, replace = false) {
  if (location.hash === h) { route.value = parse(); return }
  if (replace) { history.replaceState(null, '', h); route.value = parse() } else location.hash = h
}

/** Patch the current route's query params (null/'' removes a key). */
export function setParams(patch: Record<string, any>, replace = false) {
  const r = route.value
  const p = new URLSearchParams(r.params)
  for (const [k, v] of Object.entries(patch)) {
    p.delete(k)
    if (v == null || v === '' || v === false) continue
    if (Array.isArray(v)) v.forEach((x) => p.append(k, String(x)))
    else p.set(k, v === true ? '1' : String(v))
  }
  go(href(r.view, p, r.sub), replace)
}
