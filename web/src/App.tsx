import { useEffect, useRef, useState } from 'preact/hooks'
import { get, post } from './lib/api'
import { go, href, route } from './lib/router'
import { authed, loadStorage, loadTagNames, pollStatus, refreshAll, status, toast } from './lib/store'
import { folderDone, folderTags, fromDrop, fromPicker, upOpen, uploads } from './lib/uploads'
import { askFolderTags, folderUploaded } from './components/BulkModals'
import { cls } from './lib/util'
import * as Ic from './components/icons'
import { Btn, DialogHost, IconBtn, MenuHost, Spinner, Toasts, TopProgress } from './components/ui'
import { UploadPanel } from './components/UploadPanel'
import { Sidebar, side } from './pages/Sidebar'
import { SearchPage } from './pages/Search'
import { DashboardPage } from './pages/Dashboard'
import { FilesPage } from './pages/Files'
import { TagsPage } from './pages/Tags'
import { SettingsPage } from './pages/Settings'
import { AgentPage } from './pages/Agent'

folderTags.ask = askFolderTags
folderDone.run = folderUploaded

export function App() {
  useEffect(() => {
    get<{ authed: boolean }>('/api/me', undefined, { quiet: true }).then((j) => (authed.value = !!j.authed)).catch(() => (authed.value = false))
  }, [])
  useEffect(() => {
    if (authed.value) { loadStorage(); loadTagNames(); pollStatus() }
  }, [authed.value])
  if (authed.value === null) return <div class="boot"><Spinner size={22} /></div>
  if (!authed.value) return <Login />
  return <Shell />
}

function Login() {
  const [pw, setPw] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (e: Event) => {
    e.preventDefault(); setErr(''); setBusy(true)
    try { await post('/api/login', { password: pw }); authed.value = true } catch (x) { setErr((x as Error).message || 'Sign in failed') } finally { setBusy(false) }
  }
  return (
    <main class="login">
      <form class="card" onSubmit={submit}>
        <h1 class="brand-lg"><Logo /> filedex</h1>
        <label class="field">Password<input type="password" autocomplete="current-password" value={pw} onInput={(e) => setPw(e.currentTarget.value)} autoFocus /></label>
        {err && <p class="err" role="alert">{err}</p>}
        <Btn kind="p" busy={busy} class="wide" type="submit">Sign in</Btn>
      </form>
    </main>
  )
}

const Logo = () => (
  <svg viewBox="0 0 32 32" width="22" height="22" aria-hidden="true"><rect x="3" y="6" width="26" height="21" rx="5" fill="var(--accent)" /><circle cx="15" cy="17.5" r="4" fill="none" stroke="#fff" stroke-width="2.2" /><path d="m18 20.5 3.2 3.2" stroke="#fff" stroke-width="2.2" stroke-linecap="round" /></svg>
)

function StorageChip() {
  if (status.value?.storage_available !== false) return null
  return <button type="button" class="chip-btn warn" onClick={() => toast('Storage path is not mounted. Browsing and searching the index still work, while uploads and file operations are paused.', 'error', { ms: 6000 })} title="Storage path is disconnected">
    <Ic.IDisc size={14} />Storage offline</button>
}

function JobChip() {
  const s = status.value
  if (!s) return null
  let txt = ''
  let spin = false
  if (s.busy === 'sync') { txt = 'Syncing'; spin = true }
  else if (s.busy === 'index') { txt = s.pending ? `Extracting · ${s.pending} left` : 'Extracting'; spin = true }
  else if (s.busy === 'thumbs') { txt = `Thumbnails · ${s.thumbs_pending} left`; spin = true }
  else if (s.busy === 'keywords') { txt = `Keywords · ${s.keywords?.todo ?? 0} left`; spin = true }
  else if (s.busy === 'embeddings') { txt = `Embeddings · ${s.embeddings?.todo ?? 0} left`; spin = true }
  else if (s.busy) { txt = ({ rebalance: 'Re-sorting', suggest: 'Suggesting tags', organize: 'Organizing' } as any)[s.busy] || s.busy; spin = true }
  else if (s.pending && s.extract_paused) txt = `${s.pending} waiting to extract`
  if (!txt) return null
  return <button type="button" class="chip-btn" onClick={() => go(href('settings', {}, 'index'))} title="Background work">
    {spin ? <Spinner size={12} /> : <Ic.IPause size={14} />}{txt}</button>
}

