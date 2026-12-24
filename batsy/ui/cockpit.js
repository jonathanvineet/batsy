// The cockpit: calm by design. The clock; the conversation, big, as it happens; music and the printer only while
// they're happening; one card that rotates through everything else that has something to say. Data comes from
// batsy/cockpit.py ({cmd: "data"} every ~2 s while it's open); Batsy live comes as it happens (listen / partial /
// heard / think / say / speakwave / done).
import {Viewer} from './viewer.js';

const $ = s => document.querySelector(s);
const send = ev => console.log('@@batsy ' + JSON.stringify(ev));
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const body = document.body;

// --- clock ---------------------------------------------------------------------------------------------------------
// the analog clock: ticks drawn once, hands moved every second
(() => { let t = ''; for (let i = 0; i < 60; i++) { const a = i * 6 * Math.PI / 180, big = i % 5 === 0, r1 = big ? 146 : 154, r2 = 160;
  t += `<line x1="${170 + r1 * Math.sin(a)}" y1="${170 - r1 * Math.cos(a)}" x2="${170 + r2 * Math.sin(a)}" y2="${170 - r2 * Math.cos(a)}" class="${big ? 'tb' : 'ts'}"/>`; }
  $('#ticks').innerHTML = t; })();
const hand = (id, deg) => $(id).setAttribute('transform', `rotate(${deg} 170 170)`);
function tick() {
  const d = new Date(), s = d.getSeconds() + d.getMilliseconds() / 1000, m = d.getMinutes() + s / 60, h = d.getHours() % 12 + m / 60;
  hand('#ss', s * 6); hand('#mm', m * 6); hand('#hh', h * 30);
  $('#hm').textContent = $('#n-hm').textContent = d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hour12: false});
  $('#cdate').textContent = d.toLocaleDateString([], {weekday: 'short', day: 'numeric'}).toUpperCase().replace('.', '');
  $('#date').textContent = d.toLocaleDateString([], {weekday: 'long', day: 'numeric', month: 'long'});
}
tick(); setInterval(tick, 1000);

const ago = s => s < 60 ? 'just now' : s < 3600 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`;
const dur = s => s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m` : `${Math.floor(s / 3600)}h ${Math.floor(s % 3600 / 60)}m`;
const countdown = s => s == null ? '' : s <= 0 ? 'now' : s < 3600 ? `${Math.round(s / 60)}m` : s < 86400 * 2
  ? `${Math.floor(s / 3600)}h ${Math.round(s % 3600 / 60)}m` : `${Math.floor(s / 86400)}d ${Math.round(s % 86400 / 3600)}h`;
const dayOf = w => {
  const d = new Date(w.length > 10 ? w.replace(' ', 'T') : w + 'T00:00');
  return d.toLocaleDateString([], {weekday: 'short', day: 'numeric', month: 'short'}) +
    (w.length > 10 ? ' · ' + d.toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}) : '');
};
const clamp = v => Math.max(0, Math.min(100, v || 0));
// a dark filament (black) on a dark card: drawn a little lighter so its ring shows
const vis = hex => { const n = parseInt((hex || '#999').slice(1), 16), l = ((n >> 16) + (n >> 8 & 255) + (n & 255)) / 3; return l < 70 ? '#6d6d72' : hex; };
const arc = (r, pct, style, w = 6) => { const c = 2 * Math.PI * r;
  return `<circle class="bg" cx="32" cy="32" r="${r}" style="stroke-width:${w}"/><circle cx="32" cy="32" r="${r}" style="${style};stroke-width:${w}"
    stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - clamp(pct) / 100)}"/>`; };

