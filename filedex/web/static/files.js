'use strict';
// ---------- Files view: sidebar (categories + tag tree), search/filter, grid/list, selection, Inbox, trash
const IMG = new Set(['.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp', '.tif', '.tiff', '.heic', '.heif', '.avif']);
const VID = new Set(['.mp4', '.mov', '.m4v', '.mkv', '.avi', '.flv', '.webm', '.wmv', '.ts', '.mts', '.3gp']);
const AUD = new Set(['.mp3', '.m4a', '.flac', '.wav', '.aac', '.ogg', '.oga', '.opus']);
const CAT_ICON = {Pictures: '🖼', Videos: '🎬', Music: '🎵', Documents: '📄', Software: '💿', Archives: '🗜', Projects: '📦', Others: '📎', Inbox: '📥'};
const ADV = ['ext', 'after', 'before', 'min_size', 'max_size', 'not_tag', 'field'];
const ADV_IN = {ext: 'f-ext', after: 'f-after', before: 'f-before', min_size: 'f-min', max_size: 'f-max', not_tag: 'f-ntag', field: 'f-field'};
const LIM = 60, TRASH = '.trash';
const ext = r => (r.ext || '').toLowerCase();
const isThumb = r => !r.is_dir && (IMG.has(ext(r)) || VID.has(ext(r)));
const kindIcon = r => r.is_dir ? '📁' : AUD.has(ext(r)) ? '🎵' : ext(r) == '.pdf' ? '📕' : CAT_ICON[r.category] || '📄';
const tagName = t => t.tag || t;

const FILES = window.FILES = {
  st: {cat: '', tags: [], q: '', sort: 'mtime', dir: '', untagged: false},
  grid: localStorage.getItem('fdx_grid') != '0',
  sel: new Map(), rows: [], total: 0, off: 0, mode: 'search', ac: null, last: -1,
};

function hashOf(s) {
  const p = new URLSearchParams();
  if (s.cat) p.set('cat', s.cat); for (const t of s.tags || []) p.append('tag', t);
  if (s.q) p.set('q', s.q); if (s.sort && s.sort != 'mtime') p.set('sort', s.sort);
  if (s.dir) p.set('dir', s.dir); if (s.untagged) p.set('untagged', '1');
  for (const k of ADV) if (s[k]) p.set(k, s[k]);
  const q = p.toString(); return 'files' + (q ? '?' + q : '');
}
FILES.set = (patch, replace) => go(hashOf({...FILES.st, ...patch}), replace);
const catInfo = name => STORE.data?.categories.find(c => c.name == name);

VIEWS.files = {
  async show(sub, p) {
    const st = FILES.st = {cat: p.get('cat') || '', tags: p.getAll('tag'), q: p.get('q') || '', sort: p.get('sort') || 'mtime',
      dir: p.get('dir') || '', untagged: p.get('untagged') == '1'};
    for (const k of ADV) st[k] = p.get(k) || '';
    if (document.activeElement != $('#q')) $('#q').value = st.q;
    $('#sort').value = st.sort; for (const k of ADV) $('#' + ADV_IN[k]).value = st[k] || (k == 'field' ? 'all' : '');
    $('#f-untag').checked = st.untagged;
    $('#mode').textContent = FILES.grid ? '☰' : '▦'; $('#mode').title = FILES.grid ? 'List view' : 'Grid view';
    sideClose(); await renderSide().catch(fail); FILES.reload();
  },
};

// ---------- sidebar
async function renderSide() {
  const s = await storage(); const st = FILES.st;
  const it = (cat, icon, name, count, extra = '') => `<button type="button" class="nav-it" role="listitem" data-cat="${esc(cat)}" aria-current="${st.cat == cat && !st.tags.length && !st.untagged}">
    <span class="ic">${icon}</span><span class="nm">${esc(name)}</span>${extra || `<span class="ct">${count ?? ''}</span>`}</button>`;
  const total = s.categories.reduce((a, c) => a + c.files, 0) + s.inbox.files;
  $('#cats').innerHTML = it('', '🗄', 'All files', total) +
    it('Inbox', '📥', 'Inbox', null, s.inbox.files ? `<span class="badge">${s.inbox.files}</span>` : '<span class="ct">0</span>') +
    s.categories.map(c => it(c.name, CAT_ICON[c.name] || (c.dirs ? '📦' : '🗂'), c.name, c.dirs ? c.folders + ' items' : c.files)).join('') +
    it(TRASH, '🗑', 'Trash', s.trash.files || '');
  $('#disk').textContent = s.free_bytes != null ? `${hs(s.free_bytes)} free of ${hs(s.total_bytes)}` : '';
  renderTree();
}
let treeCache = {at: 0, kids: {}};
async function treeKids(parent) {
  if (Date.now() - treeCache.at > 60000) treeCache = {at: Date.now(), kids: {}};
  return treeCache.kids[parent] ??= (await api('/api/tags/tree?' + new URLSearchParams(parent ? {parent} : {}))).children.filter(c => c.count);
}
const OPEN = new Set(JSON.parse(localStorage.getItem('fdx_open') || '[]'));
async function renderTree() {
  const box = $('#stree');
  const node = async c => {
    const open = OPEN.has(c.name), cur = FILES.st.tags.length == 1 && FILES.st.tags[0] == c.name && !FILES.st.cat;
    let h = `<div class="tw">${c.has_children ? `<button type="button" class="tog" data-tog="${esc(c.name)}" aria-expanded="${open}" aria-label="${open ? 'Collapse' : 'Expand'} ${esc(c.label)}">${open ? '▾' : '▸'}</button>` : '<span style="width:22px;flex:none"></span>'}
      <button type="button" class="nav-it" data-tag="${esc(c.name)}" aria-current="${cur}"><span class="nm">${esc(c.icon ? c.icon + ' ' : '')}${esc(c.label)}</span><span class="ct">${c.count}</span></button></div>`;
    if (c.has_children && open) h += `<div class="kids">${(await Promise.all((await treeKids(c.name)).map(node))).join('')}</div>`;
    return h;
  };
  try {
    const top = await treeKids('');
    box.innerHTML = top.length ? (await Promise.all(top.map(node))).join('') : '<p class="meta" style="padding:0 10px">No tags yet</p>';
  } catch (e) { box.innerHTML = `<p class="err" style="padding:0 10px">${esc(e.message)}</p>` }
}
$('#side').addEventListener('click', e => {
  const t = e.target.closest('[data-tog]');
  if (t) { const n = t.dataset.tog; OPEN.has(n) ? OPEN.delete(n) : OPEN.add(n); localStorage.setItem('fdx_open', JSON.stringify([...OPEN])); renderTree(); return }
  const c = e.target.closest('[data-cat]');
  if (c) return go(hashOf({cat: c.dataset.cat, tags: [], q: '', sort: FILES.st.sort}));
  const g = e.target.closest('[data-tag]');
  if (g) return go(hashOf({tags: [g.dataset.tag], sort: FILES.st.sort}));
});
$('#side-tags-all').onclick = () => go('tags');
function sideClose() { $('#side').classList.remove('open'); $('.side-scrim')?.remove() }
$('#side-open').onclick = () => {
  $('#side').classList.add('open'); const s = document.createElement('div'); s.className = 'side-scrim'; s.onclick = sideClose; document.body.append(s);
  $('#side .nav-it')?.focus();
};
FILES.softRefresh = () => { STORE.at = 0; renderSide().catch(() => {}) };

