'use strict';
// ---------- Tags view: tag list (rename/merge/delete/meta), AI suggestions, rules
VIEWS.tags = {show() { loadTagTable(); loadSugg(); loadRules() }};
let TAGS = [];
async function loadTagTable() {
  try { TAGS = await api('/api/tags?limit=5000'); drawTagTable() } catch (e) { fail(e) }
}
function drawTagTable() {
  const q = $('#tl-q').value.trim().toLowerCase(), rows = TAGS.filter(t => !q || t.name.toLowerCase().includes(q));
  rows.sort((a, b) => a.name.localeCompare(b.name, 'zh'));
  $('#tl').innerHTML = rows.length ? `<table><tr><th>Tag</th><th>Files</th><th></th></tr>${rows.slice(0, 800).map(t => {
    const depth = t.name.split('/').length - 1;
    return `<tr><td style="padding-left:${8 + depth * 16}px"><button type="button" class="link" style="font-size:14px" data-tgo="${esc(t.name)}">${esc(depth ? t.name.split('/').pop() : t.name)}</button>${depth ? ` <span class="meta">${esc(t.name)}</span>` : ''}</td>
      <td>${t.count}</td><td class="row" style="margin:0;justify-content:flex-end"><button class="s sm" type="button" data-tmv="${esc(t.name)}">Rename / move</button><button class="s sm" type="button" data-tmeta="${esc(t.name)}">Style</button><button class="s sm danger" type="button" data-tdel="${esc(t.name)}">Delete</button></td></tr>`}).join('')}</table>`
    : `<p class="meta">${TAGS.length ? 'No matching tags' : 'No tags yet. Add them from a file, or create a rule.'}</p>`;
}
$('#tl-q').addEventListener('input', drawTagTable);
$('#tl').addEventListener('click', async e => {
  const g = e.target.closest('[data-tgo]'), mv = e.target.closest('[data-tmv]'), dl = e.target.closest('[data-tdel]'), mt = e.target.closest('[data-tmeta]');
  try {
    if (g) return go('files?tag=' + encodeURIComponent(g.dataset.tgo));
    if (mv) {
      const from = mv.dataset.tmv, to = await promptBox('Rename / move tag', `Rename <b>${esc(from)}</b> to`, from, {ok: 'Rename', list: 'taglist', hint: 'Child tags move with it. If the target exists, the tags merge. Rules are updated too.'});
      if (!to || to == from) return; await api('/api/tags/rename', {from, to}); toast('Renamed'); refreshTagList(true); loadTagTable(); loadRules();
    }
    if (dl) {
      const n = dl.dataset.tdel;
      if (!await confirmBox('Delete tag', `Remove <b>${esc(n)}</b> and its child tags from every file. The files themselves are not affected.`, {ok: 'Delete', danger: true})) return;
      const r = await api('/api/tags/delete', {name: n}); toast(`Deleted from ${r.files} files`); refreshTagList(true); loadTagTable(); loadRules();
    }
    if (mt) {
      const n = mt.dataset.tmeta;
      const ok = await modal({title: 'Tag style: ' + n, ok: 'Save', body: `<div class="grid-form"><label>Icon (one emoji)<input name="icon" maxlength="4"></label><label>Color<input name="color" type="color" value="#FCC4CF"></label></div>
        <label>Description<input name="description"></label><label class="ck" style="margin-top:10px"><input type="checkbox" name="pinned"> Keep even when no files use it</label>`,
        submit: f => api('/api/tags/meta', {name: n, icon: f.icon.value.trim(), color: f.color.value, description: f.description.value.trim(), pinned: f.pinned.checked})});
      if (ok) toast('Saved');
    }
  } catch (x) { fail(x) }
});

// AI suggestions
async function loadSugg() {
  try {
    const r = await api('/api/suggest?limit=30'); $('#scount').textContent = r.total ? `(${r.total} to review)` : '';
    $('#slist').innerHTML = r.files.length ? r.files.map(f => `<div class="fr" style="grid-template-columns:1fr;cursor:default"><div><button type="button" class="link" style="font-size:14px;text-align:left" data-sopen="${f.id}">${esc(f.path.split('/').pop())}</button>
      ${f.current.length ? `<div class="tags">${f.current.map(t => `<span class="tg auto">${esc(t)}</span>`).join('')}</div>` : ''}
      <div class="row">${f.tags.map(t => `<button type="button" class="s sm" data-sacc="${f.id}" data-t="${esc(t.tag)}">＋${esc(t.tag)}${t.exists ? '' : ' <i class="meta">new</i>'}</button>`).join('')}
      <button class="s sm" type="button" data-sall="${f.id}">Accept all</button><button class="s sm" type="button" data-srej="${f.id}">Dismiss</button></div></div></div>`).join('') : '<p class="meta">No suggestions to review</p>';
  } catch (e) { fail(e) }
}
$('#slist').addEventListener('click', async e => {
  const a = e.target.closest('[data-sacc]'), all = e.target.closest('[data-sall]'), rej = e.target.closest('[data-srej]'), o = e.target.closest('[data-sopen]');
  try {
    if (o) return FILES.open(o.dataset.sopen);
    if (a) await api('/api/suggest/resolve', {accept: true, file_id: +a.dataset.sacc, tags: [a.dataset.t]});
    if (all) await api('/api/suggest/resolve', {accept: true, file_id: +all.dataset.sall});
    if (rej) await api('/api/suggest/resolve', {accept: false, file_id: +rej.dataset.srej});
    if (a || all || rej) { loadSugg(); refreshTagList(true) }
  } catch (x) { fail(x) }
});
$('#srun').onclick = async () => {
  const q = $('#sq').value.trim(), limit = +$('#sn').value || 20;
  try {
    const r = await api('/api/suggest/run', q ? {q, filters: {}, limit} : {limit, untagged: true});
    toast(r.files ? `Analyzing ${r.files} files. Press Refresh when it's done.` : 'No files to analyze');
  } catch (e) { fail(e) }
};
$('#sref').onclick = loadSugg;

