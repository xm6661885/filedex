// Library: the file manager. Modes: search-backed listing (All / category / tag / untagged / not-in-sub-tags),
// Inbox (file things into categories), Trash, and whole-folder categories browsed as folders.

import { useEffect, useRef, useState } from 'preact/hooks'
import { get, post, streamSearch } from '../lib/api'
import { filterObj, filterQuery, pageSize, SEARCH_MODES, SORTS } from '../lib/query'
import { go, href, route, setParams } from '../lib/router'
import { act, bumpFiles, filesVer, refreshVer, storageInfo, tagsVer } from '../lib/store'
import type { FileRow } from '../lib/types'
import { cls, hs, leaf, tagList } from '../lib/util'
import * as Ic from '../components/icons'
import { Results, type Mode } from '../components/Results'
import { TagFacets } from '../components/TagFacets'
import { CatSelect, defCat, organize, organizeAll, bulkTags } from '../components/BulkModals'
import { Btn, Empty, IconBtn, Loading, TagInput, confirm } from '../components/ui'
import { CAT_ICON, TRASH } from './Sidebar'
import { SqlPanel } from '../components/SqlPanel'

export const useGrid = () => {
  const [grid, setG] = useState(localStorage.getItem('fdx_grid') !== '0')
  return [grid, (v: boolean) => { localStorage.setItem('fdx_grid', v ? '1' : '0'); setG(v) }] as const
}

