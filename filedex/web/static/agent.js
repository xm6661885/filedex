'use strict';
// ---------- Agent: each question gets its own collapsible process + answer in one conversation
const AG = {run: 0, abort: null, session: null, fileOff: 0, turn: null, restored: false, PAGE: 30};
const EMPTY_FEED = '<div class="card agent-empty">Ask a question. The agent queries the index and shows each step.</div>';
VIEWS.agent = {show() { restoreAgent(); if (!AG.abort) $('#agent-q').focus() }};

function agentCard(r) {
  const e = (r.ext || '').toLowerCase(), th = IMG.has(e) || VID.has(e);
  return `<div class="agent-card" data-id="${r.id}" tabindex="0" role="button">${th ? `<img loading="lazy" src="/api/thumb?id=${r.id}&size=160" alt="">` : `<span class="big">${kindIcon(r)}</span>`}
    <div class="grow"><div style="word-break:break-all">${esc(r.name || r.path)}</div><div class="meta">${hs(r.size)} · ${day(r.mtime)} · ${esc(r.category || r.path)}</div>${chipsOf(r)}</div></div>`;
}
function agentTab(which) {
  $$('[data-agent-tab]').forEach(b => b.setAttribute('aria-current', b.dataset.agentTab == which ? 'page' : 'false'));
  $('#agent-chat').classList.toggle('hide', which != 'chat'); $('#agent-files').classList.toggle('hide', which != 'files');
  if (which == 'files') loadAgentFiles();
}
$$('[data-agent-tab]').forEach(b => b.onclick = () => agentTab(b.dataset.agentTab));
function agentBusy(on) { $('#agent-go').disabled = on; $('#agent-stop').classList.toggle('hide', !on); AG.turn?.draft.classList.toggle('live', on) }
function agentStatus(t, spin = false) { AG.turn.status.innerHTML = (spin ? '<span class="spin"></span>' : '') + esc(t); AG.turn.process.querySelector('summary').textContent = 'Process · ' + t }
function agentCount(n) { $('#agent-count').textContent = n }
function newTurn(question) {
  $('#agent-feed .agent-empty')?.remove();
  const root = document.createElement('article'); root.className = 'card agent-turn';
  root.innerHTML = '<div class="agent-user"><b>You</b><div class="q"></div></div><details class="agent-process" open><summary>Process</summary><div class="agent-process-scroll"><div class="agent-status"></div><div class="agent-steps"></div><div class="agent-draft live"></div></div></details><div class="agent-answer"></div>';
  $('.q', root).textContent = question; $('#agent-feed').append(root);
  return {root, process: $('.agent-process', root), scroll: $('.agent-process-scroll', root), status: $('.agent-status', root),
    steps: $('.agent-steps', root), draft: $('.agent-draft', root), answer: $('.agent-answer', root), step: null, reason: null};
}
async function restoreAgent() {
  if (AG.restored) return; AG.restored = true;
  const sid = sessionStorage.getItem('filedex_agent_session'); if (!sid) return;
  try {
    const snap = await api('/api/agent/session?session=' + encodeURIComponent(sid));
    if (AG.run || $('#agent-feed .agent-turn')) return;
    AG.session = sid; agentCount(snap.files_total); const cards = Object.fromEntries(snap.cards.map(r => [r.id, r]));
    for (let i = 0; i < snap.history.length - 1; i += 2) {
      const q = snap.history[i], a = snap.history[i + 1]; if (q.role != 'user' || a.role != 'assistant') continue;
      const t = newTurn(q.content); t.process.remove(); t.answer.innerHTML = renderMd(a.content, cards);
    }
    AG.turn = null;
  } catch (e) { sessionStorage.removeItem('filedex_agent_session') }
}
const follow = () => { const sc = AG.turn?.scroll; if (sc && AG.turn.process.open) sc.scrollTop = sc.scrollHeight };
function agentEvent(ev) {
  const T = AG.turn;
  if (ev.type == 'session') { AG.session = ev.id; sessionStorage.setItem('filedex_agent_session', ev.id); return }
  if (ev.type == 'stage') { agentStatus(ev.text, true); T.step = T.reason = null; follow(); return }
  if (ev.type == 'reasoning') {
    if (!T.reason) { const d = document.createElement('details'); d.className = 'agent-reason'; d.open = true; d.innerHTML = '<summary>Reasoning</summary><pre></pre>'; T.steps.append(d); T.reason = $('pre', d) }
    if (T.reason.textContent.length < 100000) T.reason.textContent += ev.text; follow(); return;
  }
  if (ev.type == 'token') { T.draft.textContent += ev.text; follow(); return }
  if (ev.type == 'tool_start') {
    if (T.draft.textContent.trim()) { const n = document.createElement('div'); n.className = 'agent-step'; n.innerHTML = '<div class="agent-step-head">Model note</div><div></div>'; n.lastChild.textContent = T.draft.textContent; T.steps.append(n); T.draft.textContent = '' }
    const el = document.createElement('div'); el.className = 'agent-step running';
    el.innerHTML = '<div class="agent-step-head"></div><pre></pre><div class="meta"><span class="spin"></span> Running…</div>';
    $('.agent-step-head', el).textContent = ev.name == 'sql_query' ? 'Query index' : 'Read file';
    $('pre', el).textContent = ev.name == 'sql_query' ? String(ev.args.sql || '') : JSON.stringify(ev.args, null, 2);
    T.steps.append(el); T.step = el; agentStatus('Running ' + ev.name, true); follow(); return;
  }
  if (ev.type == 'tool_result') {
    if (T.step) {
      T.step.classList.remove('running'); const n = $('.meta', T.step); n.textContent = ev.summary; n.classList.toggle('err', !!ev.error);
      if (ev.sample?.length) { const d = document.createElement('details'); d.innerHTML = '<summary>First 3 rows</summary><pre></pre>'; $('pre', d).textContent = JSON.stringify(ev.sample, null, 2); T.step.append(d) }
    }
    if (Number.isInteger(ev.files_total)) { agentCount(ev.files_total); if (!$('#agent-files').classList.contains('hide')) loadAgentFiles() }
    agentStatus('Analyzing results', true); follow(); return;
  }
  if (ev.type == 'done') {
    agentCount(ev.files_total); T.draft.textContent = ''; T.draft.classList.remove('live');
    T.answer.innerHTML = renderMd(ev.answer, Object.fromEntries(ev.cards.map(r => [r.id, r])));
    agentStatus('Done'); T.process.open = false; if (!$('#agent-files').classList.contains('hide')) loadAgentFiles(); return;
  }
  if (ev.type == 'cancelled') { agentStatus('Stopped'); T.process.open = false; return }
  if (ev.type == 'error') throw new Error(ev.message || 'Agent error');
}
// minimal markdown: headings, lists, code fences, inline code/bold/italic, http links, [[file:ID]] cards
function inline(raw) {
  const slots = []; let s = esc(raw).replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, l, u) => `\u0001${slots.push(`<a href="${u}" target="_blank" rel="noopener noreferrer">${l}</a>`) - 1}\u0002`);
  s = s.replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>').replace(/\*([^*]+)\*/g, '<em>$1</em>');
  return s.replace(/\u0001(\d+)\u0002/g, (_, i) => slots[+i]);
}
function fileLine(line, cards) {
  let out = '', last = 0, found = false, m; const rx = /\[\[file:(\d+)\]\]/g;
  while ((m = rx.exec(line))) {
    if ((line.slice(0, m.index).match(/`/g) || []).length % 2) continue;
    const before = line.slice(last, m.index).trim(); if (before) out += `<p>${inline(before)}</p>`;
    out += cards[+m[1]] ? agentCard(cards[+m[1]]) : `<p>${esc(m[0])}</p>`; last = rx.lastIndex; found = true;
  }
  if (!found) return null; const after = line.slice(last).trim(); return out + (after ? `<p>${inline(after)}</p>` : '');
}
function renderMd(md, cards) {
  let html = '', code = false, list = false;
  for (const line of String(md || '').split(/\r?\n/)) {
    if (/^\s*```/.test(line)) { if (list) { html += '</ul>'; list = false } html += code ? '</code></pre>' : '<pre><code>'; code = !code; continue }
    if (code) { html += esc(line) + '\n'; continue }
    const f = fileLine(line, cards); if (f !== null) { if (list) { html += '</ul>'; list = false } html += f; continue }
    const b = line.match(/^\s*[-*]\s+(.+)$/); if (b) { if (!list) { html += '<ul>'; list = true } html += '<li>' + inline(b[1]) + '</li>'; continue }
    if (list) { html += '</ul>'; list = false } if (!line.trim()) continue;
    const h = line.match(/^(#{1,3})\s+(.+)$/); html += h ? `<h${h[1].length + 1}>${inline(h[2])}</h${h[1].length + 1}>` : `<p>${inline(line)}</p>`;
  }
  return html + (list ? '</ul>' : '') + (code ? '</code></pre>' : '');
}
async function loadAgentFiles() {
  const box = $('#agent-file-list');
  if (!AG.session) { box.innerHTML = '<div class="agent-empty">Files the agent finds show up here.</div>'; return }
  const sid = AG.session, off = AG.fileOff; box.innerHTML = '<p class="meta"><span class="spin"></span> Loading files…</p>';
  try {
    const r = await api('/api/agent/files?' + new URLSearchParams({session: sid, offset: off, limit: AG.PAGE})); if (sid != AG.session || off != AG.fileOff) return;
    agentCount(r.total);
    box.innerHTML = r.rows.length ? `<p class="meta">${r.total} files · page ${Math.floor(off / AG.PAGE) + 1}</p>` + r.rows.map(agentCard).join('') : '<div class="agent-empty">No files found yet.</div>';
    $('#agent-file-pages').innerHTML = r.total > AG.PAGE ? `<button class="s" type="button" data-ap="-1" ${off ? '' : 'disabled'}>Previous</button><span class="meta">${Math.floor(off / AG.PAGE) + 1} / ${Math.ceil(r.total / AG.PAGE)}</span><button class="s" type="button" data-ap="1" ${off + AG.PAGE < r.total ? '' : 'disabled'}>Next</button>` : '';
  } catch (e) { if (sid == AG.session) box.innerHTML = `<p class="err">${esc(e.message)}</p>` }
}
$('#agent-file-pages').addEventListener('click', e => { const b = e.target.closest('[data-ap]'); if (b) { AG.fileOff += +b.dataset.ap * AG.PAGE; loadAgentFiles() } });
$('#agent-form').onsubmit = async e => {
  e.preventDefault(); const question = $('#agent-q').value.trim(); if (!question || AG.abort) return;
  const run = ++AG.run, ac = AG.abort = new AbortController(), sid = AG.session; agentTab('chat');
  AG.turn = newTurn(question); $('#agent-q').value = ''; agentStatus('Connecting', true); agentBusy(true);
  requestAnimationFrame(() => AG.turn?.root.scrollIntoView({block: 'end', behavior: 'smooth'}));
  try {
    const resp = await fetch('/api/agent/run', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({question, session: sid}), signal: ac.signal});
    if (resp.status == 401) { showLogin(true); throw new Error('login') }
    if (!resp.ok) throw new Error((await resp.json().catch(() => ({}))).error || String(resp.status));
    const reader = resp.body.getReader(), dec = new TextDecoder(); let buf = '', done = false;
    for (;;) {
      const c = await reader.read(); if (c.done) break; buf += dec.decode(c.value, {stream: true}); let end;
      while ((end = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, end); buf = buf.slice(end + 1); if (!line.trim()) continue; if (run != AG.run) return;
        const ev = JSON.parse(line); agentEvent(ev); if (ev.type == 'done' || ev.type == 'cancelled') done = true;
      }
    }
    if (!done) throw new Error('Connection closed early');
  } catch (err) {
    if (run == AG.run && AG.turn) {
      agentStatus(err.name == 'AbortError' ? 'Stopped' : err.message == 'login' ? 'Session expired' : 'Error'); AG.turn.process.open = false;
      if (err.name != 'AbortError' && err.message != 'login') AG.turn.answer.innerHTML = `<p class="err">${esc(err.message)}</p>`;
    }
  } finally { if (run == AG.run) { agentBusy(false); AG.abort = null } }
};
$('#agent-stop').onclick = () => { if (AG.session) api('/api/agent/cancel', {session: AG.session}).catch(() => {}); AG.abort?.abort() };
$('#agent-clear').onclick = () => {
  const sid = AG.session; AG.run++; AG.abort?.abort(); Object.assign(AG, {abort: null, session: null, turn: null, fileOff: 0}); agentCount(0); agentBusy(false);
  sessionStorage.removeItem('filedex_agent_session'); $('#agent-q').value = ''; $('#agent-feed').innerHTML = EMPTY_FEED;
  $('#agent-file-list').innerHTML = '<div class="agent-empty">Files the agent finds show up here.</div>'; $('#agent-file-pages').innerHTML = ''; agentTab('chat');
  if (sid) api('/api/agent/clear', {session: sid}).catch(() => {});
};
const agentOpen = e => { const c = e.target.closest('.agent-card[data-id]'); if (c && (e.type == 'click' || e.key == 'Enter')) FILES.open(c.dataset.id) };
$('#v-agent').addEventListener('click', agentOpen); $('#v-agent').addEventListener('keydown', agentOpen);