// ---------- toolbar
let qT;
$('#q').addEventListener('input', () => { clearTimeout(qT); qT = setTimeout(() => FILES.set({q: $('#q').value.trim()}, true), 350) });
$('#sf').onsubmit = e => { e.preventDefault(); clearTimeout(qT); FILES.set({q: $('#q').value.trim(), sort: $('#q').value.trim() && FILES.st.sort == 'mtime' ? 'rank' : FILES.st.sort}) };
$('#sort').onchange = () => FILES.set({sort: $('#sort').value}, true);
$('#mode').onclick = () => { FILES.grid = !FILES.grid; localStorage.setItem('fdx_grid', FILES.grid ? '1' : '0'); route() };
$('#adv-btn').onclick = () => { const a = $('#adv'), on = a.classList.toggle('hide'); $('#adv-btn').setAttribute('aria-expanded', !on) };
$('#adv').addEventListener('change', () => {
  const patch = {untagged: $('#f-untag').checked}; for (const k of ADV) patch[k] = $('#' + ADV_IN[k]).value.trim().replace(/^all$/, '');
  FILES.set(patch, true);
});
$('#adv-clear').onclick = () => FILES.set(Object.fromEntries([...ADV.map(k => [k, '']), ['untagged', false]]), true);

function filterParams(st = FILES.st) {
  const p = new URLSearchParams();
  if (st.cat && st.cat != TRASH) p.append('category', st.cat);
  for (const t of st.tags) p.append('tag', t);
  for (const t of tagList(st.not_tag)) p.append('not_tag', t);
  for (const k of ['ext', 'after', 'before', 'min_size', 'max_size']) if (st[k]) p.set(k, st[k]);
  if (st.field && st.field != 'all') p.set(st.field == 'fast' ? 'fast' : 'field', st.field == 'fast' ? '1' : st.field);
  if (st.untagged) p.set('tagged', '0');
  return p;
}
const filterObj = () => { const f = {}; for (const [k, v] of filterParams()) (['tag', 'not_tag', 'category'].includes(k) ? (f[k] ??= []).push(v) : f[k] = v); return f };

// active filter chips (removable)
function renderChips() {
  const st = FILES.st, ch = [];
  if (st.cat && st.tags.length) ch.push(['cat', `Category: ${st.cat}`]);
  st.tags.forEach((t, i) => ch.push(['tag:' + i, '🏷 ' + t]));
  if (st.untagged) ch.push(['untagged', 'Untagged']);
  for (const k of ADV) if (st[k] && !(k == 'field' && st[k] == 'all')) ch.push([k, {ext: 'Ext', after: 'After', before: 'Before', min_size: '≥', max_size: '≤', not_tag: 'Not', field: 'In'}[k] + ' ' + st[k]]);
  $('#chips').innerHTML = ch.map(([k, l]) => `<span class="fchip">${esc(l)}<button type="button" data-unf="${esc(k)}" aria-label="Remove filter ${esc(l)}">×</button></span>`).join('');
}
$('#chips').addEventListener('click', e => {
  const b = e.target.closest('[data-unf]'); if (!b) return; const k = b.dataset.unf, st = FILES.st;
  if (k == 'cat') FILES.set({cat: ''}); else if (k.startsWith('tag:')) FILES.set({tags: st.tags.filter((_, i) => i != +k.slice(4))});
  else FILES.set({[k]: k == 'untagged' ? false : ''});
});