// rules
let RULES = [], RPH = '';
async function loadRules() {
  try {
    const r = await api('/api/rules'); RULES = r.rules; RPH = r.placeholders;
    $('#rlist').innerHTML = RULES.length ? `<table><tr><th>Rule</th><th>Conditions</th><th>Tags</th><th>Matches</th><th></th></tr>${RULES.map(x => `<tr${x.enabled ? '' : ' style="opacity:.55"'}>
      <td>${esc(x.name)}</td><td><code>${esc(x.query)}</code> <span class="meta">${esc(Object.entries(x.filters).map(([k, v]) => k + '=' + [].concat(v).join(',')).join(' '))}</span></td>
      <td>${esc(x.tags.join(' '))}</td><td>${x.last_count ?? '-'}</td>
      <td class="row" style="margin:0;justify-content:flex-end"><button class="s sm" type="button" data-redit="${x.id}">Edit</button><button class="s sm" type="button" data-rtog="${x.id}">${x.enabled ? 'Disable' : 'Enable'}</button><button class="s sm danger" type="button" data-rdel="${x.id}">Delete</button></td></tr>`).join('')}</table>`
      : '<p class="meta">No rules yet</p>';
  } catch (e) { fail(e) }
}
function ruleFromForm(f) {
  const L = v => v.split('\n').map(x => x.trim()).filter(Boolean), flt = {};
  if (tagList(f.category.value).length) flt.category = tagList(f.category.value);
  if (f.ext.value.trim()) flt.ext = f.ext.value.trim(); if (f.field.value != 'all') flt.field = f.field.value;
  if (tagList(f.tag.value).length) flt.tag = tagList(f.tag.value); if (tagList(f.not_tag.value).length) flt.not_tag = tagList(f.not_tag.value);
  if (f.regex.value.trim()) flt.regex = f.regex.value.trim();
  return {id: +f.id.value || null, name: f.name.value.trim(), query: f.query.value.trim(), filters: flt, tags: L(f.tags.value)};
}
async function editRule(x) {
  x = x || {filters: {}, tags: []}; const fl = x.filters || {};
  const r = await modal({title: x.id ? 'Edit rule' : 'New rule', ok: 'Save and run', wide: true, body: $('#rule-form').innerHTML,
    init: f => {
      f.id.value = x.id || ''; f.name.value = x.name || ''; f.query.value = x.query || ''; f.category.value = [].concat(fl.category || []).join(',');
      f.ext.value = [].concat(fl.ext || []).join(','); f.field.value = fl.field || 'all'; f.tag.value = [].concat(fl.tag || []).join(',');
      f.not_tag.value = [].concat(fl.not_tag || []).join(','); f.regex.value = fl.regex || ''; f.tags.value = (x.tags || []).join('\n');
      $('.rph', f).textContent = RPH;
      $('[data-rprev]', f).onclick = async () => {
        const out = $('.rprev', f); out.innerHTML = '<span class="spin"></span>';
        try { const p = await api('/api/rules/preview', ruleFromForm(f)); out.innerHTML = `<p class="meta">${p.count} files match, for example:</p><table>${p.sample.map(s => `<tr><td>${esc(s.path.split('/').pop())}</td><td>${esc(s.tags.join(' '))}</td></tr>`).join('')}</table>` }
        catch (e) { out.innerHTML = `<p class="err">${esc(e.message)}</p>` }
      };
    },
    submit: f => api('/api/rules/save', {...ruleFromForm(f), enabled: x.enabled ?? true})});
  if (!r) return; const s = r.run?.[0] || {};
  toast(s.error ? 'Rule error: ' + s.error : `Saved: ${s.matched ?? '-'} match, ${s.added ?? 0} added, ${s.removed ?? 0} removed`, {err: !!s.error});
  loadRules(); refreshTagList(true);
}
$('#rnew').onclick = () => editRule(null);
$('#rlist').addEventListener('click', async e => {
  const ed = e.target.closest('[data-redit]'), tg = e.target.closest('[data-rtog]'), dl = e.target.closest('[data-rdel]');
  try {
    if (ed) editRule(RULES.find(x => x.id == ed.dataset.redit));
    if (tg) { const x = RULES.find(r => r.id == tg.dataset.rtog); await api('/api/rules/save', {...x, enabled: !x.enabled}); loadRules() }
    if (dl && await confirmBox('Delete rule', 'Tags this rule applied are removed too.', {ok: 'Delete', danger: true})) { await api('/api/rules/delete', {id: +dl.dataset.rdel}); loadRules(); refreshTagList(true) }
  } catch (x) { fail(x) }
});
