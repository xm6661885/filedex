// Tags: manage the whole tree (drag to reorder or nest, eye = show/hide in the sidebar,
// rename in place, move, style, delete), review AI suggestions, and edit rules.

import { useEffect, useRef, useState } from 'preact/hooks'
import { get, post } from '../lib/api'
import { go, href } from '../lib/router'
import { act, bumpTags, favTags, tagsVer } from '../lib/store'
import { deleteTag, indentTag, isFav, longPress, moveTag, openTags, outdentTag, placeTag, renameTag, saveFavorites, setHidden, shiftTag, toggleFav, toggleOpen, touchUI, useTree, zoneAt, zoneHint, type Zone } from '../lib/tags'
import type { TagNode } from '../lib/types'
import { cls, hs, leaf, parentOf, tagList } from '../lib/util'
import * as Ic from '../components/icons'
import { Btn, Empty, IconBtn, Loading, Modal, TagInput, confirm, openMenu, openModal, prompt } from '../components/ui'
import { editTagStyle } from './TagStyle'

const merge = (m: string) => confirm('Merge tags', m, { ok: 'Merge' })
let drag: string | null = null

export function TagsPage() {
  const [tab, setTab] = useState<'tree' | 'fav' | 'sugg' | 'rules'>('tree')
  return (
    <div class="page narrowish">
      <div class="fhead"><h1><Ic.ITag size={22} />Tags</h1><span class="grow" />
        <a class="btn s" href="/api/tags/export" download="filedex-tags.json"><Ic.IDownload size={15} /><span>Export backup</span></a></div>
      <nav class="tabs" role="tablist">
        {([['tree', 'All tags'], ['fav', 'Favorites'], ['sugg', 'AI suggestions'], ['rules', 'Rules']] as const).map(([k, l]) =>
          <button key={k} type="button" role="tab" aria-selected={tab === k} class={cls(tab === k && 'on')} onClick={() => setTab(k)}>{l}</button>)}
      </nav>
      {tab === 'tree' && <TagTreeCard />}
      {tab === 'fav' && <Favorites />}
      {tab === 'sugg' && <Suggestions />}
      {tab === 'rules' && <Rules />}
    </div>
  )
}

function TagTreeCard() {
  const { tree } = useTree('')
  const [over, setOver] = useState(false)
  return (
    <section class="card">
      <p class="meta">Drag a tag onto the middle of another to make it a sub-tag, or onto the thin top or bottom edge of a row to reorder; the label on the row says which. Drop on the bar below to move a tag to the top level.
        The menu (or Alt+arrow keys) also has Move up/down and Indent/Outdent.
        The eye controls whether a tag shows in the Library sidebar (hidden tags fold into "Hidden"). Double-click a name to rename it.</p>
      <div class={cls('droptop', over && 'on')} onDragOver={(e) => { if (drag) { e.preventDefault(); setOver(true) } }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); if (drag && parentOf(drag)) moveTag(drag, '', merge); drag = null }}>
        <Ic.IArrowUp size={14} /> Top level
        <span class="grow" /><Btn icon={<Ic.IPlus size={14} />} onClick={async () => {
          const n = await prompt('New tag', 'Name', '', { hint: 'Use / for hierarchy, e.g. Artists/Jay Chou' })
          if (n && await act('Creating', () => post('/api/tags/meta', { name: n, pinned: true }), 'Created')) bumpTags()
        }}>New tag</Btn>
      </div>
      {!tree ? <Loading /> : tree.children.length ? <div class="ttable">{tree.children.map((c) => <TRow key={c.name} n={c} depth={0} sib={tree.children.map((x) => x.name)} />)}</div>
        : <Empty title="No tags yet">Add tags from a file's edit page, or create a rule.</Empty>}
    </section>
  )
}

