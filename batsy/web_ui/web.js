// Batsy on the web (batsy/web.py). Nobody signs in: Tailscale tells Batsy who you are. The phone app's token (same
// origin, saved by /app) also counts, so the Batsy app's browser is "you" even over the USB cable.
'use strict';
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'})[c]);
let token = (() => { try { return JSON.parse(localStorage.getItem('token')) || ''; } catch { return ''; } })();
const FRIEND_TABS = ['brain'];  // friends only: yours is the vault
const OWNER_TABS = ['remote', 'printer', 'company', 'orders', 'customers', 'radar', 'leads', 'followups', 'team', 'activity'];
let me = null;

async function api(path, body, timeout = 15000) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeout);
  try {
    const r = await fetch(path, {method: body ? 'POST' : 'GET', signal: ctl.signal,
      headers: {...(token ? {Authorization: 'Bearer ' + token} : {}), ...(body ? {'Content-Type': 'application/json'} : {})},
      body: body ? JSON.stringify(body) : undefined});
    const j = await r.json().catch(() => ({}));
    if (r.status === 403) throw Object.assign(new Error(j.say || j.error || 'Not allowed'), {denied: true});
    if (!r.ok) throw new Error(j.error || 'HTTP ' + r.status);
    $('#link').className = 'dot ok';
    return j;
  } catch (e) {
    if (!e.denied) $('#link').className = 'dot bad';
    throw e.name === 'AbortError' ? new Error('Batsy took too long') : e;
  } finally { clearTimeout(timer); }
}
let toastT;
function toast(t) { if (!t) return; $('#toast').textContent = t; $('#toast').classList.add('on');
  clearTimeout(toastT); toastT = setTimeout(() => $('#toast').classList.remove('on'), 3500); }
const ago = t => { const s = Date.now() / 1000 - t; return s < 60 ? 'just now' : s < 3600 ? `${Math.round(s / 60)} min ago`
  : s < 86400 ? `${Math.round(s / 3600)} h ago` : new Date(t * 1000).toLocaleDateString(undefined, {day: 'numeric', month: 'short'}); };
const dur = s => s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.round(s % 3600 / 60)} min` : `${Math.round(s / 60)} min`;
const bytes = n => n == null ? '' : n > 1e6 ? (n / 1e6).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1e3)) + ' KB';

// --- tabs --------------------------------------------------------------------------------------------------
const loaders = {};
// the printer camera: a live stream while the Printer tab is open, let go when you leave (every viewer is a stream the camera serves)
function camStop() { const i = $('#cam-img'); if (i && i.dataset.on) { i.removeAttribute('src'); delete i.dataset.on; } }
async function camUpdate() {
  const i = $('#cam-img'); if (!i || !token) return;
  if (!i.dataset.on) {
    i.dataset.on = '1';
    i.onerror = () => { if (i.dataset.on) setTimeout(() => { if (i.dataset.on) i.src = '/api/camera/stream?token=' + encodeURIComponent(token) + '&v=' + Date.now(); }, 2000); };
    i.src = '/api/camera/stream?token=' + encodeURIComponent(token) + '&v=' + Date.now();
  }
  const c = await api('/api/camera').catch(() => null);
  if (!c || !c.live) { $('#cam-tag').textContent = c && c.private ? 'private' : 'off'; $('#cam-note').textContent = c && c.private ? 'Private mode: the camera is let go.' : 'The camera is off or in use by another window.'; return; }
  $('#cam-tag').textContent = c.timelapse ? '● timelapse' : 'live';
  $('#cam-note').textContent = c.timelapse ? `Timelapse of ${c.timelapse.name}: ${c.timelapse.frames} pictures so far` : 'Live view.';
}
function show() {
  const [tab, arg] = (location.hash.slice(1) || 'live').split('/');
  const name = document.getElementById(tab) && (!OWNER_TABS.includes(tab) || me?.owner)
    && (!FRIEND_TABS.includes(tab) || !me?.owner) ? tab : 'live';
  document.querySelectorAll('.tab').forEach(s => s.hidden = s.id !== name);
  document.querySelectorAll('#tabs a').forEach(a => a.classList.toggle('on', a.dataset.tab === name));
  pageHead(name);
  if (name !== 'printer') camStop();
  loaders[name]?.(arg);
}
addEventListener('hashchange', show);

// --- live ----------------------------------------------------------------------------------------------------
const STATE = {idle: 'Idle', listening: 'Listening', thinking: 'Thinking', speaking: 'Speaking'};
loaders.live = async () => {
  let s;
  try { s = await api('/api/web/live'); } catch (e) { $('#b-state').textContent = e.message; return; }
  const b = s.batsy || {};
  $('#b-dot').className = 'pulse ' + b.state;
  $('#b-state').textContent = STATE[b.state] || b.state;
  $('#b-status').textContent = b.status || '';
  $('#b-said').textContent = b.said || (me?.owner ? '' : 'Batsy is ' + (b.busy?.length ? 'busy.' : 'free.'));
  $('#b-you').textContent = b.you ? `You: “${b.you}”` : '';
  $('#b-busy').innerHTML = (b.busy || []).map(x => `<li>${esc(x)}</li>`).join('');
  $('#confirms').innerHTML = (s.confirm || []).map(c => `<div class="confirm"><p><b>Batsy asks:</b> ${esc(c.question)}</p>
    <button data-yes="${c.id}" class="primary">Yes</button><button data-no="${c.id}" class="danger">No</button></div>`).join('');
  printer(s.printer);
  if (me?.owner) { music(s.spotify); claude(s.claude); controls(s.controls); }
  $('#machines').innerHTML = (s.machines || []).map(machine).join('');
  if (me?.owner) liveExtras();
};
// --- the cockpit ------------------------------------------------------------------------------------------------
const clockAt = s => new Date(Date.now() + s * 1000).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'});
const gauge = (label, v, goal, max) => { const pct = Math.min(100, 100 * (v || 0) / max), g = goal ? Math.min(100, 100 * goal / max) : null;
  return `<div class="gauge"><span>${label}</span><i><b style="width:${pct}%" class="${goal && v >= goal - 3 ? 'hot' : ''}"></b>${g != null ? `<u style="left:${g}%"></u>` : ''}</i><em>${v != null ? Math.round(v) + '°' : '–'}${goal ? ` <small>/ ${Math.round(goal)}°</small>` : ''}</em></div>`; };
function printer(p) {
  const el = $('#p-body');
  holoSync(p);
  if (!p) { el.innerHTML = '<span class="dim">No printer connected.</span>'; return; }
  if (!p.connected) { el.innerHTML = '<span class="dim">Printer off or unplugged.</span>'; return; }
  const busy = p.printing || p.paused, pct = Math.round(p.progress || 0);
  const head = busy ? (p.paused ? 'Paused' : 'Printing') : p.done ? 'Finished' : p.error ? 'Problem' : 'Ready';
  const sub = busy && p.remaining_s ? `<b class="eta">${dur(p.remaining_s)}</b> left · done at <b>${clockAt(p.remaining_s)}</b>` : p.done && p.job ? esc(p.job) : p.error ? esc(p.error) : 'Nothing printing';
  holo.pct = busy ? pct + '%' : holo.done || p.done ? '✓' : '–'; holo.paused = !!p.paused; holo.busy = busy;
  el.innerHTML = `<span class="kicker">Printer · ${head}</span><div class="pr-job">${esc(p.job || 'No job')}</div><div class="dim">${sub}</div>
    <div class="gauges">${gauge('Nozzle', p.hotend, p.hotend_target, 260)}${gauge('Bed', p.bed, p.bed_target, 110)}</div>`;
}
function machine(m) {
  if (!m.online) return `<div class="mach off"><b>${esc(m.name)}</b><span class="dim">${m.online === false ? 'off or asleep' : 'checking…'}</span></div>`;
  const bar = (l, v) => `<span class="mb"><u>${l}</u><i><b style="width:${Math.min(100, v || 0)}%" class="${v >= 90 ? 'full' : v >= 75 ? 'warn' : ''}"></b></i><em>${v == null ? '–' : Math.round(v)}</em></span>`;
  const extra = [m.temp ? m.temp + '°' : '', m.battery != null ? m.battery + '%' + (m.charging ? '⚡' : '') : '', m.gpu ? 'GPU ' + Math.round(m.gpu.util) : '', m.disk_free_gb != null ? m.disk_free_gb + ' GB' : ''].filter(Boolean).join(' · ');
  return `<div class="mach"><b>${esc(m.name)}</b>${bar('CPU', m.cpu)}${bar('RAM', m.ram)}<span class="dim small">${esc(extra)}</span></div>`;
}
// the runway: every deadline and to-do on one time axis (log scale: tomorrow is far from today, a month away is close to two)
const SPAN = Math.log(1 + 62);
async function liveExtras() {
  if (Date.now() - (liveExtras.at || 0) < 30000) return;  // these change slowly
  liveExtras.at = Date.now();
  const o = await api('/api/web/admin/overview').catch(() => null);
  if (!o) return;
  $('#c-coming').hidden = false;
  const rows = [];
  const loose = [];  // to-dos with no time of their own: one row, not seven identical ones
  for (const c of o.coming || []) { if (!c.done && /99:99/.test(c.at || '')) { loose.push(c); continue; }
    const t = Date.parse((c.at || '').replace(' ', 'T')); rows.push({n: c.text, s: isNaN(t) ? 86400 : (t - Date.now()) / 1000, done: c.done, kind: 'todo'}); }
  if (loose.length) rows.push({n: `Today · ${loose.length} to-do${loose.length === 1 ? '' : 's'}`, s: (new Date().setHours(23, 59, 0, 0) - Date.now()) / 1000, kind: 'todo', sub: loose.map(c => c.text).join(' · ')});
  for (const c of []) { const t = Date.parse((c.at || '').replace('99:99', '23:59').replace(' ', 'T')); rows.push({n: c.text, s: isNaN(t) ? 86400 : (t - Date.now()) / 1000, done: c.done, kind: 'todo'}); }
  for (const t of o.tracking || []) { if (t.kind === 'project') rows.push({n: t.name, s: null, prog: t.total ? t.done / t.total : 0, sub: `${t.done}/${t.total} done`, kind: 'project'});
    else if (t.left_s != null) rows.push({n: t.name, s: t.left_s, kind: 'deadline', sub: t.round ? t.round.what : ''}); }
  rows.sort((a, b) => (a.s ?? 1e12) - (b.s ?? 1e12));
  const tick = [['today', 0], ['3d', 3], ['1w', 7], ['2w', 14], ['1m', 30], ['2m', 60]];
  const pos = d => Math.min(98, 100 * Math.log(1 + Math.max(0, d)) / SPAN);
  const label = s => s <= 0 ? 'now' : s < 3600 ? Math.round(s / 60) + 'm' : s < 86400 ? Math.round(s / 3600) + 'h' : Math.floor(s / 86400) + 'd';
  $('#runway').innerHTML = `<div class="rw-axis"><span></span><div class="rw-ticks">${tick.map(([l, d]) => `<span style="left:${pos(d)}%">${l}</span>`).join('')}</div><span></span></div>` +
    (rows.map(r => r.s == null ? `<div class="rw ${r.kind}"><span class="rw-n">${esc(r.n)}<small>${esc(r.sub)}</small></span><i class="rw-t"><b style="width:${100 * r.prog}%"></b></i><em>${esc(r.sub)}</em></div>`
      : `<div class="rw ${r.kind} ${r.done ? 'done' : ''} ${r.s < 86400 * 2 ? 'soon' : ''}"><span class="rw-n">${esc(r.n)}${r.sub ? `<small>${esc(r.sub)}</small>` : ''}</span>
        <i class="rw-t">${tick.map(([, d]) => `<s style="left:${pos(d)}%"></s>`).join('')}<u style="width:${pos(r.s / 86400)}%"></u><b style="left:${pos(r.s / 86400)}%"></b></i><em>${label(r.s)}</em></div>`).join('')
    || '<p class="dim">Nothing coming up.</p>');
}
function music(sp) {
  $('#c-music').hidden = false;
  $('#m-body').innerHTML = !sp || !sp.title ? '<span class="dim">Nothing playing</span>' :
    `<div class="music">${sp.art ? `<img src="${esc(sp.art)}" alt="">` : ''}<div><b>${esc(sp.title)}</b>
     <div class="dim">${esc(sp.artist)}</div><div class="dim small">${sp.playing ? 'Playing' : 'Paused'} on ${esc(sp.device)}</div></div></div>`;
}
function claude(c) {
  $('#c-claude').hidden = false;
  for (const [k, id] of [['session', 's'], ['week', 'w']]) {
    const pct = c?.[k]?.pct; const b = $('#cl-' + id);
    b.style.width = Math.min(100, pct || 0) + '%';
    b.className = pct >= 100 ? 'full' : pct >= 80 ? 'warn' : '';
    $(`#cl-${id}p`).textContent = pct == null ? '–' : Math.round(pct) + '%';
  }
  $('#cl-note').textContent = c?.running?.length ? 'Working: ' + c.running.join(', ') : '';
}
document.addEventListener('click', async e => {
  const yes = e.target.closest('[data-yes]'), no = e.target.closest('[data-no]');
  if (!yes && !no) return;
  const r = await api('/api/web/remote', {action: 'confirm', id: +(yes || no).dataset[yes ? 'yes' : 'no'], yes: !!yes}).catch(x => ({say: x.message}));
  toast(r.say); loaders.live();
});

