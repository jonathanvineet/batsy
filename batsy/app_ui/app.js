'use strict';
// Batsy's app (phone and website): the core, Home and Chat. The other screens are in screens.js.
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = t => String(t ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
};
const I = {
  moon: '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',  // icons: one stroke style
  home: '<path d="M3 11l9-8 9 8M5 10v10h5v-6h4v6h5V10"/>', chat: '<path d="M4 5h16v11H9l-5 4z"/>',
  print: '<path d="M7 9V3h10v6M7 17H4v-7h16v7h-3M7 14h10v7H7z"/>', company: '<path d="M3 8h18v12H3zM9 8V4h6v4M3 13h18"/>',
  calls: '<path d="M5 3h4l2 5-3 2a12 12 0 0 0 6 6l2-3 5 2v4a2 2 0 0 1-2 2A17 17 0 0 1 3 5a2 2 0 0 1 2-2z"/>',
  files: '<path d="M3 6h7l2 3h9v11H3z"/>', settings: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"/>',
  more: '<circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/>',
  mic: '<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>', send: '<path d="M4 12l16-8-6 16-3-7z"/>',
  play: '<path d="M7 4l13 8-13 8z"/>', pause: '<path d="M8 4v16M16 4v16"/>', next: '<path d="M5 4l10 8-10 8zM19 4v16"/>',
  prev: '<path d="M19 4L9 12l10 8zM5 4v16"/>', stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>', check: '<path d="M4 12l5 5L20 6"/>', search: '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4-4"/>',
  mute: '<path d="M4 9h4l5-4v14l-5-4H4zM17 9l4 6M21 9l-4 6"/>', sound: '<path d="M4 9h4l5-4v14l-5-4H4zM16 9a4 4 0 0 1 0 6"/>',
  bulb: '<path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-4 10c1 1 1 2 1 3h6c0-1 0-2 1-3a6 6 0 0 0-4-10z"/>',
  voice: '<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0"/>', kb: '<rect x="3" y="6" width="18" height="12" rx="2"/><path d="M7 10h.01M11 10h.01M15 10h.01M7 14h10"/>',
  phone: '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>', globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
  brain: '<rect x="4" y="8" width="16" height="11" rx="3"/><path d="M12 3v5M9 13h.01M15 13h.01"/>',
  research: '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>',
  bot: '<rect x="4" y="8" width="16" height="11" rx="3"/><path d="M12 3v5M9 13h.01M15 13h.01"/>',
};
const LOGO = 'M12,15.6c-0.4,-1.3 -1.2,-2.1 -2.4,-2.2c-0.6,-1.5 -2.1,-2.3 -3.9,-1.9c0.5,-1.2 0.2,-2.6 -0.8,-3.6C3.3,8.6 1.9,9.9 1,11.6c1.5,-0.4 2.8,0 3.6,1.1c1.3,-0.5 2.8,0 3.4,1.3c1.4,0 2.6,0.8 3,2.2l0.5,0.6l0.5,-0.6c0.4,-1.4 1.6,-2.2 3,-2.2c0.6,-1.3 2.1,-1.8 3.4,-1.3c0.8,-1.1 2.1,-1.5 3.6,-1.1c-0.9,-1.7 -2.3,-3 -4.1,-3.7c-1,1 -1.3,2.4 -0.8,3.6c-1.8,-0.4 -3.3,0.4 -3.9,1.9c-0.4,0 -0.8,0.1 -1.1,0.3l-0.2,-1.3l-0.5,0.6l-0.5,-0.6l-0.2,1.3C12.8,13.5 12.4,13.4 12,13.4z';
const batFill = (pct, id) => `<svg class="batfill" viewBox="0 0 24 24" role="img" aria-label="${pct} percent"><defs><clipPath id="bf${id}"><path d="${LOGO}"/></clipPath></defs><path d="${LOGO}" fill="rgba(255,194,14,.12)" stroke="rgba(255,194,14,.55)" stroke-width=".35"/><g clip-path="url(#bf${id})"><rect x="-2" y="-2" width="28" height="28" fill="#ffc20e" style="transform:translateY(${100 - pct}%);transition:transform .8s ease"/></g></svg>`;
const askBtns = a => a.free ? `<form class="free" data-free="${a.id}"><label class="sr" for="fa${a.id}">Your answer</label><input id="fa${a.id}" type="text" placeholder="Your answer…" autocomplete="off"><button class="btn primary small" type="submit">Send</button></form>` : `<div class="row"><button class="btn good grow" data-ans="${a.id}" data-yes="1">Yes</button><button class="btn grow" data-ans="${a.id}" data-yes="0">No</button></div>`;
const ico = (n, cls = '') => `<svg viewBox="0 0 24 24" aria-hidden="true" ${cls ? `class="${cls}"` : ''}>${I[n] || ''}</svg>`;

// --- small helpers -------------------------------------------------------------------------------------------------
const pad = n => String(n).padStart(2, '0');
const clock = t => new Date(t * 1000).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'});
const dayName = t => {
  const d = new Date(t * 1000), n = new Date(), y = new Date(Date.now() - 864e5);
  return d.toDateString() === n.toDateString() ? 'Today' : d.toDateString() === y.toDateString() ? 'Yesterday'
    : d.toLocaleDateString([], {weekday: 'long', day: 'numeric', month: 'long'});
};
const ago = t => { const s = Math.max(0, Date.now() / 1000 - t); return s < 90 ? 'just now' : s < 5400 ? Math.round(s / 60) + ' min ago' : s < 129600 ? Math.round(s / 3600) + ' h ago' : Math.round(s / 86400) + ' days ago'; };
const dur = s => { s = Math.max(0, Math.round(s)); const h = Math.floor(s / 3600), m = Math.round(s % 3600 / 60); return h ? `${h} h ${m} min` : `${m} min`; };
const inr = n => (n < 0 ? '−₹' : '₹') + Math.abs(Math.round(n || 0)).toLocaleString('en-IN');
const when = (iso) => { const d = new Date(String(iso).replace(' ', 'T')); return d.toLocaleDateString([], {weekday: 'short', day: 'numeric', month: 'short'}) + (String(iso).length > 10 ? ', ' + d.toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}) : ''); };
const nice = t => String(t || '').replace(/\b[a-z]/g, c => c.toUpperCase());
const mb = n => n > 1e6 ? (n / 1e6).toFixed(1) + ' MB' : Math.round(n / 1e3) + ' KB';
let toastT;
function toast(text) { const t = $('#toast'); t.textContent = text; t.hidden = false; clearTimeout(toastT); toastT = setTimeout(() => t.hidden = true, 3800); }

