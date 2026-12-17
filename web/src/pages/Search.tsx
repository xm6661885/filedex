// Home: a clean search page. With a query it shows results with refine-by tag and type facets.

import { useEffect, useRef, useState } from 'preact/hooks'
import { get, streamSearch } from '../lib/api'
import { filterObj, filterQuery, pageSize, SEARCH_MODES, SORTS, defaultMode } from '../lib/query'
import { href, route, setParams } from '../lib/router'
import { filesVer, refreshVer, status, storageInfo, tagsVer } from '../lib/store'
import type { FileRow } from '../lib/types'
import { cls } from '../lib/util'
import * as Ic from '../components/icons'
import { Results } from '../components/Results'
import { TagFacets } from '../components/TagFacets'
import { Empty, IconBtn, Loading } from '../components/ui'
import { SearchBox, useGrid } from './Files'

function ModeTabs({ value, onChange }: { value: string; onChange: (m: string) => void }) {
  return (
    <div class="mode-tabs" role="group" aria-label="Search mode">
      {SEARCH_MODES.map(([k, l]) => (
        <button key={k} class={cls('mode-tab', value === k && 'on')} onClick={() => onChange(k)} type="button">
          {l}
        </button>
      ))}
    </div>
  )
}

// The landing and results views share one tree shape so the SearchBox keeps its instance (and the
// focused input, hence the phone keyboard) when the first search switches from one to the other.
export function SearchPage() {
  const p = route.value.params
  const q = p.get('q') || ''
  const sort = p.get('sort') || 'rank'
  const mode = p.get('mode') || defaultMode()
  const landing = !(q || p.getAll('tag').length || p.get('ext') || p.get('untagged'))
  const [grid, setGrid] = useGrid()
  return (
    <div class={landing ? 'landing' : 'page search-page'}>
      <div class={landing ? 'landing-in' : 'toolbar'}>
        {landing ? <h1 class="brand-xl">filedex</h1> : null}
        <SearchBox big={landing} value={q} placeholder="Search names, paths and contents"
          onSearch={(v) => landing ? (v && setParams({ q: v })) : setParams({ q: v || null, page: null }, true)} />
        {landing ? <LandingExtra mode={mode} /> : <>
          <ModeTabs value={mode} onChange={(m) => setParams({ mode: m === defaultMode() ? null : m, page: null }, true)} />
          <select value={sort} onChange={(e) => setParams({ sort: e.currentTarget.value, page: null }, true)} aria-label="Sort">
            {SORTS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          <IconBtn label={grid ? 'List view' : 'Grid view'} onClick={() => setGrid(!grid)}>{grid ? <Ic.IList /> : <Ic.IGrid />}</IconBtn>
        </>}
      </div>
      {!landing && <SearchResults q={q} mode={mode} grid={grid} />}
    </div>
  )
}

function LandingExtra({ mode }: { mode: string }) {
  const s = storageInfo.value, st = status.value
  const hasEmb = !!(st?.embeddings?.done || mode !== 'text')
  return (
    <>
      <p class="meta center small">Spaces = all words · <code>-word</code> excludes · <code>a|b</code> either · <code>"exact phrase"</code></p>
      {hasEmb && (
        <div class="row center" style={{ justifyContent: 'center', margin: '10px 0 0' }}>
          <ModeTabs value={mode} onChange={(m) => setParams({ mode: m === defaultMode() ? null : m }, true)} />
        </div>
      )}
      <div class="landing-stats meta">
        {st && <span>{st.files.toLocaleString()} files indexed</span>}
        {!!s?.inbox.files && <a href={href('files', { cat: 'Inbox' })}><Ic.IInbox size={14} /> {s.inbox.files} in Inbox</a>}
        <a href={href('dashboard')}><Ic.IDashboard size={14} /> Dashboard</a>
        <a href={href('files')}><Ic.IFiles size={14} /> Browse library</a>
      </div>
    </>
  )
}

function SearchResults({ q, mode, grid }: { q: string; mode: string; grid: boolean }) {
  const p = route.value.params
  const sort = p.get('sort') || 'rank'
  const page = Math.max(1, +(p.get('page') || 1))
  const ps = pageSize()
  const [rows, setRows] = useState<FileRow[] | null>(null)
  const [total, setTotal] = useState(0)
  const [err, setErr] = useState('')
  const [ms, setMs] = useState(0)
  const [stage, setStage] = useState('Searching')
  const flt = filterQuery(p)
  const key = JSON.stringify([q, mode, sort, page, flt])
  const prevKey = useRef('')
  useEffect(() => {
    const ac = new AbortController(), t0 = performance.now()
    const fresh = prevKey.current !== key
    prevKey.current = key
    const useStream = (mode === 'hybrid' || mode === 'semantic') && !!q.trim()
    if (fresh) {
      setRows(null)
      setErr('')
      setStage(mode === 'semantic' ? 'Encoding query with model' : mode === 'hybrid' ? 'Searching text index' : 'Searching')
    }
    const params = { ...flt, mode, q, sort: sort === 'rank' && !q ? 'mtime' : sort, limit: ps, offset: (page - 1) * ps, count: 100000 }
    const req = useStream
      ? streamSearch<{ rows: FileRow[]; total?: number }>(params, (_, label) => setStage(label), ac.signal)
      : get<{ rows: FileRow[]; total?: number }>('/api/search', params, { signal: ac.signal, quiet: true })
    req
      .then((r) => { setRows(r.rows); setTotal(r.total ?? r.rows.length); setErr(''); setMs(performance.now() - t0) })
      .catch((e) => { if (e.name !== 'AbortError') setErr(e.message) })
    return () => ac.abort()
  }, [key, filesVer.value, tagsVer.value, refreshVer.value])
  return (
    <>
      {rows && <p class="meta small">About {total.toLocaleString()} result{total === 1 ? '' : 's'} ({(ms / 1000).toFixed(2)}s)</p>}
      <TagFacets q={q} filters={flt} types />
      {err ? <p class="err pad">{err}</p> : !rows ? <Loading label={stage} /> :
        <Results rows={rows} total={total} page={page} pages={Math.max(1, Math.ceil(total / ps))} mode="search" grid={grid} highlight query={q} showCat
          bulk={{ q, filters: filterObj(p) }}
          empty={<Empty icon={<Ic.ISearch size={32} />} title={`No results for “${q}”`}>Try fewer or shorter words. Terms match anywhere in names, paths and extracted contents.</Empty>} />}
    </>
  )
}
