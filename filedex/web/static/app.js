'use strict';
// ---------- core helpers shared by files.js / agent.js / manage.js
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const hs = n => { n = +n || 0; for (const u of ['B', 'K', 'M', 'G', 'T']) { if (n < 1024 || u == 'T') return (u == 'B' ? n : n.toFixed(1)) + u; n /= 1024 } };
const dt = t => t ? new Date(t * 1000).toLocaleString('zh-CN', {hour12: false}) : '-';
const day = t => t ? new Date(t * 1000).toLocaleDateString('zh-CN') : '';
const tagList = v => String(v || '').split(/[,，\n]/).map(x => x.trim()).filter(Boolean);
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function api(path, body, opt = {}) {
  const init = body != null ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body), signal: opt.signal} : {signal: opt.signal};
  const r = await fetch(path, init);
  if (r.status == 401) { showLogin(true); throw new Error('login') }
  const ct = r.headers.get('content-type') || '';
  const j = ct.includes('json') ? await r.json() : {error: (await r.text()).slice(0, 200)};
  if (!r.ok) throw Object.assign(new Error(j?.error || 'HTTP ' + r.status), {status: r.status});
  return j;
}
// errors from api() calls in event handlers: login is handled, aborts are silent, rest -> toast
function fail(e) { if (e?.name == 'AbortError' || e?.message == 'login') return; console.error(e); toast(e.message || String(e), {err: true}) }

// ---------- toasts
function toast(msg, {err = false, action = null, ms = 4000} = {}) {
  const t = document.createElement('div'); t.className = 'toast' + (err ? ' err' : ''); t.setAttribute('role', err ? 'alert' : 'status');
  t.innerHTML = `<span class="grow">${esc(msg)}</span>`;
  if (action) { const b = document.createElement('button'); b.type = 'button'; b.textContent = action.label; b.onclick = () => { t.remove(); action.fn() }; t.append(b) }
  $('#toasts').append(t); setTimeout(() => t.remove(), action ? ms * 2 : ms);
}

// ---------- overlays: modal / drawer share focus trap, Escape and scroll lock
const overlays = [];
function openOverlay(el, close) {
  overlays.push({el, close, prev: document.activeElement}); el.classList.remove('hide'); document.body.classList.add('lock');
}
function closeOverlay(el) {
  const i = overlays.findIndex(o => o.el == el); if (i < 0) return;
  const [o] = overlays.splice(i, 1); el.classList.add('hide');
  if (!overlays.length) document.body.classList.remove('lock');
  o.prev?.focus?.();
}
document.addEventListener('keydown', e => {
  const top = overlays[overlays.length - 1];
  if (e.key == 'Escape') { if (top) { e.preventDefault(); top.close() } else if (window.FILES?.sel.size) FILES.clearSel(); return }
  if (e.key == 'Tab' && top) {  // keep focus inside the topmost overlay
    const f = $$('button,a[href],input,select,textarea,[tabindex]:not([tabindex="-1"])', top.el).filter(x => !x.disabled && x.offsetParent);
    if (!f.length) return; const a = f[0], z = f[f.length - 1];
    if (e.shiftKey && document.activeElement == a) { e.preventDefault(); z.focus() } else if (!e.shiftKey && document.activeElement == z) { e.preventDefault(); a.focus() }
  }
});