// --- a sheet (dialogs and details) ------------------------------------------------------------------------------------
let sheetBack = null;
function sheet(html, onclose) {
  sheetBack = document.activeElement;
  $('#sheet').innerHTML = html; $('#sheetbg').hidden = false; $('#sheet').focus();
  $('#sheetbg').onclick = e => { if (e.target.id === 'sheetbg') closeSheet(); };
  $('#sheet').onkeydown = e => { if (e.key === 'Escape') closeSheet(); };
  $('#sheet').onclose = onclose;
  return $('#sheet');
}
function closeSheet() { $('#sheetbg').hidden = true; const f = $('#sheet').onclose; $('#sheet').onclose = null; if (f) f(); if (sheetBack && sheetBack.focus) sheetBack.focus(); }
function confirmSheet(title, text, yes = 'Yes', danger = false) {
  return new Promise(res => {
    const s = sheet(`<h2>${esc(title)}</h2><p class="dim" style="margin:8px 0 18px">${esc(text)}</p>
      <div class="row wrap"><button class="btn ${danger ? 'danger' : 'primary'} grow" data-y>${esc(yes)}</button><button class="btn grow" data-n>Cancel</button></div>`, () => res(false));
    $('[data-y]', s).onclick = () => { s.onclose = null; closeSheet(); res(true); };
    $('[data-n]', s).onclick = () => closeSheet();
  });
}

// --- talking to Batsy: one token, whichever way you arrived ---------------------------------------------------------------
let token = store.get('token', '');
async function rawGet(path) { return fetch(path, {headers: {Authorization: 'Bearer ' + token}}); }
async function api(path, body, timeout = 15000) {
  if (!token) throw new Error('Not paired');
  const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), timeout);
  try {
    const r = await fetch(path, {method: body ? 'POST' : 'GET', signal: ctl.signal,
      headers: {Authorization: 'Bearer ' + token, ...(body ? {'Content-Type': 'application/json'} : {})}, body: body ? JSON.stringify(body) : undefined});
    if (r.status === 401) { token = ''; store.set('token', ''); startAuth('Batsy doesn’t know this device any more.'); throw new Error('Not paired'); }
    if (!r.ok) { const j = await r.clone().json().catch(() => ({})); throw Object.assign(new Error(j.say || j.error || 'HTTP ' + r.status), {status: r.status}); }
    setLink(true);
    return await r.json();
  } catch (e) {
    if (e.name === 'AbortError') e = new Error('Batsy took too long');
    if (!e.status && e.message !== 'Not paired') setLink(false);
    throw e;
  } finally { clearTimeout(timer); }
}
function setLink(ok) { for (const el of [$('#link'), $('#link2')]) { if (!el) continue; el.className = 'dot ' + (ok ? 'on' : 'off'); el.setAttribute('aria-label', ok ? 'Connected to Batsy' : 'Batsy is not reachable'); } }
async function startAuth(msg = '') {
  const h = new URLSearchParams(location.hash.slice(1)); if (h.get('t')) { token = h.get('t'); store.set('token', token); history.replaceState(null, '', location.pathname + '#' + (h.get('go') || 'home')); }
  if (token) { try { if ((await rawGet('/api/status')).ok) return true; } catch {} }
  try { const r = await fetch('/api/web/admin/token'); if (r.ok) { token = (await r.json()).token; store.set('token', token); if ((await rawGet('/api/status')).ok) return true; } } catch {}
  try { const me = await (await fetch('/api/web/me')).json(); if (me && me.owner === false) { location.replace('/web-old/'); return false; } } catch {}
  pairScreen(msg); return false;
}
function pairScreen(msg) {
  $('#view').innerHTML = `<div class="card stack" style="max-width:460px;margin:8vh auto 0"><h1>Pair this device</h1>
    <p class="dim">Say “pair my phone” to Batsy, or run <code>batsy phone</code> on the laptop. Type the 6-digit code it shows.</p>
    ${msg ? `<p class="bad" role="alert">${esc(msg)}</p>` : ''}
    <form id="pair" class="stack"><label for="code" class="sr">6-digit code</label><input id="code" inputmode="numeric" autocomplete="one-time-code" placeholder="123 456" maxlength="8" style="font-size:1.6rem;letter-spacing:.2em;text-align:center">
    <button class="btn primary" type="submit">Pair</button></form></div>`;
  $('#pair').onsubmit = async e => {
    e.preventDefault();
    const code = $('#code').value.replace(/\D/g, '');
    if (code.length !== 6) return toast('The code is 6 digits.');
    try { const r = await fetch('/api/pair', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({code})});
      if (!r.ok) return toast('That code didn’t work. Ask Batsy for a new one.');
      token = (await r.json()).token; store.set('token', token); boot(); }
    catch { toast('Can’t reach the laptop. Is Tailscale on?'); }
  };
}

// --- preferences -------------------------------------------------------------------------------------------------------------
const prefs = Object.assign({theme: 'auto', zoom: 1, contrast: false, motion: 'on', speak: false}, store.get('prefs', {}));
function applyPrefs() {
  const r = document.documentElement;
  if (prefs.theme === 'auto') delete r.dataset.theme; else r.dataset.theme = prefs.theme;
  r.style.setProperty('--zoom', prefs.zoom);
  if (prefs.contrast) r.dataset.contrast = 'high'; else delete r.dataset.contrast;
  if (prefs.motion === 'off') r.dataset.motion = 'off'; else delete r.dataset.motion;
  store.set('prefs', prefs);
}

// --- the shell: tabs, routing, polling ---------------------------------------------------------------------------------------
const TABS = [
  {id: 'home', label: 'Home', icon: 'home'}, {id: 'chat', label: 'Chat', icon: 'chat'}, {id: 'print', label: 'Print', icon: 'print'},
  {id: 'company', label: 'Company', icon: 'company'}, {id: 'calls', label: 'Calls', icon: 'calls', desk: true},
  {id: 'research', label: 'Research', icon: 'research', desk: true}, {id: 'brain', label: 'Brain', icon: 'bot', desk: true}, {id: 'files', label: 'Files', icon: 'files', desk: true}, {id: 'settings', label: 'Settings', icon: 'settings', desk: true},
  {id: 'more', label: 'More', icon: 'more', mobile: true},
];
const screens = {};   // name -> {title, render(view), refresh?(), leave?()}
let current = null, badge = {chat: 0, home: 0};
function buildRail() {
  $('#rail').innerHTML = TABS.map(t => `<a href="#${t.id}" data-tab="${t.id}" class="${t.desk ? 'desk-only' : t.mobile ? 'mobile-only' : ''}">${ico(t.icon)}<span>${t.label}</span><b class="badge" hidden></b></a>`).join('');
}
function drawRail() {  // only marks: nothing is rebuilt, so nothing moves
  for (const a of $$('#rail a')) {
    const id = a.dataset.tab, n = badge[id] || 0, b = $('.badge', a);
    if (id === current) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    b.hidden = !n; b.textContent = n || '';
  }
}
// laptop dock: icons swell towards the pointer, like the Mac and iPhone docks
function dockMagnify() {
  const rail = $('#rail');
  if (!matchMedia('(min-width: 900px) and (hover: hover)').matches || prefs.motion === 'off') return;
  rail.addEventListener('mousemove', e => { for (const a of $$('a', rail)) { const r = a.getBoundingClientRect(), d = Math.abs(e.clientX - (r.left + r.width / 2)), k = Math.max(0, 1 - d / 120); a.style.transform = `scale(${1 + .5 * k * k}) translateY(${-8 * k * k}px)`; } });
  rail.addEventListener('mouseleave', () => { for (const a of $$('a', rail)) a.style.transform = ''; });
}

