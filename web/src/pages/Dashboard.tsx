// Overview dashboard: file totals, categories, file types, tag dimensions, recent tags, pipeline health, recent files.

import { useEffect, useState } from 'preact/hooks'
import { get } from '../lib/api'
import { href } from '../lib/router'
import { filesVer, refreshVer, tagsVer } from '../lib/store'
import type { FileRow, StorageInfo } from '../lib/types'
import { day, hs } from '../lib/util'
import * as Ic from '../components/icons'
import { FileIcon, Loading, Thumb, isSvg } from '../components/ui'
import { CAT_ICON, TRASH } from './Sidebar'

interface DashboardData {
  files: number
  dirs: number
  total_size: number
  db_bytes: number
  storage: StorageInfo
  extensions: { ext: string; count: number; size: number }[]
  ext_total: number
  tags: {
    total: number
    tagged: number
    untagged: number
    dimensions: { name: string; label: string; count: number; size: number; color: string | null }[]
    recent: { name: string; count: number; last_used: number; color: string | null }[]
  }
  index: {
    by_status: Record<string, number>
    thumbs: { total: number; done: number; failed: number; pending: number }
    keywords: { enabled: boolean; todo: number; done?: number; error?: number; manual?: number }
    embeddings: { enabled: boolean; todo: number; done?: number; error?: number; model?: string }
  }
  recent_files: FileRow[]
  monthly: { month: string; count: number; size: number }[]
}

function BarRow({ label, count, sub, pct, color, to, icon }:
  { label: string; count: number; sub?: string; pct: number; color?: string | null; to: string; icon?: any }) {
  return (
    <a class="dash-bar-row" href={to}>
      <div class="dash-bar-top">
        <span class="dash-bar-l">
          {icon}
          {color && <span class="tdot" style={{ background: color }} />}
          <span class="nm">{label}</span>
        </span>
        <span class="meta small dash-bar-v"><b>{count.toLocaleString()}</b>{sub ? ` · ${sub}` : ''}</span>
      </div>
      <div class="dash-track"><i style={{ width: `${Math.max(2, Math.min(100, pct))}%`, ...(color ? { background: color } : {}) }} /></div>
    </a>
  )
}

