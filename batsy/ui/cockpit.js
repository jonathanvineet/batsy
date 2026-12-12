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
function tick() {
  const d = new Date();
  $('#hm').textContent = $('#n-hm').textContent = d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hour12: false});
  $('#date').textContent = d.toLocaleDateString([], {weekday: 'long', day: 'numeric', month: 'long'});
}
tick(); setInterval(tick, 5000);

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

// --- the cards ------------------------------------------------------------------------------------------------------
let data = {};
function render(d) {
  data = d;
  // top: what's running right now (agents), as small chips
  const jobs = (d.jobs || []).slice(0, 2);
  $('#pins').innerHTML = (d.private ? '<div class="pin">🔒 <b>Private</b> · not watching</div>' : '') + jobs.map(j => `<div class="pin"><i></i><b>${esc(j.label)}</b>${j.step ? ` · ${esc(j.step).slice(0, 40)}` : ''}
    <span>${dur(j.secs || 0)}</span></div>`).join('');
  // a question Batsy is waiting on: pinned until it's answered
  const asks = d.asks || [];
  $('#ask').hidden = !asks.length;
  $('#ask').innerHTML = asks.length ? `<b>Waiting for you</b><span>${esc(asks[0].question)}</span>` : '';
  drawMusic(d.music);
  drawPrinter(d.printer, d.filament || {spools: []});
  drawRot(false);
}

function drawMusic(m) {
  const on = !!(m && m.title && m.playing);
  $('#c-music').hidden = !on;
  if (!on) return;
  $('#c-music .body').innerHTML = `<div class="mu">${m.art ? `<img src="${esc(m.art)}" alt="">` : ''}<div class="t">
    <div class="line">${esc(m.title)}</div><div class="sub">${esc(m.artist || '')}</div>
    <div class="sub">▶ ${esc(m.device || 'playing')}</div></div></div>`;
}

function drawPrinter(p, fil) {
  const busy = p && p.connected && (p.printing || p.paused || (p.hotend_target || 0) > 0 || (p.bed_target || 0) > 0);
  const run = p && p.connected && (p.printing || p.paused);  // for the night screen's bar
  const nb = $('#n-print');  // the night screen: one glowing line for the print
  nb.hidden = !run;
  if (run) {
    nb.classList.toggle('paused', !!p.paused);
    nb.querySelector('i').style.width = `${Math.max(1, Math.min(100, p.progress || 0))}%`;
    nb.querySelector('span').textContent = `${Math.round(p.progress || 0)}%`;
  }
  $('#c-printer').hidden = !busy;
  if (!busy) return;
  const lo = fil.loaded ? (fil.spools || []).find(x => x.id === fil.loaded.id) : null;
  const printing = p.printing || p.paused, pct = printing ? p.progress || 0 : 0, left = p.remaining_s;
  const what = printing ? esc((p.job || '').split(' · ')[0]) : 'Heating';
  const when = p.paused ? 'Paused' : printing && left ? `${dur(Math.round(left))} left</div><div class="sub">done at ${new Date(Date.now() + left * 1000)
    .toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'})}` : printing ? 'Printing' : `${Math.round(p.hotend || 0)}° · bed ${Math.round(p.bed || 0)}°`;
  $('#c-printer .body').innerHTML = `<div class="pr"><svg viewBox="0 0 64 64">${arc(28, pct, 'stroke:var(--signal)', 5)}${lo
      ? arc(20, lo.pct, `stroke:${vis(lo.hex)}`, 5) : ''}<text x="32" y="37">${printing ? Math.round(pct) + '%' : Math.round(p.hotend || 0) + '°'}</text></svg>
    <div class="pi"><div class="line">${what}</div><div class="sub">${when}</div>
    ${lo ? `<div class="sub${lo.left_g <= fil.low_g ? ' low' : ''}"><span class="sw" style="background:${vis(lo.hex)}"></span>${esc(lo.colour)} · ${Math.round(lo.left_g)} g</div>` : ''}</div></div>`;
}