// --- the last answer is painted at once, the fresh one replaces it (nothing waits on the network to show) -------------
const mine = (v, name) => v.dataset.screen === name;  // a refresh that finishes after you've moved on must not draw
const mem = {};
const cacheGet = k => mem[k] ?? (mem[k] = store.get('c:' + k, null));
const cacheSet = (k, v) => { mem[k] = v; store.set('c:' + k, v); };
const skeleton = (n = 3) => `<div class="stack">${'<div class="skel"></div>'.repeat(n)}</div>`;
const blobs = {};
async function blobUrl(path) { if (blobs[path]) return blobs[path]; try { const r = await rawGet(path); if (r.ok) return blobs[path] = URL.createObjectURL(await r.blob()); } catch {} return ''; }
function hydrate(root) { for (const i of $$('img[data-img]', root)) blobUrl(i.dataset.img).then(u => { if (u && i.dataset.img) i.src = u; }); }
const fetchers = {};   // key -> () => Promise<data>
async function load(key) { const d = await fetchers[key](); cacheSet(key, d); return d; }
async function paint(v, my, key, draw, skel = 3) {  // cached first, then fresh
  const c = cacheGet(key);
  if (c) draw(v, c); else v.innerHTML = skeleton(skel);
  const d = await load(key);
  if (my !== renderToken) return;
  draw(v, d);
}
async function prefetch() { for (const k of Object.keys(fetchers)) if (k !== current) { try { await load(k); } catch {} } }

// A redraw (innerHTML) must not lose what you were doing: open <details>, typed text, the chosen option, the focused field.
function keepViewState(view) {
  const d = Object.getOwnPropertyDescriptor(Element.prototype, 'innerHTML');
  Object.defineProperty(view, 'innerHTML', {configurable: true, get() { return d.get.call(this); }, set(html) {
    const open = $$('details', this).map(x => x.open), vals = {}, f = document.activeElement;
    for (const i of $$('input, select, textarea', this)) if (i.id && i.type !== 'file' && i.type !== 'button') vals[i.id] = i.type === 'checkbox' ? i.checked : i.value;
    const fid = f && f.id && this.contains(f) ? f.id : '', sel = fid && f.selectionStart != null ? [f.selectionStart, f.selectionEnd] : null;
    d.set.call(this, html);
    $$('details', this).forEach((x, k) => { if (open[k]) x.open = true; });
    for (const [id, v] of Object.entries(vals)) { const i = document.getElementById(id); if (i && this.contains(i)) { if (typeof v === 'boolean') i.checked = v; else if (v !== '' && i.value !== v) i.value = v; } }
    if (fid) { const i = document.getElementById(fid); if (i) { i.focus({preventScroll: true}); if (sel) try { i.setSelectionRange(...sel); } catch {} } }
  }});
}
let renderToken = 0;
async function route() {
  const id = (location.hash.slice(1).split('/')[0] || store.get('tab', 'home'));
  const name = screens[id] ? id : 'home';
  if (current && screens[current] && screens[current].leave) screens[current].leave();
  current = name; store.set('tab', name);
  const sc = screens[name], my = ++renderToken;
  $('#title').textContent = sc.title;
  document.title = sc.title + ' · Batsy';
  if (name === 'chat') { badge.chat = 0; }
  drawRail();
  const v = $('#view'); delete v.dataset.sig; v.onclick = null; v.dataset.screen = name;  // (late answers from another screen are ignored: see mine()) window.scrollTo(0, 0);
  try { await sc.render(v, my); } catch (e) { if (my === renderToken && e.message !== 'Not paired') v.innerHTML = `<div class="card"><p class="bad">${esc(e.message)}</p><button class="btn" onclick="route()">Try again</button></div>`; }
  v.focus({preventScroll: true});
}
async function tick() {
  if (document.hidden || !token) return;
  const sc = screens[current];
  if (sc && sc.refresh) { try { await sc.refresh(); } catch {} }
  if (current !== 'chat') {  // new answers while you're elsewhere: a number on the Chat tab
    try {
      const last = store.get('seen', 0), c = await api('/api/conversation?limit=30&after=' + last);
      if (!last) store.set('seen', c.last_id); else { const n = c.messages.filter(m => m.who === 'bot').length; if (n !== badge.chat) { badge.chat = n; drawRail(); } }
    } catch {}
  }
}
let ticks = 0;
// one held-open request tells us when anything changed (server: /api/live): nothing is asked every few seconds any more.
// A slow safety net (30 s) stays in case the held request is cut by a sleeping phone or a proxy.
let liveH = '';
async function liveLoop() {
  for (;;) {
    if (document.hidden || !token) { await new Promise(r => setTimeout(r, 1500)); continue; }
    try {
      const r = await api('/api/live?h=' + liveH, null, 40000);
      drawNow(r.now);
      if (r.h !== liveH) { const first = !liveH; liveH = r.h; if (!first) await tick(); }
    } catch (e) { await new Promise(r => setTimeout(r, 4000)); }
  }
}
function drawNow(n) {   // the print, on every screen: what's printing, how far, how long (tap = the Print screen)
  const el = $('#now'); if (!el) return;
  if (!n) { el.hidden = true; return; }
  el.hidden = false; el.href = '#print';
  el.innerHTML = `<i style="width:${n.pct}%"></i><span>${n.paused ? 'Paused' : 'Printing'} ${esc(n.job)} · ${n.pct}%${n.left ? ' · ' + dur(n.left) + ' left' : ''}</span>`;
}
setInterval(() => { if (!document.hidden) tick(); }, 30000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) tick(); });
addEventListener('hashchange', route);

