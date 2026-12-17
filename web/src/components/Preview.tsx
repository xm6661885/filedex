// Full preview over the content area (the sidebar stays visible). Left/Right step through the
// current list, Esc closes, E opens the edit page, I toggles the info column, T jumps to the
// tag box in it (tags are edited right there, so you can tag while stepping through files).

import { useEffect, useRef, useState } from 'preact/hooks'
import { fileUrl, get, thumbUrl } from '../lib/api'
import { href } from '../lib/router'
import { filesVer, status, tagsVer } from '../lib/store'
import type { FileDetail, FileRow } from '../lib/types'
import { WEB_IMG, WEB_VID, cls, dt, extOf, hs, kindOf } from '../lib/util'
import * as Ic from './icons'
import { Btn, FileIcon, IconBtn, Loading } from './ui'
import { FileTags } from './TagEditor'
import { ImageView } from './ImageView'
import { PdfView } from './PdfView'
import { touchUI } from '../lib/tags'

export function Preview({ id, rows, onClose, onNav, onEdit, onTag }:
  { id: number; rows: FileRow[]; onClose: () => void; onNav: (id: number) => void; onEdit: (id: number) => void; onTag: (t: string) => void }) {
  const [d, setD] = useState<FileDetail | null>(null)
  const [err, setErr] = useState('')
  const [info, setInfo] = useState(localStorage.getItem('fdx_pinfo') !== '0')
  const idx = rows.findIndex((r) => r.id === id)
  const prev = idx > 0 ? rows.slice(0, idx).reverse().find((r) => r.id && !r.is_dir) : undefined
  const next = idx >= 0 ? rows.slice(idx + 1).find((r) => r.id && !r.is_dir) : undefined
  useEffect(() => {
    const ac = new AbortController()
    setErr('')
    get<FileDetail>('/api/show', { id }, { signal: ac.signal }).then(setD).catch((e) => e.name !== 'AbortError' && setErr(e.message))
    return () => ac.abort()
  }, [id, tagsVer.value, filesVer.value])
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement
      if (t.closest('input,textarea,select,video,audio,[contenteditable]') || document.querySelector('.modal')) return
      if (e.key === 'Escape') onClose()
      else if (e.key === 'ArrowLeft' && prev?.id) onNav(prev.id)
      else if (e.key === 'ArrowRight' && next?.id) onNav(next.id)
      else if (e.key === 'e') onEdit(id)
      else if (e.key === 'i') toggleInfo()
      else if (e.key === 't') { e.preventDefault(); if (!info) toggleInfo(); setTimeout(() => document.querySelector<HTMLInputElement>('.pv-info .te-in')?.focus(), 0) }
    }
    addEventListener('keydown', key)
    return () => removeEventListener('keydown', key)
  })
  const toggleInfo = () => { setInfo(!info); localStorage.setItem('fdx_pinfo', info ? '0' : '1') }
  const row = d && d.id === id ? d : null
  return (
    <section class="overlay preview" aria-label="Preview">
      <div class="ov-h">
        <IconBtn label="Close (Esc)" onClick={onClose}><Ic.IClose /></IconBtn>
        <h2 class="grow ov-title" title={row?.path}>{row?.name || rows[idx]?.name || 'Loading…'}</h2>
        {idx >= 0 && <span class="meta">{idx + 1} / {rows.length}</span>}
        <IconBtn label="Previous (←)" disabled={!prev} onClick={() => prev?.id && onNav(prev.id)}><Ic.IChevL /></IconBtn>
        <IconBtn label="Next (→)" disabled={!next} onClick={() => next?.id && onNav(next.id)}><Ic.IChevR /></IconBtn>
        <Btn class="pv-lbl" icon={<Ic.IEdit size={15} />} onClick={() => onEdit(id)} aria-label="Edit">Edit</Btn>
        <a class="btn s pv-lbl" href={fileUrl(id)} download="" aria-label="Download"><Ic.IDownload size={15} /><span>Download</span></a>
        <IconBtn label="Open in new tab" onClick={() => open(fileUrl(id, true), '_blank', 'noopener')}><Ic.IExternal /></IconBtn>
        <IconBtn label="Details (I)" class={cls(info && 'on')} onClick={toggleInfo}><Ic.IInfo /></IconBtn>
      </div>
      <div class={cls('pv-body', info && 'with-info')}>
        <div class="pv-stage">
          {err ? <p class="err pad">{err}</p> : !row ? <Loading /> : <Stage d={row} />}
        </div>
        {info && row && (
          <aside class="pv-info">
            <dl>
              <dt>Location</dt><dd>{row.category || '-'}</dd>
              <dt>Size</dt><dd>{hs(row.size)}</dd>
              <dt>Modified</dt><dd>{dt(row.mtime)}</dd>
              <dt>Type</dt><dd>{extOf(row) || '-'}{row.plugin ? ` · ${row.plugin}` : ''}</dd>
              <dt>Index</dt><dd><IndexState d={row} /></dd>
            </dl>
            <div class="pv-sec"><div class="row"><b class="grow">Tags</b><span class="meta small">T</span></div>
              <FileTags key={row.id} d={row} compact onTag={onTag} />
            </div>
            {row.keywords?.length > 0 && <div class="pv-sec"><b>Keywords</b>
              <div class="kws sm">{row.keywords.map((k) => <a key={k} class="kw" href={href('files', { keyword: k })}>{k}</a>)}</div></div>}
            <div class="pv-sec"><b>Indexed content</b>{row.body_chars ? <span class="meta"> · {row.body_chars.toLocaleString()} chars</span> : null}
              {row.body ? <pre class="pv-body-text">{row.body.slice(0, 20000)}</pre> : <p class="meta">Nothing indexed{row.status === 'pending' ? ' yet' : ''}.</p>}
            </div>
          </aside>
        )}
      </div>
    </section>
  )
}

