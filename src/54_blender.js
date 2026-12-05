/* ================= Blender link (the app side) =================
   A Blender window is a 3D window (m3d) with `bl: {}` that shows a Blender on this computer, through the Cortex
   Scribe add-on (blender-addon/, BlenderBridge in 11b_platform.js, ARCHITECTURE.md 2f).
   The portal: Blender draws each window's view itself (its 3D View's look: shading, outlines, grid, overlays) and
   sends it as a picture; the window shows that picture. Blender's objects also come as a light copy (one THREE group
   per object), used for clicking and dragging objects, and shown instead of Blender's picture when Blender can't draw
   (an old add-on, Blender without its window, Blender minimised) and in windows that show only some objects or move
   them apart (Pieces → Arrange).
   Several Blenders: each Blender takes the first free port from 3480 to 3489 (blenderPort pref for the first one).
   The app looks on all of them and keeps one link per Blender (BL.links: port → link). A window remembers its Blender
   (bl.src: { port, file }) and can show another (the window's bar and right-click menu: Which Blender). Windows on
   different pages and several windows on one page can show the same Blender, each with its own view.
   Everything a 3D window has (camera-angle windows, spin, X-ray, screenshots, recordings, notes with arrows, expand,
   the menu for several windows) plus Blender's own: click to select (Shift adds), tools to move, turn and resize the
   chosen objects (G, R, S like in Blender), add, colour, duplicate, hide and delete objects, look through Blender's
   cameras (a window per camera, turning it moves the camera), follow Blender's view both ways, play the animation,
   render a picture onto the page, undo in Blender and let the AI write a Blender script (shown before it runs). The
   Blender tab in the ribbon has the same, plus connecting, sending a Cortex Scribe 3D model to Blender and
   downloading the add-on.
   Fields on a Blender window: bl { src?: { port, file } (its Blender), only?: [names] (only these objects),
   arr?: 'explode' | 'row' | 'grid' }, blFollow (follows Blender's view), blCam (looks through this Blender camera).
   The geometry is not saved with the page (it lives in Blender); the window keeps a snapshot (src) for when Blender
   isn't open. */
const BL = { links: new Map(), trying: new Set(), err: '', tools: new Map(), hover: null, scanT: 0, fastUntil: 0, tried: false, needCode: false, no3d: false, starting: false, views: new Map(), sig: '' };
const BL_SPAN = 10;              // ports looked at: blenderPort … blenderPort + 9
const blWanted = () => BlenderBridge.available && (prefs.get('blenderUsed', false) || objList((o) => !!o.bl).length > 0);
const blNewLink = (port) => ({ port, conn: null, state: 'connecting', info: null, objs: new Map(), sel: new Set(), act: null, view: null, frame: null, sid: 0, got: false,
  reqs: new Map(), nextId: 1, dragging: new Set(), dragUntil: 0, lastSend: 0, pics: new Map(), sent: new Map(), turnMsg: null, turnT: 0, camUndo: 0, codeAt: 0 });
const blList = () => [...BL.links.values()].sort((a, b) => a.port - b.port);
const blOnList = () => blList().filter((L) => L.state === 'on');
const blIsOn = (L) => !!L && L.state === 'on';
const blFile = (L) => (L && L.info && L.info.file) || 'Untitled';
const blLabel = (L) => blFile(L) + (blOnList().filter((x) => blFile(x) === blFile(L)).length > 1 ? ' (port ' + L.port + ')' : '');
/* the state shown in the ribbon and the windows: connected to one or more Blenders, a code is needed, looking, or none */
function blState() {
  const l = blList();
  if (l.some((L) => L.state === 'on')) return 'on';
  if (BL.no3d) return 'no3d';
  if (BL.needCode || l.some((L) => L.state === 'code')) return 'code';
  if (!BL.tried && (BL.trying.size || l.length)) return 'connecting';
  return BL.tried ? 'nobridge' : 'off';
}

/* ---- which Blender a window shows ---- */
const blRoot = (o) => (!o ? null : o.bl ? o : o.camOf && doc && doc.objs[o.camOf] && doc.objs[o.camOf].bl ? doc.objs[o.camOf] : null);
function blLinkOf(o) {
  const r = blRoot(o); if (!r) return null;
  const src = r.bl && r.bl.src, on = blOnList();
  if (!src) return on[0] || null;                  // not tied to a Blender yet: the first one (and it is remembered)
  const named = src.file && src.file !== 'Untitled';
  if (named) { const same = on.filter((L) => blFile(L) === src.file); return same.find((L) => L.port === src.port) || same[0] || null; }
  return on.find((L) => L.port === src.port && blFile(L) === 'Untitled') || on.find((L) => L.port === src.port) || null;
}
const blLinkFor = (id) => blLinkOf(doc && doc.objs[id]);
/* the Blender the ribbon's buttons talk to: the chosen Blender window's, else the first window's, else the first Blender */
function blCurLink() {
  const s = selObjs().find((o) => o.t === 'm3d' && blRoot(o)); const a = s && blLinkOf(s); if (a) return a;
  for (const o of objList((x) => x.t === 'm3d' && !!blRoot(x))) { const L = blLinkOf(o); if (L) return L; }
  return blOnList()[0] || null;
}
function blBind(o, L, save) {        // the window (and its camera windows) shows this Blender from now on
  const r = blRoot(o); if (!r || !L) return;
  const src = { port: L.port, file: blFile(L) };
  if (r.bl.src && r.bl.src.port === src.port && r.bl.src.file === src.file) return;
  r.bl = { ...r.bl, src }; changed(r);
  if (save) saveDoc('main');
}
function blUse(id, L) {
  const o = doc && doc.objs[id]; if (!blRoot(o) || !L || (cur && cur.ro)) return;
  blBind(o, L, true);
  for (const { o: w, v } of blWindows((x) => blRoot(x) === blRoot(o))) { v.refit(); blViewOf(w); }
  blCamsFollow(); blRefresh();
  toast('This window shows the Blender with “' + blFile(L) + '” now.');
}
function blWhichItems(id) {
  const o = doc && doc.objs[id], L = blLinkOf(o), on = blOnList();
  if (!on.length) return [{ label: 'No Blender is connected', header: true }];
  return [{ label: 'Which Blender this window shows', header: true }, ...on.map((x) => ({ label: blLabel(x) + ' · Blender ' + ((x.info && x.info.blender) || ''), checked: x === L, fn: () => blUse(id, x) }))];
}

/* ---- connecting: look on the ports, one link per Blender ---- */
async function blConnect(force) {
  if (!BlenderBridge.available) return;
  if (!force && !blWanted()) return;
  if (force) BL.fastUntil = now() + 30000;
  if (!prefs.get('blenderCode', '')) { BL.needCode = true; blRefresh(); return; }
  BL.needCode = false;
  if (V3.ok !== true) {
    if (BL.starting) return;
    BL.starting = true; const ok = await v3Init(); BL.starting = false;
    if (!ok) { BL.no3d = true; blRefresh(); return; }
  }
  BL.no3d = false;
  blScan();
}
function blScan() {
  clearTimeout(BL.scanT); BL.scanT = 0;
  if (!BlenderBridge.available || !blWanted() || !prefs.get('blenderCode', '')) return;
  const base = BlenderBridge.port;
  for (let p = base; p < base + BL_SPAN; p++) {
    const L = BL.links.get(p);
    if (L && L.state === 'code' && now() - L.codeAt > 65000) BL.links.delete(p);     // try a refused code again after a while
    else if (L) continue;
    blOpen(p);
  }
  blRefresh();
  BL.scanT = setTimeout(blScan, now() < BL.fastUntil ? 3000 : 12000);
}
function blOpen(port) {
  if (BL.trying.has(port) || BL.links.has(port)) return;
  BL.trying.add(port);
  let L = null;
  const conn = BlenderBridge.connect(port, {
    open() { BL.trying.delete(port); L = blNewLink(port); L.conn = conn; BL.links.set(port, L); conn.send({ type: 'hello', code: prefs.get('blenderCode', ''), app: 'Cortex Scribe' }); },
    message: (m) => { if (L) blMessage(L, m); },
    binary: (b) => { if (L) blPic(L, b); },
    close() {
      BL.trying.delete(port);
      if (!L) { if (!BL.trying.size && !BL.tried) { BL.tried = true; blRefresh(); } return; }     // no Blender on this port
      L.conn = null;
      for (const r of L.reqs.values()) r.reject(new Error('Blender closed the link.'));
      L.reqs.clear();
      blClearScene(L);
      for (const p of L.pics.values()) if (p.bmp && p.bmp.close) p.bmp.close();
      L.pics.clear(); L.sent.clear();
      BL.tried = true;
      if (L.state === 'code') { L.codeAt = now(); blRefresh(); return; }       // keep it: a Blender here needs another code
      BL.links.delete(port);
      BL.fastUntil = now() + 60000;            // Blender closed: look again soon (it may come back)
      blRefresh();
      if (blWanted() && !BL.scanT) BL.scanT = setTimeout(blScan, 2000);
    },
  });
}
function blDisconnect() {
  clearTimeout(BL.scanT); BL.scanT = 0; prefs.set('blenderUsed', false);
  for (const L of blList()) { L.state = 'off'; if (L.conn) L.conn.close(); }
  BL.links.clear(); BL.tried = false; blRefresh();
}
/* send a request; resolves with Blender's answer ({ ok, … }) */
function blAsk(L, m, timeout = 20000) {
  if (!blIsOn(L) || !L.conn) return Promise.reject(new Error('Blender isn’t connected. Open Blender with the Cortex Scribe add-on, then Blender tab → Connect.'));
  const id = L.nextId++;
  return new Promise((resolve, reject) => {
    const t = setTimeout(() => { L.reqs.delete(id); reject(new Error('Blender didn’t answer in time.')); }, timeout);
    L.reqs.set(id, { resolve: (v) => { clearTimeout(t); resolve(v); }, reject: (e) => { clearTimeout(t); reject(e); } });
    L.conn.send({ ...m, id });
  });
}
const blSend = (L, m) => { if (blIsOn(L) && L.conn) L.conn.send(m); };
function blFileChanged(L, was) {       // Save As in Blender: the windows tied to that Blender keep showing it
  const nowF = blFile(L); if (was === nowF) return;
  for (const o of objList((x) => x.t === 'm3d' && !!x.bl && !!x.bl.src)) if (o.bl.src.port === L.port && o.bl.src.file === was) { o.bl = { ...o.bl, src: { port: L.port, file: nowF } }; changed(o); }
  if (cur && !cur.ro) saveDoc('main');
}
function blMessage(L, m) {
  if (m.type === 'welcome') {
    L.state = 'on'; L.info = m; BL.err = ''; prefs.set('blenderUsed', true); L.mode = m.mode || 'OBJECT'; L.selmode = m.selmode;
    blRefresh(); blBindWaiting();
  } else if (m.type === 'error') {
    if (m.why === 'code') {
      L.state = 'code'; L.codeAt = now();
      if (!blOnList().length) { prefs.set('blenderCode', ''); BL.needCode = true; }
      BL.err = 'That code didn’t match. Look at the Cortex Scribe tab in Blender’s sidebar (press N in the 3D View).';
    } else BL.err = m.msg || 'Blender refused the link.';
    blRefresh();
  } else if (m.type === 'done') {
    const r = L.reqs.get(m.id); if (!r) return; L.reqs.delete(m.id);
    if (m.ok) r.resolve(m); else r.reject(new Error(m.msg || 'Blender couldn’t do that.'));
  } else if (m.type === 'scene') {
    const was = blFile(L), sid0 = L.sid;
    blClearScene(L);
    L.info = { ...(L.info || {}), ...m, objects: undefined }; L.sid = m.sid || L.sid + 1; L.got = true;
    if (L.sid === sid0) blFileChanged(L, was);
    for (const e of m.objects || []) blAddObj(L, e);
    L.sel = new Set((m.objects || []).filter((e) => e.sel).map((e) => e.n)); L.act = m.act || null;
    L.frame = { frame: m.frame, fstart: m.fstart, fend: m.fend, playing: !!m.playing, anim: m.anim };
    blHighlight(L); blCamsFollow(); blRedraw(L); blRefresh(); blSnapshotSoon();
  } else if (m.type === 'info') {       // the file was saved under another name (or the scene renamed)
    const was = blFile(L); L.info = { ...(L.info || {}), ...m }; blFileChanged(L, was); blRefresh();
  } else if (m.type === 'add') { for (const e of m.objects || []) blAddObj(L, e); blHighlight(L); blRedraw(L); blRefresh(); blSnapshotSoon(); }
  else if (m.type === 'del') { for (const n of m.names || []) blDropObj(L, n); blRedraw(L); blRefresh(); blSnapshotSoon(); }
  else if (m.type === 'xf') {
    const hold = now() < L.dragUntil;
    for (const [n, mat] of m.objs || []) { const ob = L.objs.get(n); if (!ob || (hold && L.dragging.has(n))) continue; blSetMatrix(ob, mat); }
    blCamsFollow(); blRedraw(L); blSnapshotSoon();
  } else if (m.type === 'vis') { for (const [n, v] of m.objs || []) { const ob = L.objs.get(n); if (ob) ob.e.vis = !!v; } blRedraw(L); blSnapshotSoon(); }
  else if (m.type === 'geo') { const ob = L.objs.get(m.n); if (ob) { blSetGeo(ob, m.geo); blHighlight(L); blRedraw(L); blSnapshotSoon(); } }
  else if (m.type === 'sel') { L.sel = new Set(m.sel || []); L.act = m.act || null; blHighlight(L); blRedraw(L); blRefreshBars(); }
  else if (m.type === 'frame') { L.frame = { frame: m.frame, fstart: m.fstart, fend: m.fend, playing: !!m.playing, anim: m.anim }; blRefreshBars(); if (rtab === 'blender') blRibbonFrame(); }
  else if (m.type === 'panels') blPanMessage(L, m);       // Blender's panels (55_blpanels.js)
  else if (m.type === 'mode') blEditMsg(L, m);            // Object / Edit Mode (57_bledit.js)
  else if (m.type === 'view') {
    L.view = m;
    if (now() - L.lastSend > 400) for (const { o, v } of blWindows((x) => !!x.blFollow)) if (blLinkOf(o) === L) blFollowView(L, o, v);
  }
}
/* windows not tied to a Blender yet take the first one (on pages you can change) */
function blBindWaiting() {
  if (!cur || cur.ro || !doc) return;
  let any = false;
  for (const o of objList((x) => x.t === 'm3d' && !!x.bl && !x.bl.src)) { const L = blLinkOf(o); if (L) { blBind(o, L, false); any = true; } }
  if (any) saveDoc('main');
}

