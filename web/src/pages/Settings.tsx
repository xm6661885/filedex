import { useEffect, useRef, useState } from 'preact/hooks'
import { get, post } from '../lib/api'
import { href, route } from '../lib/router'
import { act, bumpFiles, loadStorage, pollStatus, status, storageInfo } from '../lib/store'
import { dt, hs, tagList } from '../lib/util'
import * as Ic from '../components/icons'
import { Btn, IconBtn, Loading, Modal, TagInput, confirm, openModal } from '../components/ui'
import { TagPicker } from '../components/TagPicker'
import { CAT_ICON } from './Sidebar'
import { LlmSection, PluginsSection } from './SettingsConfig'

const SECS = [['storage', 'Storage', Ic.IStorage], ['index', 'Extraction', Ic.ILayers], ['llm', 'Models', Ic.ISpark], ['plugins', 'Plugins', Ic.ICode], ['tokens', 'API tokens', Ic.ISettings]] as const

export function SettingsPage() {
  const sec = SECS.some(([k]) => k === route.value.sub) ? route.value.sub : 'storage'
  return (
    <div class="page settings">
      <nav class="subnav" aria-label="Settings sections">
        {SECS.map(([k, l, I]) => <a key={k} href={href('settings', {}, k)} aria-current={sec === k ? 'page' : undefined}><I size={16} />{l}</a>)}
      </nav>
      <div class="set-body">
        {sec === 'storage' && <StorageSection />}
        {sec === 'index' && <IndexSection />}
        {sec === 'llm' && <LlmSection />}
        {sec === 'plugins' && <PluginsSection />}
        {sec === 'tokens' && <Tokens />}
      </div>
    </div>
  )
}

