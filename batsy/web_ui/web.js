// Batsy on the web (batsy/web.py). Nobody signs in: Tailscale tells Batsy who you are. The phone app's token (same
// origin, saved by /app) also counts, so the Batsy app's browser is "you" even over the USB cable.
'use strict';
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'})[c]);
let token = (() => { try { return JSON.parse(localStorage.getItem('token')) || ''; } catch { return ''; } })();
const OWNER_TABS = ['remote', 'printer', 'company', 'orders'];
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
  const name = document.getElementById(tab) && (!OWNER_TABS.includes(tab) || me?.owner) ? tab : 'live';
  document.querySelectorAll('.tab').forEach(s => s.hidden = s.id !== name);
  document.querySelectorAll('#tabs a').forEach(a => a.classList.toggle('on', a.dataset.tab === name));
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
  if (me?.owner) { music(s.spotify); claude(s.claude); }
  $('#machines').innerHTML = (s.machines || []).map(machine).join('');
  if (me?.owner) liveExtras();
};
// yours: what's coming up (two weeks) and what you're keeping track of
async function liveExtras() {
  if (Date.now() - (liveExtras.at || 0) < 30000) return;  // these change slowly
  liveExtras.at = Date.now();
  const o = await api('/api/web/admin/overview').catch(() => null);
  if (!o) return;
  $('#c-coming').hidden = $('#c-track').hidden = false;
  $('#coming').innerHTML = (o.coming || []).map(c => `<li class="${c.done ? 'done' : ''}"><span>${esc(c.text)}</span><b>${esc(c.when)}</b></li>`).join('')
    || '<li class="dim">Nothing coming up.</li>';
  $('#track').innerHTML = (o.tracking || []).map(t => t.kind === 'project' ? `<div class="trk"><div class="grow"><b>${esc(t.name)}</b>
      <div class="dim small">Next: ${esc(t.next_step || 'all done')}</div>
      <div class="meter2"><b style="width:${t.total ? 100 * t.done / t.total : 0}%;background:var(--signal)"></b></div></div>
      <div class="big">${t.done}/${t.total}</div></div>` : `<div class="trk"><div><b>${esc(t.name)}</b>
      <div class="dim small">${t.round ? esc(t.round.what) + ' · ' + esc(t.round.when) : 'No deadline found yet'}${t.end && (!t.round || t.end.when !== t.round.when)
        ? ' · ends ' + esc(t.end.when.slice(0, 10)) : ''}${t.repo ? ' · ' + esc(t.repo.name.split('/').pop()) + ' ' + (t.repo.today || 0) + ' commits today' : ''}</div></div>
      <div class="big">${t.left_s == null ? '' : t.left_s <= 0 ? 'now' : t.left_s < 86400 ? Math.round(t.left_s / 3600) + 'h' : Math.floor(t.left_s / 86400) + 'd'}</div></div>`).join('')
    || '<p class="dim">Nothing tracked. Say “keep track of …”.</p>';
}
function printer(p) {
  const el = $('#p-body');
  if (!p) { el.innerHTML = '<span class="dim">No printer connected.</span>'; return; }
  if (!p.connected) { el.innerHTML = '<span class="dim">Printer off or unplugged.</span>'; return; }
  const temps = `<dl class="kv"><dt>Nozzle</dt><dd>${p.hotend != null ? Math.round(p.hotend) : '–'}°${p.hotend_target ? ' / ' + p.hotend_target + '°' : ''}</dd>
    <dt>Bed</dt><dd>${p.bed != null ? Math.round(p.bed) : '–'}°${p.bed_target ? ' / ' + p.bed_target + '°' : ''}</dd></dl>`;
  if (p.printing || p.paused) {
    const pct = Math.round(p.progress || 0);
    el.innerHTML = `<div class="big">${pct}%</div><div class="bar"><b style="width:${pct}%"></b></div>
      <div class="dim">${p.paused ? 'Paused' : p.remaining_s ? dur(p.remaining_s) + ' left' : 'Printing'}${p.job ? ' · ' + esc(p.job) : ''}</div>${temps}`;
  } else {
    el.innerHTML = `<div>${p.done ? '✓ Finished' + (p.job ? ': ' + esc(p.job) : '') : p.error ? '⚠ ' + esc(p.error) : 'Idle'}</div>${temps}`;
  }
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
function machine(m) {
  if (!m.online) return `<article class="card"><h2>${esc(m.name)}</h2><p class="dim">${m.online === false ? 'Off or asleep' : 'Checking…'}</p></article>`;
  const meter = (label, v) => `<div class="meter"><span>${label}</span><i><b style="width:${Math.min(100, v || 0)}%" class="${v >= 90 ? 'full' : v >= 75 ? 'warn' : ''}"></b></i><em>${v == null ? '–' : Math.round(v) + '%'}</em></div>`;
  const extra = [m.temp ? m.temp + '°C' : '', m.battery != null ? m.battery + '%' + (m.charging ? ' ⚡' : ' battery') : '',
    m.gpu ? 'GPU ' + Math.round(m.gpu.util) + '%' : '', m.disk_free_gb != null ? m.disk_free_gb + ' GB free' : ''].filter(Boolean).join(' · ');
  return `<article class="card"><h2>${esc(m.name)}</h2>${meter('CPU', m.cpu)}${meter('RAM', m.ram)}<p class="dim small">${esc(extra)}</p></article>`;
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
    $('#cur-info').innerHTML = cur.title ? `<div class="title">${esc(cur.title)}</div><div class="dim">${esc(cur.time || '')}${cur.grams ? ' · ' + Math.round(cur.grams) + ' g' : ''}${cur.metres ? ' · ' + cur.metres + ' m' : ''}</div>` : 'Nothing sliced yet.';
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
let openId = null, researchTimer = null;
loaders.research = async arg => {
  if (arg) openId = +arg;
  const r = await api('/api/web/research').catch(() => ({research: []}));
  $('#r-list').innerHTML = r.research.map(x => `<li data-id="${x.id}" class="${x.id === openId ? 'on' : ''}"><div class="grow">
    <div class="title">${esc(x.title)}</div><div class="dim small">${ago(x.t)}${x.sources ? ' · ' + x.sources + ' sources' : ''}</div></div>
    <span class="tag ${x.status}">${x.status === 'running' ? 'researching' : x.status}</span></li>`).join('')
    || '<li class="dim">Nothing yet.</li>';
  if (openId) openResearch(openId);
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
async function openResearch(id) {
  const r = await api('/api/web/research?id=' + id).catch(() => null);
  const el = $('#r-detail');
  if (!r || r.error) { el.innerHTML = '<p class="empty dim">Not found.</p>'; return; }
  const del = `<button class="danger" id="r-del">Delete</button>`;
  if (r.status !== 'done') {
    el.innerHTML = `<div class="r-head"><h1>${esc(r.topic)}</h1>${del}</div>
      ${r.status === 'running' ? `<div class="progress-line"><b></b></div><p class="dim">Searching and reading sources since ${ago(r.t)}. This page updates by itself.</p>`
        : `<p class="dim">${esc(r.note)}</p>`}`;
  } else {
    const d = r.data, src = d.sources || [];
    const cite = ids => (ids || []).filter(i => src[i]).map(i => `<sup><a href="${esc(src[i].url)}" target="_blank" rel="noopener">[${i + 1}]</a></sup>`).join('');
    el.innerHTML = `<div class="r-head"><h1>${esc(d.title || r.topic)}</h1>${del}</div>
      <p class="dim small">Researched ${ago(r.done || r.t)} · ${src.length} sources · drag the map around</p>
      <div class="map" id="map"></div>
      <div class="card summary"><h2>Summary</h2>${String(d.summary || '').split(/\n+/).map(p => `<p>${esc(p)}</p>`).join('')}</div>
      <div class="r-cols" style="margin-top:14px">
        <div class="card"><h2>Findings</h2><ol class="findings">${(d.findings || []).map(f => `<li>${esc(f.text)}${cite(f.sources)}</li>`).join('')}</ol></div>
        <div class="card"><h2>Open questions</h2><ul class="findings">${(d.open_questions || []).map(q => `<li>${esc(q)}</li>`).join('')}</ul>
          <h2 style="margin-top:16px">Next steps</h2><ul class="findings">${(d.next_steps || []).map(q => `<li>${esc(q)}</li>`).join('')}</ul></div>
      </div>
      <div class="card" style="margin-top:14px"><h2>Sources</h2><ol class="sources">${src.map((s, i) =>
        `<li>[${i + 1}] <a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title || s.url)}</a> <span class="tag">${esc(s.kind || '')}</span>
         <span class="note">${esc(s.note || '')}</span></li>`).join('')}</ol></div>`;
    drawMap($('#map'), d.map || {nodes: [], edges: []});
  }
  $('#r-del').onclick = async () => {
    if (!confirm('Delete this research?')) return;
    await api('/api/web/research', {action: 'delete', id}); openId = null; location.hash = 'research';
    $('#r-detail').innerHTML = '<p class="empty dim">Deleted.</p>';
  };
}

// The concept map: a small force layout in SVG. Core in the middle, ideas around it, drag to rearrange.
const KIND = {core: '#ffc20e', concept: '#6aa8ff', method: '#5bd38a', tool: '#c792ea', question: '#ff9a1f', source: '#8d95a5'};
function drawMap(host, map) {
  const W = host.clientWidth, H = host.clientHeight;
  const nodes = (map.nodes || []).slice(0, 60).map((n, i) => ({...n, x: W / 2 + Math.cos(i * 2.4) * (40 + i * 8),
    y: H / 2 + Math.sin(i * 2.4) * (40 + i * 6), vx: 0, vy: 0, r: n.kind === 'core' ? 16 : 6 + 3 * (n.weight || 1)}));
  const byId = Object.fromEntries(nodes.map(n => [n.id, n]));
  const edges = (map.edges || []).filter(e => byId[e.a] && byId[e.b]);
  const core = nodes.find(n => n.kind === 'core'); if (core) { core.x = W / 2; core.y = H / 2; }
  const NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  const gE = document.createElementNS(NS, 'g'), gN = document.createElementNS(NS, 'g');
  svg.append(gE, gN);
  const eEls = edges.map(e => {
    const l = document.createElementNS(NS, 'line'); l.setAttribute('class', 'edge'); gE.appendChild(l);
    const t = document.createElementNS(NS, 'text'); t.setAttribute('class', 'edge-label'); t.textContent = e.label || ''; gE.appendChild(t);
    return [l, t];
  });
  const nEls = nodes.map(n => {
    const g = document.createElementNS(NS, 'g'); g.setAttribute('class', 'node ' + (n.kind || 'concept'));
    const c = document.createElementNS(NS, 'circle'); c.setAttribute('r', n.r); c.setAttribute('fill', KIND[n.kind] || KIND.concept);
    const t = document.createElementNS(NS, 'text'); t.setAttribute('x', n.r + 5); t.setAttribute('y', 4); t.textContent = n.label;
    g.append(c, t); gN.appendChild(g);
    let drag = false;
    c.addEventListener('pointerdown', ev => { drag = true; n.fixed = true; c.setPointerCapture(ev.pointerId); kick(); });
    c.addEventListener('pointermove', ev => { if (!drag) return; const b = svg.getBoundingClientRect();
      n.x = (ev.clientX - b.left) * W / b.width; n.y = (ev.clientY - b.top) * H / b.height; kick(); });
    c.addEventListener('pointerup', () => { drag = false; });
    return g;
  });
  host.innerHTML = ''; host.appendChild(svg);
  const legend = document.createElement('div'); legend.className = 'legend';
  legend.innerHTML = Object.entries(KIND).filter(([k]) => nodes.some(n => (n.kind || 'concept') === k))
    .map(([k, c]) => `<span><i style="background:${c}"></i>${k}</span>`).join('');
  host.appendChild(legend);

  let heat = 1, raf = 0;
  function kick() { heat = Math.max(heat, .6); if (!raf) raf = requestAnimationFrame(step); }
  function step() {
    raf = 0;
    for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {  // keep apart
      const a = nodes[i], b = nodes[j]; let dx = b.x - a.x, dy = b.y - a.y, d2 = dx * dx + dy * dy + .01;
      const f = 1400 / d2, d = Math.sqrt(d2); dx /= d; dy /= d;
      a.vx -= dx * f; a.vy -= dy * f; b.vx += dx * f; b.vy += dy * f;
    }
    for (const e of edges) {  // linked ideas pull together
      const a = byId[e.a], b = byId[e.b]; const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1;
      const f = (d - 90) * .02; a.vx += dx / d * f; a.vy += dy / d * f; b.vx -= dx / d * f; b.vy -= dy / d * f;
    }
    for (const n of nodes) {
      n.vx += (W / 2 - n.x) * .002; n.vy += (H / 2 - n.y) * .002;  // gently toward the middle
      if (n.fixed || n.kind === 'core' && !n.moved) { n.vx = n.vy = 0; if (n.kind === 'core' && !n.fixed) { n.x = W / 2; n.y = H / 2; } }
      n.x = Math.max(n.r + 4, Math.min(W - n.r - 80, n.x + n.vx * heat)); n.y = Math.max(n.r + 4, Math.min(H - n.r - 4, n.y + n.vy * heat));
      n.vx *= .6; n.vy *= .6;
    }
    edges.forEach((e, i) => { const a = byId[e.a], b = byId[e.b]; const [l, t] = eEls[i];
      l.setAttribute('x1', a.x); l.setAttribute('y1', a.y); l.setAttribute('x2', b.x); l.setAttribute('y2', b.y);
      t.setAttribute('x', (a.x + b.x) / 2); t.setAttribute('y', (a.y + b.y) / 2); });
    nodes.forEach((n, i) => nEls[i].setAttribute('transform', `translate(${n.x},${n.y})`));
    heat *= .985;
    if (heat > .02) raf = requestAnimationFrame(step);
  }
  kick();
}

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
