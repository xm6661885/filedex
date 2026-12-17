// Chip-style tag editor shared by the file edit page, the preview's details panel and the bulk /
// Inbox / folder-upload dialogs. Tags are chips inside one box (click a chip to edit or extend it
// in place); the panel under it shows favorites and recent tags, matches while typing, or the whole
// tree ("Browse all tags": clicking a parent expands it, explicit Add adds it). Enter / Tab / comma
// commit and never submit a dialog (Ctrl/⌘+Enter does, when onSubmit is given).

import { useEffect, useMemo, useRef, useState } from 'preact/hooks'
import { act, favTags, tagNames, toast } from '../lib/store'
import { tagFiles } from '../lib/tags'
import type { FileDetail, TagListItem } from '../lib/types'
import { cls, leaf, parentOf, srcLabel } from '../lib/util'
import * as Ic from './icons'

export interface TagTreeNode {
  name: string
  full: string
  children: TagTreeNode[]
  count: number
  ord: number
  hidden: boolean
}

function cmpNodes(a: TagTreeNode, b: TagTreeNode): number {
  if (a.hidden !== b.hidden) return a.hidden ? 1 : -1
  const ao = a.ord || 0, bo = b.ord || 0
  if ((ao === 0) !== (bo === 0)) return ao === 0 ? 1 : -1
  if (ao !== bo) return ao - bo
  if (b.count !== a.count) return b.count - a.count
  const al = a.full.toLowerCase(), bl = b.full.toLowerCase()
  return al < bl ? -1 : al > bl ? 1 : 0
}

function buildTree(tags: TagListItem[]): TagTreeNode[] {
  const roots: TagTreeNode[] = []
  const byFull = new Map<string, TagTreeNode>()
  const sorted = [...tags].sort((a, b) => a.name.length - b.name.length)
  for (const tag of sorted) {
    const parts = tag.name.split('/')
    const node: TagTreeNode = {
      name: parts[parts.length - 1],
      full: tag.name,
      children: [],
      count: tag.count,
      ord: tag.ord || 0,
      hidden: !!tag.hidden,
    }
    byFull.set(tag.name, node)
    const parent = parts.length > 1 ? byFull.get(parts.slice(0, -1).join('/')) : undefined
    ;(parent ? parent.children : roots).push(node)
  }
  const sortTree = (nodes: TagTreeNode[]) => {
    nodes.sort(cmpNodes)
    for (const n of nodes) if (n.children.length) sortTree(n.children)
  }
  sortTree(roots)
  return roots
}

export interface Chip {
  tag: string
  n?: number            // bulk: how many of the files carry it
  auto?: boolean        // kept by a rule: can't be removed here
  state?: 'add' | 'rm'  // staged change (dialogs)
  title?: string
}

const low = (s: string) => s.toLowerCase()
/** The stored spelling of a tag typed in any case. */
const canon = (t: string) => { const l = low(t); return tagNames.value.find((x) => low(x.name) === l)?.name || t }

function TagLabel({ tag, q }: { tag: string; q?: string }) {
  const par = parentOf(tag), lf = leaf(tag)
  const hl = (s: string) => {
    if (!q) return s
    const i = low(s).indexOf(q)
    return i < 0 ? s : <>{s.slice(0, i)}<mark>{s.slice(i, i + q.length)}</mark>{s.slice(i + q.length)}</>
  }
  return <span class="te-lbl">{par && <span class="tg-par">{hl(par + '/')}</span>}{hl(lf)}</span>
}

