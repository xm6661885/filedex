// Result body shared by Library and Search: grid/list, selection bar, pager and the
// preview/edit overlays (their ids live in the URL as open= / edit=, so Back closes them).

import type { ComponentChildren } from 'preact'
import { useEffect, useState } from 'preact/hooks'
import { fileUrl, post } from '../lib/api'
import { go, href, route, setParams } from '../lib/router'
import { act, bumpFiles, storageInfo, toast } from '../lib/store'
import type { FileRow } from '../lib/types'
import * as Ic from './icons'
import { FileGrid, type GridProps } from './FileGrid'
import { Preview } from './Preview'
import { Editor } from './Editor'
import { bulkTags, defCat, organize, organizeModal, subTagModal } from './BulkModals'
import { hs } from '../lib/util'
import { Btn, Pager, confirm, openMenu } from './ui'

export type Mode = 'search' | 'inbox' | 'trash' | 'dir'

export function useSelection(rows: FileRow[], key: string) {
  const [sel, setSel] = useState<Map<number, FileRow>>(new Map())
  const [last, setLast] = useState(-1)
  useEffect(() => { setSel(new Map()); setLast(-1) }, [key])
  // after a refetch: drop rows that left the list (filed, trashed) and keep fresh copies (tags)
  useEffect(() => {
    setSel((cur) => {
      if (!cur.size) return cur
      const byId = new Map(rows.filter((r) => r.id).map((r) => [r.id!, r]))
      const m = new Map<number, FileRow>()
      for (const id of cur.keys()) { const r = byId.get(id); if (r) m.set(id, r) }
      return m
    })
  }, [rows])
  const toggle = (i: number, range: boolean) => {
    const r = rows[i]
    if (!r?.id) return
    const on = !sel.has(r.id), m = new Map(sel)
    const [a, b] = range && last >= 0 ? [Math.min(last, i), Math.max(last, i)] : [i, i]
    for (let k = a; k <= b; k++) { const x = rows[k]; if (x?.id) on ? m.set(x.id, x) : m.delete(x.id) }
    setSel(m); setLast(i)
  }
  const all = () => setSel(new Map(rows.filter((r) => r.id).map((r) => [r.id!, r])))
  const clear = () => setSel(new Map())
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input,textarea,select') || document.querySelector('.modal,.overlay')) return
      if (e.key === 'Escape' && sel.size) clear()
      if ((e.ctrlKey || e.metaKey) && e.key === 'a') { e.preventDefault(); all() }
    }
    addEventListener('keydown', k)
    return () => removeEventListener('keydown', k)
  })
  return { sel, toggle, all, clear }
}