/* ---- the portal: Blender's own picture of each window's view ----
   A window asks for its view (size, and its camera or the Blender camera it looks through) whenever that changes;
   Blender draws it while its 3D View draws and sends it back as a PNG ('CSF1', header length, JSON header, PNG).
   The window shows the newest picture. If Blender doesn't answer for a while (minimised, busy), the copy shows. */
const blWinKey = (id, x) => (cur ? cur.id : '') + ':' + id + (x ? ':' + x : '');
let blGreyCv = null;
function blGrey() { if (!blGreyCv) { blGreyCv = document.createElement('canvas'); blGreyCv.width = blGreyCv.height = 2; const c = blGreyCv.getContext('2d'); c.fillStyle = '#3d3d3d'; c.fillRect(0, 0, 2, 2); } return blGreyCv; }
/* does this window show Blender's picture? (not when it shows only some objects or moves them apart) */
function blPortalFits(o) { const r = blRoot(o); return !!r && !(Array.isArray(r.bl.only) && r.bl.only.length) && !r.bl.arr; }
/* the Blender camera a window looks through: its own (blCam), or the scene's camera while it follows Blender's view
   and Blender looks through that camera (number pad 0 in Blender) */
function blCamOf(o, L) {
  if (!o || !L) return null;
  if (o.blCam && L.objs.has(o.blCam)) return o.blCam;
  if (o.blFollow && L.view && L.view.persp === 'CAMERA' && L.view.camera && L.objs.has(L.view.camera)) return L.view.camera;
  return null;
}
/* Blender's 3D View's angle of view for a window of this shape: its lens (50 mm unless changed in Blender's View
   panel) on a 72 mm wide sensor fitted to the longer side, like Blender */
function blViewFov(L, aspect) {
  const lens = (L && ((L.view && L.view.lens) || (L.info && L.info.lens))) || 50, long = 2 * Math.atan(36 / lens);
  return (aspect >= 1 ? 2 * Math.atan(Math.tan(long / 2) / aspect) : long) * 180 / Math.PI;
}
const blOrthoWidth = (L, dist) => dist * 72 / ((L && ((L.view && L.view.lens) || (L.info && L.info.lens))) || 50);     // Blender's flat view: how wide the longer side is
function blFovFor(id, W, H) {
  const o = doc && doc.objs[id], L = blLinkOf(o); if (!blRoot(o)) return 0;
  const cam = blCamOf(o, L), ob = cam && L.objs.get(cam);
  return ob ? blCamFovy(ob, W / H) : blViewFov(L, W / H);
}
/* the window's camera as Blender takes it: its own orbit view (angle, flat), or the Blender camera it looks through */
function blViewReq(o, L, v) {
  const camName = blCamOf(o, L);
  return camName ? { blcam: camName } : { cam: { th: +v.st.th.toFixed(5), ph: +v.st.ph.toFixed(5), dist: +v.st.dist.toFixed(5), tgt: [v.st.tgt.x, v.st.tgt.y, v.st.tgt.z].map((x) => +x.toFixed(5)), fov: v.st.fov > 1 && v.st.fov < 170 ? +v.st.fov.toFixed(4) : 40, ...(v.st.ortho > 0 ? { ortho: +v.st.ortho.toFixed(5) } : {}) } };
}
function blPortal(win, id, v, W, H, peek) {
  const o = doc && doc.objs[id], L = blLinkOf(o);
  if (!blIsOn(L) || !L.conn || !L.info || !L.info.portal || !blPortalFits(o) || !v.st.tgt) return null;
  BL.views.set(win, { v, port: L.port });
  const p = L.pics.get(win);
  if (!peek) {
    const req = blViewReq(o, L, v);
    req.w = W; req.h = H; if (o.xray) req.xray = true;
    const key = JSON.stringify(req);
    let s = L.sent.get(win);
    if (!s || s.key !== key) {
      s = { key, n: (s ? s.n : 0) + 1, wait: (s && s.wait) || now() };
      L.sent.set(win, s);
      L.conn.send({ type: 'portal', win, n: s.n, ...req });
      clearTimeout(s.lateT); s.lateT = setTimeout(() => { if (v.cv.isConnected) { v.draw(); blRefreshBars(); } }, 2600);
    }
    if (s.wait && now() - s.wait > 2500) return null;      // Blender hasn't drawn for a while: the copy
  }
  return p ? p.bmp : peek ? null : blGrey();
}
const blPortalLate = (L, win) => { const s = L && L.sent.get(win); return !!(s && s.wait && now() - s.wait > 2500); };
function blPic(L, buf) {
  const u8 = new Uint8Array(buf); if (u8.length < 12 || u8[0] !== 67 || u8[1] !== 83 || u8[2] !== 70 || u8[3] !== 49) return;
  const hl = new DataView(buf).getUint32(4); let head;
  try { head = JSON.parse(new TextDecoder().decode(u8.subarray(8, 8 + hl))); } catch { return; }
  if (!head || head.type !== 'pic' || !head.win) return;
  blSend(L, { type: 'ack', win: head.win, n: head.n });
  const s = L.sent.get(head.win), wasLate = blPortalLate(L, head.win);
  if (s && head.n === s.n) s.wait = 0; else if (s) s.wait = now();     // caught up, or Blender is still busy with older ones
  const png = new Blob([u8.subarray(8 + hl)], { type: 'image/png' });
  createImageBitmap(png).then((bmp) => {
    const old = L.pics.get(head.win), x = BL.views.get(head.win);
    if (old && old.n > head.n) { bmp.close && bmp.close(); return; }
    if (old && old.bmp && old.bmp.close) old.bmp.close();
    L.pics.set(head.win, { bmp, n: head.n, w: head.w, h: head.h, t: now() });
    if (x && x.v.cv.isConnected) x.v.draw();
    if (!old || wasLate) blRefreshBars();
  }).catch(() => {});
}
/* tell each Blender which windows are still shown (the others are forgotten there) */
function blPortalsTidy() {
  for (const [win, x] of [...BL.views]) if (!x.v.cv.isConnected) BL.views.delete(win);
  for (const L of blOnList()) {
    const wins = [...BL.views].filter(([, x]) => x.port === L.port).map(([w]) => w);
    for (const w of [...L.pics.keys()]) if (!wins.includes(w)) { const p = L.pics.get(w); if (p.bmp && p.bmp.close) p.bmp.close(); L.pics.delete(w); L.sent.delete(w); }
    for (const w of [...L.sent.keys()]) if (!wins.includes(w)) L.sent.delete(w);
    blSend(L, { type: 'portals', wins });
  }
}
setInterval(blPortalsTidy, 5000);
function blViewOf(o) { const el = findObjEl(o.id); const v = el && el._w3 && el._w3.view; if (v) v.draw(); }