export function TagEditor({ chips, total, onAdd, onRemove, onReplace, onSubmit, onTag, compact, autoFocus, placeholder = 'Add a tag…' }:
  { chips: Chip[]; total?: number; onAdd: (t: string) => void; onRemove: (t: string) => void; onReplace?: (oldTag: string, newTag: string) => void
    onSubmit?: () => void; onTag?: (t: string) => void; compact?: boolean; autoFocus?: boolean; placeholder?: string }) {
  const [text, setText] = useState('')
  const [editing, setEditing] = useState<string | null>(null)
  const [hi, setHi] = useState(0)
  const [browse, setBrowse] = useState(false)
  const [focus, setFocus] = useState(false)
  const inp = useRef<HTMLInputElement>(null)
  const root = useRef<HTMLDivElement>(null)
  const list = useRef<HTMLDivElement>(null)
  useEffect(() => { if (autoFocus) inp.current?.focus({ preventScroll: true }) }, [])
  // If the chip being edited disappears externally, exit edit mode cleanly
  useEffect(() => {
    if (editing && !chips.some((c) => low(c.tag) === low(editing))) { setEditing(null); setText('') }
  }, [chips, editing])

  // tags not worth offering: already on every file, or staged to be added
  const have = new Set(chips.filter((c) => c.state === 'add' || (c.state !== 'rm' && (total == null || c.n == null || c.n >= total))).map((c) => low(c.tag)))
  const q = text.trim().toLowerCase()
  const opts = useMemo(() => {
    if (!q) return []
    const m = tagNames.value.filter((t) => low(t.name).includes(q) && !have.has(low(t.name)))
    const score = (n: string) => (low(n) === q ? 0 : low(leaf(n)) === q ? 1 : low(leaf(n)).startsWith(q) ? 2 : low(n).startsWith(q) ? 3 : 4)
    m.sort((a, b) => score(a.name) - score(b.name) || (a.fav || 1e9) - (b.fav || 1e9) || b.count - a.count)
    const rows: { name: string; count?: number; fav?: boolean; create?: boolean }[] = m.slice(0, 40).map((t) => ({ name: t.name, count: t.count, fav: !!t.fav }))
    const cleaned = text.trim().replace(/^\/+|\/+$/g, '')
    const cl = cleaned.toLowerCase()
    const exact = !cl || tagNames.value.some((t) => low(t.name) === cl) || have.has(cl)
    if (!exact) {
      // "create" goes after exact leaf matches (typing "AI" offers Pictures/AI first), before the rest
      const at = rows.findIndex((r) => score(r.name) > 1)
      rows.splice(at < 0 ? rows.length : at, 0, { name: cleaned, create: true })
    }
    return rows
  }, [q, text, tagNames.value, chips])
  useEffect(() => { list.current?.querySelector('.hi')?.scrollIntoView({ block: 'nearest' }) }, [hi])

  const focusEnd = (val: string) => {
    setTimeout(() => {
      const el = inp.current
      if (!el) return
      el.focus({ preventScroll: true })
      el.setSelectionRange(val.length, val.length)
    }, 0)
  }

  const startEdit = (tag: string) => {
    if (editing && low(editing) === low(tag)) { setEditing(null); setText(''); return }
    setEditing(tag)
    setText(tag)
    setBrowse(false)
    setHi(0)
    focusEnd(tag)
  }

  const cancelEdit = () => { setEditing(null); setText(''); setHi(0) }

  const doReplace = (oldTag: string, nextTag: string) => {
    if (onReplace) onReplace(oldTag, nextTag)
    else { onRemove(oldTag); onAdd(nextTag) }
  }

  const commit = (name: string) => {
    const t = name.trim().replace(/^\/+|\/+$/g, '')
    if (editing) {
      if (t && low(t) !== low(editing)) doReplace(editing, canon(t))
      setEditing(null); setText(''); setHi(0)
      return
    }
    if (t) onAdd(canon(t))
    setText(''); setHi(0)
  }

  const onInput = (v: string) => {
    // a comma (or a pasted list) commits everything before it (unless currently editing a single chip)
    if (!editing && /[,，]/.test(v)) {
      const parts = v.split(/[,，]/)
      parts.slice(0, -1).forEach((p) => p.trim() && onAdd(canon(p.trim())))
      v = parts[parts.length - 1]
    }
    setText(v); setHi(0)
  }

  const key = (e: KeyboardEvent) => {
    if (e.isComposing || e.keyCode === 229) return  // IME: Enter picks the candidate, nothing else
    if (e.key === 'Enter') {
      e.preventDefault()
      if (e.ctrlKey || e.metaKey) { if (q) commit(opts[hi]?.name || text); onSubmit?.(); return }
      if (q) commit(opts[hi]?.name || text)
      else if (editing) cancelEdit()
    } else if (e.key === 'Tab' && q && opts[hi]) { e.preventDefault(); commit(opts[hi].name) }
    else if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && opts.length) {
      e.preventDefault(); setHi((hi + (e.key === 'ArrowDown' ? 1 : opts.length - 1)) % opts.length)
    } else if (e.key === 'Backspace' && !text) {
      if (editing) { cancelEdit(); return }
      const last = [...chips].reverse().find((c) => c.state === 'add')
      if (last) onRemove(last.tag)
    } else if (e.key === 'Escape') {
      if (editing) { e.stopPropagation(); cancelEdit() }
      else if (text) { e.stopPropagation(); setText('') }
      else if (browse) { e.stopPropagation(); setBrowse(false) }
      else if (!root.current?.closest('.modal')) { e.stopPropagation(); inp.current?.blur() }
    }
  }

  const showPanel = !compact || focus || !!text || !!editing
  const favs = favTags.value.filter((t) => !have.has(low(t.name)))
  const favSet = new Set(favTags.value.map((t) => low(t.name)))
  const recent = useMemo(
    () => [...tagNames.value]
      .filter((t) => !have.has(low(t.name)) && !favSet.has(low(t.name)))
      .sort((a, b) => (b.last_used || 0) - (a.last_used || 0) || b.count - a.count)
      .slice(0, compact ? 6 : 12),
    [tagNames.value, chips, favTags.value, compact],
  )

  return (
    <div ref={root} class={cls('te', compact && 'compact')} onFocusIn={() => setFocus(true)}
      onFocusOut={(e) => { if (!root.current?.contains(e.relatedTarget as Node)) setFocus(false) }}>
      <div class="te-box" onClick={(e) => { if (e.target === e.currentTarget) inp.current?.focus() }}>
        {chips.map((c) => {
          const partial = total != null && c.n != null && c.n < total
          const editable = !c.auto && c.state !== 'rm'
          const isEd = !!editing && low(editing) === low(c.tag)
          return (
            <span key={low(c.tag)} class={cls('chip', c.auto && 'auto', c.state, isEd && 'editing')} title={editable ? `${c.title || c.tag} — click to edit or extend` : (c.title || c.tag)}>
              {editable ? (
                <button type="button" class="chip-l" onClick={() => startEdit(c.tag)}><TagLabel tag={c.tag} /></button>
              ) : onTag && c.state !== 'rm' ? (
                <button type="button" class="chip-l" onClick={() => onTag(c.tag)}><TagLabel tag={c.tag} /></button>
              ) : (
                <span class="chip-l"><TagLabel tag={c.tag} /></span>
              )}
              {partial && <span class="chip-n">{c.state === 'add' ? `${c.n}/${total} → all` : `${c.n}/${total}`}</span>}
              {partial && !c.state && <button type="button" class="chip-b" title={`Add to all ${total}`} aria-label={`Add ${c.tag} to all ${total}`} onClick={() => onAdd(c.tag)}><Ic.IPlus size={12} /></button>}
              {editable && onTag && <button type="button" class="chip-b chip-go" title={`View files tagged ${c.tag}`} aria-label={`View files tagged ${c.tag}`} onClick={() => onTag(c.tag)}><Ic.IExternal size={11} /></button>}
              {c.auto ? <span class="chip-b" title="Kept by a rule"><Ic.ISettings size={12} /></span>
                : c.state === 'rm' ? <button type="button" class="chip-b" title="Keep it" aria-label={`Keep ${c.tag}`} onClick={() => onAdd(c.tag)}><Ic.IUndo size={12} /></button>
                : <button type="button" class="chip-b x" title={c.state === 'add' ? 'Don\'t add' : 'Remove'} aria-label={`Remove ${c.tag}`} onClick={() => { if (isEd) cancelEdit(); onRemove(c.tag) }}><Ic.IClose size={12} /></button>}
            </span>
          )
        })}
        <input ref={inp} class="te-in" value={text} placeholder={editing ? 'Edit tag…' : chips.length ? '' : placeholder} autocomplete="off" enterKeyHint="done"
          aria-label={editing ? `Edit tag ${editing}` : 'Add tag'} role="combobox" aria-expanded={!!q} data-autofocus={autoFocus || undefined}
          onInput={(e) => onInput(e.currentTarget.value)} onKeyDown={key} />
      </div>
      {showPanel && (
        // mousedown would move focus out of the input; keep typing going while clicking around
        <div class="te-panel" onMouseDown={(e) => { if (!(e.target as HTMLElement).closest('input')) e.preventDefault() }}>
          {editing && (
            <div class="te-edit-bar">
              <span class="small grow">Editing <b>{editing}</b> <span class="meta">· Enter replaces · Esc cancels</span></span>
              {!text.endsWith('/') && <button type="button" class="btn s te-mini" onClick={() => { const v = text.replace(/\/+$/, '') + '/'; setText(v); focusEnd(v) }} title="Append / to add a sub-tag">+ sub-tag /</button>}
              <button type="button" class="link small" onClick={cancelEdit}>Cancel</button>
            </div>
          )}
          {q ? (
            <div ref={list} class="te-list" role="listbox">
              {opts.map((o, i) => (
                <button type="button" key={o.name + (o.create ? '+' : '')} role="option" aria-selected={i === hi} class={cls('te-opt', i === hi && 'hi')}
                  onMouseEnter={() => setHi(i)} onClick={() => commit(o.name)}>
                  {o.create ? (editing ? <Ic.IEdit size={14} /> : <Ic.IPlus size={14} />) : o.fav ? <Ic.IStar size={14} /> : <Ic.ITag size={14} />}
                  {o.create ? <span class="grow">{editing ? 'Change to' : 'New tag'} <b>{o.name}</b>{o.name.includes('/') && !tagNames.value.some((t) => low(t.name) === low(parentOf(o.name))) ? <span class="meta"> (creates {parentOf(o.name)} too)</span> : null}</span>
                    : <span class="grow"><TagLabel tag={o.name} q={q} /></span>}
                  {o.count != null && <span class="meta">{o.count}</span>}
                </button>
              ))}
              {!opts.length && editing && <p class="meta small pad">Type to modify or append <code>/sub-tag</code>, then press Enter.</p>}
            </div>
          ) : browse ? (
            <div class="te-tree">
              <div class="row te-tree-h"><b class="grow small">All tags</b><span class="meta small">Click folder to expand · Add to apply</span><button type="button" class="link small" onClick={() => setBrowse(false)}>Done browsing</button></div>
              <Tree have={have} onPick={(t) => commit(t)} onChild={(p) => { const v = p + '/'; setText(v); setBrowse(false); focusEnd(v) }} />
            </div>
          ) : (
            <div class="te-quick">
              {favs.length > 0 && <div class="te-row"><span class="meta small te-k"><Ic.IStar size={12} /> Favorites</span>
                {favs.map((t) => <button type="button" key={t.name} class="tg add fav" onClick={() => commit(t.name)} title={t.name}><TagLabel tag={t.name} /></button>)}</div>}
              {recent.length > 0 && <div class="te-row"><span class="meta small te-k">Recent</span>
                {recent.map((t) => <button type="button" key={t.name} class="tg add" onClick={() => commit(t.name)} title={`${t.name} · ${t.count}`}><TagLabel tag={t.name} /></button>)}</div>}
              <div class="te-row te-foot">
                <button type="button" class="link small" onClick={() => setBrowse(true)}><Ic.ILayers size={13} /> Browse all tags</button>
                <span class="meta small grow te-hint">Click a tag above to edit · Enter adds · / makes a sub-tag{onSubmit ? ' · Ctrl/⌘+Enter applies' : ''}</span>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function Tree({ have, onPick, onChild }: { have: Set<string>; onPick: (t: string) => void; onChild: (parent: string) => void }) {
  const tree = useMemo(() => buildTree(tagNames.value), [tagNames.value])
  const [open, setOpen] = useState<Set<string>>(new Set())
  const toggle = (t: string) => { const s = new Set(open); s.has(t) ? s.delete(t) : s.add(t); setOpen(s) }
  const node = (n: TagTreeNode, depth: number): any => {
    const on = have.has(low(n.full)), kids = n.children.length > 0, exp = open.has(n.full)
    return (
      <div key={n.full}>
        <div class={cls('te-node', on && 'on')}>
          <button type="button" class="te-nl" onClick={() => kids ? toggle(n.full) : (!on && onPick(n.full))} disabled={!kids && on}
            aria-expanded={kids ? exp : undefined}>
            <span class="te-chev">{kids ? (exp ? <Ic.IChevD size={14} /> : <Ic.IChevR size={14} />) : <span class="te-dot" />}</span>
            <span class="te-nm">{n.name}</span>
            <span class="meta small te-ct">{n.count}</span>
          </button>
          <span class="te-acts">
            {on ? <span class="te-done" title="Already added"><Ic.ICheck size={13} /></span>
              : kids ? <button type="button" class="te-act" title={`Add ${n.full}`} onClick={() => onPick(n.full)}>Add</button> : null}
            <button type="button" class="te-act te-sub" title={`New sub-tag under ${n.full}/`} aria-label={`New sub-tag under ${n.full}`} onClick={() => onChild(n.full)}>
              <Ic.IPlus size={13} />
            </button>
          </span>
        </div>
        {exp && kids && <div class="te-kids">{n.children.map((c) => node(c, depth + 1))}</div>}
      </div>
    )
  }
  return <div class="te-list">{tree.map((n) => node(n, 0))}{!tree.length && <p class="meta small">No tags yet. Type a name to create one.</p>}</div>
}

/** One file's tags, saved as you go (edit page, preview details). Chips show at once; the
 *  file's data refetches after each change. */
export function FileTags({ d, compact, onTag, autoFocus }: { d: FileDetail; compact?: boolean; onTag?: (t: string) => void; autoFocus?: boolean }) {
  const [adding, setAdding] = useState<string[]>([])
  const [removing, setRemoving] = useState<string[]>([])
  // fresh data: drop pending entries it already reflects (others are still in flight)
  useEffect(() => {
    const on = new Set(d.tags.map((t) => low(t.tag)))
    setAdding((x) => x.filter((t) => !on.has(low(t))))
    setRemoving((x) => x.filter((t) => on.has(low(t))))
  }, [d])
  const gone = new Set(removing.map(low))
  const chips: Chip[] = d.tags.filter((t) => !gone.has(low(t.tag))).map((t) => ({
    tag: t.tag, auto: t.sources.every((s) => s.startsWith('rule:')),
    title: t.sources.every((s) => s.startsWith('rule:')) ? 'Kept by rule: ' + (t.rules || []).map((r) => r.name).join(', ') : `${t.tag} · ${t.sources.map(srcLabel).join(', ')}`,
  }))
  for (const a of adding) if (!chips.some((c) => low(c.tag) === low(a))) chips.push({ tag: a })
  const add = async (t: string) => {
    if (d.tags.some((x) => low(x.tag) === low(t))) return
    setAdding((x) => [...x, t])
    if (!(await act('Adding tag', () => tagFiles([d.id], [t])))) setAdding((x) => x.filter((y) => y !== t))
  }
  const remove = async (t: string) => {
    if (adding.includes(t)) return
    setRemoving((x) => [...x, t])
    const r = await act('Removing tag', () => tagFiles([d.id], [], [t]))
    if (!r || r.kept) setRemoving((x) => x.filter((y) => y !== t))
    if (r?.kept) toast(`${t} stays: a rule keeps it`)
  }
  const replace = async (oldTag: string, newTag: string) => {
    if (low(oldTag) === low(newTag)) return
    setRemoving((x) => [...x, oldTag])
    if (!d.tags.some((x) => low(x.tag) === low(newTag))) setAdding((x) => [...x, newTag])
    const r = await act('Updating tag', () => tagFiles([d.id], [newTag], [oldTag]))
    if (!r) {
      setRemoving((x) => x.filter((y) => y !== oldTag))
      setAdding((x) => x.filter((y) => y !== newTag))
    } else if (r.kept) {
      setRemoving((x) => x.filter((y) => y !== oldTag))
      toast(`${oldTag} stays: a rule keeps it (added ${newTag})`)
    }
  }
  return <TagEditor chips={chips} onAdd={add} onRemove={remove} onReplace={replace} onTag={onTag} compact={compact} autoFocus={autoFocus} />
}

/** Staged list of tags to add (dialogs): chips + editor, applied by the dialog's own button. */
export function useTagList(init: string[] = []) {
  const [tags, setTags] = useState<string[]>(init)
  return {
    tags,
    chips: tags.map((t): Chip => ({ tag: t, state: 'add' })),
    add: (t: string) => setTags((x) => (x.some((y) => low(y) === low(t)) ? x : [...x, t])),
    remove: (t: string) => setTags((x) => x.filter((y) => low(y) !== low(t))),
    replace: (oldTag: string, newTag: string) => setTags((x) => {
      const next = x.map((y) => (low(y) === low(oldTag) ? newTag : y))
      return next.filter((y, i) => next.findIndex((z) => low(z) === low(y)) === i)
    }),
  }
}
