// Library sidebar: Search, All files, Inbox, categories, Trash, and the tag tree.
// Tag tree: clicking a tag opens its files and expands it one level. Drag a tag onto the middle
// of another to nest it (hovering a collapsed tag expands it), onto the thin top/bottom edge to
// reorder, onto "Tags" to make it top level. The menu (right click / long press / "more") has
// Move up/down, Indent/Outdent for keyboard and touch. Double-click / F2 renames in place.
// Hidden tags fold into "Hidden (n)" at the end of their level. Files can be dropped on a tag to tag them.

import { useEffect, useRef, useState } from 'preact/hooks'
import { href, route } from '../lib/router'
import { post } from '../lib/api'
import { act, bumpTags, storageInfo, toast } from '../lib/store'
import { deleteTag, indentTag, longPress, moveTag, openTags, outdentTag, placeTag, renameTag, setHidden, shiftTag, tagFiles, toggleOpen, touchUI, useTree, zoneAt, zoneHint, type Zone, isFav, toggleFav } from '../lib/tags'
import type { TagNode } from '../lib/types'
import { cls, hs, leaf, parentOf } from '../lib/util'
import * as Ic from '../components/icons'
import { IconBtn, confirm, openMenu, prompt } from '../components/ui'
import { editTagStyle } from './TagStyle'

export const CAT_ICON: Record<string, any> = { Pictures: Ic.IImage, Videos: Ic.IVideo, Audio: Ic.IMusic, Documents: Ic.IDoc, Software: Ic.IDisc,
  Archives: Ic.IArchive, Projects: Ic.IPackage, Others: Ic.IPaperclip }
export const TRASH = '.trash'
export const FILE_DRAG = 'application/x-filedex-files'
const TAG_DRAG = 'application/x-filedex-tag'
const merge = (m: string) => confirm('Merge tags', m, { ok: 'Merge' })

let dragTag: string | null = null  // dataTransfer can't be read during dragover
/** Set when a tap only expanded a tag, so the mobile drawer stays open for drilling down. */
export const side = { keep: false }

