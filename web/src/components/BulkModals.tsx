// Bulk tag editing (selection or whole result) and Inbox organize.

import { useEffect, useMemo, useState } from 'preact/hooks'
import { get, post } from '../lib/api'
import { go, href } from '../lib/router'
import { act, bumpFiles, bumpTags, storageInfo, tagNames, toast } from '../lib/store'
import type { FolderInfo, FolderPlan } from '../lib/uploads'
import { tagFiles, touchUI } from '../lib/tags'
import type { FileRow } from '../lib/types'
import { hs, tagName } from '../lib/util'
import * as Ic from './icons'
import { Btn, Modal, openModal } from './ui'
import { TagEditor, useTagList, type Chip } from './TagEditor'

export function bulkTags(o: { rows: FileRow[]; bulk?: { q: string; filters: Record<string, any>; total: number } }) {
  openModal((close) => <BulkTags {...o} close={close} />)
}

function BulkTags({ rows, bulk, close }: { rows: FileRow[]; bulk?: { q: string; filters: Record<string, any>; total: number }; close: () => void }) {
  const n = bulk ? bulk.total : rows.length
  const low = (s: string) => s.toLowerCase()
  // current tags with how many of the files carry them: from the rows, or (whole result
  // beyond this page) counted on the server
  const fromRows = useMemo(() => {
    const m = new Map<string, number>()
    for (const r of rows) for (const t of r.tags || []) m.set(tagName(t), (m.get(tagName(t)) || 0) + 1)
    return [...m]
  }, [rows])
  const [counts, setCounts] = useState<[string, number][]>(bulk && !rows.length ? [] : fromRows)
  useEffect(() => {
    if (!bulk || rows.length) return
    get<{ key: string; count: number }[]>('/api/facets', { ...bulk.filters, q: bulk.q, by: 'tag', limit: 200 }, { quiet: true })
      .then((r) => setCounts(r.map((x) => [x.key, x.count]))).catch(() => {})
  }, [])
  const [adds, setAdds] = useState<string[]>([])
  const [rm, setRm] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const has = (xs: string[], t: string) => xs.some((x) => low(x) === low(t))
  const cur = new Map(counts.map(([t, c]) => [low(t), [t, c] as const]))
  const chips: Chip[] = [...counts].sort((a, b) => b[1] - a[1]).map(([t, c]) => ({ tag: t, n: c, state: has(rm, t) ? 'rm' : has(adds, t) ? 'add' : undefined }))
  for (const a of adds) if (!cur.has(low(a))) chips.push({ tag: a, state: 'add' })
  const onAdd = (t: string) => {
    if (has(rm, t)) return setRm(rm.filter((x) => low(x) !== low(t)))
    const c = cur.get(low(t))
    if (c && c[1] >= n) return
    if (!has(adds, t)) setAdds([...adds, t])
  }
  const onRemove = (t: string) => {
    if (has(adds, t)) return setAdds(adds.filter((x) => low(x) !== low(t)))
    if (cur.has(low(t)) && !has(rm, t)) setRm([...rm, cur.get(low(t))![0]])
  }
  const onReplace = (oldTag: string, newTag: string) => {
    if (low(oldTag) === low(newTag)) return
    setAdds((curAdds) => {
      const nextAdds = curAdds.filter((x) => low(x) !== low(oldTag))
      const c = cur.get(low(newTag))
      return (c && c[1] >= n) || has(nextAdds, newTag) ? nextAdds : [...nextAdds, newTag]
    })
    setRm((curRm) => {
      let nextRm = curRm.filter((x) => low(x) !== low(newTag))
      if (cur.has(low(oldTag)) && !has(nextRm, oldTag)) nextRm = [...nextRm, cur.get(low(oldTag))![0]]
      return nextRm
    })
  }
  const apply = async () => {
    const a = adds, r = rm
    if (!a.length && !r.length) return close()
    setBusy(true)
    const res = await act('Updating tags', async () => {
      if (bulk) return post('/api/tags/bulk', { q: bulk.q, filters: bulk.filters, add: a, remove: r })
      const ids = rows.map((x) => x.id!).filter(Boolean)
      const out = { added: 0, removed: 0, kept_by_rules: 0 }
      if (a.length) out.added = (await post('/api/tags/add', { ids, tags: a })).added
      if (r.length) Object.assign(out, await post('/api/tags/remove', { ids, tags: r }))
      return out
    }, (x: any) => `Tags updated: ${x.added ?? 0} added, ${x.removed ?? 0} removed` + (x.kept_by_rules ? ` (${x.kept_by_rules} kept by rules)` : ''))
    setBusy(false)
    if (res) { bumpTags(); close() }
  }
  const changes = [adds.length && `+${adds.length}`, rm.length && `−${rm.length}`].filter(Boolean).join(' ')
  return (
    <Modal title={`Tags on ${n.toLocaleString()} file${n === 1 ? '' : 's'}`} onClose={close} wide
      foot={<><span class="meta small grow">{changes ? `Changes: ${changes}` : 'Nothing changed yet'}</span><Btn onClick={close}>Cancel</Btn>
        <Btn kind="p" busy={busy} disabled={!changes} onClick={apply}>Apply{changes ? ` (${changes})` : ''}</Btn></>}>
      <TagEditor chips={chips} total={n} onAdd={onAdd} onRemove={onRemove} onReplace={onReplace} onSubmit={apply} autoFocus={!touchUI()} placeholder="Type a tag, or pick one below" />
      <p class="meta small te-note">× removes a tag from all of them, <b>+</b> on a partial tag (<i>3/9</i>) adds it to the rest. Nothing is saved until Apply.
        {bulk ? ` Applies to all ${bulk.total.toLocaleString()} files in the current result.` : ''} Tags set by rules stay until the rule changes.</p>
    </Modal>
  )
}