export function Results({ rows, total, page, pages, mode, grid, highlight, query, showCat, empty, extra, sub, bulk }:
  { rows: FileRow[]; total: number; page: number; pages: number; mode: Mode; grid: boolean; highlight?: boolean; query?: string; showCat?: boolean
    empty: ComponentChildren; extra?: GridProps['extra']; sub?: GridProps['sub']; bulk?: { q: string; filters: Record<string, any> } }) {
  const p = route.value.params
  const S = useSelection(rows, route.value.view + p.toString().replace(/&?(open|edit)=\d+/g, ''))
  const openId = +(p.get('open') || 0), editId = +(p.get('edit') || 0)
  const onTag = (t: string) => go(href('files', { tag: t }))
  const open = (i: number) => {
    const r = rows[i]
    if (r.is_dir && mode === 'dir') return setParams({ dir: r.path, page: null })
    // a folder in search/tag results (or the Inbox) opens in the folder browser
    if (r.is_dir && (mode === 'search' || mode === 'inbox') && r.category) return go(href('files', { cat: r.category, dir: r.path }))
    if (mode === 'trash') return S.toggle(i, false)
    if (!r.id) return toast('This file is not indexed yet. Try again in a moment.')
    if (r.is_dir) return setParams({ edit: r.id })
    setParams({ open: r.id, edit: null })
  }
  const close = () => history.length > 1 && (p.get('open') || p.get('edit')) ? history.back() : setParams({ open: null, edit: null }, true)
  const ids = [...S.sel.keys()], sel = [...S.sel.values()]
  const trash = async (xs: number[]) => {
    const r = await act('Moving to Trash', () => post('/api/trash', { ids: xs }))
    if (!r) return
    S.clear(); bumpFiles()
    toast(`Moved ${r.trashed} to Trash`, 'ok', { action: { label: 'Undo', fn: () => act('Restoring', () => post('/api/trash/restore', { ids: xs }), 'Restored').then(bumpFiles) } })
  }
  // a tag page (one tag, no other narrowing): offer "file under a sub-tag" for the selection
  const tagHere = p.getAll('tag').length === 1 && !p.get('direct') ? p.get('tag')! : ''
  const files = sel.filter((r) => !r.is_dir)
  const download = () => {
    if (sel.length === 1 && files.length === 1) return void location.assign(fileUrl(ids[0]))
    const bytes = sel.reduce((n, r) => n + (r.size || 0), 0)
    location.assign('/api/zip?ids=' + ids.join(','))
    toast(`Downloading ${sel.length} items as one ZIP${bytes ? ` (${hs(bytes)}${sel.some((r) => r.is_dir) ? ' + folders' : ''})` : ''}. Progress shows in your browser's downloads.`, 'ok', { ms: 6000 })
  }
  const bar = S.sel.size > 0 && (
    <div class="selbar" role="toolbar" aria-label="Selection actions">
      <button type="button" class="sb-x" aria-label="Clear selection (Esc)" title="Clear selection (Esc)" onClick={S.clear}><Ic.IClose size={15} /></button>
      <b>{S.sel.size} selected</b>
      <span class="sb-sep" />
      {mode === 'trash' ? <>
        <Btn kind="p" icon={<Ic.IUndo size={15} />} onClick={async () => { const r = await act('Restoring', () => post('/api/trash/restore', { ids }), (r: any) => `Restored ${r.restored.length}`); if (r) { S.clear(); bumpFiles() } }}>Restore</Btn>
        <Btn kind="danger" onClick={async () => {
          if (!(await confirm('Delete forever', `Delete these ${ids.length} items from disk. This can't be undone.`, { ok: 'Delete forever', danger: true }))) return
          if (await act('Deleting', () => post('/api/trash/empty', { ids }), 'Deleted')) { S.clear(); bumpFiles() }
        }}>Delete forever</Btn>
      </> : <>
        {mode === 'inbox' && <InboxFileBtn sel={sel} done={S.clear} />}
        <Btn icon={<Ic.ITag size={15} />} onClick={() => bulkTags({ rows: sel })}>Tags…</Btn>
        {tagHere && <Btn icon={<Ic.ILayers size={15} />} title={`Put the selection under a sub-tag of ${tagHere}`} onClick={() => subTagModal(sel, tagHere)}>Sub-tag…</Btn>}
        {ids.length === 1 && <Btn icon={<Ic.IEdit size={15} />} onClick={() => setParams({ edit: ids[0] })}>Edit</Btn>}
        <Btn icon={<Ic.IDownload size={15} />} title={sel.length === 1 && files.length === 1 ? 'Download' : 'Download as one ZIP'} onClick={download}>{sel.length === 1 && files.length === 1 ? 'Download' : 'ZIP'}</Btn>
        <Btn kind="danger" icon={<Ic.ITrash size={15} />} onClick={() => trash(ids)}>Delete</Btn>
      </>}
      <span class="grow" />
      {S.sel.size < rows.filter((r) => r.id).length && <Btn kind="ghost" onClick={S.all}>Select page</Btn>}
    </div>
  )
  return (
    <>
      {rows.length ? <FileGrid rows={rows} grid={grid} sel={S.sel} onOpen={open} onEdit={mode === 'trash' ? undefined : (i) => setParams({ edit: rows[i].id, open: null })}
        onToggle={S.toggle} onTag={onTag} fullTags highlight={highlight} query={query} showCat={showCat} extra={extra} sub={sub} /> : empty}
      <Pager page={page} pages={pages} onPage={(n) => { setParams({ page: n > 1 ? n : null }); document.getElementById('main')?.scrollTo(0, 0) }} />
      {rows.length > 0 && <p class="meta center small">{total.toLocaleString()} item{total === 1 ? '' : 's'}{pages > 1 ? ` · page ${page} of ${pages}` : ''}</p>}
      {bar}
      {openId > 0 && !editId && <Preview id={openId} rows={rows} onClose={close} onNav={(id) => setParams({ open: id }, true)}
        onEdit={(id) => setParams({ edit: id, open: null, from: 'preview' }, true)} onTag={onTag} />}
      {editId > 0 && <Editor id={editId} fromPreview={p.get('from') === 'preview'} onClose={close} onPreview={(id) => setParams({ open: id, edit: null, from: null }, true)} onTag={onTag}
        onGone={() => setParams({ edit: null, open: null, from: null }, true)} />}
    </>
  )
}

/** Inbox selection: File = each item into its suggested category, no dialog. The arrow offers
 *  one category for all (folders keep their whole-folder category) or the per-item review. */
function InboxFileBtn({ sel, done }: { sel: FileRow[]; done: () => void }) {
  const cats = storageInfo.value?.categories || []
  const dest = (r: FileRow, cat?: string) => (!cat || (r.is_dir && !cats.find((c) => c.name === cat)?.dirs) ? defCat(r) : cat)
  const run = async (cat?: string) => {
    const items = sel.filter((r) => r.id).map((r) => ({ id: r.id!, category: dest(r, cat) }))
    if (items.some((x) => !x.category)) return organizeModal(sel)
    if (await organize(items)) done()
  }
  const where = [...new Set(sel.map((r) => dest(r)))]
  const label = where.length === 1 && where[0] && where[0] !== 'split' ? `File → ${where[0]}` : 'File'
  return <>
    <Btn kind="p" class="sb-file" title={where.length === 1 ? `Move into ${where[0]}` : 'Move each into its suggested category'} onClick={() => run()}>{label}</Btn>
    <Btn kind="p" class="sb-file-more" aria-label="File into…" title="File into…" icon={<Ic.IChevD size={15} />}
      onClick={(e) => openMenu(e, [...cats.filter((c) => !c.dirs).map((c) => ({ label: `File into ${c.name}`, fn: () => run(c.name) })), '-',
        { label: 'Review each and add tags…', icon: <Ic.IList size={16} />, fn: () => organizeModal(sel) }], 'File into')} />
  </>
}