// modal({title, body: html, ok, danger, wide, submit(form) -> value | throws}) -> Promise<value|null>
let modalDone = null;
function modal({title, body = '', ok = 'OK', danger = false, wide = false, cancel = 'Cancel', submit = () => true, init = null}) {
  modalDone?.(null);
  const m = $('#modal'), f = $('#m-form');
  $('#m-title').textContent = title; $('#m-body').innerHTML = body; $('#m-err').textContent = '';
  $('#m-ok').textContent = ok; $('#m-ok').className = 'p' + (danger ? ' danger' : ''); $('#m-cancel').textContent = cancel;
  f.classList.toggle('wide', wide);
  return new Promise(res => {
    const finish = v => { modalDone = null; f.onsubmit = null; closeOverlay(m); res(v) };
    modalDone = finish;
    f.onsubmit = async e => {
      e.preventDefault(); $('#m-ok').disabled = true; $('#m-err').textContent = '';
      try { const v = await submit(f); if (v !== undefined && v !== false) finish(v) } catch (x) { if (x.message != 'login') $('#m-err').textContent = x.message }
      finally { $('#m-ok').disabled = false }
    };
    $('#m-cancel').onclick = () => finish(null);
    m.onclick = e => { if (e.target == m) finish(null) };
    openOverlay(m, () => finish(null)); init?.(f);
    ($('input:not([type=hidden]),select,textarea', $('#m-body')) || $('#m-ok')).focus();
  });
}
const confirmBox = (title, text, {ok = 'OK', danger = false, typed = ''} = {}) => modal({
  title, ok, danger, body: `<p>${text}</p>` + (typed ? `<label>Type <b>${esc(typed)}</b> to confirm<input name="typed" autocomplete="off"></label>` : ''),
  submit: f => { if (typed && f.typed.value.trim() != typed) throw new Error('Input mismatch'); return true }}).then(Boolean);
const promptBox = (title, label, value = '', {ok = 'OK', list = '', hint = ''} = {}) => modal({
  title, ok, body: `<label>${label}<input name="v" value="${esc(value)}" ${list ? `list="${list}"` : ''} autocomplete="off"></label>${hint ? `<p class="meta">${hint}</p>` : ''}`,
  submit: f => f.v.value.trim() || false});

// ---------- shared state: storage layout (categories) + tag autocomplete
const STORE = {data: null, at: 0};
async function storage(force) {
  if (force || !STORE.data || Date.now() - STORE.at > 15000) { STORE.data = await api('/api/storage'); STORE.at = Date.now() }
  return STORE.data;
}
let tagsAt = 0;
async function refreshTagList(force) {
  if (!force && Date.now() - tagsAt < 30000) return; tagsAt = Date.now();
  try { const ts = await api('/api/tags?limit=3000'); $('#taglist').innerHTML = ts.map(t => `<option value="${esc(t.name)}">`).join('') } catch (e) {}
}
const srcLabel = s => s == 'manual' ? 'Manual' : s == 'import' ? 'Import' : s == 'llm' ? 'AI' : s.startsWith('rule:') ? 'Rule ' + s.slice(5) : s;

// ---------- router: #files?cat=Pictures&tag=a  #agent  #tags  #settings/llm
const VIEWS = {};  // name -> {show(sub, params), hide?()}
let curView = null;
function parseHash() {
  const h = decodeURIComponent(location.hash.slice(1) || 'files'); const [path, qs] = h.split('?');
  const [view, ...sub] = path.split('/'); return {view: VIEWS[view] ? view : 'files', sub: sub.join('/'), params: new URLSearchParams(qs || '')};
}
function go(hash, replace) { const h = '#' + hash; if (location.hash == h) route(); else if (replace) { history.replaceState(null, '', h); route() } else location.hash = h }
function route() {
  if ($('#app').classList.contains('hide')) return;
  const {view, sub, params} = parseHash();
  if (curView && curView != view) VIEWS[curView].hide?.();
  curView = view;
  $$('#nav a').forEach(a => a.dataset.v == view ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  $$('.view').forEach(s => s.classList.toggle('hide', s.id != 'v-' + view));
  VIEWS[view].show(sub, params);
}
window.addEventListener('hashchange', route);

// ---------- login
function showLogin(on) { $('#login').classList.toggle('hide', !on); $('#app').classList.toggle('hide', on); if (on) $('#pw').focus() }
$('#lf').onsubmit = async e => {
  e.preventDefault(); $('#lerr').textContent = '';
  const r = await fetch('/api/login', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({password: $('#pw').value})});
  if (r.ok) { $('#pw').value = ''; showLogin(false); boot() } else $('#lerr').textContent = (await r.json().catch(() => ({}))).error || 'Sign in failed';
};
$('#logout').onclick = async () => { await api('/api/logout', {}).catch(() => {}); showLogin(true) };

