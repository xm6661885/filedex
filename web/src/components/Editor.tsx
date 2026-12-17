// Edit page for one file (over the content area): tags with sources, AI suggestions, name,
// Inbox organize, indexed content (manual edit / re-extract), properties, delete.

import { useEffect, useState } from 'preact/hooks'
import { get, post, thumbUrl } from '../lib/api'
import { act, bumpFiles, bumpTags, storageInfo, tagsVer, filesVer } from '../lib/store'
import { href } from '../lib/router'
import { touchUI } from '../lib/tags'
import type { FileDetail } from '../lib/types'
import { cls, dt, hs } from '../lib/util'
import * as Ic from './icons'
import { Btn, FileIcon, IconBtn, Loading, Spinner, confirm } from './ui'
import { FileTags } from './TagEditor'

export function Editor({ id, fromPreview, onClose: closeAll, onPreview, onTag, onGone }:
  { id: number; fromPreview?: boolean; onClose: () => void; onPreview: (id: number) => void; onTag: (t: string) => void; onGone: () => void }) {
  const [d, setD] = useState<FileDetail | null>(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState('')
  const [name, setName] = useState('')
  const [body, setBody] = useState<string | null>(null)
  // opened from a preview: closing (×, Esc) goes back to it instead of the list
  const onClose = () => (fromPreview ? onPreview(id) : closeAll())
  const load = () => get<FileDetail>('/api/show', { id }).then((r) => { setD(r); setName(r.name); setErr('') }).catch((e) => setErr(e.message))
  useEffect(() => { load() }, [id, tagsVer.value, filesVer.value])
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape' && !document.querySelector('.modal') && !(e.target as HTMLElement).closest('input,textarea')) onClose() }
    addEventListener('keydown', key)
    return () => removeEventListener('keydown', key)
  })
  if (err) return <section class="overlay editor"><div class="ov-h"><IconBtn label="Close" onClick={onClose}><Ic.IClose /></IconBtn><h2 class="grow">Edit</h2></div><p class="err pad">{err}</p></section>
  if (!d) return <section class="overlay editor"><Loading /></section>

  const run = async (label: string, fn: () => Promise<any>, done?: string) => {
    setBusy(label); const r = await act(label, fn, done); setBusy(''); return r
  }
  const accept = async (tags?: string[]) => { if (await run('Accepting', () => post('/api/suggest/resolve', { accept: true, file_id: d.id, tags }))) bumpTags() }
  const reject = async () => { if (await run('Dismissing', () => post('/api/suggest/resolve', { accept: false, file_id: d.id }))) bumpTags() }
  const suggest = async () => {
    setBusy('suggest')
    try {
      await post('/api/suggest/run', { ids: [d.id] })
      for (let i = 0; i < 80; i++) {
        await new Promise((r) => setTimeout(r, 1500))
        const s = await get('/api/status', undefined, { quiet: true })
        if (!s.job || !s.job.running) break
      }
      bumpTags()
    } catch (e) { act('', async () => { throw e }) } finally { setBusy('') }
  }
  const rename = async () => {
    const n = name.trim()
    if (!n || n === d.name) return
    const r = await run('Renaming', () => post('/api/rename', { id: d.id, name: n }))
    if (r) { bumpFiles(); load() }
  }
  const trash = async () => {
    if (!(await confirm('Move to Trash', <>Move <b>{d.name}</b> to Trash? You can restore it for {storageInfo.value?.trash_days ?? 30} days.</>, { ok: 'Move to Trash', danger: true }))) return
    if (await run('Deleting', () => post('/api/trash', { ids: [d.id] }), 'Moved to Trash')) { bumpFiles(); onGone() }
  }
  const saveBody = async () => {
    const r = await run('Saving content', () => post('/api/edit', { path: d.path, body: body ?? '' }), 'Saved as manual content')
    if (r) { setBody(null); load() }
  }
  const reextract = async () => { if (await run('Re-extracting', () => post('/api/index_file', { path: d.path }), 'Re-extracted')) load() }
  const organize = async (category: string) => {
    const r = await run('Filing', () => post('/api/inbox/organize', { items: [{ id: d.id, category }] }))
    if (r) { if (r.errors?.length) act('', async () => { throw new Error(r.errors[0].error) }); else { bumpFiles(); load() } }
  }

  const stl = ({ pending: 'waiting for extraction', done: 'extracted', error: 'extraction failed', skip: 'not extracted (type)', manual: 'edited manually' } as any)[d.status || ''] || d.status
  const inInbox = d.category === 'Inbox'
  const dot = d.name.lastIndexOf('.')
  return (
    <section class="overlay editor" aria-label={`Edit ${d.name}`}>
      <div class="ov-h">
        <IconBtn label={fromPreview ? 'Back to preview (Esc)' : 'Close (Esc)'} onClick={onClose}>{fromPreview ? <Ic.IChevL /> : <Ic.IClose />}</IconBtn>
        <h2 class="grow ov-title">Edit · {d.name}</h2>
        <Btn icon={<Ic.IEye size={15} />} onClick={() => onPreview(d.id)}>{fromPreview ? 'Back to preview' : 'Preview'}</Btn>
        <Btn kind="danger" icon={<Ic.ITrash size={15} />} onClick={trash}>Delete</Btn>
      </div>
      <div class="ed-body">
        <div class="ed-main">
          <section class="card ed-tagcard">
            <div class="row"><h3 class="grow">Tags</h3>
              <Btn kind="ghost" busy={busy === 'suggest'} onClick={suggest} icon={<Ic.ISpark size={15} />} title="Ask the model for tag suggestions">Suggest</Btn></div>
            {d.suggestions.length > 0 && (
              <div class="sugg">
                <span class="meta small"><Ic.ISpark size={12} /> Suggested</span>
                {d.suggestions.map((t) => <button type="button" key={t} class="tg sugg-tg" onClick={() => accept([t])}><Ic.IPlus size={12} />{t}</button>)}
                <button type="button" class="link small" onClick={() => accept()}>Accept all</button>
                <button type="button" class="link small" onClick={reject}>Dismiss</button>
              </div>
            )}
            <FileTags key={d.id} d={d} onTag={onTag} autoFocus={!touchUI()} />
            <p class="meta small">Changes save right away. Shaded tags with a gear come from rules; change the rule to remove them.</p>
          </section>

          <Keywords d={d} reload={load} />

          <section class="card">
            <h3>Name</h3>
            <form class="row" onSubmit={(e) => { e.preventDefault(); rename() }}>
              <input class="grow" value={name} onInput={(e) => setName(e.currentTarget.value)} aria-label="File name"
                onFocus={(e) => { if (dot > 0) e.currentTarget.setSelectionRange(0, dot) }} />
              <Btn kind="p" type="submit" busy={busy === 'Renaming'} disabled={name.trim() === d.name}>Rename</Btn>
            </form>
            <p class="meta small">If the extension changes, the file moves to the matching category.</p>
            {inInbox && <div class="ed-org">
              <div class="small">This file is in the <b>Inbox</b>. File it into:</div>
              <div class="row">{storageInfo.value?.categories.filter((c) => !c.dirs).map((c) =>
                <Btn key={c.name} kind={c.name === d.suggested || (c.ext || []).includes((d.ext || '').toLowerCase()) ? 'p' : 's'} onClick={() => organize(c.name)}>{c.name}</Btn>)}</div>
            </div>}
          </section>

          <section class="card">
            <div class="row"><h3 class="grow">Indexed content <span class={cls('st', d.status)}>{stl}</span></h3>
              {body === null && <Btn icon={<Ic.IEdit size={14} />} onClick={() => setBody(d.body || '')}>Edit</Btn>}
              <Btn busy={busy === 'Re-extracting'} icon={<Ic.IRefresh size={14} />} onClick={reextract}>Re-extract</Btn></div>
            {d.error && <p class="err small">{d.error}</p>}
            {body === null ? <pre class="ed-text">{d.body || '(no content extracted yet)'}</pre> : <>
              <textarea rows={14} value={body} onInput={(e) => setBody(e.currentTarget.value)} aria-label="Indexed content" />
              <div class="row"><Btn kind="p" busy={busy === 'Saving content'} onClick={saveBody}>Save</Btn><Btn onClick={() => setBody(null)}>Cancel</Btn>
                <span class="meta small">Edited content is kept; extraction won't overwrite it. Re-extract switches back.</span></div>
            </>}
          </section>
        </div>
        <aside class="ed-side">
          <div class="ed-thumb" onClick={() => onPreview(d.id)} role="button" tabIndex={0} aria-label="Preview">
            {d.thumb ? <img src={thumbUrl(d.id, 640)} alt="" /> : <FileIcon r={d} size={56} />}
          </div>
          <dl class="props">
            <dt>Category</dt><dd>{d.category}</dd>
            <dt>Size</dt><dd>{hs(d.size)} <span class="meta">({d.size.toLocaleString()} B)</span></dd>
            <dt>Modified</dt><dd>{dt(d.mtime)}</dd>
            <dt>Indexed</dt><dd>{dt(d.indexed_at)}</dd>
            <dt>Plugin</dt><dd>{d.plugin || '-'}</dd>
            <dt>Path</dt><dd><code class="brk">{d.path}</code></dd>
            {d.origin && <><dt>Imported from</dt><dd><code class="brk">{d.origin}</code></dd></>}
            <dt>ID</dt><dd>{d.id}</dd>
          </dl>
          {busy && busy !== 'suggest' && <p class="meta"><Spinner size={12} /> {busy}…</p>}
        </aside>
      </div>
    </section>
  )
}

