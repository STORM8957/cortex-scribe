/* ================= Edit Mode in a Blender window =================
   Tab over a Blender window (or the window bar's Edit button) puts Blender's active mesh into Edit Mode. Blender's
   own picture then shows its points, edges and faces, and the window edits them like Blender: 1 / 2 / 3 choose
   points, edges or faces; a click chooses the one under the pointer (Shift adds or removes), B drags a box (only
   visible ones, unless X-ray), A all, Alt + A none; G / R / S move, turn and resize the chosen ones; E extrudes and
   pulls along the normal, I insets and Ctrl + B bevels by dragging sideways, Ctrl + R cuts a loop through the edge
   you click; X deletes, M merges, F fills, H hides, Alt + H shows, L takes the linked ones. Blender does the work
   (the add-on picks with the window's own camera and runs Blender's own mesh tools, ARCHITECTURE.md 2f); after
   inset, bevel, subdivide and loop cut a small box lets you change the amount (like Blender's “Adjust Last
   Operation”). Everything is one step in Blender's Undo. Needs Blender's window (the picture); without it the
   button says so. */
const BLE = { adjust: null };
const blIsEdit = (L) => !!(L && L.mode === 'EDIT_MESH');
const blCanEdit = (L) => !!(blIsOn(L) && L.info && L.info.edit && L.info.portal);
const BL_EDIT_TOOLS = new Set(['box', 'normal', 'inset', 'bevel', 'loopcut']);
function blEditMsg(L, m) {
  L.mode = m.mode; L.selmode = m.selmode; if (L.info) { L.info.mode = m.mode; L.info.selmode = m.selmode; }
  if (!blIsEdit(L)) {          // back in Object Mode: Edit Mode's tools go back to looking around
    blAdjustHide();
    for (const [id, t] of [...BL.tools]) if (BL_EDIT_TOOLS.has(t) && blLinkFor(id) === L) BL.tools.set(id, 'view');
  }
  blRefreshBars();
}
/* where a pointer event is in the window, and the window's camera, as the add-on wants them */
function blEditWhere(o, L, v, e) {
  const r = v.cv.getBoundingClientRect();
  return { x: e.clientX - r.left, y: e.clientY - r.top, w: r.width, h: r.height, ...blViewReq(o, L, v), xray: !!o.xray };
}
async function blEditMode(id, to) {
  const o = doc && doc.objs[id], L = blLinkOf(o); if (!o || !blIsOn(L) || (cur && cur.ro)) return;
  if (!blCanEdit(L)) { toast(L.info && L.info.portal === false ? 'Edit Mode needs Blender’s window open (not only Blender in the background).' : 'Edit Mode needs the newer Blender add-on: Blender tab → Get the add-on.'); return; }
  const want = to || (blIsEdit(L) ? 'OBJECT' : 'EDIT');
  if (want === 'EDIT' && !L.act) { toast('Click a mesh object first, then Edit Mode.'); return; }
  const r = await blDo(L, { type: 'emode', to: want });
  if (r) { L.mode = r.mode; blSetTool(id, 'view'); if (want === 'EDIT') toast('Edit Mode: click points, edges or faces (1 / 2 / 3), then G / R / S, E, I, Ctrl + B, Ctrl + R… Tab goes back.'); }
}
const blSelMode = (L, what) => blDo(L, { type: 'eselmode', what });
function blEditClick(id, e, v) {
  const o = doc && doc.objs[id], L = blLinkOf(o);
  if (blTool(id) === 'loopcut') return blLoopCut(id, e, v);
  blAsk(L, { type: 'epick', ...blEditWhere(o, L, v, e), mode: e.shiftKey ? 'toggle' : 'set' }).then((r) => { BLE.count = r.n; blRefreshBars(); }).catch((err) => toast(err.message));
}
async function blLoopCut(id, e, v) {
  const o = doc && doc.objs[id], L = blLinkOf(o);
  try {
    const r = await blAsk(L, { type: 'epick', ...blEditWhere(o, L, v, e), what: 'edge', loopcut: true, cuts: 1 });
    blAdjustShow(id, 'loopcut', 'Loop cut', [['number_cuts', 'Cuts', 1, 1, 100, 1]], { edge_index: r.edge, object_index: r.oi });
  } catch (err) { toast(err.message); }
  blSetTool(id, 'view');
}
/* how many Blender units one pixel of the window is at the point it turns around (to set amounts by dragging) */
function blUnitsPerPx(v) {
  const r = v.cv.getBoundingClientRect(); if (!r.height) return 0.01;
  if (v.st.ortho > 0) return v.st.ortho / Math.max(r.width, r.height);
  const fov = (v.st.fov > 1 ? v.st.fov : 40) * Math.PI / 180;
  return 2 * v.st.dist * Math.tan(fov / 2) / r.height;
}
/* a drag in Edit Mode: box select, move / turn / size / pull the chosen ones, or set an amount (inset, bevel) */
function blEditToolDown(id, e, v) {
  const o = doc && doc.objs[id], L = blLinkOf(o), tool = blTool(id);
  if (tool === 'view' || tool === 'loopcut') return null;
  const where = blEditWhere(o, L, v, e), x0 = e.clientX, y0 = e.clientY;
  if (tool === 'box') {
    const body = v.cv.parentElement, rb = body.getBoundingClientRect(), box = h('div', { class: 'ble-box' });
    body.append(box);
    const place = (ev) => { const x1 = ev.clientX, y1 = ev.clientY; Object.assign(box.style, { left: Math.min(x0, x1) - rb.left + 'px', top: Math.min(y0, y1) - rb.top + 'px', width: Math.abs(x1 - x0) + 'px', height: Math.abs(y1 - y0) + 'px' }); };
    place(e);
    return {
      move(ev) { place(ev); },
      up(ev) { box.remove(); const r = v.cv.getBoundingClientRect(); blAsk(L, { type: 'ebox', ...where, x0: x0 - r.left, y0: y0 - r.top, x1: ev.clientX - r.left, y1: ev.clientY - r.top, mode: ev.ctrlKey ? 'sub' : ev.shiftKey ? 'add' : 'set' }).then((x) => { BLE.count = x.n; blRefreshBars(); }).catch((err) => toast(err.message)); },
      cancel() { box.remove(); },
    };
  }
  if (tool === 'inset' || tool === 'bevel') {
    let upp = blUnitsPerPx(v) * 0.5;
    const op = tool, segs = BLE.segments || 1;
    const args = (dx) => (op === 'inset' ? { thickness: +Math.max(0, dx * upp).toFixed(4), depth: 0 } : { offset: +Math.max(0, dx * upp).toFixed(4), segments: segs, affect: L.selmode && L.selmode[0] && !L.selmode[1] ? 'VERTICES' : 'EDGES' });
    let t = 0, last = null;
    blAsk(L, { type: 'eadj', phase: 'start', op, ...where }).then((r) => { if (r.upp > 0) upp = r.upp * 0.5; }).catch(() => {});      // Blender measures a pixel at the chosen part
    const send = (dx, final) => { const a = args(dx); last = a; blSend(L, { type: 'eadj', phase: 'value', op, args: a }); if (final) blSend(L, { type: 'eadj', phase: 'end' }); };
    return {
      move(ev) { if (now() - t > 110) { t = now(); send(ev.clientX - x0); } },
      up(ev, vv, moved) {
        send(ev.clientX - x0, true); blSetTool(id, 'view');
        if (op === 'inset') blAdjustShow(id, 'inset', 'Inset faces', [['thickness', 'Thickness', last.thickness, 0, 100, 0.01], ['depth', 'Depth', 0, -100, 100, 0.01]], {});
        else blAdjustShow(id, 'bevel', 'Bevel', [['offset', 'Width', last.offset, 0, 100, 0.01], ['segments', 'Segments', segs, 1, 100, 1]], { affect: last.affect });
      },
      cancel() { send(0, true); },
    };
  }
  // move / turn / size / pull along the normal (after extrude): Blender moves the chosen points live
  blAsk(L, { type: 'edrag', phase: 'start', tool, ...where }).catch((err) => { toast(err.message); blSetTool(id, 'view'); });
  let t = 0;
  const send = (ev, phase) => blSend(L, { type: 'edrag', phase, dx: ev.clientX - x0, dy: ev.clientY - y0 });
  return {
    move(ev) { if (now() - t > 40) { t = now(); send(ev, 'move'); } },
    up(ev) { send(ev, 'end'); if (tool === 'normal') blSetTool(id, 'view'); },
    cancel() { blSend(L, { type: 'edrag', phase: 'cancel' }); },
  };
}
async function blEditOp(L, op, args, okText) {
  try { const r = await blAsk(L, { type: 'eop', op, args: args || {} }); BLE.count = r.n; blRefreshBars(); if (okText) toast(okText); return r; } catch (e) { toast(e.message); return null; }
}
async function blExtrude(id) {
  const L = blLinkFor(id); const r = await blEditOp(L, 'extrude');
  if (r) { blSetTool(id, 'normal'); toast('Extruded: drag in the window to pull it out.'); }
}
async function blSubdivide(id) {
  const L = blLinkFor(id);
  blSend(L, { type: 'eadj', phase: 'start', op: 'subdivide' });
  try { await blAsk(L, { type: 'eadj', phase: 'value', op: 'subdivide', args: { number_cuts: 1 } }); blSend(L, { type: 'eadj', phase: 'end' }); blAdjustShow(id, 'subdivide', 'Subdivide', [['number_cuts', 'Cuts', 1, 1, 100, 1], ['smoothness', 'Smoothness', 0, 0, 1, 0.05]], {}); }
  catch (e) { toast(e.message); }
}
/* the small box after inset, bevel, subdivide, loop cut: change the amount, Blender does it again (Undo + redo) */
function blAdjustShow(id, op, title, fields, fixed) {
  blAdjustHide();
  const el = findObjEl(id), body = expandedWin && expandedWin.id === id ? expandedWin.view.cv.parentElement : el && el._w3 && el._w3.body; if (!body) return;
  const L = blLinkFor(id), vals = Object.fromEntries(fields.map((f) => [f[0], f[2]]));
  const box = h('div', { class: 'ble-adjust', role: 'group', 'aria-label': title });
  for (const ev of ['pointerdown', 'dblclick', 'wheel', 'keydown']) box.addEventListener(ev, (e) => e.stopPropagation());
  const redo = () => blAsk(L, { type: 'eadj', phase: 'redo', op, args: { ...fixed, ...vals } }).catch((e) => toast(e.message));
  box.append(h('div', { class: 'ble-adjust-h' }, h('b', null, title), h('button', { class: 'blp-x', 'aria-label': 'Close', onclick: blAdjustHide }, svg('close'))),
    ...fields.map(([k, label, v0, mn, mx, step]) => {
      const inp = h('input', { type: 'number', class: 'blp-num', value: v0, min: mn, max: mx, step, 'aria-label': label });
      inp.addEventListener('change', () => { const n = parseFloat(inp.value); if (!isFinite(n)) return; vals[k] = step >= 1 ? Math.round(clamp(n, mn, mx)) : clamp(n, mn, mx); redo(); });
      inp.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === 'Escape') { if (e.key === 'Enter') inp.dispatchEvent(new Event('change')); inp.blur(); } });      // then Blender's keys work over the window again
      return h('label', { class: 'blp-prop split' }, h('span', { class: 'blp-pl' }, label), inp);
    }));
  body.append(box); BLE.adjust = box;
}
function blAdjustHide() { if (BLE.adjust) { BLE.adjust.remove(); BLE.adjust = null; } }
/* the mesh tools (bar's Mesh button, right-click in Edit Mode) */
function blMeshItems(id) {
  const L = blLinkFor(id), op = (o, a, t) => () => blEditOp(L, o, a, t), tool = (k, msg) => () => { blSetTool(id, k); if (msg) toast(msg); };
  return [{ label: 'Mesh (Edit Mode)', header: true },
    { label: 'Extrude (E)', icon: 'upload', fn: () => blExtrude(id) },
    { label: 'Inset faces (I): drag sideways', icon: 'frame', fn: tool('inset', 'Drag sideways in the window: the inset follows.') },
    { label: 'Bevel (Ctrl + B): drag sideways', icon: 'curve', fn: tool('bevel', 'Drag sideways in the window: the bevel follows.') },
    { label: 'Loop cut (Ctrl + R): click an edge', icon: 'minus', fn: tool('loopcut', 'Click an edge: Blender cuts a loop across it.') },
    { label: 'Subdivide', icon: 'grid', fn: () => blSubdivide(id) },
    { label: 'Fill (F)', icon: 'shape', fn: op('fill') },
    { label: 'Bridge edge loops', fn: op('bridge') },
    { label: 'Merge (M)', icon: 'group', sub: () => [{ label: 'At the centre', fn: op('merge', { type: 'CENTER' }) }, { label: 'Collapse', fn: op('merge', { type: 'COLLAPSE' }) }, { label: 'By distance', fn: op('remove_doubles', { threshold: 0.0001 }) }] },
    { label: 'Delete (X)', icon: 'trash', danger: true, sub: () => [{ label: 'Vertices', fn: op('delete', { type: 'VERT' }) }, { label: 'Edges', fn: op('delete', { type: 'EDGE' }) }, { label: 'Faces', fn: op('delete', { type: 'FACE' }) }, { label: 'Only edges and faces', fn: op('delete', { type: 'EDGE_FACE' }) }, { sep: true }, { label: 'Dissolve vertices', fn: op('dissolve_verts') }, { label: 'Dissolve edges', fn: op('dissolve_edges') }, { label: 'Dissolve faces', fn: op('dissolve_faces') }] },
    { label: 'Split, separate, triangles', icon: 'dissect', sub: () => [{ label: 'Split', fn: op('split') }, { label: 'Separate the chosen part', fn: op('separate', { type: 'SELECTED' }) }, { label: 'Separate loose parts', fn: op('separate', { type: 'LOOSE' }) }, { label: 'Triangulate faces', fn: op('triangulate') }, { label: 'Triangles to quads', fn: op('tris_to_quads') }, { label: 'Poke faces', fn: op('poke') }] },
    { label: 'Shading and normals', icon: 'sparkle', sub: () => [{ label: 'Shade smooth', fn: op('smooth') }, { label: 'Shade flat', fn: op('flat') }, { label: 'Recalculate normals (outside)', fn: op('normals', { inside: false }) }, { label: 'Flip normals', fn: op('flip') }] },
    { sep: true },
    { label: 'Choose', icon: 'pointer', sub: () => [{ label: 'All (A)', fn: op('select_all', { action: 'SELECT' }) }, { label: 'None (Alt + A)', fn: op('select_all', { action: 'DESELECT' }) }, { label: 'Invert (Ctrl + I)', fn: op('select_all', { action: 'INVERT' }) }, { label: 'Linked (L)', fn: op('select_linked') }, { label: 'More', fn: op('select_more') }, { label: 'Less', fn: op('select_less') }, { label: 'Box (B): drag a box', fn: tool('box', 'Drag a box in the window (Shift adds, Ctrl takes away).') }] },
    { label: 'Hide (H) / Show all (Alt + H)', icon: 'eye', sub: () => [{ label: 'Hide the chosen ones', fn: op('hide', { unselected: false }) }, { label: 'Hide the others', fn: op('hide', { unselected: true }) }, { label: 'Show all', fn: op('reveal') }] },
    { sep: true },
    { label: 'Back to Object Mode (Tab)', icon: 'cube', fn: () => blEditMode(id, 'OBJECT') }];
}
/* Edit Mode's keys over a Blender window (called from the window's key handler); true when the key was used */
function blEditKey(id, e) {
  const o = doc && doc.objs[id], L = blLinkOf(o); if (!blIsOn(L)) return false;
  const key = e.key.toLowerCase(), plain = !e.ctrlKey && !e.altKey && !e.shiftKey && !e.metaKey;
  if (key === 'tab' && !e.ctrlKey && !e.altKey) { blEditMode(id); return true; }
  if (!blIsEdit(L)) return false;
  const op = (name, args) => { blEditOp(L, name, args); return true; };
  if (plain && /^Digit[123]$/.test(e.code)) { blSelMode(L, ['vert', 'edge', 'face'][+e.code.slice(5) - 1]); return true; }
  if (plain && key === 'e') { blExtrude(id); return true; }
  if (plain && key === 'i') { blSetTool(id, 'inset'); toast('Drag sideways in the window: the inset follows.'); return true; }
  if (e.ctrlKey && key === 'b') { blSetTool(id, 'bevel'); toast('Drag sideways in the window: the bevel follows.'); return true; }
  if (e.ctrlKey && key === 'r') { blSetTool(id, 'loopcut'); toast('Click an edge: Blender cuts a loop across it.'); return true; }
  if (e.ctrlKey && key === 'i') return op('select_all', { action: 'INVERT' });
  if (plain && key === 'b') { blSetTool(id, 'box'); return true; }
  if (plain && key === 'a') return op('select_all', { action: 'SELECT' });
  if (e.altKey && key === 'a') return op('select_all', { action: 'DESELECT' });
  if (plain && key === 'l') return op('select_linked');
  if (plain && key === 'f') return op('fill');
  if (plain && key === 'h') return op('hide', { unselected: false });
  if (e.altKey && key === 'h') return op('reveal');
  if (plain && (key === 'x' || key === 'delete')) { const el = findObjEl(id); openMenu(el || pointAnchor(innerWidth / 2, innerHeight / 3), blMeshItems(id).find((x) => /^Delete/.test(x.label || '')).sub()); return true; }
  if (plain && key === 'm') { const el = findObjEl(id); openMenu(el || pointAnchor(innerWidth / 2, innerHeight / 3), blMeshItems(id).find((x) => /^Merge/.test(x.label || '')).sub()); return true; }
  return false;
}

