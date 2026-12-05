/* ================= Blender's panels in a Blender window =================
   The window's “Panels” button (or N over the window, like Blender's sidebar) shows Blender's own Properties panels
   for Blender's active object: Object, Modifiers, Data (Mesh, Camera, Light…), Material, Physics, Scene, World,
   Render and Output, in Blender's order, with Blender's labels and values. The add-on reads them by running
   Blender's panel code (ARCHITECTURE.md 2f); here they are drawn and every change goes straight to Blender
   (pset: a value; pop: a button the panel showed), with Undo in Blender. The panel sits on the window's right
   side (also in the expanded view). Shown per window: o.blPan; the tab and which panels are open are remembered
   (prefs blPanTab, blPanOpen, blPanShut). */
const BLP = { tab: prefs.get('blPanTab', 'object'), open: new Set(prefs.get('blPanOpen', [])), shut: new Set(prefs.get('blPanShut', [])) };
const blPanOn = (o) => !!(o && o.blPan && blRoot(o));
/* tell each Blender whether one of its windows shows the panels (and which tab) */
function blPanSync() {
  for (const L of blOnList()) {
    const want = blWindows((o) => blPanOn(o) && blLinkOf(o) === L).length > 0 || (expandedWin && expandedWin.pan && blLinkFor(expandedWin.id) === L);
    const key = want ? BLP.tab + '|' + [...BLP.open].join(',') + '|' + [...BLP.shut].join(',') : 'off';
    if (L.panKey === key) continue;
    L.panKey = key;
    blSend(L, want ? { type: 'panels', on: true, tab: BLP.tab, open: [...BLP.open], shut: [...BLP.shut] } : { type: 'panels', on: false });
    if (!want) L.panels = null;
  }
}
function blPanToggle(id, on) {
  const o = doc && doc.objs[id]; if (!o || !blRoot(o)) return;
  const want = on == null ? !o.blPan : !!on;
  if (want) o.blPan = true; else delete o.blPan;
  changed(o); if (cur && !cur.ro) saveDoc('main');
  blPanSync(); blPanRefresh();
  if (want && !blIsOn(blLinkOf(o))) toast('Blender’s panels show as soon as Blender is connected.');
}
/* Blender sent its panels: draw them in every window (and the expanded view) that shows them */
function blPanMessage(L, m) { L.panels = m; if (m.tab) BLP.tab = m.tab; blPanRefresh(L); }
function blPanRefresh(L) {
  for (const { o, el } of blWindows()) {
    const box = el._w3 && el._w3.bl && el._w3.bl.pan; if (!box) continue;
    const show = blPanOn(o) && blIsOn(blLinkOf(o)) && !!blLinkOf(o).panels;
    box.hidden = !show;
    el.classList.toggle('bl-pan-on', show);
    if (show && (!L || blLinkOf(o) === L)) blPanDraw(box, blLinkOf(o));
  }
  if (expandedWin && expandedWin.pan) {
    const EL = blLinkFor(expandedWin.id), box = expandedWin.pan;
    box.hidden = !(blIsOn(EL) && EL.panels);
    if (!box.hidden && (!L || EL === L)) blPanDraw(box, EL);
  }
}
/* draw the panels into box; while you type or drag a value in it, it waits (and draws when you are done) */
function blPanDraw(box, L) {
  if (box.contains(document.activeElement) && /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName) || box._drag) { box._later = L; return; }
  box._later = null;
  const m = L.panels, ro = !!(cur && cur.ro), scroll = box.querySelector('.blp-body') ? box.querySelector('.blp-body').scrollTop : 0;
  const tabs = h('div', { class: 'blp-tabs', role: 'tablist' }, ...(m.tabs || []).map(([k, n]) => h('button', { class: 'blp-tab' + (k === m.tab ? ' on' : ''), role: 'tab', 'aria-selected': String(k === m.tab), title: n, onclick: () => { BLP.tab = k; prefs.set('blPanTab', k); blPanSync(); } }, n)));
  const head = h('div', { class: 'blp-head' }, h('b', null, m.obj ? m.obj : 'No active object'), h('span', { class: 'blp-hint' }, ro ? 'View only' : 'Changes go to Blender'),
    h('button', { class: 'blp-x', title: 'Hide Blender’s panels (N)', 'aria-label': 'Hide Blender’s panels', onclick: () => { const id = box._id; if (id) blPanToggle(id, false); else blPanExpandToggle(false); } }, svg('close')));
  const body = h('div', { class: 'blp-body' });
  const ctx = { L, ro };
  for (const p of m.panels || []) body.append(blPanPanel(p, ctx, 0));
  if (!(m.panels || []).length) body.append(h('p', { class: 'blp-none' }, 'Nothing to set here.'));
  box.replaceChildren(head, tabs, body);
  body.scrollTop = scroll;
}
function blPanPanel(p, ctx, depth) {
  const isOpen = p.hide || BLP.open.has(p.id) || (!p.closed && !BLP.shut.has(p.id));
  const sec = h('section', { class: 'blp-panel' + (depth ? ' sub' : '') + (p.hide ? ' nohead' : '') });
  if (!p.hide) {
    const tw = h('button', { class: 'blp-ph', 'aria-expanded': String(isOpen), onclick: () => {
      if (isOpen) { BLP.open.delete(p.id); BLP.shut.add(p.id); } else { BLP.shut.delete(p.id); BLP.open.add(p.id); }
      prefs.set('blPanOpen', [...BLP.open].slice(-300)); prefs.set('blPanShut', [...BLP.shut].slice(-300)); blPanSync();
      const b = sec.querySelector(':scope > .blp-pc'); if (b) b.hidden = isOpen;     // right away; Blender sends the rest
    } }, svg(isOpen ? 'chevD' : 'chevR'), h('span', null, p.n));
    const hd = h('span', { class: 'blp-phd' }, ...(p.hd || []).map((x) => blPanItem(x, ctx, true)));
    sec.append(h('div', { class: 'blp-phrow' }, tw, hd));
  }
  const c = h('div', { class: 'blp-pc', hidden: !isOpen });
  for (const x of p.c || []) { const e = blPanItem(x, ctx, false); if (e) c.append(e); }
  for (const s of p.sub || []) c.append(blPanPanel(s, ctx, depth + 1));
  sec.append(c);
  return sec;
}
/* send a value to Blender (undo: one step in Blender's history; while dragging only the last one counts) */
async function blPanSet(ctx, a, v, undo = true) {
  if (!a || ctx.ro) return;
  try { await blAsk(ctx.L, { type: 'pset', a, v, undo }); } catch (e) { toast(e.message); blPanSync(); }
}
async function blPanOp(ctx, op, pr) {
  if (ctx.ro) return;
  try { await blAsk(ctx.L, { type: 'pop', op, pr: pr || {} }, 60000); } catch (e) { toast(e.message); }
}
function blPanNum(x, ctx, i, label) {
  const val = Array.isArray(x.v) ? x.v[i] : x.v, int = x.t === 'i';
  const step = int ? 1 : x.u === '°' ? 1 : Math.pow(10, -Math.min(3, Math.max(1, (x.pr || 3) - 1)));
  const fmt = (n) => (int ? String(Math.round(n)) : String(+(+n).toFixed(Math.min(x.pr == null ? 3 : x.pr, 4))));
  const lim = (n) => { if (x.mn != null) n = Math.max(x.mn, n); if (x.mx != null) n = Math.min(x.mx, n); return int ? Math.round(n) : n; };
  const inp = h('input', { class: 'blp-num', type: 'text', inputmode: 'decimal', value: fmt(val) + (x.u || ''), 'aria-label': (x.n || '') + (label ? ' ' + label : ''), title: x.d || '', disabled: ctx.ro || x.ro });
  const send = (n, undo) => { const a = x.a ? (Array.isArray(x.v) ? [...x.a.slice(0, 4), i] : x.a) : null; blPanSet(ctx, a, lim(n), undo); };
  inp.addEventListener('focus', () => { inp.value = fmt(val); inp.select(); });
  inp.addEventListener('keydown', (e) => { e.stopPropagation(); if (e.key === 'Enter') inp.blur(); if (e.key === 'Escape') { inp.value = fmt(val); inp.blur(); } });
  inp.addEventListener('change', () => { let s = inp.value.replace(/[^\d.,eE+\-*/() ]/g, '').replace(',', '.'); let n = parseFloat(s); if (/[*/+]/.test(s.slice(1))) { try { n = Function('"use strict";return (' + s + ')')(); } catch {} } if (isFinite(n)) send(n, true); });
  // drag the value sideways to change it, like Blender
  inp.addEventListener('pointerdown', (e) => {
    if (ctx.ro || x.ro || document.activeElement === inp || e.button !== 0) return;
    e.preventDefault(); const box = inp.closest('.blp'); const x0 = e.clientX; let moved = false, n = +val, last = 0;
    inp.setPointerCapture(e.pointerId); if (box) box._drag = true;
    const mv = (ev) => { const d = ev.clientX - x0; if (Math.abs(d) > 3) moved = true; if (!moved) return; n = lim(+val + d * step * (ev.shiftKey ? 0.1 : 1) * (int ? 0.25 : 1)); inp.value = fmt(n) + (x.u || ''); if (now() - last > 80) { last = now(); send(n, false); } };
    const up = () => { inp.removeEventListener('pointermove', mv); inp.removeEventListener('pointerup', up); inp.removeEventListener('pointercancel', up); if (box) box._drag = false; if (moved) send(n, true); else inp.focus(); if (box && box._later) setTimeout(() => blPanDraw(box, box._later), 50); };
    inp.addEventListener('pointermove', mv); inp.addEventListener('pointerup', up); inp.addEventListener('pointercancel', up);
  });
  return inp;
}
function blPanItem(x, ctx, inHead) {
  if (!x) return null;
  const off = ctx.ro || x.ro;
  if (x.k === 'row' || x.k === 'col' || x.k === 'box') {
    const e = h('div', { class: 'blp-' + x.k + (x.off ? ' off' : '') });
    if (x.h) e.append(h('div', { class: 'blp-heading' }, x.h));
    for (const c of x.c || []) { const ce = blPanItem(c, ctx, inHead); if (ce) e.append(ce); }
    return e.childNodes.length ? e : null;
  }
  if (x.k === 'l') return h('div', { class: 'blp-label' + (x.dim ? ' dim' : '') }, x.n);
  if (x.k === 'sep') return h('div', { class: 'blp-sep' });
  if (x.k === 'op') return h('button', { class: 'blp-btn' + (x.danger ? ' danger' : ''), disabled: ctx.ro, title: x.op, onclick: () => blPanOp(ctx, x.op, x.pr) }, x.n || x.op);
  if (x.k === 'opm') return h('button', { class: 'blp-btn blp-opm', disabled: ctx.ro, onclick: (e) => openMenu(e.currentTarget, [{ label: x.n, header: true }, ...(x.it || []).map(([v, n]) => ({ label: n, fn: () => blPanOp(ctx, x.op, { ...(x.pr || {}), [x.prop]: v }) }))]) }, svg('plus'), x.n);
  if (x.k === 'pe') return h('button', { class: 'blp-btn seg' + (x.on ? ' on' : ''), disabled: ctx.ro || !x.a, onclick: () => blPanSet(ctx, x.a, x.val) }, x.n);
  if (x.k === 'slot') return h('button', { class: 'blp-slot' + (x.on ? ' on' : ''), disabled: ctx.ro, onclick: () => blPanSet(ctx, x.a, x.i) }, svg('palette'), x.n);
  if (x.k === 'list') {        // a list like Blender's (vertex groups, shape keys, UV maps…): click to make one active, double-click to rename
    const box = h('div', { class: 'blp-list', role: 'listbox' });
    (x.it || []).forEach((row, i) => {
      const name = h('span', { class: 'blp-lname' }, row.n);
      const r = h('div', { class: 'blp-lrow' + (i === x.act ? ' on' : ''), role: 'option', 'aria-selected': String(i === x.act), title: row.a ? 'Double-click to rename' : '', onclick: () => { if (x.aa && i !== x.act) blPanSet(ctx, x.aa, i); } }, name);
      if (row.v) { const v = blPanItem({ ...row.v, n: '' }, ctx, true); if (v) r.append(v); }
      if (row.a && !ctx.ro) r.addEventListener('dblclick', () => {
        const inp = h('input', { class: 'blp-text', value: row.n, 'aria-label': 'Name' });
        name.replaceWith(inp); inp.focus(); inp.select();
        inp.addEventListener('keydown', (e) => { e.stopPropagation(); if (e.key === 'Enter') inp.blur(); if (e.key === 'Escape') { inp.value = row.n; inp.blur(); } });
        inp.addEventListener('blur', () => { if (inp.value.trim() && inp.value !== row.n) blPanSet(ctx, row.a, inp.value.trim()); inp.replaceWith(name); });
      });
      box.append(r);
    });
    if (!(x.it || []).length) box.append(h('div', { class: 'blp-lrow dim' }, '(empty)'));
    return box;
  }
  if (x.k === 'sub') {
    const p = { id: x.id, n: x.n, closed: x.closed, hd: x.hd, c: x.c };
    return blPanPanel(p, ctx, 1);
  }
  if (x.k !== 'p') return null;
  let ctl;
  if (x.t === 'b') {
    if (Array.isArray(x.v)) ctl = h('span', { class: 'blp-bools' }, ...x.v.map((b, i) => { const c = h('input', { type: 'checkbox', checked: b, disabled: off, title: (x.d || '') + ' ' + 'XYZW'[i], 'aria-label': (x.n || x.d || 'Option') + ' ' + 'XYZW'[i] }); c.addEventListener('change', () => blPanSet(ctx, [...x.a.slice(0, 4), i], c.checked)); return c; }));
    else {
      const c = h('input', { type: 'checkbox', checked: x.v, disabled: off, 'aria-label': x.n || x.d || 'Option' });
      c.addEventListener('change', () => blPanSet(ctx, x.a, c.checked));
      ctl = x.n && !x.sp ? h('label', { class: 'blp-check', title: x.d || '' }, c, h('span', null, x.n)) : c;
      if (x.n && !x.sp) return h('div', { class: 'blp-prop' }, ctl);
    }
  } else if (x.t === 'f' || x.t === 'i') {
    if (Array.isArray(x.v)) ctl = h('div', { class: 'blp-vec' }, ...x.v.map((_, i) => h('div', { class: 'blp-vrow' }, h('span', { class: 'blp-ax' }, x.v.length <= 4 ? 'XYZW'[i] : String(i + 1)), blPanNum(x, ctx, i, 'XYZW'[i]))));
    else ctl = blPanNum(x, ctx, 0);
  } else if (x.t === 'c') {
    const c = h('input', { type: 'color', class: 'blp-color', value: x.v, disabled: off, 'aria-label': x.n || 'Colour', title: x.d || '' });
    c.addEventListener('change', () => blPanSet(ctx, x.a, { c: c.value, al: x.al }));
    ctl = h('span', { class: 'blp-colrow' }, c);
    if (x.al != null) { const al = { ...x, t: 'f', v: x.al, n: 'Alpha', u: '', mn: 0, mx: 1, a: null }; const ai = blPanNum(al, { ...ctx, ro: off }, 0); ai.addEventListener('change', () => { const n = parseFloat(ai.value); if (isFinite(n)) blPanSet(ctx, x.a, { c: c.value, al: clamp(n, 0, 1) }); }); ctl.append(ai); }
  } else if (x.t === 's') {
    const t = h('input', { class: 'blp-text', value: x.v, disabled: off, 'aria-label': x.n || 'Text', title: x.d || '' });
    t.addEventListener('keydown', (e) => { e.stopPropagation(); if (e.key === 'Enter') t.blur(); });
    t.addEventListener('change', () => blPanSet(ctx, x.a, t.value));
    ctl = t;
  } else if (x.t === 'e') {
    if (x.flag) ctl = h('div', { class: 'blp-flags' }, ...(x.it || []).map(([v, n]) => { const on = (x.v || []).includes(v); return h('button', { class: 'blp-btn seg' + (on ? ' on' : ''), disabled: off, onclick: () => blPanSet(ctx, x.a, on ? x.v.filter((y) => y !== v) : [...(x.v || []), v]) }, n); }));
    else if (x.ex && (x.it || []).length <= 6) ctl = h('div', { class: 'blp-segs' }, ...(x.it || []).map(([v, n]) => h('button', { class: 'blp-btn seg' + (v === x.v ? ' on' : ''), disabled: off, onclick: () => blPanSet(ctx, x.a, v) }, n)));
    else {
      const sel = h('select', { class: 'blp-sel', disabled: off || (x.it || []).length < 2, 'aria-label': x.n || 'Choice', title: x.d || '' }, ...(x.it || []).map(([v, n]) => h('option', { value: v, selected: v === x.v }, n)));
      sel.addEventListener('change', () => blPanSet(ctx, x.a, sel.value));
      ctl = sel;
    }
  } else if (x.t === 'ptr') {
    if (x.opts && !off) {
      const sel = h('select', { class: 'blp-sel', 'aria-label': x.n || 'Choose', title: x.d || '' }, h('option', { value: '' }, '(none)'), ...x.opts.map((n) => h('option', { value: n, selected: n === x.v }, n)));
      sel.addEventListener('change', () => blPanSet(ctx, x.a, sel.value || null));
      ctl = sel;
    } else ctl = h('span', { class: 'blp-ptr' }, x.v || '(none)');
  } else return null;
  if (inHead) return ctl;
  return h('div', { class: 'blp-prop' + (x.sp ? ' split' : '') }, x.n ? h('span', { class: 'blp-pl', title: x.d || '' }, x.n) : (x.sp ? h('span', { class: 'blp-pl' }) : null), ctl);
}
/* the panels in a Blender window (made once per window; shown with o.blPan) */
function blPanMount(el) {
  const w = el._w3; if (!w || !w.bl || w.bl.pan) return;
  const box = h('aside', { class: 'blp', hidden: true, 'aria-label': 'Blender’s panels' });
  for (const ev of ['pointerdown', 'dblclick', 'wheel', 'contextmenu']) box.addEventListener(ev, (e) => e.stopPropagation());
  box.addEventListener('keydown', (e) => e.stopPropagation());
  box.addEventListener('focusout', () => setTimeout(() => { if (box._later && !box.contains(document.activeElement)) blPanDraw(box, box._later); }, 30));
  box._id = el.dataset.id;
  w.body.append(box); w.bl.pan = box;
}
function blPanExpanded(host) {       // the expanded view of a Blender window: the panels on its right, shown at once
  const box = h('aside', { class: 'blp big', 'aria-label': 'Blender’s panels' });
  for (const ev of ['pointerdown', 'dblclick', 'wheel', 'contextmenu', 'keydown']) box.addEventListener(ev, (e) => e.stopPropagation());
  box.addEventListener('focusout', () => setTimeout(() => { if (box._later && !box.contains(document.activeElement)) blPanDraw(box, box._later); }, 30));
  host.append(box);
  return box;
}
function blPanExpandToggle(on) {
  if (!expandedWin) return;
  const want = on == null ? !expandedWin.pan : !!on;
  if (want && !expandedWin.pan) expandedWin.pan = blPanExpanded(expandedWin.view.cv.parentElement);
  else if (!want && expandedWin.pan) { expandedWin.pan.remove(); expandedWin.pan = null; }
  blPanSync(); blPanRefresh();
}
