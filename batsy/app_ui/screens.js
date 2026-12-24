'use strict';
// Batsy's app: Print, Company, Calls, Files, Settings and More. (Core, Home and Chat are in app.js.) Each screen paints its last
// answer at once and then replaces it with the fresh one.
const lastGood = {};
fetchers.print = async () => {
  const [st, sl, cur, plate, sg] = await Promise.all([api('/api/status'), api('/api/slices').catch(() => lastGood.sl || {slices: []}), api('/api/slice').catch(() => lastGood.cur || null), api('/api/plate').catch(() => null), api('/api/slicing').catch(() => null)]);
  lastGood.sl = sl; if (cur) lastGood.cur = cur;   // a slow answer must not blank the cards for a poll
  return {st, sl, cur, plate, sg};
};
fetchers.company = async () => { const [ov, od, qu] = await Promise.all([api('/api/shop/overview'), api('/api/shop/orders?limit=200'), api('/api/shop/queue').catch(() => ({queue: []}))]); return {ov, od, qu: qu.queue || []}; };
fetchers.calls = () => api('/api/calls');
fetchers.files = async () => (await api('/api/files')).files || [];
const same = (v, d) => { const sig = sigOf(d); if (v.dataset.sig === sig) return true; v.dataset.sig = sig; return false; };