// everything else takes turns in one card: only the ones with something to say
function pool(d) {
  const out = [], b = d.batsy || {};
  const coming = b.coming || (b.today || []).map(t => ({...(typeof t === 'string' ? {text: t} : t), when: 'today'}));
  if (coming.length || b.next_reminder) {
    const rem = b.next_reminder;
    out.push({key: 'coming', title: 'Coming up', html: `<div class="items">${coming.slice(0, 3).map(t => `<div class="item${t.done ? ' done' : ''}">
      <span>${esc(t.text)}</span><time>${esc(t.when || '')}</time></div>`).join('')}${rem && coming.length < 3 ? `<div class="item"><span>⏰ ${esc(rem.what)}</span>
      <time>${new Date(rem.at * 1000).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'})}</time></div>` : ''}</div>`});
  }
  for (const t of d.tracking || []) {
    if (t.kind === 'project') {
      const pct = t.total ? Math.round(100 * t.done / t.total) : 0;
      out.push({key: 'trk-' + t.name, title: 'Project', html: `<div class="trk"><div class="cd">${t.done}/${t.total}<small>steps</small></div>
        <div style="min-width:0;flex:1"><div class="big">${esc(t.name)}</div><div class="sub">Next · ${esc(t.next_step || 'all done')}</div>
        <div class="bar"><i style="width:${pct}%"></i></div></div></div>`});
    } else if (t.round || t.end) {
      const r = t.round || t.end;
      out.push({key: 'trk-' + t.name, title: 'Tracking', html: `<div class="trk">${t.left_s != null ? `<div class="cd">${countdown(t.left_s)}<small>left</small></div>` : ''}
        <div style="min-width:0"><div class="big">${esc(t.name)}</div><div class="sub">${esc(r.what)} · ${dayOf(r.when)}</div>
        ${t.end && t.round && t.end.when !== t.round.when ? `<div class="sub">Ends · ${dayOf(t.end.when)}</div>` : ''}</div></div>`});
    }
  }
  const parcels = (d.parcels || []).filter(p => !p.delivered);
  if (parcels.length) out.push({key: 'orders', title: 'On the way', html: `<div class="items">${parcels.slice(0, 2).map(p => {
    const what = p.item ? p.item.split(/[|(]/)[0].slice(0, 40) : `${p.shop} #${p.order}`;
    return `<div><div class="item"><span>${esc(what)}</span><em>${esc((p.expected || '').replace('est. ', ''))}</em></div>
      <div class="steps">${Array.from({length: (p.steps || 6) + 1}, (_, i) => `<i class="${i <= (p.step || 0) ? 'on' : ''}"></i>`).join('')}</div></div>`;
  }).join('')}</div>`});
  const r = d.research || {};
  if (r.active) out.push({key: 'research', title: 'Research', html: `<div class="big">${esc(r.active.name)}</div>
    <div class="sub">${r.active.notes} notes · ${r.active.sources} sources</div>`});
  const s = d.shop;
  if (s && ((s.counts || {}).confirmed || (s.counts || {}).printing || (s.counts || {}).ready || (s.next || []).length)) {
    const c = s.counts || {};
    out.push({key: 'shop', title: 'Company', html: `<div class="items">
      <div class="item"><span>In work</span><em>${(c.confirmed || 0) + (c.printing || 0)}</em></div>
      <div class="item"><span>Ready to deliver</span><em>${c.ready || 0}</em></div>
      ${(s.next || [])[0] ? `<div class="item"><span>Next · ${esc(s.next[0].part)}</span><em>×${s.next[0].left}</em></div>` : ''}</div>`});
  }
  const done = (d.done || []).slice(0, 3);
  if (done.length) out.push({key: 'done', title: 'Just finished', html: `<div class="items">${done.map(x => `<div class="item">
    <span><b class="${x.ok === false ? 'fail' : 'ok'}">${x.ok === false ? '✕' : '✓'}</b> ${esc(x.label)}</span><time>${ago(x.ago || 0)}</time></div>`).join('')}</div>`});
  const files = (d.files || []).slice(0, 3);
  if (files.length) out.push({key: 'files', title: 'Recent files', html: `<div class="items">${files.map(f => `<div class="item">
    <span>${esc(f.name)}</span><time>${esc(f.who)}</time></div>`).join('')}</div>`});
  const ms = d.machines || [];
  if (ms.length) out.push({key: 'machines', title: 'Machines', html: `<div class="machines">${ms.slice(0, 3).map(m => {
    if (!m.online) return `<div class="mc off"><div><div class="line">${esc(m.name)}</div><div class="sub">off</div></div></div>`;
    const temp = m.temp ?? 0, ram = m.ram ?? (m.ram_used_gb && m.ram_total_gb ? m.ram_used_gb / m.ram_total_gb * 100 : 0);
    const ring = (rr, pct, cls) => { const c = 2 * Math.PI * rr;
      return `<circle class="bg" cx="32" cy="32" r="${rr}"/><circle class="${cls}" cx="32" cy="32" r="${rr}" stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - clamp(pct) / 100)}"/>`; };
    return `<div class="mc${temp >= 90 ? ' hot' : ''}"><svg viewBox="0 0 64 64">${ring(28, m.cpu, 'cpu')}${ring(21, temp, 'tmp')}${ring(14, ram, 'ram')}
      <text x="32" y="36">${Math.round(temp)}°</text></svg><div><div class="line">${esc(m.name)}</div><div class="sub">CPU ${Math.round(m.cpu || 0)}%</div></div></div>`;
  }).join('')}</div>`});
  const c = d.claude;
  if (c) out.push({key: 'claude', title: 'Claude usage', html: `<div class="rings">${[['session', '5 hours'], ['week', 'This week']].map(([k, label]) => {
    const p = clamp((c[k] || {}).pct), cc = 2 * Math.PI * 26;
    return `<div class="rg"><svg viewBox="0 0 64 64"><circle class="bg" cx="32" cy="32" r="26"/><circle class="fg" cx="32" cy="32" r="26"
      stroke-dasharray="${cc}" stroke-dashoffset="${cc * (1 - p / 100)}" ${p >= 90 ? 'style="stroke:var(--bad)"' : ''}/></svg>
      <div><div class="big">${Math.round(p)}%</div><div class="sub">${label}</div></div></div>`;
  }).join('')}</div>`});
  return out;
}

const rot = {i: 0, key: null, at: 0};
const EVERY = 9000;  // ms per card
function drawRot(advance) {
  const cards = pool(data), el = $('#c-rot');
  if (!cards.length) { el.hidden = true; return; }
  el.hidden = false;
  let i = cards.findIndex(c => c.key === rot.key);
  if (i < 0) i = rot.i % cards.length;
  if (advance) i = (i + 1) % cards.length;
  const c = cards[i], changed = c.key !== rot.key;
  rot.i = i; rot.key = c.key;
  const paint = () => {
    el.querySelector('h3').textContent = c.title;
    el.querySelector('.body').innerHTML = c.html;
    el.querySelector('.dots').innerHTML = cards.length > 1 ? cards.map((_, k) => `<i class="${k === i ? 'on' : ''}"></i>`).join('') : '';
  };
  if (changed && advance) { el.classList.add('fade'); setTimeout(() => { paint(); el.classList.remove('fade'); }, 450); }
  else paint();  // (fresh data for the card already showing: no fade, no restart of its time)
}
setInterval(() => { if (body.classList.contains('on')) drawRot(true); }, EVERY);

// --- Batsy live: the wave -------------------------------------------------------------------------------------------
const live = {state: 'idle', level: 0, target: 0, env: null, envT0: 0, envDt: 0.04, t0: performance.now()};
const canvas = $('#wave'), ctx = canvas.getContext('2d');
function size() { const r = canvas.getBoundingClientRect(); canvas.width = r.width * devicePixelRatio; canvas.height = r.height * devicePixelRatio; }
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
  const mid = H * 0.5, amp = H * 0.4 * Math.max(0.04, live.level);
  for (let k = 0; k < 4; k++) {  // a few layered waves: the front one bright, the ones behind softer
    const freq = 1.3 + k * 0.55, speed = (live.state === 'think' ? 0.9 : 1.6) + k * 0.4, phase = k * 1.7;
    ctx.beginPath();
    for (let x = 0; x <= W; x += 7 * devicePixelRatio) {
      const u = x / W, taper = Math.sin(Math.PI * u) ** 1.6;  // calm at the edges, alive in the middle
      const y = mid + amp * taper * (Math.sin(u * Math.PI * 2 * freq + t * speed + phase) * 0.75
        + Math.sin(u * Math.PI * 2 * freq * 2.3 - t * speed * 1.3) * 0.25) * (1 - k * 0.18);
      x ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    }
    if (!k) {  // the glow: one wide, faint stroke under the bright one (a blur filter costs far more)
      ctx.strokeStyle = `rgba(${colour}, .16)`; ctx.lineWidth = 12 * devicePixelRatio; ctx.stroke();
    }
    ctx.strokeStyle = `rgba(${colour}, ${k ? 0.32 - k * 0.06 : 0.95})`;
    ctx.lineWidth = (k ? 1.5 : 3) * devicePixelRatio;
    ctx.stroke();
  }
}
requestAnimationFrame(draw);

// --- commands from Batsy ------------------------------------------------------------------------------------------
const handlers = {
  appear() { body.classList.add('on'); size(); drawRot(false); },
  away() { body.classList.remove('on'); },
  night(m) { body.classList.toggle('night', !!m.on); },
  data(m) { render(m); },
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