// --- printer (yours): the phone app's own API, with its key (handed to the owner only) -------------------------------
async function ensureToken() {
  if (token) return;
  const r = await api('/api/web/admin/token');
  token = r.token;
  try { localStorage.setItem('token', JSON.stringify(token)); } catch {}  // /app/slice.html (the 3D view) reads it here
}
const img = async (url, el) => { try { const r = await fetch(url, {headers: {Authorization: 'Bearer ' + token}});
  if (r.ok) { el.src = URL.createObjectURL(await r.blob()); el.hidden = false; } } catch {} };
const ring = (pct, label, colour = 'var(--signal)', size = 120) => { const c = 2 * Math.PI * 52, v = Math.max(0, Math.min(100, pct || 0));
  return `<svg class="ring" viewBox="0 0 120 120" style="width:${size}px;height:${size}px"><circle cx="60" cy="60" r="52" class="bg"/>
    <circle cx="60" cy="60" r="52" style="stroke:${colour}" stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - v / 100)}"/>
    <text x="60" y="68">${label}</text></svg>`; };
let sliceT = null, slicesSeen = '';
loaders.printer = async () => {
  await ensureToken().catch(e => toast(e.message));
  camUpdate();
  const s = await api('/api/status').catch(e => (toast(e.message), null));
  if (!s) return;
  const p = s.printer || {}, busy = p.printing || p.paused;
  // status
  const t = (v, g) => v == null ? '–' : `${Math.round(v)}°` + (g ? ` / ${Math.round(g)}°` : '');
  $('#pr-body').innerHTML = !p.connected ? 'Printer off or unplugged.' : `<div class="pr">${ring(busy ? p.progress : 0, busy ? Math.round(p.progress || 0) + '%' : p.loading ? '…' : 'idle')}
    <div><div class="title">${esc(p.loading ? 'Loading filament' : busy ? (p.job || 'Printing') : p.done ? 'Finished' : 'Ready')}</div>
    <div class="dim">${busy ? (p.paused ? 'Paused' : p.remaining_s ? dur(p.remaining_s) + ' left · done ' + new Date(Date.now() + p.remaining_s * 1000)
      .toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}) : 'Printing') : ''}</div>
    <dl class="kv"><dt>Nozzle</dt><dd>${t(p.hotend, p.hotend_target)}</dd><dt>Bed</dt><dd>${t(p.bed, p.bed_target)}</dd></dl></div></div>`;
  // controls: what makes sense right now
  const btn = (a, l, c = '') => `<button data-pr="${a}" class="${c}">${l}</button>`;
  $('#pr-btns').innerHTML = !p.connected ? '<span class="dim">Not connected.</span>'
    : p.loading ? btn('load-stop', 'Stop loading', 'danger')
    : busy ? (p.paused ? btn('resume', 'Resume', 'primary') : btn('pause', 'Pause')) + btn('cancel', 'Stop print', 'danger')
    : [['home', 'Home'], ['preheat', 'Heat for PLA'], ['preheat-petg', 'Heat for PETG'], ['cool', 'Cool down'], ['bed-down', 'Bed ↓ 10 mm'],
       ['bed-up', 'Bed ↑ 10 mm'], ['motors_off', 'Motors off'], ['load-more', 'Purge 10 cm']].map(([a, l]) => btn(a, l)).join('');
  // filament: a meter per spool, and what you can do with each
  const f = s.filament || {spools: []};
  $('#fil-body').innerHTML = f.spools.length ? f.spools.map(x => `<div class="spool${x.loaded ? ' on' : ''}${x.left_g <= f.low_g ? ' low' : ''}">
      <i class="sw" style="background:${x.hex}"></i><div class="grow"><b>${esc(x.colour)} ${esc(x.material)}</b>${x.loaded ? ' <span class="tag done">loaded</span>' : ''}
      <div class="meter2"><b style="width:${Math.min(100, x.pct)}%;background:${x.hex}"></b></div><div class="dim small">${Math.round(x.left_g)} g of ${x.total_g} g</div></div>
      <div class="col">${busy ? '' : `<button data-spool="${x.id}" data-do="feed" class="small-btn">Load &amp; purge</button>`}
        ${x.loaded ? '' : `<button data-spool="${x.id}" data-do="load" class="small-btn">Mark loaded</button>`}
        <button data-spool="${x.id}" data-do="empty" class="small-btn danger">Empty</button></div></div>`).join('')
    : '<span class="dim">No spools. Say “I bought 2 white PLA spools”.</span>';
  // what is being sliced right now: its name, the step, how long it has been going (and how long it took last time)
  const sl = await api('/api/slicing').catch(() => null);
  $('#slicing').hidden = !(sl && sl.model);
  if (sl && sl.model) {
    const e = sl.elapsed || 0, usual = sl.last_secs || 0;
    const pct = usual ? Math.min(95, Math.round(100 * e / usual)) : 0;
    $('#slicing-body').innerHTML = `<div class="title">${esc(sl.model)}</div>
      <div class="dim">${esc(sl.phase || 'Slicing')} · ${e < 60 ? e + ' s' : dur(e)} so far${usual ? ' · took about ' + dur(usual) + ' last time' : ''}</div>
      <div class="meter2"><b style="width:${usual ? pct : 100}%;${usual ? '' : 'opacity:.35'}"></b></div>`;
  }
  // the current slice: picture, numbers, 3D, print
  const cur = await api('/api/slice').catch(() => null);
  if (cur && cur.t !== sliceT) {
    sliceT = cur.t;
    $('#cur-info').innerHTML = cur.title ? `<div class="title">${esc(cur.title)}</div><div class="dim">${esc(cur.time || '')}${cur.grams ? ' · ' + Math.round(cur.grams) + ' g' : ''}${cur.metres ? ' · ' + cur.metres + ' m' : ''}</div>${cur.price ? `<div class="title">₹${cur.price.price}</div><div class="dim small">${esc(cur.price.formula)} · cost ₹${Math.round(cur.price.cost)} · profit ₹${Math.round(cur.price.profit)}</div>` : ''}` : 'Nothing sliced yet.';
    img('/api/slice/preview', $('#cur-img'));
    if (!$('#viewer').hidden) $('#viewer').src = '/app/slice.html?t=' + cur.t;
  }
  $('#cur-print').disabled = !!busy || !p.connected;
  // recent slices
  const r = await api('/api/slices').catch(() => ({slices: []}));
  const key = (r.slices || []).map(x => x.key + x.t).join('|');
  if (key !== slicesSeen) {
    slicesSeen = key;
    $('#slices').innerHTML = (r.slices || []).map(x => `<button class="slice" data-key="${esc(x.key)}"><img alt="" data-key="${esc(x.key)}" hidden>
      <b>${esc(x.name)}</b><span class="dim small">${esc([x.preset, x.time, x.grams ? Math.round(x.grams) + ' g' : ''].filter(Boolean).join(' · '))}</span>
      <span class="dim small">${ago(x.t)}${x.who && x.who !== 'Jonathan' ? ' · ' + esc(x.who) : ''}</span></button>`).join('') || '<p class="dim">Nothing sliced yet.</p>';
    $('#slices').querySelectorAll('img').forEach(i => img('/api/slices/preview?key=' + encodeURIComponent(i.dataset.key), i));
  }
  // presets, printer settings, history (once a minute is plenty)
  if (!loaders.printer.slowAt || Date.now() - loaders.printer.slowAt > 60000) {
    loaders.printer.slowAt = Date.now();
    const o = await api('/api/web/admin/overview').catch(() => ({}));
    const ps = o.presets || {list: {}};
    const LABEL = {layer_height: 'Layer', wall_loops: 'Walls', sparse_infill_density: 'Infill', sparse_infill_pattern: 'Pattern',
      brim_width: 'Brim', outer_wall_speed: 'Outer wall', top_shell_layers: 'Top layers', ironing_type: 'Ironing', enable_support: 'Supports'};
    $('#presets').innerHTML = Object.entries(ps.list).map(([n, v]) => `<article class="card preset${n === ps.default ? ' def' : ''}">
      <div class="row between"><h2>${esc(n)}</h2>${n === ps.default ? '<span class="tag done">default</span>' : `<button class="small-btn" data-preset="${esc(n)}">Make default</button>`}</div>
      <dl class="kv">${Object.entries(LABEL).filter(([k]) => v[k] != null).map(([k, l]) => `<dt>${l}</dt><dd>${esc(k === 'enable_support' ? (v[k] === '1' ? 'on' : 'off')
        : k.endsWith('speed') ? v[k] + ' mm/s' : k === 'layer_height' || k === 'brim_width' ? v[k] + ' mm' : v[k])}</dd>`).join('')}</dl></article>`).join('');
    const st = o.printer_settings || {};
    $('#psettings').innerHTML = [['Printer', st.machine], ['Filament profile', st.filament], ['Nozzle temperature', st.nozzle_temp && st.nozzle_temp + '°'],
      ['Default preset', st.default], ['Settings from', st.bundle]].filter(([, v]) => v).map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join('');
    const h = await api('/api/printer', {action: 'history'}).catch(() => ({prints: []}));
    $('#history').innerHTML = (h.prints || []).slice(0, 8).map(x => `<li><span>${esc(x.job)}</span><b>${ago(x.t)}</b></li>`).join('') || '<li class="dim">Nothing yet.</li>';
  }
};
$('#cur-3d').addEventListener('click', () => {
  const v = $('#viewer'); v.hidden = !v.hidden;
  if (!v.hidden) v.src = '/app/slice.html?t=' + (sliceT || Date.now());
  $('#cur-3d').textContent = v.hidden ? '3D view' : 'Hide 3D';
});
$('#cur-print').addEventListener('click', async () => {
  if (!confirm('Print the current slice? Is the bed clear?')) return;
  try { toast((await api('/api/printer', {action: 'print_last'}, 60000)).say); loaders.printer(); } catch (x) { toast(x.message); }
});
$('#slices').addEventListener('click', async e => {
  const b = e.target.closest('[data-key]'); if (!b) return;
  try { await api('/api/slices/select', {key: b.dataset.key}); sliceT = null; toast('That’s the current slice now.'); await loaders.printer();
    document.querySelector('.current').scrollIntoView({behavior: 'smooth'}); } catch (x) { toast(x.message); }
});
$('#printer').addEventListener('click', async e => {
  const b = e.target.closest('[data-pr], [data-spool], [data-preset]'); if (!b) return;
  try {
    if (b.dataset.preset) { toast((await api('/api/web/admin/preset', {name: b.dataset.preset})).say); loaders.printer.slowAt = 0; return loaders.printer(); }
    if (b.dataset.spool) {
      const what = b.dataset.do;
      if (what === 'feed' && !confirm('Load & purge: heat the nozzle to 200°, pull the new filament in and push the old colour out (about 3 minutes). Is the new spool in the extruder and the bed clear?')) return;
      if (what === 'empty' && !confirm('Mark this spool empty?')) return;
      toast((await api('/api/filament', {action: what, id: +b.dataset.spool}, 20000)).say || 'Done.');
      return loaders.printer();
    }
    const a = b.dataset.pr;
    const ASK = {cancel: 'Stop the print? It can’t be resumed after this.', preheat: 'Heat the printer for PLA (190° / 60°)?',
      'preheat-petg': 'Heat the printer for PETG (235° / 75°)?', home: 'Home the printer? The head and bed will move.',
      'load-more': 'Purge another 10 cm of filament? The nozzle heats up first.'};
    if (ASK[a] && !confirm(ASK[a])) return;
    const body = a === 'preheat' ? {action: 'preheat', material: 'pla'} : a === 'preheat-petg' ? {action: 'preheat', material: 'petg'}
      : a === 'bed-down' ? {action: 'move', axis: 'Z', mm: 10} : a === 'bed-up' ? {action: 'move', axis: 'Z', mm: -10} : {action: a};
    const r = a === 'load-stop' ? await api('/api/filament', {action: 'stop'}) : a === 'load-more' ? await api('/api/filament', {action: 'more'})
      : await api('/api/printer', body, a === 'home' ? 90000 : 20000);
    toast(r.say); setTimeout(loaders.printer, 1200);
  } catch (x) { toast(x.message); }
});