// --- the conversation: what you say and what Batsy says, as it happens --------------------------------------------
const talk = {turns: [], last: 0};
const QUIET_AFTER = 180;  // seconds of quiet before the screen lets the conversation go
function turn(who) {  // the turn being spoken now, or a new one
  const t = talk.turns[talk.turns.length - 1];
  if (t && t.who === who && t.open) return t;
  if (t) t.open = false;
  const n = {who, text: '', open: true, live: who === 'you'};
  talk.turns.push(n);
  talk.turns = talk.turns.slice(-6);
  return n;
}
function drawTalk() {
  talk.last = Date.now();
  const show = talk.turns.filter(t => t.text || t.live).slice(-4);
  $('#convo').innerHTML = show.map((t, i) => `<div class="turn ${t.who}${t.live && t.open ? ' live' : ''}${i < show.length - 2 ? ' old' : ''}">
    <span class="who">${t.who === 'you' ? 'You' : 'Batsy'}</span><p>${esc(t.text || (t.who === 'you' ? 'Listening…' : ''))}</p></div>`).join('');
  $('#live').classList.toggle('has-talk', show.length > 0);
}
setInterval(() => {  // after a few quiet minutes the screen goes back to calm
  if (talk.turns.length && live.state === 'idle' && Date.now() - talk.last > QUIET_AFTER * 1000) {
    talk.turns = []; drawTalk(); talk.last = 0;
  }
}, 5000);

// --- a ruled sheet: three columns (the print | the clock and the camera | the company and the day) -----------------------
let data = {};
const inr = n => '₹' + Math.round(n || 0).toLocaleString('en-IN');
const hhmm = t => new Date(t).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'});
const row = (k, v, cls = '') => `<div class="r ${cls}"><span>${k}</span><b>${v}</b></div>`;
const sq = s => `<i class="sq ${s}"></i>`;  // a flat square: filled = holding, outlined = off, red = wrong

function heat(val, tgt, kind) {  // holding its target: plain. Heating: outlined. Should be hot and isn't: red
  if (!tgt) return 'off';
  if (kind === 'hot' && tgt < 150) return 'bad';
  return Math.abs(val - tgt) <= (kind === 'hot' ? 8 : 4) ? 'ok' : 'warm';
}

function drawLeft(d) {
  const p = d.printer || {}, run = p.connected && (p.printing || p.paused), warm = p.connected && ((p.hotend_target || 0) > 0 || (p.bed_target || 0) > 0);
  const nb = $('#n-print'); nb.hidden = !run;  // the night screen's one glowing line
  if (run) { nb.classList.toggle('paused', !!p.paused); nb.querySelector('i').style.width = `${clamp(p.progress) || 1}%`; nb.querySelector('span').textContent = `${Math.round(p.progress || 0)}%`; }
  body.classList.toggle('printing', !!run);
  const sn = heat(p.hotend, p.hotend_target, 'hot'), sb = heat(p.bed, p.bed_target, 'bed');
  const bad = run && !p.paused && sn === 'bad', alert = $('#alert');
  alert.hidden = !bad; body.classList.toggle('alarm', bad);
  if (bad) alert.innerHTML = `<b>NOZZLE COLD</b> It should be printing at ${Math.round(p.hotend_target || 0)}° and nothing is heating it. Go and look at the printer.`;
  const pct = run ? Math.round(p.progress || 0) : 0, left = p.remaining_s, ly = p.layer;
  const sp = (d.shop || {}).printing, due = sp && sp.due ? new Date(sp.due + 'T00:00') : null, days = due ? Math.ceil((due - Date.now()) / 864e5) : null;
  const lo = (d.filament || {}).loaded ? ((d.filament.spools || []).find(x => x.id === d.filament.loaded.id)) : null;
  const title = (p.job || '').split(' · ')[0].replace(/^\d+\s+/, '');
  $('#left').innerHTML = `<h2>${run ? (p.paused ? 'PAUSED' : 'PRINTING') : warm ? 'WARMING UP' : 'PRINTER'}</h2>
    ${run ? '<div class="holo-slot"></div>' : `<div class="big nil">—</div>`}
    <div class="track ${p.paused ? 'paused' : ''}"><i style="width:${run ? Math.max(pct, 0.5) : 0}%"></i></div>
    <div class="job">${title ? esc(title) : p.connected ? 'Nothing running' : 'Printer not connected'}</div>
    ${sp ? `<div class="for"><b>${esc(sp.customer || '')}</b>${sp.copies > 1 ? `, copy ${sp.copy} of ${sp.copies}` : ''}${due ? ` · <span class="${days <= 2 ? 'hot' : ''}">due ${due.toLocaleDateString([], {day: 'numeric', month: 'short'})}</span>` : ''}</div>` : ''}
    <div class="rows">
    ${run ? row('Time left', left ? dur(Math.round(left)) : '—') + row('Done at', left ? hhmm(Date.now() + left * 1000) : '—') : ''}
    ${run && ly ? row('Layer', `${ly.n}<u> / ${ly.of}</u>`) + row('Height', `${ly.z}<u> / ${ly.zmax} mm</u>`) : ''}
    ${row('Nozzle', `${Math.round(p.hotend || 0)}°<u> / ${Math.round(p.hotend_target || 0)}°</u> ${sq(sn)}`, sn === 'bad' ? 'bad' : '')}
    ${row('Bed', `${Math.round(p.bed || 0)}°<u> / ${Math.round(p.bed_target || 0)}°</u> ${sq(sb)}`)}
    ${lo ? row('Spool', `${Math.round(lo.left_g)}<u> g · ${esc(lo.colour)}</u>`) : ''}
    </div>`;
  placeHolo(run, d.holo);
  const cam = $('#cam'), has = !!p.cam;
  if (has && cam.dataset.u !== p.cam) { cam.dataset.u = p.cam; cam.src = p.cam; }
  $('#camf').classList.toggle('none', !has); $('#camt').textContent = has ? 'LIVE' : 'OFF';
}