export function Sidebar() {
  const r = route.value, p = r.params
  const s = storageInfo.value
  const [w, setW] = useState(+(localStorage.getItem('fdx_side_w') || 300))
  useEffect(() => { document.documentElement.style.setProperty('--side-w', w + 'px') }, [w])
  const cat = r.view === 'files' ? p.get('cat') || '' : null
  const plain = r.view === 'files' && !p.getAll('tag').length && !p.get('direct') && !p.get('untagged') && !p.get('q')
  const inOtherCat = plain && cat !== 'Inbox' && cat !== TRASH
  const [catsOpen, setCatsOpen] = useState(() => localStorage.getItem('fdx_side_cats') === '1' || inOtherCat)
  useEffect(() => { if (inOtherCat && !catsOpen) setCatsOpen(true) }, [inOtherCat])
  const toggleCats = () => { const n = !catsOpen; setCatsOpen(n); localStorage.setItem('fdx_side_cats', n ? '1' : '0') }
  const item = (to: string, Icon: any, name: string, count: any, cur: boolean, badge = false) => (
    <a class="nav-it" href={to} aria-current={cur ? 'page' : undefined}>
      <Icon size={17} /><span class="nm">{name}</span>{count != null && count !== '' && <span class={badge ? 'badge' : 'ct'}>{count}</span>}
    </a>
  )
  const total = s ? s.categories.reduce((a, c) => a + c.files, 0) + s.inbox.files : null
  const startResize = (e: PointerEvent) => {
    e.preventDefault()
    const move = (ev: PointerEvent) => setW(Math.max(220, Math.min(560, ev.clientX)))
    const up = () => { removeEventListener('pointermove', move); removeEventListener('pointerup', up); localStorage.setItem('fdx_side_w', String(Math.round(parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--side-w'))))) }
    addEventListener('pointermove', move); addEventListener('pointerup', up)
  }
  return (
    <aside class="side" aria-label="Library">
      <div class="side-scroll">
        <div class="side-sec">
          {item(href('search'), Ic.ISearch, 'Search', null, r.view === 'search')}
          {item(href('dashboard'), Ic.IDashboard, 'Dashboard', null, r.view === 'dashboard')}
        </div>
        <div class="side-sec">
          <div class="side-h">Storage</div>
          {item(href('files', { cat: 'Inbox' }), Ic.IInbox, 'Inbox', s?.inbox.files || (s ? 0 : null), plain && cat === 'Inbox', !!s?.inbox.files)}
          {item(href('files', { cat: TRASH }), Ic.ITrash, 'Trash', s?.trash.files || null, cat === TRASH)}
          <button type="button" class="nav-it hid-tog" aria-expanded={catsOpen} onClick={toggleCats}>
            {catsOpen ? <Ic.IChevD size={14} /> : <Ic.IChevR size={14} />}
            <Ic.IFolder size={15} />
            <span class="nm">Categories</span>
            {total != null && <span class="ct">{total}</span>}
          </button>
          {catsOpen && (
            <div class="side-cats">
              {item(href('files'), Ic.IStorage, 'All files', total, plain && cat === '')}
              {s?.categories.map((c) => item(href('files', { cat: c.name }), CAT_ICON[c.name] || (c.dirs ? Ic.IPackage : Ic.IFolder), c.name,
                c.dirs ? c.folders : c.files, plain && cat === c.name))}
            </div>
          )}
        </div>
        <TagSection />
      </div>
      {s?.free_bytes != null && <div class="side-foot meta">{hs(s.free_bytes)} free of {hs(s.total_bytes)}</div>}
      <div class="side-resize" onPointerDown={startResize as any} role="separator" aria-orientation="vertical" aria-label="Resize sidebar" />
    </aside>
  )
}

function TagSection() {
  const { tree, err } = useTree('')
  const [over, setOver] = useState(false)
  const p = route.value.params
  const untagged = route.value.view === 'files' && p.get('untagged') === '1'
  return (
    <div class="side-sec">
      <div class={cls('side-h', over && 'drop-top')}
        onDragOver={(e) => { if (dragTag) { e.preventDefault(); setOver(true) } }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); const n = dragTag; dragTag = null; if (n && parentOf(n)) moveTag(n, '', merge) }}>
        <span class="grow">Tags</span>
        <IconBtn label="New tag" class="sm" onClick={() => newTag()}><Ic.IPlus size={15} /></IconBtn>
        <a class="iconbtn sm" href={href('tags')} title="Manage tags" aria-label="Manage tags"><Ic.ISettings size={15} /></a>
      </div>
      {over && <p class="meta drop-hint">Drop to make it a top-level tag</p>}
      <a class="nav-it" href={href('files', { untagged: 1 })} aria-current={untagged ? 'page' : undefined}>
        <Ic.ITagOff size={17} /><span class="nm">Untagged</span>{tree?.untagged != null && <span class="ct">{tree.untagged}</span>}
      </a>
      {err ? <p class="err small pad">{err}</p> : !tree ? <p class="meta pad">Loading…</p> :
        tree.children.length ? <Level parent="" kids={tree.children} depth={0} /> : <p class="meta pad">No tags yet</p>}
    </div>
  )
}

async function newTag(parent = '') {
  const n = await prompt(parent ? `New tag under ${parent}` : 'New tag', 'Name', '', { hint: 'Use / for hierarchy. An empty tag is kept (pinned) until you delete it.' })
  if (!n) return
  if (await act('Creating tag', () => post('/api/tags/meta', { name: parent ? parent + '/' + n : n, pinned: true }), 'Tag created')) bumpTags()
}

function Level({ parent, kids, depth }: { parent: string; kids: TagNode[]; depth: number }) {
  const key = 'fdx_showhidden:' + parent
  const [showHidden, setShowHidden] = useState(localStorage.getItem(key) === '1')
  const visible = kids.filter((k) => !k.hidden && (k.count || k.pinned || k.has_children))
  const hidden = kids.filter((k) => k.hidden)
  const names = kids.filter((k) => !k.hidden).map((k) => k.name)
  return (
    <div class="tlevel" role="group">
      {visible.map((k) => <Node key={k.name} n={k} depth={depth} siblings={names} />)}
      {hidden.length > 0 && <>
        <button type="button" class="nav-it hid-tog" style={{ paddingLeft: 10 + depth * 14 + 'px' }} aria-expanded={showHidden}
          onClick={() => { setShowHidden(!showHidden); localStorage.setItem(key, showHidden ? '0' : '1') }}>
          {showHidden ? <Ic.IChevD size={14} /> : <Ic.IChevR size={14} />}<Ic.IEyeOff size={15} /><span class="nm">Hidden ({hidden.length})</span>
        </button>
        {showHidden && <div class="hid-group">{hidden.map((k) => <Node key={k.name} n={k} depth={depth} siblings={hidden.map((h) => h.name)} />)}</div>}
      </>}
    </div>
  )
}

function Node({ n, depth, siblings }: { n: TagNode; depth: number; siblings: string[] }) {
  const r = route.value, p = r.params
  const open = openTags.value.has(n.name)
  const cur = r.view === 'files' && p.getAll('tag').length === 1 && p.get('tag') === n.name && !p.get('cat') && !p.get('direct')
  const curDirect = r.view === 'files' && p.get('direct') === n.name
  const [editing, setEditing] = useState(false)
  const [zone, setZone] = useState<Zone | 'files' | null>(null)
  const sub = useTree(n.name, open && n.has_children)
  const ref = useRef<HTMLAnchorElement>(null)
  const hover = useRef(0)
  // hovering a collapsed tag while dragging opens it so deeper levels are reachable
  useEffect(() => {
    clearTimeout(hover.current)
    if ((zone === 'inside' || zone === 'files') && n.has_children && !open) hover.current = window.setTimeout(() => toggleOpen(n.name, true), 700)
    return () => clearTimeout(hover.current)
  }, [zone])
  const i = siblings.indexOf(n.name)

  const rename = () => setEditing(true)
  const menu = (e: any) => openMenu(e, [
    { label: 'Show files', icon: <Ic.IFiles size={15} />, fn: () => { location.hash = href('files', { tag: n.name }) } },
    { label: 'Rename', icon: <Ic.IEdit size={15} />, fn: rename },
    '-',
    { label: 'Move up', icon: <Ic.IArrowUp size={15} />, disabled: i <= 0, fn: () => shiftTag(n.name, -1, siblings) },
    { label: 'Move down', icon: <Ic.IArrowDown size={15} />, disabled: i < 0 || i >= siblings.length - 1, fn: () => shiftTag(n.name, 1, siblings) },
    { label: i > 0 ? `Indent under ${leaf(siblings[i - 1])}` : 'Indent', icon: <Ic.IChevR size={15} />, disabled: i <= 0, fn: () => indentTag(n.name, siblings, merge) },
    { label: 'Outdent', icon: <Ic.IChevL size={15} />, disabled: !parentOf(n.name), fn: () => outdentTag(n.name, merge) },
    { label: 'Move to…', icon: <Ic.ILayers size={15} />, fn: async () => {
      const to = await prompt(`Move ${n.name}`, 'New parent tag (empty = top level)', parentOf(n.name), { list: true, hint: 'The tag keeps its name and moves with all its sub-tags and files.' })
      if (to !== null) moveTag(n.name, to.replace(/\/+$/, ''), merge)
    } },
    { label: 'New sub-tag…', icon: <Ic.IPlus size={15} />, fn: () => newTag(n.name) },
    '-',
    { label: isFav(n.name) ? 'Remove from favorites' : 'Add to favorites', icon: <Ic.IStar size={15} />, fn: () => toggleFav(n.name) },
    { label: n.hidden ? 'Show in sidebar' : 'Hide from sidebar', icon: n.hidden ? <Ic.IEye size={15} /> : <Ic.IEyeOff size={15} />, fn: () => setHidden(n.name, !n.hidden) },
    { label: 'Color and description…', icon: <Ic.ITag size={15} />, fn: () => editTagStyle(n) },
    '-',
    { label: 'Delete tag…', icon: <Ic.ITrash size={15} />, danger: true, fn: async () => {
      if (await confirm('Delete tag', <>Remove <b>{n.name}</b> and its sub-tags from every file. The files themselves stay.</>, { ok: 'Delete', danger: true })) deleteTag(n.name)
    } },
  ], n.name)
  const lp = longPress((x, y) => menu({ clientX: x, clientY: y }))

  const zoneOf = (e: DragEvent): typeof zone => {
    if ([...(e.dataTransfer?.types || [])].includes(FILE_DRAG)) return 'files'
    if (!dragTag || dragTag === n.name || n.name.startsWith(dragTag + '/')) return null
    return zoneAt(e, e.currentTarget as HTMLElement)
  }
  const drop = async (e: DragEvent) => {
    e.preventDefault(); e.stopPropagation()
    const z = zone; setZone(null)
    if (z === 'files') {
      const ids: number[] = JSON.parse(e.dataTransfer!.getData(FILE_DRAG) || '[]')
      if (ids.length) {
        const out = await tagFiles(ids, [n.name]).catch((x) => { toast(x.message, 'error'); return null })
        if (out) toast(`Tagged ${ids.length} file${ids.length === 1 ? '' : 's'} with ${n.name}`, 'ok')
      }
      return
    }
    const t = dragTag; dragTag = null
    if (!t || !z) return
    if (z === 'inside') { if (await moveTag(t, n.name, merge)) toggleOpen(n.name, true) }
    else placeTag(t, n.name, z, siblings, merge)
  }

  return (
    <div class="tnode">
      <div class={cls('tw', zone && 'dz-' + zone)} style={{ paddingLeft: depth * 14 + 'px' }}
        onDragOver={(e) => { const z = zoneOf(e); if (z) { e.preventDefault(); if (z !== zone) setZone(z) } }}
        onDragLeave={(e) => { if (!(e.currentTarget as HTMLElement).contains(e.relatedTarget as Node)) setZone(null) }}
        onDrop={drop as any}>
        {zone && zone !== 'files' && <span class="dz-hint" aria-hidden="true">{zoneHint(zone, n.name)}</span>}
        {n.has_children ? <button type="button" class="tog" aria-expanded={open} aria-label={(open ? 'Collapse ' : 'Expand ') + n.label}
          onClick={() => toggleOpen(n.name)}>{open ? <Ic.IChevD size={14} /> : <Ic.IChevR size={14} />}</button> : <span class="tog-sp" />}
        {editing ? <InlineRename n={n} done={() => setEditing(false)} /> :
          <a ref={ref} class={cls('nav-it', 'tag-it', n.hidden && 'is-hidden')} href={href('files', { tag: n.name })} aria-current={cur ? 'page' : undefined}
            draggable={!touchUI()} {...lp}
            onClick={() => { if (n.has_children && !open) { toggleOpen(n.name, true); side.keep = true } }}
            onDragStart={(e) => { dragTag = n.name; e.dataTransfer!.setData(TAG_DRAG, n.name); e.dataTransfer!.effectAllowed = 'move' }}
            onDragEnd={() => { dragTag = null; setZone(null) }}
            onDblClick={(e) => { e.preventDefault(); rename() }} onContextMenu={menu}
            onKeyDown={(e) => {
              const k = e.key, alt = e.altKey
              if (k === 'F2') { e.preventDefault(); rename() }
              else if (alt && k === 'ArrowUp') { e.preventDefault(); shiftTag(n.name, -1, siblings) }
              else if (alt && k === 'ArrowDown') { e.preventDefault(); shiftTag(n.name, 1, siblings) }
              else if (alt && k === 'ArrowRight') { e.preventDefault(); indentTag(n.name, siblings, merge) }
              else if (alt && k === 'ArrowLeft') { e.preventDefault(); outdentTag(n.name, merge) }
              else if (k === 'ArrowRight' && n.has_children && !open) { e.preventDefault(); toggleOpen(n.name, true) }
              else if (k === 'ArrowLeft' && open) { e.preventDefault(); toggleOpen(n.name, false) }
            }} title={n.description || n.name}>
            <span class="tdot" style={n.color ? { background: n.color } : undefined} />
            <span class="nm">{n.label}</span><span class="ct">{n.count}</span>
          </a>}
        {!editing && <IconBtn label={`More for ${n.label}`} class="sm more" onClick={menu}><Ic.IMore size={15} /></IconBtn>}
      </div>
      {open && n.has_children && (
        <div class="kids">
          {sub.tree ? <>
            {!!sub.tree.direct && sub.tree.direct > 0 && (
              <a class="nav-it direct-it" style={{ paddingLeft: 32 + (depth + 1) * 14 + 'px' }} href={href('files', { direct: n.name })}
                aria-current={curDirect ? 'page' : undefined} title={`Files tagged ${n.name} but none of its sub-tags`}>
                <span class="nm">Not in sub-tags</span><span class="ct">{sub.tree.direct}</span>
              </a>)}
            <Level parent={n.name} kids={sub.tree.children} depth={depth + 1} />
          </> : <p class="meta pad" style={{ paddingLeft: 32 + (depth + 1) * 14 + 'px' }}>Loading…</p>}
        </div>
      )}
    </div>
  )
}

function InlineRename({ n, done }: { n: TagNode; done: () => void }) {
  const [v, setV] = useState(n.label)
  const ref = useRef<HTMLInputElement>(null)
  useEffect(() => { ref.current?.focus(); ref.current?.select() }, [])
  let finished = false
  const commit = async () => {
    if (finished) return; finished = true
    const name = v.trim().replace(/\//g, '／')
    done()
    if (name && name !== n.label) {
      const par = parentOf(n.name)
      await renameTag(n.name, par ? par + '/' + name : name, merge)
    }
  }
  return <input ref={ref} class="inline-rename" value={v} aria-label={`Rename ${leaf(n.name)}`}
    onInput={(e) => setV(e.currentTarget.value)} onBlur={commit}
    onKeyDown={(e) => { if (e.isComposing || e.keyCode === 229) return; if (e.key === 'Enter') { e.preventDefault(); commit() } if (e.key === 'Escape') { e.stopPropagation(); finished = true; done() } }} />
}