// --- company (yours): the money in one look, the orders by where they are, one order as a clean sheet ----------------
const inr = n => (n < 0 ? '−₹' : '₹') + Math.abs(Math.round(n || 0)).toLocaleString('en-IN');
let orderOpen = null, showCancelled = false;
const STAGES = [['To price', ['quote']], ['Confirmed', ['confirmed']], ['Printing', ['printing']], ['Ready to hand over', ['ready']],
  ['Delivered', ['delivered']]];
const priceOf = x => x.price_override ?? x.charge ?? x.price;
loaders.company = async () => {
  await ensureToken().catch(() => {});
  const [o, r] = await Promise.all([api('/api/shop/overview').catch(e => (toast(e.message), null)),
    api('/api/shop/orders?limit=100').catch(() => ({orders: []}))]);
  if (!o) return;
  const m = o.month || {};
  $('#co-profit').textContent = inr(m.profit); $('#co-profit').className = m.profit < 0 ? 'bad' : 'good';
  $('#co-sub').innerHTML = [['Revenue', inr(m.revenue)], ['Owed to you', inr(m.owed)],
    ...(m.failure_loss ? [['Lost to failures', inr(-m.failure_loss), 'bad']] : [])]
    .map(([k, v, c]) => `<div><span>${k}</span><b class="${c || ''}">${v}</b></div>`).join('');
  $('#co-line').textContent = [`${(+m.print_hours || 0).toFixed(1)} h printing`, `${Math.round(m.grams_used || 0)} g filament`,
    `${m.orders_delivered || 0} delivered`, m.failed_runs ? `${m.failed_runs} failed or stopped print${m.failed_runs > 1 ? 's' : ''}` : ''].filter(Boolean).join(' · ');
  const all = r.orders || [], cancelled = all.filter(x => x.status === 'cancelled');
  const card = x => `<li data-order="${x.id}" class="${x.id === orderOpen ? 'on' : ''}">
      <div class="t">${esc(x.title || x.code)}</div>
      <div class="row between"><span class="dim small">${esc(x.customer?.name || '')}${x.customer?.name ? ' · ' : ''}${esc(x.code)}</span>
      <b class="${x.price_override == null && x.status === 'quote' ? 'dim' : ''}">${priceOf(x) ? inr(priceOf(x)) : '—'}</b></div></li>`;
  const cols = STAGES.map(([name, st]) => [name, all.filter(x => st.includes(x.status))]).filter(([n, xs]) => xs.length || n === 'To price');
  $('#co-board').innerHTML = cols.map(([name, xs]) => `<section class="co-col"><h3>${name} <span class="dim">${xs.length || ''}</span></h3>
    <ul>${xs.map(card).join('') || '<li class="empty dim small">Nothing here.</li>'}</ul></section>`).join('')
    + (showCancelled && cancelled.length ? `<section class="co-col muted"><h3>Cancelled <span class="dim">${cancelled.length}</span></h3><ul>${cancelled.map(card).join('')}</ul></section>` : '');
  $('#co-cancelled').hidden = !cancelled.length;
  $('#co-cancelled').textContent = showCancelled ? 'Hide cancelled' : `Show ${cancelled.length} cancelled`;
  if (orderOpen) openOrder(orderOpen);
};
$('#co-cancelled').addEventListener('click', () => { showCancelled = !showCancelled; loaders.company(); });
$('#co-board').addEventListener('click', e => { const li = e.target.closest('[data-order]'); if (li) { orderOpen = +li.dataset.order; openOrder(orderOpen); } });
const closeOrder = () => { orderOpen = null; $('#co-sheet').hidden = true; document.querySelectorAll('#co-board li.on').forEach(l => l.classList.remove('on')); };
$('#co-sheet').addEventListener('click', async e => {
  if (e.target.id === 'co-sheet' || e.target.closest('.x')) return closeOrder();
  const b = e.target.closest('[data-act]'); if (!b) return;
  const id = orderOpen, act = b.dataset.act;
  try {
    if (act === 'price') {
      const v = prompt('Price for this order (₹)'); if (!v) return;
      await api('/api/shop/order', {id, action: 'edit', price_override: +v.replace(/[^\d.]/g, '')});
    } else if (act === 'rename') {
      const v = prompt('Name this order', $('#co-order h1').textContent); if (!v) return;
      await api('/api/shop/order', {id, action: 'edit', title: v});
    } else if (act === 'pay') {
      const v = prompt('How much did they pay (₹)?', b.dataset.left || ''); if (!v) return;
      await api('/api/shop/order', {id, action: 'pay', amount: +v.replace(/[^\d.]/g, '')});
    } else if (act === 'ready') {
      await api('/api/shop/order', {id, action: 'edit', status: 'ready'});
    } else if (act === 'cancel' && !confirm('Cancel this order?')) return;
    else await api('/api/shop/order', {id, action: act});
    toast('Saved.'); loaders.company();
  } catch (x) { toast(x.message); }
});
addEventListener('keydown', e => { if (e.key === 'Escape' && !$('#co-sheet').hidden) closeOrder(); });
async function openOrder(id) {
  const o = await api('/api/shop/order?id=' + id).catch(() => null);
  const el = $('#co-order');
  $('#co-sheet').hidden = false;
  document.querySelectorAll('#co-board li').forEach(l => l.classList.toggle('on', +l.dataset.order === id));
  if (!o || o.error) { el.innerHTML = '<p class="dim">Not found.</p>'; return; }
  const q = o.quote || {}, price = priceOf(o), suggested = o.price_override == null;
  const printed = ['ready', 'delivered'].includes(o.status), spent = printed ? (o.spent || 0) - (o.lost || 0) : 0,
    cost = spent || q.manufacturing || 0, left = Math.max(0, (price || 0) - (o.paid || 0));
  const lines = q.lines || o.parts.map(p => ({name: p.name, qty: p.qty}));
  const sizes = Object.fromEntries(o.parts.map(p => [p.name, p.estimate?.size_mm]));
  const runs = (o.runs || []).length ? o.runs : [];
  const when = t => t ? new Date(t * 1000).toLocaleDateString([], {day: 'numeric', month: 'short'}) : '';
  const STATUS = {quote: 'To price', confirmed: 'Confirmed', printing: 'Printing', ready: 'Ready', delivered: 'Delivered', cancelled: 'Cancelled'};
  el.innerHTML = `<header><div><h1>${esc(o.title || o.code)}</h1>
      <p class="dim small">${esc(o.customer?.name || 'No customer')} · ${esc(o.code)} · ${when(o.created)}</p></div>
      <button class="x" aria-label="Close">×</button></header>
    <span class="tag st-${o.status}">${STATUS[o.status] || esc(o.status)}</span>
    <div class="co-money">
      <div><span>${suggested ? 'Suggested price' : 'Price'}</span><b>${price ? inr(price) : '—'}</b></div>
      <div><span>${spent ? 'Print cost' : 'Est. cost'}</span><b>${inr(cost)}</b></div>
      <div><span>Profit${o.lost ? ' (after losses)' : ''}</span><b class="${(price || 0) - cost - (o.lost || 0) < 0 ? 'bad' : 'good'}">${price ? inr(price - cost - (o.lost || 0)) : '—'}</b></div>
      ${o.paid ? `<div><span>Paid</span><b>${inr(o.paid)}</b></div>` : ''}
    </div>
    <h2>Parts</h2><ul class="co-parts">${lines.map(l => `<li><b>${l.qty || 1}×</b><span>${esc(l.name)}</span>
      <em class="dim small">${sizes[l.name] ? sizes[l.name].map(v => +v.toFixed(1)).join(' × ') + ' mm' : ''}</em>
      <em class="dim small">${l.grams ? Math.round(l.grams) + ' g · ' + l.hours.toFixed(1) + ' h' : ''}</em></li>`).join('')}</ul>
    ${o.lost ? `<p class="bad small">Lost ${inr(o.lost)} to failed prints.</p>` : ''}
    <div class="co-acts">
      ${['quote', 'confirmed'].includes(o.status) || suggested ? `<button class="primary" data-act="price">${suggested ? 'Set price' : 'Change price'}</button>` : ''}
      ${['quote', 'confirmed', 'printing'].includes(o.status) ? '<button data-act="ready">Printed</button>' : ''}
      ${o.status === 'ready' ? '<button class="primary" data-act="deliver">Delivered</button>' : ''}
      ${left && ['ready', 'delivered'].includes(o.status) ? `<button data-act="pay" data-left="${left}">Got paid</button>` : ''}
      <button data-act="rename">Rename</button>
      ${o.status !== 'cancelled' && o.status !== 'delivered' ? '<button class="danger" data-act="cancel">Cancel</button>' : ''}
    </div>
    ${o.notes && !/^Plate:/.test(o.notes) ? `<p class="dim small co-notes">${esc(o.notes)}</p>` : ''}`;
}

// --- orders (yours): parcels on their way ----------------------------------------------------------------------------
loaders.orders = async () => {
  const o = await api('/api/web/admin/overview').catch(e => (toast(e.message), {}));
  const STEPS = ['Ordered', 'Picked up', 'On the way', 'Out for delivery', 'Delivered'];
  $('#parcels').innerHTML = (o.parcels || []).map(p => {
    const n = p.steps || 6, step = p.step || 0, est = (p.expected || '').startsWith('est.');
    return `<article class="card parcel${p.delivered ? ' done' : ''}"><div class="row between"><div><div class="title">${esc((p.item || '').replace(/\s+for$/, '') || p.shop + ' order')}</div>
      <div class="dim small">${esc(p.shop)} · order #${esc(p.order)} · ${esc(p.courier)} ${esc(p.awb)}</div></div>
      <div class="eta"><span class="dim small">${p.delivered ? '' : est ? 'expected (estimate)' : 'expected'}</span><b>${p.delivered ? 'Delivered ✓' : esc((p.expected || '').replace('est. ', ''))}</b></div></div>
      <div class="track">${Array.from({length: n + 1}, (_, i) => `<i class="${i <= step ? 'on' : ''}"></i>`).join('')}</div>
      <div class="row between small"><span>${esc(p.status || '')}${p.where ? ' · ' + esc(p.where) : ''}${p.when ? ' · ' + new Date(p.when).toLocaleString([], {weekday: 'short', hour: 'numeric', minute: '2-digit'}) : ''}</span>
      <span class="dim">${STEPS.join(' → ')}</span></div></article>`;
  }).join('') || '<p class="dim">Nothing on its way. Shipping mails with a tracking number show up here.</p>';
};