function drawRight(d) {
  const b = d.batsy || {}, s = d.shop || {}, c = s.counts || {}, m = s.month || {}, out = [];
  out.push(`<h2>COMPANY</h2><div class="big money ${(m.profit || 0) < 0 ? 'neg' : ''}">${inr(m.profit)}</div><div class="sub">profit, last 30 days</div>
    <div class="rows">${row('Owed to you', inr(m.owed))}${row('In work · ready', `${(c.confirmed || 0) + (c.printing || 0)}<u> · </u>${c.ready || 0}`)}${row('Print queue', s.queue_hours != null ? Math.round(s.queue_hours) + '<u> h</u>' : '—')}</div>`);
  const coming = (b.coming || (b.today || []).map(t => ({...(typeof t === 'string' ? {text: t} : t), when: 'today'}))).slice(0, 3);
  out.push(`<h2>COMING UP</h2><div class="rows">${coming.map(t => `<div class="r big2${t.done ? ' done' : ''}"><span>${esc(t.text)}</span><b class="${t.when === 'today' || /^today/.test(t.when || '') ? 'hot' : ''}">${esc(t.when || '')}</b></div>`).join('') || '<div class="r"><span class="dim">Nothing on the list</span></div>'}</div>`);
  const w = [];
  for (const t of (d.tracking || []).slice(0, 2)) { const r = t.round || t.next, when = r && r.when ? new Date(r.when.length > 10 ? r.when : r.when + 'T00:00') : null;
    w.push(`<div class="r big2 two"><span>${esc(t.name)}<small>${r ? esc(r.what) + (when ? ' · ' + when.toLocaleDateString([], {day: 'numeric', month: 'short'}) : '') : t.kind === 'project' ? esc(t.next_step || '') : 'reading its pages for dates'}</small></span><b class="hot">${t.left_s != null ? countdown(t.left_s) : t.kind === 'project' ? t.done + '/' + t.total : ''}</b></div>`); }
  for (const q of (d.parcels || []).filter(x => !x.delivered).slice(0, 1)) w.push(`<div class="r big2"><span>${esc((q.item || q.shop || '').split(/[|(]/)[0].slice(0, 26))}</span><b>${esc((q.expected || '').replace('est. ', ''))}</b></div>`);
  if (w.length) out.push(`<h2>WATCHING</h2><div class="rows">${w.join('')}</div>`);
  const ms = (d.machines || []).slice(0, 3);
  $('#mach').innerHTML = ms.map(m => `${esc(m.name).toUpperCase()} <b class="${m.online && (m.temp ?? 0) >= 90 ? 'hot' : ''}">${m.online ? Math.round(m.temp ?? 0) + '°' : 'off'}</b>`).join('<i></i>');
  $('#right').innerHTML = out.join('');
  const mu = d.music, u = d.claude;
  $('#music').textContent = mu && mu.title ? `♪ ${mu.title} — ${mu.artist || ''}${mu.playing ? '' : ' (paused)'}` : '';
  $('#usage').textContent = u ? `CLAUDE  ${Math.round(clamp((u.session || {}).pct))}% of 5 h  ·  ${Math.round(clamp((u.week || {}).pct))}% of week` : '';
}