// ---------- loading
FILES.reload = () => { FILES.off = 0; FILES.rows = []; FILES.clearSel(true); load() };
async function load(more) {
  const st = FILES.st; FILES.ac?.abort(); const ac = FILES.ac = new AbortController();
  renderChips();
  if (!more) $('#flist').innerHTML = '<div class="empty"><span class="spin"></span></div>';
  try {
    if (st.cat == 'Inbox' && !st.tags.length && !st.q && !st.untagged) await loadInbox(ac);
    else if (st.cat == TRASH) await loadTrash(ac);
    else if (catInfo(st.cat)?.dirs && !st.q && !st.tags.length) await loadDir(ac);
    else await loadSearch(ac, more);
  } catch (e) { if (e.name != 'AbortError' && e.message != 'login') $('#flist').innerHTML = `<div class="empty err">${esc(e.message)}</div>` }
}
FILES.loadMore = () => { FILES.off += LIM; load(true) };

async function loadSearch(ac, more) {
  const st = FILES.st; FILES.mode = 'search';
  const p = filterParams(); if (st.q) p.set('q', st.q);
  p.set('sort', st.sort == 'rank' && !st.q ? 'mtime' : st.sort); p.set('limit', LIM); p.set('offset', FILES.off); p.set('count', 100000);
  const [res] = await Promise.all([api('/api/search?' + p, null, {signal: ac.signal}), more ? null : loadSubtags(ac)]);
  if (ac != FILES.ac) return;
  FILES.rows = more ? FILES.rows.concat(res.rows) : res.rows; FILES.total = res.total ?? res.rows.length;
  const title = st.tags.length ? st.tags[st.tags.length - 1] : st.cat ? st.cat : st.untagged ? 'Untagged' : st.q ? 'Search results' : 'All files';
  $('#fhead').innerHTML = `<h1 class="grow">${esc(title)} <span class="meta">${FILES.total}</span></h1>` +
    (FILES.total ? `<button class="s sm" type="button" id="bulk-all">Tag all ${FILES.total}</button>` : '');
  $('#bulk-all')?.addEventListener('click', bulkAll);
  renderRows();
}
async function loadSubtags(ac) {
  const st = FILES.st, box = $('#subtags'); box.innerHTML = '';
  const parent = st.tags[st.tags.length - 1] || '';
  if (!parent && !st.cat) return;  // top level: the sidebar already shows every tag
  const p = filterParams(); if (st.q) p.set('q', st.q); if (parent) p.set('parent', parent);
  const t = await api('/api/tags/tree?' + p, null, {signal: ac.signal}).catch(() => null);
  if (!t || ac != FILES.ac) return;
  const kids = t.children.filter(c => c.count).slice(0, 40);
  box.innerHTML = kids.map(c => `<button type="button" class="sub" data-sub="${esc(c.name)}">${esc(c.icon ? c.icon + ' ' : '')}${esc(c.label)}<i>${c.count}</i></button>`).join('') +
    (!parent && t.untagged ? `<button type="button" class="sub" data-untagged="1">Untagged<i>${t.untagged}</i></button>` : '');
}
$('#subtags').addEventListener('click', e => {
  const b = e.target.closest('[data-sub]'), u = e.target.closest('[data-untagged]'), st = FILES.st;
  if (u) return FILES.set({untagged: true});
  if (!b) return; const n = b.dataset.sub, tags = [...st.tags];
  // drilling into a child replaces its parent (the child filter already implies it)
  if (tags.length && n.startsWith(tags[tags.length - 1] + '/')) tags[tags.length - 1] = n; else tags.push(n);
  FILES.set({tags});
});

