// Settings sections edited through the whole config (GET/POST /api/config): model providers + plugins.

import { useEffect, useState } from 'preact/hooks'
import { get, post } from '../lib/api'
import { act } from '../lib/store'
import { href } from '../lib/router'
import * as Ic from '../components/icons'
import { Btn, IconBtn, Loading, confirm } from '../components/ui'

function useConfig() {
  const [cfg, setCfg] = useState<any>(null)
  const [plugins, setPlugins] = useState<any[]>([])
  const load = () => Promise.all([get('/api/config'), get('/api/plugins')]).then(([c, p]) => { setCfg(c); setPlugins(p) })
  useEffect(() => { load() }, [])
  const save = async (c = cfg, msg = 'Settings saved') => { const r = await act('Saving settings', () => post('/api/config', c), msg); if (r) await load(); return !!r }
  return { cfg, setCfg, plugins, save }
}

const PROV: [string, string, string | number][] = [['base_url', 'Base URL (include /v1)', 'https://api.example.com/v1'], ['api_key', 'API key', ''], ['model', 'Default model', ''],
  ['token_limit_param', 'Max-tokens param name', 'max_tokens'], ['timeout', 'Timeout (s)', 120], ['retries', 'Retries', 3]]

export function LlmSection() {
  const { cfg, setCfg, plugins, save } = useConfig()
  const [busy, setBusy] = useState(false)
  const [test, setTest] = useState<Record<string, string>>({})
  if (!cfg) return <Loading />
  // providers as an ordered list so renames keep their row (server keeps a stored key via _from)
  const provs: [string, any][] = Object.entries(cfg.llm?.providers || {})
  const setProvs = (list: [string, any][]) => setCfg({ ...cfg, llm: { ...cfg.llm, providers: Object.fromEntries(list) } })
  const users: [string, string, any][] = [['agent', 'Agent', cfg.agent], ['suggest', 'Tag suggestions', cfg.suggest], ['keywords', 'Keywords', cfg.keywords], ['embeddings', 'Embeddings', cfg.embeddings], ['query', 'SQL query', cfg.query],
    ...plugins.filter((p) => p.llm).map((p) => ['plugin:' + p.name, 'Plugin ' + p.name, cfg.plugins?.[p.name]] as [string, string, any])]
  const setUser = (k: string, patch: any) => {
    const c = structuredClone(cfg)
    const t = k.startsWith('plugin:') ? ((c.plugins ??= {})[k.slice(7)] ??= {}) : (c[k] ??= {})
    Object.assign(t, patch); setCfg(c)
  }
  const doSave = async () => { setBusy(true); await save(); setBusy(false) }
  const agent = cfg.agent || {}
  return (
    <>
      <section class="card"><h2>Model providers</h2>
        <p class="meta">The agent, image/code summary plugins, tag suggestions and keywords use these. Any OpenAI Chat Completions–compatible API works.</p>
        {provs.map(([n, p], i) => (
          <div class="prov" key={i}>
            <div class="row">
              <input class="pname" value={n} aria-label="Provider name" onChange={(e) => {
                const nn = e.currentTarget.value.trim(); if (!nn || nn === n) return
                setProvs(provs.map(([k, v], j) => (j === i ? [nn, { ...v, _from: v._from || k }] : [k, v])))
              }} />
              {cfg.llm?.default === n && <span class="tg">default</span>}
              <span class="grow meta small">{test[n]}</span>
              <Btn onClick={async () => { setTest({ ...test, [n]: 'Saving and testing…' }); if (await save(cfg, 'Saved')) {
                try { const r = await post('/api/llm/test', { provider: n }); setTest({ ...test, [n]: r.ok ? `OK · ${r.model} · ${r.seconds}s` : 'Failed: ' + r.error }) } catch (e) { setTest({ ...test, [n]: (e as Error).message }) } } }}>Test</Btn>
              <IconBtn label={`Delete ${n}`} onClick={async () => { if (await confirm('Delete provider', 'Consumers switch to the default.', { ok: 'Delete', danger: true })) setProvs(provs.filter((_, j) => j !== i)) }}><Ic.ITrash size={15} /></IconBtn>
            </div>
            <div class="pgrid">
              {PROV.map(([k, l, ph]) => <label class="field" key={k}>{l}<input type={k === 'api_key' ? 'password' : typeof ph === 'number' ? 'number' : 'text'} autocomplete="off"
                value={p[k] ?? ''} placeholder={String(ph)} onInput={(e) => setProvs(provs.map(([kk, v], j) => (j === i ? [kk, { ...v, [k]: typeof ph === 'number' ? +e.currentTarget.value : e.currentTarget.value }] : [kk, v])))} /></label>)}
              <label class="field wide">Extra request body (JSON)<input value={JSON.stringify(p.extra_body || {})} onChange={(e) => {
                try { const v = JSON.parse(e.currentTarget.value || '{}'); setProvs(provs.map(([kk, x], j) => (j === i ? [kk, { ...x, extra_body: v }] : [kk, x]))) } catch { act('', async () => { throw new Error('Extra body must be JSON') }) } }} /></label>
            </div>
          </div>
        ))}
        <div class="row">
          <Btn icon={<Ic.IPlus size={14} />} onClick={() => { let n = 'provider', k = 2; while (provs.some(([x]) => x === n)) n = 'provider' + k++; setProvs([...provs, [n, { token_limit_param: 'max_tokens', timeout: 120, retries: 3 }]]) }}>Add provider</Btn>
          <label class="field inline">Default<select value={cfg.llm?.default} onChange={(e) => setCfg({ ...cfg, llm: { ...cfg.llm, default: e.currentTarget.value } })}>{provs.map(([n]) => <option key={n}>{n}</option>)}</select></label>
        </div>
      </section>
      <section class="card"><h2>Who uses which provider</h2>
        <div class="users">
          {users.map(([k, l, u]) => (
            <div class="user-row" key={k}>
              <span class="user-l">{l}</span>
              <select value={u?.provider || ''} onChange={(e) => setUser(k, { provider: e.currentTarget.value })} aria-label={`${l} provider`}>
                <option value="">(default)</option>{provs.map(([n]) => <option key={n}>{n}</option>)}</select>
              <input value={u?.model || ''} placeholder="Model (optional)" onInput={(e) => setUser(k, { model: e.currentTarget.value.trim() })} aria-label={`${l} model`} />
            </div>
          ))}
        </div>
      </section>
      <section class="card"><h2>Agent</h2>
        <div class="grid-form">
          <label class="field">Reasoning effort<select value={agent.reasoning_effort || ''} onChange={(e) => setUser('agent', { reasoning_effort: e.currentTarget.value })}>
            {[['', 'Model default'], ['none', 'None'], ['minimal', 'Minimal'], ['low', 'Low'], ['medium', 'Medium'], ['high', 'High'], ['xhigh', 'Extra high'], ['max', 'Max']].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
          <label class="field">Max output tokens<input type="number" min={256} max={20000} value={agent.max_output_tokens || 3000} onInput={(e) => setUser('agent', { max_output_tokens: +e.currentTarget.value })} /></label>
          <label class="field">Temperature <span class="meta">(empty = not sent)</span><input type="number" min={0} max={2} step={0.1} value={agent.temperature ?? ''} onInput={(e) => setUser('agent', { temperature: e.currentTarget.value === '' ? null : +e.currentTarget.value })} /></label>
        </div>
        <label class="field">Extra request body (JSON)<textarea rows={3} defaultValue={JSON.stringify(agent.extra_body || {}, null, 2)} onChange={(e) => {
          try { setUser('agent', { extra_body: JSON.parse(e.currentTarget.value || '{}') }) } catch { act('', async () => { throw new Error('Extra body must be a JSON object') }) } }} /></label>
      </section>
      <SuggestCard k={cfg.suggest || {}} set={(patch) => setUser('suggest', patch)} />
      <KeywordsCard k={cfg.keywords || {}} set={(patch) => setUser('keywords', patch)} />
      <EmbeddingsCard k={cfg.embeddings || {}} set={(patch) => setUser('embeddings', patch)} />
      <SearchCard k={cfg.search || {}} set={(patch) => setCfg({ ...cfg, search: { ...(cfg.search || {}), ...patch } })} />
      <QueryCard k={cfg.query || {}} set={(patch) => setUser('query', patch)} />
      <div class="row sticky-act"><Btn kind="p" busy={busy} onClick={doSave}>Save settings</Btn></div>
    </>
  )
}

function SuggestCard({ k, set }: { k: any; set: (patch: any) => void }) {
  const num = (key: string, label: string, min: number, max: number, def: number) =>
    <label class="field">{label}<input type="number" min={min} max={max} value={k[key] ?? def} onInput={(e) => set({ [key]: +e.currentTarget.value || def })} /></label>
  return (
    <section class="card" id="suggest"><h2>Tag suggestions</h2>
      <p class="meta">Used by Suggest on a file's edit page and under Tags → AI suggestions: the model gets this prompt per file and proposes tags you then accept or dismiss.</p>
      <div class="grid-form">
        {num('max_tags', 'Tags per file', 1, 30, 6)}{num('body_chars', 'Content sent (chars)', 200, 50000, 3000)}{num('max_output_tokens', 'Max output tokens', 50, 16000, 400)}
      </div>
      <label class="field">Prompt <span class="meta">(placeholders: {'{max_tags} {vocab} {path} {name} {size} {mtime} {origin} {have} {body}'}; {'{vocab}'} = existing tags by use, {'{have}'} = the file's tags. The reply should be a JSON array of tag paths like ["Topic/Python"])</span>
        <textarea rows={10} value={k.prompt || ''} onInput={(e) => set({ prompt: e.currentTarget.value })} /></label>
    </section>
  )
}

function KeywordsCard({ k, set }: { k: any; set: (patch: any) => void }) {
  const num = (key: string, label: string, min: number, max: number, def: number) =>
    <label class="field">{label}<input type="number" min={min} max={max} value={k[key] ?? def} onInput={(e) => set({ [key]: +e.currentTarget.value || def })} /></label>
  return (
    <section class="card"><div class="row"><h2 class="grow">Keywords</h2>
      <label class="ck"><input type="checkbox" checked={!!k.enabled} onChange={(e) => set({ enabled: e.currentTarget.checked })} /> Generate automatically</label></div>
      <p class="meta">After a file's content is extracted, a model picks search keywords from it. They're searchable like content, shown on the file's page, and you can edit them by hand.
        Pick the provider under "Who uses which provider". "Generate automatically" runs a background job for every file with content (progress, pause and retry are under <a href={href('settings', {}, 'index')}>Extraction</a>);
        with it off, nothing runs unless you press Generate now there or on a file's edit page.</p>
      <div class="grid-form">
        {num('max_keywords', 'Keywords per file', 1, 50, 12)}{num('body_chars', 'Content sent (chars)', 200, 50000, 4000)}
        {num('max_output_tokens', 'Max output tokens', 50, 16000, 300)}{num('batch', 'Files per batch', 1, 500, 20)}
      </div>
      <p class="meta small">Concurrency is shared with extraction and embeddings under <a href={href('settings', {}, 'plugins')}>Plugins → Other</a>.</p>
      <label class="field">Prompt <span class="meta">(placeholders: {'{content} {name} {path} {max}'}; the reply should be a JSON array of strings)</span>
        <textarea rows={5} value={k.prompt || ''} onInput={(e) => set({ prompt: e.currentTarget.value })} /></label>
    </section>
  )
}

function EmbeddingsCard({ k, set }: { k: any; set: (patch: any) => void }) {
  const num = (key: string, label: string, min: number, max: number, def: number) =>
    <label class="field">{label}<input type="number" min={min} max={max} value={k[key] ?? def} onInput={(e) => set({ [key]: +e.currentTarget.value || def })} /></label>
  return (
    <section class="card"><div class="row"><h2 class="grow">Embeddings</h2>
      <label class="ck"><input type="checkbox" checked={!!k.enabled} onChange={(e) => set({ enabled: e.currentTarget.checked })} /> Generate automatically</label></div>
      <p class="meta">Optional dense vectors for Semantic and Hybrid search via an OpenAI-compatible <code>/v1/embeddings</code> endpoint.
        Pick the provider and model under "Who uses which provider" (API key may be empty for self-hosted servers). Progress, pause and retry are under <a href={href('settings', {}, 'index')}>Extraction</a>.
        Changing model or dimensions wipes stored vectors on the next run and re-embeds all files.</p>
      <div class="grid-form">
        {num('dim', 'Dimensions', 64, 2048, 512)}{num('chunk_chars', 'Chunk size (chars)', 200, 8000, 1500)}
        {num('max_chunks', 'Max chunks / file', 1, 16, 3)}{num('batch', 'Chunks per batch', 1, 64, 8)}{num('hybrid_k', 'Hybrid RRF k', 1, 500, 60)}
      </div>
      <label class="field">Query instruction <span class="meta">(for asymmetric models like Qwen3; empty = raw query)</span>
        <input value={k.query_instruction ?? ''} onInput={(e) => set({ query_instruction: e.currentTarget.value })} /></label>
      <label class="ck" style={{ marginTop: 10 }}><input type="checkbox" checked={!!k.image_input} onChange={(e) => set({ image_input: e.currentTarget.checked })} />
        <span>Image input <span class="meta small">— pass thumbnail to a vision-capable embedding model for every image file (alongside any text chunks)</span></span></label>
    </section>
  )
}

function SearchCard({ k, set }: { k: any; set: (patch: any) => void }) {
  return (
    <section class="card"><h2>Search</h2>
      <p class="meta">Default search mode used in the web UI when no mode is selected in the URL.
        Switch to Hybrid or Semantic after embeddings have been generated for most files.</p>
      <label class="field inline">Default mode
        <select value={k.default_mode || 'text'} onChange={(e) => set({ default_mode: e.currentTarget.value })}>
          <option value="text">Text — full-text BM25 (always works, no embeddings needed)</option>
          <option value="hybrid">Hybrid — text + vector, RRF-fused (recommended once embeddings are done)</option>
          <option value="semantic">Semantic — vector only (pure meaning search)</option>
        </select>
      </label>
    </section>
  )
}

function QueryCard({ k, set }: { k: any; set: (patch: any) => void }) {
  return (
    <section class="card"><h2>SQL query</h2>
      <p class="meta">Used by Library → Filters → SQL query → Write SQL: the model turns a description into a read-only query over the index. Pick the provider under "Who uses which provider".</p>
      <div class="grid-form">
        <label class="field">Max output tokens<input type="number" min={100} max={16000} value={k.max_output_tokens ?? 2000} onInput={(e) => set({ max_output_tokens: +e.currentTarget.value || 2000 })} /></label>
      </div>
      <label class="field">Prompt <span class="meta">(system prompt; placeholders: {'{schema} {now}'}; {'{schema}'} = the CREATE statements, {'{now}'} = current unix time)</span>
        <textarea rows={10} value={k.prompt || ''} onInput={(e) => set({ prompt: e.currentTarget.value })} /></label>
    </section>
  )
}

export function PluginsSection() {
  const { cfg, setCfg, plugins, save } = useConfig()
  const [busy, setBusy] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [indexedExts, setIndexedExts] = useState<{ ext: string; count: number; size: number }[]>([])
  const [newExt, setNewExt] = useState('')
  const [raw, setRaw] = useState<string | null>(null)
  const loadExts = async () => {
    setRefreshing(true)
    try {
      const xs = await get<{ ext: string; count: number; size: number }[]>('/api/extensions', undefined, { quiet: true })
      setIndexedExts(xs)
      return xs
    } catch { return [] }
    finally { setRefreshing(false) }
  }
  useEffect(() => { loadExts() }, [])
  if (!cfg) return <Loading />
  const pc = (n: string) => cfg.plugins?.[n] || {}
  const setPc = (n: string, patch: any) => setCfg({ ...cfg, plugins: { ...cfg.plugins, [n]: { ...pc(n), ...patch } } })
  const em = cfg.ext_map || {}
  const autoFor = (e: string) => { let b: any = null; plugins.forEach((p) => { if (p.enabled && p.extensions.includes(e) && (!b || p.priority >= b.priority)) b = p }); return b?.name || '__off' }
  const extCounts = new Map(indexedExts.map((x) => [x.ext, x.count]))
  const exts = [...new Set([...indexedExts.map((x) => x.ext), ...plugins.flatMap((p) => p.extensions), ...Object.keys(em)])]
    .sort((a, b) => (extCounts.get(b) || 0) - (extCounts.get(a) || 0) || a.localeCompare(b))
  const doSave = async () => {
    setBusy(true)
    let c = cfg
    if (raw !== null) { try { c = { ...JSON.parse(raw), storage: cfg.storage } } catch { setBusy(false); return act('', async () => { throw new Error('Config JSON is invalid') }) } }
    await save(c, 'Saved. Files whose plugin routing changed will be re-extracted.'); setRaw(null); setBusy(false)
  }
  return (
    <>
      {plugins.map((p) => {
        const c = pc(p.name), en = c.enabled !== false
        return (
          <section class="card" key={p.name}>
            <div class="row"><h2 class="grow">{p.name}</h2><label class="ck"><input type="checkbox" checked={en} onChange={(e) => setPc(p.name, { enabled: e.currentTarget.checked })} /> Enabled</label></div>
            <p class="meta">{p.description}</p>
            {p.check && <p class="err small">Unavailable: {p.check}</p>}
            <p class="meta small">Extensions: {p.extensions.join(' ') || '-'}</p>
            {Object.keys(p.defaults).length > 0 && <details><summary>Options</summary><div class="grid-form">
              {Object.entries(p.defaults).map(([k, d]: [string, any]) => {
                const v = k in c ? c[k] : d
                if (typeof d === 'boolean') return <label class="ck" key={k}><input type="checkbox" checked={!!v} onChange={(e) => setPc(p.name, { [k]: e.currentTarget.checked })} /> {k}</label>
                if (typeof d === 'number') return <label class="field" key={k}>{k}<input type="number" step="any" value={v} onInput={(e) => setPc(p.name, { [k]: +e.currentTarget.value })} /></label>
                if (d && typeof d === 'object') return <label class="field wide" key={k}>{k}<textarea rows={3} defaultValue={JSON.stringify(v)} onChange={(e) => { try { setPc(p.name, { [k]: JSON.parse(e.currentTarget.value) }) } catch { /* keep */ } }} /></label>
                return <label class={String(v).length > 60 ? 'field wide' : 'field'} key={k}>{k}{String(v).length > 60 ? <textarea rows={3} value={v} onInput={(e) => setPc(p.name, { [k]: e.currentTarget.value })} />
                  : <input type={(p.secrets || []).includes(k) ? 'password' : 'text'} value={v} onInput={(e) => setPc(p.name, { [k]: e.currentTarget.value })} />}</label>
              })}</div></details>}
          </section>
        )
      })}
      <section class="card">
        <div class="row">
          <h2 class="grow">Extension → plugin</h2>
          <Btn icon={<Ic.IRefresh size={14} />} busy={refreshing} onClick={() => act('Refreshing file types', loadExts, (xs) => `Found ${xs.length} indexed file types`)}>Refresh file types</Btn>
        </div>
        <p class="meta">Includes all file extensions currently in the index ({indexedExts.length} types) plus plugin defaults. "Don't extract" indexes only the name and metadata.</p>
        <div class="extmap">{exts.map((e) => {
          const v = e in em ? (em[e] === '' ? '__off' : em[e]) : autoFor(e)
          const ct = extCounts.get(e)
          return <label class="er" key={e}>
            <span class="er-ext">{e}{ct ? <small class="meta"> {ct.toLocaleString()}</small> : null}</span>
            <select value={v} onChange={(x) => {
              const val = x.currentTarget.value, n = { ...em }
              if (val === autoFor(e)) delete n[e]; else n[e] = val === '__off' ? '' : val
              setCfg({ ...cfg, ext_map: n })
            }}>{plugins.map((p) => <option key={p.name}>{p.name}</option>)}<option value="__off">Don't extract</option></select>
          </label>
        })}</div>
        <form class="row" onSubmit={(e) => { e.preventDefault(); let x = newExt.trim().toLowerCase(); if (!x) return; if (x[0] !== '.') x = '.' + x; if (!(x in em)) setCfg({ ...cfg, ext_map: { ...em, [x]: '' } }); setNewExt('') }}>
          <input placeholder="New extension, e.g. .epub" value={newExt} onInput={(e) => setNewExt(e.currentTarget.value)} /><Btn type="submit">Add</Btn></form>
      </section>
      <section class="card"><h2>Other</h2>
        <div class="grid-form">
          <label class="field">Worker concurrency <span class="meta">(extraction, keywords, embeddings)</span>
            <input type="number" min={1} max={8} value={cfg.concurrency} onInput={(e) => setCfg({ ...cfg, concurrency: Math.max(1, +e.currentTarget.value || 1) })} /></label>
        </div>
        <label class="field">Exclude <span class="meta">(one glob per line; applies inside whole-folder categories, e.g. node_modules)</span>
          <textarea rows={5} value={(cfg.exclude || []).join('\n')} onInput={(e) => setCfg({ ...cfg, exclude: e.currentTarget.value.split('\n').map((x) => x.trim()).filter(Boolean) })} /></label>
        <details onToggle={(e) => { if ((e.currentTarget as HTMLDetailsElement).open && raw === null) setRaw(JSON.stringify(cfg, null, 2)) }}>
          <summary>Advanced: full config JSON</summary>
          <textarea rows={20} class="mono" value={raw ?? ''} onInput={(e) => setRaw(e.currentTarget.value)} aria-label="Full config JSON" />
          <p class="meta small">Edits here replace the form above when you save. Storage categories are edited under Storage.</p>
        </details>
      </section>
      <div class="row sticky-act"><Btn kind="p" busy={busy} onClick={doSave}>Save settings</Btn></div>
    </>
  )
}
