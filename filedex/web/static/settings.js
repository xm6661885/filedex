'use strict';
// ---------- Settings: Storage categories, extraction status, LLM providers, plugins, tokens
const SETTINGS = window.SETTINGS = {sec: 'storage', cfg: null, plugins: [], cats: null};
const CFG_SECS = new Set(['llm', 'plugins']);  // saved through "Save settings"
VIEWS.settings = {
  async show(sub) {
    const sec = SETTINGS.sec = ['storage', 'index', 'llm', 'plugins', 'tokens'].includes(sub) ? sub : 'storage';
    $$('#setnav a').forEach(a => a.getAttribute('href') == '#settings/' + sec ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
    $$('[data-set]').forEach(d => d.classList.toggle('hide', d.dataset.set != sec));
    $('#cfg-bar').classList.toggle('hide', !CFG_SECS.has(sec)); $('#cmsg').textContent = '';
    try {
      if (sec == 'storage') await loadCats();
      if (sec == 'index') { loadIndex(); loadLog() }
      if (CFG_SECS.has(sec)) await loadConfig();
      if (sec == 'tokens') loadTokens();
    } catch (e) { fail(e) }
  },
  hide() { clearTimeout(logT) },
  onStatus(s) { if (SETTINGS.sec == 'index') drawIndex(s) },
};

// ---------- storage categories
async function loadCats() {
  const s = await storage(true);
  $('#st-root').innerHTML = `<code>${esc(s.root)}</code> · ${hs(s.free_bytes)} free of ${hs(s.total_bytes)} · Inbox: ${s.inbox.files} · Trash: ${s.trash.files}`;
  SETTINGS.cats = s.categories.map(c => ({name: c.name, old_name: c.name, ext: [...(c.ext || [])], dirs: !!c.dirs, default: !!c.default, files: c.files, folders: c.folders}));
  drawCats();
}
function drawCats() {
  const cs = SETTINGS.cats;
  $('#cat-list').innerHTML = cs.map((c, i) => `<div class="catrow" data-ci="${i}">
    <div class="row"><span>${CAT_ICON[c.name] || (c.dirs ? '📦' : '🗂')}</span><input class="cn" value="${esc(c.name)}" data-cname="${i}" aria-label="Name">
     <select data-ckind="${i}" aria-label="Type"><option value="ext" ${!c.dirs && !c.default ? 'selected' : ''}>Flat (by extension)</option><option value="default" ${c.default ? 'selected' : ''}>Default (all others)</option><option value="dirs" ${c.dirs ? 'selected' : ''}>Whole folders</option></select>
     <span class="meta grow">${c.old_name ? (c.dirs ? `${c.folders ?? 0} folders` : `${c.files ?? 0} files`) : 'New category'}${c.old_name && c.old_name != c.name ? ` · was ${esc(c.old_name)}` : ''}</span>
     <button class="s sm icon" type="button" data-cup="${i}" ${i ? '' : 'disabled'} aria-label="up">↑</button><button class="s sm icon" type="button" data-cdown="${i}" ${i < cs.length - 1 ? '' : 'disabled'} aria-label="down">↓</button>
     <button class="s sm danger" type="button" data-cdel="${i}" aria-label="Delete ${esc(c.name)}">Delete</button></div>
    ${c.dirs || c.default ? `<p class="meta" style="margin:6px 0 0">${c.dirs ? 'Folders from Inbox can go in whole; their layout is preserved.' : 'Extensions not claimed by other categories land here.'}</p>` :
      `<div class="exts">${c.ext.map(x => `<button type="button" class="ext" data-cx="${i}" data-x="${esc(x)}" title="Remove ${esc(x)}">${esc(x)}</button>`).join('')}<input data-cadd="${i}" placeholder="+ ext, ↵" aria-label="Add extension to ${esc(c.name)}"></div>`}
  </div>`).join('');
}
const catEl = $('#cat-list');
catEl.addEventListener('click', e => {
  const t = e.target, cs = SETTINGS.cats;
  const i = +(t.closest('[data-ci]')?.dataset.ci ?? -1); if (i < 0) return;
  if (t.closest('[data-cx]')) { cs[i].ext = cs[i].ext.filter(x => x != t.closest('[data-cx]').dataset.x); drawCats() }
  else if (t.closest('[data-cup]')) { [cs[i - 1], cs[i]] = [cs[i], cs[i - 1]]; drawCats() }
  else if (t.closest('[data-cdown]')) { [cs[i + 1], cs[i]] = [cs[i], cs[i + 1]]; drawCats() }
  else if (t.closest('[data-cdel]')) {
    if (cs[i].files || cs[i].folders) return toast(`${cs[i].name} has files. Move them out or change the extension list first.`, {err: true});
    cs.splice(i, 1); drawCats();
  }
});
catEl.addEventListener('change', e => {
  const cs = SETTINGS.cats, n = e.target.dataset.cname, k = e.target.dataset.ckind;
  if (n != null) cs[+n].name = e.target.value.trim();
  if (k != null) { const c = cs[+k], v = e.target.value; c.dirs = v == 'dirs'; c.default = v == 'default'; if (c.default) cs.forEach((o, j) => { if (j != +k) o.default = false }); if (c.dirs || c.default) c.ext = []; drawCats() }
});
catEl.addEventListener('keydown', e => {
  const a = e.target.dataset.cadd; if (a == null || e.key != 'Enter') return; e.preventDefault();
  const c = SETTINGS.cats[+a], add = e.target.value.split(/[\s,，]+/).map(x => x.trim().toLowerCase()).filter(Boolean).map(x => x[0] == '.' ? x : '.' + x);
  for (const x of add) {
    const owner = SETTINGS.cats.find(o => o != c && o.ext.includes(x));
    if (owner) { owner.ext = owner.ext.filter(y => y != x); toast(`${x} moved from ${owner.name} to ${c.name}`) }
    if (!c.ext.includes(x)) c.ext.push(x);
  }
  drawCats(); $(`[data-cadd="${a}"]`)?.focus();
});
$('#cat-add').onclick = () => { SETTINGS.cats.splice(SETTINGS.cats.findIndex(c => c.default) >>> 0, 0, {name: 'New category', ext: [], dirs: false, default: false}); drawCats(); $$('#cat-list .cn').find(x => x.value == 'New category')?.select() };
$('#cat-reset').onclick = () => loadCats().catch(fail);
$('#cat-save').onclick = async () => {
  const b = $('#cat-save'); b.disabled = true; $('#cat-msg').textContent = '';
  try {
    const cats = SETTINGS.cats.map(c => ({name: c.name, ...(c.old_name && c.old_name != c.name ? {old_name: c.old_name} : {}), ...(c.dirs ? {dirs: true} : c.default ? {default: true} : {ext: c.ext})}));
    const r = await api('/api/storage/categories', {categories: cats});
    STORE.at = 0; await loadCats();
    $('#cat-msg').textContent = 'Saved';
    if (r.misplaced) toast(`${r.misplaced} files have extensions that now belong to a different category`, {action: {label: 'Preview', fn: rebalancePreview}});
  } catch (e) { $('#cat-msg').innerHTML = `<span class="err">${esc(e.message)}</span>` } finally { b.disabled = false }
};
async function rebalancePreview() {
  const r = await api('/api/storage/rebalance').catch(fail); if (!r) return;
  if (!r.count) return toast('All files are in the right categories');
  const ok = await modal({title: `Re-sort ${r.count} files`, ok: 'Start', wide: true,
    body: `<p class="meta">Move files to their matching category by the current extension rules. File IDs and tags stay the same.</p><div class="tbl" style="max-height:50vh"><table><tr><th>File</th><th>To</th></tr>${r.ops.slice(0, 300).map(o => `<tr><td>${esc(o.src.split('/').pop())}</td><td>${esc(o.category)}</td></tr>`).join('')}</table></div>${r.count > 300 ? `<p class="meta">Showing the first 300</p>` : ''}`,
    submit: () => api('/api/storage/rebalance', {})});
  if (ok) toast('Re-sort started. Check Console under Extraction.');
}
$('#rb-prev').onclick = rebalancePreview;
$('#sync').onclick = async () => { try { await api('/api/sync', {}); toast('Sync started. Check Console under Extraction.'); pollJob() } catch (e) { fail(e) } };
$('#chk').onclick = async () => {
  $('#chk-out').innerHTML = '<span class="spin"></span>';
  try {
    const r = await api('/api/storage/check'), ps = r.problems;
    const kind = {stray_root_file: 'Stray file at root', nested_dir: 'Subfolder in flat', wrong_category: 'Wrong category', unknown_top_dir: 'Unknown folder'};
    $('#chk-out').innerHTML = ps.length ? `<table><tr><th></th><th>Path</th><th>Issue</th></tr>${ps.map((p, i) => `<tr><td><input type="checkbox" class="rck" data-pi="${i}" checked aria-label="Select"></td><td>${esc(p.path)}</td><td>${esc(kind[p.kind] || p.kind)}${p.hint ? `<div class="meta">${esc(p.hint)}</div>` : ''}</td></tr>`).join('')}</table>
      <div class="row"><button class="s" type="button" id="fix">Move selected to Inbox</button></div>` : '<p class="meta">Layout is clean</p>';
    $('#fix')?.addEventListener('click', async () => {
      const paths = $$('[data-pi]:checked').map(x => ps[+x.dataset.pi].path); if (!paths.length) return;
      try { await api('/api/storage/fix', {paths}); toast(`Moved ${paths.length} to Inbox`); STORE.at = 0; $('#chk').click() } catch (e) { fail(e) }
    });
  } catch (e) { $('#chk-out').innerHTML = `<p class="err">${esc(e.message)}</p>` }
};

// ---------- Extraction
async function loadIndex() {
  drawIndex(window.STATUS || await api('/api/status'));
  try {
    const er = await api('/api/errors');
    $('#errs').innerHTML = er.length ? `<table>${er.map(r => `<tr><td><button type="button" class="link" data-fopen="${r.id}">${esc(r.path.split('/').pop())}</button></td><td>${esc(r.plugin)}</td><td class="err">${esc(r.error)}</td></tr>`).join('')}</table>` : '<p class="meta">No errors</p>';
    const sk = await api('/api/skipped');
    $('#skip-exts').innerHTML = sk.extensions.length ? `<div class="chips">${sk.extensions.map(r => `<span class="chip"><i>${esc(r.ext || '(no ext)')}</i>${r.count}</span>`).join('')}</div>` : '<p class="meta">None</p>';
  } catch (e) { fail(e) }
}
$('#errs').addEventListener('click', e => { const b = e.target.closest('[data-fopen]'); if (b) FILES.open(b.dataset.fopen) });
function drawIndex(s) {
  const by = s.by_status || {};
  const stat = (n, l) => `<div class="stat"><b>${n ?? 0}</b><span class="meta">${l}</span></div>`;
  $('#ix-stats').innerHTML = stat(s.files, 'Files') + stat(s.pending, 'To extract') + stat(by.done, 'Extracted') + stat(by.error, 'Failed') + stat(by.skip, 'Skipped') + stat(s.manual || by.manual, 'Edited') + stat(hs(s.total_size), 'Size') + stat(hs(s.db_bytes), 'Index');
  $('#ix-state').innerHTML = s.busy == 'index' ? '<span class="spin"></span> Extracting' : s.busy ? `<span class="spin"></span> ${esc(s.busy)}` : s.extract_paused ? '⏸ Paused' : s.pending ? 'Waiting' : 'Idle';
  $('#ix-go').disabled = s.busy == 'index' || (!s.pending && !s.extract_paused);
  $('#ix-stop').disabled = !s.busy;
  if (s.last_error) $('#ix-state').innerHTML += ` · <span class="err">${esc(s.last_error)}</span>`;
}
const ixDo = (p, b, msg) => api(p, b).then(() => { toast(msg); setTimeout(pollJob, 800) }).catch(fail);
$('#ix-go').onclick = () => ixDo('/api/extract', {}, 'Extracting');
$('#ix-stop').onclick = () => ixDo('/api/stop', {}, 'Paused');
$('#ix-retry').onclick = async () => { await api('/api/reextract', {scope: 'errors'}).then(() => ixDo('/api/extract', {}, 'Retrying failed')).catch(fail) };
$('#ix-re').onclick = async () => {
  if (!await confirmBox('Re-extract everything', 'All files (except edited ones) will have their content re-extracted. Tags, files, and categories are untouched, but model calls for images and code will run again and take a long time.', {ok: 'Re-extract', danger: true, typed: 're-extract'})) return;
  await api('/api/reextract', {scope: 'all'}).then(() => ixDo('/api/extract', {}, 'Re-queued')).catch(fail);
};
let lgS = 0, logT = null;
async function loadLog() {
  clearTimeout(logT);
  try {
    const r = await api('/api/log?since=' + lgS), c = $('#con');
    if (r.seq < lgS) { lgS = 0; c.textContent = '' }
    const lines = r.lines.filter(l => l[0] > lgS);
    if (lines.length) {
      const atB = c.scrollHeight - c.scrollTop - c.clientHeight < 20;
      c.append(lines.map(([, t, m]) => new Date(t * 1000).toLocaleTimeString() + '  ' + m).join('\n') + '\n'); lgS = r.seq;
      while (c.childNodes.length > 400) c.firstChild.remove(); if (atB) c.scrollTop = c.scrollHeight;
    }
  } catch (e) {}
  if (curView == 'settings' && SETTINGS.sec == 'index' && !document.hidden) logT = setTimeout(loadLog, 2000);
}

// ---------- whole-config sections (LLM / plugins)
async function loadConfig() {
  const [ps, c] = await Promise.all([api('/api/plugins'), api('/api/config')]); SETTINGS.plugins = ps; SETTINGS.cfg = c;
  $('#raw').value = JSON.stringify(c, null, 2); $('#exclude').value = (c.exclude || []).join('\n'); $('#conc').value = c.concurrency;
  $('#agent-reasoning').value = c.agent?.reasoning_effort || ''; $('#agent-tokens').value = c.agent?.max_output_tokens || 3000;
  $('#agent-temperature').value = c.agent?.temperature ?? ''; $('#agent-extra').value = JSON.stringify(c.agent?.extra_body || {}, null, 2);
  renderProviders(c); renderPlugins();
}
const PROV_FIELDS = [['base_url', 'Base URL (include /v1)', 'https://api.example.com/v1'], ['api_key', 'API Key', ''], ['model', 'Default model', ''],
  ['token_limit_param', 'Param name for max tokens', 'max_tokens'], ['timeout', 'Timeout (seconds)', 120], ['retries', 'Retries', 3]];
const provCard = (name, p) => `<div class="card prov" data-prov="${esc(name)}"><div class="row" style="margin:0"><input class="pname" value="${esc(name)}" aria-label="Provider name" style="font-weight:600;width:11em">
  <span class="grow"></span><span class="meta pmsg"></span><button class="s sm ptest" type="button">Test</button><button class="s sm danger pdel" type="button">Delete</button></div>
  <div class="pg2">${PROV_FIELDS.map(([k, l, ph]) => `<label>${l}<input data-pk="${k}" ${k == 'api_key' ? 'type="password" autocomplete="off"' : ''} ${typeof ph == 'number' ? 'type="number"' : ''} value="${esc(p[k] ?? '')}" placeholder="${esc(ph)}"></label>`).join('')}
  <label>Extra request body (JSON)<input data-pk="extra_body" value="${esc(JSON.stringify(p.extra_body || {}))}"></label></div></div>`;
function renderProviders(c) { $('#provs').innerHTML = Object.entries(c.llm?.providers || {}).map(([n, p]) => provCard(n, p)).join(''); provSelects(c) }
const provNames = () => $$('#provs .pname').map(x => x.value.trim()).filter(Boolean);
function provSelects(c) {
  const names = provNames(), def = c.llm?.default;
  $('#pdef').innerHTML = names.map(n => `<option ${n == def ? 'selected' : ''}>${esc(n)}</option>`).join('');
  const users = [['agent', 'Agent', c.agent], ['suggest', 'Tag suggestions', c.suggest], ...SETTINGS.plugins.filter(p => p.llm).map(p => ['plugin:' + p.name, 'Plugin ' + p.name, c.plugins?.[p.name]])];
  $('#pusers').innerHTML = users.map(([k, l, u]) => `<label class="er"><span>${esc(l)}</span><select data-user="${esc(k)}" aria-label="${esc(l)} uses"><option value="">(default)</option>${names.map(n => `<option ${u?.provider == n ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select>
    <input data-umodel="${esc(k)}" placeholder="Model (optional)" value="${esc(u?.model || '')}" style="width:9em" aria-label="${esc(l)} model"></label>`).join('');
}
function collectProviders(c) {
  const ps = {};
  $$('#provs .prov').forEach(el => {
    const n = $('.pname', el).value.trim(); if (!n) return; const p = {};
    $$('[data-pk]', el).forEach(x => { const k = x.dataset.pk; p[k] = k == 'extra_body' ? JSON.parse(x.value || '{}') : x.type == 'number' ? +x.value : x.value.trim() });
    if (el.dataset.prov && el.dataset.prov != n) p._from = el.dataset.prov;  // renamed: server keeps the stored key
    ps[n] = p;
  });
  c.llm = {default: $('#pdef').value || Object.keys(ps)[0] || 'default', providers: ps};
  $$('[data-user]').forEach(x => { const k = x.dataset.user, m = $(`[data-umodel="${k}"]`).value.trim(); const t = k.startsWith('plugin:') ? (c.plugins[k.slice(7)] ??= {}) : (c[k] ??= {}); t.provider = x.value; t.model = m });
}
$('#padd').onclick = () => { let n = 'provider', i = 2; while (provNames().includes(n)) n = 'provider' + i++; $('#provs').insertAdjacentHTML('beforeend', provCard(n, {token_limit_param: 'max_tokens', timeout: 120, retries: 3})); provSelects({...SETTINGS.cfg, llm: {default: $('#pdef').value}}) };
$('#provs').addEventListener('click', async e => {
  const el = e.target.closest('.prov'); if (!el) return;
  if (e.target.closest('.pdel') && await confirmBox('Delete provider', 'Consumers will switch to the default.', {ok: 'Delete', danger: true})) { el.remove(); provSelects({...SETTINGS.cfg, llm: {default: $('#pdef').value}}) }
  if (e.target.closest('.ptest')) {
    const m = $('.pmsg', el); m.innerHTML = '<span class="spin"></span> Saving and testing…';
    try { await saveConfig(); const r = await api('/api/llm/test', {provider: $('.pname', el).value.trim()}); m.textContent = r.ok ? `Available · ${r.model} · ${r.seconds}s` : 'Failed: ' + r.error }
    catch (x) { m.textContent = x.message }
  }
});
$('#provs').addEventListener('change', e => { if (e.target.classList.contains('pname')) provSelects({...SETTINGS.cfg, llm: {default: $('#pdef').value}}) });

// plugins + ext routing
function optInput(pn, k, d, v, sec) {
  const id = `o-${pn}-${k}`, a = `data-p="${esc(pn)}" data-k="${esc(k)}" id="${esc(id)}"`;
  if (typeof d == 'boolean') return `<label class="ck" style="margin-top:10px"><input type="checkbox" ${a} data-t="b" ${v ? 'checked' : ''}> ${esc(k)}</label>`;
  const l = `<label for="${esc(id)}">${esc(k)}</label>`;
  if (typeof d == 'number') return l + `<input type="number" step="any" ${a} data-t="n" value="${esc(v)}">`;
  if (d && typeof d == 'object') return l + `<textarea rows="3" ${a} data-t="j">${esc(JSON.stringify(v))}</textarea>`;
  if (String(d).length > 60 || String(v).length > 60) return l + `<textarea rows="3" ${a} data-t="s">${esc(v)}</textarea>`;
  return l + `<input style="width:100%" ${a} data-t="s" value="${esc(v)}" ${sec ? 'type="password" autocomplete="off"' : ''}>`;
}
const autoFor = e => { let b = null; SETTINGS.plugins.forEach(p => { if (p.enabled && p.extensions.includes(e) && (!b || p.priority >= b.priority)) b = p }); return b?.name || '__off' };
function renderPlugins() {
  const PC = SETTINGS.cfg;
  $('#pl').innerHTML = SETTINGS.plugins.map(p => {
    const c = PC.plugins?.[p.name] || {}, en = c.enabled !== false;
    return `<div class="card"><div class="row" style="margin:0"><b class="grow">${esc(p.name)}</b><label class="ck"><input type="checkbox" data-en="${esc(p.name)}" ${en ? 'checked' : ''}> Enabled</label></div>
      <p class="meta">${esc(p.description)}</p>${p.check ? `<p class="err">Unavailable: ${esc(p.check)}</p>` : ''}<p class="meta">Extensions: ${esc(p.extensions.join(' ')) || '-'}</p>
      ${Object.keys(p.defaults).length ? '<details><summary>Options</summary>' + Object.entries(p.defaults).map(([k, d]) => optInput(p.name, k, d, k in c ? c[k] : d, (p.secrets || []).includes(k))).join('') + '</details>' : ''}</div>`;
  }).join('');
  renderExt();
}
function renderExt() {
  const em = SETTINGS.cfg.ext_map || {}, all = [...new Set([...SETTINGS.plugins.flatMap(p => p.extensions), ...Object.keys(em)])].sort();
  $('#em').innerHTML = '<div class="eg">' + all.map(e => {
    const v = e in em ? (em[e] === '' ? '__off' : em[e]) : autoFor(e);
    return `<label class="er"><span>${esc(e)}</span><select data-e="${esc(e)}" aria-label="${esc(e)} plugin">${SETTINGS.plugins.map(p => `<option ${v == p.name ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}<option value="__off" ${v == '__off' ? 'selected' : ''}>Don't extract</option></select></label>`;
  }).join('') + '</div>';
}
$('#addext').onclick = () => { let e = $('#newext').value.trim().toLowerCase(); if (!e) return; if (e[0] != '.') e = '.' + e; const em = SETTINGS.cfg.ext_map = {...SETTINGS.cfg.ext_map}; if (!(e in em)) em[e] = ''; renderExt(); $('#newext').value = '' };
async function saveConfig() {
  const c = JSON.parse($('#raw').value), L = s => s.split('\n').map(x => x.trim()).filter(Boolean);
  c.storage = SETTINGS.cfg.storage;  // categories are edited (and validated) on their own page
  c.exclude = L($('#exclude').value); c.concurrency = Math.max(1, +$('#conc').value || 1); c.plugins = c.plugins || {};
  const extra = JSON.parse($('#agent-extra').value || '{}'); if (!extra || Array.isArray(extra) || typeof extra != 'object') throw new Error('Extra request body must be a JSON object');
  c.agent = {...(c.agent || {}), reasoning_effort: $('#agent-reasoning').value, max_output_tokens: +$('#agent-tokens').value || 3000,
    temperature: $('#agent-temperature').value === '' ? null : +$('#agent-temperature').value, extra_body: extra};
  collectProviders(c);
  $$('[data-en]').forEach(x => { (c.plugins[x.dataset.en] ??= {}).enabled = x.checked });
  $$('#pl [data-k]').forEach(x => { const o = (c.plugins[x.dataset.p] ??= {}), t = x.dataset.t; o[x.dataset.k] = t == 'b' ? x.checked : t == 'n' ? +x.value : t == 'j' ? JSON.parse(x.value) : x.value });
  const em = {}; $$('#em select').forEach(x => { if (x.value != autoFor(x.dataset.e)) em[x.dataset.e] = x.value == '__off' ? '' : x.value }); c.ext_map = em;
  await api('/api/config', c); await loadConfig();
}
$('#save').onclick = async () => {
  const b = $('#save'); b.disabled = true;
  try { await saveConfig(); $('#cmsg').textContent = 'Saved. Files whose plugin routing changed will be re-extracted.' } catch (e) { $('#cmsg').innerHTML = `<span class="err">${esc(e.message)}</span>` } finally { b.disabled = false }
};

// ---------- API tokens
async function loadTokens() {
  try {
    const ts = await api('/api/tokens');
    $('#toks').innerHTML = ts.length ? `<table><tr><th>Name</th><th>ID</th><th>Created</th><th>Last used</th><th></th></tr>${ts.map(t => `<tr><td>${esc(t.name)}</td><td><code>${esc(t.id)}</code></td><td>${dt(t.created)}</td><td>${dt(t.last_used)}</td><td><button class="s sm danger" type="button" data-revoke="${esc(t.id)}">Revoke</button></td></tr>`).join('')}</table>` : '<p class="meta">No tokens yet</p>';
  } catch (e) { $('#toks').innerHTML = `<p class="err">${esc(e.message)}</p>` }
}
$('#tokadd').onclick = async () => {
  try { const r = await api('/api/tokens/create', {name: $('#tokname').value.trim() || 'token'}); $('#toknew').classList.remove('hide'); $('#toknew').textContent = `${r.token}\n(shown only once — save it now)`; $('#tokname').value = ''; loadTokens() } catch (e) { fail(e) }
};
$('#toks').addEventListener('click', async e => {
  const b = e.target.closest('[data-revoke]');
  if (b && await confirmBox('Revoke token', 'Clients using this token will no longer be able to access the API.', {ok: 'Revoke', danger: true})) api('/api/tokens/revoke', {id: b.dataset.revoke}).then(loadTokens).catch(fail);
});