// ---------- rendering (search + dir modes share grid/list)
function thumb(r, size = 320) {
  return isThumb(r) && r.id ? `<img loading="lazy" decoding="async" src="/api/thumb?id=${r.id}&size=${size}" alt="" onerror="this.replaceWith(Object.assign(document.createElement('span'),{className:'xt',textContent:'${esc(ext(r).slice(1, 6))}'}))">`
    : r.is_dir ? '<span class="big">📁</span>' : `<span class="big" aria-hidden="true">${kindIcon(r)}</span>`;
}
const hl = s => esc(s).replace(/\[/g, '<mark>').replace(/\]/g, '</mark>');
const chipsOf = r => r.tags?.length ? `<div class="tags">${r.tags.slice(0, 6).map(t => `<span class="tg${t.sources && !t.sources.includes('manual') ? ' auto' : ''}">${esc(tagName(t))}</span>`).join('')}${r.tags.length > 6 ? `<span class="meta">+${r.tags.length - 6}</span>` : ''}</div>` : '';
function renderRows() {
  const box = $('#flist'), rows = FILES.rows, st = FILES.st;
  if (!rows.length) {
    box.className = '';
    box.innerHTML = `<div class="empty"><b>${st.q || st.tags.length || st.untagged ? 'No matching files' : 'Nothing here yet'}</b>${st.q ? 'Try other words, or set Filters → Match in to include contents.' : 'Drop files on the page, or use Upload at the top right.'}</div>`;
    $('#fpager').innerHTML = ''; return;
  }
  box.className = (FILES.grid ? 'fgrid' : 'flist') + (FILES.sel.size ? ' selecting' : '');
  box.innerHTML = rows.map((r, i) => {
    const sel = FILES.sel.has(r.id) ? ' sel' : '', name = esc(r.name || r.path?.split('/').pop());
    const sub = r.is_dir ? 'Folder' : `${hs(r.size)} · ${day(r.mtime)}`;
    if (FILES.grid) return `<div class="fc${sel}" data-i="${i}" style="animation-delay:${Math.min(i % LIM, 20) * 15}ms">
      ${r.id ? `<button type="button" class="ckb" data-ck="${i}" role="checkbox" aria-checked="${!!sel}" aria-label="Select ${name}">✓</button>` : ''}
      <button type="button" class="fbody" data-open="${i}" title="${esc(r.path)}"><span class="th">${thumb(r)}</span><span class="cap"><span class="nm">${name}</span><span class="sm">${sub}</span></span></button></div>`;
    return `<div class="fr${sel}" data-i="${i}">${r.id ? `<input type="checkbox" class="rck" data-ck="${i}" ${sel ? 'checked' : ''} aria-label="Select ${name}">` : '<span></span>'}
      <span class="ico">${isThumb(r) ? `<img loading="lazy" src="/api/thumb?id=${r.id}&size=160" alt="">` : r.is_dir ? '📁' : esc(ext(r).slice(1, 5) || '?')}</span>
      <button type="button" class="fbody" data-open="${i}" style="text-align:left"><div class="nm">${st.q ? hl(r.name) : name}</div>
      ${r.snip && r.snip.replace(/[…\[\]\s]/g, '') ? `<div class="snip">${hl(r.snip)}</div>` : ''}${chipsOf(r)}</button>
      <span class="rt">${sub}${r.category && !st.cat ? `<br>${esc(r.category)}` : ''}${r.status == 'manual' ? '<br><span class="st manual">manual</span>' : r.status == 'error' ? '<br><span class="st error">extract failed</span>' : ''}</span></div>`;
  }).join('');
  const left = FILES.total - rows.length;
  $('#fpager').innerHTML = FILES.mode == 'search' && left > 0 ? `<button class="s" type="button" id="more">Load ${Math.min(LIM, left)} more (${left} left)</button>` : '';
  $('#more')?.addEventListener('click', FILES.loadMore);
}
$('#flist').addEventListener('click', e => {
  const ck = e.target.closest('[data-ck]'), op = e.target.closest('[data-open]');
  if (FILES.mode == 'inbox' || FILES.mode == 'trash') return;  // own handlers below
  if (ck) { toggleSel(+ck.dataset.ck, e.shiftKey); return }
  if (!op) return; const i = +op.dataset.open, r = FILES.rows[i];
  if (FILES.sel.size && r.id) return toggleSel(i, e.shiftKey);
  if (r.is_dir && FILES.mode == 'dir') return FILES.set({dir: r.path});
  if (r.id) openFile(r.id); else toast('This file is not indexed yet. Try again in a moment.');
});
function toggleSel(i, range) {
  const rows = FILES.rows, r = rows[i]; if (!r?.id) return;
  const on = !FILES.sel.has(r.id);
  const [a, b] = range && FILES.last >= 0 ? [Math.min(FILES.last, i), Math.max(FILES.last, i)] : [i, i];
  for (let k = a; k <= b; k++) if (rows[k]?.id) on ? FILES.sel.set(rows[k].id, rows[k]) : FILES.sel.delete(rows[k].id);
  FILES.last = i; paintSel();
}
function paintSel() {
  $$('#flist [data-i]').forEach(el => {
    const r = FILES.rows[+el.dataset.i], on = !!r && FILES.sel.has(r.id); el.classList.toggle('sel', on);
    const c = $('[data-ck]', el); if (c) c.type == 'checkbox' ? c.checked = on : c.setAttribute('aria-checked', on);
  });
  $('#flist').classList.toggle('selecting', FILES.sel.size > 0); renderSelbar();
}
FILES.clearSel = quiet => { FILES.sel.clear(); FILES.last = -1; if (!quiet) paintSel(); else renderSelbar() };
const selAll = () => { FILES.rows.forEach(r => r.id && FILES.sel.set(r.id, r)); paintSel() };

// ---------- selection bar + actions
function renderSelbar() {
  const bar = $('#selbar'), n = FILES.sel.size, m = FILES.mode;
  if (!n) { bar.classList.add('hide'); bar.innerHTML = ''; return }
  const one = n == 1 ? [...FILES.sel.values()][0] : null;
  const b = (act, label, cls = '') => `<button type="button" data-sa="${act}" class="${cls}">${label}</button>`;
  bar.innerHTML = `<b>${n} selected</b>` + (m == 'trash' ? b('restore', 'Restore', 'hot') + b('purge', 'Delete forever', 'dg') :
    (m == 'inbox' ? b('organize', 'Organize…', 'hot') : '') + b('tag', 'Tags…') + (one && !one.is_dir ? b('dl', 'Download') : '') +
    (one ? b('rename', 'Rename') : '') + b('trash', 'Delete', 'dg')) + b('all', 'Select all') + b('none', 'Cancel');
  bar.classList.remove('hide');
}
$('#selbar').addEventListener('click', async e => {
  const a = e.target.closest('[data-sa]')?.dataset.sa; if (!a) return;
  const ids = [...FILES.sel.keys()], rows = [...FILES.sel.values()];
  try {
    if (a == 'all') return selAll();
    if (a == 'none') return FILES.clearSel();
    if (a == 'tag') return tagModal({ids, rows});
    if (a == 'dl') return void (location.href = `/api/file?id=${ids[0]}`);
    if (a == 'rename') return renameItem(rows[0]);
    if (a == 'organize') return organizeModal(rows);
    if (a == 'trash') return trashItems(ids);
    if (a == 'restore') { const r = await api('/api/trash/restore', {ids}); toast(`Restored ${r.restored.length}`); return afterChange() }
    if (a == 'purge') {
      if (!await confirmBox('Delete forever', `Delete these ${n} items from disk. This can't be undone.`, {ok: 'Delete forever', danger: true})) return;
      await api('/api/trash/empty', {ids}); toast('Deleted'); return afterChange();
    }
  } catch (x) { fail(x) }
});
function afterChange() { STORE.at = 0; treeCache.at = 0; FILES.reload(); renderSide().catch(() => {}) }
async function trashItems(ids) {
  const r = await api('/api/trash', {ids});
  toast(`Moved ${r.trashed} to Trash`, {action: {label: 'Undo', fn: () => api('/api/trash/restore', {ids}).then(afterChange).catch(fail)}});
  closeDrawer(); afterChange();
}
async function renameItem(r) {
  const name = r.name || r.path.split('/').pop(), dot = name.lastIndexOf('.');
  const v = await modal({title: 'Rename', ok: 'Rename', body: `<label>New name<input name="v" value="${esc(name)}" autocomplete="off"></label><p class="meta">If the extension changes, the file moves to the matching category.</p>`,
    init: f => { const i = f.v; i.focus(); i.setSelectionRange(0, dot > 0 && !r.is_dir ? dot : name.length) },
    submit: async f => { const n = f.v.value.trim(); if (!n || n == name) return null; return api('/api/rename', {id: r.id, name: n}) }});
  if (!v) return;
  toast(v.category && v.category != r.category ? `Renamed and moved to ${v.category}` : 'Renamed');
  afterChange(); if (DOC?.id == r.id) openFile(r.id);
}