// --- HOME: what needs you, then the machines ---------------------------------------------------------------------------------------
const greet = () => { const h = new Date().getHours(); return h < 5 ? 'Still up' : h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : h < 22 ? 'Good evening' : 'Good night'; };
const STATE = {idle: 'Ready', listening: 'Listening…', thinking: 'Thinking…', speaking: 'Speaking…'};
let homeSig = '';
function printerCard(p, shop) {
  if (!p || !p.connected) return `<section class="card pc" aria-labelledby="h-pr"><h2 id="h-pr" class="lab">PRINTER</h2><p class="empty">Not connected.</p></section>`;
  const on = p.printing || p.paused, pct = Math.round(p.progress || 0), left = p.remaining_s, sp = shop && shop.printing;
  const job = (p.job || '').split(' · ')[0].replace(/^\d+\s+/, '');
  const done = left ? new Date(Date.now() + left * 1000).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}) : '';
  const d = sp && sp.due ? new Date(sp.due + 'T00:00') : null, days = d ? Math.ceil((d - Date.now()) / 864e5) : null;
  const row = (k, v) => `<div class="r"><span>${k}</span><b>${v}</b></div>`;
  return `<section class="card pc ${p.paused ? 'paused' : ''}" aria-labelledby="h-pr">
    <h2 id="h-pr" class="lab">${p.paused ? 'PAUSED' : on ? 'PRINTING' : 'PRINTER IDLE'}</h2>
    ${on ? `<div class="huge" role="img" aria-label="${pct} percent">${pct}<small>%</small></div>
      <div class="track" aria-hidden="true"><i style="width:${Math.max(pct, 1)}%"></i></div>
      <div class="job">${esc(job)}</div>
      ${sp ? `<div class="for"><b>${esc(sp.customer || '')}</b>${sp.copies > 1 ? `, copy ${sp.copy} of ${sp.copies}` : ''}${d ? ` · <span class="${days <= 2 ? 'hot' : ''}">due ${d.toLocaleDateString([], {day: 'numeric', month: 'short'})}</span>` : ''}</div>` : ''}`
      : '<p class="dim" style="margin:6px 0 10px">Nothing printing right now.</p>'}
    <div class="rows">${on && left ? row('Time left', dur(left)) + row('Done at', done) : ''}
      ${row('Nozzle', `${Math.round(p.hotend)}°<u> / ${Math.round(p.hotend_target)}°</u>`)}${row('Bed', `${Math.round(p.bed)}°<u> / ${Math.round(p.bed_target)}°</u>`)}</div>
    ${on ? `<div class="row wrap" style="margin-top:14px"><button class="btn grow" data-pr="${p.paused ? 'resume' : 'pause'}">${ico(p.paused ? 'play' : 'pause')} ${p.paused ? 'Resume' : 'Pause'}</button>
      <button class="btn danger grow" data-pr="cancel">${ico('stop')} Stop</button></div>` : ''}</section>`;
}
function musicCard(m) {
  if (!m || !m.title) return '';
  return `<section class="card" aria-labelledby="h-mu"><h2 id="h-mu" class="lab">NOW PLAYING</h2>
    <div class="row">${m.art ? `<img src="${esc(m.art)}" alt="" width="72" height="72" style="border-radius:12px;flex:none">` : ''}
    <div class="grow"><b>${esc(m.title)}</b><p class="dim">${esc(m.artist || '')}</p>
    ${m.duration_ms ? `<div class="bar" style="margin-top:8px" aria-hidden="true"><i style="width:${Math.min(100, 100 * m.progress_ms / m.duration_ms)}%"></i></div>` : ''}</div></div>
    <div class="row" style="margin-top:12px;justify-content:center"><button class="btn" data-mu="previous" aria-label="Previous song">${ico('prev')}</button>
    <button class="btn primary" data-mu="${m.playing ? 'pause' : 'resume'}" aria-label="${m.playing ? 'Pause' : 'Play'}" style="min-width:76px">${ico(m.playing ? 'pause' : 'play')}</button>
    <button class="btn" data-mu="next" aria-label="Next song">${ico('next')}</button></div></section>`;
}
function needCard(n, plate) {
  const items = [];
  for (const a of n.asks) items.push(`<li style="flex-wrap:wrap"><div class="grow"><b>Batsy asks</b><p>${esc(a.question)}</p></div>${a.free ? '' : askBtns(a)}${a.free ? `<div style="flex-basis:100%">${askBtns(a)}</div>` : ''}</li>`);
  if (plate && plate.asking) items.push(`<li><div class="grow"><b>How should the ${esc(plate.asking.model)} sit?</b><p class="dim">Pick a position to slice it.</p></div><a class="btn small primary" href="#print">Choose</a></li>`);
  if (n.unheard.length) items.push(`<li><div class="grow"><b>Said while you were away</b>${n.unheard.slice(0, 1).map(u => `<p class="dim">${esc(u.text)}</p>`).join('')}${n.unheard.length > 1 ? `<p class="faint small">and ${n.unheard.length - 1} more</p>` : ''}</div><button class="btn small" data-heard>Got it</button></li>`);
  for (const c of n.calls) items.push(`<li><div class="grow"><b>Calling ${esc(nice(c.name))} at ${clock(c.t)}</b><p class="dim">${esc(c.purpose)}</p></div><button class="btn small danger" data-cancelcall="${c.t}">Cancel</button></li>`);
  for (const f of n.followups) items.push(`<li><div class="grow"><b>${esc(nice(f.name))} is waiting for an answer</b><p class="dim">${esc(f.question)}</p></div><a class="btn small" href="#chat">Reply</a></li>`);
  if (n.ready.length) items.push(`<li><div class="grow"><b>${n.ready.length} order${n.ready.length > 1 ? 's' : ''} ready to deliver</b><p class="dim">${esc(n.ready.map(r => r.title).join(', '))}</p></div><a class="btn small" href="#company">Open</a></li>`);
  if (n.deadline) items.push(`<li><div class="grow"><b>${esc(n.deadline.name)}</b><p class="dim">${esc(n.deadline.what)} · ${when(n.deadline.when)} · in ${Math.floor(n.deadline.left_s / 86400)} days</p></div></li>`);
  return items.length ? `<section class="card ${n.asks.length ? 'need' : ''}" aria-labelledby="h-need"><h2 id="h-need" class="lab">NEEDS YOU</h2><ul class="list">${items.join('')}</ul></section>` : '';
}
fetchers.home = async () => {
  const [st, nd, shop, plate, light, lamp, me] = await Promise.all([api('/api/status'), api('/api/needs'), api('/api/shop/overview').catch(() => null), api('/api/plate').catch(() => null), api('/api/home').catch(() => null), api('/api/lamp').catch(() => null), store.get('name') ? null : fetch('/api/web/me').then(r => r.json()).catch(() => null)]);
  if (me && me.name) store.set('name', me.name);
  return {st, nd, shop, plate, light, lamp};
};
function tiles(light, b) {
  const on = light && light.on, known = light && light.on !== null && light.on !== undefined;
  const t = (cls, attrs, icon, label, small) => `<button class="t ${cls}" ${attrs}>${ico(icon)}<b>${label}</b><small>${small}</small></button>`;
  return `<div class="tiles" role="group" aria-label="Quick controls">
    ${t(on ? 'on' : '', `data-light="${known ? (on ? 'off' : 'on') : 'on'}" aria-pressed="${!!on}"`, 'bulb', 'Light', known ? (on ? 'On · tap to turn off' : 'Off · tap to turn on') : 'Not answering')}
    ${t('', 'data-night', 'moon', 'Night', 'Dim light on')}
    ${t(b.voice_muted ? 'on' : '', `data-quick="${b.voice_muted ? 'unmute yourself' : 'mute yourself'}"`, b.voice_muted ? 'mute' : 'sound', 'Voice', b.voice_muted ? 'Muted · tap to unmute' : 'On · tap to mute')}
    ${t('', 'data-stop', 'stop', 'Stop', 'Batsy')}</div>`;
}
function lampCard(l) {
  if (!l || !l.lamp) return '';
  l = l.lamp; const hex = '#' + (l.rgb || [255, 0, 0]).map(v => v.toString(16).padStart(2, '0')).join('');
  const opts = Array.from({length: l.max_effect}, (_, i) => `<option value="${i + 1}" ${l.mode === i + 1 ? 'selected' : ''}>Effect ${i + 1}</option>`).join('');
  const row = (label, inner) => `<label style="display:flex;align-items:center;gap:12px;margin-top:12px"><span class="dim small" style="width:78px">${label}</span>${inner}</label>`;
  return `<section class="card" aria-labelledby="h-lamp"><h2 id="h-lamp" class="lab">LED LAMP</h2>
    <button class="t ${l.on ? 'on' : ''}" data-lamp="${l.on ? 'off' : 'on'}" aria-pressed="${!!l.on}" style="width:100%">${ico('bulb')}<b>LED lamp</b><small>${l.on == null ? 'Tap to turn on' : l.on ? 'On · tap to turn off' : 'Off · tap to turn on'}</small></button>
    ${row('Colour', `<input type="color" data-lamp-in="colour" value="${hex}" style="width:56px;height:36px">`)}
    ${row('Brightness', `<input type="range" class="grow" min="1" max="100" value="${l.level || 100}" data-lamp-in="level">`)}
    ${row('Speed', `<input type="range" class="grow" min="1" max="100" value="${l.speed || 50}" data-lamp-in="speed">`)}
    ${row('Mood', `<select class="grow" data-lamp-in="scene"><option value="">${l.ambient ? (l.scene ? 'Mood…' : 'Slow colour drift') : 'Choose…'}</option><option value="ambient">Slow colour drift</option>${(l.scenes || []).map(s => `<option value="${s}" ${l.scene === s ? 'selected' : ''}>${s[0].toUpperCase() + s.slice(1)}</option>`).join('')}</select>`)}
    ${row('Effect', `<select class="grow" data-lamp-in="effect"><option value="">Built-in effects…</option>${opts}</select>`)}
  </section>`;
}
function homeHtml({st, nd, shop, plate, light, lamp}) {
  const b = st.batsy || {}, m = shop && shop.month ? shop.month : null, p = st.printer || {};
  const on = p.printing || p.paused;
  const machines = (st.machines || []).filter(x => x.online).map(x => `<li><b class="grow">${esc(x.name)}</b><span class="dim small">CPU ${Math.round(x.cpu)}% · RAM ${Math.round(x.ram)}%</span></li>`).join('');
  const fil = st.filament && st.filament.loaded;
  const coming = (b.coming || []).slice(0, 5).map(x => `<li><span class="grow">${esc(x.text)}</span><span class="dim small">${esc(x.when || '')}</span></li>`).join('');
  const need = needCard(nd, plate);
  const music = musicCard(st.spotify);
  return `<div class="stack home2">
    <header class="hello"><div><p class="lab">${greet().toUpperCase()}</p><h1>${esc(store.get('name', 'Jonathan'))}</h1>
      <p class="state"><span class="dot ${b.state && b.state !== 'idle' ? 'on pulse' : 'on'}"></span> ${STATE[b.state] || 'Ready'}${b.voice_muted ? ' <span class="tag warn">voice muted</span>' : ''}</p></div>
      ${tiles(light, b)}</header>
    ${need}
    <div class="h2cols">
      <div class="h2main">${printerCard(p, shop)}${m ? `<a class="card strip" href="#company"><div><span>Profit · 30 d</span><b class="${m.profit < 0 ? 'bad' : 'good'}">${inr(m.profit)}</b></div><div><span>Owed to you</span><b>${inr(m.owed)}</b></div><div><span>Ready</span><b>${nd.ready.length}</b></div></a>` : ''}</div>
      <div class="h2side">${lampCard(lamp)}${music}<section class="card" aria-labelledby="h-up"><h2 id="h-up" class="lab">COMING UP</h2>${coming ? `<ul class="list">${coming}</ul>` : '<p class="empty">Nothing on the list.</p>'}</section>
        <details class="card"><summary><h2 class="lab" style="display:inline">SYSTEM</h2> <span class="dim small">${(st.machines || []).filter(x => x.online).length} online${fil ? ' · ' + esc(fil.colour) + ' ' + Math.round(fil.left_g) + ' g' : ''}</span></summary>
          ${machines ? `<ul class="list" style="margin-top:10px">${machines}</ul>` : '<p class="empty">No machines online.</p>'}</details></div>
    </div></div>`;
}
async function lampDo(what, value) {
  try { const r = await api('/api/lamp', {what, value}, 40000); if (r.ok === false) toast(r.say); const cur = cacheGet('home'); if (cur && r.lamp) { cur.lamp = {ok: true, lamp: r.lamp}; cacheSet('home', cur); } } catch (err) { toast(err.message); }
}
function bindHome(v) {
  v.onchange = async e => {
    const i = e.target.closest('[data-lamp-in]'); if (!i) return;
    if (!i.value) return;
    if (i.dataset.lampIn === 'scene') await lampDo(i.value === 'ambient' ? 'ambient' : 'scene', i.value);
    else await lampDo(i.dataset.lampIn, i.value);
    delete v.dataset.sig; try { drawHome(v, await load('home')); } catch {}
  };
  v.onclick = async e => {
    const b = e.target.closest('button, a'); if (!b) return;
    try {
      if (b.dataset.lamp) { b.disabled = true; await lampDo(b.dataset.lamp); delete v.dataset.sig; try { drawHome(v, await load('home')); } catch {} return; }
      if (b.dataset.ans !== undefined) { const r = await api('/api/needs', {action: 'answer', id: b.dataset.ans === 'app' ? 'app' : +b.dataset.ans, yes: b.dataset.yes === '1'}); toast(r.say); return screens.home.refresh(); }
      if (b.dataset.heard !== undefined) { await api('/api/needs', {action: 'heard'}); return screens.home.refresh(); }
      if (b.dataset.cancelcall) { const r = await api('/api/calls', {action: 'cancel', t: +b.dataset.cancelcall}); toast(r.say); return screens.home.refresh(); }
      if (b.dataset.quick) { const r = await api('/api/batsy', {action: 'ask', text: b.dataset.quick, quiet: true}); toast(r.say); return screens.home.refresh(); }
      if (b.dataset.stop !== undefined) { toast((await api('/api/batsy', {action: 'stop'})).say); return; }
      if (b.dataset.light !== undefined) {
        const want = b.dataset.light; b.disabled = true; $('small', b).textContent = want === 'on' ? 'Turning on…' : 'Turning off…'; b.classList.toggle('on', want === 'on');
        let r; try { r = await api('/api/home', {action: want}, 20000); } catch (err) { toast(err.message); }
        const cur = cacheGet('home'); if (cur) { cur.light = {on: r && r.ok !== false ? (r.on ?? want === 'on') : cur.light && cur.light.on}; cacheSet('home', cur); }
        delete v.dataset.sig; try { drawHome(v, await load('home')); } catch {} if (r && r.ok === false) toast(r.say || 'The light didn’t answer.'); return;
      }
      if (b.dataset.night !== undefined) { try { toast((await api('/api/home', {action: 'night'})).say || 'Night light on.'); } catch (err) { toast(err.message); } setTimeout(() => screens.home.refresh(), 800); return; }
      if (b.dataset.pr) return printerAction(b.dataset.pr);
      if (b.dataset.mu) { await api('/api/spotify', {action: b.dataset.mu}); return setTimeout(() => screens.home.refresh(), 600); }
    } catch (err) { toast(err.message); }
  };
}
async function printerAction(a) {
  if (a === 'cancel' && !await confirmSheet('Stop the print?', 'It can’t be resumed after this.', 'Stop print', true)) return;
  try { toast((await api('/api/printer', {action: a})).say || 'Done.'); setTimeout(() => screens[current] && screens[current].refresh && screens[current].refresh(true), 1200); } catch (e) { toast(e.message); }
}
const sigOf = d => JSON.stringify(d, (k, x) => k === 't' || k === 'progress_ms' || k === 'remaining_s' || k === 'left_s' ? undefined : typeof x === 'number' ? Math.round(x) : x);
function drawHome(v, d) {
  if (!mine(v, 'home')) return;
  const sig = sigOf(d); if (v.dataset.sig === sig) return; v.dataset.sig = sig;
  const y = window.scrollY; v.innerHTML = homeHtml(d); bindHome(v); window.scrollTo(0, y);
}
screens.home = {
  title: 'Home',
  render(v, my) { return paint(v, my, 'home', drawHome); },
  async refresh() { drawHome($('#view'), await load('home')); },
};