// --- PRINT: the printer, the picked model, how it sits (plate), the slice and its toolpaths ----------------------------------
let plateBusy = false;
async function plateDo(body) {
  if (plateBusy) return; plateBusy = true;   // one at a time: repeated taps used to start a slice each
  try { const r = await busy(body.pick !== undefined || body.start ? 'Slicing' : 'One moment', 'Batsy is working on it', api('/api/plate', body, 120000)); if (r && r.say) toast(r.say); } catch (e) { toast(e.message); }
  plateBusy = false; delete $('#view').dataset.sig; try { drawPrint($('#view'), await load('print')); } catch {}
}
function openFrame(src) {
  const f = document.createElement('div'); f.className = 'frame'; f.innerHTML = `<iframe src="${src}" title="3D view"></iframe>`; document.body.appendChild(f);
  const on = e => { if (e.data && e.data.closeSlice) { f.remove(); removeEventListener('message', on); } }; addEventListener('message', on);
}
function slicingCard(g) {   // what is being sliced right now: its name, the step, how long it has been going
  if (!g || !g.model) return '';
  const e = g.elapsed || 0, usual = g.last_secs || 0, pct = usual ? Math.min(95, Math.round(100 * e / usual)) : 0;
  const t = x => x < 60 ? x + ' s' : dur(x);
  return `<section class="card need" aria-labelledby="h-sg"><header><h2 id="h-sg">Slicing ${esc(g.model)}</h2><span class="tag">${esc(t(e))}</span></header>
    <p class="dim small">${esc(g.phase || 'Slicing')}${g.process ? ' · ' + esc(g.process) : ''}${usual ? ' · took about ' + esc(t(usual)) + ' last time' : ''}</p>
    <div class="bar" style="height:8px;border-radius:4px;background:#2a2c31;overflow:hidden"><div style="height:100%;width:${usual ? pct : 100}%;background:#ffc20e;opacity:${usual ? 1 : .35}"></div></div></section>`;
}
function cameraCard() {   // the printer camera as live video (a multipart stream: every picture as it is taken), and the timelapse count
  return `<section class="card" id="cam-card" aria-labelledby="h-cam"><header><h2 id="h-cam">Camera</h2><span class="tag" id="cam-tag">…</span></header>
    <img id="cam-img" class="slice-img" alt="Live view of the printer" src="/api/camera/stream?token=${encodeURIComponent(token)}&v=${Date.now()}"
      onerror="setTimeout(() => { this.src = '/api/camera/stream?token=' + encodeURIComponent(token) + '&v=' + Date.now(); }, 2000)"
      style="width:100%;border-radius:10px;background:#111;min-height:120px">
    <p class="dim small" id="cam-note" style="margin-top:8px"></p></section>`;
}
let camBusy = false, camRun = null;
async function camUpdate() {   // the tag and the timelapse count (the picture itself is the stream)
  if (camBusy) return; camBusy = true;
  try {
    const c = await api('/api/camera').catch(() => null);
    const tag = $('#cam-tag'), note = $('#cam-note');
    if (!tag) return;
    if (!c || !c.live) { tag.textContent = c && c.private ? 'private' : 'off'; if (note) note.textContent = c && c.private ? 'Private mode: the camera is let go.' : 'The camera is off or in use by another window.'; return; }
    tag.textContent = c.timelapse ? '● timelapse' : 'live'; tag.className = 'tag ' + (c.timelapse ? 'bad' : 'good');
    if (note) note.textContent = c.timelapse ? `Timelapse of ${c.timelapse.name}: ${c.timelapse.frames} pictures so far` : 'Live view.';
  } finally { camBusy = false; }
}
function plateCard(pl) {
  if (!pl) return '';
  const a = pl.asking, w = pl.waiting || [];
  if (a) return `<section class="card need" aria-labelledby="h-pl"><header><h2 id="h-pl">How should the ${esc(a.model)} sit?${a.of > 1 ? ` (${a.n} of ${a.of})` : ''}</h2><button class="btn small" data-plate="cancel">Cancel</button></header>
    <div class="opts">${a.options.map((o, k) => `<button class="opt ${o.best ? 'best' : ''}" data-pick="${k}"><span class="n">${k + 1}</span><img alt="" data-img="/api/plate/img?k=${k}&v=${a.v}"><small>${esc(o.how)}</small></button>`).join('')}</div></section>`;
  if (w.length) return `<section class="card need" aria-labelledby="h-pl"><header><h2 id="h-pl">${esc(w.length > 1 ? w.slice(0, -1).join(', ') + ' and ' + w[w.length - 1] : w[0])} waiting to slice</h2></header>
    <div class="row wrap"><button class="btn primary grow" data-start="choose">${w.length > 1 ? 'Choose positions' : 'Choose position'}</button><button class="btn grow" data-start="keep">As sent</button><button class="btn grow" data-start="best">Batsy picks</button></div></section>`;
  return '';
}
function modelCard(mp) {
  if (!mp || mp.state !== 'asking') return '';
  const i = mp.info || {};
  return `<section class="card" aria-labelledby="h-mp"><header><h2 id="h-mp">${esc(mp.name)}</h2><span class="tag ${i.fits ? 'good' : 'bad'}">${i.fits ? 'fits the bed' : 'too big'}</span></header>
    <iframe class="model3d" title="3D model, drag to turn" src="/app/model.html?src=${encodeURIComponent(mp.mesh || '')}&x=${i.x}&y=${i.y}&z=${i.z}"></iframe>
    <div class="kv" style="margin-top:12px"><div><span>Size</span><b>${i.x} × ${i.y} × ${i.z}</b></div><div><span>Weight</span><b>${i.grams ? '≈ ' + Math.round(i.grams) + ' g' : '–'}</b></div></div>
    <div class="row wrap" style="margin-top:12px"><button class="btn primary grow" data-cmd="Slice it">Slice it</button></div></section>`;
}
function printBtn(cur, p) {   // the Print button only when the printer is free: no "is the bed clear?" for a print that is already running
  if (p && (p.printing || p.paused)) {
    const mine = (p.job || '').split(' · ')[0].trim().toLowerCase() === (cur.title || '').split(' · ')[0].trim().toLowerCase();
    return `<button class="btn grow" disabled style="opacity:.75">${mine ? 'Printing this now' : 'Printer is busy'}</button>`;
  }
  return `<button class="btn primary grow" data-print>${ico('print')} Print</button>`;
}
function sliceCard(cur, p = {}) {
  if (!cur || !cur.t) return `<section class="card"><header><h2>Sliced</h2></header><p class="empty">Nothing sliced yet.</p></section>`;
  const meta = [cur.time, cur.grams ? Math.round(cur.grams) + '\u00a0g' : '', cur.metres ? cur.metres + '\u00a0m' : ''].filter(Boolean).join(' · ');
  return `<section class="card" aria-labelledby="h-sc"><header><h2 id="h-sc">Sliced</h2><span class="dim small">${esc(meta)}</span></header>
    <img class="slice-img" alt="Preview of the sliced model" data-img="/api/slice/preview?t=${cur.t}"><p><b>${esc(cur.title)}</b></p>
    <div class="row wrap" style="margin-top:12px">${printBtn(cur, p)}<button class="btn grow" data-slice3d>3D toolpaths</button><button class="btn grow" data-start="again">Position</button></div></section>`;
}
const COLOURS = ['white', 'black', 'grey', 'red', 'blue', 'green', 'yellow', 'orange', 'purple', 'pink', 'brown', 'gold', 'silver', 'beige', 'skin', 'wood', 'transparent'];
function filamentCard(f) {   // the spools in stock: what's loaded, how much is left, and adding one
  f = f || {}; const sp = f.spools || [], low = f.low_g || 150;
  const rows = sp.map(x => `<li><button class="recent" data-spool="${x.id}"><span class="dotc" style="background:${esc(x.hex || '#999')}"></span><span class="grow"><b>${esc(x.colour)} ${esc(x.material)}</b>${x.loaded ? ' <span class="tag good">in the printer</span>' : ''}
      <div class="bar"><i style="width:${Math.max(2, x.pct)}%;${x.left_g <= low ? 'background:var(--bad,#d44)' : ''}"></i></div></span><span class="dim small">${Math.round(x.left_g)} / ${x.total_g} g</span></button></li>`).join('');
  const tot = Object.entries(f.totals || {}).map(([k, g]) => `${esc(k)} ${g} g`).join(' · ');
  return `<section class="card" aria-labelledby="h-fl"><header><h2 id="h-fl">Filament</h2><span class="dim small">${esc(tot)}</span></header>
    ${sp.length ? `<ul class="list">${rows}</ul><p class="dim small" style="margin-top:8px">Tap a spool to say it's the one in the printer. Each print takes its grams off that spool.</p>` : '<p class="empty">No spools yet. Add the one in the printer, and Batsy counts every print off it.</p>'}
    <details style="margin-top:10px"><summary><b>+ Add a spool</b></summary><div class="row wrap" style="margin-top:10px">
      <input id="fa-c" list="fa-cl" placeholder="Colour" style="flex:1 1 40%"><datalist id="fa-cl">${COLOURS.map(c => `<option value="${c}">`).join('')}</datalist>
      <select id="fa-m" style="flex:1 1 25%">${['PLA', 'PETG', 'ABS', 'TPU', 'PLA+', 'SILK PLA'].map(m => `<option>${m}</option>`).join('')}</select>
      <input id="fa-g" type="number" value="1000" min="50" style="flex:1 1 25%" aria-label="Grams">
      <button class="btn primary grow" data-fadd>Add${sp.length ? '' : ' (it\'s loaded)'}</button></div></details></section>`;
}
function drawPrint(v, d) {
  if (!mine(v, 'print')) return;
  if (same(v, [d.st.printer, d.sl, d.cur, d.plate, d.sg, d.st.filament, d.st.model_preview && d.st.model_preview.t])) return;
  const {st, sl, cur, plate} = d, p = st.printer || {}, fil = st.filament && st.filament.loaded, y = window.scrollY;
  const pl = slicingCard(d.sg) + plateCard(plate);
  const keepCam = $('#cam-img');   // the live stream element survives every redraw: a new one would reconnect (and blink black)
  v.innerHTML = `<div class="printgrid">${pl ? `<div class="full">${pl}</div>` : ''}
    <div>${printerCard(p)}${cameraCard()}${modelCard(st.model_preview)}
      ${filamentCard(st.filament)}
      <details class="card"><summary><b>Printer controls</b></summary><div style="margin-top:12px"><div class="row wrap"><button class="btn" style="flex:1 1 45%" data-cmd="Preheat the printer for PLA">Preheat PLA</button><button class="btn" style="flex:1 1 45%" data-cmd="Home the printer">Home axes</button><button class="btn" style="flex:1 1 45%" data-cmd="Turn the printer motors off">Motors off</button><button class="btn" style="flex:1 1 45%" data-cmd="Cool the printer down">Cool down</button></div></div></details></div>
    <div>${sliceCard(cur, p)}
      <section class="card" aria-labelledby="h-sl"><header><h2 id="h-sl">Other slices</h2></header>
        ${sl.slices.length ? `<ul class="list">${sl.slices.slice(0, 6).map(x => `<li><button class="recent" data-key="${esc(x.key)}"><span class="grow"><b>${esc(x.name)}</b><br><small class="dim">${esc(x.time)} · ${Math.round(x.grams)} g · ${esc(x.preset || '')}</small></span></button></li>`).join('')}</ul>` : '<p class="empty">Nothing sliced yet.</p>'}</section></div></div>`;
  const freshCam = $('#cam-img'); if (keepCam && freshCam) freshCam.replaceWith(keepCam);
  hydrate(v); window.scrollTo(0, y);
  v.onclick = async e => {
    const b = e.target.closest('button'); if (!b) return;
    try {
      if (b.dataset.pr) return printerAction(b.dataset.pr);
      if (b.dataset.spool) { toast((await api('/api/filament', {action: 'load', id: +b.dataset.spool})).say); delete v.dataset.sig; drawPrint(v, await load('print')); return; }
      if (b.dataset.fadd !== undefined) {
        const c = $('#fa-c').value.trim(); if (!c) { toast('Which colour?'); return; }
        const first = !((d.st.filament || {}).spools || []).length;
        toast((await api('/api/filament', {action: 'add', colour: c, material: $('#fa-m').value, grams: +$('#fa-g').value || 1000, load: first})).say);
        delete v.dataset.sig; drawPrint(v, await load('print')); return;
      }
      if (b.dataset.pick !== undefined) return plateDo({pick: +b.dataset.pick});
      if (b.dataset.plate === 'cancel') return plateDo({cancel: true});
      if (b.dataset.start) return plateDo({start: b.dataset.start});
      if (b.dataset.slice3d !== undefined) return openFrame('/app/slice.html');
      if (b.dataset.print !== undefined) { if (await confirmSheet(`Print ${d.cur.title}?`, 'Is the bed clear?', 'Print')) toast((await busy('Starting the print', d.cur.title, api('/api/printer', {action: 'print_last'}, 60000))).say); return; }
      if (b.dataset.key) { b.style.opacity = .5; await api('/api/slices/select', {key: b.dataset.key}); delete v.dataset.sig; drawPrint(v, await load('print')); window.scrollTo(0, 0); return; }
      if (b.dataset.cmd) { toast((await busy(/slice/i.test(b.dataset.cmd) ? 'Slicing' : 'Asking Batsy', b.dataset.cmd, api('/api/batsy', {action: 'ask', text: b.dataset.cmd, quiet: true}, 300000))).say || 'Done.'); }
    } catch (err) { toast(err.message); }
  };
}
screens.print = {
  title: 'Print',
  async render(v, my) { screens.print.enter(); await paint(v, my, 'print', drawPrint, 4); camUpdate(); },
  async refresh() { drawPrint($('#view'), await load('print')); },
  enter() {   // the camera card as video: one picture after another as fast as they arrive (~10 a second)
    const my = camRun = {}; (async () => { while (camRun === my) { if (!document.hidden && $('#cam-img')) await camUpdate().catch(() => {}); await new Promise(r => setTimeout(r, 3000)); } })(); },
  leave() { camRun = null; },
};

// --- COMPANY ----------------------------------------------------------------------------------------------------------------
const STAGES = [['quote', 'Quote'], ['confirmed', 'Confirmed'], ['printing', 'Printing'], ['ready', 'Ready'], ['delivered', 'Delivered']];
const realcost = o => (o.parts || []).reduce((a, p) => a + ((p.cost && p.cost.manufacturing) || 0), 0);
const ocost = o => (o.quote && o.quote.formula) ? (o.quote.manufacturing || 0) : realcost(o);   // your formula: ₹1.5/g + ₹2/h is the cost, the 50% on top is the profit
const oprofit = o => (o.price_override ?? o.price ?? 0) - ocost(o);
const cname = o => (o.customer && o.customer.name) || (typeof o.customer === 'string' ? o.customer : '') || 'No customer';

const PARTSTAT = {sliced: 'Sliced, ready', slicing: 'Slicing…', estimating: 'Measuring…', estimated: 'Estimated', new: 'New', failed: 'Can’t read', manual: 'Your numbers'};
const JOBTAG = {printing: ['Printing now', 'accent'], ready: ['Ready', 'good'], waiting: ['Waiting', ''], slicing: ['Slicing…', 'warn'], failed: ['Failed', 'bad']};
function queueCard(qu) {
  if (!qu.length) return `<section class="card"><header><h2>Print queue</h2></header><p class="empty">Nothing queued. Confirm an order and its parts line up here.</p></section>`;
  const total = qu.reduce((a, j) => a + (j.left_hours || 0), 0), end = new Date(Date.now() + total * 3600e3);
  const hm = h => h >= 24 ? Math.floor(h / 24) + ' d ' + Math.round(h % 24) + ' h' : h >= 1 ? Math.floor(h) + ' h ' + Math.round((h % 1) * 60) + ' min' : Math.round(h * 60) + ' min';
  const idle = !qu.some(j => j.status === 'printing');
  const rows = qu.map((j, i) => {
    const [tag, cls] = JOBTAG[j.status] || [j.status, ''], now = j.status === 'printing';
    return `<li class="qrow ${now ? 'now' : ''}"><span class="qn">${now ? '▶' : i + 1}</span>
      <div class="grow"><b>${esc(j.part || '')}</b> <span class="dim small">${j.copies > 1 ? `copy ${Math.min(j.copies, (j.done_copies || 0) + 1)} of ${j.copies}` : ''}</span>
        <p class="dim small">${esc(j.order_code || '')}${j.customer ? ' · ' + esc(j.customer) : ''}${j.due ? ' · due ' + esc(String(j.due).slice(0, 10)) : ''} · ${hm(j.left_hours || 0)}${now ? '' : ' · starts in ' + hm(j.starts_in_h || 0)}</p></div>
      <span class="tag ${cls}">${tag}</span>
      ${now ? '' : `<span class="qbtns">${i > (qu[0].status === 'printing' ? 1 : 0) ? `<button class="btn small" data-qm="${j.id}" data-w="up" aria-label="Move up">↑</button>` : ''}${i < qu.length - 1 ? `<button class="btn small" data-qm="${j.id}" data-w="down" aria-label="Move down">↓</button>` : ''}${idle && j.status === 'ready' ? `<button class="btn small primary" data-qp="${j.id}" data-n="${esc(j.part || '')}">Print</button>` : ''}<button class="btn small danger" data-qc="${j.id}" data-n="${esc(j.part || '')}" aria-label="Remove from queue">✕</button></span>`}</li>`;
  }).join('');
  return `<section class="card"><header><h2>Print queue</h2><span class="dim small">${qu.length} job${qu.length > 1 ? 's' : ''} · ${hm(total)} · done around ${end.toLocaleString([], {weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit'})}</span></header><ul class="list qlist">${rows}</ul></section>`;
}
function projCard(orders) {
  const open = orders.filter(o => ['quote', 'confirmed', 'printing', 'ready'].includes(o.status));
  if (!open.length) return '';
  const rev = open.reduce((a, o) => a + (o.price_override ?? o.price ?? 0), 0), cost = open.reduce((a, o) => a + ocost(o), 0), paid = open.reduce((a, o) => a + (o.paid || 0), 0);
  return `<section class="card"><header><h2>Open orders: what they should make</h2><span class="dim small">${open.length} order${open.length > 1 ? 's' : ''}</span></header>
    <div class="money"><div><span>Price agreed</span><b>${inr(rev)}</b></div><div><span>Cost to make</span><b>${inr(cost)}</b></div><div><span>Projected profit</span><b class="${rev - cost < 0 ? 'bad' : 'good'}">${inr(rev - cost)}</b></div><div><span>Margin</span><b>${rev ? Math.round(100 * (rev - cost) / rev) + '%' : '–'}</b></div></div>
    <p class="dim small">Cost = your formula (₹/gram and ₹/hour) on each part’s sliced grams and hours; the 50% on top is the profit. Paid so far ${inr(paid)}; still owed ${inr(Math.max(0, rev - paid))}.</p></section>`;
}
function drawCompany(v, {ov, od, qu = []}) {
  if (!mine(v, 'company')) return;
  const view = store.get('cview', 'stage');
  if (same(v, [ov.month, ov.today, view, qu.map(j => [j.id, j.status, j.position, j.done_copies, j.copies, j.sliced]), od.orders.map(o => [o.id, o.status, o.price, o.price_override, o.paid, o.title, cname(o)])])) return;
  const m = ov.month || {}, by = {};
  for (const o of od.orders) (by[o.status] = by[o.status] || []).push(o);
  const money = o => o.price_override ?? o.price ?? 0;
  const card = o => `<li><button class="ord" data-o="${o.id}"><span class="t"><b>${esc(o.code)}</b> ${esc(o.title)}</span><span class="dim small">${esc(cname(o))} · ${inr(money(o))}${ocost(o) ? ` · <span class="${oprofit(o) < 0 ? 'bad' : 'good'}">profit ${inr(oprofit(o))}</span>` : ''}${o.due ? ' · due ' + esc(String(o.due).slice(0, 10)) : ''}</span></button></li>`;
  const col = ([k, label]) => `<section class="col" aria-label="${label}"><h3>${label} · ${(by[k] || []).length}</h3><ul>${(by[k] || []).slice(0, k === 'delivered' ? 8 : 30).map(card).join('') || '<li class="faint small">none</li>'}</ul></section>`;
  const people = {};
  for (const o of od.orders) if (o.status !== 'cancelled') (people[cname(o)] = people[cname(o)] || []).push(o);
  const person = ([name, os]) => {
    const total = os.reduce((a, o) => a + money(o), 0), paid = os.reduce((a, o) => a + (o.paid || 0), 0), ready = os.filter(o => o.status === 'ready');
    return `<section class="card person" aria-label="${esc(name)}"><header><h2>${esc(nice(name))}</h2><span class="dim small">${os.length} order${os.length > 1 ? 's' : ''}</span></header>
      <div class="sum"><div><span>Total</span><b>${inr(total)}</b></div><div><span>Paid</span><b>${inr(paid)}</b></div><div><span>Owed</span><b class="${total - paid > 0 ? 'warn' : ''}">${inr(Math.max(0, total - paid))}</b></div></div>
      ${os.map(o => `<button class="orow" data-o="${o.id}"><span class="grow"><b>${esc(o.code)}</b> ${esc(o.title)}</span><span class="tag ${o.status === 'ready' ? 'accent' : ''}">${esc(o.status)}</span><span>${inr(money(o))}</span></button>`).join('')}
      ${ready.length ? `<div class="row" style="margin-top:12px"><button class="btn good grow" data-delall="${ready.map(o => o.id).join(',')}" data-who="${esc(nice(name))}">Deliver ${ready.length} ready</button></div>` : ''}</section>`;
  };
  v.innerHTML = `<div class="stack"><section class="card"><header><h2>Last 30 days</h2><span class="dim small">${m.runs || 0} prints · ${m.print_hours || 0} h</span></header>
    <div class="money"><div><span>Revenue</span><b>${inr(m.revenue)}</b></div><div><span>Print cost</span><b>${inr(m.print_cost)}</b></div><div><span>Profit</span><b class="${m.profit < 0 ? 'bad' : 'good'}">${inr(m.profit)}</b></div><div><span>Owed to you</span><b>${inr(m.owed)}</b></div></div>
    <p class="dim small">${esc(ov.today || '')}</p></section>
    ${projCard(od.orders)}
    ${queueCard(qu)}
    <div class="row wrap"><button class="btn primary grow" data-new>+ New order</button></div>
    <div class="seg" role="group" aria-label="Group orders"><button class="chip" data-view="stage" aria-pressed="${view === 'stage'}">By stage</button><button class="chip" data-view="person" aria-pressed="${view === 'person'}">By person</button></div>
    ${view === 'person' ? `<div class="people">${Object.entries(people).sort((a, b) => b[1].length - a[1].length).map(person).join('')}</div>` : `<div class="board">${STAGES.map(col).join('')}</div>`}</div>`;
  v.onclick = async e => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.view) { store.set('cview', b.dataset.view); delete v.dataset.sig; return drawCompany(v, {ov, od, qu}); }
    if (b.dataset.delall) {
      if (!await confirmSheet(`Deliver ${b.dataset.who}’s ready orders?`, 'They are marked delivered. Edit an order afterwards if the price changed.', 'Deliver')) return;
      try { for (const id of b.dataset.delall.split(',')) await api('/api/shop/order', {id: +id, action: 'deliver'}); toast('Delivered.'); delete v.dataset.sig; drawCompany(v, await load('company')); } catch (err) { toast(err.message); }
      return;
    }
    const redo = async () => { delete v.dataset.sig; drawCompany(v, await load('company')); };
    if (b.dataset.qm) {
      const ids = qu.map(j => j.id), i = ids.indexOf(+b.dataset.qm), k = b.dataset.w === 'up' ? i - 1 : i + 1;
      if (i < 0 || k < 0 || k >= ids.length) return; [ids[i], ids[k]] = [ids[k], ids[i]];
      try { await api('/api/shop/queue', {action: 'reorder', ids}); await redo(); } catch (err) { toast(err.message); } return;
    }
    if (b.dataset.qc) { if (!await confirmSheet(`Take ${b.dataset.n} off the queue?`, 'It stays in its order; confirm again to requeue.', 'Remove', true)) return; try { await api('/api/shop/queue', {action: 'cancel', id: +b.dataset.qc}); await redo(); } catch (err) { toast(err.message); } return; }
    if (b.dataset.qp) { if (!await confirmSheet(`Print ${b.dataset.n}?`, 'Is the bed clear?', 'Print')) return; try { toast((await busy('Starting the print', b.dataset.n, api('/api/shop/queue', {action: 'print', id: +b.dataset.qp}, 60000))).say); await redo(); } catch (err) { toast(err.message); } return; }
    if (b.dataset.new !== undefined) return newOrder();
    if (b.dataset.o) openOrder(+b.dataset.o);
  };
}
function newOrder() {
  const s = sheet(`<h2>New order</h2><form id="nform"><div class="fields">
    <label class="field full"><span>Customer</span><input type="text" name="cname" placeholder="Name" autocomplete="off"></label>
    <label class="field"><span>Phone</span><input type="tel" name="cphone" placeholder="optional"></label>
    <label class="field"><span>Due</span><input type="text" name="due" placeholder="2026-12-20"></label>
    <label class="field full"><span>What is it?</span><input type="text" name="title" placeholder="e.g. Face shell and horns"></label></div>
    <div class="row wrap" style="margin-top:14px"><button class="btn primary grow" type="submit">Create</button><button class="btn grow" type="button" data-x>Close</button></div></form>`);
  s.onclick = e => { if (e.target.closest('[data-x]')) closeSheet(); };
  $('#nform', s).onsubmit = async e => {
    e.preventDefault(); const f = Object.fromEntries(new FormData(e.target).entries());
    try {
      const o = await api('/api/shop/orders', {customer: f.cname ? {name: f.cname, phone: f.cphone} : null, title: f.title, due: f.due});
      closeSheet(); toast('Created ' + o.code + '.'); delete $('#view').dataset.sig; drawCompany($('#view'), await load('company')); openOrder(o.id);
    } catch (err) { toast(err.message); }
  };
}
screens.company = {
  title: 'Company',
  render(v, my) { return paint(v, my, 'company', drawCompany, 3); },
  async refresh() { drawCompany($('#view'), await load('company')); },
};
function moneyBlock(o, price) {
  const cost = ocost(o), charge = price ?? 0, profit = charge - cost - (o.lost || 0), q = o.quote || {};
  const lines = (o.parts || []).map(p => p.cost ? `<tr><td>${p.qty || 1}× ${esc(p.name || '')}</td><td>${Math.round(p.cost.grams)} g</td><td>${(p.cost.hours || 0).toFixed(1)} h</td><td>${inr(p.cost.manufacturing)}</td></tr>` : '').join('');
  const L = q.lines || [], sum = k => L.reduce((a, x) => a + (x[k] || 0), 0), pc = k => (o.parts || []).reduce((a, p) => a + ((p.cost && p.cost[k]) || 0), 0);
  const row = (a, b, cls = '') => `<tr class="${cls}"><td>${a}</td><td align="right">${b}</td></tr>`;
  const split = L.length ? `<details open style="margin-top:10px"><summary><b>Split up</b></summary>
    <table class="dim" style="width:100%;margin-top:6px">${row(`Filament (${Math.round(L.reduce((a, x) => a + (x.grams || 0), 0))} g × ₹${(q.formula || '').match(/₹([\d.]+)\/g/)?.[1] || '1.5'})`, inr(sum('material')))}
      ${row(`Printing time (${L.reduce((a, x) => a + (x.hours || 0), 0).toFixed(1)} h × ₹${(q.formula || '').match(/\+ ₹([\d.]+)\/h/)?.[1] || '2'})`, inr(sum('machine')))}
      ${row('<b>Cost (your formula)</b>', '<b>' + inr(cost) + '</b>')}
      ${row('Profit', `<span class="${profit < 0 ? 'bad' : 'good'}">${inr(profit)}</span>`)}
      ${row('<b>Agreed price</b>', '<b>' + inr(charge) + '</b>')}
      ${q.price ? row(`<span class="small">Formula alone would quote (${q.margin_pct}% profit)</span>`, `<span class="small">${inr(q.price)}</span>`) : ''}</table>
    <p class="dim small" style="margin:10px 0 4px">What it really costs to run</p>
    <table class="dim" style="width:100%">${row('Filament (your spool price)', inr(pc('material')))}${row('Machine wear', inr(pc('machine')))}${row('Power', inr(pc('power')))}${row('Maintenance, risk, labour buffers', inr(pc('buffers')))}${pc('design') ? row('Design work', inr(pc('design'))) : ''}${row('<b>Real cost</b>', '<b>' + inr(realcost(o)) + '</b>')}${row('Left after real cost', `<span class="${charge - realcost(o) < 0 ? 'bad' : 'good'}">${inr(charge - realcost(o))}</span>`)}</table></details>` : '';
  return `<div class="card" style="margin-top:14px;background:#ffffff08"><b>Money</b>
    <div class="money" style="margin:10px 0"><div><span>Price</span><b>${inr(charge)}</b></div><div><span>Cost to make</span><b>${inr(cost)}</b></div><div><span>Profit</span><b class="${profit < 0 ? 'bad' : 'good'}">${inr(profit)}</b></div><div><span>Margin</span><b>${charge ? Math.round(100 * profit / charge) + '%' : '–'}</b></div></div>
    ${lines ? `<table class="dim small" style="width:100%"><tr><th align="left">Part</th><th align="left">Filament</th><th align="left">Time</th><th align="left">Real cost</th></tr>${lines}</table>` : ''}
    ${split}
    ${q.price ? `<p class="dim small" style="margin-top:8px">Your formula quotes ${inr(q.price)} (${q.margin_pct}% over ${inr(q.manufacturing)}). Paid ${inr(o.paid || 0)} · owed ${inr(Math.max(0, charge - (o.paid || 0)))}.</p>` : ''}
    <p class="dim small">${q.formula ? `Cost = your formula (${esc(q.formula.split(' + ')[0].replace(/[()]/g, ''))}) on each part’s sliced grams and hours; the ${q.margin_pct}% on top is the profit. ` : ''}Counting machine wear, power and buffers too, it would cost ${inr(realcost(o))}${charge ? ` (${charge - realcost(o) < 0 ? 'a loss of ' + inr(realcost(o) - charge) : 'profit ' + inr(charge - realcost(o))})` : ''}.</p></div>`;
}
async function openOrder(id) {
  const o = await api('/api/shop/order?id=' + id);
  const parts = (o.parts || []).map(p => `<li><b>${p.qty || 1}×</b><span class="grow">${esc(p.name || p.file || 'part')}</span><span class="dim small">${esc(PARTSTAT[p.status] || p.status || '')}</span>${['quote', 'confirmed'].includes(o.status) ? `<button class="btn small danger" type="button" data-rmpart="${p.id}">Remove</button>` : ''}</li>`).join('');
  const price = o.price_override ?? o.price, due = o.due ? String(o.due).slice(0, 10) : '';
  const s = sheet(`<h2>${esc(o.code)}</h2><p class="dim">${esc((o.customer && o.customer.name) || '')} · cost ${inr(o.spent)}</p>
    <form id="oform"><div class="fields"><label class="field full"><span>Title</span><input type="text" name="title" value="${esc(o.title)}"></label>
      <label class="field"><span>Customer</span><input type="text" name="cname" value="${esc((o.customer && o.customer.name) || '')}" placeholder="Name"></label>
      <label class="field"><span>Phone</span><input type="tel" name="cphone" value="${esc((o.customer && o.customer.phone) || '')}"></label>
      <label class="field"><span>Price (₹)</span><input type="number" inputmode="decimal" name="price_override" value="${price ?? ''}"></label>
      <label class="field"><span>Paid so far (₹)</span><input type="number" inputmode="decimal" name="paid" value="${o.paid || 0}"></label>
      <label class="field"><span>Stage</span><select name="status">${['quote', 'confirmed', 'printing', 'ready', 'delivered', 'cancelled'].map(x => `<option ${x === o.status ? 'selected' : ''}>${x}</option>`).join('')}</select></label>
      <label class="field"><span>Due</span><input type="text" name="due" placeholder="2026-12-20" value="${esc(due)}"></label>
      <label class="field full"><span>Notes</span><textarea name="notes" rows="2">${esc(o.notes || '')}</textarea></label></div>
    ${parts ? `<ul class="parts">${parts}</ul>` : ''}
    ${moneyBlock(o, price)}
    <div class="row wrap" style="margin-top:12px"><label class="btn grow" style="text-align:center;cursor:pointer">+ Add a model file<input id="ofile" type="file" accept=".stl,.3mf,.obj,.step,.stp" multiple hidden></label><button class="btn grow" type="button" data-a="manual">+ Add by grams and hours</button></div>
    <div class="row wrap" style="margin-top:14px">${o.status === 'quote' ? '<button class="btn good grow" type="button" data-a="confirm">Confirm and queue</button>' : ''}<button class="btn primary grow" type="submit">Save</button>${o.status === 'ready' ? '<button class="btn good grow" type="button" data-a="deliver">Delivered</button>' : ''}</div>
    <div class="row wrap" style="margin-top:10px">${!['cancelled', 'delivered'].includes(o.status) ? '<button class="btn grow" type="button" data-a="cancel">Cancel order</button>' : ''}<button class="btn danger grow" type="button" data-a="delete">Delete</button><button class="btn grow" type="button" data-x>Close</button></div></form>`);
  const refresh = () => { delete $('#view').dataset.sig; load('company').then(d => drawCompany($('#view'), d)); };
  $('#oform', s).onsubmit = async e => {
    e.preventDefault(); const f = new FormData(e.target), body = {id, action: 'edit'};
    const cn = f.get('cname'), cp = f.get('cphone'); f.delete('cname'); f.delete('cphone');
    if (cn !== ((o.customer && o.customer.name) || '') || cp !== ((o.customer && o.customer.phone) || '')) body.customer = {name: cn, phone: cp};
    for (const [k, v] of f.entries()) { const cur = k === 'price_override' ? price : k === 'due' ? due : o[k]; if (String(v) !== String(cur ?? '')) body[k] = ['price_override', 'paid'].includes(k) ? (v === '' ? null : +v) : v; }
    if (Object.keys(body).length === 2) return closeSheet();
    try { await api('/api/shop/order', body); closeSheet(); toast('Saved.'); refresh(); } catch (err) { toast(err.message); }
  };
  $('#ofile', s).onchange = async e => {
    const files = [...e.target.files]; if (!files.length) return; toast('Uploading ' + files.length + ' file' + (files.length > 1 ? 's' : '') + '…');
    try {
      for (const f of files) { const r = await fetch(`/api/shop/upload?order=${id}&name=${encodeURIComponent(f.name)}`, {method: 'POST', headers: {Authorization: 'Bearer ' + token}, body: f}); if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'Upload failed'); }
      closeSheet(); toast('Added. Batsy is slicing it for the quote.'); refresh(); openOrder(id);
    } catch (err) { toast(err.message); }
  };
  s.onclick = async e => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.x !== undefined) return closeSheet();
    const reload = async (msg) => { closeSheet(); toast(msg); refresh(); openOrder(id); };
    if (b.dataset.rmpart) { if (!await confirmSheet('Remove this part?', 'It leaves the order.', 'Remove', true)) return; try { await api('/api/shop/part', {id: +b.dataset.rmpart, action: 'remove'}); return reload('Removed.'); } catch (err) { toast(err.message); } return; }
    if (b.dataset.a === 'confirm') { try { await api('/api/shop/order', {id, action: 'confirm'}); closeSheet(); toast('Confirmed: its parts are in the queue.'); refresh(); } catch (err) { toast(err.message); } return; }
    if (b.dataset.a === 'cancel') { if (!await confirmSheet(`Cancel ${o.code}?`, 'Queued parts are taken off the queue. A print already running keeps going.', 'Cancel order', true)) return; try { await api('/api/shop/order', {id, action: 'cancel'}); closeSheet(); toast('Cancelled.'); refresh(); } catch (err) { toast(err.message); } return; }
    if (b.dataset.a === 'delete') { if (!await confirmSheet(`Delete ${o.code}?`, 'The order, its parts and queue entries are removed for good.', 'Delete', true)) return; try { await api('/api/shop/order', {id, action: 'delete'}); closeSheet(); toast('Deleted.'); refresh(); } catch (err) { toast(err.message); } return; }
    if (b.dataset.a === 'manual') {
      const t = prompt('Part name, grams, hours (e.g. Bracket, 40, 2.5)'); if (!t) return; const [name, g, h] = t.split(',').map(x => x.trim());
      try { await api('/api/shop/part', {action: 'manual', order: id, name, grams: +g || 0, hours: +h || 0}); return reload('Added.'); } catch (err) { toast(err.message); } return;
    }
    if (b.dataset.a === 'deliver') try { await api('/api/shop/order', {id, action: 'deliver'}); closeSheet(); toast('Marked as delivered.'); refresh(); } catch (err) { toast(err.message); }
  };
}