// tag modal: add to / remove from the selection, or the whole current result (bulk)
async function tagModal({ids, rows, bulk}) {
  const have = new Map(); for (const r of rows || []) for (const t of r.tags || []) { const n = tagName(t); have.set(n, (have.get(n) || 0) + 1) }
  const n = bulk ? FILES.total : ids.length;
  const body = `<label>Add tags (comma separated, / for hierarchy)<input name="add" list="taglist" autocomplete="off" placeholder="Taffy/Stickers"></label>` +
    (have.size ? `<label>Click tags to remove</label><div class="tags" id="m-rm">${[...have].sort((a, b) => b[1] - a[1]).map(([t, c]) => `<button type="button" class="tg" data-rm="${esc(t)}" aria-pressed="false">${esc(t)} <span class="meta">${c}</span></button>`).join('')}</div>`
      : bulk ? `<label>Remove tags (comma separated)<input name="rm" list="taglist" autocomplete="off"></label>` : '') +
    `<p class="meta">Tags set by rules are kept by their rule and can't be removed here.</p>`;
  const r = await modal({title: `Edit tags on ${n} file${n == 1 ? '' : 's'}`, ok: 'Apply', body,
    init: f => $('#m-rm')?.addEventListener('click', e => { const b = e.target.closest('[data-rm]'); if (!b) return; const on = b.getAttribute('aria-pressed') != 'true'; b.setAttribute('aria-pressed', on); b.style.textDecoration = on ? 'line-through' : ''; b.style.opacity = on ? .55 : 1 }),
    submit: async f => {
      const add = tagList(f.add.value), rm = f.rm ? tagList(f.rm.value) : $$('#m-rm [aria-pressed=true]').map(b => b.dataset.rm);
      if (!add.length && !rm.length) throw new Error('No tag changes');
      if (bulk) return api('/api/tags/bulk', {q: FILES.st.q, filters: filterObj(), add, remove: rm});
      const out = {added: 0, removed: 0};
      if (add.length) out.added = (await api('/api/tags/add', {ids, tags: add})).added;
      if (rm.length) { const x = await api('/api/tags/remove', {ids, tags: rm}); out.removed = x.removed ?? 0; out.kept_by_rules = x.kept_by_rules }
      return out;
    }});
  if (!r) return;
  toast(`Tags updated: ${r.added ?? 0} added, ${r.removed ?? 0} removed` + (r.kept_by_rules ? ` (${r.kept_by_rules} kept by rules)` : ''));
  refreshTagList(true); treeCache.at = 0; FILES.clearSel(true); load(); renderTree();
}
const bulkAll = () => tagModal({bulk: true, rows: FILES.total <= FILES.rows.length ? FILES.rows : []});