// Keywords: generated from the indexed content by a model (Settings → Models → Keywords), or set by hand.
function Keywords({ d, reload }: { d: FileDetail; reload: () => void }) {
  const [edit, setEdit] = useState<string | null>(null)
  const [busy, setBusy] = useState('')
  const save = async (words: string[]) => {
    setBusy('save')
    const r = await act('Saving keywords', () => post('/api/keywords', { id: d.id, keywords: words }), words.length ? 'Keywords saved' : 'Keywords will be generated again')
    setBusy(''); if (r) { setEdit(null); reload() }
  }
  const gen = async () => {
    setBusy('gen')
    const r = await act('Generating keywords', () => post('/api/keywords/generate', { id: d.id }), (r: any) => `${r.keywords.length} keywords`)
    setBusy(''); if (r) reload()
  }
  const st = d.kw_status === 'manual' ? 'set by hand' : d.kw_status === 'error' ? 'failed' : d.kw_status === 'done' ? 'generated' : d.body ? 'waiting' : 'no content yet'
  return (
    <section class="card">
      <div class="row"><h3 class="grow">Keywords <span class={cls('st', d.kw_status === 'error' ? 'error' : d.kw_status === 'manual' ? 'manual' : '')}>{st}</span></h3>
        {edit === null && <Btn icon={<Ic.IEdit size={14} />} onClick={() => setEdit(d.keywords.join(', '))}>Edit</Btn>}
        <Btn busy={busy === 'gen'} disabled={!d.body} icon={<Ic.ISpark size={14} />} onClick={gen}>{d.keywords.length ? 'Regenerate' : 'Generate'}</Btn></div>
      {d.kw_error && <p class="err small">{d.kw_error}</p>}
      {edit === null ? (d.keywords.length ? <div class="kws">{d.keywords.map((k) =>
        <a key={k} class="kw" href={href('files', { keyword: k })} title={`Files with keyword ${k}`}>{k}</a>)}</div>
        : <p class="meta">No keywords yet.</p>) : <>
        <textarea rows={3} value={edit} onInput={(e) => setEdit(e.currentTarget.value)} aria-label="Keywords, comma separated" />
        <div class="row"><Btn kind="p" busy={busy === 'save'} onClick={() => save(edit.split(/[,，\n]/).map((x) => x.trim()).filter(Boolean))}>Save</Btn>
          <Btn onClick={() => setEdit(null)}>Cancel</Btn>
          {d.kw_status === 'manual' && <Btn kind="ghost" onClick={() => save([])}>Use generated</Btn>}
          <span class="meta small">Comma separated. Keywords you set are kept when the content changes.</span></div>
      </>}
    </section>
  )
}