// --- CHAT: one conversation, however it was said ------------------------------------------------------------------------------
const VIA = {voice: ['mic', 'spoken'], typed: ['kb', 'typed'], phone: ['phone', 'phone'], website: ['globe', 'website']};
const chat = {msgs: [], last: 0, first: 0, live: null, pending: [], busy: false, mic: null, q: '', asks: []};
const SUGGEST = ['Catch me up', 'What’s ready to deliver?', 'How’s the print going?', 'What’s on today?', 'Who owes me money?'];
function msgHtml(m) {
  const via = VIA[m.via];
  const call = m.via === 'announced' && /^(Call with|.+ called\.)/.test(m.text);
  const cls = m.who === 'you' ? 'you' : (m.via === 'announced' || m.via === 'routine' || m.via === 'batsy') ? 'bot note' : 'bot';
  const label = m.who === 'you' ? (via ? via[1] : '') : m.via === 'announced' ? (call ? 'call' : 'Batsy said') : (via ? 'replied · ' + via[1] : '');
  return `<div class="msg ${cls}" data-id="${m.id || ''}"><div class="b">${esc(m.text)}</div><div class="meta">${via || call ? ico(call ? 'calls' : via[0]) : ''}${esc(label)}${label ? ' · ' : ''}${clock(m.t)}</div></div>`;
}
function chatBody() {
  const q = chat.q.toLowerCase(), list = chat.msgs.filter(m => !q || m.text.toLowerCase().includes(q));
  let out = '', last = '';
  if (chat.more) out += '<button class="btn small" data-older style="align-self:center">Earlier messages</button>';
  for (const m of list) { const d = dayName(m.t); if (d !== last) { out += `<div class="day">${esc(d)}</div>`; last = d; } out += msgHtml(m); }
  for (const p of chat.pending) out += `<div class="msg you"><div class="b">${esc(p)}</div><div class="meta">sending…</div></div>`;
  if (chat.live && chat.live.you && !chat.msgs.some(m => m.who === 'you' && m.text === chat.live.you)) out += `<div class="msg you"><div class="b">${esc(chat.live.you)}</div><div class="meta">${esc(chat.live.state || '')}…</div></div>`;
  if (chat.live || chat.busy) out += `<div class="msg bot"><div class="b" aria-label="Batsy is thinking"><span class="dots"><span></span><span></span><span></span></span>${chat.live && chat.live.said ? ' ' + esc(chat.live.said) : ''}</div></div>`;
  if (!list.length && !chat.pending.length) out += `<p class="empty">${q ? 'Nothing matches.' : 'No messages yet. Say something to Batsy.'}</p>`;
  return out;
}
function drawMsgs(force) {
  const box = $('#msgs'); if (!box) return;
  const near = box.scrollHeight - box.scrollTop - box.clientHeight < 140;
  box.innerHTML = chatBody();
  if (force) box.scrollTop = box.scrollHeight;  // (never animated: it just starts at the bottom)
  else if (near) box.scrollTo({top: box.scrollHeight, behavior: prefs.motion === 'off' ? 'auto' : 'smooth'}); else $('#newpill').hidden = false;
}
async function chatPoll(initial) {
  const c = await api(initial ? '/api/conversation?limit=60' : `/api/conversation?limit=60&after=${chat.last}`);
  let changed = initial || JSON.stringify(c.live) !== JSON.stringify(chat.live);
  chat.live = c.live;
  if (initial) {
    const a = chat.msgs[chat.msgs.length - 1], b = c.messages[c.messages.length - 1];
    changed = !(a && b && a.t === b.t && a.text === b.text && chat.msgs.length === c.messages.length);  // the cached copy was right: leave the screen alone
    chat.msgs = c.messages; chat.more = c.messages.length >= 60;
  }
  else if (c.messages.length) { chat.msgs = chat.msgs.concat(c.messages); changed = true; chat.pending = chat.pending.filter(p => !c.messages.some(m => m.who === 'you' && m.text === p)); }
  chat.last = c.last_id || chat.last; chat.first = chat.msgs.length ? Math.min(...chat.msgs.map(m => m.id).filter(Boolean)) : 0;
  store.set('seen', chat.last);
  if (changed) { drawMsgs(initial); cacheSet('chat', {msgs: chat.msgs.slice(-60), last: chat.last, more: chat.more}); }
  try { const n = await api('/api/needs'); const sig = JSON.stringify(n.asks); if (sig !== JSON.stringify(chat.asks)) { chat.asks = n.asks; drawAsks(); } } catch {}
}
function drawAsks() {
  const box = $('#asks'); if (!box) return;
  box.innerHTML = chat.asks.map(a => `<div class="ask" role="alert"><b>Batsy asks</b><p>${esc(a.question)}</p>${askBtns(a)}</div>`).join('');
}
async function sendChat(text) {
  text = text.trim(); if (!text) return;
  chat.pending.push(text); chat.busy = true; drawMsgs(true);
  try { await api('/api/batsy', {action: 'ask', text, quiet: !prefs.speak, speak: prefs.speak}, 120000); }
  catch (e) { toast(e.message); }
  chat.busy = false; chat.pending = chat.pending.filter(p => p !== text); await chatPoll().catch(() => {}); drawMsgs(true);
}
const recType = () => ['audio/webm;codecs=opus', 'audio/mp4', 'audio/webm', 'audio/ogg'].find(t => window.MediaRecorder && MediaRecorder.isTypeSupported(t)) || '';
async function micToggle() {
  const btn = $('#mic');
  if (chat.mic) {  // second tap: stop and send
    const {mr, stream, chunks} = chat.mic; chat.mic = null; btn.classList.remove('rec'); btn.setAttribute('aria-label', 'Speak to Batsy');
    const blob = await new Promise(res => { mr.onstop = () => res(new Blob(chunks, {type: mr.mimeType || recType()})); setTimeout(() => res(new Blob(chunks)), 2500); try { mr.stop(); } catch {} });
    stream.getTracks().forEach(t => t.stop());
    if (blob.size < 1500) return toast('I didn’t hear anything.');
    chat.busy = true; drawMsgs(true);
    try { const r = await fetch('/api/voice?mode=ptt', {method: 'POST', body: blob, headers: {Authorization: 'Bearer ' + token, 'Content-Type': blob.type || 'application/octet-stream'}}); if (!r.ok) throw new Error('Batsy didn’t get that.'); }
    catch (e) { toast(e.message); }
    chat.busy = false; await chatPoll().catch(() => {}); return;
  }
  try {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return toast('This browser can’t use the microphone here (it needs the secure address).');
    const stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true}});
    const t = recType(), mr = new MediaRecorder(stream, t ? {mimeType: t} : {}), chunks = [];
    mr.ondataavailable = e => { if (e.data.size) chunks.push(e.data); }; mr.start(250);
    chat.mic = {mr, stream, chunks}; btn.classList.add('rec'); btn.setAttribute('aria-label', 'Stop and send');
  } catch { toast('The microphone is blocked: allow it in the browser’s settings.'); }
}
let sideN = 0;
function drawSide() {  // the laptop's right-hand column: the printer and the music, beside the conversation
  const box = $('#side'), d = cacheGet('home'); if (!box || !d) return;
  const html = printerCard(d.st.printer) + musicCard(d.st.spotify);
  if (box.dataset.sig !== sigOf(html)) { box.dataset.sig = sigOf(html); box.innerHTML = html; }
}
screens.chat = {
  title: 'Chat',
  async render(v) {
    v.innerHTML = `<div class="chatwrap"><div class="chatview"><div class="tools"><div class="grow" id="searchbox" hidden><label class="sr" for="q">Search the conversation</label><input id="q" type="search" placeholder="Search this conversation"></div>
      <button class="btn small" id="searchbtn" aria-label="Search" aria-expanded="false">${ico('search')}</button></div>
      <div id="msgs" class="msgs" role="log" aria-live="polite" aria-label="Conversation with Batsy"></div>
      <button class="btn small" id="newpill" hidden style="position:absolute;left:50%;transform:translateX(-50%);bottom:170px">New messages ↓</button>
      <div id="asks"></div><div class="chips" role="group" aria-label="Suggestions">${SUGGEST.map(s => `<button class="chip" data-s="${esc(s)}">${esc(s)}</button>`).join('')}</div>
      <form class="composer" id="composer"><label class="sr" for="msg">Message to Batsy</label><textarea id="msg" rows="1" placeholder="Message Batsy…" enterkeyhint="send"></textarea>
        <button type="button" class="btn" id="mic" aria-label="Speak to Batsy">${ico('mic')}</button><button class="btn primary" type="submit" aria-label="Send">${ico('send')}</button></form></div><aside id="side" aria-label="At a glance"></aside></div>`;
    const ta = $('#msg'), box = $('#msgs');
    ta.oninput = () => { ta.style.height = 'auto'; ta.style.height = Math.min(ta.scrollHeight, 140) + 'px'; };
    ta.onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); $('#composer').requestSubmit(); } };
    $('#composer').onsubmit = e => { e.preventDefault(); const t = ta.value; ta.value = ''; ta.style.height = 'auto'; sendChat(t); };
    $('#mic').onclick = micToggle;
    $('#searchbtn').onclick = () => { const s = $('#searchbox'); s.hidden = !s.hidden; $('#searchbtn').setAttribute('aria-expanded', String(!s.hidden)); if (!s.hidden) $('#q').focus(); else { chat.q = ''; drawMsgs(); } };
    $('#q').oninput = e => { chat.q = e.target.value; drawMsgs(); };
    $('#newpill').onclick = () => { box.scrollTop = box.scrollHeight; $('#newpill').hidden = true; };
    box.onscroll = () => { if (box.scrollHeight - box.scrollTop - box.clientHeight < 140) $('#newpill').hidden = true; };
    v.onclick = async e => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.s) return sendChat(b.dataset.s);
      if (b.dataset.pr) return printerAction(b.dataset.pr);
      if (b.dataset.mu) { try { await api('/api/spotify', {action: b.dataset.mu}); } catch (err) { toast(err.message); } return; }
      if (b.dataset.ans !== undefined) { try { toast((await api('/api/needs', {action: 'answer', id: b.dataset.ans === 'app' ? 'app' : +b.dataset.ans, yes: b.dataset.yes === '1'})).say); chat.asks = []; drawAsks(); } catch (err) { toast(err.message); } return; }
      if (b.dataset.older !== undefined) {
        const old = await api(`/api/convo?before=${chat.first}&limit=40`); const h0 = box.scrollHeight;
        chat.msgs = old.messages.concat(chat.msgs); chat.more = old.messages.length >= 40; chat.first = Math.min(...chat.msgs.map(m => m.id).filter(Boolean)); drawMsgs(); box.scrollTop = box.scrollHeight - h0;
      }
    };
    const cc = cacheGet('chat'); chat.live = null; chat.msgs = cc ? cc.msgs : []; chat.last = cc ? cc.last : 0; chat.more = !!(cc && cc.more);
    chat.first = chat.msgs.length ? Math.min(...chat.msgs.map(m => m.id).filter(Boolean)) : 0;
    if (cc) drawMsgs(true); else box.innerHTML = '<div class="skel sk-b"></div><div class="skel sk-b r"></div><div class="skel sk-b"></div>';
    drawSide(); await chatPoll(true); drawAsks();
  },
  async refresh() { if (!chat.mic) await chatPoll(); if (++sideN % 2 === 0) { try { await load('home'); drawSide(); } catch {} } },
  leave() { if (chat.mic) { chat.mic.stream.getTracks().forEach(t => t.stop()); chat.mic = null; } },
};
setInterval(() => { if (current === 'chat' && !document.hidden) chatPoll().catch(() => {}); }, 1200);