// ---------- Inbox: everything stays here until the user files it
const catOptions = (sel, isDir) => {
  const cs = STORE.data?.categories || [];
  return (isDir ? `<option value="split" ${sel == 'split' ? 'selected' : ''}>Split: file by type, folder names become tags</option>` : '') +
    cs.filter(c => isDir ? c.dirs : !c.dirs).map(c => `<option value="${esc(c.name)}" ${c.name == sel ? 'selected' : ''}>${c.dirs ? 'Whole folder → ' : ''}${esc(c.name)}</option>`).join('');
};
const defCat = r => r.suggested || (r.is_dir ? (r.is_project && STORE.data?.categories.find(c => c.dirs)?.name) || 'split' : STORE.data?.categories.find(c => c.default)?.name);
async function loadInbox(ac) {
  FILES.mode = 'inbox'; $('#subtags').innerHTML = '';
  const p = new URLSearchParams({sort: FILES.st.sort == 'rank' ? 'mtime' : FILES.st.sort, limit: 500});
  const r = await api('/api/inbox?' + p, null, {signal: ac.signal}); if (ac != FILES.ac) return;
  FILES.rows = r.items.map(x => ({...x, category: 'Inbox'})); FILES.total = r.total;
  $('#fhead').innerHTML = `<h1 class="grow">Inbox <span class="meta">${r.total}</span></h1>` +
    (r.total ? `<button class="p sm" type="button" id="ib-all">Organize all…</button>` : '');
  $('#ib-all')?.addEventListener('click', () => organizeModal(FILES.rows));
  const box = $('#flist'); box.className = 'flist';
  if (!r.items.length) { box.innerHTML = '<div class="empty"><b>Inbox is empty</b>Uploads wait here until you file them into a category.</div>'; $('#fpager').innerHTML = ''; return }
  box.innerHTML = FILES.rows.map((x, i) => `<div class="ib${FILES.sel.has(x.id) ? ' sel' : ''}" data-i="${i}">
    <input type="checkbox" class="rck" data-ck="${i}" aria-label="Select ${esc(x.name)}" ${FILES.sel.has(x.id) ? 'checked' : ''}>
    <span class="ico">${isThumb(x) ? `<img loading="lazy" src="/api/thumb?id=${x.id}&size=160" alt="">` : x.is_dir ? '📁' : esc(ext(x).slice(1, 5) || '?')}</span>
    <button type="button" class="fbody" data-open="${i}" style="text-align:left"><div class="nm">${esc(x.name)}</div>
     <div class="meta">${x.is_dir ? `Folder · ${x.files ?? '?'} files${x.is_project ? ' · looks like a project' : ''}` : hs(x.size)} · ${day(x.mtime)}</div>${chipsOf(x)}</button>
    <span class="row ibsel" style="margin:0"><select data-ibcat="${i}" aria-label="Category for ${esc(x.name)}">${catOptions(defCat(x), x.is_dir)}</select><button type="button" class="s sm" data-ibgo="${i}">File</button></span></div>`).join('');
  $('#fpager').innerHTML = r.total > r.items.length ? `<p class="meta">Showing the first ${r.items.length}</p>` : '';
}
async function organize(items, tags = []) {
  const r = await api('/api/inbox/organize', {items, tags});
  const ok = r.moved.length, bad = r.errors.length;
  toast(`Organized ${ok}` + (bad ? `, ${bad} failed: ${r.errors[0].error}` : ''), {err: bad && !ok});
  afterChange(); return r;
}
async function organizeModal(rows) {
  if (!rows.length) return;
  const body = `<div class="row" style="margin-top:0"><label class="ck">Set all to <select id="m-allcat"><option value="">(each its suggestion)</option>${catOptions('', false)}</select></label></div>
   <div class="tbl" style="max-height:45vh;margin-top:8px"><table>${rows.slice(0, 300).map((x, i) => `<tr><td>${x.is_dir ? '📁 ' : ''}${esc(x.name)}</td>
    <td><select data-oc="${i}" aria-label="Category for ${esc(x.name)}">${catOptions(defCat(x), x.is_dir)}</select></td></tr>`).join('')}</table></div>
   ${rows.length > 300 ? `<p class="meta">Only the first 300 are listed; the rest use their suggestion.</p>` : ''}
   <label>Also add tags (optional, comma separated)<input name="tags" list="taglist" autocomplete="off"></label>`;
  await modal({title: `Organize ${rows.length} item${rows.length == 1 ? '' : 's'}`, ok: 'Organize', wide: true, body,
    init: () => $('#m-allcat').onchange = e => { if (e.target.value) $$('[data-oc]').forEach((s, i) => { if (!rows[i].is_dir || [...s.options].some(o => o.value == e.target.value)) s.value = e.target.value }) },
    submit: async f => {
      const items = rows.map((x, i) => ({id: x.id, category: $(`[data-oc="${i}"]`)?.value || defCat(x)}));
      return organize(items, tagList(f.tags.value));
    }});
}
function inboxClick(e) {
  if (FILES.mode != 'inbox') return;
  const ck = e.target.closest('[data-ck]'), go_ = e.target.closest('[data-ibgo]'), op = e.target.closest('[data-open]');
  if (ck) { toggleSel(+ck.dataset.ck, e.shiftKey); return }
  if (go_) { const i = +go_.dataset.ibgo; go_.disabled = true; organize([{id: FILES.rows[i].id, category: $(`[data-ibcat="${i}"]`).value}]).catch(fail).finally(() => go_.disabled = false); return }
  if (op) { const r = FILES.rows[+op.dataset.open]; if (FILES.sel.size) toggleSel(+op.dataset.open, e.shiftKey); else if (r.is_dir) renameOrInfoDir(r); else openFile(r.id) }
}
$('#flist').addEventListener('click', inboxClick);
async function renameOrInfoDir(r) {
  const v = await modal({title: '📁 ' + r.name, ok: 'Rename', cancel: 'Close',
    body: `<p class="meta">${r.files ?? '?'} files · ${hs(r.size)}. When organizing, move it whole into a whole-folder category (like Projects), or split it: files go by type and folder names become tags.</p><label>Folder name<input name="v" value="${esc(r.name)}"></label>`,
    submit: f => f.v.value.trim() && f.v.value.trim() != r.name ? api('/api/rename', {id: r.id, name: f.v.value.trim()}) : null});
  if (v) { toast('Renamed'); afterChange() }
}

