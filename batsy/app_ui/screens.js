'use strict';
// Batsy's app: Print, Company, Calls, Files, Settings and More. (Core, Home and Chat are in app.js.) Each screen paints its last
// answer at once and then replaces it with the fresh one.
fetchers.print = async () => {
  const [st, sl, cur, plate] = await Promise.all([api('/api/status'), api('/api/slices').catch(() => ({slices: []})), api('/api/slice').catch(() => null), api('/api/plate').catch(() => null)]);
  return {st, sl, cur, plate};
};
fetchers.company = async () => { const [ov, od] = await Promise.all([api('/api/shop/overview'), api('/api/shop/orders?limit=200')]); return {ov, od}; };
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
function sliceCard(cur) {
  if (!cur || !cur.t) return `<section class="card"><header><h2>Sliced</h2></header><p class="empty">Nothing sliced yet.</p></section>`;
  const meta = [cur.time, cur.grams ? Math.round(cur.grams) + '\u00a0g' : '', cur.metres ? cur.metres + '\u00a0m' : ''].filter(Boolean).join(' · ');
  return `<section class="card" aria-labelledby="h-sc"><header><h2 id="h-sc">Sliced</h2><span class="dim small">${esc(meta)}</span></header>
    <img class="slice-img" alt="Preview of the sliced model" data-img="/api/slice/preview?t=${cur.t}"><p><b>${esc(cur.title)}</b></p>
    <div class="row wrap" style="margin-top:12px"><button class="btn primary grow" data-print>${ico('print')} Print</button><button class="btn grow" data-slice3d>3D toolpaths</button><button class="btn grow" data-start="again">Position</button></div></section>`;
}
function drawPrint(v, d) {
  if (!mine(v, 'print')) return;
  if (same(v, [d.st.printer, d.sl, d.cur, d.plate, d.st.filament, d.st.model_preview && d.st.model_preview.t])) return;
  const {st, sl, cur, plate} = d, p = st.printer || {}, fil = st.filament && st.filament.loaded, y = window.scrollY;
  const pl = plateCard(plate);
  v.innerHTML = `<div class="printgrid">${pl ? `<div class="full">${pl}</div>` : ''}
    <div>${printerCard(p)}${modelCard(st.model_preview)}
      <section class="card" aria-labelledby="h-pc"><header><h2 id="h-pc">Controls</h2></header>
        <div class="row wrap"><button class="btn" style="flex:1 1 45%" data-cmd="Preheat the printer for PLA">Preheat PLA</button><button class="btn" style="flex:1 1 45%" data-cmd="Home the printer">Home axes</button><button class="btn" style="flex:1 1 45%" data-cmd="Turn the printer motors off">Motors off</button><button class="btn" style="flex:1 1 45%" data-cmd="Cool the printer down">Cool down</button></div>
        <p class="dim small" style="margin-top:10px">These go through Batsy, so it asks before moving or heating anything.</p></section>
      ${fil ? `<section class="card"><header><h2>Filament</h2></header><p><b>${esc(fil.colour)} ${esc(fil.material)}</b> · ${Math.round(fil.left_g)} g left</p></section>` : ''}</div>
    <div>${sliceCard(cur)}
      <section class="card" aria-labelledby="h-sl"><header><h2 id="h-sl">Recently sliced</h2></header>
        ${sl.slices.length ? `<ul class="list">${sl.slices.slice(0, 12).map(x => `<li><button class="recent" data-key="${esc(x.key)}"><img class="thumb" alt="" data-img="/api/slices/preview?key=${encodeURIComponent(x.key)}"><span class="grow"><b>${esc(x.name)}</b><br><small class="dim">${esc(x.preset || '')} · ${esc(x.time)} · ${x.grams} g</small></span></button></li>`).join('')}</ul>` : '<p class="empty">Nothing sliced yet.</p>'}</section></div></div>`;
  hydrate(v); window.scrollTo(0, y);
  v.onclick = async e => {
    const b = e.target.closest('button'); if (!b) return;
    try {
      if (b.dataset.pr) return printerAction(b.dataset.pr);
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
  render(v, my) { return paint(v, my, 'print', drawPrint, 4); },
  async refresh() { drawPrint($('#view'), await load('print')); },
};

// --- COMPANY ----------------------------------------------------------------------------------------------------------------
const STAGES = [['quote', 'Quote'], ['confirmed', 'Confirmed'], ['printing', 'Printing'], ['ready', 'Ready'], ['delivered', 'Delivered']];
const cname = o => (o.customer && o.customer.name) || (typeof o.customer === 'string' ? o.customer : '') || 'No customer';
function drawCompany(v, {ov, od}) {
  if (!mine(v, 'company')) return;
  const view = store.get('cview', 'stage');
  if (same(v, [ov.month, ov.today, view, od.orders.map(o => [o.id, o.status, o.price, o.price_override, o.paid, o.title, cname(o)])])) return;
  const m = ov.month || {}, by = {};
  for (const o of od.orders) (by[o.status] = by[o.status] || []).push(o);
  const money = o => o.price_override ?? o.price ?? 0;
  const card = o => `<li><button class="ord" data-o="${o.id}"><span class="t"><b>${esc(o.code)}</b> ${esc(o.title)}</span><span class="dim small">${esc(cname(o))} · ${inr(money(o))}${o.due ? ' · due ' + esc(String(o.due).slice(0, 10)) : ''}</span></button></li>`;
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
    <div class="seg" role="group" aria-label="Group orders"><button class="chip" data-view="stage" aria-pressed="${view === 'stage'}">By stage</button><button class="chip" data-view="person" aria-pressed="${view === 'person'}">By person</button></div>
    ${view === 'person' ? `<div class="people">${Object.entries(people).sort((a, b) => b[1].length - a[1].length).map(person).join('')}</div>` : `<div class="board">${STAGES.map(col).join('')}</div>`}</div>`;
  v.onclick = async e => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.view) { store.set('cview', b.dataset.view); delete v.dataset.sig; return drawCompany(v, {ov, od}); }
    if (b.dataset.delall) {
      if (!await confirmSheet(`Deliver ${b.dataset.who}’s ready orders?`, 'They are marked delivered. Edit an order afterwards if the price changed.', 'Deliver')) return;
      try { for (const id of b.dataset.delall.split(',')) await api('/api/shop/order', {id: +id, action: 'deliver'}); toast('Delivered.'); delete v.dataset.sig; drawCompany(v, await load('company')); } catch (err) { toast(err.message); }
      return;
    }
    if (b.dataset.o) openOrder(+b.dataset.o);
  };
}
screens.company = {
  title: 'Company',
  render(v, my) { return paint(v, my, 'company', drawCompany, 3); },
  async refresh() { drawCompany($('#view'), await load('company')); },
};
async function openOrder(id) {
  const o = await api('/api/shop/order?id=' + id);
  const parts = (o.parts || []).map(p => `<li><b>${p.qty || 1}×</b><span>${esc(p.name || p.file || 'part')}</span><span class="dim small">${esc(p.material || '')}</span></li>`).join('');
  const price = o.price_override ?? o.price, due = o.due ? String(o.due).slice(0, 10) : '';
  const s = sheet(`<h2>${esc(o.code)}</h2><p class="dim">${esc((o.customer && o.customer.name) || '')} · cost ${inr(o.spent)}</p>
    <form id="oform"><div class="fields"><label class="field full"><span>Title</span><input type="text" name="title" value="${esc(o.title)}"></label>
      <label class="field"><span>Price (₹)</span><input type="number" inputmode="decimal" name="price_override" value="${price ?? ''}"></label>
      <label class="field"><span>Paid so far (₹)</span><input type="number" inputmode="decimal" name="paid" value="${o.paid || 0}"></label>
      <label class="field"><span>Stage</span><select name="status">${['quote', 'confirmed', 'printing', 'ready', 'delivered', 'cancelled'].map(x => `<option ${x === o.status ? 'selected' : ''}>${x}</option>`).join('')}</select></label>
      <label class="field"><span>Due</span><input type="text" name="due" placeholder="2026-12-20" value="${esc(due)}"></label>
      <label class="field full"><span>Notes</span><textarea name="notes" rows="2">${esc(o.notes || '')}</textarea></label></div>
    ${parts ? `<ul class="parts">${parts}</ul>` : ''}
    <div class="row wrap" style="margin-top:14px"><button class="btn primary grow" type="submit">Save</button>${o.status === 'ready' ? '<button class="btn good grow" type="button" data-a="deliver">Delivered</button>' : ''}<button class="btn grow" type="button" data-x>Close</button></div></form>`);
  const refresh = () => { delete $('#view').dataset.sig; load('company').then(d => drawCompany($('#view'), d)); };
  $('#oform', s).onsubmit = async e => {
    e.preventDefault(); const f = new FormData(e.target), body = {id, action: 'edit'};
    for (const [k, v] of f.entries()) { const cur = k === 'price_override' ? price : k === 'due' ? due : o[k]; if (String(v) !== String(cur ?? '')) body[k] = ['price_override', 'paid'].includes(k) ? (v === '' ? null : +v) : v; }
    if (Object.keys(body).length === 2) return closeSheet();
    try { await api('/api/shop/order', body); closeSheet(); toast('Saved.'); refresh(); } catch (err) { toast(err.message); }
  };
  s.onclick = async e => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.x !== undefined) return closeSheet();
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
    v.innerHTML = `<div class="stack"><section class="card"><ul class="list">${[['calls', 'Calls', 'Make, schedule and review calls'], ['files', 'Files', 'Models and files sent to Batsy'], ['settings', 'Settings', 'Look, text size, notifications']]
      .map(([id, t, d]) => `<li><a href="#${id}" class="row grow" style="text-decoration:none;color:inherit;min-height:56px">${ico(id)}<div class="grow"><b>${t}</b><p class="dim small">${d}</p></div></a></li>`).join('')}</ul></section></div>`;
  },
};
