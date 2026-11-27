// Agent: read-only search agent. Each question shows a collapsible process (stages, tool calls,
// reasoning) and the answer; [[file:ID]] in answers renders as file cards.

import type { ComponentChildren } from 'preact'
import { useEffect, useRef, useState } from 'preact/hooks'
import { get, post } from '../lib/api'
import { href } from '../lib/router'
import { authed } from '../lib/store'
import type { FileRow } from '../lib/types'
import { cls, day, hs } from '../lib/util'
import * as Ic from '../components/icons'
import { Btn, Empty, Pager, Spinner, Thumb } from '../components/ui'
import { TagChips } from '../components/FileGrid'

interface Step { kind: 'tool' | 'note' | 'reason'; title: string; body: string; result?: string; error?: boolean; running?: boolean; sample?: any }
interface Turn { q: string; status: string; live: boolean; steps: Step[]; draft: string; answer: string; cards: Record<number, FileRow>; error?: string }

const SKEY = 'filedex_agent_session'

export function AgentPage() {
  const [turns, setTurns] = useState<Turn[]>([])
  const [q, setQ] = useState('')
  const [busy, setBusy] = useState(false)
  const [tab, setTab] = useState<'chat' | 'files'>('chat')
  const [count, setCount] = useState(0)
  const session = useRef<string | null>(sessionStorage.getItem(SKEY))
  const abort = useRef<AbortController | null>(null)
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const sid = session.current
    if (!sid) return
    get('/api/agent/session', { session: sid }, { quiet: true }).then((s) => {
      setCount(s.files_total)
      const cards = Object.fromEntries(s.cards.map((r: any) => [r.id, r]))
      const out: Turn[] = []
      for (let i = 0; i < s.history.length - 1; i += 2) {
        const a = s.history[i], b = s.history[i + 1]
        if (a.role === 'user' && b.role === 'assistant') out.push({ q: a.content, status: 'Done', live: false, steps: [], draft: '', answer: b.content, cards })
      }
      setTurns(out)
    }).catch(() => { sessionStorage.removeItem(SKEY); session.current = null })
  }, [])
  const patch = (fn: (t: Turn) => void) => setTurns((ts) => { const n = [...ts]; const t = { ...n[n.length - 1], steps: [...n[n.length - 1].steps] }; fn(t); n[n.length - 1] = t; return n })
  const ask = async (e: Event) => {
    e.preventDefault()
    const question = q.trim()
    if (!question || busy) return
    setQ(''); setBusy(true); setTab('chat')
    setTurns((ts) => [...ts, { q: question, status: 'Connecting', live: true, steps: [], draft: '', answer: '', cards: {} }])
    setTimeout(() => end.current?.scrollIntoView({ block: 'end', behavior: 'smooth' }), 50)
    const ac = abort.current = new AbortController()
    try {
      const resp = await fetch('/api/agent/run', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question, session: session.current }), signal: ac.signal })
      if (resp.status === 401) { authed.value = false; throw new Error('Signed out') }
      if (!resp.ok) throw new Error((await resp.json().catch(() => ({}))).error || String(resp.status))
      const reader = resp.body!.getReader(), dec = new TextDecoder()
      let buf = '', done = false
      for (;;) {
        const c = await reader.read()
        if (c.done) break
        buf += dec.decode(c.value, { stream: true })
        let i
        while ((i = buf.indexOf('\n')) >= 0) {
          const line = buf.slice(0, i); buf = buf.slice(i + 1)
          if (!line.trim()) continue
          const ev = JSON.parse(line)
          if (ev.type === 'done' || ev.type === 'cancelled') done = true
          onEvent(ev)
        }
      }
      if (!done) throw new Error('Connection closed early')
    } catch (err) {
      const m = (err as Error).name === 'AbortError' ? 'Stopped' : (err as Error).message
      patch((t) => { t.live = false; t.status = m; if (m !== 'Stopped') t.error = m })
    } finally { setBusy(false); abort.current = null }
  }
  const onEvent = (ev: any) => {
    if (ev.type === 'session') { session.current = ev.id; sessionStorage.setItem(SKEY, ev.id); return }
    patch((t) => {
      if (ev.type === 'stage') t.status = ev.text
      else if (ev.type === 'reasoning') { const l = t.steps[t.steps.length - 1]; if (l?.kind === 'reason') t.steps[t.steps.length - 1] = { ...l, body: l.body + ev.text }; else t.steps.push({ kind: 'reason', title: 'Reasoning', body: ev.text }) }
      else if (ev.type === 'token') t.draft += ev.text
      else if (ev.type === 'tool_start') {
        if (t.draft.trim()) { t.steps.push({ kind: 'note', title: 'Model note', body: t.draft }); t.draft = '' }
        t.steps.push({ kind: 'tool', title: ev.name === 'sql_query' ? 'Query index' : 'Read file', body: ev.name === 'sql_query' ? String(ev.args.sql || '') : JSON.stringify(ev.args, null, 2), running: true })
        t.status = 'Running ' + ev.name
      } else if (ev.type === 'tool_result') {
        const i = t.steps.map((s) => s.kind).lastIndexOf('tool')
        if (i >= 0) t.steps[i] = { ...t.steps[i], running: false, result: ev.summary, error: !!ev.error, sample: ev.sample }
        if (Number.isInteger(ev.files_total)) setCount(ev.files_total)
        t.status = 'Analyzing results'
      } else if (ev.type === 'done') {
        setCount(ev.files_total); t.draft = ''; t.live = false; t.status = 'Done'
        t.answer = ev.answer; t.cards = Object.fromEntries(ev.cards.map((r: any) => [r.id, r]))
      } else if (ev.type === 'cancelled') { t.live = false; t.status = 'Stopped' }
      else if (ev.type === 'error') { t.live = false; t.status = 'Error'; t.error = ev.message || 'Agent error' }
    })
  }
  const stop = () => { if (session.current) post('/api/agent/cancel', { session: session.current }).catch(() => {}); abort.current?.abort() }
  const clear = () => {
    const sid = session.current
    abort.current?.abort(); session.current = null; sessionStorage.removeItem(SKEY); setTurns([]); setCount(0); setTab('chat')
    if (sid) post('/api/agent/clear', { session: sid }).catch(() => {})
  }
  return (
    <div class="page agent">
      <form class="card agent-form" onSubmit={ask}>
        <div class="row"><input class="grow" value={q} onInput={(e) => setQ(e.currentTarget.value)} placeholder="Describe the files, content or filters you're looking for. Follow-ups work too." aria-label="Ask the agent" autoFocus />
          {busy ? <Btn onClick={stop} icon={<Ic.IPause size={14} />}>Stop</Btn> : <Btn kind="p" type="submit" icon={<Ic.IArrowUp size={15} />}>Send</Btn>}</div>
      </form>
      <nav class="tabs"><button type="button" class={cls(tab === 'chat' && 'on')} onClick={() => setTab('chat')}>Chat</button>
        <button type="button" class={cls(tab === 'files' && 'on')} onClick={() => setTab('files')}>Files found <span class="badge">{count}</span></button>
        <span class="grow" /><Btn kind="ghost" onClick={clear}>Clear chat</Btn></nav>
      {tab === 'chat' ? (turns.length ? turns.map((t, i) => <TurnView key={i} t={t} />) :
        <Empty icon={<Ic.IAgent size={32} />} title="Ask about your files">The agent queries the index read-only and shows each step.</Empty>)
        : <AgentFiles session={session.current} />}
      <div ref={end} />
    </div>
  )
}