// --- chat ----------------------------------------------------------------------------------------------------
function bubble(role, text, cls = '') {
  const d = document.createElement('div');
  d.className = `msg ${role} ${cls}`; d.textContent = text;
  $('#msgs').appendChild(d); $('#msgs').scrollTop = 1e9; return d;
}
loaders.chat = async () => {
  const r = await api('/api/web/chat').catch(() => ({messages: []}));
  $('#msgs').innerHTML = '';
  if (!r.messages.length) bubble('batsy', me?.owner ? 'Hi. Anything you can say to me out loud works here too.'
    : `Hi ${me?.name || ''}! Ask me anything. I can search the web, start a research (“research how bats navigate”) or remind you (“remind me at 6 pm to …”).`);
  r.messages.forEach(m => bubble(m.role, m.text));
  $('#ask-text').focus();
};
$('#ask').addEventListener('submit', async e => {
  e.preventDefault();
  const text = $('#ask-text').value.trim();
  if (!text) return;
  $('#ask-text').value = ''; grow();
  bubble('you', text);
  const wait = bubble('batsy', '…', 'wait');
  try { wait.textContent = (await api('/api/web/chat', {text}, 300000)).say || 'Done.'; }
  catch (x) { wait.textContent = x.message; }
  wait.classList.remove('wait');
});
const grow = () => { const t = $('#ask-text'); t.style.height = 'auto'; t.style.height = Math.min(160, t.scrollHeight) + 'px'; };
$('#ask-text').addEventListener('input', grow);
$('#ask-text').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('#ask').requestSubmit(); } });

// --- research ------------------------------------------------------------------------------------------------
let openId = null, researchTimer = null, clockTimer = null;
loaders.research = async arg => {
  if (arg) openId = +arg;
  const r = await api('/api/web/research').catch(() => ({research: []}));
  $('#r-list').innerHTML = r.research.map(x => `<li data-id="${x.id}" class="${x.id === openId ? 'on' : ''}"><i class="dot ${x.status}"></i><div>
    <div class="t">${esc(x.title)}</div><div class="m">${x.status === 'running' ? (x.ask ? 'Updating…' : 'Researching…') : x.status === 'failed' ? 'Didn’t work out' : ago(x.done || x.t)}${x.sources ? ' · ' + x.sources + ' sources' : ''}</div></div></li>`).join('')
    || '<li class="none">Nothing yet.</li>';
  if (openId && !r.research.some(x => x.id === openId)) openId = null;
  if (openId) openResearch(openId); else showBlank();
  clearTimeout(researchTimer);
  if (r.research.some(x => x.status === 'running')) researchTimer = setTimeout(() => !$('#research').hidden && loaders.research(), 8000);
};
$('#r-list').addEventListener('click', e => { const li = e.target.closest('li[data-id]'); if (li) location.hash = 'research/' + li.dataset.id; });
$('#r-new').addEventListener('submit', async e => {
  e.preventDefault();
  const topic = $('#r-topic').value.trim(); if (!topic) return;
  try { const r = await api('/api/web/research', {topic}); $('#r-topic').value = ''; location.hash = 'research/' + r.id; }
  catch (x) { toast(x.message); }
});
function showBlank() {
  clearInterval(clockTimer);
  $('#r-detail').innerHTML = `<div class="rs-blank"><h3>What do you want to know?</h3>
    <p>Type a question on the left. Batsy searches the web, reads the best sources and writes up what it finds, with a map of how the ideas connect. It takes a few minutes. Afterwards you can ask it to change or extend the report.</p></div>`;
}
const paras = t => String(t || '').split(/\n+/).filter(Boolean).map(p => `<p>${esc(p)}</p>`).join('');
async function openResearch(id) {
  clearInterval(clockTimer);
  const r = await api('/api/web/research?id=' + id).catch(() => null);
  if (openId !== id) return;
  const el = $('#r-detail');
  if (!r || r.error) { el.innerHTML = '<div class="rs-blank"><p>Not found.</p></div>'; return; }
  const d = r.data || {}, src = d.sources || [], del = '<button class="quiet" id="r-del">Delete</button>';
  const asked = r.ask ? `<p class="rs-note"><b>${r.status === 'running' ? 'Updating:' : 'Last change:'}</b> ${esc(r.ask)}</p>` : '';
  if (r.status === 'running') {
    el.innerHTML = `<div class="rs-head"><div><h1>${esc(d.title || r.topic)}</h1></div>${del}</div>${asked}
      <div class="running"><b>${r.ask ? 'Updating the report' : 'Researching'} · <span id="r-clock">0:00</span></b><div class="progress-line"><b></b></div>
      <span>Searching and reading sources. This page updates by itself${r.ask ? '; the current report stays until the new one is ready' : ''}.</span></div>`;
    const tick = () => { const c = $('#r-clock'); if (!c) return clearInterval(clockTimer); const s = Math.max(0, Math.round(Date.now() / 1000 - r.t));
      c.textContent = Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
    tick(); clockTimer = setInterval(tick, 1000);
  } else if (r.status !== 'done') {
    el.innerHTML = `<div class="rs-head"><div><h1>${esc(r.topic)}</h1></div>${del}</div><p class="rs-note warn">${esc(r.note)}</p>`;
  } else {
    const cite = ids => (ids || []).filter(i => src[i]).map(i => `<sup><a href="${esc(src[i].url)}" target="_blank" rel="noopener">[${i + 1}]</a></sup>`).join('');
    const list = a => (a || []).length ? `<ul class="rs-list">${a.map(q => `<li>${esc(q)}</li>`).join('')}</ul>` : '<p class="dim">None.</p>';
    el.innerHTML = `<div class="rs-head"><div><h1>${esc(d.title || r.topic)}</h1>
        <p class="meta">Updated ${ago(r.done || r.t)} · ${src.length} sources · ${(d.findings || []).length} findings</p></div>${del}</div>
      ${r.note ? `<p class="rs-note warn">${esc(r.note)}</p>` : ''}${asked}
      <form class="rs-ask" id="r-refine"><input id="r-ask" autocomplete="off" aria-label="Change or extend this research" placeholder="Ask for a change or add something, e.g. also cover mice">
        <button class="primary">Update</button></form>
      <section class="rs-sec"><h2>Summary</h2>${paras(d.summary)}</section>
      <section class="rs-sec"><h2>How it fits together</h2><div class="map" id="map">${(d.map?.nodes || []).length ? '' : '<div class="nomap"><p>This report has no concept map.</p><button class="primary" id="r-remap">Draw the map</button></div>'}</div></section>
      <section class="rs-sec"><h2>Findings</h2><ol class="rs-list">${(d.findings || []).map(f => `<li>${esc(f.text)}${cite(f.sources)}</li>`).join('')}</ol></section>
      <div class="rs-cols"><section class="rs-sec"><h2>Open questions</h2>${list(d.open_questions)}</section>
        <section class="rs-sec"><h2>Next steps</h2>${list(d.next_steps)}</section></div>
      <section class="rs-sec"><h2>Sources</h2><ol class="srcs">${src.map((s, i) => `<li><span class="n">${i + 1}</span><div>
        <a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title || s.url)}</a>${s.kind ? `<span class="k">${esc(s.kind)}</span>` : ''}
        ${s.note ? `<span class="note">${esc(s.note)}</span>` : ''}</div></li>`).join('')}</ol></section>`;
    $('#r-refine').onsubmit = async e => {
      e.preventDefault();
      const ask = $('#r-ask').value.trim(); if (!ask) return;
      try { await api('/api/web/research', {parent: id, ask}); loaders.research(); } catch (err) { toast(err.message); }
    };
    const rm = $('#r-remap');
    if (rm) rm.onclick = async () => {
      rm.disabled = true; rm.textContent = 'Drawing…';
      try { await api('/api/web/research', {action: 'remap', id}); } catch (err) { toast(err.message); }
      setTimeout(() => !$('#research').hidden && openResearch(id), 25000);
    };
    drawMap($('#map'), d.map || {nodes: [], edges: []});
  }
  $('#r-del').onclick = async () => {
    if (!confirm('Delete this research?')) return;
    await api('/api/web/research', {action: 'delete', id}); openId = null; location.hash = 'research';
  };
}

// The concept map: a small force layout in SVG, always fitted to the frame. Hover a node to see its links; drag to rearrange.
const KIND = {core: '#ffc20e', concept: '#6aa8ff', method: '#5bd38a', tool: '#c792ea', question: '#ff9a1f', source: '#8d95a5'};
const KIND_NAME = {core: 'Topic', concept: 'Idea', method: 'Method', tool: 'Tool', question: 'Open question', source: 'Source'};
function drawMap(host, map) {
  const W = 900, H = 520, NS = 'http://www.w3.org/2000/svg', el = (t, a = {}) => { const e = document.createElementNS(NS, t); for (const k in a) e.setAttribute(k, a[k]); return e; };
  const cut = s => { s = String(s || ''); return s.length > 30 ? s.slice(0, 29) + '…' : s; };
  const nodes = (map.nodes || []).slice(0, 24).map((n, i) => ({...n, label: String(n.label || n.id), x: W / 2 + Math.cos(i * 2.4) * (60 + i * 12),
    y: H / 2 + Math.sin(i * 2.4) * (50 + i * 9), vx: 0, vy: 0, r: n.kind === 'core' ? 14 : 6 + 2.5 * Math.min(3, n.weight || 1)}));
  if (!nodes.length) return;
  const byId = Object.fromEntries(nodes.map(n => [n.id, n]));
  const edges = (map.edges || []).filter(e => byId[e.a] && byId[e.b]);
  const core = nodes.find(n => n.kind === 'core') || nodes[0]; core.x = W / 2; core.y = H / 2;
  const svg = el('svg', {preserveAspectRatio: 'xMidYMid meet'});
  const gE = el('g'), gN = el('g'); svg.append(gE, gN);
  const eEls = edges.map(e => { const l = el('line', {class: 'edge'}), t = el('text', {class: 'edge-label'}); t.textContent = e.label || ''; gE.append(l, t); return [l, t]; });
  const adj = new Map(nodes.map(n => [n.id, new Set([n.id])])); edges.forEach(e => { adj.get(e.a).add(e.b); adj.get(e.b).add(e.a); });
  const vb = {x: 0, y: 0, w: W, h: H}; let heat = 1.6, raf = 0;
  const nEls = nodes.map(n => {
    const g = el('g', {class: 'node ' + (n.kind || 'concept')}), c = el('circle', {r: n.r, fill: KIND[n.kind] || KIND.concept}), t = el('text', {x: n.r + 6, y: 4.5});
    t.textContent = cut(n.label); const tt = el('title'); tt.textContent = n.label; g.append(c, t, tt); gN.appendChild(g);
    n.w = n.r + 10 + Math.min(30, n.label.length) * (n.kind === 'core' ? 9 : 6.6);
    g.addEventListener('pointerenter', () => hover(n)); g.addEventListener('pointerleave', () => hover(null));
    let drag = false;
    c.addEventListener('pointerdown', ev => { drag = true; n.fixed = true; c.setPointerCapture(ev.pointerId); kick(); });
    c.addEventListener('pointermove', ev => { if (!drag) return; const p = svg.createSVGPoint(); p.x = ev.clientX; p.y = ev.clientY;
      const q = p.matrixTransform(svg.getScreenCTM().inverse()); n.x = q.x; n.y = q.y; kick(); });
    c.addEventListener('pointerup', () => { drag = false; n.fixed = n === core ? n.fixed : false; kick(); });
    return g;
  });
  function hover(n) {
    host.classList.toggle('hov', !!n);
    nEls.forEach((g, i) => g.classList.toggle('hl', !!n && adj.get(n.id).has(nodes[i].id)));
    eEls.forEach(([l, t], i) => { const on = !!n && (edges[i].a === n.id || edges[i].b === n.id); l.classList.toggle('hl', on); t.classList.toggle('hl', on); });
  }
  host.appendChild(svg);
  const kinds = [...new Set(nodes.map(n => n.kind || 'concept'))];
  host.insertAdjacentHTML('afterend', `<div class="legend">${kinds.map(k => `<span><i style="background:${KIND[k] || KIND.concept}"></i>${KIND_NAME[k] || k}</span>`).join('')}</div>`);
  function kick() { heat = Math.max(heat, .8); raf ||= requestAnimationFrame(step); }
  function step() {
    raf = 0;
    for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
      const a = nodes[i], b = nodes[j]; let dx = (b.x - a.x) * .6, dy = b.y - a.y; const d2 = dx * dx + dy * dy + .01, d = Math.sqrt(d2);
      const f = Math.min(20, 9000 / d2); dx /= d; dy /= d; a.vx -= dx * f; a.vy -= dy * f; b.vx += dx * f; b.vy += dy * f;
    }
    for (const e of edges) { const a = byId[e.a], b = byId[e.b], dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1, f = (d - 130) * .015;
      a.vx += dx / d * f; a.vy += dy / d * f; b.vx -= dx / d * f; b.vy -= dy / d * f; }
    for (const n of nodes) {
      n.vx += (W / 2 - n.x) * .0016; n.vy += (H / 2 - n.y) * .0022;
      if (n.fixed || n === core && !n.moved) { n.vx = n.vy = 0; if (n === core && !n.fixed) { n.x = W / 2; n.y = H / 2; } }
      n.x += n.vx * heat; n.y += n.vy * heat; n.vx *= .6; n.vy *= .6;
    }
    edges.forEach((e, i) => { const a = byId[e.a], b = byId[e.b], [l, t] = eEls[i];
      l.setAttribute('x1', a.x); l.setAttribute('y1', a.y); l.setAttribute('x2', b.x); l.setAttribute('y2', b.y);
      t.setAttribute('x', (a.x + b.x) / 2); t.setAttribute('y', (a.y + b.y) / 2 - 3); });
    nodes.forEach((n, i) => nEls[i].setAttribute('transform', `translate(${n.x},${n.y})`));
    // fit the frame to everything, labels included, easing so it never jumps
    let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    for (const n of nodes) { x0 = Math.min(x0, n.x - n.r); y0 = Math.min(y0, n.y - n.r); x1 = Math.max(x1, n.x + n.w); y1 = Math.max(y1, n.y + n.r); }
    const pad = 24, tw = x1 - x0 + 2 * pad, th = y1 - y0 + 2 * pad, ar = host.clientWidth / Math.max(1, host.clientHeight);
    let w = Math.max(tw, th * ar), h = w / ar; const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
    const k = heat > .05 ? .18 : 1;   // settled: snap exactly
    vb.x += (cx - w / 2 - vb.x) * k; vb.y += (cy - h / 2 - vb.y) * k; vb.w += (w - vb.w) * k; vb.h += (h - vb.h) * k;
    svg.setAttribute('viewBox', `${vb.x} ${vb.y} ${vb.w} ${vb.h}`);
    heat *= .985;
    if (heat > .03) raf = requestAnimationFrame(step);
  }
  step(); kick();
}