function render(d) {
  data = d;
  const jobs = (d.jobs || []).slice(0, 2);  // what's running right now (agents), as small chips
  $('#pins').innerHTML = (d.private ? '<div class="pin"><b>PRIVATE</b> not watching</div>' : '') + jobs.map(j => `<div class="pin"><i></i><b>${esc(j.label)}</b>${j.step ? ` ${esc(j.step).slice(0, 40)}` : ''} <span>${dur(j.secs || 0)}</span></div>`).join('');
  const asks = d.asks || [];  // a question Batsy is waiting on: pinned until it's answered
  $('#ask').hidden = !asks.length;
  $('#ask').innerHTML = asks.length ? `<b>WAITING FOR YOU</b> ${esc(asks[0].question)}` : '';
  drawLeft(d); drawRight(d); drawWall(d);
}

// the wall behind the glass: your pictures, one every 40 s, cross-fading
let wpList = [], wpIdx = -1, wpTop = 0;
function wpNext() {
  if (!wpList.length) return;
  wpIdx = (wpIdx + 1) % wpList.length; wpTop ^= 1;
  const on = $('#wp' + wpTop), off = $('#wp' + (wpTop ^ 1));
  on.style.backgroundImage = `url("${wpList[wpIdx]}")`; on.classList.add('show'); off.classList.remove('show');
}
function drawWall(d) {
  const l = d.wallpapers || [];
  if (l.join() !== wpList.join()) { wpList = l; wpIdx = -1; wpNext(); }
}
setInterval(wpNext, 40000);

// --- Batsy live: the wave -------------------------------------------------------------------------------------------
const live = {state: 'idle', level: 0, target: 0, env: null, envT0: 0, envDt: 0.04, t0: performance.now()};
const canvas = $('#wave'), ctx = canvas.getContext('2d');
function size() { canvas.width = canvas.offsetWidth * devicePixelRatio; canvas.height = canvas.offsetHeight * devicePixelRatio; fit(); }
let fitK = 0;
function fit() {  // the frame is 1366x768, scaled to the window: (the window may be hidden or still sizing when this runs, so it also re-checks every second)
  const w = innerWidth || document.documentElement.clientWidth || 1366, h = innerHeight || document.documentElement.clientHeight || 768;
  const k = Math.max(0.3, Math.min(w / 1366, h / 768));
  if (Math.abs(k - fitK) > 0.001) { fitK = k; $('#orbit').style.transform = `translate(-50%, -50%) scale(${k})`; }
}
setInterval(fit, 1000); fit();
addEventListener('resize', size); size();

function setState(s) {
  live.state = s;
  $('#live').className = 'stage ' + s + (talk.turns.length ? ' has-talk' : '');
  $('#state').textContent = {idle: 'Idle', listen: 'Listening', think: 'Thinking', speak: 'Speaking'}[s] || s;
}

