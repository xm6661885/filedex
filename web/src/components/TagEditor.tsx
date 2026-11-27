// Chip-style tag editor shared by the file edit page, the preview's details panel and the bulk /
// Inbox / folder-upload dialogs. Tags are chips inside one box; the panel under it shows favorites
// and popular tags, matches while typing, or the whole tree ("Browse"). Enter / Tab / comma turn
// the text into a chip and never submit a dialog (Ctrl/⌘+Enter does, when onSubmit is given).

import { useEffect, useMemo, useRef, useState } from 'preact/hooks'
import { act, favTags, tagNames, toast } from '../lib/store'
import { tagFiles } from '../lib/tags'
import type { FileDetail } from '../lib/types'
import { cls, leaf, parentOf, srcLabel } from '../lib/util'
import * as Ic from './icons'
import { buildTree, type TagTreeNode } from './TagPicker'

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

export function TagEditor({ chips, total, onAdd, onRemove, onSubmit, onTag, compact, autoFocus, placeholder = 'Add a tag…' }:
  { chips: Chip[]; total?: number; onAdd: (t: string) => void; onRemove: (t: string) => void; onSubmit?: () => void
    onTag?: (t: string) => void; compact?: boolean; autoFocus?: boolean; placeholder?: string }) {
  const [text, setText] = useState('')
  const [hi, setHi] = useState(0)
  const [browse, setBrowse] = useState(false)
  const [focus, setFocus] = useState(false)
  const inp = useRef<HTMLInputElement>(null)
  const root = useRef<HTMLDivElement>(null)
  const list = useRef<HTMLDivElement>(null)
  useEffect(() => { if (autoFocus) inp.current?.focus({ preventScroll: true }) }, [])

  // tags not worth offering: already on every file, or staged to be added
  const have = new Set(chips.filter((c) => c.state === 'add' || (c.state !== 'rm' && (total == null || c.n == null || c.n >= total))).map((c) => low(c.tag)))
  const q = text.trim().toLowerCase()
  const opts = useMemo(() => {
    if (!q) return []
    const m = tagNames.value.filter((t) => low(t.name).includes(q) && !have.has(low(t.name)))
    const score = (n: string) => (low(n) === q ? 0 : low(leaf(n)) === q ? 1 : low(leaf(n)).startsWith(q) ? 2 : low(n).startsWith(q) ? 3 : 4)
    m.sort((a, b) => score(a.name) - score(b.name) || (a.fav || 1e9) - (b.fav || 1e9) || b.count - a.count)
    const rows: { name: string; count?: number; fav?: boolean; create?: boolean }[] = m.slice(0, 40).map((t) => ({ name: t.name, count: t.count, fav: !!t.fav }))
    const exact = tagNames.value.some((t) => low(t.name) === q) || have.has(q)
    if (!exact) {
      // "create" goes after exact leaf matches (typing "AI" offers Pictures/AI first), before the rest
      const at = rows.findIndex((r) => score(r.name) > 1)
      rows.splice(at < 0 ? rows.length : at, 0, { name: text.trim().replace(/^\/+|\/+$/g, ''), create: true })
    }
    return rows
  }, [q, tagNames.value, chips])
  useEffect(() => { list.current?.querySelector('.hi')?.scrollIntoView({ block: 'nearest' }) }, [hi])

  const commit = (name: string) => {
    const t = name.trim().replace(/^\/+|\/+$/g, '')
    if (t) onAdd(canon(t))
    setText(''); setHi(0)
  }
  const onInput = (v: string) => {
    // a comma (or a pasted list) commits everything before it
    if (/[,，]/.test(v)) {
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
      if (e.ctrlKey || e.metaKey) { if (q && opts[hi]) commit(opts[hi].name); onSubmit?.(); return }
      if (q && opts[hi]) commit(opts[hi].name)
    } else if (e.key === 'Tab' && q && opts[hi]) { e.preventDefault(); commit(opts[hi].name) }
    else if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && opts.length) {
      e.preventDefault(); setHi((hi + (e.key === 'ArrowDown' ? 1 : opts.length - 1)) % opts.length)
    } else if (e.key === 'Backspace' && !text) {
      const last = [...chips].reverse().find((c) => c.state === 'add')
      if (last) onRemove(last.tag)
    } else if (e.key === 'Escape') {
      if (text) { e.stopPropagation(); setText('') }
      else if (browse) { e.stopPropagation(); setBrowse(false) }
      else if (!root.current?.closest('.modal')) { e.stopPropagation(); inp.current?.blur() }
    }
  }

  const showPanel = !compact || focus || !!text
  const favs = favTags.value.filter((t) => !have.has(low(t.name)))
  const favSet = new Set(favTags.value.map((t) => low(t.name)))
  const popular = [...tagNames.value].filter((t) => !have.has(low(t.name)) && !favSet.has(low(t.name)))
    .sort((a, b) => b.count - a.count).slice(0, compact ? 6 : 12)

  return (
    <div ref={root} class={cls('te', compact && 'compact')} onFocusIn={() => setFocus(true)}
      onFocusOut={(e) => { if (!root.current?.contains(e.relatedTarget as Node)) setFocus(false) }}>
      <div class="te-box" onClick={(e) => { if (e.target === e.currentTarget) inp.current?.focus() }}>
        {chips.map((c) => {
          const partial = total != null && c.n != null && c.n < total
          return (
            <span key={low(c.tag)} class={cls('chip', c.auto && 'auto', c.state)} title={c.title || c.tag}>
              {onTag && c.state !== 'rm' ? <button type="button" class="chip-l" onClick={() => onTag(c.tag)}><TagLabel tag={c.tag} /></button>
                : <span class="chip-l"><TagLabel tag={c.tag} /></span>}
              {partial && <span class="chip-n">{c.state === 'add' ? `${c.n}/${total} → all` : `${c.n}/${total}`}</span>}
              {partial && !c.state && <button type="button" class="chip-b" title={`Add to all ${total}`} aria-label={`Add ${c.tag} to all ${total}`} onClick={() => onAdd(c.tag)}><Ic.IPlus size={12} /></button>}
              {c.auto ? <span class="chip-b" title="Kept by a rule"><Ic.ISettings size={12} /></span>
                : c.state === 'rm' ? <button type="button" class="chip-b" title="Keep it" aria-label={`Keep ${c.tag}`} onClick={() => onAdd(c.tag)}><Ic.IUndo size={12} /></button>
                : <button type="button" class="chip-b x" title={c.state === 'add' ? 'Don\'t add' : 'Remove'} aria-label={`Remove ${c.tag}`} onClick={() => onRemove(c.tag)}><Ic.IClose size={12} /></button>}
            </span>
          )
        })}
        <input ref={inp} class="te-in" value={text} placeholder={chips.length ? '' : placeholder} autocomplete="off" enterKeyHint="done"
          aria-label="Add tag" role="combobox" aria-expanded={!!q} data-autofocus={autoFocus || undefined}
          onInput={(e) => onInput(e.currentTarget.value)} onKeyDown={key} />
      </div>
      {showPanel && (
        // mousedown would move focus out of the input; keep typing going while clicking around
        <div class="te-panel" onMouseDown={(e) => { if (!(e.target as HTMLElement).closest('input')) e.preventDefault() }}>
          {q ? (
            <div ref={list} class="te-list" role="listbox">
              {opts.map((o, i) => (
                <button type="button" key={o.name + (o.create ? '+' : '')} role="option" aria-selected={i === hi} class={cls('te-opt', i === hi && 'hi')}
                  onMouseEnter={() => setHi(i)} onClick={() => commit(o.name)}>
                  {o.create ? <Ic.IPlus size={14} /> : o.fav ? <Ic.IStar size={14} /> : <Ic.ITag size={14} />}
                  {o.create ? <span class="grow">New tag <b>{o.name}</b>{o.name.includes('/') && !tagNames.value.some((t) => low(t.name) === low(parentOf(o.name))) ? <span class="meta"> (creates {parentOf(o.name)} too)</span> : null}</span>
                    : <span class="grow"><TagLabel tag={o.name} q={q} /></span>}
                  {o.count != null && <span class="meta">{o.count}</span>}
                </button>
              ))}
            </div>
          ) : browse ? (
            <div class="te-tree">
              <div class="row te-tree-h"><b class="grow small">All tags</b><button type="button" class="link small" onClick={() => setBrowse(false)}>Done browsing</button></div>
              <Tree have={have} onPick={(t) => commit(t)} onChild={(p) => { setText(p + '/'); inp.current?.focus() }} />
            </div>
          ) : (
            <div class="te-quick">
              {favs.length > 0 && <div class="te-row"><span class="meta small te-k"><Ic.IStar size={12} /> Favorites</span>
                {favs.map((t) => <button type="button" key={t.name} class="tg add fav" onClick={() => commit(t.name)} title={t.name}><TagLabel tag={t.name} /></button>)}</div>}
              {popular.length > 0 && <div class="te-row"><span class="meta small te-k">Popular</span>
                {popular.map((t) => <button type="button" key={t.name} class="tg add" onClick={() => commit(t.name)} title={`${t.name} · ${t.count}`}><TagLabel tag={t.name} /></button>)}</div>}
              <div class="te-row te-foot">
                <button type="button" class="link small" onClick={() => setBrowse(true)}><Ic.ILayers size={13} /> Browse all tags</button>
                <span class="meta small grow te-hint">Enter adds · / makes a sub-tag{onSubmit ? ' · Ctrl/⌘+Enter applies' : ''}</span>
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
        <div class={cls('te-node', on && 'on')} style={{ paddingLeft: depth * 16 }}>
          {kids ? <button type="button" class="te-tog" aria-label={exp ? 'Collapse' : 'Expand'} onClick={() => toggle(n.full)}>{exp ? <Ic.IChevD size={14} /> : <Ic.IChevR size={14} />}</button> : <span class="te-tog" />}
          <button type="button" class="te-nl" disabled={on} onClick={() => onPick(n.full)}>
            {on && <Ic.ICheck size={13} />}{n.name} <span class="meta">{n.count}</span></button>
          <button type="button" class="te-tog te-sub" title={`New tag under ${n.full}`} aria-label={`New tag under ${n.full}`} onClick={() => onChild(n.full)}><Ic.IPlus size={13} /></button>
        </div>
        {exp && n.children.map((c) => node(c, depth + 1))}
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
  return <TagEditor chips={chips} onAdd={add} onRemove={remove} onTag={onTag} compact={compact} autoFocus={autoFocus} />
}

/** Staged list of tags to add (dialogs): chips + editor, applied by the dialog's own button. */
export function useTagList(init: string[] = []) {
  const [tags, setTags] = useState<string[]>(init)
  return {
    tags,
    chips: tags.map((t): Chip => ({ tag: t, state: 'add' })),
    add: (t: string) => setTags((x) => (x.some((y) => low(y) === low(t)) ? x : [...x, t])),
    remove: (t: string) => setTags((x) => x.filter((y) => low(y) !== low(t))),
  }
}