// --- brain (a friend's own) -----------------------------------------------------------------------------------------
loaders.brain = async () => {
  const b = await api('/api/web/brain').catch(x => ({error: x.message}));
  if (b.error) return toast(b.error);
  $('#brain-instr').value = b.instructions || '';
  $('#brain-mem').value = (b.memories || []).join('\n');
  $('#brain-note').textContent = `${(b.memories || []).length} of ${b.max_memories} things remembered.`;
};
$('#brain-form').addEventListener('submit', async e => {
  e.preventDefault();
  const r = await api('/api/web/brain', {instructions: $('#brain-instr').value, memories: $('#brain-mem').value})
    .catch(x => ({error: x.message}));
  if (r.error) return toast(r.error);
  toast('Saved'); loaders.brain();
});

// --- reminders ----------------------------------------------------------------------------------------------------
loaders.reminders = async () => {
  const r = await api('/api/web/reminders').catch(() => ({reminders: []}));
  const now = Date.now() / 1000;
  $('#rem-list').innerHTML = r.reminders.map(x => `<li><div class="grow"><div class="title">${esc(x.text)}</div>
    <div class="dim small">${x.fired || x.due < now ? 'done · ' : ''}${esc(x.when)}</div></div>
    <button class="x" data-del="${x.id}" aria-label="Delete">×</button></li>`).join('') || '<li class="dim">No reminders.</li>';
  $('#push-note').innerHTML = me?.owner ? 'Your reminders also go through Batsy as usual.'
    : 'Reminders pop up as notifications in this browser. <button id="push-on">Turn on notifications</button>';
  const b = $('#push-on'); if (b) b.onclick = enablePush;
};
$('#rem-new').addEventListener('submit', async e => {
  e.preventDefault();
  const text = $('#rem-text').value.trim(); if (!text) return;
  const r = await api('/api/web/reminders', {text}).catch(x => ({error: x.message}));
  if (r.error) return toast(r.error);
  $('#rem-text').value = ''; toast('Okay, ' + r.when); loaders.reminders();
});
$('#rem-list').addEventListener('click', async e => {
  const b = e.target.closest('[data-del]'); if (!b) return;
  await api('/api/web/reminders', {action: 'delete', id: +b.dataset.del}); loaders.reminders();
});
async function enablePush() {
  try {
    if (!('serviceWorker' in navigator) || !('PushManager' in window)) throw new Error('This browser can’t do notifications here (it needs HTTPS or the Batsy app).');
    const reg = await navigator.serviceWorker.register('/web/sw.js', {scope: '/web/'});
    if (await Notification.requestPermission() !== 'granted') throw new Error('Notifications were blocked.');
    const key = me.push_key; const raw = atob(key.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - key.length % 4) % 4));
    const sub = await reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: Uint8Array.from(raw, c => c.charCodeAt(0))});
    await api('/api/web/push', {sub: sub.toJSON()}); toast('Notifications on.');
  } catch (x) { toast(x.message); }
}

// --- files ----------------------------------------------------------------------------------------------------
loaders.files = async (arg) => {
  const r = await api('/api/web/files').catch(() => ({files: []}));
  const only = (arg || '').split(',').filter(Boolean);  // "#files/12,13,14": the files Batsy just opened for you
  if (only.length) r.files = r.files.filter(f => only.includes(String(f.id)));
  $('#files-note').textContent = me?.owner ? 'Everything people have sent you. Click one to preview it.' : 'Files you’ve sent to Batsy.';
  const ICON = {model: '🧊', pdf: '📄', text: '📝', image: '🖼', other: '📦'};
  $('#file-list').innerHTML = r.files.map(f => `<li data-file="${f.id}" data-show="${f.show}" data-name="${esc(f.name)}" class="${f.missing ? '' : 'previewable'}">
    <div class="thumb">${!f.missing && ['image', 'model', 'pdf'].includes(f.show)
      ? `<img loading="lazy" src="/api/web/files/thumb?id=${f.id}" alt="" onerror="this.replaceWith(Object.assign(document.createElement('span'),{textContent:'${ICON[f.show] || '📦'}'}))">`
      : `<span>${ICON[f.show] || '📦'}</span>`}</div>
    <div class="grow"><div class="title">${esc(f.name)}</div>
    <div class="dim small">${ago(f.t)} · ${bytes(f.size)}${me?.owner && f.sender ? ' · from ' + esc(f.sender) : ''}${f.missing ? ' · moved' : ''}</div></div>
    ${f.missing ? '' : `<a class="btn" href="/api/web/files/raw?id=${f.id}" download>Download</a>`}</li>`).join('')
    || '<li class="dim">No files yet.</li>';
  if (only.length) $('#file-list').insertAdjacentHTML('beforeend', '<li class="dim"><a href="#files">Show all files</a></li>');
  if (only.length === 1) $('#file-list li.previewable')?.click();
};
// click a file: a big preview (a photo, a PDF, the 3D model to spin around, or the text)
$('#file-list').addEventListener('click', e => {
  if (e.target.closest('a')) return;  // (Download)
  const li = e.target.closest('li.previewable'); if (!li) return;
  const id = li.dataset.file, show = li.dataset.show, name = li.dataset.name;
  const raw = `/api/web/files/raw?id=${id}&inline=1`;
  const body = show === 'image' ? `<img src="${raw}" alt="">`
    : show === 'pdf' ? `<iframe src="${raw}" title="${esc(name)}"></iframe>`
    : show === 'model' ? `<iframe src="/app/model.html?src=${encodeURIComponent('/api/web/files/model?id=' + id)}" title="${esc(name)}"></iframe>`
    : show === 'text' ? `<iframe class="txt" src="${raw}" title="${esc(name)}"></iframe>`
    : `<p class="dim">No preview for this kind of file.</p>`;
  $('#preview .pv-name').textContent = name;
  $('#preview .pv-dl').href = `/api/web/files/raw?id=${id}`;
  $('#preview .pv-body').innerHTML = body;
  $('#preview').hidden = false;
});
const closePreview = () => { $('#preview').hidden = true; $('#preview .pv-body').innerHTML = ''; };
$('#preview').addEventListener('click', e => { if (e.target.id === 'preview' || e.target.closest('.pv-x')) closePreview(); });
addEventListener('keydown', e => { if (e.key === 'Escape' && !$('#preview').hidden) closePreview(); });

// --- remote (you only) --------------------------------------------------------------------------------------------------
loaders.remote = async () => {
  const s = await api('/api/web/remote').catch(x => ({error: x.message}));
  if (s.error) return toast(s.error);
  $('#rm-up').textContent = 'Running for ' + dur(s.uptime_s) + (s.pending?.length ? ` · ${s.pending.length} question(s) waiting on Live` : '');
  const rc = s.claude_rc || {};
  $('#rc-state').textContent = !s.claude ? 'Claude Code isn’t installed on the laptop.' : !rc.installed ? 'Not set up yet: press Start.'
    : `Service: ${rc.state}`;
  $('#rc-link').hidden = !rc.link; if (rc.link) $('#rc-link').href = rc.link;
  const checks = [['Tailscale SSH (a terminal from anywhere)', s.tailscale_ssh], ['Collect files sent over Tailscale', s.operator],
    ['Keeps running with nobody logged in', s.linger], ['Comes back by itself after a reboot', s.autologin],
    ['Claude Remote Control', rc.state === 'active']];
  $('#setup').innerHTML = checks.map(([t, ok]) => `<li class="${ok ? 'ok' : ''}">${t}</li>`).join('');
  $('#self-state').textContent = [s.voice_muted ? 'Voice muted' : `Voice on (${s.volume}%)`,
    s.mic_muted ? 'not listening' : 'listening'].join(' · ');
  if (!$('#out').textContent) runAct('log');
};
document.querySelectorAll('#remote [data-self]').forEach(b => b.addEventListener('click', async () => {
  b.disabled = true;
  try { toast((await api('/api/web/remote', {action: 'self', what: b.dataset.self}, 30000)).say); loaders.remote(); }
  catch (x) { toast(x.message); } finally { b.disabled = false; }
}));
async function runAct(act, btn) {
  if (['restart', 'update'].includes(act) && !confirm(act === 'update' ? 'Pull the latest code and restart Batsy?' : 'Restart Batsy?')) return;
  if (btn) btn.disabled = true;
  try {
    const src = $('#log-src').value;
    const r = await api('/api/web/remote', {action: act, ...(act === 'log' ? {source: src, lines: 300} : {})}, 180000);
    if (r.text != null) { $('#out-title').textContent = act === 'doctor' ? 'Doctor' : $('#log-src').selectedOptions[0].text;
      $('#out').textContent = r.text;
      if (act === 'log') $('#out').scrollTop = 1e9; }
    toast(r.say);
    if (act.startsWith('rc_')) setTimeout(loaders.remote, 2500);
  } catch (x) { toast(x.message); } finally { if (btn) btn.disabled = false; }
}
document.querySelectorAll('#remote [data-act]').forEach(b => b.addEventListener('click', () => runAct(b.dataset.act, b)));
$('#log-src').addEventListener('change', () => runAct('log'));
$('#pc-setup').addEventListener('submit', async e => {
  e.preventDefault();
  const pass = $('#pc-pass').value; if (!pass) return;
  const b = e.target.querySelector('button'); b.disabled = true; b.textContent = 'Setting up…';
  try {
    const r = await api('/api/web/remote', {action: 'pc_setup', password: pass}, 900000);
    $('#out-title').textContent = 'PC setup'; $('#out').textContent = r.text || r.say; toast(r.say);
  } catch (x) { toast(x.message); }
  finally { $('#pc-pass').value = ''; b.disabled = false; b.textContent = 'Set up the PC'; }
});