let lastFrame = 0;
const FPS = {idle: 12, think: 20, listen: 30, speak: 30};  // calm when calm: this laptop runs hot
function draw(now) {
  requestAnimationFrame(draw);
  if (!body.classList.contains('on') || now - lastFrame < 1000 / (FPS[live.state] || 12)) return;
  lastFrame = now;
  const W = canvas.width, H = canvas.height, t = (now - live.t0) / 1000;
  // how loud right now: your mic while listening, Batsy's own sentence while speaking
  if (live.state === 'speak' && live.env) {
    const i = Math.max(0, Math.floor(((now - live.envT0) / 1000) / live.envDt));
    live.target = i < live.env.length ? live.env[i] : 0.05;
  } else if (live.state === 'think') live.target = 0.18 + 0.08 * Math.sin(t * 2.2);
  else if (live.state !== 'listen') live.target = 0.06;
  if (!Number.isFinite(live.target)) live.target = 0.06;
  live.level += (live.target - live.level) * (live.state === 'speak' ? 0.35 : 0.18);
  if (!Number.isFinite(live.level)) live.level = 0.06;  // one bad value must never freeze the wave
  ctx.clearRect(0, 0, W, H);
  const colour = live.state === 'listen' ? [56, 225, 255] : live.state === 'idle' ? [141, 149, 165] : [255, 194, 14];
  if (live.state === 'idle') return;
  const cx = W / 2, cy = H / 2, r0 = W * 0.426, amp = W * 0.05 * Math.max(0.03, live.level);
  ctx.beginPath();
  for (let i = 0; i <= 240; i++) {
    const a = i / 240 * Math.PI * 2, r = r0 + amp * (Math.sin(a * 7 + t * 2.4) * 0.6 + Math.sin(a * 11 - t * 3.1) * 0.4);
    const x = cx + r * Math.cos(a), y = cy + r * Math.sin(a);
    i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
  }
  ctx.closePath(); ctx.strokeStyle = live.state === 'speak' ? '#ff5a2a' : '#ece8df'; ctx.lineWidth = 2 * devicePixelRatio; ctx.stroke();
}
requestAnimationFrame(draw);