// ---------- header job chip: polls /api/status while the page is visible
let jobT = null, lastPending = null;
async function pollJob() {
  clearTimeout(jobT);
  if (document.hidden || $('#app').classList.contains('hide')) return;
  try {
    const s = await api('/api/status'); const c = $('#jobchip'); window.STATUS = s;
    let txt = '';
    if (s.busy == 'index') txt = `<span class="spin"></span>Extracting · ${s.pending} left`;
    else if (s.busy) txt = `<span class="spin"></span>${esc({rebalance: 'Re-sort', suggest: 'Suggest tags', organize: 'Organize'}[s.busy] || s.busy)}`;
    else if (s.pending && s.extract_paused) txt = `⏸ To extract: ${s.pending}`;
    c.innerHTML = txt; c.classList.toggle('hide', !txt);
    if (lastPending != null && s.pending < lastPending && curView == 'files') FILES.softRefresh?.();
    lastPending = s.pending;
    if (curView == 'settings') SETTINGS.onStatus?.(s);
  } catch (e) {}
  jobT = setTimeout(pollJob, curView == 'settings' ? 3000 : 8000);
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) pollJob() });
$('#jobchip').onclick = () => go('settings/index');

// ---------- uploads: always into Inbox; folders keep their relative structure there
const UP = {queue: [], active: 0, done: 0, failed: 0, total: 0, bytes: 0, MAX: 2};
function enqueue(items) {  // items: [{file, dir}]
  items = items.filter(x => !x.file.name.startsWith('.'));  // .DS_Store etc. are refused by the server anyway
  if (!items.length) return toast('No files to upload');
  UP.queue.push(...items); UP.total += items.length; renderUploads(); pump();
}
function pump() {
  while (UP.active < UP.MAX && UP.queue.length) { UP.active++; uploadOne(UP.queue.shift()).finally(() => { UP.active--; renderUploads(); pump() }) }
  if (!UP.active && !UP.queue.length && UP.total) finishUploads();
}
function uploadOne(it) {
  const row = document.createElement('div'); row.className = 'up-it';
  row.innerHTML = `<div class="nm">${esc((it.dir ? it.dir + '/' : '') + it.file.name)}</div><div class="bar"><i></i></div>`;
  $('#up-rows')?.prepend(row);
  return new Promise(res => {
    const p = new URLSearchParams({name: it.file.name}); if (it.dir) p.set('dir', it.dir);
    const x = new XMLHttpRequest(); x.open('POST', '/api/upload?' + p);
    x.setRequestHeader('Content-Type', 'application/octet-stream');
    x.upload.onprogress = e => { if (e.lengthComputable) row.querySelector('i').style.width = (100 * e.loaded / e.total) + '%' };
    x.onload = () => {
      let err = null; if (x.status == 401) { showLogin(true); err = 'Not signed in' } else if (x.status >= 300) { try { err = JSON.parse(x.responseText).error } catch { err = 'HTTP ' + x.status } }
      if (err) { UP.failed++; row.innerHTML = `<div class="nm err">✕ ${esc(it.file.name)}：${esc(err)}</div>` } else { UP.done++; UP.bytes += it.file.size; row.remove() }
      res();
    };
    x.onerror = () => { UP.failed++; row.innerHTML = `<div class="nm err">✕ ${esc(it.file.name)}: network error</div>`; res() };
    x.send(it.file);
  });
}
function renderUploads() {
  const box = $('#uploads');
  if (!UP.total) { box.classList.add('hide'); return }
  if (!$('#up-rows')) box.innerHTML = '<div class="row" style="margin:0"><b class="grow" id="up-sum"></b><button class="s sm" type="button" id="up-x">Hide</button></div><div id="up-rows"></div>';
  $('#up-x').onclick = () => box.classList.add('hide');
  $('#up-sum').textContent = `Upload ${UP.done + UP.failed} / ${UP.total}` + (UP.failed ? ` · ${UP.failed} failed` : '');
  box.classList.remove('hide');
}
function finishUploads() {
  const {done, failed, bytes} = UP; UP.total = UP.done = UP.failed = UP.bytes = 0;
  if (!failed) setTimeout(() => { if (!UP.total) $('#uploads').classList.add('hide') }, 1500);
  STORE.at = 0;
  toast(`Uploaded ${done} file${done == 1 ? '' : 's'} (${hs(bytes)}) to Inbox` + (failed ? `, ${failed} failed` : ''), {err: !!failed && !done, action: {label: 'Organize', fn: () => go('files?cat=Inbox')}});
  if (curView == 'files') FILES.reload();
}
// folder drops: walk FileSystemEntry trees (readEntries returns batches of ~100)
async function walkEntry(entry, dir, out) {
  if (entry.isFile) { out.push({file: await new Promise((ok, no) => entry.file(ok, no)), dir}); return }
  if (!entry.isDirectory || entry.name.startsWith('.')) return;
  const sub = dir ? dir + '/' + entry.name : entry.name, rd = entry.createReader();
  for (;;) { const batch = await new Promise((ok, no) => rd.readEntries(ok, no)); if (!batch.length) break; for (const e of batch) await walkEntry(e, sub, out) }
}
async function dropped(dt) {
  const ents = [...dt.items].map(i => i.webkitGetAsEntry?.()).filter(Boolean);
  if (!ents.length) return enqueue([...dt.files].map(file => ({file, dir: ''})));
  const out = []; for (const e of ents) await walkEntry(e, '', out); enqueue(out);
}
let dragN = 0;
const hasFiles = e => [...(e.dataTransfer?.types || [])].includes('Files');
window.addEventListener('dragenter', e => { if (!hasFiles(e)) return; e.preventDefault(); dragN++; $('#drop').classList.remove('hide') });
window.addEventListener('dragover', e => { if (hasFiles(e)) e.preventDefault() });
window.addEventListener('dragleave', e => { if (!hasFiles(e)) return; if (--dragN <= 0) { dragN = 0; $('#drop').classList.add('hide') } });
window.addEventListener('drop', e => { if (!hasFiles(e)) return; e.preventDefault(); dragN = 0; $('#drop').classList.add('hide'); if (!$('#app').classList.contains('hide')) dropped(e.dataTransfer).catch(fail) });
const upMenu = on => { $('#upmenu').classList.toggle('hide', !on); $('#upbtn').setAttribute('aria-expanded', on) };
$('#upbtn').onclick = e => { e.stopPropagation(); upMenu($('#upmenu').classList.contains('hide')); if (!$('#upmenu').classList.contains('hide')) $('#up-files').focus() };
document.addEventListener('click', e => { if (!e.target.closest('#upmenu')) upMenu(false) });
$('#up-files').onclick = () => { upMenu(false); $('#fpick').click() };
$('#up-dir').onclick = () => { upMenu(false); $('#dpick').click() };
$('#fpick').onchange = e => { enqueue([...e.target.files].map(file => ({file, dir: ''}))); e.target.value = '' };
$('#dpick').onchange = e => {
  const files = [...e.target.files].filter(f => !(f.webkitRelativePath || '').split('/').some(s => s.startsWith('.')));
  enqueue(files.map(file => ({file, dir: (file.webkitRelativePath || file.name).split('/').slice(0, -1).join('/')})));
  e.target.value = '';
};

// ---------- boot
async function boot() { refreshTagList(true); pollJob(); route() }
fetch('/api/me').then(r => r.json()).then(j => { showLogin(!j.authed); if (j.authed) boot() }).catch(() => showLogin(true));