const defCat = (r: FileRow) => {
  const cats = storageInfo.value?.categories || []
  // folders keep their structure by default (dirs category); split is opt-in
  return r.is_dir ? cats.find((c) => c.dirs)?.name || 'split' : r.suggested || cats.find((c) => c.default)?.name || ''
}
export function CatSelect({ r, value, onChange }: { r: FileRow; value: string; onChange: (v: string) => void }) {
  const cats = storageInfo.value?.categories || []
  return (
    <select value={value} onChange={(e) => onChange(e.currentTarget.value)} aria-label={`Category for ${r.name}`}>
      {r.is_dir && <option value="split">Split: by type, folder names become tags</option>}
      {cats.filter((c) => (r.is_dir ? c.dirs : !c.dirs)).map((c) => <option key={c.name} value={c.name}>{c.dirs ? 'Whole folder → ' : ''}{c.name}</option>)}
    </select>
  )
}
export { defCat }

const filedMsg = (r: any) => `Filed ${r.moved.length}` + (r.errors.length ? `, ${r.errors.length} failed: ${r.errors[0].error}` : '')
export async function organize(items: { id: number; category: string }[], tags: string[] = []) {
  const r = await act('Organizing', () => post('/api/inbox/organize', { items, tags }), filedMsg)
  if (r) { bumpFiles(); bumpTags() }
  return r
}
export async function organizeAll() {
  const r = await act('Filing all', () => post('/api/inbox/organize', { all: true }), filedMsg)
  if (r) { bumpFiles(); bumpTags() }
  return r
}

