// SQL query: second-level section inside the Library's Filters card. Read-only SQL over the index
// (/api/query/sql); an LLM can write or refine it from a description (Settings → Models → SQL query).
// On a tag/category page the rows are limited to that view by their id column (server side).
// Saved queries live in localStorage; an id cell opens the file's preview.

import { useState } from 'preact/hooks'
import { get, post } from '../lib/api'
import { setParams } from '../lib/router'
import { cls } from '../lib/util'
import * as Ic from './icons'
import { Btn, IconBtn } from './ui'

type Res = { columns: string[]; rows: any[][]; truncated: boolean; ms: number }
type Saved = { name: string; sql: string }
const SKEY = 'fdx_queries', LKEY = 'fdx_query_last', OKEY = 'fdx_sql_open'
const EXAMPLES: Saved[] = [
  { name: 'Biggest files', sql: 'SELECT id, name, size FROM files WHERE trashed IS NULL AND is_dir=0 ORDER BY size DESC LIMIT 50' },
  { name: 'Files per extension', sql: 'SELECT ext, count(*) AS n, sum(size) AS bytes FROM files WHERE trashed IS NULL AND is_dir=0 GROUP BY ext ORDER BY n DESC' },
  { name: 'Extraction errors', sql: "SELECT id, name, plugin, error FROM files WHERE status='error' AND trashed IS NULL LIMIT 200" },
]
const loadSaved = (): Saved[] => { try { return JSON.parse(localStorage.getItem(SKEY) || '[]') } catch { return [] } }

/** filters: the current view's filters (tag, category...); scope: human label for them, '' = whole library. */
export function SqlPanel({ filters, scope }: { filters: Record<string, any>; scope: string }) {
  const [open, setOpen] = useState(localStorage.getItem(OKEY) === '1')
  const [ask, setAsk] = useState('')
  const [sql, setSql] = useState(localStorage.getItem(LKEY) || '')
  const [res, setRes] = useState<Res | null>(null)
  const [schema, setSchema] = useState<string | null>(null)
  const [saved, setSaved] = useState<Saved[]>(loadSaved)
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const toggle = () => { setOpen(!open); localStorage.setItem(OKEY, open ? '0' : '1') }
  const task = async (k: string, fn: () => Promise<void>) => {
    setBusy(k); setErr('')
    try { await fn() } catch (e) { setErr((e as Error).message) } finally { setBusy('') }
  }
  const edit = (v: string) => { setSql(v); localStorage.setItem(LKEY, v) }
  const run = (q = sql) => q.trim() && task('run', async () => { setRes(null); setRes(await post('/api/query/sql', { sql: q, limit: 500, filters: scope ? filters : undefined })) })
  const generate = () => ask.trim() && task('gen', async () => {
    const r = await post('/api/query/generate', { prompt: ask, sql: sql.trim() || undefined, scope: scope || undefined })
    edit(r.sql); setAsk(''); run(r.sql)
  })
  const toggleSchema = () => schema ? setSchema(null) : task('schema', async () => setSchema((await get('/api/query/schema')).schema))
  const store = (xs: Saved[]) => { setSaved(xs); localStorage.setItem(SKEY, JSON.stringify(xs)) }
  const save = () => {
    const name = prompt('Name for this query')?.trim()
    if (name) store([...saved.filter((x) => x.name !== name), { name, sql }])
  }
  const idCol = res ? res.columns.indexOf('id') : -1
  return (
    <div class={cls('sqlp', open && 'open')}>
      <button type="button" class="sqlp-h" aria-expanded={open} onClick={toggle}>
        {open ? <Ic.IChevD size={15} /> : <Ic.IChevR size={15} />}<Ic.IDb size={15} /><b>SQL query</b>
        <span class="meta small">{scope ? `within ${scope}` : 'whole library'} · read-only</span></button>
      {open && <div class="sqlp-b">
        <form class="row" onSubmit={(e) => { e.preventDefault(); generate() }}>
          <input class="grow" value={ask} onInput={(e) => setAsk(e.currentTarget.value)} aria-label="Describe the query"
            placeholder={sql.trim() ? 'Refine: e.g. only the last 30 days, sort by size' : 'Describe it: PDFs over 10 MB, newest first'} />
          <Btn kind="p" type="submit" busy={busy === 'gen'} disabled={!ask.trim()} icon={<Ic.ISpark size={15} />}>Write SQL</Btn></form>
        <textarea class="q-sql" rows={5} value={sql} spellcheck={false} aria-label="SQL query"
          placeholder="SELECT id, name, size FROM files WHERE trashed IS NULL ORDER BY mtime DESC LIMIT 100"
          onInput={(e) => edit(e.currentTarget.value)} onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); run() } }} />
        <div class="row wrap">
          <Btn kind="p" busy={busy === 'run'} disabled={!sql.trim()} onClick={() => run()} icon={<Ic.IPlay size={15} />}>Run</Btn>
          <Btn disabled={!sql.trim()} onClick={save} icon={<Ic.IStar size={14} />}>Save</Btn>
          {sql && <Btn kind="ghost" onClick={() => edit('')}>Clear</Btn>}
          <span class="grow" />
          <span class="meta small">Ctrl+Enter runs{scope ? '; rows need an id column' : ''}</span>
          <Btn kind="ghost" busy={busy === 'schema'} onClick={toggleSchema}>{schema ? 'Hide schema' : 'Schema'}</Btn>
        </div>
        {schema && <pre class="q-schema">{schema}</pre>}
        <div class="q-saved">
          {[...saved, ...EXAMPLES.filter((x) => !saved.some((s) => s.name === x.name))].map((x) => {
            const mine = saved.includes(x)
            return <span key={x.name} class="tgx">
              <button type="button" class={cls('tg', !mine && 'ghost')} title={x.sql} onClick={() => { edit(x.sql); run(x.sql) }}>{x.name}</button>
              {mine && <button type="button" class="x" aria-label={`Delete ${x.name}`} onClick={() => store(saved.filter((s) => s !== x))}><Ic.IClose size={12} /></button>}
            </span>
          })}
        </div>
        {err && <p class="err">{err}</p>}
        {res && <div class="q-res">
          <div class="row"><b class="grow">{res.rows.length.toLocaleString()} row{res.rows.length === 1 ? '' : 's'}{res.truncated ? ' (first 500)' : ''}</b>
            <span class="meta">{res.ms} ms</span>
            <IconBtn label="Copy as TSV" onClick={() => navigator.clipboard?.writeText([res.columns, ...res.rows].map((r) => r.map((v) => v ?? '').join('\t')).join('\n'))}><Ic.IDownload size={16} /></IconBtn>
            <IconBtn label="Close results" onClick={() => setRes(null)}><Ic.IClose size={16} /></IconBtn></div>
          {res.rows.length === 0 ? <p class="meta">No rows.</p> : <div class="q-table"><table>
            <thead><tr>{res.columns.map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
            <tbody>{res.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j}>
              {j === idCol && typeof v === 'number' ? <button type="button" class="link" title="Open preview" onClick={() => setParams({ open: v })}>{v}</button> : cell(v)}</td>)}</tr>)}</tbody>
          </table></div>}
        </div>}
      </div>}
    </div>
  )
}

function cell(v: any) {
  if (v === null || v === undefined) return <span class="meta">NULL</span>
  if (typeof v === 'string' && v.length > 300) return <span title={v}>{v.slice(0, 300)}…</span>
  return String(v)
}