/* ================= Blender's menus in a Blender window =================
   The window bar's Menus button (and the right-click menu) shows Blender's own 3D View menus for the mode Blender
   is in: View, Select, Add, Object (Object Mode) or Mesh, Vertex, Edge, Face, UV (Edit Mode). The add-on reads them
   by running Blender's menu code (like the panels) and runs a chosen command with Blender's 3D View as its place.
   Commands that need the mouse in Blender's own view (move, rotate, knife…) are left out; the window has its own
   tools for those. */
async function blMenus(id, anchor) {
  const L = blLinkFor(id); if (!blIsOn(L)) { toast('Connect Blender first: Blender tab → Connect.'); return; }
  if (!blCanEdit(L)) { toast('Blender’s menus need the newer Blender add-on with Blender’s window open: Blender tab → Get the add-on.'); return; }
  let r; try { r = await blAsk(L, { type: 'menus' }); } catch (e) { toast(e.message); return; }
  const run = (op, pr) => blDo(L, { type: 'mop', op, pr: pr || {} }, (x) => x.name + ' (in Blender).');
  const conv = (items) => (items || []).map((x) => {
    if (x.k === 'sep') return { sep: true };
    if (x.k === 'l') return { label: x.n, header: true };
    if (x.k === 'sub') return { label: x.n, sub: () => conv(x.c) };
    if (x.k === 'opm') return { label: x.n, sub: () => (x.it || []).map(([v, n]) => ({ label: n, fn: () => run(x.op, { ...(x.pr || {}), [x.prop]: v }) })) };
    if (x.k === 'p') return { label: x.n || x.d, checked: !!x.v, fn: () => blDo(L, { type: 'pset', a: x.a, v: !x.v }) };
    return { label: x.n, fn: () => run(x.op, x.pr) };
  });
  const menus = r.menus || [];
  if (!menus.length) { toast('Blender sent no menus for this mode.'); return; }
  openMenu(anchor, [{ label: 'Blender’s menus (' + (r.mode === 'EDIT_MESH' ? 'Edit Mode' : 'Object Mode') + ')', header: true }, ...menus.map((m) => ({ label: m.n, sub: () => conv(m.c) }))]);
}