// --- commands from Batsy ------------------------------------------------------------------------------------------
const handlers = {
  appear() { body.classList.add('on'); size(); },
  away() { body.classList.remove('on'); },
  night(m) { body.classList.toggle('night', !!m.on); },
  blackout(m) { body.classList.toggle('blackout', !!m.on); },  // he's away (roomwatch.py): nothing but black
  data(m) { render(m); },
  holo(m) { holoLoad(m.shape, m.key); },
  state(m) {  // the window opening mid-conversation: what was just said
    setState(m.state || 'idle');
    if (m.you && !talk.turns.length) { const t = turn('you'); t.text = m.you; t.live = false; t.open = false; }
    if (m.said && !talk.turns.some(t => t.who === 'batsy')) { const t = turn('batsy'); t.text = m.said; t.open = false; }
    drawTalk();
  },
  listen() { const t = turn('you'); t.live = true; setState('listen'); drawTalk(); },
  level(m) { if (live.state === 'listen') live.target = Math.max(0, Math.min(1, +m.v || 0)); },
  partial(m) { const t = turn('you'); t.text = m.text || ''; t.live = true; drawTalk(); },
  heard(m) { const t = turn('you'); t.text = m.text || t.text; t.live = false; t.open = false; drawTalk(); },
  think() {
    const t = talk.turns[talk.turns.length - 1];
    if (t && t.who === 'you') { t.live = false; t.open = false; if (!t.text) talk.turns.pop(); }
    setState('think'); drawTalk();
  },
  say(m) {
    const t = turn('batsy');
    t.text = (t.text ? t.text + ' ' : '') + (m.text || '');
    setState('speak'); drawTalk();
  },
  speakwave(m) { live.env = m.env || null; live.envDt = +m.dt || 0.04; live.envT0 = performance.now(); if (live.state !== 'speak') setState('speak'); },
  status(m) { $('#status').textContent = m.text || ''; },
  quiet() { setState('idle'); },
  done() {
    const t = talk.turns[talk.turns.length - 1];
    if (t) { t.open = false; t.live = false; if (!t.text) talk.turns.pop(); }
    setState('idle'); $('#status').textContent = ''; drawTalk();
  },
};
// "open what Rehaan sent": his files as big previews; a tap (or 2 minutes) closes them
let filesTimer = 0;
const closeFiles = () => { $('#filesview').hidden = true; clearTimeout(filesTimer); };
$('#filesview').addEventListener('click', closeFiles);
handlers.files = m => {
  const ICON = {model: '🧊', pdf: '📄', image: '🖼', text: '📝'};
  const esc = t => String(t ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  $('#filesview h2').textContent = m.title || 'Files';
  $('#filesview .fv-grid').innerHTML = (m.items || []).map(f => `<figure><div class="pic">${f.thumb
    ? `<img src="${f.thumb}" alt="">` : `<span>${ICON[f.kind] || '📦'}</span>`}</div>
    <figcaption>${esc(f.name)}${f.size ? `<small>${esc(f.size)}</small>` : ''}</figcaption></figure>`).join('');
  $('#filesview').hidden = false;
  clearTimeout(filesTimer); filesTimer = setTimeout(closeFiles, 120000);
};
handlers.files_close = closeFiles;
// after a phone call: the summary and the conversation; a tap (or 3 minutes) closes it
let callTimer = 0;
const closeCall = () => { $('#callview').hidden = true; clearTimeout(callTimer); };
$('#callview').addEventListener('click', closeCall);
handlers.call_close = closeCall;
for (const k of ['listen', 'heard', 'files']) {  // talking to Batsy again (or something new shown): the call card goes
  const h = handlers[k]; handlers[k] = m => { closeCall(); h && h(m); };
}
handlers.call = m => {
  const esc = t => String(t ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  $('#callview h2').textContent = m.title || 'Call';
  $('#callview .cv-sum').textContent = m.summary || '';
  $('#callview .cv-talk').innerHTML = (m.said || []).slice(-10).map(([w, t]) =>
    `<li class="${w === 'Batsy' ? 'batsy' : ''}"><b>${esc(w)}</b>${esc(t)}</li>`).join('');
  $('#callview').hidden = false;
  clearTimeout(callTimer); callTimer = setTimeout(closeCall, 60000);
};
// --- the media panel: what the overlay used to show (a picture, a card, the live camera, the 3D model) ------------
const media = {image: null, card: null, camera: false, model: false};
let viewer = null;
function getViewer() {
  if (viewer) return viewer;
  try {
    viewer = new Viewer($('#viewer'), send);
  } catch (e) {  // no WebGL: say so in the frame instead of breaking the cockpit
    console.warn('3D view unavailable: ' + e.message);
    const root = $('#viewer'), noop = () => {};
    root.querySelector('.hud .message').textContent = 'The 3D view needs graphics acceleration, which isn’t working right now.';
    viewer = {show: on => (root.hidden = !on), setState: async st => { root.querySelector('.hud .lines').textContent = (st.hud || []).join('\n'); },
              orbit: noop, zoom: noop, frame: noop, snapshot: () => null};
  }
  return viewer;
}
function layoutMedia() {
  const on = !!(media.image || media.card || media.camera || media.model);
  body.classList.toggle('media', on);
  $('#mediaview').hidden = !on;
  $('#mv-pic').hidden = !(media.image || media.camera) || (media.model && !media.camera);
  $('#mv-pic').classList.toggle('live', media.camera);
  $('#mv-card').hidden = !media.card || media.camera || media.model;
  if (viewer || media.model) getViewer().show(media.model && !media.camera);
  if (on) size();
}
function showPic(url, caption, live) {
  const img = new Image();
  img.src = url;
  img.decode().then(() => {  // swap only once decoded: no flicker on the live feed
    $('#mv-pic img').src = url;
    if (!live) $('#mv-pic figcaption').textContent = caption || '';
  }).catch(() => {});
}
function renderCard(title, text) {
  $('#mv-card h2').textContent = title || '';
  const el = $('#mv-card .body');
  el.replaceChildren();
  let list = null;
  for (const raw of String(text || '').split('\n')) {
    const line = raw.trim();
    if (!line) { list = null; continue; }
    const bullet = line.match(/^[-*•]\s+(.*)/);
    if (bullet) {
      if (!list) { list = document.createElement('ul'); el.appendChild(list); }
      const li = document.createElement('li'); li.textContent = bullet[1]; list.appendChild(li);
    } else {
      list = null;
      const p = document.createElement('p'); p.textContent = line; el.appendChild(p);
    }
  }
}
function clearMedia(camera) {
  media.image = null; media.card = null; media.model = false;
  if (camera) { media.camera = false; $('#mv-pic img').removeAttribute('src'); }
  layoutMedia();
}
Object.assign(handlers, {
  image(m) { media.image = m.url; showPic(m.url, m.caption); layoutMedia(); },
  card(m) { media.card = [m.title, m.text]; renderCard(m.title, m.text); layoutMedia(); },
  camera(m) {
    media.camera = !!m.on;
    if (media.camera) { media.card = null; $('#mv-pic figcaption').textContent = 'Live camera. Ask me what I see.'; }
    else { media.image = null; $('#mv-pic img').removeAttribute('src'); }
    layoutMedia();
  },
  frame(m) { if (media.camera) showPic(m.url, '', true); },
  camera_caption(m) {
    $('#mv-pic').classList.toggle('looking', !!m.looking);
    $('#mv-pic figcaption').textContent = m.looking ? 'Looking…' : 'Live camera. Ask me what I see.';
  },
  model3d(m) { media.model = !!m.on; if (media.model) { media.image = null; media.card = null; } layoutMedia(); },
  model_state(m) { getViewer().setState(m).catch(e => console.error('3d', e)); },
  model_orbit(m) { getViewer().orbit(m.azimuth, m.elevation); },
  model_zoom(m) { getViewer().zoom(m.factor); },
  media_clear(m) { clearMedia(!!m.camera); },
});
{  // a fresh "Batsy": last turn's picture and card make way (a live camera or model stays)
  const h = handlers.listen;
  handlers.listen = m => { if (m && m.fresh) { media.image = null; media.card = null; layoutMedia(); } h(m); };
}
$('#mv-close').addEventListener('click', () => { clearMedia(true); send({event: 'media_closed'}); });
{  // the 3D view draws on its own clock, only while a model is up
  let last = performance.now();
  const loop = now => { requestAnimationFrame(loop); if (viewer && media.model) viewer.frame((now - last) / 1000, now); last = now; };
  requestAnimationFrame(loop);
}

window.batsy = {get viewer() { return getViewer(); }, cmd(m) { try { (handlers[m.cmd] || (() => {}))(m); } catch (e) { console.error('cockpit ' + m.cmd + ': ' + e); } }};


// --- the print as a hologram: the model itself fills in, layer by layer, turning slowly ---------------------------------
const holo = {tilt: undefined, fromTop: false, layers: 0, shape: null, key: '', shown: 0, target: 0, busy: false, paused: false, last: 0, on: false};
function holoLoad(s, key) {
  if (!s || !s.segs) return;
  const raw = atob(s.segs), buf = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) buf[i] = raw.charCodeAt(i);
  const q = new Int16Array(buf.buffer), k = 1 / s.scale, v = new Float32Array(q.length);
  for (let i = 0; i < q.length; i++) v[i] = q[i] * k;
  const [x0, x1, y0, y1, , z1] = s.bbox;
  let at = 0; const rings = s.ring_len.map((len, i) => { const r = {from: at, to: at + len, layer: s.ring_layer[i], z: s.ring_z[i]}; at += len; return r; });
  holo.shape = {v, rings, cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, zc: z1 / 2, ext: Math.max(x1 - x0, y1 - y0, z1)};
  holo.key = key; holo.shown = 0;
}
const holoBox = $('#holo-box');   // the canvas is kept and moved into each new slot: the column is rebuilt on every update
function placeHolo(run, h) {
  const slot = document.querySelector('.holo-slot');
  holo.on = !!(run && slot && holo.shape);
  if (slot && holoBox.parentNode !== slot) slot.appendChild(holoBox);
  holoBox.hidden = !holo.on;
  if (!holo.on) return;
  const p = (data && data.printer) || {};
  holo.busy = !!run; holo.paused = !!p.paused;
  if (h && h.tilt != null) holo.tilt = h.tilt * Math.PI / 180;   // the angle is set on the web page (Live), one for every screen
  if (h && h.layer != null) { holo.target = h.layer; holo.layers = h.layers || holo.layers; }
}
function holoFrame(t) {
  requestAnimationFrame(holoFrame);
  if (!holo.on || !body.classList.contains('on') || t - holo.last < 40) return;
  holo.last = t;
  const cv = $('#holo'), css = cv.clientWidth, cssH = cv.clientHeight; if (!css || !cssH) return;
  const dpr = Math.min(2, devicePixelRatio || 1);
  if (cv.width !== Math.round(css * dpr) || cv.height !== Math.round(cssH * dpr)) { cv.width = Math.round(css * dpr); cv.height = Math.round(cssH * dpr); }
  const c = cv.getContext('2d'); c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, css, cssH);
  const S = holo.shape; if (!S) return;
  const th = t / 1000 * 0.2, tilt = holo.tilt ?? 0.44, ct = Math.cos(th), st = Math.sin(th), cp = Math.cos(tilt), sp = Math.sin(tilt);
  holo.shown += (holo.target - holo.shown) * 0.05;
  const cur = holo.shown, v = S.v, k = Math.min(css, cssH) * 0.78 / S.ext, X = css / 2, Y = cssH * 0.5, N = S.rings.length;
  const P = (x, y, z) => { const a = x - S.cx, b = y - S.cy, h = z - S.zc, xr = a * ct - b * st, yr = a * st + b * ct; return [X + xr * k, Y - (h * cp + yr * sp) * k]; };
  const trace = (r, dy) => { c.beginPath(); let px = NaN, py = NaN;
    for (let i = r.from * 4; i < r.to * 4; i += 4) { const [ax, ay] = P(v[i], v[i + 1], r.z), [bx, by] = P(v[i + 2], v[i + 3], r.z);
      if (ax !== px || ay !== py) c.moveTo(ax, ay + dy); c.lineTo(bx, by + dy); px = bx; py = by; } c.closePath(); };
  let edge = -1;   // the slab at the front of the fill: where the model is being built right now
  const stride = Math.max(1, Math.round(N / 80));   // the skeleton: crisp wire rings, not every layer
  for (let n = 0; n < N; n++) {   // bottom to top: each slab covers the one below, so the filled part reads as a solid body
    const r = S.rings[n], on = holo.fromTop ? r.layer >= holo.layers - cur : r.layer <= cur, f = n / Math.max(1, N - 1);
    const gap = n ? Math.max(1, (r.z - S.rings[n - 1].z) * cp * k) : 2;
    if (on) {
      if (edge < 0 || !holo.fromTop) edge = n;
      trace(r, gap); c.fillStyle = `rgb(${Math.round(120 + 40 * f)},${Math.round(62 + 26 * f)},12)`; c.fill('evenodd');
      trace(r, 0); c.fillStyle = `rgb(${Math.round(240 + 15 * f)},${Math.round(150 + 50 * f)},${Math.round(30 + 40 * f)})`; c.fill('evenodd');
    } else if (n % stride === 0) {   // not built yet: the blue skeleton of the model
      trace(r, 0); c.strokeStyle = 'rgba(120,200,255,.55)'; c.lineWidth = 1; c.stroke();
    }
  }
  if (edge >= 0 && holo.busy) {   // the layer being printed right now glows white-hot
    const r = S.rings[edge]; trace(r, 0); c.fillStyle = holo.paused ? 'rgba(255,170,60,.95)' : 'rgba(255,248,215,.95)'; c.fill('evenodd');
    c.save(); c.globalCompositeOperation = 'lighter'; c.strokeStyle = 'rgba(255,200,90,.6)'; c.lineWidth = 3; c.stroke(); c.restore();
  }
}
requestAnimationFrame(holoFrame);