function Shell() {
  const r = route.value
  const fpick = useRef<HTMLInputElement>(null), dpick = useRef<HTMLInputElement>(null)
  const [upMenu, setUpMenu] = useState(false)
  const [drag, setDrag] = useState(false)
  const [spinning, setSpinning] = useState(false)
  const [sideOpen, setSideOpen] = useState(false)
  useEffect(() => { if (side.keep) side.keep = false; else setSideOpen(false) }, [r])
  useEffect(() => {
    let n = 0
    const has = (e: DragEvent) => [...(e.dataTransfer?.types || [])].includes('Files')
    const enter = (e: DragEvent) => { if (!has(e)) return; e.preventDefault(); n++; setDrag(true) }
    const over = (e: DragEvent) => { if (has(e)) e.preventDefault() }
    const leave = (e: DragEvent) => { if (!has(e)) return; if (--n <= 0) { n = 0; setDrag(false) } }
    const drop = (e: DragEvent) => { if (!has(e)) return; e.preventDefault(); n = 0; setDrag(false); fromDrop(e.dataTransfer!) }
    addEventListener('dragenter', enter); addEventListener('dragover', over); addEventListener('dragleave', leave); addEventListener('drop', drop)
    return () => { removeEventListener('dragenter', enter); removeEventListener('dragover', over); removeEventListener('dragleave', leave); removeEventListener('drop', drop) }
  }, [])
  useEffect(() => {
    if (!upMenu) return
    const off = () => setUpMenu(false)
    setTimeout(() => document.addEventListener('click', off, { once: true }), 0)
    return () => document.removeEventListener('click', off)
  }, [upMenu])
  const lib = r.view === 'search' || r.view === 'files' || r.view === 'dashboard'
  const refresh = () => { setSpinning(true); refreshAll(); setTimeout(() => setSpinning(false), 700) }
  const nav = (v: typeof r.view, label: string, Icon: any) => (
    <a href={href(v === 'files' ? 'search' : v)} aria-current={(v === 'files' ? lib : r.view === v) ? 'page' : undefined}><Icon size={17} /><span>{label}</span></a>
  )
  return (
    <div class={cls('shell', lib && 'with-side', sideOpen && 'side-open')}>
      <TopProgress />
      <header class="top">
        {lib && <IconBtn class="mob" label="Folders and tags" onClick={() => setSideOpen(!sideOpen)}><Ic.IMenu /></IconBtn>}
        <a class="brand" href={href('search')}><Logo /><span>filedex</span></a>
        <nav class="mainnav" aria-label="Main">
          {nav('files', 'Library', Ic.IFiles)}{nav('agent', 'Agent', Ic.IAgent)}{nav('tags', 'Tags', Ic.ITag)}{nav('settings', 'Settings', Ic.ISettings)}
        </nav>
        <span class="grow" />
        <StorageChip />
        <JobChip />
        <IconBtn label="Refresh" onClick={refresh} class={cls(spinning && 'spinning')}><Ic.IRefresh /></IconBtn>
        <div class="upwrap">
          <Btn kind="p" icon={<Ic.IUpload size={16} />} onClick={(e) => {
            e.stopPropagation()
            if (status.value?.storage_available === false) { toast('Storage is disconnected — cannot upload right now', 'error'); return }
            setUpMenu(!upMenu)
          }} aria-haspopup="menu" aria-expanded={upMenu}>Upload</Btn>
          {upMenu && <div class="ctx up-menu" role="menu">
            <p class="meta up-note"><Ic.IInbox size={14} /> Uploads go to the <b>Inbox</b>. File them into categories from there.</p>
            <button type="button" role="menuitem" onClick={() => fpick.current!.click()}><Ic.IFile /><span>Files…</span></button>
            <button type="button" role="menuitem" onClick={() => dpick.current!.click()}><Ic.IFolder /><span>Folder…</span></button>
            {uploads.value.length > 0 && <button type="button" role="menuitem" onClick={() => (upOpen.value = true)}><Ic.IList /><span>Show uploads</span></button>}
          </div>}
          <input ref={fpick} type="file" multiple hidden onChange={(e) => { fromPicker(e.currentTarget.files, false); e.currentTarget.value = '' }} />
          <input ref={dpick} type="file" multiple hidden {...{ webkitdirectory: true } as any} onChange={(e) => { fromPicker(e.currentTarget.files, true); e.currentTarget.value = '' }} />
        </div>
        <IconBtn label="Sign out" onClick={async () => { await post('/api/logout').catch(() => {}); authed.value = false }}><Ic.ILogout /></IconBtn>
      </header>
      {lib && <Sidebar />}
      {lib && sideOpen && <div class="scrim" onClick={() => setSideOpen(false)} />}
      <main class="main" id="main">
        {r.view === 'search' && <SearchPage />}
        {r.view === 'dashboard' && <DashboardPage />}
        {r.view === 'files' && <FilesPage />}
        {r.view === 'tags' && <TagsPage />}
        {r.view === 'settings' && <SettingsPage />}
        {r.view === 'agent' && <AgentPage />}
      </main>
      {drag && <div class="drop" aria-hidden="true"><div class="drop-in"><Ic.IUpload size={40} /><b>Drop to upload</b><span>Files and folders go to the <b>Inbox</b></span></div></div>}
      <nav class="botnav" aria-label="Main">
        {nav('files', 'Library', Ic.IFiles)}{nav('agent', 'Agent', Ic.IAgent)}{nav('tags', 'Tags', Ic.ITag)}{nav('settings', 'Settings', Ic.ISettings)}
      </nav>
      <UploadPanel />
      <Toasts />
      <DialogHost />
      <MenuHost />
    </div>
  )
}