// --- start ------------------------------------------------------------------------------------------------------------
(async () => {
  try { me = await api('/api/web/me'); }
  catch (e) {
    document.querySelector('main').innerHTML = `<div class="card narrow" style="margin:60px auto"><h2>Batsy</h2><p>${esc(e.message)}</p></div>`;
    $('#me').textContent = ''; return;
  }
  $('#me').textContent = me.name;
  document.querySelectorAll('.owner-only').forEach(x => x.hidden = !me.owner);
  buildDock();
  if (me.owner) everything().catch(() => {});
  if (!me.owner) $('#chat-hint').textContent = 'Batsy searches the web for you. It can’t see anything on Jonathan’s computers.';
  show();
  if (me.owner) ensureToken().catch(() => {});
  setInterval(() => {
    if (document.hidden) return;
    if (!$('#live').hidden) loaders.live();
    else if (!$('#printer').hidden) loaders.printer();
  }, 4000);
})();

// Gmail sign-in from anywhere (Remote tab): Google's page opens here; its localhost address is pasted back
$('#gm-start')?.addEventListener('click', async () => {
  const win = window.open('', '_blank');  // opened in the tap itself, or Safari blocks it
  try {
    const j = await api('/api/web/admin/gmail', {});
    if (win) win.location = j.url; else location.href = j.url;
    $('#gm-msg').textContent = 'Signed in? Paste the address of the page that did not load.';
  } catch (e) { win?.close(); $('#gm-msg').textContent = e.message; }
});
$('#gm-finish')?.addEventListener('click', async () => {
  const url = $('#gm-url').value.trim();
  if (!url) return toast('Paste the localhost address first');
  $('#gm-msg').textContent = 'Connecting…';
  try {
    const j = await api('/api/web/admin/gmail', {url}, 60000);
    $('#gm-msg').textContent = j.say || j.error || 'Done';
    $('#gm-url').value = '';
  } catch (e) { $('#gm-msg').textContent = e.message; }
});

// =====================================================================================================================
// The dock, the launcher (Ctrl/Cmd K), the page headers, and the sections that list everything else
// =====================================================================================================================
const I = {  // icons (24x24, stroke)
  live: 'M22 12h-4l-3 9L9 3l-3 9H2', printer: 'M6 9V2h12v7M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2M6 14h12v8H6z',
  company: 'M3 3v18h18M18 17V9M13 17V5M8 17v-3', orders: 'M16.5 9.4 7.5 4.21M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16zM3.27 6.96 12 12.01l8.73-5.05M12 22.08V12',
  customers: 'M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M23 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75',
  radar: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20M12 18a6 6 0 1 0 0-12 6 6 0 0 0 0 12M12 14a2 2 0 1 0 0-4 2 2 0 0 0 0 4',
  leads: 'M23 6l-9.5 9.5-5-5L1 18M17 6h6v6', followups: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20M12 6v6l4 2',
  chat: 'M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z', research: 'M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16M21 21l-4.35-4.35',
  reminders: 'M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9M13.73 21a2 2 0 0 1-3.46 0', files: 'M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z',
  team: 'M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z', activity: 'M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01',
  remote: 'M4 17l6-6-6-6M12 19h8', brain: 'M12 5a3 3 0 1 0-5.99.13 4 4 0 0 0-2.53 5.77 4 4 0 0 0 .56 6.59A4 4 0 1 0 12 18zM12 5a3 3 0 1 1 5.99.13 4 4 0 0 1 2.53 5.77 4 4 0 0 1-.56 6.59A4 4 0 1 1 12 18zM12 5v13', bulb: 'M9 18h6M10 22h4M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.3 1 2.3h6c0-1 .4-1.8 1-2.3A7 7 0 0 0 12 2z', speaker: 'M11 5 6 9H2v6h4l5 4zM15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14', mic: 'M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3zM19 10v2a7 7 0 0 1-14 0v-2M12 19v4', moon: 'M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z', stop: 'M6 6h12v12H6z', all: 'M3 3h7v7H3zM14 3h7v7h-7zM14 14h7v7h-7zM3 14h7v7H3z',
};
// id, name, what it holds, tile colours, who (0 everyone, 1 you only, 2 friends only), group
const DOCK = [
  ['live', 'Live', 'Batsy, the printer, music, machines, what is coming up', ['#ffd24a', '#ff9a1f'], 0, 0],
  ['printer', 'Printer', 'Controls, camera, filament, slices, presets', ['#ff9a1f', '#ff5c4d'], 1, 0],
  ['company', 'Company', 'Profit, the queue, every order and its money', ['#5bd38a', '#1f9d6b'], 1, 0],
  ['orders', 'Parcels', 'Parcels on their way, from your mails and the courier', ['#6aa8ff', '#3d6bff'], 1, 0],
  ['customers', 'Customers', 'Everyone who ordered, what they spent', ['#c792ea', '#8a5cf0'], 1, 0],
  ['radar', 'Hackathons', 'The radar: best events, the watch list, deadlines and prizes', ['#ff6bb0', '#ff3d7f'], 1, 1],
  ['leads', 'Leads', 'People and businesses Batsy found for DreamForge', ['#5fe0d0', '#18a99a'], 1, 1],
  ['followups', 'Follow-ups', 'Who Batsy is chasing in the team group', ['#ffb35c', '#f06a1a'], 1, 1],
  ['chat', 'Chat', 'Talk to Batsy', ['#6aa8ff', '#5a7dff'], 0, 2],
  ['research', 'Research', 'Deep research with a map of how it fits together', ['#9aa7ff', '#6a5cff'], 0, 2],
  ['reminders', 'Reminders', 'Everything Batsy will remind you of', ['#ffd24a', '#f5a000'], 0, 2],
  ['brain', 'Brain', 'What Batsy knows about you, and how it answers you', ['#ff9ad5', '#c45cf0'], 2, 2],
  ['files', 'Files', 'Files Batsy kept, with previews', ['#8fb4ff', '#4a78d8'], 0, 2],
  ['team', 'Team & money', 'Team, partner split, expenses', ['#74e0a0', '#2fa36a'], 1, 3],
  ['activity', 'Activity', 'Everything Batsy did, newest first', ['#b4bccb', '#6b7384'], 1, 3],
  ['remote', 'Remote', 'Restart, logs, Gmail, Claude remote control, setup', ['#ff7a6b', '#d63a2f'], 1, 3],
];
const svg = (k, c = '') => `<svg viewBox="0 0 24 24" class="ic ${c}" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${I[k]}"/></svg>`;
const dockItems = () => DOCK.filter(d => !d[4] || (d[4] === 2 ? !me?.owner : me?.owner));
const badges = {};

function buildDock() {
  const nav = $('#tabs'); let g = null, h = '';
  for (const [id, name, , [c1, c2], , grp] of dockItems()) {
    if (g !== null && grp !== g) h += '<i class="sep"></i>';
    g = grp;
    h += `<a href="#${id}" data-tab="${id}" data-name="${esc(name)}" style="--c1:${c1};--c2:${c2}"><span class="tile">${svg(id)}</span><b class="badge" hidden></b></a>`;
  }
  h += `<i class="sep"></i><a href="#" data-launch="1" data-name="Everything (Ctrl K)" style="--c1:#3a4152;--c2:#1c212c"><span class="tile">${svg('all')}</span></a>`;
  nav.innerHTML = h;
  const tip = $('#tip'), items = [...nav.querySelectorAll('a')];
  let raf = 0, mx = null;
  const fine = matchMedia('(hover:hover) and (pointer:fine)').matches;
  const frame = () => {
    raf = 0;
    for (const a of items) {
      const r = a.getBoundingClientRect(), d = mx == null ? 999 : Math.abs(mx - (r.left + r.width / 2));
      const s = mx == null ? 1 : 1 + 0.28 * Math.max(0, 1 - d / 110) ** 2;
      a.style.setProperty('--s', s.toFixed(3));
    }
  };
  if (fine) {
    nav.addEventListener('pointermove', e => { mx = e.clientX; raf ||= requestAnimationFrame(frame); });
    nav.addEventListener('pointerleave', () => { mx = null; raf ||= requestAnimationFrame(frame); tip.hidden = true; });
    nav.addEventListener('pointerover', e => {
      const a = e.target.closest('a'); if (!a) return;
      tip.textContent = a.dataset.name; tip.hidden = false;
      const r = a.getBoundingClientRect(); tip.style.left = (r.left + r.width / 2) + 'px'; tip.style.bottom = (innerHeight - r.top + 14) + 'px';
    });
  }
  nav.addEventListener('click', e => { const a = e.target.closest('a[data-launch]'); if (a) { e.preventDefault(); kOpen(); } });
}
function setBadge(id, n) {
  const b = $(`#tabs a[data-tab="${id}"] .badge`); if (!b) return;
  b.hidden = !n; b.textContent = n > 9 ? '9+' : n;
}

// page headers: the big title and what the page holds
function pageHead(name) {
  const sec = document.getElementById(name), d = DOCK.find(x => x[0] === name); if (!sec || !d) return;
  document.title = d[1] + ' · Batsy';
  if (sec.querySelector(':scope > .page-head')) return;
  const h = document.createElement('div'); h.className = 'page-head';
  h.style.cssText = `--c1:${d[3][0]};--c2:${d[3][1]}`;
  h.innerHTML = `<span class="tile">${svg(name)}</span><div><h1>${esc(d[1])}</h1><p>${esc(d[2])}</p></div><div class="ph-tools"></div>`;
  sec.prepend(h);
}

// the clock, and the launcher
setInterval(() => { const c = $('#clock'); if (c) c.textContent = new Date().toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}); }, 1000);
let kSel = 0, kRows = [];
function kRender() {
  const q = $('#k-in').value.trim().toLowerCase();
  const rows = dockItems().filter(d => !q || (d[1] + ' ' + d[2]).toLowerCase().includes(q)).map(d => ({id: d[0], name: d[1], sub: d[2], c: d[3]}));
  if ($('#k-in').value.trim()) rows.push({ask: $('#k-in').value.trim(), name: 'Ask Batsy', sub: '“' + $('#k-in').value.trim() + '”', c: ['#ffd24a', '#ff9a1f']});
  kRows = rows; kSel = Math.min(kSel, Math.max(0, rows.length - 1));
  $('#k-list').innerHTML = rows.map((r, i) => `<li data-i="${i}" class="${i === kSel ? 'on' : ''}" style="--c1:${r.c[0]};--c2:${r.c[1]}"><span class="tile">${svg(r.id || 'chat')}</span>
    <div><b>${esc(r.name)}</b><span class="dim small">${esc(r.sub)}</span></div></li>`).join('') || '<li class="dim">Nothing matches.</li>';
}
function kOpen() { $('#kpal').hidden = false; $('#k-in').value = ''; kSel = 0; kRender(); $('#k-in').focus(); }
function kClose() { $('#kpal').hidden = true; }
function kGo(i) {
  const r = kRows[i]; if (!r) return; kClose();
  if (r.ask) { location.hash = '#chat'; setTimeout(() => { $('#ask-text').value = r.ask; $('#ask').requestSubmit(); }, 150); }
  else location.hash = '#' + r.id;
}
$('#open-k').addEventListener('click', kOpen);
$('#k-in').addEventListener('input', () => { kSel = 0; kRender(); });
$('#k-list').addEventListener('click', e => { const li = e.target.closest('li[data-i]'); if (li) kGo(+li.dataset.i); });
$('#kpal').addEventListener('click', e => { if (e.target.id === 'kpal') kClose(); });
addEventListener('keydown', e => {
  const inField = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName);
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); $('#kpal').hidden ? kOpen() : kClose(); return; }
  if (e.key === '/' && !inField && $('#kpal').hidden) { e.preventDefault(); kOpen(); return; }
  if ($('#kpal').hidden) return;
  if (e.key === 'Escape') kClose();
  else if (e.key === 'ArrowDown') { e.preventDefault(); kSel = (kSel + 1) % Math.max(1, kRows.length); kRender(); $('#k-list .on')?.scrollIntoView({block: 'nearest'}); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); kSel = (kSel - 1 + kRows.length) % Math.max(1, kRows.length); kRender(); $('#k-list .on')?.scrollIntoView({block: 'nearest'}); }
  else if (e.key === 'Enter') { e.preventDefault(); kGo(kSel); }
});