// ---------- storage categories
interface Cat { name: string; old_name?: string; ext: string[]; accept: string[]; dirs: boolean; default: boolean; files?: number; folders?: number }
function StorageSection() {
  const s = storageInfo.value
  const [cats, setCats] = useState<Cat[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [chk, setChk] = useState<any>(null)
  const reset = () => s && setCats(s.categories.map((c) => ({ name: c.name, old_name: c.name, ext: [...(c.ext || [])], accept: [...(c.accept || [])], dirs: !!c.dirs, default: !!c.default, files: c.files, folders: c.folders })))
  useEffect(() => { loadStorage() }, [])
  useEffect(() => { if (s && !cats) reset() }, [s])
  if (!s || !cats) return <Loading />
  const upd = (i: number, patch: Partial<Cat>) => setCats(cats.map((c, j) => (j === i ? { ...c, ...patch } : patch.default ? { ...c, default: false } : c)))
  const addExt = (i: number, v: string) => {
    const add = v.split(/[\s,，]+/).map((x) => x.trim().toLowerCase()).filter(Boolean).map((x) => (x[0] === '.' ? x : '.' + x))
    setCats(cats.map((c, j) => j === i ? { ...c, ext: [...new Set([...c.ext, ...add])] } : { ...c, ext: c.ext.filter((x) => !add.includes(x)) }))
  }
  const save = async () => {
    setBusy(true)
    const r = await act('Saving categories', () => post('/api/storage/categories', { categories: cats.map((c) => ({ name: c.name, ...(c.old_name && c.old_name !== c.name ? { old_name: c.old_name } : {}), ...(c.dirs ? { dirs: true } : { ...(c.default ? { default: true } : { ext: c.ext }), ...(c.accept.length ? { accept: c.accept } : {}) }) })) }), 'Categories saved')
    setBusy(false)
    if (r) { await loadStorage(); setCats(null); bumpFiles(); if (r.misplaced) rebalance() }
  }
  const rebalance = async () => {
    const r = await act('Checking', () => get('/api/storage/rebalance'))
    if (!r) return
    if (!r.count) return act('', async () => 'ok', 'All files are in the right categories')
    openModal((close) => <Modal title={`Re-sort ${r.count} files`} onClose={close} wide foot={<><Btn onClick={close}>Cancel</Btn>
      <Btn kind="p" onClick={async () => { if (await act('Starting', () => post('/api/storage/rebalance', {}), 'Re-sort started')) { close(); pollStatus() } }}>Start</Btn></>}>
      <p class="meta">Move files to the category their extension now belongs to. IDs and tags stay.</p>
      <div class="tbl">{r.ops.slice(0, 300).map((o: any) => <div key={o.src} class="row small"><span class="grow brk">{o.src.split('/').pop()}</span><b>{o.category}</b></div>)}</div>
    </Modal>)
  }
  const check = async () => { setChk('…'); try { setChk(await get('/api/storage/check')) } catch (e) { setChk({ error: (e as Error).message }) } }
  return (
    <>
      <section class="card"><h2>Storage folder</h2>
        <p><code>{s.root}</code> · {hs(s.free_bytes)} free of {hs(s.total_bytes)} · Inbox {s.inbox.files} · Trash {s.trash.files}</p>
        <p class="meta">Folders are flat, one per file type; tags hold every other structure. Uploads land in the Inbox until you file them. Whole-folder categories (like Projects) keep each folder as is.</p></section>
      <section class="card">
        <div class="row"><h2 class="grow">Categories</h2><Btn icon={<Ic.IPlus size={14} />} onClick={() => { const i = cats.findIndex((c) => c.default); const n = [...cats]; n.splice(i < 0 ? n.length : i, 0, { name: 'New category', ext: [], accept: [], dirs: false, default: false }); setCats(n) }}>Add category</Btn></div>
        <p class="meta">Matched top to bottom; the first category listing an extension wins. Unmatched files go to the default category.</p>
        {cats.map((c, i) => {
          const I = CAT_ICON[c.name] || (c.dirs ? Ic.IPackage : Ic.IFolder)
          return (
            <div class="catrow" key={i}>
              <div class="cat-h">
                <I size={18} /><input class="cn" value={c.name} onInput={(e) => upd(i, { name: e.currentTarget.value.trim() })} aria-label="Name" />
                <select class="ct-type" value={c.dirs ? 'dirs' : c.default ? 'default' : 'ext'} onChange={(e) => { const v = e.currentTarget.value; upd(i, { dirs: v === 'dirs', default: v === 'default', ext: v === 'ext' ? c.ext : [] }) }} aria-label="Type">
                  <option value="ext">Flat (by extension)</option><option value="default">Default (everything else)</option><option value="dirs">Whole folders</option></select>
                <span class="meta ct-info">{c.old_name ? (c.dirs ? `${c.folders ?? 0} folders` : `${c.files ?? 0} files`) : 'new'}{c.old_name && c.old_name !== c.name ? ` · was ${c.old_name}` : ''}</span>
                <span class="ct-act"><IconBtn label="Move up" class="sm" disabled={!i} onClick={() => { const n = [...cats]; [n[i - 1], n[i]] = [n[i], n[i - 1]]; setCats(n) }}><Ic.IArrowUp size={15} /></IconBtn>
                <IconBtn label="Move down" class="sm" disabled={i === cats.length - 1} onClick={() => { const n = [...cats]; [n[i + 1], n[i]] = [n[i], n[i + 1]]; setCats(n) }}><Ic.IArrowUp size={15} style={{ transform: 'rotate(180deg)' }} /></IconBtn>
                <IconBtn label={`Delete ${c.name}`} class="sm" onClick={() => (c.files || c.folders) ? act('', async () => { throw new Error(`${c.name} has files. Move them out first.`) }) : setCats(cats.filter((_, j) => j !== i))}><Ic.ITrash size={15} /></IconBtn></span>
              </div>
              {!c.dirs && !c.default && <div class="exts">{c.ext.map((x) => <button type="button" key={x} class="ext" title={`Remove ${x}`} onClick={() => upd(i, { ext: c.ext.filter((y) => y !== x) })}>{x}<Ic.IClose size={11} /></button>)}
                <input placeholder="+ ext, Enter" aria-label={`Add extension to ${c.name}`} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addExt(i, e.currentTarget.value); e.currentTarget.value = '' } }} /></div>}
              {!c.dirs && <div class="exts acc"><span class="meta small" title="Files of these types may be filed here by hand (they still go to their own category automatically); check/rebalance leave them here">Also holds:</span>
                {c.accept.map((x) => <button type="button" key={x} class="ext" title={`Remove ${x}`} onClick={() => upd(i, { accept: c.accept.filter((y) => y !== x) })}>{x}<Ic.IClose size={11} /></button>)}
                <input placeholder="+ ext, Enter" aria-label={`Extensions ${c.name} also holds`} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); const add = e.currentTarget.value.split(/[\s,]+/).filter(Boolean).map((x) => (x.startsWith('.') ? x : '.' + x).toLowerCase()); upd(i, { accept: [...new Set([...c.accept, ...add])] }); e.currentTarget.value = '' } }} /></div>}
            </div>
          )
        })}
        <div class="row sticky-act"><Btn kind="p" busy={busy} onClick={save}>Save categories</Btn><Btn onClick={reset}>Discard changes</Btn></div>
      </section>
      <section class="card"><h2>Check and repair</h2>
        <p class="meta">After changing files outside filedex (Samba, openlist…), sync the index and check the layout.</p>
        <div class="row">
          <Btn icon={<Ic.IRefresh size={14} />} onClick={() => act('Starting sync', () => post('/api/sync', {}), 'Sync started').then(pollStatus)}>Sync index</Btn>
          <Btn onClick={rebalance}>Preview re-sort</Btn><Btn onClick={check}>Check layout</Btn></div>
        {chk === '…' ? <Loading /> : chk?.error ? <p class="err">{chk.error}</p> : chk && (chk.problems.length ? <FixList ps={chk.problems} done={check} /> : <p class="meta">Layout is clean.</p>)}
      </section>
    </>
  )
}
function FixList({ ps, done }: { ps: any[]; done: () => void }) {
  const [on, setOn] = useState(new Set(ps.map((p) => p.path)))
  const kind: any = { stray_root_file: 'Stray file at root', nested_dir: 'Subfolder in flat category', wrong_category: 'Wrong category', unknown_top_dir: 'Unknown folder' }
  return <>
    <div class="tbl">{ps.map((p) => <label key={p.path} class="row small ck"><input type="checkbox" checked={on.has(p.path)} onChange={() => { const s = new Set(on); s.has(p.path) ? s.delete(p.path) : s.add(p.path); setOn(s) }} />
      <span class="grow brk">{p.path}</span><span>{kind[p.kind] || p.kind}</span></label>)}</div>
    <Btn onClick={async () => { if (await act('Moving', () => post('/api/storage/fix', { paths: [...on] }), `Moved ${on.size} to Inbox`)) { loadStorage(); done() } }}>Move selected to Inbox</Btn>
  </>
}