function TurnView({ t }: { t: Turn }) {
  const [open, setOpen] = useState(t.live)
  useEffect(() => { setOpen(t.live) }, [t.live])
  return (
    <article class="card agent-turn">
      <div class="agent-user"><b>You</b><div>{t.q}</div></div>
      {(t.steps.length > 0 || t.live) && <details class="agent-process" open={open} onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}>
        <summary>{t.live && <Spinner size={12} />} Process · {t.status}</summary>
        <div class="agent-steps">
          {t.steps.map((s, i) => s.kind === 'reason' ? <details key={i} class="agent-reason"><summary>Reasoning</summary><pre>{s.body}</pre></details> :
            <div key={i} class={cls('agent-step', s.running && 'running')}><div class="agent-step-h">{s.title}</div><pre>{s.body}</pre>
              {s.running ? <div class="meta small"><Spinner size={11} /> Running…</div> : s.result && <div class={cls('meta small', s.error && 'err')}>{s.result}</div>}
              {s.sample?.length > 0 && <details><summary>First rows</summary><pre>{JSON.stringify(s.sample, null, 2)}</pre></details>}</div>)}
          {t.draft && <div class="agent-draft">{t.draft}</div>}
        </div>
      </details>}
      {t.error && <p class="err">{t.error}</p>}
      {t.answer && <div class="agent-answer">{renderMd(t.answer, t.cards)}</div>}
    </article>
  )
}