// --- CALLS ------------------------------------------------------------------------------------------------------------------
function drawCalls(v, c) {
  if (!mine(v, 'calls')) return;
  if (same(v, c)) return;
  v.innerHTML = `<div class="stack">
    <section class="card"><header><h2>Make a call</h2></header><form id="callform" class="stack"><label class="sr" for="cn">Who, and what to say</label>
      <input id="cn" type="text" placeholder="e.g. Call Karan and ask if he’s coming tomorrow" autocomplete="off"><button class="btn primary" type="submit">${ico('calls')} Ask Batsy to call</button>
      <p class="dim small">Batsy asks you to confirm before it dials: here, or out loud.</p></form></section>
    ${c.scheduled.length || c.followups.length ? `<section class="card"><header><h2>Coming up</h2></header><ul class="list">
      ${c.scheduled.map(x => `<li><div class="grow"><b>${esc(nice(x.name))} at ${clock(x.t)}</b><p class="dim">${esc(x.purpose)}</p></div><button class="btn small danger" data-cc="${x.t}">Cancel</button></li>`).join('')}
      ${c.followups.map(x => `<li><div class="grow"><b>${esc(nice(x.name))} asked you</b><p class="dim">${esc(x.question)}</p></div></li>`).join('')}</ul></section>` : ''}
    <section class="card"><header><h2>History</h2></header>${c.history.length ? `<ul class="list">${c.history.map((h, i) => `<li><button class="ord grow" data-h="${i}"><b>${esc(nice(h.name))}</b><span class="dim small">${ago(h.t)}${h.seconds ? ' · ' + dur(h.seconds) : ''}</span><span class="t dim">${esc(h.summary || h.purpose)}</span></button></li>`).join('')}</ul>` : '<p class="empty">No calls yet.</p>'}</section></div>`;
  $('#callform').onsubmit = e => { e.preventDefault(); const t = $('#cn').value.trim(); if (!t) return; $('#cn').value = ''; location.hash = 'chat'; setTimeout(() => sendChat(/^call/i.test(t) ? t : 'Call ' + t), 300); };
  v.onclick = async e => {
    const cc = e.target.closest('[data-cc]'), h = e.target.closest('[data-h]');
    if (cc) { try { toast((await api('/api/calls', {action: 'cancel', t: +cc.dataset.cc})).say); delete v.dataset.sig; drawCalls(v, await load('calls')); } catch (err) { toast(err.message); } }
    if (h) { const x = c.history[+h.dataset.h]; sheet(`<h2>${esc(nice(x.name))}</h2><p class="dim">${new Date(x.t * 1000).toLocaleString()}${x.seconds ? ' · ' + dur(x.seconds) : ''}</p>
      ${x.summary ? `<p style="margin:10px 0">${esc(x.summary)}</p>` : ''}<div class="tr">${(x.said || []).map(s => `<p class="${s.who === 'batsy' || s.who === 'bot' ? 'me' : ''}">${esc(s.text || s)}</p>`).join('')}</div><button class="btn" style="margin-top:14px" data-x>Close</button>`).onclick = ev => { if (ev.target.closest('[data-x]')) closeSheet(); }; }
  };
}
screens.calls = {
  title: 'Calls',
  render(v, my) { return paint(v, my, 'calls', drawCalls, 3); },
  async refresh() { drawCalls($('#view'), await load('calls')); },
};