// Shown only while work remains; hidden once everything is done.
function Progress({ label, done, total }: { label: string; done: number; total: number }) {
  return <div class="bar thumbs-bar" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={total} aria-valuenow={done}
    title={`${done} / ${total}`}><i style={{ width: `${done * 100 / total}%` }} /></div>
}

// ---------- extraction + thumbnails + console
function IndexSection() {
  const s = status.value
  const [errs, setErrs] = useState<any[] | null>(null)
  const [skip, setSkip] = useState<any[]>([])
  const [cfg, setCfg] = useState<any>(null)
  useEffect(() => {
    pollStatus()
    get('/api/errors').then(setErrs).catch(() => setErrs([]))
    get('/api/skipped').then((r) => setSkip(r.extensions)).catch(() => {})
    get('/api/config').then(setCfg).catch(() => {})
  }, [])
  const call = (path: string, body: any, msg: string) => act('Working', () => post(path, body), msg).then(() => setTimeout(pollStatus, 600))
  const autoThumbs = cfg?.storage?.auto_thumbs !== false, autoExtract = !!cfg?.storage?.auto_extract, autoKw = !!cfg?.keywords?.enabled, autoEmb = !!cfg?.embeddings?.enabled
  // k = "storage.auto_extract" etc.: re-read the config so nothing edited elsewhere is overwritten
  const setAuto = async (k: string, v: boolean) => {
    const c = await get('/api/config'); const [sec, key] = k.split('.'); (c[sec] ??= {})[key] = v
    if (await act('Saving', () => post('/api/config', c), 'Saved')) setCfg(c)
  }
  const auto = (k: string, on: boolean, label: string, help: string) => cfg &&
    <label class="ck auto-ck"><input type="checkbox" checked={on} onChange={(e) => setAuto(k, e.currentTarget.checked)} />
      <span>{label}<span class="meta small">{help}</span></span></label>
  const retryEmpty = async () => {
    const r = await act('Checking', () => post('/api/reextract', { scope: 'incomplete', dry_run: true }))
    if (!r) return
    if (!r.count) return act('', async () => 0, 'No empty AI results found')
    if (await confirm('Retry empty AI results', `${r.count} files were marked extracted, but the model returned nothing for them (e.g. images with only size/EXIF lines). Queue them again?`, { ok: `Queue ${r.count}` }))
      act('Queuing', () => post('/api/reextract', { scope: 'incomplete' })).then(() => call('/api/extract', {}, `Queued ${r.count} files`))
  }
  if (!s) return <Loading />
  const by = s.by_status || {}
  const kw: any = s.keywords || {}
  const emb: any = s.embeddings || {}
  const th = s.thumbs || { total: 0, done: 0, failed: 0, pending: s.thumbs_pending || 0 }
  const stat = (n: any, l: string) => <div class="stat"><b>{n ?? 0}</b><span class="meta">{l}</span></div>
  return (
    <>
      <section class="card">
        <div class="row"><h2 class="grow">Content extraction</h2>
          <span class="meta">{s.busy === 'index' ? 'Extracting…' : s.busy === 'sync' ? 'Syncing…' : s.extract_paused ? 'Paused' : s.pending ? 'Waiting' : 'All done'}</span></div>
        <p class="meta">Text, image descriptions and audio tags are extracted in small batches so you can search by content. RAM is tight here, so only one batch runs at a time.</p>
        <div class="stats">{stat(s.files, 'Files')}{stat(s.pending, 'To extract')}{stat(by.done, 'Extracted')}{stat(by.error, 'Failed')}{stat(by.skip, 'Skipped')}{stat(s.manual || by.manual, 'Edited')}{stat(hs(s.total_size), 'Size')}{stat(hs(s.db_bytes), 'Index')}</div>
        {s.files > 0 && s.pending > 0 && <Progress label="Extraction progress" done={s.files - s.pending} total={s.files} />}
        {s.last_error && <p class="err small">{s.last_error}</p>}
        <div class="row">
          <Btn kind="p" icon={<Ic.IPlay size={14} />} disabled={s.busy === 'index' || (!s.pending && !s.extract_paused)} onClick={() => call('/api/extract', {}, 'Extraction resumed')}>Resume</Btn>
          <Btn icon={<Ic.IPause size={14} />} disabled={s.extract_paused && s.busy !== 'index'} onClick={() => call('/api/stop', { kind: 'extract' }, 'Extraction paused')}>Pause</Btn>
          <Btn onClick={() => act('Retrying', () => post('/api/reextract', { scope: 'errors' })).then(() => call('/api/extract', {}, 'Retrying failed'))}>Retry failed</Btn>
          <Btn onClick={retryEmpty}>Retry empty AI results…</Btn>
          <Btn kind="danger" onClick={async () => { if (await confirm('Re-extract everything', 'All files except edited ones are extracted again. Model calls for images and code will take a long time.', { ok: 'Re-extract', danger: true, typed: 're-extract' })) act('Queuing', () => post('/api/reextract', { scope: 'all' })).then(() => call('/api/extract', {}, 'Re-queued')) }}>Re-extract everything…</Btn>
        </div>
        {auto('storage.auto_extract', autoExtract, 'Extract automatically',
          'New and changed files (uploads, filing, syncs) are extracted in the background without pressing Resume. Off: files wait until you press Resume.')}
      </section>
      <section class="card">
        <div class="row"><h2 class="grow">Keywords</h2><span class="meta">{kw.running ? 'Generating…' : kw.paused ? 'Paused' : kw.todo ? (autoKw || kw.requested ? `${kw.todo} waiting` : `${kw.todo} without keywords`) : 'All done'}</span></div>
        <p class="meta">Search keywords a model picks from each file's extracted content. They run as their own background job, separate from extraction and thumbnails, once a file has content.
          Provider, prompt and limits are under <a href={href('settings', {}, 'llm')}>Models</a>.</p>
        <div class="stats">{stat(kw.todo, 'Waiting')}{stat(kw.done, 'Generated')}{stat(kw.error, 'Failed')}{stat(kw.manual, 'Set by hand')}</div>
        {kw.running && (kw.done || 0) + (kw.todo || 0) > 0 && <Progress label="Keyword progress" done={kw.done || 0} total={(kw.done || 0) + (kw.todo || 0)} />}
        <div class="row">
          <Btn kind="p" icon={<Ic.IPlay size={14} />} disabled={kw.running || !kw.todo} onClick={() => call('/api/keywords/generate', { scope: 'todo' }, 'Generating keywords')}>{autoKw ? 'Resume' : 'Generate now'}</Btn>
          <Btn icon={<Ic.IPause size={14} />} disabled={!kw.running && (kw.paused || (!autoKw && !kw.requested))} onClick={() => call('/api/stop', { kind: 'keywords' }, 'Keywords paused')}>Pause</Btn>
          <Btn disabled={!kw.error} onClick={() => call('/api/keywords/generate', { scope: 'errors' }, 'Retrying failed keywords')}>Retry failed</Btn>
          <Btn onClick={async () => { if (await confirm('Regenerate all keywords', 'Every generated keyword list is made again (hand-set ones stay). Old keywords stay searchable until replaced.', { ok: 'Regenerate' })) call('/api/keywords/generate', { scope: 'all' }, 'Queued') }}>Regenerate all…</Btn>
        </div>
        {auto('keywords.enabled', autoKw, 'Generate automatically',
          'Files that get content (new uploads, re-extractions) get keywords in the background, about one model call per file. Off: nothing runs unless you press Generate now or use a file\'s edit page.')}
      </section>
      <section class="card">
        <div class="row"><h2 class="grow">Embeddings</h2><span class="meta">{emb.running ? 'Generating…' : emb.paused ? 'Paused' : emb.todo ? (autoEmb || emb.requested ? `${emb.todo} waiting` : `${emb.todo} without embeddings`) : 'All done'}</span></div>
        <p class="meta">Dense vectors for semantic and hybrid search, built from each file's extracted content and keywords in its own low-memory background job.
          Provider, model and dimensions are under <a href={href('settings', {}, 'llm')}>Models</a>.{emb.model ? ` Active: ${emb.model}.` : ''}</p>
        <div class="stats">{stat(emb.todo, 'Waiting')}{stat(emb.done, 'Embedded')}{stat(emb.error, 'Failed')}</div>
        {emb.running && (emb.done || 0) + (emb.todo || 0) > 0 && <Progress label="Embedding progress" done={emb.done || 0} total={(emb.done || 0) + (emb.todo || 0)} />}
        <div class="row">
          <Btn kind="p" icon={<Ic.IPlay size={14} />} disabled={emb.running || !emb.todo} onClick={() => call('/api/embeddings/generate', { scope: 'todo' }, 'Generating embeddings')}>{autoEmb ? 'Resume' : 'Generate now'}</Btn>
          <Btn icon={<Ic.IPause size={14} />} disabled={!emb.running && (emb.paused || (!autoEmb && !emb.requested))} onClick={() => call('/api/stop', { kind: 'embeddings' }, 'Embeddings paused')}>Pause</Btn>
          <Btn disabled={!emb.error} onClick={() => call('/api/embeddings/generate', { scope: 'errors' }, 'Retrying failed embeddings')}>Retry failed</Btn>
          <Btn onClick={async () => { if (await confirm('Re-embed all files', 'Every file with content is embedded again in the background. Existing vectors stay searchable until replaced.', { ok: 'Re-embed' })) call('/api/embeddings/generate', { scope: 'all' }, 'Queued') }}>Re-embed all…</Btn>
        </div>
        {auto('embeddings.enabled', autoEmb, 'Generate automatically',
          'New and changed files with content get embedded sequentially in small batches. Off by default: nothing runs unless you press Generate now.')}
      </section>
      <section class="card">
        <div class="row"><h2 class="grow">Thumbnails</h2><span class="meta">{s.busy === 'thumbs' ? 'Generating…' : s.thumbs_paused && s.thumbs_pending ? 'Paused' : s.thumbs_pending ? `${s.thumbs_pending} waiting` : 'All done'}</span></div>
        <p class="meta">Grid thumbnails for images and videos are made ahead of time, in small batches after scans and uploads, so browsing never decodes full files. Files without one show a type icon.</p>
        <div class="stats">{stat(th.total, 'Images + videos')}{stat(th.pending, 'Waiting')}{stat(th.done, 'Made')}{stat(th.failed, 'Failed')}{stat(th.total ? Math.floor(th.done * 100 / th.total) + '%' : '—', 'Done')}</div>
        {th.total > 0 && th.done + th.failed < th.total && <Progress label="Thumbnail progress" done={th.done + th.failed} total={th.total} />}
        <div class="row">
          <Btn kind="p" icon={<Ic.IPlay size={14} />} disabled={!s.thumbs_pending || s.busy === 'thumbs'} onClick={() => call('/api/thumbs', {}, 'Generating thumbnails')}>Generate now</Btn>
          <Btn icon={<Ic.IPause size={14} />} disabled={s.thumbs_paused && s.busy !== 'thumbs'} onClick={() => call('/api/stop', { kind: 'thumbs' }, 'Thumbnails paused')}>Pause</Btn>
          <Btn onClick={async () => { if (await confirm('Redo all thumbnails', 'Every image and video thumbnail is made again in the background.', { ok: 'Redo' })) call('/api/thumbs', { force: true }, 'Queued') }}>Redo all…</Btn>
        </div>
        {auto('storage.auto_thumbs', autoThumbs, 'Generate automatically',
          'Thumbnails for new images and videos are made in small batches whenever nothing else is running; they give way to extraction and your own actions. Off: only Generate now makes them.')}
      </section>
      <Console />
      <section class="card"><h2>Recent errors</h2>
        {!errs ? <Loading /> : !errs.length ? <p class="meta">No errors.</p> : <div class="tbl">{errs.map((r) =>
          <div key={r.id} class="row small"><a href={href('files', { edit: r.id })} class="brk">{r.path.split('/').pop()}</a><span class="meta">{r.plugin}</span><span class="err grow">{r.error}</span></div>)}</div>}
      </section>
      <section class="card"><h2>Skipped types</h2><p class="meta">No plugin extracts these, so they're searchable by name and metadata only. Assign a plugin under Plugins.</p>
        <div class="tags">{skip.map((r) => <span key={r.ext} class="tg">{r.ext || '(no ext)'} <span class="meta">{r.count}</span></span>)}</div></section>
    </>
  )
}