function Stage({ d }: { d: FileDetail }) {
  const e = extOf(d), k = kindOf(d), url = fileUrl(d.id, true)
  if (!d.exists) {
    if (status.value?.storage_available === false) {
      return <div class="pv-none">
        {d.thumb ? <img class="pv-media" src={thumbUrl(d.id, 1024)} alt="" /> : <FileIcon r={d} size={48} />}
        <p>Storage is disconnected. Reconnect the storage drive to preview the original file.</p>
      </div>
    }
    return <div class="pv-none"><FileIcon r={d} size={48} /><p>The file is no longer on disk.</p></div>
  }
  if (k === 'image') return <ImageView key={d.id} src={WEB_IMG.has(e) && d.size < 25e6 ? url : thumbUrl(d.id, 1024)} alt={d.name} />
  if (k === 'video') return WEB_VID.has(e) ? <video class="pv-media" src={url} controls preload="metadata" poster={d.thumb ? thumbUrl(d.id, 640) : undefined} />
    : <div class="pv-none">{d.thumb ? <img class="pv-media" src={thumbUrl(d.id, 1024)} alt="" /> : <FileIcon r={d} size={48} />}<p>The browser can't play {e} files. Download it to watch.</p></div>
  if (k === 'audio') return <div class="pv-audio"><FileIcon r={d} size={56} /><audio src={url} controls preload="metadata" /></div>
  // iOS/Android iframes show a PDF as one zoomed-in image: draw pages with pdf.js there
  if (k === 'pdf') return touchUI() || innerWidth <= 860 ? <PdfView url={url} title={`Preview of ${d.name}`} /> : <iframe class="pv-frame" src={url} title={`Preview of ${d.name}`} />
  if (k === 'text' || d.plugin === 'text' || d.plugin === 'text_llm') return <TextPreview id={d.id} />
  if (OFFICE.has(e)) return <FitFrame src={`/api/preview/office?id=${d.id}`} title={`Preview of ${d.name}`} />
  if (ARCHIVE.has(e) || /\.tar\.(gz|bz2|xz)$/i.test(d.name)) return <ArchivePreview id={d.id} />
  return <div class="pv-none"><FileIcon r={d} size={56} /><p>No preview for this type. The indexed content is in the details panel.</p></div>
}