// skip a repaint when nothing changed (the polled panels were rebuilt every 4 s, which made the page stutter)
for (const id of ['machines', 'b-busy', 'confirms', 'p-body', 'runway', 'controls', 'm-body', 'pr-body', 'fil-body', 'slices', 'history', 'presets', 'psettings', 'glance']) {
  const el = document.getElementById(id); if (!el) continue;
  const d = Object.getOwnPropertyDescriptor(Element.prototype, 'innerHTML');
  Object.defineProperty(el, 'innerHTML', {configurable: true, get() { return d.get.call(el); }, set(v) { if (el._h !== v) { el._h = v; d.set.call(el, v); } }});
}

// --- everything else: one call, many sections ----------------------------------------------------------------
let every = null, everyAt = 0;
async function everything(force) {
  if (!force && every && Date.now() - everyAt < 20000) return every;
  every = await api('/api/web/admin/everything', null, 30000); everyAt = Date.now();
  setBadge('followups', (every.followups || []).length);
  return every;
}
const when = t => t ? new Date(t * 1000).toLocaleString([], {day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit'}) : '';
const dmy = s => /^\d{4}-\d\d-\d\d$/.test(s || '') ? s.split('-').reverse().join('-') : (s || '');
const daysTo = s => { const t = Date.parse(s); return isNaN(t) ? null : Math.ceil((t - Date.now()) / 864e5); };
const empty = t => `<p class="empty-card dim">${esc(t)}</p>`;
const stat = (label, v, cls = '', href = '') => `<${href ? `a href="${href}"` : 'div'} class="stat ${cls}"><span>${esc(label)}</span><b>${esc(v)}</b></${href ? 'a' : 'div'}>`;
function mount(sec, html, after) {
  const el = $('#' + sec + '-body'); if (el._h !== html) { el._h = html; el.innerHTML = html; } after?.(el);
}
async function listLoader(sec, render) {
  let e; try { e = await everything(); } catch (x) { mount(sec, empty(x.message)); return; }
  render(e);
}

loaders.radar = () => listLoader('radar', e => {
  const q = ($('#radar-q')?.value || '').toLowerCase(), rows = (e.hackathons || []).filter(h => !q || JSON.stringify(h).toLowerCase().includes(q));
  const card = h => { const d = daysTo(h.deadline);
    return `<article class="card hk ${h.queued ? 'queued' : ''}"><div class="row between"><b class="title">${esc(h.name)}</b>${h.queued ? '<span class="tag good">watching</span>' : ''}</div>
      <div class="dim small">${esc(h.organiser || h.source || '')}${h.field ? ' · ' + esc(h.field) : ''}</div>
      <div class="chips2">${h.prize ? `<span>🏆 ${esc(h.prize)}</span>` : ''}${h.deadline ? `<span class="${d != null && d <= 7 ? 'hot' : ''}">⏳ ${esc(dmy(h.deadline))}${d != null ? ` · ${d}d` : ''}</span>` : ''}${h.mode ? `<span>${esc(h.mode)}</span>` : ''}${h.travel ? `<span>✈ ${esc(h.travel)}</span>` : ''}</div>
      ${h.link ? `<a class="btn small-btn" href="${esc(h.link)}" target="_blank" rel="noopener">Open</a>` : ''}</article>`; };
  mount('radar', `<div class="stats">${stat('On the radar', (e.hackathons || []).length)}${stat('Watching', (e.queued || []).length, 'good')}${stat('Closing within 7 days', (e.hackathons || []).filter(h => { const d = daysTo(h.deadline); return d != null && d >= 0 && d <= 7; }).length, 'bad')}</div>
    ${(e.queued || []).length ? `<h3 class="sub">Watch list</h3><div class="grid">${e.queued.map(card).join('')}</div>` : ''}
    <div class="row between"><h3 class="sub">Best right now</h3><input id="radar-q" class="finder" placeholder="Filter: hardware, India, prize…" value="${esc($('#radar-q')?.value || '')}"></div>
    <div class="grid">${rows.map(card).join('') || empty('Nothing matches.')}</div>`, el => { const i = el.querySelector('#radar-q');
      if (i && !i._b) { i._b = 1; i.addEventListener('input', () => { const p = i.selectionStart; loaders.radar(); setTimeout(() => { const n = $('#radar-q'); n.focus(); n.setSelectionRange(p, p); }); }); } });
});
loaders.leads = () => listLoader('leads', e => {
  const st = e.lead_stats || {}, rows = e.leads || [];
  mount('leads', `<div class="stats">${Object.entries(st).map(([k, v]) => stat(k, v)).join('') || stat('Leads', 0)}</div>
    <div class="grid" style="margin-top:14px">${rows.map(l => `<article class="card"><div class="row between"><b class="title">${esc(l.name)}</b><span class="tag">${esc(l.status)}</span></div>
      <div class="dim small">${esc([l.handle, l.kind, l.city].filter(Boolean).join(' · '))}</div>
      ${l.why ? `<p class="small">${esc(l.why)}</p>` : ''}${l.draft ? `<details><summary class="dim small">Drafted message</summary><p class="small">${esc(l.draft)}</p></details>` : ''}</article>`).join('') || empty('No leads yet.')}</div>`);
});
loaders.followups = () => listLoader('followups', e => {
  const rows = e.followups || [];
  mount('followups', rows.length ? `<ul class="items">${rows.map(f => `<li><span class="av">${esc((f.name || '?')[0])}</span><div class="grow"><b>${esc(f.name)}</b>
    <div class="dim small">${esc(f.what)}</div></div><div class="eta2"><span class="tag ${f.state === 'asked' ? 'running' : ''}">${f.state === 'asked' ? 'asked · waiting for a reply' : 'texts ' + esc(when(f.due))}</span>
    <span class="dim small">${f.grp === 'finest' ? "World's Finest" : 'DreamForge group'}</span></div></li>`).join('')}</ul>` : empty('Nobody is being chased. Say “@batsy remind Rehaan to … at 6pm” in the group.'));
});
loaders.customers = () => listLoader('customers', e => {
  const rows = e.customers || [], total = rows.reduce((a, c) => a + (c.spent || 0), 0);
  mount('customers', `<div class="stats">${stat('Customers', rows.length)}${stat('Delivered so far', inr(total), 'good')}${stat('Repeat customers', rows.filter(c => c.orders > 1).length)}</div>
    <div class="grid" style="margin-top:14px">${rows.map(c => `<article class="card"><div class="row between"><b class="title">${esc(c.name)}</b><b class="amt">${inr(c.spent || 0)}</b></div>
      <div class="dim small">${c.orders} order${c.orders === 1 ? '' : 's'}${c.phone ? ' · ' + esc(c.phone) : ''}${c.email ? ' · ' + esc(c.email) : ''}</div></article>`).join('') || empty('No customers yet.')}</div>`);
});
loaders.team = () => listLoader('team', e => {
  const p = e.partners || {}, ex = e.expenses || [], list = a => (a || []).map(x => `<span class="pill">${esc(x)}</span>`).join('');
  mount('team', `<div class="grid"><article class="card"><h2>Team</h2><ul class="items">${(e.staff || []).map(s => `<li><span class="av">${esc((s.name || '?')[0])}</span><div class="grow"><b>${esc(s.name)}</b><div class="dim small">${esc(s.login)}</div></div><span class="tag">${esc(s.role)}</span></li>`).join('') || '<li class="dim">No team yet.</li>'}</ul></article>
    <article class="card"><h2>Partner split</h2><p class="dim small">Cost shared by</p><div class="pills">${list(p.cost)}</div><p class="dim small" style="margin-top:14px">Profit shared by</p><div class="pills">${list(p.profit)}</div>
      <p class="small dim" style="margin-top:14px">Edit it in PrintDesk Pro → Colour &amp; invoices.</p></article>
    <article class="card wide"><h2>Recent expenses</h2><ul class="lines">${ex.map(x => `<li><span>${esc(x.category)}${x.note ? ' · ' + esc(x.note) : ''} <em class="dim small">${esc(when(x.t))}</em></span><b>${inr(x.amount)}</b></li>`).join('') || '<li class="dim">Nothing logged.</li>'}</ul></article></div>`);
});
loaders.activity = () => listLoader('activity', e => {
  const ev = e.events || [];
  mount('activity', ev.length ? `<ol class="timeline">${ev.map(x => `<li><i></i><div><b>${esc(x.kind)}</b> <span class="dim small">${esc(x.who || '')} · ${esc(when(x.t))}</span><p class="small">${esc(x.text)}</p></div></li>`).join('')}</ol>` : empty('Nothing yet.'));
});

// the strip on Live: what needs you, in one look, each a link
async function glance() {
  const g = $('#glance');
  if (!me?.owner) { g.innerHTML = ''; return; }
  let e; try { e = await everything(); } catch { return; }
  const hot = (e.hackathons || []).filter(h => { const d = daysTo(h.deadline); return d != null && d >= 0 && d <= 7; });
  const asks = $('#confirms')?.children.length || 0, chase = (e.followups || []).length;
  const rows = [[asks, 'question' + (asks === 1 ? '' : 's') + ' waiting for your yes/no', '', 'hot'], [chase, 'follow-up' + (chase === 1 ? '' : 's') + ' being chased', '#followups', ''],
    [hot.length, 'hackathon' + (hot.length === 1 ? '' : 's') + ' closing within a week', '#radar', 'hot'], [(e.leads || []).filter(l => l.status === 'drafted' || l.status === 'found').length, 'leads to look at', '#leads', ''],
    [(e.queued || []).length, 'on the hackathon watch list', '#radar', '']].filter(r => r[0]);
  g.innerHTML = rows.map(([n, t, href, cls]) => `<a class="at ${cls}" href="${href || '#live'}"><b>${n}</b><span>${t}</span></a>`).join('') || '<p class="dim">All clear.</p>';
}
const _live = loaders.live; loaders.live = async function () { await _live(); glance(); setBadge('live', $('#confirms')?.children.length || 0); };
setInterval(() => { if (!document.hidden && me?.owner) everything(true).catch(() => {}); }, 60000);

// the Bluetooth LED lamp: a switch, a colour, brightness, speed and its ~110 built-in effects
function lampCard(l) {
  const hex = '#' + (l.rgb || [255, 0, 0]).map(v => v.toString(16).padStart(2, '0')).join('');
  const opts = Array.from({length: l.max_effect}, (_, i) => `<option value="${i + 1}" ${l.mode === i + 1 ? 'selected' : ''}>Effect ${i + 1}</option>`).join('');
  const f = (name, body) => `<label class="lf"><span>${name}</span>${body}</label>`;
  return `<div class="lamp-panel">
    <div class="lp-head"><b>LED lamp</b>
      <button type="button" class="q ${l.on ? 'on' : ''}" data-lamp="${l.on ? 'off' : 'on'}" aria-pressed="${!!l.on}">${svg('bulb')}<span>${l.on ? 'On' : 'Off'}</span></button></div>
    <div class="lp-grid">
      ${f('Colour', `<input type="color" data-lamp-in="colour" value="${hex}">`)}
      ${f('Brightness', `<input type="range" min="1" max="100" value="${l.level || 100}" data-lamp-in="level">`)}
      ${f('Speed', `<input type="range" min="1" max="100" value="${l.speed || 50}" data-lamp-in="speed">`)}
      ${f('Mood', `<select data-lamp-in="scene"><option value="">${l.ambient ? (l.scene ? 'Mood…' : 'Slow colour drift') : 'Choose…'}</option><option value="ambient">Slow colour drift</option>${(l.scenes || []).map(s => `<option value="${s}" ${l.scene === s ? 'selected' : ''}>${s[0].toUpperCase() + s.slice(1)}</option>`).join('')}</select>`)}
      ${f('Effect', `<select data-lamp-in="effect"><option value="">Built-in effects…</option>${opts}</select>`)}
    </div>
  </div>`;
}
async function lampDo(what, value) {
  try { const r = await api('/api/web/remote', {action: 'lamp', what, value}, 40000); if (!r.ok) toast(r.say); } catch (x) { toast(x.message); }
}
$('#c-controls').addEventListener('change', e => {
  const i = e.target.closest('[data-lamp-in]'); if (!i) return;
  if (!i.value) return;
  if (i.dataset.lampIn === 'scene') return lampDo(i.value === 'ambient' ? 'ambient' : 'scene', i.value);
  lampDo(i.dataset.lampIn, i.value);
});

// the switches: light, voice, microphone, volume (they used to hide in Remote)
function controls(c) {
  if (!c) return; $('#c-controls').hidden = false;
  const t = (id, icon, label, on, sub) => `<button type="button" class="q ${on ? 'on' : ''}" data-sw="${id}" aria-pressed="${!!on}" title="${label}: ${sub}">${svg(icon)}<span>${label}</span><i>${sub}</i></button>`;
  const a = (attr, icon, label) => `<button type="button" class="q" ${attr} title="${label}">${svg(icon)}<span>${label}</span></button>`;
  $('#controls').innerHTML = [
    c.has_light ? t('light', 'bulb', 'Light', c.light, c.light == null ? '?' : c.light ? 'on' : 'off') : '',
    c.has_printer_light ? t('plight', 'bulb', 'Printer light', c.printer_light, c.printer_light == null ? '?' : c.printer_light ? 'on' : 'off') : '',
    t('voice', 'speaker', 'Voice', !c.voice_muted, c.voice_muted ? 'muted' : 'on'),
    t('mic', 'mic', 'Listening', !c.mic_muted, c.mic_muted ? 'off' : 'on'),
    `<span class="q vol" title="Volume"><button type="button" data-vol="quieter" aria-label="Quieter">−</button><span>${c.volume}%</span><button type="button" data-vol="louder" aria-label="Louder">+</button></span>`,
    c.has_light ? a('data-night="1"', 'moon', 'Night mode') : '', a('data-stop="1"', 'stop', 'Stop talking'),
    c.lamp ? lampCard(c.lamp) : '',
  ].join('');
}
$('#c-controls').addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.dataset.lamp) { b.disabled = true; await lampDo(b.dataset.lamp); b.disabled = false; return loaders.live(); }
  let body;
  if (b.dataset.sw === 'light') body = {action: 'light', what: b.classList.contains('on') ? 'off' : 'on'};
  else if (b.dataset.sw === 'plight') body = {action: 'light', which: 'printer', what: b.classList.contains('on') ? 'off' : 'on'};
  else if (b.dataset.sw === 'voice') body = {action: 'self', what: b.classList.contains('on') ? 'mute' : 'unmute'};
  else if (b.dataset.sw === 'mic') body = {action: 'self', what: b.classList.contains('on') ? 'mic_off' : 'mic_on'};
  else if (b.dataset.vol) body = {action: 'self', what: b.dataset.vol};
  else if (b.dataset.night) body = {action: 'light', what: 'night'};
  else if (b.dataset.stop) body = {action: 'stop'};
  else return;
  if (b.dataset.sw) b.classList.toggle('on');  // shows at once; the real state is read back below
  b.disabled = true;
  try { toast((await api('/api/web/remote', body, 30000)).say); } catch (x) { toast(x.message); }
  finally { b.disabled = false; loaders.live(); }
});