function Console() {
  const [lines, setLines] = useState<[number, number, string][]>([])
  const seq = useRef(0), box = useRef<HTMLPreElement>(null)
  useEffect(() => {
    let t: number, alive = true
    const tick = async () => {
      try {
        const r = await get('/api/log', { since: seq.current }, { quiet: true })
        if (r.seq < seq.current) { seq.current = 0; setLines([]) }
        const fresh = r.lines.filter((l: any) => l[0] > seq.current)
        if (fresh.length) {
          const b = box.current, atB = b ? b.scrollHeight - b.scrollTop - b.clientHeight < 30 : true
          seq.current = r.seq; setLines((x) => [...x, ...fresh].slice(-400))
          if (atB) setTimeout(() => box.current && (box.current.scrollTop = box.current.scrollHeight), 0)
        }
      } catch { /* ignore */ }
      if (alive && !document.hidden) t = window.setTimeout(tick, 2000)
    }
    tick()
    return () => { alive = false; clearTimeout(t) }
  }, [])
  return <section class="card"><h2>Console</h2><pre ref={box} class="console">{lines.map(([, ts, m]) => new Date(ts * 1000).toLocaleTimeString() + '  ' + m).join('\n')}</pre></section>
}

// ---------- tokens
type Tok = { id: string; name: string; created: number; last_used: number | null; token: string | null; write: boolean; allow: string[]; deny: string[]; dav: boolean; dav_flat: boolean; dav_extra: boolean }
const accessText = (t: Tok) => (t.write ? 'Read and write' : 'Read only') + (t.allow.length ? ` · only ${t.allow.join(', ')}` : ' · all files') + (t.deny.length ? ` · never ${t.deny.join(', ')}` : '') + (t.dav ? ' · WebDAV' : '')
function Tokens() {
  const [ts, setTs] = useState<Tok[] | null>(null)
  const load = () => get('/api/tokens').then(setTs).catch(() => setTs([]))
  useEffect(() => { load() }, [])
  const edit = (t?: Tok) => openModal((close) => <TokenEdit t={t} close={close} done={load} />)
  return (
    <section class="card"><div class="row"><h2 class="grow">API tokens</h2><Btn kind="p" icon={<Ic.IPlus size={15} />} onClick={() => edit()}>New token</Btn></div>
      <p class="meta">For apps and scripts: send <code>Authorization: Bearer &lt;token&gt;</code>. Each token is read-only or read/write, and can be limited to files with
        certain tags (sub-tags and files inside tagged folders included); blocked tags win over allowed ones. A limited token only reaches search, files, previews,
        downloads and tagging inside its tags; the agent, SQL, rules and admin pages answer 403. No token can change settings.</p>
      {!ts ? <Loading /> : !ts.length ? <p class="meta">No tokens yet.</p> : <div class="tbl">{ts.map((t) => (
        <div key={t.id} class="row small tok-row"><div class="grow"><b>{t.name}</b> <code>{t.id}</code>
          <div class="meta">{accessText(t)}</div><div class="meta">created {dt(t.created)} · used {t.last_used ? dt(t.last_used) : 'never'}</div>
          {t.token ? <div class="row small"><code class="grow tok-secret">{t.token}</code><Btn onClick={() => act('Copying', () => navigator.clipboard.writeText(t.token!), 'Copied')}>Copy</Btn></div>
            : <div class="meta">Secret not stored (older token). <a href="#" onClick={async (e) => { e.preventDefault(); if (await confirm('New secret', 'The current secret stops working; clients must be updated.', { ok: 'Reset' })) { await act('Resetting', () => post('/api/tokens/reset', { id: t.id }), 'New secret'); load() } }}>Reset secret</a> to see one.</div>}</div>
          <Btn icon={<Ic.IEdit size={14} />} onClick={() => edit(t)}>Access</Btn>
          <Btn kind="danger" onClick={async () => { if (await confirm('Revoke token', 'Clients using it lose access.', { ok: 'Revoke', danger: true })) { await act('Revoking', () => post('/api/tokens/revoke', { id: t.id }), 'Revoked'); load() } }}>Revoke</Btn></div>))}</div>}
    </section>
  )
}