// ---------- Trash
async function loadTrash(ac) {
  FILES.mode = 'trash'; $('#subtags').innerHTML = '';
  const r = await api('/api/trash?limit=500', null, {signal: ac.signal}); if (ac != FILES.ac) return;
  FILES.rows = r.items.map(x => ({...x, path: x.trash_from})); FILES.total = r.total;
  $('#fhead').innerHTML = `<h1 class="grow">Trash <span class="meta">${r.total}</span></h1>` + (r.total ? '<button class="s sm danger" type="button" id="tr-empty">Empty trash</button>' : '');
  $('#tr-empty')?.addEventListener('click', async () => {
    if (!await confirmBox('Empty trash', `Permanently delete all ${r.total} items in Trash from disk. This can't be undone.`, {ok: 'Empty trash', danger: true, typed: 'empty'})) return;
    api('/api/trash/empty', {all: true}).then(() => { toast('Trash emptied'); afterChange() }).catch(fail);
  });
  const box = $('#flist'); box.className = 'flist';
  box.innerHTML = r.items.length ? FILES.rows.map((x, i) => `<div class="fr${FILES.sel.has(x.id) ? ' sel' : ''}" data-i="${i}"><input type="checkbox" class="rck" data-ck="${i}" aria-label="Select ${esc(x.name)}">
    <span class="ico">${x.is_dir ? '📁' : esc(x.name.includes('.') ? x.name.split('.').pop().slice(0, 4) : '?')}</span>
    <div><div class="nm">${esc(x.name)}</div><div class="meta">From ${esc(x.trash_from)}</div></div><span class="rt">${hs(x.size)}<br>Deleted ${day(x.trashed)}</span></div>`).join('')
    : `<div class="empty"><b>Trash is empty</b>Deleted files stay here for ${STORE.data?.trash_days ?? 30} days.</div>`;
  $('#fpager').innerHTML = '';
}
$('#flist').addEventListener('click', e => {
  if (FILES.mode != 'trash') return;
  const row = e.target.closest('[data-i]'); if (row) toggleSel(+row.dataset.i, e.shiftKey);
});

// ---------- whole-folder categories (Projects…): browse folders as they are
async function loadDir(ac) {
  FILES.mode = 'dir'; $('#subtags').innerHTML = '';
  const base = STORE.data.root + '/' + FILES.st.cat, dir = FILES.st.dir && FILES.st.dir.startsWith(base) ? FILES.st.dir : base;
  const r = await api('/api/ls?' + new URLSearchParams({path: dir, sort: FILES.st.sort == 'rank' ? 'name' : FILES.st.sort, limit: 2000}), null, {signal: ac.signal});
  if (ac != FILES.ac) return;
  FILES.rows = r.entries.map(x => ({...x, ext: x.is_dir ? '' : (x.name.match(/\.[^.]+$/)?.[0] || '').toLowerCase(), category: FILES.st.cat})); FILES.total = r.total;
  const rel = r.path.slice(base.length).split('/').filter(Boolean);
  const crumbs = [`<button type="button" class="link" data-dir="">${esc(FILES.st.cat)}</button>`,
    ...rel.map((s, i) => `<span class="meta">›</span><button type="button" class="link" data-dir="${esc(base + '/' + rel.slice(0, i + 1).join('/'))}">${esc(s)}</button>`)];
  $('#fhead').innerHTML = `<h1 class="grow" style="font-size:17px">${crumbs.join(' ')} <span class="meta">${r.total}</span></h1>`;
  renderRows();
  if (r.total > r.entries.length) $('#fpager').innerHTML = `<p class="meta">Showing ${r.entries.length} of ${r.total}. Use search to narrow it down.</p>`;
}
$('#fhead').addEventListener('click', e => { const b = e.target.closest('[data-dir]'); if (b) FILES.set({dir: b.dataset.dir}) });