// Office HTML is laid out at page size (A4 ≈ 800px). On narrow screens render it at that width
// and scale it down to fit, like a print preview, instead of showing a cropped, zoomed-in page.
const PAGE_W = 840
function FitFrame({ src, title }: { src: string; title: string }) {
  const box = useRef<HTMLDivElement>(null)
  const [sz, setSz] = useState({ w: 0, h: 0 })
  useEffect(() => {
    const el = box.current!
    const ro = new ResizeObserver(() => setSz({ w: el.clientWidth, h: el.clientHeight }))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  const k = sz.w && sz.w < PAGE_W ? sz.w / PAGE_W : 1
  return <div ref={box} class="pv-fit">
    <iframe class="pv-frame" src={src} title={title} style={k < 1 ? { width: `${PAGE_W}px`, height: `${sz.h / k}px`, transform: `scale(${k})`, transformOrigin: '0 0' } : undefined} />
  </div>
}

const OFFICE = new Set(['.docx', '.xlsx', '.pptx'])
const ARCHIVE = new Set(['.zip', '.tar', '.tgz', '.tbz2', '.txz', '.jar', '.epub', '.apk'])
const STATUS: Record<string, string> = { done: 'Indexed', manual: 'Indexed (edited by hand)', pending: 'Not extracted yet', error: 'Extraction failed', skip: 'Skipped (no extractor)' }

function IndexState({ d }: { d: FileDetail }) {
  const s = d.status || 'pending'
  return <span class={cls('ix', `ix-${s}`)} title={d.error || undefined}>
    {STATUS[s] || s}{d.indexed_at && (s === 'done' || s === 'manual') ? ` · ${dt(d.indexed_at)}` : ''}
    {s === 'error' && d.error ? <small class="meta"> {d.error.slice(0, 160)}</small> : null}
  </span>
}

// Raw file contents (first 200 KB); the indexed text lives in the details panel.
function TextPreview({ id, url }: { id: number; url?: string }) {
  const [t, setT] = useState<string | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    const ac = new AbortController()
    setT(null); setErr('')
    fetch(url || fileUrl(id, true), { headers: { Range: 'bytes=0-200000' }, credentials: 'same-origin', signal: ac.signal })
      .then((r) => (r.ok ? r.text() : Promise.reject(new Error(`Couldn't load the file (${r.status})`)))).then(setT)
      .catch((e) => e.name !== 'AbortError' && setErr(e.message))
    return () => ac.abort()
  }, [id, url])
  if (err) return <p class="err pad">{err}</p>
  return t === null ? <Loading /> : <pre class="pv-text">{t || '(empty)'}</pre>
}

type Entry = { i: number; name: string; size: number; dir: boolean }

// Archive members listed and opened straight from the archive (nothing is extracted to disk).
function ArchivePreview({ id }: { id: number }) {
  const [a, setA] = useState<{ entries: Entry[]; total: number; truncated: boolean } | null>(null)
  const [err, setErr] = useState('')
  const [sel, setSel] = useState<Entry | null>(null)
  useEffect(() => {
    const ac = new AbortController()
    setA(null); setErr(''); setSel(null)
    get<any>('/api/archive', { id }, { signal: ac.signal }).then(setA).catch((e) => e.name !== 'AbortError' && setErr(e.message))
    return () => ac.abort()
  }, [id])
  if (err) return <p class="err pad">{err}</p>
  if (!a) return <Loading />
  const url = (x: Entry, inline = true) => `/api/archive/entry?id=${id}&i=${x.i}${inline ? '&inline=1' : ''}`
  const files = a.entries.filter((x) => !x.dir)
  return (
    <div class="pv-arc">
      <ul class="arc-list" aria-label="Archive contents">
        <li class="meta">{files.length} files{a.truncated ? ` (first ${a.entries.length} of ${a.total} entries)` : ''}</li>
        {files.map((x) => (
          <li key={x.i}><button type="button" class={cls('arc-item', sel?.i === x.i && 'on')} onClick={() => setSel(x)} title={x.name}>
            <span class="grow">{x.name}</span><span class="meta">{hs(x.size)}</span>
          </button></li>
        ))}
      </ul>
      <div class="arc-view">{sel ? <ArcEntry x={sel} url={url(sel)} dl={url(sel, false)} id={id} /> : <p class="meta pad">Pick a file to preview it.</p>}</div>
    </div>
  )
}

function ArcEntry({ x, url, dl, id }: { x: Entry; url: string; dl: string; id: number }) {
  const r = { name: x.name } as FileRow, k = kindOf(r), e = extOf(r)
  const head = <div class="row arc-h"><b class="grow" title={x.name}>{x.name.split('/').pop()}</b><a class="btn s" href={dl} download=""><Ic.IDownload size={15} /><span>Download</span></a></div>
  let body
  if (k === 'image' && WEB_IMG.has(e)) body = <img class="pv-media" src={url} alt={x.name} />
  else if (k === 'video' && WEB_VID.has(e)) body = <video class="pv-media" src={url} controls />
  else if (k === 'audio') body = <audio src={url} controls />
  else if (k === 'pdf') body = <iframe class="pv-frame" src={url} title={x.name} />
  else if (k === 'text' || !e) body = <TextPreview id={id} url={url} />
  else body = <p class="meta pad">No inline preview for {e} files.</p>
  return <>{head}{body}</>
}