export function FilesPage() {
  const p = route.value.params
  const cat = p.get('cat') || ''
  const q = p.get('q') || ''
  const sort = p.get('sort') || (q ? 'rank' : 'mtime')
  const page = Math.max(1, +(p.get('page') || 1))
  const [grid, setGrid] = useGrid()
  const [ps, setPs] = useState(pageSize())
  const [rows, setRows] = useState<FileRow[] | null>(null)
  const [total, setTotal] = useState(0)
  const [err, setErr] = useState('')
  const [stage, setStage] = useState('Loading')
  const [adv, setAdv] = useState(false)
  const [filingAll, setFilingAll] = useState(false)
  const info = storageInfo.value
  const catInfo = info?.categories.find((c) => c.name === cat)
  const tags = p.getAll('tag'), direct = p.get('direct'), untagged = !!p.get('untagged'), kws = p.getAll('keyword')
  const narrowed = !!(q || tags.length || direct || untagged || kws.length)
  // Inbox folders open in the folder browser too (?dir=)
  const mode: Mode = cat === TRASH ? 'trash' : cat === 'Inbox' && !narrowed && !p.get('dir') ? 'inbox' : (catInfo?.dirs || cat === 'Inbox') && !narrowed ? 'dir' : 'search'
  const flt = filterQuery(p)
  const dataKey = JSON.stringify([mode, q, sort, page, ps, flt, p.get('dir')])
  const prevKey = useRef('')
  useEffect(() => {
    if (mode === 'dir' && !info) return
    const ac = new AbortController(), off = (page - 1) * ps
    const fresh = prevKey.current !== dataKey
    prevKey.current = dataKey
    const smode = String(flt.mode || 'text')
    const useStream = mode === 'search' && (smode === 'hybrid' || smode === 'semantic') && !!q.trim()
    if (fresh) {
      setRows(null); setErr('')
      setStage(useStream ? (smode === 'semantic' ? 'Encoding query with model' : 'Searching text index') : q ? 'Searching' : 'Loading')
    }
    const o = { signal: ac.signal, quiet: fresh }
    const s = sort === 'rank' && !q ? 'mtime' : sort
    const job = mode === 'inbox' ? get('/api/inbox', { sort: s === 'rank' ? 'mtime' : s, limit: ps, offset: off }, o).then((r) => [r.items.map((x: any) => ({ ...x, category: 'Inbox' })), r.total])
      : mode === 'trash' ? get('/api/trash', { limit: ps, offset: off }, o).then((r) => [r.items.map((x: any) => ({ ...x, path: x.trash_from })), r.total])
      : mode === 'dir' ? get('/api/ls', { path: p.get('dir') || info!.root + '/' + cat, sort: s === 'rank' ? 'name' : s, limit: ps, offset: off }, o)
        .then((r) => [r.entries.map((x: any) => ({ ...x, category: cat })), r.total, r])
      : useStream
        ? streamSearch({ ...flt, ...(tags.length || direct ? { fold: 1 } : {}), q, sort: s, limit: ps, offset: off, count: 100000 }, (_, label) => setStage(label), ac.signal).then((r: any) => [r.rows, r.total ?? r.rows.length])
        : get('/api/search', { ...flt, ...(tags.length || direct ? { fold: 1 } : {}), q, sort: s, limit: ps, offset: off, count: 100000 }, o).then((r) => [r.rows, r.total ?? r.rows.length])
    job.then(([r, t, ls]: any) => { setRows(r); setTotal(t); setErr(''); setLs(ls || null) }).catch((e) => { if (e.name !== 'AbortError') setErr(e.message) })
    return () => ac.abort()
  }, [dataKey, filesVer.value, tagsVer.value, refreshVer.value, !!info])
  const [ls, setLs] = useState<any>(null)
  const pages = Math.max(1, Math.ceil(total / ps))

  // ---- title / breadcrumbs
  const title = direct ? `${leaf(direct)}: not in sub-tags` : tags.length ? leaf(tags[tags.length - 1]) : untagged ? 'Untagged' : kws.length ? `Keyword: ${kws.join(', ')}` : cat === TRASH ? 'Trash' : cat || (q ? 'Search results' : 'All files')
  const TitleIcon = direct || tags.length ? Ic.ITag : untagged ? Ic.ITagOff : kws.length ? Ic.IKey : cat === TRASH ? Ic.ITrash : cat === 'Inbox' ? Ic.IInbox : CAT_ICON[cat] || (cat ? Ic.IFolder : Ic.IStorage)
  const crumbs = tags.length === 1 && tags[0].includes('/') ? tags[0].split('/') : null

  return (
    <div class="page files">
      <div class="fhead">
        <h1><TitleIcon size={22} />{crumbs ? crumbs.map((c, i) => <span key={i} class="crumb">
          {i > 0 && <Ic.IChevR size={14} />}{i < crumbs.length - 1 ? <a href={href('files', { tag: crumbs.slice(0, i + 1).join('/') })}>{c}</a> : c}</span>) : title}
          <span class="meta count">{rows ? total.toLocaleString() : ''}</span></h1>
        <span class="grow" />
        {mode === 'search' && total > 0 && <Btn icon={<Ic.ITag size={15} />} onClick={() => bulkTags({ rows: total <= (rows?.length || 0) ? rows! : [], bulk: { q, filters: filterObj(p), total } })}>Tag all {total.toLocaleString()}</Btn>}
        {mode === 'inbox' && total > 0 && <Btn kind="p" busy={filingAll} onClick={async () => {
          setFilingAll(true)
          const r = await organizeAll()
          setFilingAll(false)
          if (r && page > 1) setParams({ page: null }, true)
        }}>File all</Btn>}
        {mode === 'trash' && total > 0 && <Btn kind="danger" onClick={async () => {
          if (!(await confirm('Empty trash', `Permanently delete all ${total} items in Trash from disk. This can't be undone.`, { ok: 'Empty trash', danger: true, typed: 'empty' }))) return
          if (await act('Emptying trash', () => post('/api/trash/empty', { all: true }), 'Trash emptied')) bumpFiles()
        }}>Empty trash</Btn>}
      </div>
      {mode !== 'trash' && (
        <div class="toolbar">
          <SearchBox value={q} placeholder={cat || tags.length ? `Search in ${title}` : 'Search names, paths and contents'}
            onSearch={(v) => setParams({ q: v || null, page: null, sort: v && sort === 'mtime' ? 'rank' : p.get('sort') }, true)} />
          <select value={sort} onChange={(e) => setParams({ sort: e.currentTarget.value, page: null }, true)} aria-label="Sort">
            {SORTS.filter(([k]) => k !== 'rank' || q).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          <IconBtn label={grid ? 'List view' : 'Grid view'} onClick={() => setGrid(!grid)}>{grid ? <Ic.IList /> : <Ic.IGrid />}</IconBtn>
          {mode === 'search' && <IconBtn label="Filters and SQL query" class={cls(adv && 'on')} aria-expanded={adv} onClick={() => setAdv(!adv)}><Ic.IFilter /></IconBtn>}
          <select value={ps} onChange={(e) => { localStorage.setItem('fdx_ps', e.currentTarget.value); setPs(+e.currentTarget.value); setParams({ page: null }, true) }} aria-label="Per page">
            {[30, 60, 120, 240].map((n) => <option key={n} value={n}>{n} / page</option>)}</select>
        </div>
      )}
      {adv && mode === 'search' && <Filters scope={[tags.length ? `tag ${tags.join(' + ')}` : direct ? `${direct} (not in sub-tags)` : untagged ? 'untagged files' : '',
        cat && cat !== TRASH ? cat : '', kws.length ? `keyword ${kws.join(', ')}` : ''].filter(Boolean).join(', ')} />}
      <Chips />
      {mode === 'search' && <TagFacets q={q} filters={flt} />}
      {mode === 'dir' && ls && <DirCrumbs base={info!.root + '/' + cat} path={ls.path} cat={cat} />}
      {mode === 'inbox' && <p class="note"><Ic.IInbox size={16} /><span>Uploads wait here until you file them into a category folder. Use a row's <b>File</b> button for one item, <b>File all</b> to file everything into its suggested category, or select a few to file them together.</span></p>}
      {err ? <p class="err pad">{err}</p> : !rows ? <Loading label={stage} /> :
        <Results rows={rows} total={total} page={page} pages={pages} mode={mode} grid={mode !== 'trash' ? grid : false} highlight={!!q} query={q} showCat={!cat}
          bulk={mode === 'search' ? { q, filters: filterObj(p) } : undefined}
          extra={mode === 'inbox' ? (r) => <InboxFile r={r} /> : undefined}
          sub={mode === 'trash' ? (r) => <div class="meta small">From {r.trash_from} · deleted {new Date((r.trashed || 0) * 1000).toLocaleDateString()}</div>
            : mode === 'inbox' ? (r) => r.is_dir ? <div class="meta small">Folder · {r.files ?? '?'} files · {hs(r.size)}{r.is_project ? ' · looks like a project' : ''}</div> : null : undefined}
          empty={<EmptyFor mode={mode} q={q} narrowed={narrowed} />} />}
    </div>
  )
}

function InboxFile({ r }: { r: FileRow }) {
  const [v, setV] = useState(defCat(r))
  const [busy, setBusy] = useState(false)
  if (!r.id) return null
  return (
    <span class="ib-file" onClick={(e) => e.stopPropagation()}>
      <CatSelect r={r} value={v} onChange={setV} />
      <Btn kind="p" busy={busy} title={`Move into ${v}`} onClick={async () => { setBusy(true); await organize([{ id: r.id!, category: v }]); setBusy(false) }}>File</Btn>
    </span>
  )
}

function EmptyFor({ mode, q, narrowed }: { mode: Mode; q: string; narrowed: boolean }) {
  if (mode === 'inbox') return <Empty icon={<Ic.IInbox size={32} />} title="Inbox is empty">Uploads wait here until you file them into a category.</Empty>
  if (mode === 'trash') return <Empty icon={<Ic.ITrash size={32} />} title="Trash is empty">Deleted files stay here for {storageInfo.value?.trash_days ?? 30} days.</Empty>
  if (narrowed) return <Empty icon={<Ic.ISearch size={32} />} title="No matching files">{q ? 'Try other words, or open Filters and set Match in to include contents.' : 'Nothing carries this tag in this view.'}</Empty>
  return <Empty icon={<Ic.IUpload size={32} />} title="Nothing here yet">Drop files anywhere on the page, or use Upload. New files land in the Inbox.</Empty>
}

// The landing and results pages render separate boxes; when typing swaps one for the other,
// the new box takes over focus so typing continues.
let typing = false

export function SearchBox({ value, onSearch, placeholder, big }: { value: string; onSearch: (v: string) => void; placeholder: string; big?: boolean }) {
  const [v, setV] = useState(value)
  const inp = useRef<HTMLInputElement>(null)
  useEffect(() => {
    const el = inp.current
    if (typing && el) { typing = false; el.focus(); el.setSelectionRange(el.value.length, el.value.length) }
    return () => { if (el && document.activeElement === el) { typing = true; setTimeout(() => (typing = false), 500) } }
  }, [])
  // IME (Chinese/Japanese) composition: don't search or overwrite the text until the candidate is committed
  const [composing, setComposing] = useState(false)
  useEffect(() => { if (!composing && v.trim() !== value) setV(value) }, [value])
  useEffect(() => {
    if (composing || v.trim() === value) return
    const t = setTimeout(() => onSearch(v.trim()), 400)
    return () => clearTimeout(t)
  }, [v, composing])
  return (
    <form class={cls('search', big && 'big')} role="search" onSubmit={(e) => { e.preventDefault(); onSearch(v.trim()) }}>
      <Ic.ISearch size={big ? 20 : 17} />
      <input ref={inp} type="search" value={v} placeholder={placeholder} aria-label="Search" autocomplete="off" autoFocus={big}
        onCompositionStart={() => setComposing(true)}
        onCompositionEnd={(e) => { setComposing(false); setV(e.currentTarget.value) }}
        onInput={(e) => setV(e.currentTarget.value)} />
      {v && <button type="button" class="x" aria-label="Clear search" onClick={() => { setV(''); onSearch('') }}><Ic.IClose size={15} /></button>}
    </form>
  )
}

function Filters({ scope }: { scope: string }) {
  const p = route.value.params
  const [f, setF] = useState<Record<string, string>>(() => Object.fromEntries(['ext', 'after', 'before', 'min_size', 'max_size', 'not_tag', 'field', 'mode', 'keyword'].map((k) => [k, p.get(k) || ''])))
  const apply = (patch: Record<string, string>) => { const n = { ...f, ...patch }; setF(n); setParams({ ...n, field: n.field === 'all' ? '' : n.field, mode: n.mode === 'text' ? '' : n.mode, page: null }, true) }
  const inp = (k: string, label: string, ph: string) => <label class="field">{label}<input value={f[k]} placeholder={ph} onChange={(e) => apply({ [k]: e.currentTarget.value.trim() })} /></label>
  return (
    <div class="card adv">
      <div class="grid-form">
        {inp('ext', 'Extension', 'md, pdf')}{inp('keyword', 'Has keyword', 'vacation, work')}{inp('after', 'Modified after', '7d / 2026-01-01')}
        {inp('before', 'Modified before', '2026-10-01')}{inp('min_size', 'Min size', '1M')}{inp('max_size', 'Max size', '1G')}
        <label class="field">Exclude tags<TagInput value={f.not_tag} onInput={(v) => setF({ ...f, not_tag: v })} onEnter={() => apply({})} /></label>
        <label class="field">Match in<select value={f.field || 'all'} onChange={(e) => apply({ field: e.currentTarget.value })}>
          <option value="all">Name, path, contents and keywords</option><option value="fast">Name and path (fast)</option><option value="name">File name</option><option value="content">Contents and keywords</option><option value="keywords">Keywords only</option></select></label>
        <label class="field">Search mode<select value={f.mode || 'text'} onChange={(e) => apply({ mode: e.currentTarget.value })}>
          {SEARCH_MODES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
      </div>
      <p class="meta small">Search syntax: spaces = all terms, <code>-word</code> excludes, <code>a|b</code> either, <code>"two words"</code> exact phrase.</p>
      <div class="row"><Btn onClick={() => apply({ ext: '', after: '', before: '', min_size: '', max_size: '', not_tag: '', field: '', mode: '', keyword: '' })}>Clear filters</Btn></div>
      <SqlPanel filters={filterObj(p)} scope={scope} />
    </div>
  )
}

function Chips() {
  const p = route.value.params
  const ch: [string, string, () => void][] = []
  const tags = p.getAll('tag')
  if (p.get('cat') && (tags.length || p.get('untagged') || p.get('direct'))) ch.push(['cat', 'In ' + p.get('cat'), () => setParams({ cat: null, page: null })])
  if (tags.length > 1 || (tags.length && p.get('direct'))) tags.forEach((t, i) => ch.push(['t' + i, t, () => setParams({ tag: tags.filter((_, j) => j !== i), page: null })]))
  if (p.get('untagged') && (tags.length || p.get('q'))) ch.push(['u', 'Untagged', () => setParams({ untagged: null, page: null })])
  const kws = p.getAll('keyword')
  if (kws.length && (kws.length > 1 || tags.length || p.get('q') || p.get('cat'))) kws.forEach((k, i) => ch.push(['k' + i, 'Keyword ' + k, () => setParams({ keyword: kws.filter((_, j) => j !== i), page: null })]))
  const L: Record<string, string> = { ext: 'Type', after: 'After', before: 'Before', min_size: '≥', max_size: '≤', not_tag: 'Without', field: 'In', mode: 'Mode' }
  for (const k of Object.keys(L)) if (p.get(k)) ch.push([k, `${L[k]} ${k === 'not_tag' ? tagList(p.get(k)!).join(', ') : p.get(k)}`, () => setParams({ [k]: null, page: null })])
  if (!ch.length) return null
  return <div class="fchips">{ch.map(([k, l, fn]) => <span key={k} class="fchip">{l}<button type="button" aria-label={`Remove filter ${l}`} onClick={fn}><Ic.IClose size={13} /></button></span>)}
    {ch.length > 1 && <button type="button" class="link" onClick={() => go(href('files', p.get('cat') && !tags.length ? { cat: p.get('cat') } : {}))}>Clear all</button>}</div>
}

function DirCrumbs({ base, path, cat }: { base: string; path: string; cat: string }) {
  const rel = path.slice(base.length).split('/').filter(Boolean)
  if (!rel.length) return null
  return <nav class="dircrumbs" aria-label="Folder">
    <a href={href('files', { cat })}>{cat}</a>
    {rel.map((s, i) => <span key={i}><Ic.IChevR size={14} />{i < rel.length - 1 ? <a href={href('files', { cat, dir: base + '/' + rel.slice(0, i + 1).join('/') })}>{s}</a> : <b>{s}</b>}</span>)}
  </nav>
}