export function DashboardPage() {
  const [d, setD] = useState<DashboardData | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    const ac = new AbortController()
    get<DashboardData>('/api/dashboard', undefined, { signal: ac.signal })
      .then((r) => { setD(r); setErr('') })
      .catch((e) => { if (e.name !== 'AbortError') setErr(e.message) })
    return () => ac.abort()
  }, [filesVer.value, tagsVer.value, refreshVer.value])

  if (err) return <div class="page"><p class="err pad">{err}</p></div>
  if (!d) return <div class="page"><Loading label="Loading dashboard" /></div>

  const maxCat = Math.max(1, ...d.storage.categories.map((c) => c.files || c.folders || 0))
  const maxExt = Math.max(1, ...d.extensions.map((e) => e.count))
  const maxDim = Math.max(1, ...d.tags.dimensions.map((t) => t.count))
  const maxMon = Math.max(1, ...d.monthly.map((m) => m.count))
  const taggedPct = d.files ? Math.round((d.tags.tagged * 100) / d.files) : 0
  const by = d.index.by_status
  const extracted = (by.done || 0) + (by.manual || 0)
  const extractable = extracted + (by.pending || 0) + (by.error || 0)
  const kwDone = (d.index.keywords.done || 0) + (d.index.keywords.manual || 0)
  const kwTotal = kwDone + (d.index.keywords.todo || 0) + (d.index.keywords.error || 0)
  const embDone = d.index.embeddings.done || 0
  const embTotal = embDone + (d.index.embeddings.todo || 0) + (d.index.embeddings.error || 0)
  const th = d.index.thumbs

  return (
    <div class="page dash">
      <div class="fhead">
        <h1><Ic.IDashboard size={22} />Dashboard</h1>
        <span class="grow" />
        <a class="btn s" href={href('files')}><Ic.IStorage size={15} /><span>All files</span></a>
        <a class="btn s" href={href('settings', {}, 'index')}><Ic.ILayers size={15} /><span>Pipeline</span></a>
      </div>

      <div class="dash-kpis">
        <a class="card dash-kpi" href={href('files')}>
          <span class="meta small">Total files</span>
          <b>{d.files.toLocaleString()}</b>
          <span class="meta small">{d.dirs.toLocaleString()} folders · {d.ext_total} types</span>
        </a>
        <div class="card dash-kpi">
          <span class="meta small">Library size</span>
          <b>{hs(d.total_size)}</b>
          <span class="meta small">
            {d.storage.free_bytes != null ? `${hs(d.storage.free_bytes)} free` : ''} · DB {hs(d.db_bytes)}
          </span>
        </div>
        <a class="card dash-kpi" href={href('tags')}>
          <span class="meta small">Tags</span>
          <b>{d.tags.total.toLocaleString()}</b>
          <span class="meta small">{taggedPct}% tagged · {d.tags.untagged.toLocaleString()} untagged</span>
        </a>
        <a class="card dash-kpi" href={href('files', { cat: 'Inbox' })}>
          <span class="meta small">Inbox &amp; Trash</span>
          <b>{d.storage.inbox.files.toLocaleString()} <span class="meta small" style={{ fontWeight: 400 }}>in Inbox</span></b>
          <span class="meta small">{d.storage.trash.files.toLocaleString()} in Trash</span>
        </a>
      </div>

      <div class="dash-grid">
        <section class="card">
          <div class="row dash-ch">
            <h2 class="grow">Storage categories</h2>
            <a class="small" href={href('files', { cat: TRASH })}>Trash ({d.storage.trash.files})</a>
          </div>
          <div class="dash-bars">
            {d.storage.categories.map((c) => {
              const Icon = CAT_ICON[c.name] || (c.dirs ? Ic.IPackage : Ic.IFolder)
              const n = c.dirs ? (c.folders || 0) : c.files
              return <BarRow key={c.name} label={c.name} count={n} sub={c.bytes ? hs(c.bytes) : undefined}
                pct={(n * 100) / maxCat} to={href('files', { cat: c.name })} icon={<Icon size={15} />} />
            })}
          </div>
        </section>

        <section class="card">
          <div class="row dash-ch">
            <h2 class="grow">File types</h2>
            <span class="meta small">{d.ext_total} extensions</span>
          </div>
          <div class="dash-bars">
            {d.extensions.slice(0, 12).map((e) => (
              <BarRow key={e.ext} label={e.ext} count={e.count} sub={hs(e.size)}
                pct={(e.count * 100) / maxExt} to={href('files', { ext: e.ext })} />
            ))}
          </div>
        </section>

        <section class="card">
          <div class="row dash-ch">
            <h2 class="grow">Tag dimensions</h2>
            {d.tags.untagged > 0 && <a class="small" href={href('files', { untagged: 1 })}>{d.tags.untagged.toLocaleString()} untagged</a>}
          </div>
          {d.tags.dimensions.length ? (
            <div class="dash-bars">
              {d.tags.dimensions.map((t) => (
                <BarRow key={t.name} label={t.label} count={t.count} sub={hs(t.size)} color={t.color}
                  pct={(t.count * 100) / maxDim} to={href('files', { tag: t.name })} />
              ))}
            </div>
          ) : <p class="meta">No tags yet.</p>}
          {d.tags.recent.length > 0 && (
            <div class="dash-sub">
              <span class="meta small">Recently added tags</span>
              <div class="tags" style={{ marginTop: 6 }}>
                {d.tags.recent.map((t) => (
                  <a key={t.name} class="tg" href={href('files', { tag: t.name })} title={`${t.name} · ${t.count} files`}>
                    {t.color && <span class="tdot" style={{ background: t.color }} />}
                    {t.name} <span class="meta">{t.count}</span>
                  </a>
                ))}
              </div>
            </div>
          )}
        </section>

        <section class="card">
          <div class="row dash-ch">
            <h2 class="grow">Index &amp; pipeline</h2>
            <a class="small" href={href('settings', {}, 'index')}>Manage</a>
          </div>
          <div class="dash-pipe">
            <PipeRow label="Extraction" done={extracted} total={extractable} extra={by.error ? `${by.error} failed` : by.skip ? `${by.skip} skipped` : undefined} />
            <PipeRow label="Thumbnails" done={th.done} total={th.total} extra={th.failed ? `${th.failed} failed` : undefined} />
            <PipeRow label="Keywords" done={kwDone} total={kwTotal} extra={!d.index.keywords.enabled ? 'auto off' : undefined} />
            <PipeRow label="Embeddings" done={embDone} total={embTotal} extra={d.index.embeddings.model || (!d.index.embeddings.enabled ? 'auto off' : undefined)} />
          </div>
          {d.monthly.length > 1 && (
            <div class="dash-sub">
              <span class="meta small">Files by modified month (last {d.monthly.length} months)</span>
              <div class="dash-mon">
                {d.monthly.map((m) => (
                  <div key={m.month} class="dash-mon-col" title={`${m.month}: ${m.count.toLocaleString()} files (${hs(m.size)})`}>
                    <div class="dash-mon-bar"><i style={{ height: `${Math.max(4, Math.round((m.count * 100) / maxMon))}%` }} /></div>
                    <span class="meta">{m.month.slice(2)}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>
      </div>

      {d.recent_files.length > 0 && (
        <section class="card">
          <div class="row dash-ch">
            <h2 class="grow">Recently modified files</h2>
            <a class="small" href={href('files')}>View all</a>
          </div>
          <div class="dash-recent">
            {d.recent_files.map((r) => (
              <a key={r.id} class="dash-file" href={href('files', { open: r.id })}>
                <span class="fr-ic">{r.thumb || isSvg(r) ? <Thumb r={r} icon={18} /> : <FileIcon r={r} size={18} />}</span>
                <span class="dash-file-m">
                  <span class="nm" title={r.path}>{r.name}</span>
                  <span class="meta small">{r.category || ''} · {hs(r.size)} · {day(r.mtime)}</span>
                </span>
              </a>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}

function PipeRow({ label, done, total, extra }: { label: string; done: number; total: number; extra?: string }) {
  const pct = total ? Math.round((done * 100) / total) : 0
  return (
    <div class="dash-pipe-row">
      <div class="dash-bar-top">
        <span>{label}</span>
        <span class="meta small"><b>{done.toLocaleString()}</b> / {total.toLocaleString()} ({pct}%){extra ? ` · ${extra}` : ''}</span>
      </div>
      <div class="dash-track"><i style={{ width: `${pct}%` }} /></div>
    </div>
  )
}