/* ================= updating Blender's add-on from the app =================
   The app carries the newest add-on (Get the add-on). When a connected Blender has an older one, its window bar and
   the Blender tab offer Update: from add-on 1.3 on, the app sends it and Blender switches to it by itself (with
   “Allow scripts” on); an older add-on is updated once by hand (Get the add-on → Install from Disk). */
const blAddonVersion = () => { const m = /"version":\s*\((\d+),\s*(\d+),\s*(\d+)\)/.exec(BLENDER_ADDON.py || ''); return m ? [+m[1], +m[2], +m[3]] : null; };
const blVer = (s) => String(s || '0').split('.').map((x) => +x || 0);
function blAddonOld(L) {
  const mine = blAddonVersion(); if (!mine || !blIsOn(L) || !L.info) return false;
  const theirs = blVer(L.info.addon || '1.2.0');
  for (let i = 0; i < 3; i++) { if ((theirs[i] || 0) < mine[i]) return true; if ((theirs[i] || 0) > mine[i]) return false; }
  return false;
}
async function blUpdateAddon(L) {
  if (!blIsOn(L)) return;
  if (!L.info.update) {          // an add-on older than 1.3: once by hand
    modal({ title: 'Update Blender’s add-on', body: [h('p', null, 'This Blender has an older Cortex Scribe add-on (' + (L.info.addon || 'before 1.3') + '). Update it once by hand; after that the app updates it by itself.'),
      h('ol', { class: 'wl-steps' }, h('li', null, h('b', null, 'Get the add-on'), ' (the button below).'), h('li', null, 'In Blender: Edit → Preferences → Add-ons → the arrow at the top right → ', h('b', null, 'Install from Disk…'), ' → choose cortex_scribe_link.zip.'), h('li', null, 'Close Blender and open it again.'))],
      actions: [{ label: 'Close' }, { label: 'Get the add-on', kind: 'primary', fn: () => { blDownloadAddon(); } }] });
    return;
  }
  const r = await blDo(L, { type: 'update', py: BLENDER_ADDON.py, toml: BLENDER_ADDON.toml });
  if (r) toast('Blender’s add-on is updated: Blender switches to it now (the link comes back by itself in a moment).');
}