export function organizeModal(rows: FileRow[]) {
  openModal((close) => <Organize rows={rows} close={close} />)
}
function Organize({ rows, close }: { rows: FileRow[]; close: () => void }) {
  const [cats, setCats] = useState<string[]>(rows.map(defCat))
  const T = useTagList()
  const [busy, setBusy] = useState(false)
  const all = (v: string) => setCats(rows.map((r, i) => (!v ? defCat(r) : r.is_dir && !storageInfo.value?.categories.find((c) => c.name === v)?.dirs && v !== 'split' ? cats[i] : v)))
  return (
    <Modal title={`File ${rows.length} item${rows.length === 1 ? '' : 's'} from the Inbox`} onClose={close} wide
      foot={<><Btn onClick={close}>Cancel</Btn><Btn kind="p" busy={busy} onClick={async () => {
        setBusy(true); const r = await organize(rows.map((x, i) => ({ id: x.id!, category: cats[i] })), T.tags); setBusy(false); if (r) close()
      }}>File {rows.length}</Btn></>}>
      <p class="meta small">Each item moves into the category folder chosen on its row. Tags already on an item stay with it.</p>
      <label class="field inline">Set all to
        <select onChange={(e) => all(e.currentTarget.value)}><option value="">(each its suggestion)</option>
          {storageInfo.value?.categories.filter((c) => !c.dirs).map((c) => <option key={c.name}>{c.name}</option>)}</select></label>
      <div class="org-list">
        {rows.slice(0, 300).map((r, i) => (
          <div class="org-row" key={r.id}>{r.is_dir ? <Ic.IFolder size={16} /> : <Ic.IFile size={16} />}
            <span class="nmc"><span class="nm" title={r.name}>{r.name}</span>
              {(r.tags || []).length > 0 ? <span class="org-tags">{r.tags!.map((t) => <span key={tagName(t)} class="tg">{tagName(t)}</span>)}</span>
                : <span class="meta small">No tags</span>}</span>
            <CatSelect r={r} value={cats[i]} onChange={(v) => setCats(cats.map((c, j) => (j === i ? v : c)))} /></div>
        ))}
      </div>
      {rows.length > 300 && <p class="meta">Only the first 300 are listed; the rest use their suggestion.</p>}
      <div class="field">Also add these tags to all {rows.length} (optional)
        <TagEditor chips={T.chips} onAdd={T.add} onRemove={T.remove} onReplace={T.replace} compact /></div>
    </Modal>
  )
}

/** Upload of folders: what happens to each top folder (tags + where it goes afterwards). */
export function askFolderTags(folders: FolderInfo[]) {
  return new Promise<FolderPlan | null>((done) => openModal((close) => <FolderUpload folders={folders} done={(v) => { close(); done(v) }} />))
}
const inboxPath = () => (storageInfo.value?.root || '') + '/Inbox'
function FolderUpload({ folders, done }: { folders: FolderInfo[]; done: (v: FolderPlan | null) => void }) {
  const T = useTagList()
  const [after, setAfter] = useState('')
  const [taken, setTaken] = useState<Set<string>>(new Set())
  useEffect(() => {
    get('/api/ls', { path: inboxPath(), limit: 5000 }, { quiet: true })
      .then((r) => setTaken(new Set(r.entries.filter((e: any) => e.is_dir).map((e: any) => e.name.toLowerCase())))).catch(() => {})
  }, [])
  const dirCats = (storageInfo.value?.categories || []).filter((c) => c.dirs)
  const n = folders.length, files = folders.reduce((a, f) => a + f.files, 0), hidden = folders.reduce((a, f) => a + f.hidden, 0)
  const ok = () => done({ tags: T.tags, after })
  return (
    <Modal title={n === 1 ? `Upload folder “${folders[0].name}”` : `Upload ${n} folders`} onClose={() => done(null)} wide
      foot={<><Btn onClick={() => done(null)}>Cancel</Btn><Btn kind="p" onClick={ok} icon={<Ic.IUpload size={15} />}>Upload {files.toLocaleString()} file{files === 1 ? '' : 's'}</Btn></>}>
      <ul class="fu-list">{folders.slice(0, 20).map((f) => (
        <li key={f.name}><Ic.IFolder size={16} /><b class="grow nm" title={f.name}>{f.name}</b>
          <span class="meta">{f.files.toLocaleString()} files · {hs(f.bytes)}{f.hidden ? ` · ${f.hidden} hidden skipped` : ''}</span>
          {taken.has(f.name.toLowerCase()) && <span class="fu-warn" title="Files go into the existing folder; same-named files get a (2) suffix">Merges into Inbox/{f.name}</span>}</li>))}
        {n > 20 && <li class="meta">+{n - 20} more folders</li>}</ul>
      {hidden > 0 && <p class="meta small">Hidden files and folders (names starting with .) are not uploaded.</p>}
      <div class="field">Tags for the folder{n === 1 ? '' : 's'} <span class="meta">(optional; every file inside counts as tagged)</span>
        <TagEditor chips={T.chips} onAdd={T.add} onRemove={T.remove} onReplace={T.replace} compact autoFocus={!touchUI()} /></div>
      <fieldset class="fu-after"><legend>After upload</legend>
        <label class="ck"><input type="radio" name="fu-after" checked={after === ''} onChange={() => setAfter('')} />
          <span><b>Keep in the Inbox</b> <span class="meta">— look through it there, then use File on the folder's row</span></span></label>
        {dirCats.map((c) => <label key={c.name} class="ck"><input type="radio" name="fu-after" checked={after === c.name} onChange={() => setAfter(c.name)} />
          <span><b>Move the whole folder to {c.name}</b> <span class="meta">— structure kept as is</span></span></label>)}
        <label class="ck"><input type="radio" name="fu-after" checked={after === 'split'} onChange={() => setAfter('split')} />
          <span><b>Split by type</b> <span class="meta">— each file goes to its category (Pictures, Documents…); folder names become tags</span></span></label>
      </fieldset>
    </Modal>
  )
}