function Card({ r }: { r: FileRow }) {
  return <a class="agent-card" href={href('files', { open: r.id })}><Thumb r={r} size={320} icon={22} />
    <div class="grow"><div class="brk">{r.name || r.path}</div><div class="meta small">{hs(r.size)} · {day(r.mtime)} · {r.category || r.path}</div><TagChips tags={r.tags} /></div></a>
}

function AgentFiles({ session }: { session: string | null }) {
  const [page, setPage] = useState(1)
  const [r, setR] = useState<any>(null)
  useEffect(() => { if (session) get('/api/agent/files', { session, offset: (page - 1) * 30, limit: 30 }).then(setR).catch(() => setR({ rows: [], total: 0 })) }, [session, page])
  if (!session) return <Empty title="No files yet">Files the agent finds show up here.</Empty>
  if (!r) return <Spinner />
  return <div class="card">{r.rows.length ? r.rows.map((x: any) => <Card key={x.id} r={x} />) : <p class="meta">No files found yet.</p>}
    <Pager page={page} pages={Math.ceil(r.total / 30)} onPage={setPage} /></div>
}

// minimal markdown: headings, lists, code fences, inline code/bold/italic, links, [[file:ID]] cards
function inline(s: string, key: number): ComponentChildren {
  const out: ComponentChildren[] = []
  const rx = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*|\[[^\]]+\]\(https?:\/\/[^\s)]+\))/g
  let last = 0, m, k = 0
  while ((m = rx.exec(s))) {
    out.push(s.slice(last, m.index))
    const x = m[0]
    if (x[0] === '`') out.push(<code key={k++}>{x.slice(1, -1)}</code>)
    else if (x.startsWith('**')) out.push(<strong key={k++}>{x.slice(2, -2)}</strong>)
    else if (x[0] === '*') out.push(<em key={k++}>{x.slice(1, -1)}</em>)
    else { const mm = x.match(/^\[([^\]]+)\]\((.+)\)$/)!; out.push(<a key={k++} href={mm[2]} target="_blank" rel="noopener noreferrer">{mm[1]}</a>) }
    last = rx.lastIndex
  }
  out.push(s.slice(last))
  return <span key={key}>{out}</span>
}
function renderMd(md: string, cards: Record<number, FileRow>) {
  const out: ComponentChildren[] = []
  let code: string[] | null = null, list: ComponentChildren[] | null = null, k = 0
  const flush = () => { if (list) { out.push(<ul key={k++}>{list}</ul>); list = null } }
  for (const line of String(md || '').split(/\r?\n/)) {
    if (/^\s*```/.test(line)) { flush(); if (code) { out.push(<pre key={k++}><code>{code.join('\n')}</code></pre>); code = null } else code = []; continue }
    if (code) { code.push(line); continue }
    const fm = [...line.matchAll(/\[\[file:(\d+)\]\]/g)]
    if (fm.length) {
      flush()
      let last = 0
      for (const m of fm) {
        const before = line.slice(last, m.index).trim(); if (before) out.push(<p key={k++}>{inline(before, k)}</p>)
        out.push(cards[+m[1]] ? <Card key={k++} r={cards[+m[1]]} /> : <p key={k++}>{m[0]}</p>)
        last = m.index! + m[0].length
      }
      const after = line.slice(last).trim(); if (after) out.push(<p key={k++}>{inline(after, k)}</p>)
      continue
    }
    const b = line.match(/^\s*[-*]\s+(.+)$/)
    if (b) { (list ??= []).push(<li key={k++}>{inline(b[1], k)}</li>); continue }
    flush()
    if (!line.trim()) continue
    const h = line.match(/^(#{1,3})\s+(.+)$/)
    out.push(h ? <h4 key={k++}>{inline(h[2], k)}</h4> : <p key={k++}>{inline(line, k)}</p>)
  }
  flush()
  if (code) out.push(<pre key={k++}><code>{(code as string[]).join('\n')}</code></pre>)
  return out
}