// ---------- detail drawer
let DOC = null;
function closeDrawer() { const d = $('#drawer'); if (d.classList.contains('hide')) return; $('#d-prev').innerHTML = ''; closeOverlay(d) }
$('#d-close').onclick = closeDrawer;
$('#drawer').onclick = e => { if (e.target.id == 'drawer') closeDrawer() };
async function openFile(id) {
  let r; try { r = await api('/api/show?id=' + id) } catch (e) { return fail(e) }
  DOC = r; const e = (r.ext || '').toLowerCase(), url = `/api/file?id=${r.id}`;
  $('#d-name').textContent = r.name; $('#d-msg').textContent = '';
  $('#d-prev').innerHTML = !r.exists ? '<p class="meta" style="padding:20px">The file is no longer on disk</p>' :
    IMG.has(e) ? `<img src="${['.heic', '.heif', '.tif', '.tiff', '.avif'].includes(e) ? `/api/thumb?id=${r.id}&size=1024` : url + '&inline=1'}" alt="${esc(r.name)}">` :
    VID.has(e) ? `<video src="${url}&inline=1" controls preload="metadata" poster="/api/thumb?id=${r.id}&size=640"></video>` :
    AUD.has(e) ? `<audio src="${url}&inline=1" controls preload="metadata"></audio>` :
    e == '.pdf' ? `<iframe src="${url}&inline=1" title="Preview of ${esc(r.name)}"></iframe>` : '';
  const stl = {pending: 'waiting for extraction', done: 'extracted', error: 'extraction failed', skip: 'no content extraction', manual: 'edited manually'}[r.status] || r.status;
  $('#d-meta').innerHTML = `${esc(r.category || '')} · ${hs(r.size)} · ${dt(r.mtime)} · <span class="st ${esc(r.status)}">${esc(stl)}</span>${r.plugin ? ' · ' + esc(r.plugin) : ''}${r.error ? `<div class="err">${esc(r.error)}</div>` : ''}`;
  $('#d-act').innerHTML = r.trashed ? `<button class="p" type="button" data-da="restore">Restore from Trash</button>` :
    `<a class="s" href="${url}" download>Download</a><a class="s" href="${url}&inline=1" target="_blank" rel="noopener">Open in new tab</a>` +
    (r.category == 'Inbox' ? `<button class="p" type="button" data-da="organize">Organize…</button>` : '') +
    `<button class="s" type="button" data-da="rename">Rename</button><button class="s danger" type="button" data-da="trash">Delete</button>`;
  renderDocTags(r);
  $('#d-body').textContent = r.body || '(no content extracted yet)'; setEdit(false);
  const keys = ['id', 'path', 'origin', 'category', 'ext', 'size', 'mtime', 'ctime', 'plugin', 'status', 'indexed_at', 'body_chars'];
  $('#d-props').innerHTML = '<table>' + keys.filter(k => k in r && r[k] != null).map(k => `<tr><th>${k}</th><td><code>${esc(['mtime', 'ctime', 'indexed_at'].includes(k) ? dt(r[k]) : k == 'size' ? `${hs(r.size)} (${r.size} B)` : r[k])}</code></td></tr>`).join('') + '</table>';
  if ($('#drawer').classList.contains('hide')) openOverlay($('#drawer'), closeDrawer);
  $('#d-close').focus();
}
FILES.open = openFile;
$('#d-act').addEventListener('click', async e => {
  const a = e.target.closest('[data-da]')?.dataset.da; if (!a || !DOC) return;
  try {
    if (a == 'rename') return renameItem({...DOC});
    if (a == 'trash') return trashItems([DOC.id]);
    if (a == 'organize') { closeDrawer(); return organizeModal([{...DOC, is_dir: false, suggested: null}]) }
    if (a == 'restore') { await api('/api/trash/restore', {ids: [DOC.id]}); toast('Restored'); closeDrawer(); afterChange() }
  } catch (x) { fail(x) }
});
function renderDocTags(r) {
  const ts = r.tags || [];
  $('#d-tags').innerHTML = ts.length ? `<div class="tags">${ts.map(t => {
    const manual = t.sources.some(s => !s.startsWith('rule:')), rule = t.rules?.map(x => x.name).join('，');
    return `<span class="tgx"><button type="button" class="tg${manual ? '' : ' auto'}" data-goto="${esc(t.tag)}" title="${esc(t.sources.map(srcLabel).join('，'))}${rule ? '：' + esc(rule) : ''}">${esc(t.tag)}</button>${
      manual ? `<button type="button" class="x" data-untag="${esc(t.tag)}" aria-label="Remove tag ${esc(t.tag)}">×</button>` : '<span class="meta" title="Kept by a rule">⚙</span>'}</span>`}).join('')}</div>` : '<p class="meta">No tags yet</p>';
  $('#d-sugg').innerHTML = r.suggestions?.length ? `<div class="row meta">Suggested: ${r.suggestions.map(t => `<button type="button" class="s sm" data-accept="${esc(t)}">＋${esc(t)}</button>`).join('')}<button type="button" class="s sm" data-reject="1">Dismiss</button></div>` : '';
}
async function docTag(fn) { try { await fn(); const r = await api('/api/show?id=' + DOC.id); DOC = r; renderDocTags(r); refreshTagList(true); treeCache.at = 0 } catch (e) { fail(e) } }
$('#d-tagf').onsubmit = e => { e.preventDefault(); const v = tagList($('#d-tag-in').value); if (!v.length || !DOC) return; $('#d-tag-in').value = ''; docTag(() => api('/api/tags/add', {ids: [DOC.id], tags: v})) };
$('#drawer').addEventListener('click', e => {
  const u = e.target.closest('[data-untag]'), a = e.target.closest('[data-accept]'), j = e.target.closest('[data-reject]'), g = e.target.closest('[data-goto]');
  if (u) docTag(() => api('/api/tags/remove', {ids: [DOC.id], tags: [u.dataset.untag]}));
  if (a) docTag(() => api('/api/suggest/resolve', {accept: true, file_id: DOC.id, tags: [a.dataset.accept]}));
  if (j) docTag(() => api('/api/suggest/resolve', {accept: false, file_id: DOC.id}));
  if (g) { closeDrawer(); go(hashOf({tags: [g.dataset.goto]})) }
});
$('#d-ai').onclick = async () => {
  if (!DOC) return; const id = DOC.id; $('#d-sugg').innerHTML = '<p class="meta"><span class="spin"></span> Asking the model…</p>';
  try {
    await api('/api/suggest/run', {ids: [id]});
    for (let i = 0; i < 60; i++) { await sleep(1500); const s = await api('/api/status'); if (!s.job || !s.job.running) break }
    if (DOC?.id == id) docTag(async () => {});
  } catch (e) { $('#d-sugg').innerHTML = ''; fail(e) }
};
function setEdit(on) {
  $('#d-bodyed').classList.toggle('hide', !on); $('#d-body').classList.toggle('hide', on); $('#d-edact').classList.toggle('hide', !on); $('#d-edit').classList.toggle('hide', on);
  if (on) { $('#d-bodyed').value = DOC?.body || ''; $('#d-bodyed').focus() }
}
$('#d-edit').onclick = () => setEdit(true);
$('#d-cancel').onclick = () => setEdit(false);
$('#d-save').onclick = async () => {
  try { const r = await api('/api/edit', {path: DOC.path, body: $('#d-bodyed').value}); toast(r.unchanged ? 'No changes' : 'Saved as manual content'); openFile(DOC.id) } catch (e) { fail(e) }
};
$('#d-idx').onclick = async () => {
  const b = $('#d-idx'); b.disabled = true; b.innerHTML = '<span class="spin"></span> Extracting';
  try { const r = await api('/api/index_file', {path: DOC.path}); toast('Re-extracted: ' + r.status); openFile(DOC.id) } catch (e) { fail(e) } finally { b.disabled = false; b.textContent = 'Re-extract' }
};