/** A folder upload finished: file it as planned, or point at it in the Inbox. */
export async function folderUploaded(top: string, after: string) {
  const dir = inboxPath() + '/' + top
  if (!after) {
    toast(`Folder “${top}” is in the Inbox`, 'ok', { action: { label: 'Open folder', fn: () => go(href('files', { cat: 'Inbox', dir })) } })
    return
  }
  const r = await get('/api/ls', { path: inboxPath(), limit: 5000 }, { quiet: true }).catch(() => null)
  const row = r?.entries.find((e: any) => e.is_dir && e.name === top)
  if (!row?.id) {
    toast(`Uploaded “${top}”, but it isn't indexed yet. File it from the Inbox.`, 'info', { action: { label: 'Open Inbox', fn: () => go(href('files', { cat: 'Inbox' })) } })
    return
  }
  await organize([{ id: row.id, category: after }])
}

/** Selection on a tag page → put it under a sub-tag of that tag (existing or new), optionally
 *  dropping the parent tag itself, like moving files into a subfolder. */
export function subTagModal(rows: FileRow[], parent: string) {
  openModal((close) => <SubTag rows={rows} parent={parent} close={close} />)
}
function SubTag({ rows, parent, close }: { rows: FileRow[]; parent: string; close: () => void }) {
  const pre = parent.toLowerCase() + '/'
  const kids = tagNames.value.filter((t) => t.name.toLowerCase().startsWith(pre) && !t.name.slice(pre.length).includes('/'))
  const direct = rows.filter((r) => (r.tags || []).some((t) => tagName(t).toLowerCase() === parent.toLowerCase())).length
  const [name, setName] = useState('')
  const [move, setMove] = useState(direct > 0)
  const [busy, setBusy] = useState(false)
  const go = async (sub: string) => {
    const leafName = sub.trim().replace(/^\/+|\/+$/g, '')
    if (!leafName) return
    const tag = `${parent}/${leafName}`
    setBusy(true)
    const r = await act('Tagging', () => tagFiles(rows.map((x) => x.id!).filter(Boolean), [tag], move ? [parent] : []),
      (x: any) => `${x.added} tagged ${tag}` + (move && x.removed ? `, ${x.removed} removed from ${parent}` : '') + (x.kept ? ` (${x.kept} kept by rules)` : ''))
    setBusy(false)
    if (r) { bumpFiles(); close() }
  }
  return (
    <Modal title={`Sub-tag of ${parent} for ${rows.length} file${rows.length === 1 ? '' : 's'}`} onClose={close}
      foot={<><Btn onClick={close}>Cancel</Btn><Btn kind="p" busy={busy} disabled={!name.trim()} onClick={() => go(name)}>Create and apply</Btn></>}>
      {kids.length > 0 && <>
        <p class="meta small">Existing sub-tags (click to apply):</p>
        <div class="bulk-tags">{kids.map((t) => <button type="button" key={t.name} class="tg" disabled={busy} onClick={() => go(t.name.slice(pre.length))}>
          {t.name.slice(pre.length)} <span class="meta">{t.count}</span></button>)}</div></>}
      <label class="field">New sub-tag <span class="meta">({parent}/…; may contain / for deeper levels)</span>
        <input value={name} onInput={(e) => setName(e.currentTarget.value)} onKeyDown={(e) => e.key === 'Enter' && !e.isComposing && e.keyCode !== 229 && go(name)} placeholder="2026.10" autoFocus /></label>
      <label class="ck"><input type="checkbox" checked={move} onChange={(e) => setMove(e.currentTarget.checked)} />
        Remove <b>{parent}</b> itself from them (move into the sub-tag){direct < rows.length ? <span class="meta"> · {direct} of {rows.length} carry it directly</span> : null}</label>
    </Modal>
  )
}
