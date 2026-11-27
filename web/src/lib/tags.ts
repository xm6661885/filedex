// Tag tree data + tag mutations shared by the sidebar, Tags page and file editor.

import { signal } from '@preact/signals'
import { useEffect, useState } from 'preact/hooks'
import { get, post } from './api'
import { go, route, setParams } from './router'
import { act, bumpFiles, bumpTags, favTags, filesVer, refreshVer, tagNames, tagsVer } from './store'
import type { TagTree } from './types'
import { leaf, parentOf } from './util'

/** One level of the tag tree, refetched whenever tags or files change (trash/move/upload change counts too). */
export function useTree(parent: string | null, on = true) {
  const [t, setT] = useState<TagTree | null>(null)
  const [err, setErr] = useState('')
  const v = `${tagsVer.value}.${filesVer.value}.${refreshVer.value}`
  useEffect(() => {
    if (!on) return
    const ac = new AbortController()
    get<TagTree>('/api/tags/tree', parent ? { parent } : {}, { signal: ac.signal, quiet: true })
      .then((r) => { setT(r); setErr('') })
      .catch((e) => { if (e.name !== 'AbortError') setErr(e.message) })
    return () => ac.abort()
  }, [parent, v, on])
  return { tree: t, err }
}

export const openTags = signal<Set<string>>(new Set(JSON.parse(localStorage.getItem('fdx_open') || '[]')))
export function toggleOpen(name: string, on?: boolean) {
  const s = new Set(openTags.value)
  if (on ?? !s.has(name)) s.add(name); else s.delete(name)
  openTags.value = s
  localStorage.setItem('fdx_open', JSON.stringify([...s]))
}

const exists = (name: string) => tagNames.value.some((t) => t.name.toLowerCase() === name.toLowerCase())

/** After a tag is renamed/moved, keep the current Files view pointing at it. */
function follow(oldName: string, newName: string) {
  const r = route.value
  if (r.view !== 'files') return
  const map = (t: string) => (t === oldName ? newName : t.startsWith(oldName + '/') ? newName + t.slice(oldName.length) : t)
  const tags = r.params.getAll('tag'), direct = r.params.get('direct')
  if (tags.some((t) => map(t) !== t) || (direct && map(direct) !== direct)) setParams({ tag: tags.map(map), direct: direct ? map(direct) : null }, true)
}

export async function renameTag(from: string, to: string, confirmMerge: (msg: string) => Promise<boolean>) {
  if (!to || to === from) return false
  if (to.toLowerCase().startsWith(from.toLowerCase() + '/')) { await act('', async () => { throw new Error("A tag can't move inside itself") }); return false }
  if (exists(to) && to.toLowerCase() !== from.toLowerCase() && !(await confirmMerge(`"${to}" already exists. Merge "${from}" into it? Files keep both sets of tags.`))) return false
  const r = await act('Renaming tag', () => post('/api/tags/rename', { from, to }), `Renamed to ${to}`)
  if (!r) return false
  follow(from, to); bumpTags(); bumpFiles()
  return true
}

export async function moveTag(name: string, parent: string, confirmMerge: (msg: string) => Promise<boolean>) {
  const target = parent ? parent + '/' + leaf(name) : leaf(name)
  if (target === name) return name
  if (parent && (parent === name || parent.startsWith(name + '/'))) { await act('', async () => { throw new Error("A tag can't move inside itself") }); return null }
  if (exists(target) && !(await confirmMerge(`"${target}" already exists. Merge "${name}" into it?`))) return null
  const r = await act('Moving tag', () => post<{ name: string }>('/api/tags/move', { name, parent }), parent ? `Moved under ${parent}` : 'Moved to top level')
  if (!r) return null
  follow(name, r.name); bumpTags()
  return r.name
}

/** Drop `name` before/after `target` among `siblings` (names under the same parent, in display order). */
export async function placeTag(name: string, target: string, where: 'before' | 'after', siblings: string[], confirmMerge: (m: string) => Promise<boolean>) {
  const par = parentOf(target)
  let cur = name
  if (parentOf(name) !== par) {
    const moved = await moveTag(name, par, confirmMerge)
    if (!moved) return
    cur = moved
  }
  const list = siblings.filter((s) => s !== name && s !== cur)
  const i = list.indexOf(target)
  list.splice(where === 'before' ? i : i + 1, 0, cur)
  if (await act('Saving order', () => post('/api/tags/reorder', { names: list }))) bumpTags()
}