function TRow({ n, depth, sib }: { n: TagNode; depth: number; sib: string[] }) {
  const open = openTags.value.has('tp:' + n.name)
  const sub = useTree(n.name, open && n.has_children)
  const [zone, setZone] = useState<Zone | null>(null)
  const hov = useRef(0)
  useEffect(() => {
    clearTimeout(hov.current)
    if (zone === 'inside' && n.has_children && !open) hov.current = window.setTimeout(() => toggleOpen('tp:' + n.name, true), 700)
    return () => clearTimeout(hov.current)
  }, [zone])
  const menu = (e: { clientX: number; clientY: number; preventDefault?: () => void; currentTarget?: any }) => openMenu(e, menuFor(n, sib, () => setEdit(true)), n.name)
  const lp = longPress((x, y) => menu({ clientX: x, clientY: y }))
  const [edit, setEdit] = useState(false)
  const [v, setV] = useState(n.label)
  const inp = useRef<HTMLInputElement>(null)
  useEffect(() => { if (edit) { setV(n.label); setTimeout(() => inp.current?.select(), 0) } }, [edit])
  const commit = async () => {
    setEdit(false)
    const x = v.trim().replace(/\//g, '／')
    if (x && x !== n.label) renameTag(n.name, parentOf(n.name) ? parentOf(n.name) + '/' + x : x, merge)
  }
  const z = (e: DragEvent) => {
    if (!drag || drag === n.name || n.name.startsWith(drag + '/')) return null
    return zoneAt(e, e.currentTarget as HTMLElement)
  }
  return (
    <>
      <div class={cls('trow', zone && 'dz-' + zone, n.hidden && 'is-hidden')} style={{ paddingLeft: 8 + depth * 20 + 'px' }}
        draggable={!edit && !touchUI()} {...lp} onDragStart={(e) => { drag = n.name; e.dataTransfer!.setData('text/plain', n.name) }} onDragEnd={() => { drag = null; setZone(null) }}
        onDragOver={(e) => { const x = z(e as any); if (x) { e.preventDefault(); if (x !== zone) setZone(x) } }}
        onDragLeave={(e) => { if (!(e.currentTarget as HTMLElement).contains(e.relatedTarget as Node)) setZone(null) }}
        onDrop={async (e) => {
          e.preventDefault(); const where = zone, t = drag; setZone(null); drag = null
          if (!t || !where) return
          if (where === 'inside') { if (await moveTag(t, n.name, merge)) toggleOpen('tp:' + n.name, true) }
          else placeTag(t, n.name, where, sib, merge)
        }}
        onContextMenu={menu}>
        {zone && <span class="dz-hint" aria-hidden="true">{zoneHint(zone, n.name)}</span>}
        <span class="grip" aria-hidden="true"><Ic.IGrip size={14} /></span>
        {n.has_children ? <button type="button" class="tog" aria-expanded={open} onClick={() => toggleOpen('tp:' + n.name)} aria-label={open ? 'Collapse' : 'Expand'}>
          {open ? <Ic.IChevD size={14} /> : <Ic.IChevR size={14} />}</button> : <span class="tog-sp" />}
        <span class="tdot" style={n.color ? { background: n.color } : undefined} />
        {edit ? <input ref={inp} class="inline-rename" value={v} onInput={(e) => setV(e.currentTarget.value)} onBlur={commit}
          onKeyDown={(e) => { if (e.isComposing || e.keyCode === 229) return; if (e.key === 'Enter') commit(); if (e.key === 'Escape') setEdit(false) }} aria-label="New name" />
          : <a class="tname" onKeyDown={(e) => {
            if (!e.altKey) return
            const k = e.key
            if (k === 'ArrowUp') shiftTag(n.name, -1, sib); else if (k === 'ArrowDown') shiftTag(n.name, 1, sib)
            else if (k === 'ArrowRight') indentTag(n.name, sib, merge); else if (k === 'ArrowLeft') outdentTag(n.name, merge); else return
            e.preventDefault()
          }} href={href('files', { tag: n.name })} onDblClick={(e) => { e.preventDefault(); setEdit(true) }} title={n.description || n.name}>{n.label}</a>}
        {n.pinned ? <span class="meta small">pinned</span> : null}
        {isFav(n.name) && <span class="fav-mark" title="Favorite"><Ic.IStar size={13} /></span>}
        <span class="grow" />
        <span class="meta tcount">{n.count} · {hs(n.size)}</span>
        <IconBtn label={n.hidden ? 'Show in sidebar' : 'Hide from sidebar'} class={cls('sm', n.hidden && 'off')} onClick={() => setHidden(n.name, !n.hidden)}>
          {n.hidden ? <Ic.IEyeOff size={16} /> : <Ic.IEye size={16} />}</IconBtn>
        <IconBtn label="Rename" class="sm" onClick={() => setEdit(true)}><Ic.IEdit size={15} /></IconBtn>
        <IconBtn label="More" class="sm" onClick={menu as any}><Ic.IMore size={15} /></IconBtn>
      </div>
      {open && sub.tree && sub.tree.children.map((c) => <TRow key={c.name} n={c} depth={depth + 1} sib={sub.tree!.children.map((x) => x.name)} />)}
    </>
  )
}

function menuFor(n: TagNode, sib: string[], rename: () => void) {
  const i = sib.indexOf(n.name)
  return [
    { label: 'Show files', icon: <Ic.IFiles size={15} />, fn: () => go(href('files', { tag: n.name })) },
    { label: 'Rename', icon: <Ic.IEdit size={15} />, fn: rename },
    '-' as const,
    { label: 'Move up', icon: <Ic.IArrowUp size={15} />, disabled: i <= 0, fn: () => shiftTag(n.name, -1, sib) },
    { label: 'Move down', icon: <Ic.IArrowDown size={15} />, disabled: i < 0 || i >= sib.length - 1, fn: () => shiftTag(n.name, 1, sib) },
    { label: i > 0 ? `Indent under ${leaf(sib[i - 1])}` : 'Indent', icon: <Ic.IChevR size={15} />, disabled: i <= 0, fn: () => indentTag(n.name, sib, merge).then(() => i > 0 && toggleOpen('tp:' + sib[i - 1], true)) },
    { label: 'Outdent', icon: <Ic.IChevL size={15} />, disabled: !parentOf(n.name), fn: () => outdentTag(n.name, merge) },
    { label: 'Move to…', icon: <Ic.ILayers size={15} />, fn: async () => {
      const to = await prompt(`Move ${n.name}`, 'New parent (empty = top level)', parentOf(n.name), { list: true })
      if (to !== null) moveTag(n.name, to.replace(/\/+$/, ''), merge)
    } },
    { label: 'Rename full path / merge…', icon: <Ic.ITag size={15} />, fn: async () => {
      const to = await prompt('Rename or merge', `Rename ${n.name} to`, n.name, { list: true, hint: 'Sub-tags move with it. If the target exists, the tags merge. Rules follow.' })
      if (to) renameTag(n.name, to, merge)
    } },
    { label: isFav(n.name) ? 'Remove from favorites' : 'Add to favorites', icon: <Ic.IStar size={15} />, fn: () => toggleFav(n.name) },
    { label: 'Color and description…', icon: <Ic.ISpark size={15} />, fn: () => editTagStyle(n) },
    '-' as const,
    { label: 'Delete…', icon: <Ic.ITrash size={15} />, danger: true, fn: async () => {
      if (await confirm('Delete tag', <>Remove <b>{n.name}</b> and its sub-tags from every file. Files stay.</>, { ok: 'Delete', danger: true })) deleteTag(n.name)
    } },
  ]
}

// ---------- favorites: shown first on a file's edit page and in tag autocomplete, in this order
function Favorites() {
  const list = favTags.value
  const [add, setAdd] = useState('')
  const [over, setOver] = useState<[number, 'before' | 'after'] | null>(null)
  const drag = useRef(-1)
  const names = list.map((t) => t.name)
  const move = (from: number, to: number) => {
    if (from === to || to < 0 || to >= names.length) return
    const n = [...names]; const [x] = n.splice(from, 1); n.splice(to, 0, x); saveFavorites(n)
  }
  const doAdd = () => {
    const xs = tagList(add).filter((t) => !names.some((n) => n.toLowerCase() === t.toLowerCase()))
    if (xs.length) saveFavorites([...names, ...xs], `Added ${xs.join(', ')}`)
    setAdd('')
  }
  return (
    <section class="card">
      <p class="meta">Favorite tags come first under "Favorites" on a file's edit page and in tag suggestions while you type, in the order below. Drag rows (or use the arrows) to reorder.</p>
      <div class="row"><div class="grow"><TagInput value={add} onInput={setAdd} onEnter={doAdd} placeholder="Add favorite tags, comma separated" /></div>
        <Btn kind="p" icon={<Ic.IPlus size={15} />} onClick={doAdd}>Add</Btn></div>
      {!list.length ? <Empty icon={<Ic.IStar size={32} />} title="No favorite tags yet">Add them here, or use "Add to favorites" in a tag's menu.</Empty> :
        <div class="fav-list">{list.map((t, i) => (
          <div key={t.name} class={cls('fav-row', over && over[0] === i && 'dz-' + over[1])} draggable={!touchUI()}
            onDragStart={(e) => { drag.current = i; e.dataTransfer!.setData('text/plain', t.name) }} onDragEnd={() => { drag.current = -1; setOver(null) }}
            onDragOver={(e) => { if (drag.current < 0) return; e.preventDefault(); const r = (e.currentTarget as HTMLElement).getBoundingClientRect(); setOver([i, e.clientY < r.top + r.height / 2 ? 'before' : 'after']) }}
            onDrop={(e) => { e.preventDefault(); const from = drag.current; drag.current = -1; if (!over || from < 0) return setOver(null)
              let to = over[1] === 'before' ? over[0] : over[0] + 1; if (from < to) to--; setOver(null); move(from, to) }}>
            <span class="grip" aria-hidden="true"><Ic.IGrip size={14} /></span>
            <span class="meta small">{i + 1}</span>
            <span class="tdot" style={t.color ? { background: t.color } : undefined} />
            <a class="grow" href={href('files', { tag: t.name })}>{t.name}</a>
            <span class="meta small">{t.count} files</span>
            <IconBtn label="Move up" class="sm" disabled={i === 0} onClick={() => move(i, i - 1)}><Ic.IArrowUp size={15} /></IconBtn>
            <IconBtn label="Move down" class="sm" disabled={i === list.length - 1} onClick={() => move(i, i + 1)}><Ic.IArrowDown size={15} /></IconBtn>
            <IconBtn label={`Remove ${t.name} from favorites`} class="sm" onClick={() => saveFavorites(names.filter((n) => n !== t.name), `${t.name} removed from favorites`)}><Ic.IClose size={15} /></IconBtn>
          </div>))}</div>}
    </section>
  )
}

// ---------- AI suggestions
function Suggestions() {
  const [r, setR] = useState<any>(null)
  const [q, setQ] = useState('')
  const [n, setN] = useState(20)
  const load = () => get('/api/suggest', { limit: 30 }).then(setR).catch(() => setR({ files: [], total: 0 }))
  useEffect(() => { load() }, [tagsVer.value])
  const resolve = async (body: any) => { if (await act('Saving', () => post('/api/suggest/resolve', body))) bumpTags() }
  return (
    <section class="card">
      <p class="meta">A model reads the extracted content and proposes existing or new tags. Nothing changes until you accept. The prompt, model and limits are under <a href={href('settings', {}, 'llm')}>Settings → Models</a>.</p>
      <div class="row">
        <input class="grow" placeholder="Scope: search terms (empty = recent untagged files)" value={q} onInput={(e) => setQ(e.currentTarget.value)} />
        <input type="number" class="num" min={1} max={500} value={n} onInput={(e) => setN(+e.currentTarget.value)} aria-label="How many" />
        <Btn kind="p" icon={<Ic.ISpark size={15} />} onClick={() => act('Starting', () => post('/api/suggest/run', q ? { q, filters: {}, limit: n } : { limit: n, untagged: true }),
          (r: any) => r.files ? `Analyzing ${r.files} files. Refresh when done.` : 'No files to analyze')}>Suggest</Btn>
        <IconBtn label="Refresh" onClick={load}><Ic.IRefresh /></IconBtn>
      </div>
      {!r ? <Loading /> : !r.files.length ? <p class="meta">No suggestions to review.</p> : <>
        <p class="meta">{r.total} files to review</p>
        {r.files.map((f: any) => (
          <div class="sugg-row" key={f.id}>
            <a href={href('files', { open: f.id })} class="nm">{f.path.split('/').pop()}</a>
            {f.current.length > 0 && <div class="tags">{f.current.map((t: string) => <span key={t} class="tg auto">{t}</span>)}</div>}
            <div class="row">{f.tags.map((t: any) => <button type="button" key={t.tag} class="tg sugg-tg" onClick={() => resolve({ accept: true, file_id: f.id, tags: [t.tag] })}>
              <Ic.IPlus size={12} />{t.tag}{!t.exists && <i class="meta"> new</i>}</button>)}
              <Btn onClick={() => resolve({ accept: true, file_id: f.id })}>Accept all</Btn><Btn kind="ghost" onClick={() => resolve({ accept: false, file_id: f.id })}>Dismiss</Btn></div>
          </div>
        ))}
      </>}
    </section>
  )
}

// ---------- rules
function Rules() {
  const [r, setR] = useState<any>(null)
  const load = () => get('/api/rules').then(setR)
  useEffect(() => { load() }, [tagsVer.value])
  const save = async (x: any) => { if (await act('Saving', () => post('/api/rules/save', x))) { load(); bumpTags() } }
  return (
    <section class="card">
      <div class="row"><p class="meta grow">A rule is a saved search plus the tags to apply. Rules re-run when files change: new matches get the tags, files that stop matching lose them.</p>
        <Btn kind="p" icon={<Ic.IPlus size={15} />} onClick={() => editRule(null, r?.placeholders, load)}>New rule</Btn></div>
      {!r ? <Loading /> : !r.rules.length ? <p class="meta">No rules yet.</p> :
        <div class="rules">{r.rules.map((x: any) => (
          <div key={x.id} class={cls('rule', !x.enabled && 'off')}>
            <div class="grow"><b>{x.name}</b> <span class="meta">{x.last_count ?? '-'} matches</span>
              <div class="meta small"><code>{x.query}</code> {Object.entries(x.filters).map(([k, v]) => `${k}=${([] as any[]).concat(v).join(',')}`).join(' ')}</div>
              <div class="tags">{x.tags.map((t: string) => <span key={t} class="tg">{t}</span>)}</div></div>
            <Btn onClick={() => editRule(x, r.placeholders, load)}>Edit</Btn>
            <Btn onClick={() => save({ ...x, enabled: !x.enabled })}>{x.enabled ? 'Disable' : 'Enable'}</Btn>
            <Btn kind="danger" onClick={async () => { if (await confirm('Delete rule', 'Tags this rule applied are removed too.', { ok: 'Delete', danger: true })) { await act('Deleting', () => post('/api/rules/delete', { id: x.id })); load(); bumpTags() } }}>Delete</Btn>
          </div>))}</div>}
    </section>
  )
}

function editRule(x: any, ph: string, done: () => void) {
  openModal((close) => <RuleModal x={x} ph={ph} close={() => { close(); done() }} />)
}
function RuleModal({ x, ph, close }: { x: any; ph: string; close: () => void }) {
  const fl = x?.filters || {}
  const j = (v: any) => ([] as any[]).concat(v || []).join(', ')
  const [f, setF] = useState<Record<string, string>>({ name: x?.name || '', query: x?.query || '', category: j(fl.category), ext: j(fl.ext), field: fl.field || 'all',
    tag: j(fl.tag), not_tag: j(fl.not_tag), regex: fl.regex || '', tags: (x?.tags || []).join('\n') })
  const [prev, setPrev] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.currentTarget ? e.currentTarget.value : e })
  const body = () => {
    const flt: any = {}
    if (tagList(f.category).length) flt.category = tagList(f.category)
    if (f.ext.trim()) flt.ext = f.ext.trim()
    if (f.field !== 'all') flt.field = f.field
    if (tagList(f.tag).length) flt.tag = tagList(f.tag)
    if (tagList(f.not_tag).length) flt.not_tag = tagList(f.not_tag)
    if (f.regex.trim()) flt.regex = f.regex.trim()
    return { id: x?.id || null, name: f.name.trim(), query: f.query.trim(), filters: flt, tags: f.tags.split('\n').map((s) => s.trim()).filter(Boolean), enabled: x?.enabled ?? true }
  }
  return (
    <Modal title={x ? 'Edit rule' : 'New rule'} onClose={close} wide
      foot={<><Btn onClick={close}>Cancel</Btn><Btn kind="p" busy={busy} onClick={async () => {
        setBusy(true)
        const r = await act('Saving rule', () => post('/api/rules/save', body()), (r: any) => { const s = r.run?.[0] || {}; return s.error ? 'Rule error: ' + s.error : `Saved: ${s.matched ?? '-'} match, ${s.added ?? 0} added, ${s.removed ?? 0} removed` })
        setBusy(false); if (r) { bumpTags(); close() }
      }}>Save and run</Btn></>}>
      <label class="field">Name<input value={f.name} onInput={set('name')} data-autofocus /></label>
      <label class="field">Search terms <span class="meta">(same syntax as search; optional)</span><input value={f.query} onInput={set('query')} /></label>
      <div class="grid-form">
        <label class="field">Categories<input value={f.category} onInput={set('category')} placeholder="Pictures" /></label>
        <label class="field">Extensions<input value={f.ext} onInput={set('ext')} placeholder="jpg, png" /></label>
        <label class="field">Match in<select value={f.field} onChange={set('field')}><option value="all">Everything</option><option value="fast">Name and path</option><option value="name">File name</option><option value="content">Contents</option></select></label>
        <label class="field">Must have tags<TagInput value={f.tag} onInput={set('tag')} /></label>
        <label class="field">Exclude tags<TagInput value={f.not_tag} onInput={set('not_tag')} /></label>
        <label class="field">Path regex<input value={f.regex} onInput={set('regex')} /></label>
      </div>
      <label class="field">Tags to apply <span class="meta">(one per line; placeholders: {ph})</span><textarea rows={3} value={f.tags} onInput={set('tags')} placeholder="Artists/Jay Chou" /></label>
      <Btn onClick={async () => { setPrev('…'); try { setPrev(await post('/api/rules/preview', body())) } catch (e) { setPrev({ error: (e as Error).message }) } }}>Preview matches</Btn>
      {prev === '…' ? <Loading /> : prev?.error ? <p class="err">{prev.error}</p> : prev && <div class="rprev"><p class="meta">{prev.count} files match, for example:</p>
        {prev.sample.map((s: any) => <div key={s.path} class="row small"><span class="grow brk">{s.path.split('/').pop()}</span><span class="meta">{s.tags.join(' ')}</span></div>)}</div>}
    </Modal>
  )
}
