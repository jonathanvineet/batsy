// The cockpit: everything at a glance. Data comes from batsy/cockpit.py ({cmd: "data"} every ~2 s while it's open);
// Batsy live comes as it happens (listen / think / say / heard / level / speakwave).
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const body = document.body;

// --- clock ---------------------------------------------------------------------------------------------------------
function tick() {
  const d = new Date();
  $('#hm').textContent = d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hour12: false});
  $('#date').textContent = d.toLocaleDateString([], {weekday: 'long', day: 'numeric', month: 'long'});
}
tick(); setInterval(tick, 5000);

const ago = s => s < 60 ? 'just now' : s < 3600 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`;
const dur = s => s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, '0')}s` :
  `${Math.floor(s / 3600)}h ${Math.floor(s % 3600 / 60)}m`;

// --- the picture ----------------------------------------------------------------------------------------------------
function render(d) {
  // happening now
  const jobs = d.jobs || [];
  $('#now ol').innerHTML = jobs.length ? jobs.map(j => {
    const pct = j.pct == null ? null : Math.max(2, Math.min(100, j.pct));
    return `<li><b>${esc(j.label)}</b><div class="step"><span>${esc(j.step || 'Working…')}</span><span>${dur(j.secs || 0)}</span></div>
      <div class="bar ${pct == null ? 'spin' : ''}"><i style="width:${pct ?? 0}%"></i></div></li>`;
  }).join('') : '<li class="empty">Nothing running. Batsy is ready.</li>';
  // waiting for you
  const asks = d.asks || [];
  $('#asks').hidden = !asks.length;
  $('#asks ol').innerHTML = asks.map(a => `<li>${esc(a.question)}</li>`).join('');
  // just finished
  const done = d.done || [];
  $('#done ol').innerHTML = done.length ? done.map(x => `<li><b>${esc(x.label)}</b><span class="${x.ok === false ? 'fail' : 'ok'}">
    ${x.ok === false ? '✕' : '✓'}</span> ${esc((x.result || '').slice(0, 90))} · ${ago(x.ago || 0)}</li>`).join('')
    : '<li class="empty">Nothing in the last half hour.</li>';

  // machines
  const ms = d.machines || [];
  // each machine: three rings, CPU outside, temperature in the middle, RAM inside; the numbers under it
  $('#machines .rows').innerHTML = ms.map(m => {
    if (!m.online) return `<div class="mc off"><svg viewBox="0 0 64 64">${[28, 21, 14].map(r => `<circle class="bg" cx="32" cy="32" r="${r}"/>`).join('')}</svg>
      <b>${esc(m.name)}</b><small>${m.online === false ? 'off' : 'checking'}</small></div>`;
    const temp = m.temp ?? 0, hot = temp >= 90, ram = m.ram ?? (m.ram_used_gb && m.ram_total_gb ? m.ram_used_gb / m.ram_total_gb * 100 : 0);
    const arc = (r, pct, cls) => { const c = 2 * Math.PI * r, v = Math.max(0, Math.min(100, pct || 0));
      return `<circle class="bg" cx="32" cy="32" r="${r}"/><circle class="${cls}" cx="32" cy="32" r="${r}" stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - v / 100)}"/>`; };
    const ai = m.ai && m.ai.serving ? `<em class="ai">🧠 ${esc((m.ai.model || 'AI').split(':')[0])}</em>` : '';
    return `<div class="mc${hot ? ' hot' : ''}"><svg viewBox="0 0 64 64">${arc(28, m.cpu, 'cpu')}${arc(21, temp, 'tmp')}${arc(14, ram, 'ram')}
      <text x="32" y="36">${Math.round(temp)}°</text></svg>
      <b>${esc(m.name)}${m.battery != null ? ` <small>${m.battery}%${m.charging ? '⚡' : ''}</small>` : ''}</b>
      <small class="v"><i class="k cpu"></i>${Math.round(m.cpu || 0)}% <i class="k ram"></i>${m.ram_used_gb != null ? m.ram_used_gb + '/' + m.ram_total_gb + 'G' : Math.round(ram) + '%'}</small>${ai}</div>`;
  }).join('') || '<p class="empty">No machines yet.</p>';
  $('#machines h2').innerHTML = 'Machines <span class="legend"><i class="k cpu"></i>CPU <i class="k tmp"></i>temp <i class="k ram"></i>RAM</span>';

  // connected devices (+ the printer)
  const dev = [...(d.devices || [])];
  if (d.printer) dev.unshift({name: '3D printer', online: !!d.printer.connected});
  const up = dev.filter(x => x.online).length;
  $('#devices ul').innerHTML = dev.map(x => `<li class="${x.online ? '' : 'down'}"><i class="dot ${x.online ? 'on' : 'off'}"></i>
    <span>${esc(x.name)}${x.via ? ` <small>· ${esc(x.via)}</small>` : ''}</span></li>`).join('');
  // parcels on their way (parcels.py): their own panel, the shop's order and the courier's latest status
  const parcels = d.parcels || [];
  $('#orders').hidden = !parcels.length;
  // what it is, then the courier's latest scan: what happened, where, when, and the expected day if it has one
  $('#orders ul').innerHTML = parcels.map(p => {
    const what = p.item ? p.item.replace(/\s+for$/, '').replace(/^\d+-Channel\s+\S+\s+/, '').split(/[|(]/)[0].slice(0, 30) : `${p.shop} #${p.order}`;
    const scan = [p.status, p.where, p.when ? parcelWhen(p.when) : ''].filter(Boolean).join(' · ');
    const done = p.delivered, est = (p.expected || '').startsWith('est.');
    return `<li class="${done ? 'done' : ''}"><div class="o-top"><b>${esc(what)}</b>
        <span class="o-eta${est ? ' est' : ''}">${done ? 'Delivered ✓' : esc((p.expected || '').replace('est. ', ''))}${est && !done ? '<small> est.</small>' : ''}</span></div>
      <div class="o-track">${Array.from({length: (p.steps || 6) + 1}, (_, i) => `<i class="${i <= (p.step || 0) ? 'on' : ''}"></i>`).join('')}</div>
      <small class="o-scan">${esc(scan)}${p.shop ? ` · ${esc(p.shop)}` : ''}</small></li>`;
  }).join('');
  const off = ms.filter(m => m.online === false).map(m => m.name);
  $('#health').textContent = `${up} of ${dev.length} devices online` + (off.length ? ` · ${off.join(', ')} off` : '');

  // claude
  const c = d.claude;
  $('#claude').innerHTML = c ? ['session', 'week'].map(k => ring(k === 'session' ? '5-hour' : 'Week', (c[k] || {}).pct)).join('') : '';

  renderWidgets(d);
}

function parcelWhen(iso) {  // "today 4:01 PM", "yesterday 9:10 AM", "Thu 2:30 PM"
  const d = new Date(iso), now = new Date(), day = 86400000;
  const t = d.toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'});
  const diff = Math.floor((new Date(now.toDateString()) - new Date(d.toDateString())) / day);
  return (diff === 0 ? 'today ' : diff === 1 ? 'yesterday ' : d.toLocaleDateString([], {weekday: 'short'}) + ' ') + t;
}

function gauge(label, value, pct, hot = false) {
  return `<div class="g ${hot ? 'hot' : ''}">${label}<b>${esc(value)}</b><div class="bar"><i style="width:${Math.min(100, pct || 0)}%"></i></div></div>`;
}
function ring(label, pct) {
  const p = Math.max(0, Math.min(100, pct || 0)), c = 2 * Math.PI * 14;
  return `<div class="ring"><svg viewBox="0 0 34 34"><circle class="bg" cx="17" cy="17" r="14"/><circle class="fg" cx="17" cy="17" r="14"
    stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - p / 100)}" ${p >= 90 ? 'style="stroke:var(--bad)"' : ''}/></svg>
    <span>${label}<br><b>${Math.round(p)}%</b></span></div>`;
}

function renderWidgets(d) {
  // printer
  // printer: outer ring = the print, inner ring = the loaded spool (its own colour); the other spools underneath
  const p = d.printer, fil = d.filament || {spools: []}, lo = fil.loaded ? fil.spools.find(x => x.id === fil.loaded.id) : null;
  // a dark filament (black) on a dark card: draw it a little lighter so the ring shows
  const vis = hex => { const n = parseInt((hex || '#999').slice(1), 16), l = ((n >> 16) + (n >> 8 & 255) + (n & 255)) / 3; return l < 70 ? '#6d6d72' : hex; };
  const ring = (r, pct, colour, w) => { colour = colour.startsWith('#') ? vis(colour) : colour; const c = 2 * Math.PI * r, v = Math.max(0, Math.min(100, pct || 0));
    return `<circle class="bg" cx="32" cy="32" r="${r}" style="stroke-width:${w}"/><circle cx="32" cy="32" r="${r}"
      style="stroke:${colour};stroke-width:${w}" stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - v / 100)}"/>`; };
  const printing = p && p.connected && (p.printing || p.paused), pct = printing ? (p.progress || 0) : 0;
  const centre = printing ? `${Math.round(pct)}%` : lo ? `${Math.round(lo.left_g)}g` : '–';
  const spoolLine = lo ? `<span class="sw" style="background:${lo.hex}"></span>${esc(lo.colour)} ${esc(lo.material)} · ${Math.round(lo.left_g)} g`
    : (fil.spools.length ? 'No spool loaded' : '');
  let info;
  if (!p || !p.connected) info = `<div class="line">Not connected</div>`;
  else if (printing) {
    const left = p.remaining_s;
    info = `<div class="line">${esc((p.job || '').split(' · ')[0])}</div><div class="sub" title="${Math.round(p.hotend || 0)}° / ${Math.round(p.bed || 0)}°">${
      p.paused ? 'Paused' : left ? `${dur(Math.round(left))} · ${new Date(Date.now() + left * 1000).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'})}` : 'Printing'}</div>`;
  } else info = `<div class="line">Idle</div><div class="sub">${Math.round(p.hotend || 0)}° · bed ${Math.round(p.bed || 0)}°</div>`;
  // a meter per spool: its colour filling up to how much is left, the grams under it; the loaded one outlined
  const meters = fil.spools.map(x => { const v = Math.max(0, Math.min(100, 100 * x.left_g / (x.total_g || 1)));
    return `<div class="mt${x.loaded ? ' on' : ''}${x.left_g <= fil.low_g ? ' low' : ''}" title="${esc(x.colour)} ${esc(x.material)}${x.loaded ? ' · loaded' : ''}">
      <i><b style="height:${v}%;background:${vis(x.hex)}"></b></i><small>${x.left_g >= 1000 ? (x.left_g / 1000).toFixed(1) + 'k' : Math.round(x.left_g)}</small></div>`; }).join('');
  const others = '';
  const html = `<div class="pr"><svg viewBox="0 0 64 64">${printing ? ring(28, pct, 'var(--signal)', 5) : ''}${lo ? ring(printing ? 20 : 26, lo.pct,
      lo.hex, printing ? 5 : 7) : ''}<text x="32" y="36">${centre}</text></svg>
    <div class="pi">${info}<div class="sub spl${lo && lo.left_g <= fil.low_g ? ' low' : ''}">${spoolLine}</div></div>
    ${meters ? `<div class="meters">${meters}</div>` : ''}</div>`;
  $('#w-printer .body').innerHTML = html;
  drawShop(d.shop);
  // music
  const m = d.music;
  $('#w-music .body').innerHTML = m && m.title ? `${m.art ? `<img src="${esc(m.art)}" alt="">` : ''}<div class="t">
    <div class="line">${esc(m.title)}</div><div class="sub">${esc(m.artist || '')}</div>
    <div class="sub">${m.playing ? '▶ playing' : '❚❚ paused'}${m.device ? ' · ' + esc(m.device) : ''}</div></div>` : '<p class="sub">Nothing playing</p>';
  // research
  const r = d.research || {};
  $('#w-research .body').innerHTML = r.active ? `<div class="line">${esc(r.active.name)}</div>
    <div class="sub">${r.active.notes} notes · ${r.active.sources} sources · on now</div>` + (r.all || []).filter(x => x.name !== r.active.name)
    .slice(0, 2).map(x => `<div class="sub">${esc(x.name)}</div>`).join('')
    : (r.all || []).length ? (r.all || []).slice(0, 3).map(x => `<div class="sub">${esc(x.name)} · ${x.sources} sources</div>`).join('')
    : '<p class="sub">No research yet</p>';
  // today (the to-dos under the clock) + the next reminder
  const b = d.batsy || {}, today = (b.today || []).map(t => typeof t === 'string' ? {text: t} : t);
  const rem = b.next_reminder;
  const coming = b.coming || today.map(t => ({...t, when: 'today'}));
  $('#w-today .body').innerHTML = (coming.length ? '<ul>' + coming.slice(0, 4).map(t => `<li class="${t.done ? 'done' : ''}"
      title="${esc(t.full || t.text)}"><span>${esc(t.text)}</span><time>${esc(t.when || '')}</time></li>`).join('') + '</ul>'
      : '<p class="sub">Nothing coming up</p>') +
    (rem && coming.length < 4 ? `<div class="sub rem">⏰ ${esc(rem.what)} · ${new Date(rem.at * 1000).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'})}</div>` : '');
  drawTracking(d.tracking || []);
}

// --- tracking (tracker.py): "keep track, I'm doing the hackathon": the next date, a countdown, the dates, the repo ----
const countdown = s => s == null ? '' : s <= 0 ? 'now' : s < 3600 ? `${Math.round(s / 60)}m` : s < 86400 * 2
  ? `${Math.floor(s / 3600)}h ${Math.round(s % 3600 / 60)}m` : `${Math.floor(s / 86400)}d ${Math.round(s % 86400 / 3600)}h`;
const dayOf = w => {
  const d = new Date(w.length > 10 ? w.replace(' ', 'T') : w + 'T00:00');
  return d.toLocaleDateString([], {weekday: 'short', day: 'numeric', month: 'short'}) +
    (w.length > 10 ? ' · ' + d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'}) : '');
};
function drawTracking(list) {
  // just what matters at a glance: when this round ends, when it all ends (everything else is in the brain note)
  $('#track').hidden = !list.length;
  if (!list.length) return;
  $('#track .body').innerHTML = list.map(t => {
    if (t.kind === 'project') {  // something you're making: steps done, and what's next
      const pct = t.total ? Math.round(100 * t.done / t.total) : 0;
      return `<div class="tr"><div class="tr-name">${esc(t.name)}</div>
        <div class="tr-left"><b>${t.done}/${t.total}</b><small>steps</small></div>
        <div class="tr-proj"><i style="width:${pct}%"></i></div>
        <dl class="tr-dates"><dt>Next · ${esc(t.next_step || 'all done')}</dt><dd></dd></dl></div>`;
    }
    const r = t.round, e = t.end;
    return `<div class="tr"><div class="tr-name">${esc(t.name)}</div>
      <div class="tr-left ${t.left_s != null && t.left_s < 86400 ? 'soon' : ''}">${r ? `<b>${countdown(t.left_s)}</b><small>left</small>` : ''}</div>
      <dl class="tr-dates">
        ${r ? `<dt>${esc(r.what)}</dt><dd>${dayOf(r.when)}</dd>` : '<dt>No deadline found yet</dt><dd></dd>'}
        ${e && (!r || e.when !== r.when) ? `<dt>Ends · ${esc(e.what)}</dt><dd>${dayOf(e.when)}</dd>` : ''}
      </dl>
      ${t.repo ? `<div class="repo">${esc(t.repo.name.split('/').pop())} · ${t.repo.today || 0} commits today</div>` : ''}</div>`;
  }).join('');
}

// --- Batsy live: the wave -------------------------------------------------------------------------------------------
const live = {state: 'idle', level: 0, target: 0, env: null, envT0: 0, envDt: 0.04, t0: performance.now()};
const canvas = $('#wave'), ctx = canvas.getContext('2d');
function size() { const r = canvas.getBoundingClientRect(); canvas.width = r.width * devicePixelRatio; canvas.height = r.height * devicePixelRatio; }
addEventListener('resize', size); size();

function setState(s) {
  live.state = s;
  $('#live').className = 'live ' + s;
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
    const i = Math.max(0, Math.floor(((now - live.envT0) / 1000) / live.envDt));  // (a frame can be stamped a hair
    live.target = i < live.env.length ? live.env[i] : 0.05;                           //  before the sentence arrived)
  } else if (live.state === 'think') live.target = 0.18 + 0.08 * Math.sin(t * 2.2);
  else if (live.state !== 'listen') live.target = 0.06;
  if (!Number.isFinite(live.target)) live.target = 0.06;
  live.level += (live.target - live.level) * (live.state === 'speak' ? 0.35 : 0.18);
  if (!Number.isFinite(live.level)) live.level = 0.06;  // one bad value must never freeze the wave
  ctx.clearRect(0, 0, W, H);
  const colour = live.state === 'listen' ? [56, 225, 255] : live.state === 'idle' ? [141, 149, 165] : [255, 194, 14];
  const mid = H * 0.46, amp = H * 0.34 * Math.max(0.04, live.level);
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
  appear() { body.classList.add('on'); size(); },
  away() { body.classList.remove('on'); },
  data(m) { render(m); },
  state(m) { setState(m.state || 'idle'); if (m.you) $('#you').textContent = m.you; if (m.said) $('#said').textContent = m.said; },
  listen(m) { if (m.fresh) { $('#you').textContent = ''; $('#said').textContent = ''; } setState('listen'); },
  level(m) { if (live.state === 'listen') live.target = Math.max(0, Math.min(1, +m.v || 0)); },
  partial(m) { $('#you').textContent = m.text || ''; },
  heard(m) { $('#you').textContent = m.text || ''; },
  think() { setState('think'); },
  say(m) {
    const s = $('#said');
    s.textContent = (live.state === 'speak' ? s.textContent + ' ' : '') + (m.text || '');
    setState('speak');
  },
  speakwave(m) { live.env = m.env || null; live.envDt = +m.dt || 0.04; live.envT0 = performance.now(); if (live.state !== 'speak') setState('speak'); },
  status(m) { $('#status').textContent = m.text || ''; },
  quiet() { setState('idle'); },
  done() { setState('idle'); $('#status').textContent = ''; },
};
window.batsy = {cmd(m) { try { (handlers[m.cmd] || (() => {}))(m); } catch (e) { console.error('cockpit ' + m.cmd + ': ' + e); } }};

// --- the company (batsy/shop/): what's printing, next up, the month ------------------------------------------------
function drawShop(s) {
  $('#shop').hidden = !s;
  if (!s) return;
  const inr = n => (n < 0 ? '−' : '') + '₹' + Math.abs(Math.round(n || 0)).toLocaleString('en-IN');
  const h = x => x < 1 ? `${Math.round(x * 60)}m` : `${Math.floor(x)}h ${String(Math.round(x % 1 * 60)).padStart(2, '0')}m`;
  const c = s.counts || {}, m = s.month || {};
  $('#shop .body').innerHTML = `<div class="sh-sum"><span><b>${c.quote || 0}</b>quotes</span><span><b>${(c.confirmed || 0) + (c.printing || 0)}</b>in work</span>
      <span class="${c.ready ? 'hot' : ''}"><b>${c.ready || 0}</b>to deliver</span><span><b>${h(s.queue_hours || 0)}</b>queued</span></div>
    ${s.printing ? `<div class="sh-now"><b>${esc(s.printing.part)}</b><small>${esc(s.printing.code)}${s.printing.customer ? ' · ' + esc(s.printing.customer) : ''}
      · ${Math.round(s.printing.progress || 0)}%</small><div class="bar"><i style="width:${s.printing.progress || 0}%"></i></div></div>` : ''}
    <ol>${(s.next || []).map(j => `<li><span>${esc(j.part)} <em>×${j.left}</em></span><small class="${j.status}">${j.status === 'failed' ? 'reprint' : j.status} · ${h(j.hours)}${j.due ? ' · due ' + esc(j.due) : ''}</small></li>`).join('')
      || '<li class="empty">Nothing queued</li>'}</ol>
    <div class="sh-money">30 days: <b>${inr(m.revenue)}</b> in · <b class="${(m.profit || 0) < 0 ? 'bad' : ''}">${inr(m.profit)}</b> profit${m.failure_loss ? ` · <b class="bad">${inr(m.failure_loss)}</b> lost (${m.failed_runs}/${m.runs})` : ''}${m.owed ? ` · ${inr(m.owed)} owed` : ''}</div>`;
}