// --- FILES ------------------------------------------------------------------------------------------------------------------
function drawFiles(v, f) {
  if (!mine(v, 'files')) return;
  if (same(v, f)) return;
  v.innerHTML = `<div class="stack"><section class="card"><header><h2>Received</h2><span class="dim small">${f.length}</span></header>
    ${f.length ? `<ul class="list">${f.slice(0, 40).map((x, i) => `<li><div class="grow"><b style="overflow-wrap:anywhere">${esc(x.name)}</b><p class="dim small">${esc(x.from || '')} · ${esc(x.kind || '')} · ${mb(+x.size)} · ${ago(+x.t)}</p></div>
    <button class="btn small" data-f="${i}">Open</button></li>`).join('')}</ul>` : '<p class="empty">Nothing received yet.</p>'}</section></div>`;
  v.onclick = e => {
    const b = e.target.closest('[data-f]'); if (!b) return; const x = f[+b.dataset.f];
    const s = sheet(`<h2 style="overflow-wrap:anywhere">${esc(x.name)}</h2><div class="stack" style="margin-top:14px"><button class="btn primary" data-w="there">Open on the laptop</button><button class="btn" data-w="here">Open on this device</button>
      <button class="btn" data-w="slice">Slice it</button><button class="btn" data-x>Close</button></div>`);
    s.onclick = async ev => {
      const w = ev.target.closest('button'); if (!w) return;
      if (w.dataset.x !== undefined) return closeSheet();
      try {
        if (w.dataset.w === 'there') { toast((await busy('Opening on the laptop', x.name, api('/api/files', {action: 'open', path: x.path}, 90000))).say); }
        else if (w.dataset.w === 'slice') { closeSheet(); location.hash = 'chat'; setTimeout(() => sendChat(`Slice ${x.name}`), 300); }
        else { const r = await api('/api/files', {action: 'here', path: x.path}); if (!r.ok) return toast(r.say); window.open(r.url + (r.url.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(token), '_blank'); }
        closeSheet();
      } catch (err) { toast(err.message); }
    };
  };
}
screens.files = {
  title: 'Files',
  render(v, my) { return paint(v, my, 'files', drawFiles, 2); },
  async refresh() { drawFiles($('#view'), await load('files')); },
};

// --- SETTINGS ---------------------------------------------------------------------------------------------------------------
const seg = (name, opts, cur) => `<div class="seg" role="group" aria-label="${name}">${opts.map(([val, lab]) => `<button class="chip" data-k="${name}" data-val="${val}" aria-pressed="${String(cur) === String(val)}">${lab}</button>`).join('')}</div>`;
screens.settings = {
  title: 'Settings',
  async render(v) {
    const push = 'PushManager' in window && 'serviceWorker' in navigator;
    v.innerHTML = `<div class="stack"><section class="card" aria-labelledby="h-look"><header><h2 id="h-look">Look and reading</h2></header>
      <div class="setting"><b>Text size</b>${seg('zoom', [[0.9, 'Small'], [1, 'Normal'], [1.15, 'Large'], [1.3, 'Larger'], [1.5, 'Huge']], prefs.zoom)}</div>
      <div class="setting"><b>High contrast</b>${seg('contrast', [[false, 'Off'], [true, 'On']], prefs.contrast)}</div>
      <div class="setting"><b>Animations</b>${seg('motion', [['on', 'On'], ['off', 'Off']], prefs.motion)}</div></section>
      <section class="card"><header><h2>Chat</h2></header><div class="setting"><b>Batsy speaks answers typed here</b><p class="dim small">Off: replies appear as text only, so it stays quiet at home.</p>${seg('speak', [[false, 'Text only'], [true, 'Also out loud']], prefs.speak)}</div></section>
      <section class="card"><header><h2>Notifications</h2></header><p class="dim">Calls, reminders and finished prints, even when the app is closed.</p>
        <button class="btn" id="pushbtn" style="margin-top:10px" ${push ? '' : 'disabled'}>${push ? 'Turn on notifications' : 'Not available in this browser'}</button>
        ${/iPhone|iPad/.test(navigator.userAgent) && !navigator.standalone ? '<p class="warn small" style="margin-top:8px">On iPhone, add Batsy to the Home Screen first (Share › Add to Home Screen).</p>' : ''}</section>
      <section class="card"><header><h2>More</h2></header><div class="stack"><a class="btn" href="/app-old/">The previous phone app</a><a class="btn" href="/web-old/">The previous website</a>
        <button class="btn danger" id="unpair">Forget this device</button></div></section></div>`;
    v.onclick = async e => {
      const b = e.target.closest('[data-k]');
      if (b) { let val = b.dataset.val; prefs[b.dataset.k] = val === 'true' ? true : val === 'false' ? false : isNaN(val) || val === '' ? val : +val; applyPrefs(); return screens.settings.render(v); }
      if (e.target.closest('#unpair') && await confirmSheet('Forget this device?', 'You’ll need a new pairing code.', 'Forget', true)) { token = ''; store.set('token', ''); location.reload(); }
      if (e.target.closest('#pushbtn')) {
        try {
          if (await Notification.requestPermission() !== 'granted') return toast('Notifications are blocked: allow them in the browser’s settings.');
          const reg = await navigator.serviceWorker.ready, {key} = await api('/api/push/key'), padn = '='.repeat((4 - key.length % 4) % 4);
          const raw = Uint8Array.from(atob((key + padn).replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
          const sub = (await reg.pushManager.getSubscription()) || await reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: raw});
          toast((await api('/api/push/subscribe', {subscription: sub.toJSON(), device: navigator.userAgent.match(/iPhone|iPad|Android/)?.[0] || 'browser'})).say || 'Notifications are on.');
        } catch (err) { toast('Couldn’t turn them on: ' + err.message); }
      }
    };
  },
};

// --- MORE (phone only): the screens that don't fit in the tab bar ------------------------------------------------------------
screens.more = {
  title: 'More',
  async render(v) {
    if (matchMedia('(min-width: 900px)').matches) { location.hash = 'settings'; return; }
    v.innerHTML = `<div class="stack"><section class="card"><ul class="list">${[['calls', 'Calls', 'Make, schedule and review calls'], ['research', 'Research', 'Look things up in depth, with a map'], ['brain', 'Brain', 'What Batsy knows, did, and how it is'], ['files', 'Files', 'Models and files sent to Batsy'], ['settings', 'Settings', 'Look, text size, notifications']]
      .map(([id, t, d]) => `<li><a href="#${id}" class="row grow" style="text-decoration:none;color:inherit;min-height:56px">${ico(id)}<div class="grow"><b>${t}</b><p class="dim small">${d}</p></div></a></li>`).join('')}</ul></section></div>`;
  },
};

// --- BRAIN: how Batsy is, what it knows about you (correct it), and what it did ----------------------------------------------
fetchers.brain = () => api('/api/assistant');
function drawBrain(v, d) {
  if (!mine(v, 'brain') || same(v, d)) return;
  const H = d.health || {checks: []}, lv = {ok: 'good', warn: 'warn', bad: 'bad'};
  const facts = (d.facts || []).map(f => `<li><span class="grow"><b>${esc(f.fact)}</b><br><small class="dim">${esc(f.kind)}${f.from ? ' · from “' + esc(f.from) + '”' : ''}${f.confirmed ? ' · you confirmed it' : ''}</small></span>
    ${f.confirmed ? '' : `<button class="btn small" data-fok="${esc(f.id)}" aria-label="Right">✓</button>`}<button class="btn small" data-fno="${esc(f.id)}" aria-label="Forget">✕</button></li>`).join('');
  const au = (d.audit || []).map(a => `<li><span class="grow"><b>${esc(a.tool.replace(/_/g, ' '))}</b> <span class="tag ${a.ok ? 'good' : 'bad'}">${a.ok ? 'done' : 'failed'}</span>${a.tier === 'ASK' ? ' <span class="tag">asks first</span>' : ''}<br>
    <small class="dim">“${esc(a.said)}” → ${esc(a.receipt)}</small></span><span class="dim small">${ago(a.t)}</span></li>`).join('');
  v.innerHTML = `<div class="stack">
    <section class="card"><header><h2>How Batsy is</h2><span class="tag ${lv[H.level] || ''}">${H.level === 'ok' ? 'well' : H.level === 'warn' ? 'a few things' : 'needs you'}</span></header>
      <ul class="list">${H.checks.map(c => `<li><span class="tag ${lv[c.level]}">${esc(c.name)}</span><span class="grow dim small" style="margin-left:10px">${esc(c.text)}</span></li>`).join('')}</ul></section>
    <section class="card"><header><h2>What Batsy knows about you</h2><span class="dim small">${(d.facts || []).length} facts</span></header>
      ${facts ? `<ul class="list">${facts}</ul>` : '<p class="empty">Nothing yet. It learns from what you say, a few lines at a time. Or tell it below.</p>'}
      <form class="row" data-addfact style="margin-top:12px"><input id="nf" class="grow" placeholder="e.g. Mithilesh pays within a week" aria-label="A fact to remember"><button class="btn primary">Remember</button></form></section>
    <section class="card"><header><h2>What Batsy did</h2></header>${au ? `<ul class="list">${au}</ul>` : '<p class="empty">Nothing yet.</p>'}
      <p class="dim small" style="margin-top:10px">Everything that changes something is written here. What can’t be undone (printing, sending, deleting, calling, paying) asks you first.</p></section></div>`;
  v.onclick = async e => {
    const b = e.target.closest('button'); if (!b) return;
    try {
      if (b.dataset.fno) { await api('/api/assistant', {action: 'forget', id: b.dataset.fno}); }
      else if (b.dataset.fok) { await api('/api/assistant', {action: 'confirm', id: b.dataset.fok}); }
      else return;
      delete v.dataset.sig; drawBrain(v, await load('brain'));
    } catch (err) { toast(err.message); }
  };
  v.onsubmit = async e => {
    if (!e.target.closest('[data-addfact]')) return; e.preventDefault();
    const t = $('#nf').value.trim(); if (!t) return;
    try { toast((await api('/api/assistant', {action: 'add', text: t})).say); delete v.dataset.sig; drawBrain(v, await load('brain')); } catch (err) { toast(err.message); }
  };
}
screens.brain = {
  title: 'Brain',
  async render(v, my) { await paint(v, my, 'brain', drawBrain, 3); },
  async refresh() { drawBrain($('#view'), await load('brain')); },
};


// --- RESEARCH: ask a question, get a sourced report with a map; ask for changes and it updates the same report --------------
const RKIND = {core: '#ffc20e', concept: '#6aa8ff', method: '#5bd38a', tool: '#c792ea', question: '#ff9a1f', source: '#8d95a5'};
const RKIND_NAME = {core: 'Topic', concept: 'Idea', method: 'Method', tool: 'Tool', question: 'Open question', source: 'Source'};
let resTimer = null, resClock = null, resOpen = null;
const resParas = t => String(t || '').split(/\n+/).filter(Boolean).map(p => `<p>${esc(p)}</p>`).join('');
function resMap(host, map) {   // the concept map: a small force layout in SVG, fitted to the frame; touch a node to see its links, drag to move it
  const W = 900, H = 520, NS = 'http://www.w3.org/2000/svg', el = (t, a = {}) => { const e = document.createElementNS(NS, t); for (const k in a) e.setAttribute(k, a[k]); return e; };
  const cut = s => { s = String(s || ''); return s.length > 26 ? s.slice(0, 25) + '…' : s; };
  const nodes = (map.nodes || []).slice(0, 24).map((n, i) => ({...n, label: String(n.label || n.id), x: W / 2 + Math.cos(i * 2.4) * (60 + i * 12), y: H / 2 + Math.sin(i * 2.4) * (50 + i * 9), vx: 0, vy: 0, r: n.kind === 'core' ? 14 : 6 + 2.5 * Math.min(3, n.weight || 1)}));
  if (!nodes.length) return;
  const byId = Object.fromEntries(nodes.map(n => [n.id, n])), edges = (map.edges || []).filter(e => byId[e.a] && byId[e.b]);
  const core = nodes.find(n => n.kind === 'core') || nodes[0]; core.x = W / 2; core.y = H / 2;
  const svg = el('svg', {preserveAspectRatio: 'xMidYMid meet', role: 'img', 'aria-label': 'Concept map'}), gE = el('g'), gN = el('g'); svg.append(gE, gN);
  const eEls = edges.map(e => { const l = el('line', {class: 'edge'}), t = el('text', {class: 'elabel'}); t.textContent = e.label || ''; gE.append(l, t); return [l, t]; });
  const adj = new Map(nodes.map(n => [n.id, new Set([n.id])])); edges.forEach(e => { adj.get(e.a).add(e.b); adj.get(e.b).add(e.a); });
  const vb = {x: 0, y: 0, w: W, h: H}; let heat = 1.6, raf = 0, sel = null;
  function hover(n) {
    sel = n; host.classList.toggle('hov', !!n);
    nEls.forEach((g, i) => g.classList.toggle('hl', !!n && adj.get(n.id).has(nodes[i].id)));
    eEls.forEach(([l, t], i) => { const on = !!n && (edges[i].a === n.id || edges[i].b === n.id); l.classList.toggle('hl', on); t.classList.toggle('hl', on); });
  }
  const nEls = nodes.map(n => {
    const g = el('g', {class: 'node ' + (n.kind || 'concept')}), c = el('circle', {r: n.r, fill: RKIND[n.kind] || RKIND.concept}), hit = el('circle', {r: n.r + 12, fill: 'transparent'}), t = el('text', {x: n.r + 6, y: 4.5});
    t.textContent = cut(n.label); g.append(hit, c, t); gN.appendChild(g);
    n.w = n.r + 10 + Math.min(26, n.label.length) * (n.kind === 'core' ? 9 : 6.6);
    let drag = false, moved = false;
    hit.addEventListener('pointerdown', ev => { drag = true; moved = false; n.fixed = true; hit.setPointerCapture(ev.pointerId); kick(); });
    hit.addEventListener('pointermove', ev => { if (!drag) return; moved = true; const p = svg.createSVGPoint(); p.x = ev.clientX; p.y = ev.clientY; const q = p.matrixTransform(svg.getScreenCTM().inverse()); n.x = q.x; n.y = q.y; kick(); });
    hit.addEventListener('pointerup', () => { drag = false; n.fixed = n === core; if (!moved) hover(sel === n ? null : n); kick(); });
    return g;
  });
  host.appendChild(svg);
  const kinds = [...new Set(nodes.map(n => n.kind || 'concept'))];
  host.insertAdjacentHTML('afterend', `<div class="rlegend">${kinds.map(k => `<span><i style="background:${RKIND[k] || RKIND.concept}"></i>${RKIND_NAME[k] || k}</span>`).join('')}</div>`);
  function kick() { heat = Math.max(heat, .8); raf ||= requestAnimationFrame(step); }
  function step() {
    raf = 0;
    for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
      const a = nodes[i], b = nodes[j]; let dx = (b.x - a.x) * .6, dy = b.y - a.y; const d2 = dx * dx + dy * dy + .01, d = Math.sqrt(d2), f = Math.min(20, 9000 / d2);
      dx /= d; dy /= d; a.vx -= dx * f; a.vy -= dy * f; b.vx += dx * f; b.vy += dy * f;
    }
    for (const e of edges) { const a = byId[e.a], b = byId[e.b], dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1, f = (d - 130) * .015; a.vx += dx / d * f; a.vy += dy / d * f; b.vx -= dx / d * f; b.vy -= dy / d * f; }
    for (const n of nodes) { n.vx += (W / 2 - n.x) * .0016; n.vy += (H / 2 - n.y) * .0022; if (n.fixed) n.vx = n.vy = 0; n.x += n.vx * heat; n.y += n.vy * heat; n.vx *= .6; n.vy *= .6; }
    edges.forEach((e, i) => { const a = byId[e.a], b = byId[e.b], [l, t] = eEls[i]; l.setAttribute('x1', a.x); l.setAttribute('y1', a.y); l.setAttribute('x2', b.x); l.setAttribute('y2', b.y); t.setAttribute('x', (a.x + b.x) / 2); t.setAttribute('y', (a.y + b.y) / 2 - 3); });
    nodes.forEach((n, i) => nEls[i].setAttribute('transform', `translate(${n.x},${n.y})`));
    let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    for (const n of nodes) { x0 = Math.min(x0, n.x - n.r); y0 = Math.min(y0, n.y - n.r); x1 = Math.max(x1, n.x + n.w); y1 = Math.max(y1, n.y + n.r); }
    const pad = 24, ar = host.clientWidth / Math.max(1, host.clientHeight); const w = Math.max(x1 - x0 + 2 * pad, (y1 - y0 + 2 * pad) * ar), h = w / ar, k = heat > .05 ? .18 : 1;
    vb.x += ((x0 + x1) / 2 - w / 2 - vb.x) * k; vb.y += ((y0 + y1) / 2 - h / 2 - vb.y) * k; vb.w += (w - vb.w) * k; vb.h += (h - vb.h) * k;
    svg.setAttribute('viewBox', `${vb.x} ${vb.y} ${vb.w} ${vb.h}`);
    heat *= .985; if (heat > .03) raf = requestAnimationFrame(step);
  }
  step(); kick();
}
async function resDraw(v, my) {
  clearTimeout(resTimer); clearInterval(resClock);
  const id = resOpen, root = v;
  if (id) {
    const r = await api('/api/web/research?id=' + id).catch(() => null);
    if (my !== renderToken || !mine(v, 'research') || resOpen !== id) return;
    return resDetail(v, r, id);
  }
  const list = (await api('/api/web/research').catch(() => ({research: []}))).research;
  if (my !== renderToken || !mine(v, 'research') || resOpen) return;
  const sub = x => x.status === 'running' ? (x.ask ? 'Updating…' : 'Researching…') : x.status === 'failed' ? 'Didn’t work out' : ago(x.done || x.t);
  v.innerHTML = `<div class="stack"><form class="card" id="rs-new"><div class="row"><input id="rs-topic" type="text" class="grow" placeholder="Research something…" aria-label="Topic" autocomplete="off"><button class="btn primary">Start</button></div></form>
    ${list.length ? `<section class="card"><ul class="list">${list.map(x => `<li><a href="#research/${x.id}" class="grow" style="text-decoration:none;color:inherit"><b>${esc(x.title)}</b>
      <p class="dim small"><span class="rdot ${x.status}"></span>${esc(sub(x))}${x.sources ? ' · ' + x.sources + ' sources' : ''}</p></a></li>`).join('')}</ul></section>`
      : '<section class="card"><p class="empty">Nothing yet. Type a question above. Batsy reads the best sources, writes up what it finds and maps how it fits together. It takes a few minutes.</p></section>'}</div>`;
  $('#rs-new').onsubmit = async e => {
    e.preventDefault(); const topic = $('#rs-topic').value.trim(); if (!topic) return;
    try { const r = await api('/api/web/research', {topic}); location.hash = 'research/' + r.id; } catch (err) { toast(err.message); }
  };
  if (list.some(x => x.status === 'running')) resTimer = setTimeout(() => current === 'research' && !resOpen && resDraw($('#view'), renderToken), 8000);
}
function resDetail(v, r, id) {
  const back = '<a class="btn small" href="#research" style="text-decoration:none">‹ All research</a>';
  if (!r || r.error) { v.innerHTML = `<div class="stack">${back}<section class="card"><p class="empty">Not found.</p></section></div>`; return; }
  const d = r.data || {}, src = d.sources || [], del = '<button class="btn small danger" id="rs-del">Delete</button>';
  const asked = r.ask ? `<p class="dim small" style="margin-top:8px"><b>${r.status === 'running' ? 'Updating' : 'Last change'}:</b> ${esc(r.ask)}</p>` : '';
  if (r.status === 'running') {
    v.innerHTML = `<div class="stack"><div class="row">${back}<span class="grow"></span>${del}</div><section class="card"><h2 style="font-size:1.5rem">${esc(d.title || r.topic)}</h2>${asked}
      <p style="margin-top:14px"><b>${r.ask ? 'Updating the report' : 'Researching'} · <span id="rs-clock">0:00</span></b></p><div class="rbar"><b></b></div>
      <p class="dim small" style="margin-top:10px">Searching and reading sources. This updates by itself${r.ask ? '; the current report stays until the new one is ready' : ''}.</p></section></div>`;
    const tick = () => { const c = $('#rs-clock'); if (!c) return clearInterval(resClock); const s = Math.max(0, Math.round(Date.now() / 1000 - r.t)); c.textContent = Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
    tick(); resClock = setInterval(tick, 1000);
    resTimer = setTimeout(() => current === 'research' && resOpen === id && resDraw($('#view'), renderToken), 8000);
  } else if (r.status !== 'done') {
    v.innerHTML = `<div class="stack"><div class="row">${back}<span class="grow"></span>${del}</div><section class="card"><h2>${esc(r.topic)}</h2><p class="warn" style="margin-top:8px">${esc(r.note)}</p></section></div>`;
  } else {
    const cite = ids => (ids || []).filter(i => src[i]).map(i => `<sup><a href="${esc(src[i].url)}" target="_blank" rel="noopener">[${i + 1}]</a></sup>`).join('');
    const ul = a => (a || []).length ? `<ul class="rlist">${a.map(q => `<li>${esc(q)}</li>`).join('')}</ul>` : '<p class="dim">None.</p>';
    v.innerHTML = `<div class="stack"><div class="row">${back}<span class="grow"></span>${del}</div>
      <section class="card"><h2 style="font-size:1.6rem;line-height:1.1">${esc(d.title || r.topic)}</h2><p class="dim small" style="margin-top:6px">Updated ${ago(r.done || r.t)} · ${src.length} sources · ${(d.findings || []).length} findings</p>
        ${r.note ? `<p class="warn small" style="margin-top:8px">${esc(r.note)}</p>` : ''}${asked}
        <form class="free" id="rs-refine" style="margin-top:14px"><input id="rs-ask" type="text" placeholder="Ask for a change or add something" aria-label="Change or extend this research" autocomplete="off"><button class="btn primary">Update</button></form></section>
      <section class="card"><header><h2>Summary</h2></header><div class="rtext">${resParas(d.summary)}</div></section>
      <section class="card"><header><h2>How it fits together</h2></header><div class="rmap" id="rs-map">${(d.map?.nodes || []).length ? '' : '<div class="rnomap"><p class="dim">No concept map yet.</p><button class="btn primary" id="rs-remap">Draw the map</button></div>'}</div></section>
      <section class="card"><header><h2>Findings</h2></header><ol class="rlist">${(d.findings || []).map(f => `<li>${esc(f.text)}${cite(f.sources)}</li>`).join('')}</ol></section>
      <section class="card"><header><h2>Open questions</h2></header>${ul(d.open_questions)}</section>
      <section class="card"><header><h2>Next steps</h2></header>${ul(d.next_steps)}</section>
      <section class="card"><header><h2>Sources</h2><span class="dim small">${src.length}</span></header><ol class="rsrc">${src.map((s, i) => `<li><span class="dim">${i + 1}</span><div><a href="${esc(s.url)}" target="_blank" rel="noopener" style="overflow-wrap:anywhere">${esc(s.title || s.url)}</a>${s.kind ? ` <span class="dim small">${esc(s.kind)}</span>` : ''}${s.note ? `<p class="dim small">${esc(s.note)}</p>` : ''}</div></li>`).join('')}</ol></section></div>`;
    $('#rs-refine').onsubmit = async e => {
      e.preventDefault(); const ask = $('#rs-ask').value.trim(); if (!ask) return;
      try { await api('/api/web/research', {parent: id, ask}); resDraw($('#view'), renderToken); } catch (err) { toast(err.message); }
    };
    const rm = $('#rs-remap');
    if (rm) rm.onclick = async () => { rm.disabled = true; rm.textContent = 'Drawing…'; try { await api('/api/web/research', {action: 'remap', id}); } catch (err) { toast(err.message); } setTimeout(() => current === 'research' && resOpen === id && resDraw($('#view'), renderToken), 25000); };
    resMap($('#rs-map'), d.map || {nodes: [], edges: []});
  }
  $('#rs-del').onclick = async () => { if (!(await confirmSheet('Delete this research?', 'It can’t be brought back.', 'Delete', true))) return; try { await api('/api/web/research', {action: 'delete', id}); location.hash = 'research'; } catch (err) { toast(err.message); } };
}
screens.research = {
  title: 'Research',
  render(v, my) { resOpen = +(location.hash.slice(1).split('/')[1] || 0) || null; return resDraw(v, my); },
  leave() { clearTimeout(resTimer); clearInterval(resClock); },
};