function TokenEdit({ t, close, done }: { t?: Tok; close: () => void; done: (r: any) => void }) {
  const [name, setName] = useState(t?.name || '')
  const [write, setWrite] = useState(t ? t.write : false)
  const [allow, setAllow] = useState((t?.allow || []).join(', '))
  const [deny, setDeny] = useState((t?.deny || []).join(', '))
  const [dav, setDav] = useState(!!t?.dav)
  const [flat, setFlat] = useState(!!t?.dav_flat)
  const [extra, setExtra] = useState(!!t?.dav_extra)
  const [busy, setBusy] = useState(false)
  const pick = (cur: string, set: (v: string) => void) => openModal((c) => <TagPicker onSelect={(xs) => { set([...tagList(cur), ...xs].join(', ')); c() }} onClose={c} selected={tagList(cur)} />)
  const save = async () => {
    setBusy(true)
    const body = { name: name.trim() || 'token', write, allow: tagList(allow), deny: tagList(deny), dav, dav_flat: flat, dav_extra: extra }
    const r = await act(t ? 'Saving' : 'Creating', () => post(t ? '/api/tokens/update' : '/api/tokens/create', t ? { id: t.id, ...body } : body), t ? 'Saved' : 'Token created')
    setBusy(false)
    if (r) { done(r); close() }
  }
  return (
    <Modal title={t ? `Access for ${t.name}` : 'New API token'} onClose={close} wide
      foot={<><Btn onClick={close}>Cancel</Btn><Btn kind="p" busy={busy} onClick={save}>{t ? 'Save' : 'Create token'}</Btn></>}>
      <label class="field">Name<input value={name} placeholder="e.g. iPhone, backup script" onInput={(e) => setName(e.currentTarget.value)} autoFocus /></label>
      <fieldset class="fu-after"><legend>Permission</legend>
        <label class="ck"><input type="radio" name="tok-w" checked={!write} onChange={() => setWrite(false)} /><span><b>Read only</b> <span class="meta">— search, view, download</span></span></label>
        <label class="ck"><input type="radio" name="tok-w" checked={write} onChange={() => setWrite(true)} /><span><b>Read and write</b> <span class="meta">— also upload, tag, edit, rename, move to Trash</span></span></label>
      </fieldset>
      <label class="field">Only files with these tags <span class="meta">(empty = all files)</span>
        <div class="row"><div class="grow"><TagInput value={allow} onInput={setAllow} placeholder="SCNU" /></div><Btn onClick={() => pick(allow, setAllow)} icon={<Ic.ISearch size={14} />}>Pick</Btn></div></label>
      <label class="field">Never files with these tags <span class="meta">(wins over the list above)</span>
        <div class="row"><div class="grow"><TagInput value={deny} onInput={setDeny} placeholder="SCNU/Private" /></div><Btn onClick={() => pick(deny, setDeny)} icon={<Ic.ISearch size={14} />}>Pick</Btn></div></label>
      {(tagList(allow).length > 0 || tagList(deny).length > 0) && write && <p class="meta small">Uploads with this token must carry one of its allowed tags (and none of the blocked ones), so the file stays visible to it.</p>}
      <fieldset class="fu-after"><legend>WebDAV (read only)</legend>
        <label class="ck"><input type="checkbox" checked={dav} onChange={(e) => setDav(e.currentTarget.checked)} /><span><b>Allow WebDAV</b> <span class="meta">— mount <code>{location.origin}/dav/</code>, any user name, this token as password. Tags become folders.</span></span></label>
        {dav && <>
          <label class="ck"><input type="checkbox" checked={flat} onChange={(e) => setFlat(e.currentTarget.checked)} /><span>List sub-tags' files in parent folders too <span class="meta">— otherwise a tag folder shows only files tagged with it directly</span></span></label>
          <label class="ck"><input type="checkbox" checked={extra} onChange={(e) => setExtra(e.currentTarget.checked)} /><span>Add <code>_Untagged</code> and <code>_Categories</code> folders</span></label>
        </>}
      </fieldset>
    </Modal>
  )
}