/* ---- the copy of the scene: one THREE group per Blender object (outer: moved by the window's arrangement; node: Blender's matrix) ---- */
function b64f32(s) { const bin = atob(s || ''); const u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i); return new Float32Array(u.buffer, 0, u.length >> 2); }
function blAddObj(L, e) {
  if (!V3.T || !e || !e.n) return;
  blDropObj(L, e.n);
  const T = V3.T, outer = new T.Group(), node = new T.Group();
  outer.userData.model = true; outer.userData.bl = e.n; outer.visible = false;
  node.matrixAutoUpdate = false; outer.add(node);
  const sc = { parts: [], bl: e.n, port: L.port };
  V3.cache.set(sc, outer); V3.scene.add(outer);
  const ob = { e, outer, node, sc, meshes: [], box: null };
  L.objs.set(e.n, ob);
  blSetMatrix(ob, e.m);
  if (e.geo) blSetGeo(ob, e.geo);
}
function blDropObj(L, n) {
  const ob = L.objs.get(n); if (!ob) return;
  L.objs.delete(n); L.sel.delete(n);
  V3.scene.remove(ob.outer); V3.cache.delete(ob.sc);
  for (const me of ob.meshes) { me.geometry.dispose(); me.material.dispose(); }
}
function blClearScene(L) { for (const n of [...L.objs.keys()]) blDropObj(L, n); L.got = false; blRedraw(L); }
function blSetMatrix(ob, m) { if (!Array.isArray(m) || m.length !== 16) return; ob.e.m = m; ob.node.matrix.fromArray(m); ob.node.matrixWorldNeedsUpdate = true; ob.box = null; }
function blSetGeo(ob, g) {
  const T = V3.T;
  for (const me of ob.meshes) { ob.node.remove(me); me.geometry.dispose(); me.material.dispose(); }
  ob.meshes = []; ob.box = null; ob.outer.userData.xray = undefined; ob.e.geo = g ? { tris: g.tris, big: !!g.big } : null;
  if (!g) return;
  const matOf = (mt) => { mt = mt || {}; const op = mt.op == null ? 1 : clamp(+mt.op, 0.02, 1); const mat = new T.MeshStandardMaterial({ color: new T.Color(/^#[0-9a-f]{6}$/i.test(mt.c || '') ? mt.c : '#cccccc'), metalness: clamp(+mt.metal || 0, 0, 1), roughness: clamp(mt.rough == null ? 0.5 : +mt.rough, 0, 1), transparent: op < 1, opacity: op, side: T.DoubleSide }); return { mat, op }; };
  const add = (geom, mt) => { const { mat, op } = matOf(mt); const me = new T.Mesh(geom, mat); me.userData.op = op; me.userData.bl = ob.e.n; ob.node.add(me); ob.meshes.push(me); };
  if (g.big) {         // too many triangles: its bounding box stands in for it
    const bb = g.bb || []; if (bb.length !== 8) return;
    const mn = [0, 1, 2].map((i) => Math.min(...bb.map((p) => p[i]))), mx = [0, 1, 2].map((i) => Math.max(...bb.map((p) => p[i])));
    const geom = new T.BoxGeometry(Math.max(1e-3, mx[0] - mn[0]), Math.max(1e-3, mx[1] - mn[1]), Math.max(1e-3, mx[2] - mn[2]));
    geom.translate((mn[0] + mx[0]) / 2, (mn[1] + mx[1]) / 2, (mn[2] + mx[2]) / 2);
    add(geom, { ...(g.mats || [])[0], op: 0.5 });
    return;
  }
  if (!g.p) return;
  const pos = b64f32(g.p), nor = b64f32(g.nm);
  const groups = Array.isArray(g.g) && g.g.length ? g.g : [[0, pos.length / 3, 0]];
  for (const [start, count, mi] of groups) {
    if (!(count > 0)) continue;
    const geom = new T.BufferGeometry();
    geom.setAttribute('position', new T.BufferAttribute(pos.subarray(start * 3, (start + count) * 3), 3));
    if (nor.length === pos.length) geom.setAttribute('normal', new T.BufferAttribute(nor.subarray(start * 3, (start + count) * 3), 3)); else geom.computeVertexNormals();
    geom.computeBoundingSphere();
    add(geom, (g.mats || [])[mi] || (g.mats || [])[0]);
  }
}
/* Blender's selection shows as an orange glow in the copy (the active object a little brighter), like Blender's outline */
function blHighlight(L) {
  for (const ob of L.objs.values()) {
    const on = L.sel.has(ob.e.n), act = on && L.act === ob.e.n;
    for (const me of ob.meshes) if (me.material.emissive) { me.material.emissive.setHex(on ? 0xff7a1a : 0x000000); me.material.emissiveIntensity = act ? 0.55 : on ? 0.35 : 0; }
  }
}
/* an object's box in the scene (Blender's matrix, without the window's arrangement) */
function blBox(ob) {
  if (ob.box) return ob.box;
  const T = V3.T, b = new T.Box3();
  for (const me of ob.meshes) { if (!me.geometry.boundingBox) me.geometry.computeBoundingBox(); b.union(me.geometry.boundingBox.clone().applyMatrix4(ob.node.matrix)); }
  ob.box = b; return b;
}

/* ---- Blender windows ---- */
function blWindows(filter) {
  const out = [];
  for (const o of objList((x) => x.t === 'm3d' && !!blRoot(x))) { if (filter && !filter(o)) continue; const el = findObjEl(o.id); if (el && el._w3 && el._w3.view) out.push({ o, el, v: el._w3.view }); }
  return out;
}
function blRedraw(L) {
  for (const { o, v } of blWindows()) if (!L || blLinkOf(o) === L) v.draw();
  if (expandedWin && expandedWin.view && doc && blRoot(doc.objs[expandedWin.id])) expandedWin.view.draw();
}
function blItems(o, xr) {
  const L = blLinkOf(o);
  if (!blIsOn(L) || !L.got || !V3.T) return null;
  const only = Array.isArray(o.bl && o.bl.only) && o.bl.only.length ? new Set(o.bl.only) : null;
  const list = [...L.objs.values()].filter((ob) => ob.meshes.length && ob.e.vis && (!only || only.has(ob.e.n)));
  const off = blArrange(o, list);
  return list.map((ob) => ({ scene: ob.sc, pos: off.get(ob.e.n) || [0, 0, 0], key: 'b', xray: xr }));
}
/* Pieces → Arrange for a Blender window: the objects moved apart in this window only (Blender keeps them where they are) */
function blArrange(o, list) {
  const out = new Map(), k = o.bl && o.bl.arr; if (!k || list.length < 2) return out;
  const T = V3.T, boxes = list.map((ob) => [ob, blBox(ob)]).filter(([, b]) => !b.isEmpty());
  const all = new T.Box3(); for (const [, b] of boxes) all.union(b);
  const c = all.getCenter(new T.Vector3()), size = all.getSize(new T.Vector3()), gap = Math.max(size.x, size.z) * 0.15 + 0.2;
  if (k === 'explode') {
    for (const [ob, b] of boxes) { const d = b.getCenter(new T.Vector3()).sub(c); if (d.length() < 1e-3) d.set(0, 1, 0).multiplyScalar(size.y * 0.3); out.set(ob.e.n, [d.x * 0.9, d.y * 0.9, d.z * 0.9]); }
  } else {
    const sorted = boxes.slice().sort((a, b) => a[0].e.n.localeCompare(b[0].e.n));
    const cols = k === 'row' ? sorted.length : Math.ceil(Math.sqrt(sorted.length));
    let x = 0, z = 0, rowD = 0; const cell = Math.max(...sorted.map(([, b]) => { const s = b.getSize(new T.Vector3()); return Math.max(s.x, s.z); })) + gap;
    sorted.forEach(([ob, b], i) => {
      if (i && i % cols === 0) { x = 0; z += rowD + gap; rowD = 0; }
      const s = b.getSize(new T.Vector3()), bc = b.getCenter(new T.Vector3());
      const tx = k === 'row' ? x + s.x / 2 : (i % cols) * cell, tz = k === 'row' ? 0 : z;
      out.set(ob.e.n, [tx - bc.x, all.min.y - b.min.y, tz - bc.z]);
      x += s.x + gap; rowD = Math.max(rowD, s.z);
    });
  }
  return out;
}
function blViewKey(id) { const o = doc && doc.objs[id], r = blRoot(o), L = blLinkOf(o); return r ? 'bl:' + (L ? L.port + ':' + L.sid + ':' + (L.objs.size ? 1 : 0) : '-') + ':' + JSON.stringify((r.bl && r.bl.only) || '') : null; }
const blTool = (id) => BL.tools.get(id) || 'view';
function blSetTool(id, t) { BL.tools.set(id, t); blRefreshBars(); }

/* picking: the Blender object under a point of a window */
function blPick(L, v, e) {
  const rc = v.ray(e.clientX, e.clientY); if (!rc) return null;
  V3.scene.updateMatrixWorld(true);
  const meshes = []; for (const ob of L.objs.values()) if (ob.outer.visible) meshes.push(...ob.meshes);
  const hit = rc.intersectObjects(meshes, false)[0];
  return hit ? { name: hit.object.userData.bl, point: hit.point, rc } : { name: null, point: null, rc };
}
function blClick(id, e, v) {
  const o = doc && doc.objs[id], L = blLinkOf(o); if (!blRoot(o) || !blIsOn(L) || (cur && cur.ro)) return;
  if (blIsEdit(L) && blCanEdit(L)) return blEditClick(id, e, v);      // Edit Mode: Blender picks the point / edge / face
  const p = blPick(L, v, e); if (!p) return;
  if (e.shiftKey) { if (!p.name) return; if (L.sel.has(p.name)) L.sel.delete(p.name); else { L.sel.add(p.name); L.act = p.name; } blSend(L, { type: 'select', names: [p.name], mode: 'toggle' }); }
  else { L.sel = new Set(p.name ? [p.name] : []); L.act = p.name; blSend(L, { type: 'select', names: p.name ? [p.name] : [], mode: 'set' }); }
  blHighlight(L); blRedraw(L); blRefreshBars();
}
/* the Move, Turn and Size tools: drag the chosen objects (or the one under the pointer); Blender follows live */
function blToolDown(id, e, v) {
  const o = doc && doc.objs[id], L = blLinkOf(o); if (!blRoot(o) || !blIsOn(L) || (cur && cur.ro)) return null;
  if (blIsEdit(L) && blCanEdit(L)) return blEditToolDown(id, e, v);
  const tool = blTool(id); if (!['move', 'turn', 'size'].includes(tool)) return null;
  const T = V3.T, p = blPick(L, v, e); if (!p) return null;
  if (p.name && !L.sel.has(p.name)) { L.sel = new Set([p.name]); L.act = p.name; blSend(L, { type: 'select', names: [p.name], mode: 'set' }); blHighlight(L); }
  const names = [...L.sel].filter((n) => L.objs.has(n)); if (!names.length) return null;
  const st0 = names.map((n) => ({ n, m0: new T.Matrix4().fromArray(L.objs.get(n).e.m) }));
  const pivot = new T.Vector3(); for (const s of st0) pivot.add(new T.Vector3().setFromMatrixPosition(s.m0)); pivot.divideScalar(st0.length);
  const camPos = new T.Vector3(), fwd = new T.Vector3();
  p.rc.camera.getWorldPosition(camPos); p.rc.camera.getWorldDirection(fwd);
  const plane = new T.Plane().setFromNormalAndCoplanarPoint(fwd.clone(), pivot);
  const start = p.rc.ray.intersectPlane(plane, new T.Vector3()) || pivot.clone();
  const x0 = e.clientX, y0 = e.clientY;
  L.dragging = new Set(names);
  let sendT = 0;
  const apply = (final) => {
    const objs = st0.map((s) => { const ob = L.objs.get(s.n); return ob ? [s.n, ob.e.m] : null; }).filter(Boolean);
    if (final || now() - sendT > 40) { sendT = now(); blSend(L, { type: 'xform', objs, undo: !!final }); }
  };
  return {
    move(ev, vv) {
      let M;
      if (tool === 'move') {
        const rc = vv.ray(ev.clientX, ev.clientY); if (!rc) return;
        const pt = rc.ray.intersectPlane(plane, new T.Vector3()); if (!pt) return;
        const d = pt.sub(start); M = new T.Matrix4().makeTranslation(d.x, d.y, d.z);
      } else {
        const toP = new T.Matrix4().makeTranslation(pivot.x, pivot.y, pivot.z), fromP = new T.Matrix4().makeTranslation(-pivot.x, -pivot.y, -pivot.z);
        const r = tool === 'turn' ? new T.Matrix4().makeRotationAxis(fwd.clone().normalize(), -(ev.clientX - x0) * 0.012)
          : (() => { const f = clamp(Math.exp(-(ev.clientY - y0) * 0.006 + (ev.clientX - x0) * 0.004), 0.02, 50); return new T.Matrix4().makeScale(f, f, f); })();
        M = toP.multiply(r).multiply(fromP);
      }
      for (const s of st0) { const ob = L.objs.get(s.n); if (ob) blSetMatrix(ob, new T.Matrix4().multiplyMatrices(M, s.m0).toArray()); }
      L.dragUntil = now() + 800; blRedraw(L); apply(false);
    },
    up(ev, vv, moved) { if (moved) apply(true); L.dragUntil = now() + 700; setTimeout(() => { if (now() >= L.dragUntil) L.dragging.clear(); }, 800); blRefreshBars(); },
    cancel() { for (const s of st0) { const ob = L.objs.get(s.n); if (ob) blSetMatrix(ob, s.m0.toArray()); } blRedraw(L); },
  };
}
/* the window's view turned by hand: send it to Blender (Follow Blender's view) or move the Blender camera it looks through */
function blTurned(id, v, spin) {
  const o = doc && doc.objs[id], L = blLinkOf(o); if (!blRoot(o) || !blIsOn(L) || !v.st.tgt) return;
  if (v.st.autoOrtho && !spin) { v.st.ortho = 0; v.st.autoOrtho = false; v.draw(); }      // Blender's Auto Perspective
  const orbit = { th: v.st.th, ph: v.st.ph, dist: v.st.dist, tgt: [v.st.tgt.x, v.st.tgt.y, v.st.tgt.z] };
  let msg;
  const cam = blCamOf(o, L);
  if (cam) {
    const m = blCamMatrix(orbit), ob = L.objs.get(cam);
    blSetMatrix(ob, m); L.dragging = new Set([cam]); L.dragUntil = now() + 600;
    msg = { type: 'xform', objs: [[cam, m]], undo: false };
    clearTimeout(L.camUndo); L.camUndo = setTimeout(() => { const x = L.objs.get(cam); if (x) blSend(L, { type: 'xform', objs: [[cam, x.e.m]], undo: true }); }, 700);
    blRedraw(L);
  } else if (o.blFollow) msg = { type: 'view', ...orbit, persp: v.st.ortho > 0 ? 'ORTHO' : 'PERSP' };
  if (!msg) return;
  // at most every 50 ms, and always the last one
  L.turnMsg = msg; L.lastSend = now();
  if (!L.turnT) L.turnT = setTimeout(() => { L.turnT = 0; if (L.turnMsg) blSend(L, L.turnMsg); L.turnMsg = null; }, 50);
}

/* ---- Blender's cameras: a camera's matrix ↔ the orbit of a window (tgt in front of the camera, at the scene's middle) ---- */
function blSceneCenter(L) {
  const T = V3.T, b = new T.Box3();
  for (const ob of L.objs.values()) if (ob.meshes.length && ob.e.vis) b.union(blBox(ob));
  return b.isEmpty() ? new T.Vector3(0, 0.5, 0) : b.getCenter(new T.Vector3());
}
/* the camera's height angle in a window of this shape (like Blender: Auto fits the sensor to the longer side) */
function blCamFovy(ob, aspect) {
  const c = ob.e.cam || {}; if (!(c.ax > 0)) return c.fovy || 0;
  const deg = (r) => r * 180 / Math.PI, fit = c.fit === 'VERTICAL' ? 'v' : c.fit === 'HORIZONTAL' ? 'h' : aspect >= 1 ? 'h' : 'auto-v';
  if (fit === 'v') return deg(c.ay);
  if (fit === 'auto-v') return deg(c.ax);
  return deg(2 * Math.atan(Math.tan(c.ax / 2) / aspect));
}
function blCamOrbit(L, ob, aspect) {
  const T = V3.T, m = ob.e.m, eye = new T.Vector3(m[12], m[13], m[14]);
  const back = new T.Vector3(m[4], m[5], m[6]).normalize();     // Blender's camera looks down its own -Z: that is -Y here (see the add-on's to_three)
  const fwd = back.clone().negate(), c = blSceneCenter(L);
  let d = c.clone().sub(eye).dot(fwd); if (!(d > 0.3)) d = 5;
  const tgt = eye.clone().add(fwd.clone().multiplyScalar(d));
  const c0 = ob.e.cam || {}, wide = aspect || 16 / 9;
  return { th: Math.atan2(back.x, back.z), ph: Math.acos(clamp(back.y, -1, 1)), dist: d, tgt: [tgt.x, tgt.y, tgt.z], fov: blCamFovy(ob, wide), ortho: c0.ortho && c0.os > 0 ? (c0.fit === 'VERTICAL' && wide >= 1 ? c0.os * wide : c0.os) : 0 };
}
function blCamMatrix(orbit) {      // the other way: a camera at the orbit's eye looking at its target (matrix as the add-on expects it)
  const T = V3.T, tgt = new T.Vector3(...orbit.tgt);
  const back = new T.Vector3(Math.sin(orbit.ph) * Math.sin(orbit.th), Math.cos(orbit.ph), Math.sin(orbit.ph) * Math.cos(orbit.th)).normalize();
  const eye = tgt.clone().add(back.clone().multiplyScalar(orbit.dist));
  const right = new T.Vector3(0, 1, 0).cross(back); if (right.length() < 1e-6) right.set(1, 0, 0); right.normalize();
  const up = back.clone().cross(right).normalize();
  return new T.Matrix4().makeBasis(right, back, up.negate()).setPosition(eye).toArray();
}
const blCameras = (L) => (L ? [...L.objs.values()].filter((ob) => ob.e.t === 'CAMERA').map((ob) => ob.e.n).sort() : []);
const blAspect = (v) => (v && v.cv.clientWidth && v.cv.clientHeight ? v.cv.clientWidth / v.cv.clientHeight : 16 / 9);
function blCamsFollow() {
  const views = blWindows((x) => !!x.blCam);
  if (expandedWin && expandedWin.view && doc && doc.objs[expandedWin.id] && doc.objs[expandedWin.id].blCam) views.push({ o: doc.objs[expandedWin.id], v: expandedWin.view });
  for (const { o, v } of views) {
    const L = blLinkOf(o), ob = L && L.objs.get(o.blCam);
    if (ob && !(now() < L.dragUntil && L.dragging.has(o.blCam))) v.setCam(blCamOrbit(L, ob, blAspect(v)));
  }
  for (const { o, v } of blWindows((x) => !!x.blFollow && !x.blCam)) { const L = blLinkOf(o), c = blCamOf(o, L), ob = c && L.objs.get(c); if (ob && !(now() < L.dragUntil && L.dragging.has(c))) v.setCam(blCamOrbit(L, ob, blAspect(v))); }
}
/* a window that follows Blender's view takes it as it is: turned, flat (orthographic) or through the scene's camera */
function blFollowView(L, o, v) {
  const m = L.view; if (!m) return;
  const cam = blCamOf(o, L), ob = cam && L.objs.get(cam);
  if (ob) { v.setCam(blCamOrbit(L, ob, blAspect(v))); return; }
  v.setCam({ ...m, fov: 0, ortho: m.persp === 'ORTHO' ? blOrthoWidth(L, m.dist) : 0 });
}
function blLookThrough(id, cam) {
  const o = doc && doc.objs[id]; if (!o || cur.ro) return;
  if (cam) { o.blCam = cam; delete o.blFollow; } else { delete o.blCam; const v = w3View(id); if (v) v.refit(); }
  changed(o); saveDoc('main'); blCamsFollow(); blRefreshBars();
}
function blCamWindow(id, cam) {
  const o = doc && doc.objs[id]; if (!o || cur.ro) return;
  const rootId = blRoot(o) ? blRoot(o).id : id, root = doc.objs[rootId];
  pushUndo();
  const n = addObj({ t: 'm3d', name: cam, camOf: rootId, blCam: cam, w: o.w, h: o.h, sc: o.sc, x: Math.round(o.x + o.w + 60 * (o.sc || 1)), y: o.y, sh: o.sh, lay: o.lay, src: root.src });
  addObj({ t: 'conn', a: { id: o.id }, b: { id: n.id }, cs: 'curve', ar: 'end', dash: true, label: cam, sh: o.sh, sw: round1(2 * (o.sc || 1)) });
  view.renderAll(); saveDoc('main');
  const s = view.kind === 'a4' ? view.surf(o.sh || 0) : view.surf(0);
  selectOnly(s, [n.id]); blCamsFollow();
  if (view.kind === 'board') view.centerOn(n.x + n.w / 2, n.y + n.h / 2);
  toast('A window looking through Blender’s camera “' + cam + '”. Turn it to move the camera in Blender.');
}
function blFollow(id, on) {
  const o = doc && doc.objs[id], L = blLinkOf(o); if (!o || cur.ro) return;
  if (on) { o.blFollow = true; delete o.blCam; } else delete o.blFollow;
  changed(o); saveDoc('main');
  if (on && L && L.view) { const v = w3View(id); if (v) blFollowView(L, o, v); }
  if (on && L && !L.view) toast('This window follows Blender’s view as soon as Blender shows a 3D View. Turning this window turns Blender’s view too.');
  blRefreshBars();
}
/* Blender's number pad: 1 front, 3 right, 7 top (Ctrl: the other side), 9 the opposite side, 5 flat ↔ perspective,
   0 through the scene's camera. Like Blender's Auto Perspective, 1 / 3 / 7 look flat until the view is turned. */
function blNumView(id, n, ctrl) {
  const o = doc && doc.objs[id], v = w3View(id), L = blLinkOf(o); if (!o || !v || !v.st.tgt) return;
  if (n === 0) { const c = L && L.info && L.info.camera; if (!c) { toast('This Blender scene has no camera.'); return; } blLookThrough(id, o.blCam === c ? null : c); return; }
  if (o.blCam) blLookThrough(id, null);
  const st = v.st, T = (th, ph) => ({ th, ph, dist: st.dist, tgt: [st.tgt.x, st.tgt.y, st.tgt.z] });
  let c;
  if (n === 1) c = T(ctrl ? Math.PI : 0, Math.PI / 2);
  else if (n === 3) c = T(ctrl ? -Math.PI / 2 : Math.PI / 2, Math.PI / 2);
  else if (n === 7) c = T(0, ctrl ? Math.PI - 0.0001 : 0.0001);
  else if (n === 9) c = T(st.th + Math.PI, Math.PI - st.ph);
  else if (n === 5) { st.ortho = st.ortho > 0 ? 0 : blOrthoWidth(L, st.dist); st.autoOrtho = false; v.draw(); blTurned(id, v, true); blRefreshBars(); return; }
  if (!c) return;
  const flat = n === 9 ? st.ortho > 0 : true;
  v.setCam({ ...c, ortho: flat ? blOrthoWidth(L, st.dist) : 0 }); st.autoOrtho = flat && n !== 9 ? true : st.autoOrtho;
  blTurned(id, v, true); blRefreshBars();
}
/* a camera-angle window of a Blender window: a new camera in Blender at this window's angle, and a window looking
   through it (both ways: turn the window and the camera moves; move the camera in Blender and the window follows) */
async function blNewCamWindow(id) {
  const o = doc && doc.objs[id], v = w3View(id), L = blLinkOf(o); if (!o || !v || !v.st.tgt || cur.ro) return;
  if (!blIsOn(L)) { newCameraWindow(id); return; }
  const orbit = { th: v.st.th + Math.PI / 2, ph: v.st.ph, dist: v.st.dist, tgt: [v.st.tgt.x, v.st.tgt.y, v.st.tgt.z] };
  const a = blAspect(v), fovy = blViewFov(L, a) * Math.PI / 180, fovx = 2 * Math.atan(Math.tan(fovy / 2) * a);
  const lens = Math.max(1, 18 / Math.tan((a >= 1 ? fovx : fovy) / 2));       // Blender's camera (36 mm sensor, Auto) showing the same
  let r; try { r = await blAsk(L, { type: 'add', kind: 'camera', m: blCamMatrix(orbit), lens, name: 'Cortex camera' }); } catch (e) { toast(e.message); return; }
  blCamWindow(id, r.name);
}
async function blViewToBlender(id) {
  const v = w3View(id), L = blLinkFor(id); if (!v || !v.st.tgt) return;
  try { const r = await blAsk(L, { type: 'view', th: v.st.th, ph: v.st.ph, dist: v.st.dist, tgt: [v.st.tgt.x, v.st.tgt.y, v.st.tgt.z] }); toast(r.viewport ? 'Blender’s 3D View now looks from here.' : 'Blender has no 3D View open to show it in.'); } catch (e) { toast(e.message); }
}

/* ---- doing things in Blender (L: the Blender it goes to) ---- */
const BL_ADD = [['cube', 'Cube'], ['sphere', 'Sphere'], ['ico', 'Ico sphere'], ['cylinder', 'Cylinder'], ['cone', 'Cone'], ['torus', 'Torus'], ['plane', 'Plane'], ['monkey', 'Monkey']];
async function blAdd(L, kind) {
  try { const r = await blAsk(L, { type: 'add', kind }); toast('Added “' + (r.name || kind) + '” in Blender.'); } catch (e) { toast(e.message); }
}
const blSelNames = (L) => (L ? [...L.sel].filter((n) => L.objs.has(n)) : []);
function blNeedSel(L) { const n = blSelNames(L); if (!n.length) toast('Click an object in the Blender window first (Shift + click for more).'); return n.length ? n : null; }
async function blDo(L, m, okText) { try { const r = await blAsk(L, m); if (okText) toast(typeof okText === 'function' ? okText(r) : okText); return r; } catch (e) { toast(e.message); return null; } }
const blDelete = (L) => { const n = blNeedSel(L); if (n) blDo(L, { type: 'delete', names: n }, n.length === 1 ? '“' + n[0] + '” deleted in Blender (Undo in Blender brings it back).' : n.length + ' objects deleted in Blender.'); };
const blDuplicate = (L) => { const n = blNeedSel(L); if (n) blDo(L, { type: 'duplicate', names: n }, 'Duplicated in Blender.'); };
const blHide = (L) => { const n = blNeedSel(L); if (n) blDo(L, { type: 'hide', names: n, on: true }, 'Hidden in Blender (Show all brings them back).'); };
const blColor = (L, anchor) => { const n = blNeedSel(L); if (!n) return; openPalette(anchor, (c) => { if (c) blDo(L, { type: 'color', names: n, c: c.toLowerCase() }); }, { label: 'Colour for the chosen objects' }); };
async function blRename(L) {
  const n = blNeedSel(L); if (!n) return;
  const inp = h('input', { class: 'field', value: n[0], maxlength: 60, 'aria-label': 'New name' });
  modal({ title: 'Rename “' + n[0] + '” in Blender', body: [inp], actions: [{ label: 'Cancel' }, { label: 'Rename', kind: 'primary', fn: () => { const to = inp.value.trim(); if (to && to !== n[0]) blDo(L, { type: 'rename', name: n[0], to }, (r) => 'Renamed to “' + r.name + '”.'); } }] });
  setTimeout(() => inp.select(), 50);
}
const blUndo = (L, redo) => blDo(L, { type: redo ? 'redo' : 'undo' }, redo ? 'Redone in Blender.' : 'Undone in Blender.');
const blPlay = (L) => blSend(L, { type: 'play', on: !(L && L.frame && L.frame.playing) });
const blFrame = (L, f) => blSend(L, { type: 'frame', frame: f });
/* render with Blender's camera and put the picture on the page (next to the window it came from) */
async function blRender(L, quality, id) {
  if (!cur || cur.ro) return;
  if (!blIsOn(L)) { toast('Connect Blender first: Blender tab → Connect.'); return; }
  toast(quality === 'full' ? 'Blender is rendering (full quality). This can take a while…' : 'Blender is rendering a quick picture…');
  let r; try { r = await blAsk(L, { type: 'render', quality }, quality === 'full' ? 15 * 60000 : 5 * 60000); } catch (e) { toast(e.message); return; }
  const url = 'data:image/png;base64,' + r.png, src = await storeBlobSrc(dataURLtoBlob(url), url);
  const w = Math.min(520, r.w || 480), hh = Math.round(w * (r.h || 270) / (r.w || 480));
  const o = id && doc.objs[id];
  if (o) { pushUndo(); const ob = addObj({ t: 'image', src, alt: 'Render from Blender (' + (r.camera || 'camera') + ')', w, h: hh, x: Math.round(o.x), y: Math.round(o.y + o.h + 24), sh: o.sh, lay: 'front' }); view.renderAll(); saveDoc('main'); const s = view.kind === 'a4' ? view.surf(o.sh || 0) : view.surf(0); selectOnly(s, [ob.id]); }
  else insertObj({ t: 'image', src, alt: 'Render from Blender', w, h: hh });
  toast('Render from Blender’s camera “' + (r.camera || '') + '” added to the page.');
}
/* a Cortex Scribe 3D model (a 3D window, or one from the 3D studio) goes to Blender: every part becomes a mesh object */
async function blSendModel(L, items, name) {
  if (!(await v3Init()) || !items || !items.length) return;
  if (!blIsOn(L)) { toast('Connect Blender first: Blender tab → Connect.'); return; }
  showOnly(items); V3.scene.updateMatrixWorld(true);
  const meshes = []; let i = 0;
  const enc = (f32) => { const u = new Uint8Array(f32.buffer, f32.byteOffset, f32.byteLength); let s = ''; for (let k = 0; k < u.length; k += 0x8000) s += String.fromCharCode.apply(null, u.subarray(k, k + 0x8000)); return btoa(s); };
  for (const it of items) {
    const g = groupFor(it.scene), parts = (it.scene && it.scene.parts) || [];
    g.traverse((me) => {
      if (!me.isMesh || !me.geometry) return;
      const geom = me.geometry.index ? me.geometry.toNonIndexed() : me.geometry;
      const pos = geom.attributes.position.array, p = parts[me.parent ? me.parent.children.indexOf(me) : i] || {};
      meshes.push({ n: String(p.name || (name || 'Part') + ' ' + (++i)).slice(0, 60), p: enc(pos instanceof Float32Array ? pos : new Float32Array(pos)), m: me.matrixWorld.toArray(), mat: { c: '#' + me.material.color.getHexString(), metal: me.material.metalness, rough: me.material.roughness, op: me.userData.op == null ? 1 : me.userData.op } });
      if (geom !== me.geometry) geom.dispose();
    });
  }
  if (!meshes.length) { toast('That 3D model has no parts to send.'); return; }
  const r = await blDo(L, { type: 'import', name: name || '3D model', meshes }, (r) => '“' + (name || '3D model') + '” is in Blender' + (blOnList().length > 1 ? ' (' + blFile(L) + ')' : '') + ' now (' + r.names.length + ' part' + (r.names.length === 1 ? '' : 's') + ', in its own collection).');
  for (const { o, v } of blWindows()) if (blLinkOf(o) === L) v.refit();
  return r;
}
/* which Blender a model goes to: the only one, or the one you choose */
function blToWhich(anchor, fn) {
  const on = blOnList();
  if (!on.length) { toast('Connect Blender first: Blender tab → Connect.'); return; }
  if (on.length === 1 || !anchor) { fn(blCurLink() || on[0]); return; }
  openMenu(anchor, [{ label: 'To which Blender?', header: true }, ...on.map((L) => ({ label: blLabel(L), fn: () => fn(L) }))]);
}
function blSendWin(id, anchor) { const o = doc && doc.objs[id]; if (!o) return; blToWhich(anchor || pointAnchor(innerWidth / 2, innerHeight / 3), (L) => blSendModel(L, itemsForObj(o), o.name)); }
/* Cmd in a Blender window: the AI writes a short Blender script; you see it and say when to run it */
function blSceneText(L) {
  const T = V3.T, lines = [];
  for (const ob of [...L.objs.values()].slice(0, 80)) {
    const m = ob.e.m, loc = [m[12], -m[14], m[13]].map((x) => Math.round(x * 100) / 100);    // Blender's axes (Z up)
    const b = ob.meshes.length ? blBox(ob) : null, s = b && !b.isEmpty() ? b.getSize(new T.Vector3()) : null;
    lines.push('- "' + ob.e.n + '" ' + ob.e.t.toLowerCase() + ' at ' + loc.join(', ') + (s ? ', size ' + [s.x, s.z, s.y].map((x) => Math.round(x * 100) / 100).join(' × ') : '') + (L.sel.has(ob.e.n) ? ' (selected' + (L.act === ob.e.n ? ', active' : '') + ')' : '') + (ob.e.vis ? '' : ' (hidden)'));
  }
  return lines.join('\n');
}
async function blCmd(id, text, row) {
  text = String(text || '').trim(); if (!text) return;
  const L = blLinkFor(id);
  if (!blIsOn(L)) { toast('Connect Blender first: Blender tab → Connect.'); return; }
  if (L.info && L.info.scripts === false) { toast('Scripts from Cortex Scribe are switched off in Blender (sidebar → Cortex Scribe → Allow scripts).'); return; }
  if (!aiReady()) return;
  const o = doc.objs[srcOf(id)];
  const prompt = 'Write a short Python script for Blender ' + ((L.info && L.info.blender) || '') + ' (the bpy module) that does what the student asks.\n' +
    'What to do: ' + text + '\n' + descText(o && o.desc) +
    'The scene "' + ((L.info && L.info.scene) || 'Scene') + '" has these objects (Blender axes, Z is up, metres):\n' + (blSceneText(L) || '(no objects)') + '\n' +
    'Rules: change existing objects through bpy.data.objects["Name"]; "selected" means the objects marked selected above. Use only bpy, bmesh, math, random and mathutils. ' +
    'Don’t open, save, import or delete files, don’t use the network, os, sys or subprocess, and don’t quit Blender. Keep it under 80 lines. Reply with only the code, no explanation.';
  if (row) { row.classList.add('busy'); }
  let code;
  try { const { text: t } = await AI.text(prompt, { task: 'blender.script', modelTier: 'default', cache: false }); code = blCleanCode(t); }
  catch (e) { toast(aiErrorText(e)); return; }
  finally { if (row) row.classList.remove('busy'); }
  if (!code) { toast('The AI didn’t write a script. Try saying it differently.'); return; }
  const pre = h('pre', { class: 'bl-code' }, code);
  modal({ title: 'Run this in Blender?', wide: true, body: [h('p', { class: 'hint' }, 'The AI wrote this Blender script for “' + text.slice(0, 120) + '”. It runs in Blender' + (blOnList().length > 1 ? ' (' + blFile(L) + ')' : '') + '; Undo in Blender takes it back.'), pre], actions: [
    { label: 'Cancel' },
    { label: 'Run in Blender', kind: 'primary', fn: async () => { const r = await blDo(L, { type: 'run', code }, 'Done in Blender.'); if (r && row) { row.hidden = true; const inp = row.querySelector('input'); if (inp) inp.value = ''; } } }] });
}
function blCleanCode(t) {
  let s = String(t || '');
  const m = s.match(/```(?:python|py)?\s*\n([\s\S]*?)```/i); if (m) s = m[1];
  s = s.trim();
  if (!/\bbpy\b/.test(s) || s.length > 20000) return null;
  if (/\b(subprocess|socket|urllib|requests|shutil|os\.(remove|system|unlink|rmdir)|__import__|wm\.quit_blender|save_as_mainfile|save_mainfile)\b/.test(s)) return null;
  return s;
}

/* ---- the window's Blender bar (which Blender, tools, add, colour, cameras, follow, animation) ---- */
function blDecorate(el) {
  const w = el._w3, stop = (b) => { for (const ev of ['pointerdown', 'dblclick', 'wheel']) b.addEventListener(ev, (e) => e.stopPropagation()); return b; };
  const id = () => el.dataset.id, L = () => blLinkFor(id());
  const tb = (icon, title, fn, cls) => h('button', { class: 'bl-b' + (cls ? ' ' + cls : ''), title, 'aria-label': title, onclick: (e) => fn(e) }, svg(icon));
  const status = h('span', { class: 'bl-st' });
  const which = h('button', { class: 'btn small bl-which', title: 'Which Blender this window shows', onclick: (e) => openMenu(e.currentTarget, blWhichItems(id())) }, svg('cube'), h('span', null, 'Which Blender'));
  const tools = h('div', { class: 'bl-seg', role: 'group', 'aria-label': 'Tool' }, [['view', 'hand', 'Look around: drag to turn the view, click to choose an object (Shift + click for more)'], ['move', 'move', 'Move (G): drag the chosen objects'], ['turn', 'rotate', 'Turn (R): drag left or right to turn the chosen objects'], ['size', 'fit', 'Size (S): drag up to make the chosen objects bigger, down for smaller']]
    .map(([k, ic, t]) => { const b = tb(ic, t, () => blSetTool(id(), k)); b.dataset.tool = k; return b; }));
  const add = tb('plus', 'Add an object in Blender', (e) => openMenu(e.currentTarget, BL_ADD.map(([k, l]) => ({ label: l, fn: () => blAdd(L(), k) }))));
  const col = tb('palette', 'Colour of the chosen objects', (e) => blColor(L(), e.currentTarget));
  const del = tb('trash', 'Delete the chosen objects in Blender', () => blDelete(L()));
  const cams = tb('video', 'Blender’s cameras: look through one, or a window for each', (e) => openMenu(e.currentTarget, blCamItems(id())));
  const fol = tb('eye', 'Follow Blender’s view (both ways)', () => { const o = doc.objs[id()]; if (o) blFollow(id(), !o.blFollow); });
  const pans = tb('sliders', 'Blender’s panels: Object, Modifiers, Material, Render… (N)', () => blPanToggle(id()));
  const editB = h('button', { class: 'bl-txt', title: 'Edit Mode: change the points, edges and faces of the chosen mesh (Tab)', onclick: () => blEditMode(id(), 'EDIT') }, 'Edit');
  const menusB = h('button', { class: 'bl-txt', title: 'Blender’s menus: Select, Add, Object / Mesh…', onclick: (e) => blMenus(id(), e.currentTarget) }, 'Menus');
  const tt = (label, title, fn) => h('button', { class: 'bl-txt', title, onclick: fn }, label);
  const selm = h('div', { class: 'bl-seg', role: 'group', 'aria-label': 'Choose' }, [['vert', 'Vertex', 'Points (1)'], ['edge', 'Edge', 'Edges (2)'], ['face', 'Face', 'Faces (3)']]
    .map(([k, l, t]) => { const b = tt(l, t, () => blSelMode(L(), k)); b.dataset.sm = k; return b; }));
  const etools = h('div', { class: 'bl-seg', role: 'group', 'aria-label': 'Tool' }, [['view', 'hand', 'Click to choose (Shift adds); drag to turn the view'], ['box', 'frame', 'Box (B): drag a box to choose'], ['move', 'move', 'Move (G)'], ['turn', 'rotate', 'Turn (R)'], ['size', 'fit', 'Size (S)']]
    .map(([k, ic, t]) => { const b = tb(ic, t, () => blSetTool(id(), k)); b.dataset.tool = k; return b; }));
  const erow = h('div', { class: 'bl-row bl-edit', hidden: true }, tt('Object', 'Back to Object Mode (Tab)', () => blEditMode(id(), 'OBJECT')), selm, etools,
    tt('Extrude', 'Extrude (E), then drag to pull it out', () => blExtrude(id())), tt('Inset', 'Inset faces (I): drag sideways', () => { blSetTool(id(), 'inset'); toast('Drag sideways in the window: the inset follows.'); }),
    tt('Bevel', 'Bevel (Ctrl + B): drag sideways', () => { blSetTool(id(), 'bevel'); toast('Drag sideways in the window: the bevel follows.'); }), tt('Loop cut', 'Loop cut (Ctrl + R): click an edge', () => { blSetTool(id(), 'loopcut'); toast('Click an edge: Blender cuts a loop across it.'); }),
    tt('Mesh ▾', 'All mesh tools', (e) => openMenu(e.currentTarget, blMeshItems(id()))), menusB.cloneNode(true));
  erow.lastChild.addEventListener('click', (e) => blMenus(id(), e.currentTarget));
  const play = tb('play', 'Play the animation', () => blPlay(L()));
  const slider = h('input', { type: 'range', class: 'bl-frame', min: 1, max: 250, value: 1, 'aria-label': 'Animation frame' });
  slider.addEventListener('input', () => blFrame(L(), +slider.value));
  const fr = h('span', { class: 'bl-fr' });
  const connect = h('button', { class: 'btn small primary bl-conn', onclick: () => { prefs.set('blenderUsed', true); if (blState() === 'code' || !prefs.get('blenderCode', '')) { rtab = 'blender'; prefs.set('rtab', 'blender'); buildRibbonTabs(); renderRibbon(); setTimeout(() => { const i = $('#blCode'); if (i) i.focus(); }, 50); } else blConnect(true); } }, 'Connect');
  const upd = h('button', { class: 'btn small primary bl-conn', title: 'This Blender has an older Cortex Scribe add-on: update it', onclick: () => blUpdateAddon(L()) }, 'Update add-on');
  const top = h('div', { class: 'bl-row' }, h('span', { class: 'bl-dot' }), status, which, connect, upd);
  const edit = h('div', { class: 'bl-row bl-tools' }, tools, add, col, del, cams, fol, pans, editB, menusB);
  const anim = h('div', { class: 'bl-row bl-anim' }, play, slider, fr);
  const bar = stop(h('div', { class: 'bl-bar', hidden: true }, top, edit, erow, anim));
  w.body.append(bar);
  w.bl = { bar, status, which, connect, upd, tools, edit, anim, play, slider, fr, fol, cams, col, del, add, pans, editB, menusB, erow, selm, etools };
  blPanMount(el);
  // G / R / S / Esc while the pointer is over a Blender window (like Blender)
  el.addEventListener('pointerenter', () => { BL.hover = id(); });
  el.addEventListener('pointerleave', () => { if (BL.hover === id()) BL.hover = null; });
}
/* Blender's keys while the pointer is over a Blender window: G / R / S / Esc (tools), N (panels), X or Delete
   (delete), Shift + D (duplicate), H (hide), Alt + H (show all), A (choose all), Alt + A (choose nothing), the number
   pad's 1 / 3 / 7 (front, right, top; with Ctrl the other side), 5 (back to the window's own view) and 0 (the scene's camera) */
document.addEventListener('keydown', (e) => {
  if (!BL.hover || e.metaKey) return;
  const t = e.target; if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
  const id = BL.hover, o = doc && doc.objs[id]; if (!blRoot(o) || (cur && cur.ro)) return;
  if (blEditKey(id, e)) { e.preventDefault(); e.stopPropagation(); return; }      // Tab and Edit Mode's keys (57_bledit.js)
  if (e.ctrlKey && !/^Numpad/.test(e.code)) return;
  const L = blLinkOf(o), key = e.key.toLowerCase(), go = (fn) => { e.preventDefault(); e.stopPropagation(); fn(); };
  if (!e.altKey && !e.shiftKey) { const k = { g: 'move', r: 'turn', s: 'size', escape: 'view' }[key]; if (k) return go(() => blSetTool(id, k)); }
  if (key === 'n' && !e.altKey && !e.shiftKey) return go(() => blPanToggle(id));
  if (!blIsOn(L)) return;
  if ((key === 'x' || key === 'delete') && !e.altKey && !e.shiftKey) return go(() => blDelete(L));
  if (key === 'd' && e.shiftKey && !e.altKey) return go(() => blDuplicate(L));
  if (key === 'h' && !e.shiftKey) return go(() => (e.altKey ? blDo(L, { type: 'showall' }, 'Everything is shown again.') : blHide(L)));
  if (key === 'a' && !e.shiftKey) return go(() => blSelectAll(L, !e.altKey));
  const np = /^Numpad([013579])$/.exec(e.code);
  if (np) return go(() => blNumView(id, +np[1], e.ctrlKey));
}, true);
function blWindowReady(el, id) { const o = doc && doc.objs[id]; if (blRoot(o)) { blConnect(); blCamsFollow(); const L = blLinkOf(o); if (o.blFollow && L && L.view) blFollowView(L, o, el._w3.view); } }
/* the 3D view's settings for a Blender window (also for its expanded view): Blender's picture, clicking, the tools */
function blViewOpts(idf, x) {
  return {
    key: () => blViewKey(idf()),
    toolDown: (e, v) => blToolDown(idf(), e, v),
    onClick: (e, v) => blClick(idf(), e, v),
    onTurned: (v) => blTurned(idf(), v),
    onSpin: (v) => blTurned(idf(), v, true),      // spinning: a camera it looks through circles in Blender, a followed view turns in Blender
    fov: (v, W, H) => blFovFor(idf(), W, H),
    portal: (v, W, H, peek) => blPortal(blWinKey(idf(), x), idf(), v, W, H, peek),
    onDestroy: () => setTimeout(blPanSync, 0),
  };
}
function blUpdateWindow(el, o, showLive, live) {
  const w = el._w3; if (!w || !w.bl) return;
  const r = blRoot(o);
  w.bl.bar.hidden = !r;
  if (!r) return;
  w.disB.hidden = true; w.linkB.hidden = true;
  w.cmdB.title = 'Command: the AI writes a Blender script (you see it before it runs)';
  const inp = w.cmdRow.querySelector('input'); if (inp) inp.placeholder = 'Tell the AI what to change in Blender, e.g. make the cube twice as tall';
  if (!r.bl.src && cur && !cur.ro) { const L = blLinkOf(o); if (L) blBind(o, L, true); }
  blBar(el, o);
}
function blBar(el, o) {
  const b = el._w3 && el._w3.bl; if (!b || !o) return;
  const L = blLinkOf(o), on = blIsOn(L), ro = !!(cur && cur.ro), st = blState(), many = blOnList().length;
  const r = blRoot(o), src = r && r.bl.src;
  const n = on ? [...L.objs.values()].filter((x) => x.meshes.length).length : 0;
  const win = blWinKey(el.dataset.id), late = on && blPortalLate(L, win);
  const look = !on ? '' : !blPortalFits(o) ? '' : !L.info.portal ? (L.info.portal === false ? ' · a copy (Blender has no window)' : ' · a copy (update the add-on in Blender for Blender’s own picture)') : late ? ' · a copy (Blender’s window is minimised or busy)' : '';
  b.bar.classList.toggle('on', on);
  b.status.textContent = on ? 'Blender · ' + blLabel(L) + (o.blCam ? ' · camera “' + o.blCam + '”' : o.blFollow ? ' · following Blender’s view' : '') + ' · ' + n + ' object' + (n === 1 ? '' : 's') + (L.sel.size ? ' · ' + L.sel.size + ' chosen' : '') + look
    : !BlenderBridge.available ? 'Blender works in the desktop app and the browser version'
    : many && src ? '“' + src.file + '” isn’t open in Blender' + (src.file === 'Untitled' ? ' (port ' + src.port + ')' : '')
    : st === 'connecting' ? 'Connecting to Blender…' : st === 'code' ? 'Type Blender’s code in the Blender tab' : 'Blender isn’t connected';
  b.which.hidden = ro || !(many > 1 || (many && !on));
  b.connect.hidden = on || many > 0 || !BlenderBridge.available || st === 'connecting';
  b.upd.hidden = !on || ro || !blAddonOld(L);
  const em = on && blIsEdit(L) && blCanEdit(L);
  b.edit.hidden = !on || ro || em;
  b.erow.hidden = !em || ro;
  b.editB.hidden = !blCanEdit(L) || !(L.act && L.objs.get(L.act) && L.objs.get(L.act).e.t === 'MESH');
  b.menusB.hidden = !blCanEdit(L);
  const t = blTool(el.dataset.id);
  for (const x of b.tools.children) x.setAttribute('aria-pressed', String(x.dataset.tool === t));
  for (const x of b.etools.children) x.setAttribute('aria-pressed', String(x.dataset.tool === t));
  const sm = (L && L.selmode) || [true, false, false];
  for (const x of b.selm.children) x.setAttribute('aria-pressed', String(sm[{ vert: 0, edge: 1, face: 2 }[x.dataset.sm]]));
  if (em) b.status.textContent = 'Blender · Edit Mode · ' + blLabel(L) + (L.act ? ' · “' + L.act + '”' : '') + (BLE.count != null ? ' · ' + BLE.count + ' chosen' : '');
  b.fol.setAttribute('aria-pressed', String(!!o.blFollow));
  b.pans.setAttribute('aria-pressed', String(blPanOn(o)));
  b.cams.hidden = !blCameras(L).length;
  const f = on && L.frame, anim = !!f && f.fend > f.fstart && f.anim !== false;      // anim: the scene has animation (older add-ons don't say)
  b.anim.hidden = !anim;
  if (anim) { b.slider.min = f.fstart; b.slider.max = f.fend; if (document.activeElement !== b.slider) b.slider.value = f.frame; b.fr.textContent = f.frame + ' / ' + f.fend; b.play.replaceChildren(svg(f.playing ? 'pause' : 'play')); b.play.title = f.playing ? 'Pause the animation' : 'Play the animation'; }
  for (const k of ['move', 'turn', 'size', 'box', 'normal', 'inset', 'bevel', 'loopcut']) el.classList.toggle('bl-tool-' + k, t === k);
}
function blRefreshBars() { for (const { o, el } of blWindows()) blBar(el, o); }
function blCamItems(id) {
  const o = doc && doc.objs[id], cams = blCameras(blLinkOf(o));
  if (!cams.length) return [{ label: 'This Blender scene has no cameras yet', header: true }, { label: 'A new camera in Blender at this angle (and its window)', icon: 'plus', fn: () => blNewCamWindow(id) }];
  return [{ label: 'Look through', header: true },
    ...cams.map((c) => ({ label: c, checked: !!(o && o.blCam === c), fn: () => blLookThrough(id, o && o.blCam === c ? null : c) })),
    { label: 'My own view (not a camera)', checked: !(o && o.blCam), fn: () => blLookThrough(id, null) },
    { sep: true }, { label: 'A window for a camera', header: true },
    ...cams.map((c) => ({ label: 'New window: ' + c, icon: 'cube', fn: () => blCamWindow(id, c) })),
    { label: 'A window for every camera', icon: 'grid', fn: () => { for (const c of cams) blCamWindow(id, c); } },
    { label: 'A new camera in Blender at this angle (and its window)', icon: 'plus', fn: () => blNewCamWindow(id) }];
}

/* ---- the right-click menu of a Blender window (before the 3D window's own items): the things you do. The on/off
   choices (which Blender, look through, follow, panels, shading, arranging, spin, X-ray…) are in ⚙ Settings ---- */
function blMenuItems(o) {
  const id = o.id, L = blLinkOf(o), on = blIsOn(L), items = [{ label: 'Blender window: ' + (o.name || 'Blender'), header: true }];
  if (cur.ro) return items;
  items.push({ label: 'Settings… (Blender, view, spin, what it shows)', icon: 'cog', fn: () => winSettingsFor(id, findObjEl(id) || pointAnchor(innerWidth / 2, innerHeight / 3)) });
  if (!on) return [...items, { label: BlenderBridge.available ? 'Connect to Blender' : 'Blender works in the desktop app and the browser version', icon: 'link', fn: () => { if (BlenderBridge.available) { prefs.set('blenderUsed', true); blConnect(true); } } }, { label: 'How to set it up', icon: 'info', fn: blHelp }, { sep: true }];
  if (blIsEdit(L) && blCanEdit(L)) return [...items, ...blMeshItems(id).slice(1), { label: 'Blender’s menus…', icon: 'menu', fn: () => blMenus(id, findObjEl(id) || pointAnchor(innerWidth / 2, innerHeight / 3)) }, { sep: true }];
  const n = blSelNames(L), nsel = n.length;
  items.push(
    { label: blPanOn(o) ? 'Hide Blender’s panels (N)' : 'Blender’s panels: Object, Modifiers, Material… (N)', icon: 'sliders', fn: () => blPanToggle(id) },
    ...(blCanEdit(L) && L.act && L.objs.get(L.act) && L.objs.get(L.act).e.t === 'MESH' ? [{ label: 'Edit Mode: points, edges, faces (Tab)', icon: 'edit', fn: () => blEditMode(id, 'EDIT') }] : []),
    ...(blCanEdit(L) ? [{ label: 'Blender’s menus: Select, Add, Object…', icon: 'menu', fn: () => blMenus(id, findObjEl(id) || pointAnchor(innerWidth / 2, innerHeight / 3)) }] : []),
    { label: 'Tool', icon: 'pointer', sub: () => [['view', 'Look around (Esc)'], ['move', 'Move (G)'], ['turn', 'Turn (R)'], ['size', 'Size (S)']].map(([k, l]) => ({ label: l, checked: blTool(id) === k, fn: () => blSetTool(id, k) })) },
    { label: 'Add an object', icon: 'plus', sub: () => BL_ADD.map(([k, l]) => ({ label: l, fn: () => blAdd(L, k) })) },
    { label: nsel ? 'Chosen: ' + (nsel === 1 ? '“' + n[0] + '”' : nsel + ' objects') : 'Chosen objects (click one first)', icon: 'pointer', sub: () => [
      { label: 'Colour…', icon: 'palette', fn: () => blColor(L, pointAnchor(innerWidth / 2, innerHeight / 3)) },
      { label: 'Duplicate (Shift + D)', icon: 'dup', fn: () => blDuplicate(L) },
      { label: 'Rename…', icon: 'edit', fn: () => blRename(L) },
      { label: 'Hide (H)', icon: 'eye', fn: () => blHide(L) },
      { label: 'Delete in Blender (X)', icon: 'trash', danger: true, fn: () => blDelete(L) },
      { sep: true },
      { label: 'Choose all (A)', icon: 'check', fn: () => blSelectAll(L, true) },
      { label: 'Choose nothing (Alt + A)', icon: 'close', fn: () => blSelectAll(L, false) },
      { label: 'Show all hidden objects (Alt + H)', icon: 'eye', fn: () => blDo(L, { type: 'showall' }, 'Everything is shown again.') }] },
    { label: 'View from', icon: 'eye', sub: () => [
      { label: 'Front (number pad 1)', fn: () => blNumView(id, 1) }, { label: 'Right (3)', fn: () => blNumView(id, 3) }, { label: 'Top (7)', fn: () => blNumView(id, 7) },
      { label: 'Back (Ctrl + 1)', fn: () => blNumView(id, 1, true) }, { label: 'Left (Ctrl + 3)', fn: () => blNumView(id, 3, true) }, { label: 'Bottom (Ctrl + 7)', fn: () => blNumView(id, 7, true) },
      { sep: true },
      { label: 'Flat ⇄ perspective (5)', checked: !!(w3View(id) && w3View(id).st.ortho > 0), fn: () => blNumView(id, 5) },
      { label: 'Through the scene’s camera (0)', checked: !!(L.info && o.blCam && o.blCam === L.info.camera), fn: () => blNumView(id, 0) },
      { sep: true },
      { label: 'Show this view in Blender', icon: 'eye', fn: () => blViewToBlender(id) }] },
    { label: 'Blender’s cameras', icon: 'video', sub: () => blCamItems(id) },
    { label: 'Render a picture onto the page', icon: 'image', sub: () => [{ label: 'Quick (half size)', fn: () => blRender(L, 'quick', id) }, { label: 'Full quality', fn: () => blRender(L, 'full', id) }] });
  if (L.frame && L.frame.fend > L.frame.fstart && L.frame.anim !== false) items.push({ label: 'Animation', icon: 'play', sub: () => [{ label: L.frame.playing ? 'Pause' : 'Play', fn: () => blPlay(L) }, { label: 'First frame', fn: () => blFrame(L, L.frame.fstart) }, { label: 'Last frame', fn: () => blFrame(L, L.frame.fend) }] });
  items.push({ label: 'Undo in Blender', icon: 'undo', fn: () => blUndo(L, false) }, { label: 'Redo in Blender', icon: 'redo', fn: () => blUndo(L, true) },
    { label: 'Ask the AI to change the scene (a Blender script)…', icon: 'cmd', fn: () => { const el = findObjEl(id); if (el && el._w3) { el._w3.cmdRow.hidden = false; el._w3.cmdRow.querySelector('input').focus(); } } },
    { sep: true });
  return items;
}
/* windows for Blender's objects (arranging them and X-ray are in ⚙ Settings) */
function blPiecesItems(o) {
  const r = blRoot(o) || o, L = blLinkOf(o), objs = L ? [...L.objs.values()].filter((x) => x.meshes.length && x.e.vis).map((x) => x.e.n) : [];
  return [
    { label: 'A 3D window for every object' + (objs.length ? ' (' + objs.length + ')' : ''), icon: 'cube', fn: () => blObjWindows(r.id, objs) },
    { label: 'A 3D window for the chosen objects', icon: 'blocks', fn: () => { const n = blNeedSel(L); if (n) blObjWindows(r.id, [n]); } },
  ];
}
/* Blender's shading (its own 3D View's: the windows show what it shows) */
function blShading(L, mode) {
  if (!blIsOn(L)) return;
  blSend(L, { type: 'shading', mode });
  if (L.view) L.view.shading = mode; if (L.info) L.info.shading = mode;
}
/* windows that show only some objects (live, from the same Blender): one per object, or one for a list of names */
function blObjWindows(id, groups) {
  const o = doc && doc.objs[id]; if (!o || cur.ro || !groups.length) return;
  pushUndo();
  const made = [];
  groups.slice(0, 24).forEach((g, i) => {
    const names = Array.isArray(g) ? g : [g];
    const n = addObj({ t: 'm3d', name: names.length === 1 ? names[0] : names.length + ' objects', bl: { only: names, ...(o.bl && o.bl.src ? { src: { ...o.bl.src } } : {}) }, w: Math.round(o.w * 0.6), h: Math.round(o.h * 0.6), sc: o.sc, x: Math.round(o.x + o.w + 40 + (i % 3) * (o.w * 0.6 + 24)), y: Math.round(o.y + Math.floor(i / 3) * (o.h * 0.6 + 24)), sh: o.sh, lay: o.lay });
    made.push(n.id);
  });
  view.renderAll(); saveDoc('main');
  const s = view.kind === 'a4' ? view.surf(o.sh || 0) : view.surf(0); selectOnly(s, made);
  if (view.kind === 'board') { const f = doc.objs[made[0]]; view.centerOn(f.x + f.w / 2, f.y + f.h / 2); }
  toast(made.length === 1 ? 'A window showing only that, live from Blender.' : made.length + ' windows, each showing one object live from Blender.');
}

/* ---- snapshots: each Blender window keeps a small picture for when Blender isn't open (Blender's own picture when
   it has one). Taken a few seconds after the scene changed, at most once a minute per window (pictures are kept with
   the page and in its history; in the browser version all of that shares a few megabytes) ---- */
let blSnapT = 0;
const blSnapAt = new Map();
function blSnapshotSoon() {
  clearTimeout(blSnapT);
  blSnapT = setTimeout(async () => {
    if (!cur || cur.ro || !blOnList().length) return;
    for (const o of objList((x) => x.t === 'm3d' && !!x.bl)) {
      const L = blLinkOf(o); if (!blIsOn(L)) continue;
      if (now() - (blSnapAt.get(o.id) || 0) < 60000) { blSnapshotSoon(); continue; }
      blSnapAt.set(o.id, now());
      let url = null;
      const p = L.pics.get(blWinKey(o.id));
      if (p && p.bmp && blPortalFits(o)) {
        const W = 320, H = Math.max(60, Math.round(320 * p.h / p.w)), c = document.createElement('canvas'); c.width = W; c.height = H;
        c.getContext('2d').drawImage(p.bmp, 0, 0, W, H); url = c.toDataURL('image/jpeg', 0.84);
      } else {
        const items = itemsForObj(o); if (!items || !items.length || !(await v3Init())) continue;
        url = snapshotItems(items, 320, 240);
      }
      if (!url) continue;
      const src = await storeBlobSrc(dataURLtoBlob(url), url);
      const o2 = doc && doc.objs[o.id]; if (!o2 || o2.del) continue;
      o2.src = src; saveDoc('main');
    }
  }, 5000);
}

/* ---- adding a Blender window (with several Blenders: for the one you choose) ---- */
async function insertBlenderWin(L) {
  if (!cur || cur.ro) return;
  if (!(await v3Init())) { toast('3D can’t start in this browser.'); return; }
  prefs.set('blenderUsed', true);
  L = L || blCurLink();
  const o = insertObj({ t: 'm3d', name: 'Blender', bl: L ? { src: { port: L.port, file: blFile(L) } } : {}, w: 520, h: 360 });
  if (!o) return;
  if (!BlenderBridge.available) toast('Blender windows connect to Blender ' + 'in the desktop app and the browser version on your computer. Here it shows the last picture.');
  else if (blIsOn(L)) toast('Blender window added: it shows Blender' + (blOnList().length > 1 ? ' (' + blFile(L) + ')' : '') + ' live. Click an object to choose it; the bar at the top has the tools.');
  else { blConnect(true); toast('Blender window added. Open Blender with the Cortex Scribe add-on (Blender tab → How to set it up).'); }
  return o;
}
function blInsertMenu(anchor) {
  const on = blOnList();
  if (on.length < 2) return insertBlenderWin(on[0]);
  openMenu(anchor, [{ label: 'A window for which Blender?', header: true }, ...on.map((L) => ({ label: blLabel(L) + ' · Blender ' + ((L.info && L.info.blender) || ''), icon: 'cube', fn: () => insertBlenderWin(L) }))]);
}

/* ---- the Blender tab in the ribbon (the buttons act on the chosen Blender window's Blender, else the first) ---- */
function blRibbon(add, ro) {
  const st = blState(), on = st === 'on', L = blCurLink(), all = blOnList();
  const dot = h('span', { class: 'bl-dot' + (on ? ' on' : '') });
  const label = !BlenderBridge.available ? 'Blender links work in the desktop app and the browser version on your computer.'
    : on ? (all.length > 1 ? all.length + ' Blenders: ' + all.map(blLabel).join(', ') : 'Blender ' + ((L.info && L.info.blender) || '') + ' · ' + blFile(L))
    : st === 'connecting' ? 'Connecting…' : st === 'code' ? 'Type the code Blender shows' : st === 'no3d' ? '3D can’t start in this browser.' : 'Not connected';
  add(h('span', { class: 'rlabel bl-rstatus' }, dot, label));
  if (BlenderBridge.available && st === 'code' && !on) {
    const inp = h('input', { class: 'bl-codein', id: 'blCode', inputmode: 'numeric', maxlength: 6, placeholder: '123456', 'aria-label': 'Code from Blender (sidebar → Cortex Scribe)', onkeydown: (e) => { e.stopPropagation(); if (e.key === 'Enter') blCodeGo(); } });
    add(inp, rb('link', 'Connect with this code', blCodeGo, { text: 'Connect' }));
    if (BL.err) add(h('span', { class: 'rlabel bl-err' }, BL.err));
  } else if (BlenderBridge.available && !on) {
    add(rb('link', 'Connect to Blender on this computer', () => { prefs.set('blenderUsed', true); blConnect(true); }, { text: 'Connect' }));
    if (BL.err) add(h('span', { class: 'rlabel bl-err' }, BL.err));
  } else if (on) {
    add(rb('unlink', 'Disconnect from Blender', blDisconnect, { text: 'Disconnect' }));
    const old = all.find((x) => blAddonOld(x));
    if (old) add(rb('refresh', 'A Blender here has an older Cortex Scribe add-on: update it', () => blUpdateAddon(old), { text: 'Update add-on' }));
    if (blList().some((x) => x.state === 'code')) add(h('span', { class: 'rlabel bl-err' }, 'Another Blender asks for its code: '), h('input', { class: 'bl-codein', id: 'blCode', inputmode: 'numeric', maxlength: 6, placeholder: '123456', 'aria-label': 'Code from the other Blender', onkeydown: (e) => { e.stopPropagation(); if (e.key === 'Enter') blCodeGo(); } }), rb('link', 'Connect with this code', blCodeGo, { text: 'Connect' }));
  }
  add(rsep());
  if (!ro) add(rb('cube', 'A Blender window: Blender’s scene live on the page, to look at and change', (e) => blInsertMenu(e.currentTarget), { big: true, text: 'Blender window' }));
  if (on && !ro) {
    add(rb('plus', 'Add an object in Blender', (e) => openMenu(e.currentTarget, BL_ADD.map(([k, l]) => ({ label: l, fn: () => blAdd(blCurLink(), k) }))), { big: true, text: 'Add' }),
      rb('upload', 'Send a 3D model from Cortex Scribe to Blender', (e) => openMenu(e.currentTarget, blSendItems(e.currentTarget)), { big: true, text: 'Send model' }),
      rb('video', 'Windows for Blender’s cameras', (e) => { const w = blFirstWin(); if (!w) { toast('Add a Blender window first.'); return; } openMenu(e.currentTarget, blCamItems(w.id)); }, { big: true, text: 'Cameras' }),
      rb('image', 'Render a picture with Blender’s camera and put it on the page', (e) => openMenu(e.currentTarget, [{ label: 'Quick (half size)', fn: () => blRender(blCurLink(), 'quick', (blFirstWin() || {}).id) }, { label: 'Full quality', fn: () => blRender(blCurLink(), 'full', (blFirstWin() || {}).id) }]), { big: true, text: 'Render' }), rsep(),
      rb('undo', 'Undo in Blender', () => blUndo(blCurLink(), false), { text: 'Undo' }), rb('redo', 'Redo in Blender', () => blUndo(blCurLink(), true), { text: 'Redo' }));
    const f = L && L.frame;
    if (f && f.fend > f.fstart && f.anim !== false) add(rsep(), rb(f.playing ? 'pause' : 'play', f.playing ? 'Pause the animation' : 'Play the animation', () => blPlay(blCurLink()), { text: f.playing ? 'Pause' : 'Play' }), h('span', { class: 'rlabel', id: 'blRFrame' }, 'Frame ' + f.frame + ' / ' + f.fend));
  }
  add(rsep(), rb('download', 'Download the Cortex Scribe add-on for Blender (install it once in Blender)', blDownloadAddon, { text: 'Get the add-on' }), rb('info', 'How to set up the Blender link', blHelp, { text: 'How to' }));
}
function blRibbonFrame() { const L = blCurLink(), x = $('#blRFrame'); if (x && L && L.frame) x.textContent = 'Frame ' + L.frame.frame + ' / ' + L.frame.fend; else if (rtab === 'blender') renderRibbon(); }
function blCodeGo() {
  const i = $('#blCode'); const v = i ? i.value.replace(/\D/g, '') : '';
  if (v.length !== 6) { BL.err = 'The code has 6 digits.'; blRefresh(); return; }
  prefs.set('blenderCode', v); prefs.set('blenderUsed', true); BL.err = ''; BL.needCode = false;
  for (const L of blList()) if (L.state === 'code') BL.links.delete(L.port);      // try the Blenders that refused again
  blConnect(true);
}
const blFirstWin = () => { const sel0 = selObjs().find((o) => o.t === 'm3d' && blRoot(o)); return sel0 || objList((o) => o.t === 'm3d' && !!o.bl)[0] || null; };
function blSendItems(anchor) {
  const wins = objList((o) => o.t === 'm3d' && !blRoot(o) && !o.camOf);
  const models = lib3d.items || [];
  const out = [];
  if (wins.length) out.push({ label: '3D windows on this page', header: true }, ...wins.slice(0, 12).map((o) => ({ label: o.name || '3D model', icon: 'cube', fn: () => blSendWin(o.id, anchor) })));
  if (models.length) out.push({ label: '3D models in this notebook', header: true }, ...models.slice(0, 16).map((m) => ({ label: m.name, icon: 'cube', fn: () => blToWhich(anchor, (L) => blSendModel(L, itemsForModel(m), m.name)) })));
  return out.length ? out : [{ label: 'No 3D models yet: make one with the pad’s 3D button or the 3D studio', header: true }];
}
/* something about the links changed: the ribbon, the bars and the windows (only when it shows) */
function blSelectAll(L, on) {
  const names = on ? [...L.objs.values()].filter((ob) => ob.e.vis).map((ob) => ob.e.n) : [];
  L.sel = new Set(names); L.act = names.includes(L.act) ? L.act : names[0] || null;
  blSend(L, { type: 'select', names, mode: 'set' }); blHighlight(L); blRedraw(L); blRefreshBars();
}
function blRefresh() {
  const sig = blState() + '|' + BL.err + '|' + blList().map((L) => L.port + L.state + blFile(L) + (L.info && L.info.portal)).join(',');
  if (sig !== BL.sig) { BL.sig = sig; if (rtab === 'blender' && cur && !secOpen) renderRibbon(); }
  blRefreshBars();
  for (const { el, o } of blWindows()) update3DWindow(el, doc.objs[o.id]);
  blPanSync(); blPanRefresh();
}

/* ---- the add-on, downloadable from the app (the build puts blender-addon/ in here), as a zip Blender installs ---- */
const BLENDER_ADDON = { py: '@@BLENDER_ADDON_PY@@', toml: '@@BLENDER_ADDON_TOML@@' };
function zipStore(files) {      // a zip without compression (what Blender's “Install from Disk” needs)
  const crcT = new Uint32Array(256); for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; crcT[n] = c >>> 0; }
  const crc = (u) => { let c = 0xffffffff; for (let i = 0; i < u.length; i++) c = crcT[(c ^ u[i]) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  const enc = new TextEncoder(), parts = [], central = []; let off = 0;
  const le = (n, b) => { const a = []; for (let i = 0; i < b; i++) a.push((n >>> (8 * i)) & 255); return a; };
  for (const [name, text] of files) {
    const data = enc.encode(text), nm = enc.encode(name), c = crc(data);
    const head = [0x50, 0x4b, 3, 4, ...le(20, 2), ...le(0x800, 2), 0, 0, 0, 0, 0x21, 0, ...le(c, 4), ...le(data.length, 4), ...le(data.length, 4), ...le(nm.length, 2), 0, 0];
    parts.push(new Uint8Array(head), nm, data);
    central.push(new Uint8Array([0x50, 0x4b, 1, 2, ...le(20, 2), ...le(20, 2), ...le(0x800, 2), 0, 0, 0, 0, 0x21, 0, ...le(c, 4), ...le(data.length, 4), ...le(data.length, 4), ...le(nm.length, 2), 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, ...le(off, 4)]), nm);
    off += head.length + nm.length + data.length;
  }
  const csize = central.reduce((a, x) => a + x.length, 0);
  const end = new Uint8Array([0x50, 0x4b, 5, 6, 0, 0, 0, 0, ...le(files.length, 2), ...le(files.length, 2), ...le(csize, 4), ...le(off, 4), 0, 0]);
  return new Blob([...parts, ...central, end], { type: 'application/zip' });
}
async function blDownloadAddon() {
  if (BLENDER_ADDON.py.startsWith('@@')) { toast('This build has no add-on inside. It is in the Cortex Scribe folder: blender-addon/.'); return; }
  const blob = zipStore([['cortex_scribe_link/__init__.py', BLENDER_ADDON.py], ['cortex_scribe_link/blender_manifest.toml', BLENDER_ADDON.toml]]);
  try { await Downloads.save('cortex_scribe_link.zip', blob); toast('Saved cortex_scribe_link.zip. In Blender: Edit → Preferences → Add-ons → Install from Disk… → choose it.'); }
  catch (e) { toast('Couldn’t save the add-on: ' + ((e && e.message) || e)); }
}
function blHelp() {
  modal({ title: 'Blender link: how to set it up', wide: true, body: [
    h('p', null, 'A Blender window is a window into Blender on your computer: Blender draws the picture itself, live, and you can change the scene from the page: choose, move, turn and resize objects, add and colour them, look through Blender’s cameras, play the animation and render pictures. It works in the desktop app and the browser version (not inside Claude).'),
    h('ol', { class: 'wl-steps' },
      h('li', null, h('b', null, 'Once: '), 'Blender tab → ', h('b', null, 'Get the add-on'), '. In Blender: Edit → Preferences → Add-ons → the arrow at the top right → ', h('b', null, 'Install from Disk…'), ' → choose cortex_scribe_link.zip, and tick it. (Blender 3.3 or newer. Had an older add-on? Install the new one over it.)'),
      h('li', null, h('b', null, 'In Blender: '), 'press N in the 3D View → the ', h('b', null, 'Cortex Scribe'), ' tab shows a 6-digit code (the link starts by itself when Blender opens).'),
      h('li', null, h('b', null, 'Here: '), 'Blender tab → Connect → type the code. It is remembered for next time.'),
      h('li', null, h('b', null, 'Then: '), h('b', null, 'Blender window'), ' puts the scene on the page. Click an object to choose it (Shift + click for more), then Move (G), Turn (R) or Size (S) and drag. Right-click for everything else.'),
      h('li', null, h('b', null, 'Editing like in Blender: '), 'the window’s ', h('b', null, 'Panels'), ' button (or N over the window) shows Blender’s own panels: Object, Modifiers, Mesh, Material, Physics, Scene, World, Render, Output. Over the window Blender’s keys work too: G / R / S, X (delete), Shift + D, H, Alt + H, A, and the number pad (1 front, 3 right, 7 top, 5 flat, 0 camera). ⚙ in the window’s title bar has its settings (which Blender, camera, follow, shading, spin, X-ray).'),
      h('li', null, h('b', null, 'Several Blenders: '), 'open them all (each with the add-on): they are found by themselves and share the code. A new Blender window asks which one; ', h('b', null, 'Which Blender'), ' in the window’s bar or right-click menu changes it. Windows on different pages can show the same Blender.')),
    h('p', { class: 'hint' }, 'Keep Blender open (not minimised): it draws the windows’ pictures while its 3D View is on screen. Otherwise the window shows a simple copy until Blender draws again. The link only works on this computer, and only with the code. Your Blender file is changed only by what you do (Undo in Blender takes it back).')],
    actions: [{ label: 'Get the add-on', fn: () => { blDownloadAddon(); return false; } }, { label: 'Close', kind: 'primary' }] });
}
// the page opened: look for Blender when it has a Blender window; tell the Blenders which windows still show
function blPageOpened() { if (cur && doc && objList((o) => !!o.bl).length) blConnect(); setTimeout(blPortalsTidy, 300); }
setTimeout(() => { if (BlenderBridge.available && prefs.get('blenderUsed', false) && prefs.get('blenderCode', '')) blConnect(); }, 1500);
/* for the tests (test35, test38): what the Blender links know, and where an object is on the screen.
   Without a port: the Blender of the chosen/first window (the ribbon's) */
window.__csBlender = {
  get state() { return blState(); }, get info() { const L = blCurLink(); return L && L.info; }, get err() { return BL.err; },
  links: () => blList().map((L) => ({ port: L.port, state: L.state, file: blFile(L), portal: !!(L.info && L.info.portal), objs: L.objs.size, addon: L.info && L.info.addon, mode: L.mode })),
  screenAt(id, p) { const v = w3View(id); if (!v || !v.st.tgt) return null; const r = v.cv.getBoundingClientRect(), c = new V3.T.Vector3(...p).project(camSetup(v.st, r.width, r.height)); return [r.left + (c.x + 1) / 2 * r.width, r.top + (1 - c.y) / 2 * r.height]; },
  focus(id) { const o = doc && doc.objs[id]; if (o && view.kind === 'board') view.focusBox({ x: o.x, y: o.y, w: o.w, h: o.h }, null, 60); },
  canvas(id) { const v = w3View(id); if (!v) return null; const r = v.cv.getBoundingClientRect(); return { x: r.left, y: r.top, w: r.width, h: r.height }; },
  L(port) { return port ? BL.links.get(port) : blCurLink(); },
  names(port) { const L = this.L(port); return L ? [...L.objs.keys()].sort() : []; },
  shown(port) { const L = this.L(port); return L ? [...L.objs.values()].filter((o) => o.meshes.length && o.e.vis).map((o) => o.e.n).sort() : []; },
  sel(port) { const L = this.L(port); return L ? [...L.sel].sort() : []; },
  m(n, port) { const L = this.L(port), ob = L && L.objs.get(n); return ob ? ob.e.m.slice() : null; },
  color(n, port) { const L = this.L(port), o = L && L.objs.get(n); return o && o.meshes[0] ? '#' + o.meshes[0].material.color.getHexString() : null; },
  tool: (id) => blTool(id), frame(port) { const L = this.L(port); return L && L.frame; }, view(port) { const L = this.L(port); return L && L.view; },
  which(id) { const L = blLinkFor(id); return L ? { port: L.port, file: blFile(L) } : null; },
  /* the window shows Blender's own picture: its size and number, or null (the copy) */
  portal(id) { const el = findObjEl(id), v = el && el._w3 && el._w3.view, L = blLinkFor(id); if (!v || !L) return null; const p = L.pics.get(blWinKey(id)); return p && v.portalOn ? { n: p.n, w: p.w, h: p.h, t: p.t } : null; },
  src(id) { const o = doc && doc.objs[id]; return o && o.bl && o.bl.src ? { ...o.bl.src } : null; },
  nudge(id, dx) { const o = doc && doc.objs[id]; if (!o) return; o.x += dx; changed(o); view.renderAll(); clearSel(); },
  xray(id, on) { const o = doc && doc.objs[id]; if (o) setOpt(o, 'xray', !!on); },
  drawn(id) { const L = blLinkFor(id), w = blWinKey(id), s = L && L.sent.get(w), p = L && L.pics.get(w); return s && p ? { req: JSON.parse(s.key), n: s.n, got: p.n } : null; },
  expand(id) { return expandWin(id); },
  get expanded() { if (!expandedWin) return null; const L = blLinkFor(expandedWin.id), p = L && L.pics.get(blWinKey(expandedWin.id, 'x')); return { id: expandedWin.id, portal: !!(p && expandedWin.view.portalOn), w: p ? p.w : 0 }; },
  shotPx(id, W, H, x, y) { const v = w3View(id); const c = v && v.capture(W, H); if (!c) return null; const d = c.getContext('2d').getImageData(x, y, 1, 1).data; return [d[0], d[1], d[2]]; },
  cam(id) { const v = w3View(id); return v && v.st.tgt ? { th: v.st.th, ph: v.st.ph, dist: v.st.dist, tgt: [v.st.tgt.x, v.st.tgt.y, v.st.tgt.z], fov: v.st.fov || 0 } : null; },
  eye(id) { const c = this.cam(id); if (!c) return null; return [c.tgt[0] + c.dist * Math.sin(c.ph) * Math.sin(c.th), c.tgt[1] + c.dist * Math.cos(c.ph), c.tgt[2] + c.dist * Math.sin(c.ph) * Math.cos(c.th)]; },
  offset(id, n) { const o = doc && doc.objs[id]; const it = o && itemsForObj(o); const L = blLinkFor(id), ob = L && L.objs.get(n); if (!it || !ob) return null; const x = it.find((i) => i.scene === ob.sc); return x ? x.pos : null; },
  screenOf(id, n) {
    const v = w3View(id), L = blLinkFor(id), ob = L && L.objs.get(n); if (!v || !ob || !v.st.tgt) return null;
    const items = itemsForObj(doc.objs[id]); showOnly(items); V3.scene.updateMatrixWorld(true);
    const r = v.cv.getBoundingClientRect(), cam = camSetup(v.st, r.width, r.height);
    const c = blBox(ob).getCenter(new V3.T.Vector3()).add(new V3.T.Vector3(...((items.find((i) => i.scene === ob.sc) || {}).pos || [0, 0, 0]))).project(cam);
    return [r.left + (c.x + 1) / 2 * r.width, r.top + (1 - c.y) / 2 * r.height];
  },
};