// --- go ---------------------------------------------------------------------------------------------------------------------------
async function boot() {
  applyPrefs();
  { const n = store.get('wall', 0) % 3 + 1; store.set('wall', n); document.documentElement.style.setProperty('--wall', `url(/app/wall/${n}.jpg)`); }  // a different picture each time it opens
  if (!(await startAuth())) return;
  setLink(true); buildRail(); dockMagnify();
  const tickClock = () => { const c = $('#clock'); if (c) c.textContent = new Date().toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'}); }; tickClock(); setInterval(tickClock, 15000);
  if (!location.hash) location.hash = store.get('tab', 'home');
  keepViewState($('#view')); await route(); setTimeout(prefetch, 1500); liveLoop();
  if ('serviceWorker' in navigator && location.pathname.startsWith('/app/')) navigator.serviceWorker.register('/app/sw.js', {scope: '/app/'}).catch(() => {});
}
window.addEventListener('DOMContentLoaded', () => { const s = document.createElement('script'); s.src = '/app/screens.js'; s.onload = boot; document.body.appendChild(s); });

document.addEventListener('submit', async e => {  // an open question: his own words are the answer
  const f = e.target.closest('form[data-free]'); if (!f) return; e.preventDefault();
  const text = $('input', f).value.trim(); if (!text) return;
  try { toast((await api('/api/needs', {action: 'answer', id: f.dataset.free === 'app' ? 'app' : +f.dataset.free, text})).say); chat.asks = []; drawAsks(); if (screens[current] && screens[current].refresh) screens[current].refresh(); } catch (err) { toast(err.message); }
});

// the filling bat: rises quickly then ever slower towards 90% while the work runs, jumps to full when it's done
let busyN = 0;
async function busy(title, sub, work) {
  const id = 'bb' + (++busyN), box = document.createElement('div');
  box.className = 'busy-bg'; box.setAttribute('role', 'status');
  box.innerHTML = `<div class="busy-card"><svg viewBox="0 0 24 24" aria-hidden="true"><defs><clipPath id="${id}"><path d="${LOGO}"/></clipPath></defs>
    <path class="outline" d="${LOGO}"/><g clip-path="url(#${id})"><rect class="lvl" x="-2" y="-2" width="28" height="28" style="transform:translateY(100%)"/></g></svg><b></b><small></small></div>`;
  $('b', box).textContent = title; $('small', box).textContent = sub || '';
  document.body.appendChild(box); requestAnimationFrame(() => requestAnimationFrame(() => box.classList.add('on')));
  const lvl = $('.lvl', box), fill = f => { lvl.style.transform = `translateY(${(1 - f) * 100}%)`; }, t0 = Date.now();
  const tick = setInterval(() => fill(.05 + .85 * (1 - Math.exp(-(Date.now() - t0) / 3500))), 150);
  let res, err;
  try { res = await work; fill(1); $('b', box).textContent = 'Done'; } catch (e) { err = e; $('b', box).textContent = 'That didn’t work'; }
  clearInterval(tick); await new Promise(r => setTimeout(r, 650));
  box.classList.remove('on'); setTimeout(() => box.remove(), 320);
  if (err) throw err; return res;
}

// pull down from the top of any screen to reload the app. The page follows the finger with rubber-band resistance (a frame per
// screen refresh, only transform and opacity change) and springs back or holds while it reloads.
(function () {
  const ind = document.createElement('div'); ind.id = 'ptr'; ind.setAttribute('aria-hidden', 'true');
  ind.innerHTML = '<svg viewBox="0 0 40 40"><circle class="trk" cx="20" cy="20" r="14"/><circle class="arc" cx="20" cy="20" r="14" pathLength="100"/></svg>'; document.body.appendChild(ind);
  const view = $('#view'), MAX = 84, TRIGGER = 64;
  let y0 = null, raw = 0, shown = 0, raf = 0, busy = false;
  const paint = () => {
    raf = 0;
    const k = Math.min(1, shown / TRIGGER);
    view.style.transform = shown ? `translate3d(0, ${shown}px, 0)` : '';
    ind.style.setProperty('--k', k); ind.style.opacity = k; ind.style.transform = `translate3d(-50%, ${shown * .5}px, 0) scale(${.6 + .4 * k})`; ind.classList.toggle('ready', shown >= TRIGGER);
  };
  const go = () => { if (!raf) raf = requestAnimationFrame(paint); };
  addEventListener('touchstart', e => {
    if (busy || window.scrollY > 0 || e.touches.length !== 1 || e.target.closest('#sheetbg, .msgs, .frame, textarea, input, iframe')) { y0 = null; return; }
    y0 = e.touches[0].clientY; raw = 0; view.style.transition = ind.style.transition = 'none';
  }, {passive: true});
  addEventListener('touchmove', e => {
    if (y0 === null) return; raw = Math.max(0, e.touches[0].clientY - y0);
    shown = MAX * (1 - Math.exp(-raw / 150));   // resistance: the further you pull, the less it moves
    go();
  }, {passive: true});
  const end = () => {
    if (y0 === null) return; y0 = null;
    const ease = 'transform .35s cubic-bezier(.2, .8, .2, 1), opacity .25s';
    view.style.transition = ind.style.transition = ease;
    if (shown >= TRIGGER) { busy = true; shown = TRIGGER; ind.classList.add('spin'); go(); setTimeout(() => location.reload(), 450); }
    else { shown = 0; go(); }
  };
  addEventListener('touchend', end); addEventListener('touchcancel', end);
})();