/** Drag target zone on a tag row: thin top/bottom bands reorder, the wide middle nests. */
export type Zone = 'before' | 'after' | 'inside'
export function zoneAt(e: DragEvent, el: HTMLElement): Zone {
  const b = el.getBoundingClientRect(), y = (e.clientY - b.top) / b.height
  return y < 0.22 ? 'before' : y > 0.78 ? 'after' : 'inside'
}
export const zoneHint = (z: Zone, target: string) => z === 'inside' ? `Nest under ${leaf(target)}` : z === 'before' ? `Above ${leaf(target)}` : `Below ${leaf(target)}`

/** Outliner-style moves (menu / keyboard, and the only way on touch screens). */
export function shiftTag(name: string, dir: -1 | 1, siblings: string[]) {
  const i = siblings.indexOf(name), j = i + dir
  if (i < 0 || j < 0 || j >= siblings.length) return
  const list = siblings.slice(); list.splice(i, 1); list.splice(j, 0, name)
  act('Saving order', () => post('/api/tags/reorder', { names: list })).then((r) => r && bumpTags())
}
export async function indentTag(name: string, siblings: string[], confirmMerge: (m: string) => Promise<boolean>) {
  const prev = siblings[siblings.indexOf(name) - 1]
  if (prev && await moveTag(name, prev, confirmMerge)) toggleOpen(prev, true)
}
export const outdentTag = (name: string, confirmMerge: (m: string) => Promise<boolean>) => {
  const par = parentOf(name)
  if (par) moveTag(name, parentOf(par), confirmMerge)
}

/** Long-press (touch) -> fn(x, y). Suppresses the click that follows, and the native callout. */
export function longPress(fn: (x: number, y: number) => void, ms = 480) {
  let t = 0, fired = false, x0 = 0, y0 = 0
  const clear = () => { clearTimeout(t); t = 0 }
  return {
    onTouchStart: (e: TouchEvent) => {
      fired = false; const p = e.touches[0]; x0 = p.clientX; y0 = p.clientY
      t = window.setTimeout(() => { fired = true; navigator.vibrate?.(12); fn(x0, y0) }, ms)
    },
    onTouchMove: (e: TouchEvent) => { const p = e.touches[0]; if (Math.abs(p.clientX - x0) + Math.abs(p.clientY - y0) > 10) clear() },
    onTouchEnd: (e: TouchEvent) => { clear(); if (fired) e.preventDefault() },
    onTouchCancel: clear,
    onClickCapture: (e: MouseEvent) => { if (fired) { fired = false; e.preventDefault(); e.stopPropagation() } },
  }
}
export const touchUI = () => matchMedia('(hover: none)').matches

export async function setHidden(name: string, hidden: boolean) {
  if (await act(hidden ? 'Hiding' : 'Showing', () => post('/api/tags/meta', { name, hidden }), hidden ? `${leaf(name)} hidden from the sidebar` : `${leaf(name)} shown in the sidebar`)) bumpTags()
}

// ---------- favorites (offered first on a file's edit page and in tag autocomplete)
export async function saveFavorites(names: string[], done?: string) {
  if (await act('Saving favorites', () => post('/api/tags/favorites', { tags: names }), done)) bumpTags()
}
export const isFav = (name: string) => favTags.value.some((t) => t.name.toLowerCase() === name.toLowerCase())
export function toggleFav(name: string) {
  const cur = favTags.value.map((t) => t.name)
  return isFav(name) ? saveFavorites(cur.filter((t) => t.toLowerCase() !== name.toLowerCase()), `${leaf(name)} removed from favorites`)
    : saveFavorites([...cur, name], `${leaf(name)} added to favorites`)
}

export async function deleteTag(name: string) {
  const r = await act('Deleting tag', () => post<{ files: number }>('/api/tags/delete', { name }), (r) => `Removed ${name} from ${r.files} files`)
  if (!r) return
  const p = route.value.params
  if (p.getAll('tag').some((t) => t === name || t.startsWith(name + '/')) || p.get('direct') === name) go('#files', true)
  bumpTags(); bumpFiles()
}

export async function tagFiles(ids: number[], add: string[], remove: string[] = []) {
  const out = { added: 0, removed: 0, kept: 0 }
  if (add.length) out.added = (await post('/api/tags/add', { ids, tags: add })).added
  if (remove.length) { const x = await post('/api/tags/remove', { ids, tags: remove }); out.removed = x.removed; out.kept = x.kept_by_rules }
  bumpTags()
  return out
}