// --- the hologram: the print as a skeleton that fills in with light as each layer prints, turning slowly ---------------
const holo = {fromTop: false, tilt: 0.44, tiltAt: 0, shape: null, key: '', polled: 0, layer: null, layers: 0, shown: 0, target: 0, busy: false, done: false, paused: false, pct: '', loading: false, last: 0};
async function holoSync(p) {
  if (!me?.owner || !p) return;
  const active = p.printing || p.paused;
  if (Date.now() - holo.polled < (active ? 3000 : 30000)) return;   // idle: the last finished print stays on show
  holo.polled = Date.now();
  let m; try { m = await api('/api/web/admin/printshape'); } catch { return; }
  if (!m || !m.key) { if (!active) { holo.shape = null; holo.layer = null; } return; }
  if (m.key !== holo.key && !holo.loading && !m.building) {
    holo.loading = true;
    try { const f = await api('/api/web/admin/printshape/full', null, 60000); if (f.shape) { holoLoad(f.shape); holo.key = f.key; } } catch {} finally { holo.loading = false; }
  }
  holo.done = m.state === 'done';
  if (m.tilt != null && Date.now() - holo.tiltAt > 8000) { holo.tilt = m.tilt * Math.PI / 180; const sl = $('#holo-tilt'); if (sl) { sl.value = m.tilt; $('#holo-deg').textContent = Math.round(m.tilt) + '°'; } }
  if (m.layer != null) { holo.layer = m.layer; holo.layers = m.layers; holo.target = m.state === 'done' ? m.layers : m.layer; }
}
function holoLoad(s) {
  const raw = atob(s.segs), buf = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) buf[i] = raw.charCodeAt(i);
  const q = new Int16Array(buf.buffer), k = 1 / s.scale, n = q.length / 4, v = new Float32Array(q.length);
  for (let i = 0; i < q.length; i++) v[i] = q[i] * k;
  const [x0, x1, y0, y1, , z1] = s.bbox;
  let at = 0; const rings = s.ring_len.map((len, i) => { const r = {from: at, to: at + len, layer: s.ring_layer[i], z: s.ring_z[i]}; at += len; return r; });
  holo.shape = {v, rings, cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, zc: z1 / 2, ext: Math.max(x1 - x0, y1 - y0, z1), rad: Math.hypot(x1 - x0, y1 - y0) / 2, layers: s.layers, z1};
  holo.layers = s.layers; holo.shown = Math.min(holo.shown, s.layers);
}
function holoFrame(t) {
  requestAnimationFrame(holoFrame);
  const cv = $('#holo'); if (!cv || $('#live').hidden || document.hidden || t - holo.last < 33) return;
  holo.last = t;
  const css = cv.clientWidth || 240, dpr = Math.min(2, devicePixelRatio || 1);
  if (cv.width !== css * dpr) { cv.width = css * dpr; cv.height = css * dpr; }
  const c = cv.getContext('2d'); c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, css, css);
  const S = holo.shape; if (!S) return;
  const th = t / 1000 * 0.2, tilt = holo.tilt, ct = Math.cos(th), st = Math.sin(th), cp = Math.cos(tilt), sp = Math.sin(tilt);
  holo.shown += (holo.target - holo.shown) * 0.06;   // the model fills in smoothly, not in jumps
  const cur = holo.shown, v = S.v, k = css * 0.76 / S.ext, X = css / 2, Y = css * 0.48, N = S.rings.length;
  const P = (x, y, z) => { const a = x - S.cx, b = y - S.cy, h = z - S.zc, xr = a * ct - b * st, yr = a * st + b * ct; return [X + xr * k, Y - (h * cp + yr * sp) * k]; };
  const trace = (r, dy) => { c.beginPath(); let px = NaN, py = NaN;
    for (let i = r.from * 4; i < r.to * 4; i += 4) { const [ax, ay] = P(v[i], v[i + 1], r.z), [bx, by] = P(v[i + 2], v[i + 3], r.z);
      if (ax !== px || ay !== py) c.moveTo(ax, ay + dy); c.lineTo(bx, by + dy); px = bx; py = by; } c.closePath(); };
  let edge = -1;   // the slab at the front of the fill: where the model is being built right now
  const stride = Math.max(1, Math.round(N / 80));   // the skeleton: crisp wire rings, not every layer
  for (let n = 0; n < N; n++) {   // bottom to top: each slab covers the one below, so the filled part reads as a solid body
    const r = S.rings[n], on = holo.fromTop ? r.layer >= S.layers - cur : r.layer <= cur, f = n / Math.max(1, N - 1);
    const gap = n ? Math.max(1, (r.z - S.rings[n - 1].z) * cp * k) : 2;
    if (on) {
      if (edge < 0 || !holo.fromTop) edge = n;
      trace(r, gap); c.fillStyle = `rgb(${Math.round(120 + 40 * f)},${Math.round(62 + 26 * f)},12)`; c.fill('evenodd');
      trace(r, 0); c.fillStyle = `rgb(${Math.round(240 + 15 * f)},${Math.round(150 + 50 * f)},${Math.round(30 + 40 * f)})`; c.fill('evenodd');
    } else if (n % stride === 0) {   // not built yet: the blue skeleton of the model
      trace(r, 0); c.strokeStyle = 'rgba(120,200,255,.55)'; c.lineWidth = 1; c.stroke();
    }
  }
  if (edge >= 0 && holo.busy && !holo.done) {   // the layer being printed right now glows white-hot
    const r = S.rings[edge]; trace(r, 0); c.fillStyle = holo.paused ? 'rgba(255,170,60,.95)' : 'rgba(255,248,215,.95)'; c.fill('evenodd');
    c.save(); c.globalCompositeOperation = 'lighter'; c.strokeStyle = 'rgba(255,200,90,.6)'; c.lineWidth = 3; c.stroke(); c.restore();
  }
}
requestAnimationFrame(holoFrame);

// the angle slider: drag until it looks right; the cockpit follows (one setting for every screen)
let tiltT;
$('#holo-tilt')?.addEventListener('input', e => {
  const deg = +e.target.value; holo.tilt = deg * Math.PI / 180; holo.tiltAt = Date.now(); $('#holo-deg').textContent = deg + '°';
  clearTimeout(tiltT); tiltT = setTimeout(() => api('/api/web/admin/holo', {tilt: deg}).catch(() => {}), 300);
});

// Instagram sign-in from any device: the browser runs on the workstation, this page shows it and sends clicks and typing
let igT = null, igOn = false;
async function igCall(body) {
  try {
    const r = await api('/api/web/admin/igsignin', body); igOn = !!r.running;
    $('#ig-shot').hidden = !r.shot; $('#ig-keys').hidden = !igOn;
    if (r.shot) { $('#ig-shot').src = 'data:image/jpeg;base64,' + r.shot; }
    $('#ig-state').textContent = igOn ? '· open' : (r.signed_in ? '· signed in' : '');
    if (!igOn) { clearInterval(igT); igT = null; }
    return r;
  } catch (e) { $('#ig-state').textContent = '· ' + (e.message || 'offline'); }
}
$('#ig-go')?.addEventListener('click', async () => { await igCall({cmd: 'start'}); clearInterval(igT); igT = setInterval(() => igCall({cmd: 'shot'}), 1500); });
$('#ig-close')?.addEventListener('click', () => igCall({cmd: 'stop'}));
$('#ig-shot')?.addEventListener('click', e => {
  const im = e.target, r = im.getBoundingClientRect();
  igCall({cmd: 'click', x: Math.round((e.clientX - r.left) * 1280 / r.width), y: Math.round((e.clientY - r.top) * 900 / r.height)});
});
$('#ig-type')?.addEventListener('click', () => { const t = $('#ig-text'); if (t.value) { igCall({cmd: 'type', text: t.value}); t.value = ''; } });
$('#ig-tab')?.addEventListener('click', () => igCall({cmd: 'key', key: 'Tab'}));
$('#ig-enter')?.addEventListener('click', () => igCall({cmd: 'key', key: 'Enter'}));
$('#ig-text')?.addEventListener('keydown', e => { if (e.key === 'Enter') $('#ig-type').click(); });
$('#ig-pw')?.addEventListener('change', e => { $('#ig-text').type = e.target.checked ? 'password' : 'text'; });
