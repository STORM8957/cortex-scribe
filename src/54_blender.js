/* ================= Blender link (the app side) =================
   A Blender window is a 3D window (m3d) with `bl: {}`: its objects come live from Blender through the Cortex Scribe
   add-on (blender-addon/, BlenderBridge in 11b_platform.js, ARCHITECTURE.md 2f), so it has everything a 3D window has
   (camera-angle windows, spin, X-ray, screenshots, recordings, notes with arrows, expand, the menu for several windows)
   plus Blender's own: click to select (Shift adds), tools to move, turn and resize the chosen objects (G, R, S like
   in Blender), add, colour, duplicate, hide and delete objects, look through Blender's cameras (a window per camera,
   turning it moves the camera), follow Blender's view both ways, play the animation, render a picture onto the page,
   undo in Blender and let the AI write a Blender script (shown before it runs). The Blender tab in the ribbon has the
   same, plus connecting, sending a Cortex Scribe 3D model to Blender and downloading the add-on.
   Fields on a Blender window: bl { only?: [names] (only these objects), arr?: 'explode' | 'row' | 'grid' },
   blFollow (follows Blender's view), blCam (looks through this Blender camera). The geometry is not saved with the
   page (it lives in Blender); the window keeps a snapshot (src) for when Blender isn't open. */
const BL = { conn: null, state: 'off', err: '', info: null, objs: new Map(), sel: new Set(), act: null, view: null, frame: null, sid: 0, got: false,
  reqs: new Map(), nextId: 1, tries: 0, timer: 0, tools: new Map(), dragging: new Set(), dragUntil: 0, hover: null, lastSend: 0 };
const blWanted = () => BlenderBridge.available && (prefs.get('blenderUsed', false) || objList((o) => !!o.bl).length > 0);

/* ---- connection ---- */
async function blConnect(force) {
  if (!BlenderBridge.available || BL.conn || BL.starting) return;
  if (!force && !blWanted()) return;
  if (!prefs.get('blenderCode', '')) { BL.state = 'code'; blRefresh(); return; }
  BL.starting = true;
  const ok = await v3Init();
  BL.starting = false;
  if (!ok) { BL.state = 'no3d'; blRefresh(); return; }
  if (BL.conn) return;
  clearTimeout(BL.timer);
  BL.state = 'connecting'; blRefresh();
  BL.conn = BlenderBridge.connect({
    open() { BL.tries = 0; BL.conn.send({ type: 'hello', code: prefs.get('blenderCode', ''), app: 'Cortex Scribe' }); },
    message: blMessage,
    close(wasOpen) {
      BL.conn = null;
      for (const r of BL.reqs.values()) r.reject(new Error('Blender closed the link.'));
      BL.reqs.clear();
      blClearScene();
      if (BL.state !== 'code') BL.state = 'nobridge';
      blRefresh();
      if (BL.state !== 'code' && blWanted()) BL.timer = setTimeout(() => blConnect(), Math.min(15000, 2000 * ++BL.tries));
    },
  });
}
function blDisconnect() { clearTimeout(BL.timer); prefs.set('blenderUsed', false); if (BL.conn) BL.conn.close(); BL.state = 'off'; blRefresh(); }
/* send a request; resolves with Blender's answer ({ ok, … }) */
function blAsk(m, timeout = 20000) {
  if (!BL.conn || BL.state !== 'on') return Promise.reject(new Error('Blender isn’t connected. Open Blender with the Cortex Scribe add-on, then Blender tab → Connect.'));
  const id = BL.nextId++;
  return new Promise((resolve, reject) => {
    const t = setTimeout(() => { BL.reqs.delete(id); reject(new Error('Blender didn’t answer in time.')); }, timeout);
    BL.reqs.set(id, { resolve: (v) => { clearTimeout(t); resolve(v); }, reject: (e) => { clearTimeout(t); reject(e); } });
    BL.conn.send({ ...m, id });
  });
}
const blSend = (m) => { if (BL.conn && BL.state === 'on') BL.conn.send(m); };
function blMessage(m) {
  if (m.type === 'welcome') { BL.state = 'on'; BL.info = m; BL.err = ''; prefs.set('blenderUsed', true); blRefresh(); }
  else if (m.type === 'error') {
    if (m.why === 'code') { prefs.set('blenderCode', ''); BL.state = 'code'; BL.err = 'That code didn’t match. Look at the Cortex Scribe tab in Blender’s sidebar (press N in the 3D View).'; }
    else BL.err = m.msg || 'Blender refused the link.';
    blRefresh();
  } else if (m.type === 'done') {
    const r = BL.reqs.get(m.id); if (!r) return; BL.reqs.delete(m.id);
    if (m.ok) r.resolve(m); else r.reject(new Error(m.msg || 'Blender couldn’t do that.'));
  } else if (m.type === 'scene') {
    blClearScene();
    BL.info = { ...(BL.info || {}), ...m, objects: undefined }; BL.sid = m.sid || BL.sid + 1; BL.got = true;
    for (const e of m.objects || []) blAddObj(e);
    BL.sel = new Set((m.objects || []).filter((e) => e.sel).map((e) => e.n)); BL.act = m.act || null;
    BL.frame = { frame: m.frame, fstart: m.fstart, fend: m.fend, playing: !!m.playing };
    blHighlight(); blCamsFollow(); blRedraw(true); blRefresh(); blSnapshotSoon();
  } else if (m.type === 'add') { for (const e of m.objects || []) blAddObj(e); blHighlight(); blRedraw(true); blRefresh(); blSnapshotSoon(); }
  else if (m.type === 'del') { for (const n of m.names || []) blDropObj(n); blRedraw(true); blRefresh(); blSnapshotSoon(); }
  else if (m.type === 'xf') {
    const hold = now() < BL.dragUntil;
    for (const [n, mat] of m.objs || []) { const ob = BL.objs.get(n); if (!ob || (hold && BL.dragging.has(n))) continue; blSetMatrix(ob, mat); }
    blCamsFollow(); blRedraw(); blSnapshotSoon();
  } else if (m.type === 'vis') { for (const [n, v] of m.objs || []) { const ob = BL.objs.get(n); if (ob) ob.e.vis = !!v; } blRedraw(true); blSnapshotSoon(); }
  else if (m.type === 'geo') { const ob = BL.objs.get(m.n); if (ob) { blSetGeo(ob, m.geo); blHighlight(); blRedraw(); blSnapshotSoon(); } }
  else if (m.type === 'sel') { BL.sel = new Set(m.sel || []); BL.act = m.act || null; blHighlight(); blRedraw(); blRefreshBars(); }
  else if (m.type === 'frame') { BL.frame = { frame: m.frame, fstart: m.fstart, fend: m.fend, playing: !!m.playing }; blRefreshBars(); if (rtab === 'blender') blRibbonFrame(); }
  else if (m.type === 'view') { BL.view = m; if (now() - BL.lastSend > 400) for (const { v } of blWindows((o) => o.blFollow)) v.setCam(m); }
}

/* ---- the scene: one THREE group per Blender object (outer: moved by the window's arrangement; node: Blender's matrix) ---- */
function b64f32(s) { const bin = atob(s || ''); const u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i); return new Float32Array(u.buffer, 0, u.length >> 2); }
function blAddObj(e) {
  if (!V3.T || !e || !e.n) return;
  blDropObj(e.n);
  const T = V3.T, outer = new T.Group(), node = new T.Group();
  outer.userData.model = true; outer.userData.bl = e.n; outer.visible = false;
  node.matrixAutoUpdate = false; outer.add(node);
  const sc = { parts: [], bl: e.n };
  V3.cache.set(sc, outer); V3.scene.add(outer);
  const ob = { e, outer, node, sc, meshes: [], box: null };
  BL.objs.set(e.n, ob);
  blSetMatrix(ob, e.m);
  if (e.geo) blSetGeo(ob, e.geo);
}
function blDropObj(n) {
  const ob = BL.objs.get(n); if (!ob) return;
  BL.objs.delete(n); BL.sel.delete(n);
  V3.scene.remove(ob.outer); V3.cache.delete(ob.sc);
  for (const me of ob.meshes) { me.geometry.dispose(); me.material.dispose(); }
}
function blClearScene() { for (const n of [...BL.objs.keys()]) blDropObj(n); BL.got = false; blRedraw(true); }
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
/* Blender's selection shows as an orange glow (the active object a little brighter), like Blender's outline */
function blHighlight() {
  for (const ob of BL.objs.values()) {
    const on = BL.sel.has(ob.e.n), act = on && BL.act === ob.e.n;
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
const blRoot = (o) => (!o ? null : o.bl ? o : o.camOf && doc && doc.objs[o.camOf] && doc.objs[o.camOf].bl ? doc.objs[o.camOf] : null);
function blWindows(filter) {
  const out = [];
  for (const o of objList((x) => x.t === 'm3d' && !!blRoot(x))) { if (filter && !filter(o)) continue; const el = findObjEl(o.id); if (el && el._w3 && el._w3.view) out.push({ o, el, v: el._w3.view }); }
  return out;
}
function blRedraw(refitEmpty) {
  for (const { v } of blWindows()) v.draw();
  if (expandedWin && expandedWin.view && doc && blRoot(doc.objs[expandedWin.id])) expandedWin.view.draw();
}
function blItems(o, xr) {
  if (BL.state !== 'on' || !BL.got || !V3.T) return null;
  const only = Array.isArray(o.bl && o.bl.only) && o.bl.only.length ? new Set(o.bl.only) : null;
  const list = [...BL.objs.values()].filter((ob) => ob.meshes.length && ob.e.vis && (!only || only.has(ob.e.n)));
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
function blViewKey(id) { const o = doc && doc.objs[id], r = blRoot(o); return r ? 'bl:' + BL.sid + ':' + (BL.objs.size ? 1 : 0) + ':' + JSON.stringify((r.bl && r.bl.only) || '') : null; }
const blTool = (id) => BL.tools.get(id) || 'view';
function blSetTool(id, t) { BL.tools.set(id, t); blRefreshBars(); }

/* picking: the Blender object under a point of a window */
function blPick(v, e) {
  const rc = v.ray(e.clientX, e.clientY); if (!rc) return null;
  V3.scene.updateMatrixWorld(true);
  const meshes = []; for (const ob of BL.objs.values()) if (ob.outer.visible) meshes.push(...ob.meshes);
  const hit = rc.intersectObjects(meshes, false)[0];
  return hit ? { name: hit.object.userData.bl, point: hit.point, rc } : { name: null, point: null, rc };
}
function blClick(id, e, v) {
  const o = doc && doc.objs[id]; if (!blRoot(o) || BL.state !== 'on' || (cur && cur.ro)) return;
  const p = blPick(v, e); if (!p) return;
  if (e.shiftKey) { if (!p.name) return; if (BL.sel.has(p.name)) BL.sel.delete(p.name); else { BL.sel.add(p.name); BL.act = p.name; } blSend({ type: 'select', names: [p.name], mode: 'toggle' }); }
  else { BL.sel = new Set(p.name ? [p.name] : []); BL.act = p.name; blSend({ type: 'select', names: p.name ? [p.name] : [], mode: 'set' }); }
  blHighlight(); blRedraw(); blRefreshBars();
}
/* the Move, Turn and Size tools: drag the chosen objects (or the one under the pointer); Blender follows live */
function blToolDown(id, e, v) {
  const o = doc && doc.objs[id]; if (!blRoot(o) || BL.state !== 'on' || (cur && cur.ro)) return null;
  const tool = blTool(id); if (tool === 'view') return null;
  const T = V3.T, p = blPick(v, e); if (!p) return null;
  if (p.name && !BL.sel.has(p.name)) { BL.sel = new Set([p.name]); BL.act = p.name; blSend({ type: 'select', names: [p.name], mode: 'set' }); blHighlight(); }
  const names = [...BL.sel].filter((n) => BL.objs.has(n)); if (!names.length) return null;
  const st0 = names.map((n) => ({ n, m0: new T.Matrix4().fromArray(BL.objs.get(n).e.m) }));
  const pivot = new T.Vector3(); for (const s of st0) pivot.add(new T.Vector3().setFromMatrixPosition(s.m0)); pivot.divideScalar(st0.length);
  const camPos = new T.Vector3(), fwd = new T.Vector3();
  p.rc.camera.getWorldPosition(camPos); p.rc.camera.getWorldDirection(fwd);
  const plane = new T.Plane().setFromNormalAndCoplanarPoint(fwd.clone(), pivot);
  const start = p.rc.ray.intersectPlane(plane, new T.Vector3()) || pivot.clone();
  const x0 = e.clientX, y0 = e.clientY;
  BL.dragging = new Set(names);
  let sendT = 0;
  const apply = (final) => {
    const objs = st0.map((s) => { const ob = BL.objs.get(s.n); return ob ? [s.n, ob.e.m] : null; }).filter(Boolean);
    if (final || now() - sendT > 40) { sendT = now(); blSend({ type: 'xform', objs, undo: !!final }); }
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
      for (const s of st0) { const ob = BL.objs.get(s.n); if (ob) blSetMatrix(ob, new T.Matrix4().multiplyMatrices(M, s.m0).toArray()); }
      BL.dragUntil = now() + 800; blRedraw(); apply(false);
    },
    up(ev, vv, moved) { if (moved) apply(true); BL.dragUntil = now() + 700; setTimeout(() => { if (now() >= BL.dragUntil) BL.dragging.clear(); }, 800); blRefreshBars(); },
    cancel() { for (const s of st0) { const ob = BL.objs.get(s.n); if (ob) blSetMatrix(ob, s.m0.toArray()); } blRedraw(); },
  };
}
/* the window's view turned by hand: send it to Blender (Follow Blender's view) or move the Blender camera it looks through */
function blTurned(id, v) {
  const o = doc && doc.objs[id]; if (!blRoot(o) || BL.state !== 'on' || !v.st.tgt) return;
  const orbit = { th: v.st.th, ph: v.st.ph, dist: v.st.dist, tgt: [v.st.tgt.x, v.st.tgt.y, v.st.tgt.z] };
  let msg;
  if (o.blCam && BL.objs.has(o.blCam)) {
    const m = blCamMatrix(orbit), ob = BL.objs.get(o.blCam);
    blSetMatrix(ob, m); BL.dragging = new Set([o.blCam]); BL.dragUntil = now() + 600;
    msg = { type: 'xform', objs: [[o.blCam, m]], undo: false };
    clearTimeout(BL.camUndo); BL.camUndo = setTimeout(() => { const x = BL.objs.get(o.blCam); if (x) blSend({ type: 'xform', objs: [[o.blCam, x.e.m]], undo: true }); }, 700);
    blRedraw();
  } else if (o.blFollow) msg = { type: 'view', ...orbit };
  if (!msg) return;
  // at most every 50 ms, and always the last one
  BL.turnMsg = msg; BL.lastSend = now();
  if (!BL.turnT) BL.turnT = setTimeout(() => { BL.turnT = 0; if (BL.turnMsg) blSend(BL.turnMsg); BL.turnMsg = null; }, 50);
}

/* ---- Blender's cameras: a camera's matrix ↔ the orbit of a window (tgt in front of the camera, at the scene's middle) ---- */
function blSceneCenter() {
  const T = V3.T, b = new T.Box3();
  for (const ob of BL.objs.values()) if (ob.meshes.length && ob.e.vis) b.union(blBox(ob));
  return b.isEmpty() ? new T.Vector3(0, 0.5, 0) : b.getCenter(new T.Vector3());
}
function blCamOrbit(ob) {
  const T = V3.T, m = ob.e.m, eye = new T.Vector3(m[12], m[13], m[14]);
  const back = new T.Vector3(m[4], m[5], m[6]).normalize();     // Blender's camera looks down its own -Z: that is -Y here (see the add-on's to_three)
  const fwd = back.clone().negate(), c = blSceneCenter();
  let d = c.clone().sub(eye).dot(fwd); if (!(d > 0.3)) d = 5;
  const tgt = eye.clone().add(fwd.clone().multiplyScalar(d));
  return { th: Math.atan2(back.x, back.z), ph: Math.acos(clamp(back.y, -1, 1)), dist: d, tgt: [tgt.x, tgt.y, tgt.z], fov: ob.e.cam ? ob.e.cam.fovy : 0 };
}
function blCamMatrix(orbit) {      // the other way: a camera at the orbit's eye looking at its target (matrix as the add-on expects it)
  const T = V3.T, tgt = new T.Vector3(...orbit.tgt);
  const back = new T.Vector3(Math.sin(orbit.ph) * Math.sin(orbit.th), Math.cos(orbit.ph), Math.sin(orbit.ph) * Math.cos(orbit.th)).normalize();
  const eye = tgt.clone().add(back.clone().multiplyScalar(orbit.dist));
  const right = new T.Vector3(0, 1, 0).cross(back); if (right.length() < 1e-6) right.set(1, 0, 0); right.normalize();
  const up = back.clone().cross(right).normalize();
  return new T.Matrix4().makeBasis(right, back, up.negate()).setPosition(eye).toArray();
}
const blCameras = () => [...BL.objs.values()].filter((ob) => ob.e.t === 'CAMERA').map((ob) => ob.e.n).sort();
function blCamsFollow() {
  const busy = now() < BL.dragUntil;
  for (const { o, v } of blWindows((x) => !!x.blCam)) { const ob = BL.objs.get(o.blCam); if (ob && !(busy && BL.dragging.has(o.blCam))) v.setCam(blCamOrbit(ob)); }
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
  const o = doc && doc.objs[id]; if (!o || cur.ro) return;
  if (on) { o.blFollow = true; delete o.blCam; } else delete o.blFollow;
  changed(o); saveDoc('main');
  if (on && BL.view) { const v = w3View(id); if (v) v.setCam(BL.view); }
  if (on && !BL.view && BL.state === 'on') toast('This window follows Blender’s view as soon as Blender shows a 3D View. Turning this window turns Blender’s view too.');
  blRefreshBars();
}
async function blViewToBlender(id) {
  const v = w3View(id); if (!v || !v.st.tgt) return;
  try { const r = await blAsk({ type: 'view', th: v.st.th, ph: v.st.ph, dist: v.st.dist, tgt: [v.st.tgt.x, v.st.tgt.y, v.st.tgt.z] }); toast(r.viewport ? 'Blender’s 3D View now looks from here.' : 'Blender has no 3D View open to show it in.'); } catch (e) { toast(e.message); }
}

/* ---- doing things in Blender ---- */
const BL_ADD = [['cube', 'Cube'], ['sphere', 'Sphere'], ['ico', 'Ico sphere'], ['cylinder', 'Cylinder'], ['cone', 'Cone'], ['torus', 'Torus'], ['plane', 'Plane'], ['monkey', 'Monkey']];
async function blAdd(kind) {
  try { const r = await blAsk({ type: 'add', kind }); toast('Added “' + (r.name || kind) + '” in Blender.'); } catch (e) { toast(e.message); }
}
const blSelNames = () => [...BL.sel].filter((n) => BL.objs.has(n));
function blNeedSel() { const n = blSelNames(); if (!n.length) toast('Click an object in the Blender window first (Shift + click for more).'); return n.length ? n : null; }
async function blDo(m, okText) { try { const r = await blAsk(m); if (okText) toast(typeof okText === 'function' ? okText(r) : okText); return r; } catch (e) { toast(e.message); return null; } }
const blDelete = () => { const n = blNeedSel(); if (n) blDo({ type: 'delete', names: n }, n.length === 1 ? '“' + n[0] + '” deleted in Blender (Undo in Blender brings it back).' : n.length + ' objects deleted in Blender.'); };
const blDuplicate = () => { const n = blNeedSel(); if (n) blDo({ type: 'duplicate', names: n }, 'Duplicated in Blender.'); };
const blHide = () => { const n = blNeedSel(); if (n) blDo({ type: 'hide', names: n, on: true }, 'Hidden in Blender (Show all brings them back).'); };
const blColor = (anchor) => { const n = blNeedSel(); if (!n) return; openPalette(anchor, (c) => { if (c) blDo({ type: 'color', names: n, c: c.toLowerCase() }); }, { label: 'Colour for the chosen objects' }); };
async function blRename() {
  const n = blNeedSel(); if (!n) return;
  const inp = h('input', { class: 'field', value: n[0], maxlength: 60, 'aria-label': 'New name' });
  modal({ title: 'Rename “' + n[0] + '” in Blender', body: [inp], actions: [{ label: 'Cancel' }, { label: 'Rename', kind: 'primary', fn: () => { const to = inp.value.trim(); if (to && to !== n[0]) blDo({ type: 'rename', name: n[0], to }, (r) => 'Renamed to “' + r.name + '”.'); } }] });
  setTimeout(() => inp.select(), 50);
}
const blUndo = (redo) => blDo({ type: redo ? 'redo' : 'undo' }, redo ? 'Redone in Blender.' : 'Undone in Blender.');
const blPlay = () => blSend({ type: 'play', on: !(BL.frame && BL.frame.playing) });
const blFrame = (f) => blSend({ type: 'frame', frame: f });
/* render with Blender's camera and put the picture on the page (next to the window it came from) */
async function blRender(quality, id) {
  if (!cur || cur.ro) return;
  toast(quality === 'full' ? 'Blender is rendering (full quality). This can take a while…' : 'Blender is rendering a quick picture…');
  let r; try { r = await blAsk({ type: 'render', quality }, quality === 'full' ? 15 * 60000 : 5 * 60000); } catch (e) { toast(e.message); return; }
  const url = 'data:image/png;base64,' + r.png, src = await storeBlobSrc(dataURLtoBlob(url), url);
  const w = Math.min(520, r.w || 480), hh = Math.round(w * (r.h || 270) / (r.w || 480));
  const o = id && doc.objs[id];
  if (o) { pushUndo(); const ob = addObj({ t: 'image', src, alt: 'Render from Blender (' + (r.camera || 'camera') + ')', w, h: hh, x: Math.round(o.x), y: Math.round(o.y + o.h + 24), sh: o.sh, lay: 'front' }); view.renderAll(); saveDoc('main'); const s = view.kind === 'a4' ? view.surf(o.sh || 0) : view.surf(0); selectOnly(s, [ob.id]); }
  else insertObj({ t: 'image', src, alt: 'Render from Blender', w, h: hh });
  toast('Render from Blender’s camera “' + (r.camera || '') + '” added to the page.');
}
/* a Cortex Scribe 3D model (a 3D window, or one from the 3D studio) goes to Blender: every part becomes a mesh object */
async function blSendModel(items, name) {
  if (!(await v3Init()) || !items || !items.length) return;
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
  const r = await blDo({ type: 'import', name: name || '3D model', meshes }, (r) => '“' + (name || '3D model') + '” is in Blender now (' + r.names.length + ' part' + (r.names.length === 1 ? '' : 's') + ', in its own collection).');
  for (const { v } of blWindows()) v.refit();
  return r;
}
function blSendWin(id) { const o = doc && doc.objs[id]; if (!o) return; if (BL.state !== 'on') { toast('Connect Blender first: Blender tab → Connect.'); return; } blSendModel(itemsForObj(o), o.name); }
/* Cmd in a Blender window: the AI writes a short Blender script; you see it and say when to run it */
function blSceneText() {
  const T = V3.T, lines = [];
  for (const ob of [...BL.objs.values()].slice(0, 80)) {
    const m = ob.e.m, loc = [m[12], -m[14], m[13]].map((x) => Math.round(x * 100) / 100);    // Blender's axes (Z up)
    const b = ob.meshes.length ? blBox(ob) : null, s = b && !b.isEmpty() ? b.getSize(new T.Vector3()) : null;
    lines.push('- "' + ob.e.n + '" ' + ob.e.t.toLowerCase() + ' at ' + loc.join(', ') + (s ? ', size ' + [s.x, s.z, s.y].map((x) => Math.round(x * 100) / 100).join(' × ') : '') + (BL.sel.has(ob.e.n) ? ' (selected' + (BL.act === ob.e.n ? ', active' : '') + ')' : '') + (ob.e.vis ? '' : ' (hidden)'));
  }
  return lines.join('\n');
}
async function blCmd(id, text, row) {
  text = String(text || '').trim(); if (!text) return;
  if (BL.state !== 'on') { toast('Connect Blender first: Blender tab → Connect.'); return; }
  if (BL.info && BL.info.scripts === false) { toast('Scripts from Cortex Scribe are switched off in Blender (sidebar → Cortex Scribe → Allow scripts).'); return; }
  if (!aiReady()) return;
  const o = doc.objs[srcOf(id)];
  const prompt = 'Write a short Python script for Blender ' + ((BL.info && BL.info.blender) || '') + ' (the bpy module) that does what the student asks.\n' +
    'What to do: ' + text + '\n' + descText(o && o.desc) +
    'The scene "' + ((BL.info && BL.info.scene) || 'Scene') + '" has these objects (Blender axes, Z is up, metres):\n' + (blSceneText() || '(no objects)') + '\n' +
    'Rules: change existing objects through bpy.data.objects["Name"]; "selected" means the objects marked selected above. Use only bpy, bmesh, math, random and mathutils. ' +
    'Don’t open, save, import or delete files, don’t use the network, os, sys or subprocess, and don’t quit Blender. Keep it under 80 lines. Reply with only the code, no explanation.';
  if (row) { row.classList.add('busy'); }
  let code;
  try { const { text: t } = await AI.text(prompt, { task: 'blender.script', modelTier: 'default', cache: false }); code = blCleanCode(t); }
  catch (e) { toast(aiErrorText(e)); return; }
  finally { if (row) row.classList.remove('busy'); }
  if (!code) { toast('The AI didn’t write a script. Try saying it differently.'); return; }
  const pre = h('pre', { class: 'bl-code' }, code);
  modal({ title: 'Run this in Blender?', wide: true, body: [h('p', { class: 'hint' }, 'The AI wrote this Blender script for “' + text.slice(0, 120) + '”. It runs in Blender; Undo in Blender takes it back.'), pre], actions: [
    { label: 'Cancel' },
    { label: 'Run in Blender', kind: 'primary', fn: async () => { const r = await blDo({ type: 'run', code }, 'Done in Blender.'); if (r && row) { row.hidden = true; const inp = row.querySelector('input'); if (inp) inp.value = ''; } } }] });
}
function blCleanCode(t) {
  let s = String(t || '');
  const m = s.match(/```(?:python|py)?\s*\n([\s\S]*?)```/i); if (m) s = m[1];
  s = s.trim();
  if (!/\bbpy\b/.test(s) || s.length > 20000) return null;
  if (/\b(subprocess|socket|urllib|requests|shutil|os\.(remove|system|unlink|rmdir)|__import__|wm\.quit_blender|save_as_mainfile|save_mainfile)\b/.test(s)) return null;
  return s;
}

/* ---- the window's Blender bar (tools, add, colour, cameras, follow, animation) ---- */
function blDecorate(el) {
  const w = el._w3, stop = (b) => { for (const ev of ['pointerdown', 'dblclick', 'wheel']) b.addEventListener(ev, (e) => e.stopPropagation()); return b; };
  const id = () => el.dataset.id;
  const tb = (icon, title, fn, cls) => h('button', { class: 'bl-b' + (cls ? ' ' + cls : ''), title, 'aria-label': title, onclick: (e) => fn(e) }, svg(icon));
  const status = h('span', { class: 'bl-st' });
  const tools = h('div', { class: 'bl-seg', role: 'group', 'aria-label': 'Tool' }, [['view', 'hand', 'Look around: drag to turn the view, click to choose an object (Shift + click for more)'], ['move', 'move', 'Move (G): drag the chosen objects'], ['turn', 'rotate', 'Turn (R): drag left or right to turn the chosen objects'], ['size', 'fit', 'Size (S): drag up to make the chosen objects bigger, down for smaller']]
    .map(([k, ic, t]) => { const b = tb(ic, t, () => blSetTool(id(), k)); b.dataset.tool = k; return b; }));
  const add = tb('plus', 'Add an object in Blender', (e) => openMenu(e.currentTarget, BL_ADD.map(([k, l]) => ({ label: l, fn: () => blAdd(k) }))));
  const col = tb('palette', 'Colour of the chosen objects', (e) => blColor(e.currentTarget));
  const del = tb('trash', 'Delete the chosen objects in Blender', () => blDelete());
  const cams = tb('video', 'Blender’s cameras: look through one, or a window for each', (e) => openMenu(e.currentTarget, blCamItems(id())));
  const fol = tb('eye', 'Follow Blender’s view (both ways)', () => { const o = doc.objs[id()]; if (o) blFollow(id(), !o.blFollow); });
  const play = tb('play', 'Play the animation', () => blPlay());
  const slider = h('input', { type: 'range', class: 'bl-frame', min: 1, max: 250, value: 1, 'aria-label': 'Animation frame' });
  slider.addEventListener('input', () => blFrame(+slider.value));
  const fr = h('span', { class: 'bl-fr' });
  const connect = h('button', { class: 'btn small primary bl-conn', onclick: () => { prefs.set('blenderUsed', true); if (BL.state === 'code' || !prefs.get('blenderCode', '')) { rtab = 'blender'; prefs.set('rtab', 'blender'); buildRibbonTabs(); renderRibbon(); setTimeout(() => { const i = $('#blCode'); if (i) i.focus(); }, 50); } else blConnect(true); } }, 'Connect');
  const top = h('div', { class: 'bl-row' }, h('span', { class: 'bl-dot' }), status, connect);
  const edit = h('div', { class: 'bl-row bl-tools' }, tools, add, col, del, cams, fol);
  const anim = h('div', { class: 'bl-row bl-anim' }, play, slider, fr);
  const bar = stop(h('div', { class: 'bl-bar', hidden: true }, top, edit, anim));
  w.body.append(bar);
  w.bl = { bar, status, connect, tools, edit, anim, play, slider, fr, fol, cams, col, del, add };
  // G / R / S / Esc while the pointer is over a Blender window (like Blender)
  el.addEventListener('pointerenter', () => { BL.hover = id(); });
  el.addEventListener('pointerleave', () => { if (BL.hover === id()) BL.hover = null; });
}
document.addEventListener('keydown', (e) => {
  if (!BL.hover || e.ctrlKey || e.metaKey || e.altKey) return;
  const t = e.target; if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
  const o = doc && doc.objs[BL.hover]; if (!blRoot(o) || (cur && cur.ro)) return;
  const k = { g: 'move', r: 'turn', s: 'size', escape: 'view' }[e.key.toLowerCase()]; if (!k) return;
  e.preventDefault(); e.stopPropagation(); blSetTool(BL.hover, k);
}, true);
function blWindowReady(el, id) { const o = doc && doc.objs[id]; if (blRoot(o)) { blConnect(); blCamsFollow(); if (o.blFollow && BL.view) el._w3.view.setCam(BL.view); } }
function blUpdateWindow(el, o, showLive, live) {
  const w = el._w3; if (!w || !w.bl) return;
  const r = blRoot(o);
  w.bl.bar.hidden = !r;
  if (!r) return;
  w.disB.hidden = true; w.linkB.hidden = true;
  w.cmdB.title = 'Command: the AI writes a Blender script (you see it before it runs)';
  const inp = w.cmdRow.querySelector('input'); if (inp) inp.placeholder = 'Tell the AI what to change in Blender, e.g. make the cube twice as tall';
  blBar(el, o);
}
function blBar(el, o) {
  const b = el._w3 && el._w3.bl; if (!b || !o) return;
  const on = BL.state === 'on', ro = !!(cur && cur.ro), n = [...BL.objs.values()].filter((x) => x.meshes.length).length;
  b.bar.classList.toggle('on', on);
  b.status.textContent = on ? 'Blender · ' + ((BL.info && BL.info.file) || 'Untitled') + (o.blCam ? ' · camera “' + o.blCam + '”' : o.blFollow ? ' · following Blender’s view' : '') + ' · ' + n + ' object' + (n === 1 ? '' : 's') + (BL.sel.size ? ' · ' + BL.sel.size + ' chosen' : '')
    : !BlenderBridge.available ? 'Blender works in the desktop app and the browser version' : BL.state === 'connecting' ? 'Connecting to Blender…' : BL.state === 'code' ? 'Type Blender’s code in the Blender tab' : 'Blender isn’t connected';
  b.connect.hidden = on || !BlenderBridge.available || BL.state === 'connecting';
  b.edit.hidden = !on || ro;
  const t = blTool(el.dataset.id);
  for (const x of b.tools.children) x.setAttribute('aria-pressed', String(x.dataset.tool === t));
  b.fol.setAttribute('aria-pressed', String(!!o.blFollow));
  b.cams.hidden = !blCameras().length;
  const f = BL.frame, anim = on && f && f.fend > f.fstart;
  b.anim.hidden = !anim;
  if (anim) { b.slider.min = f.fstart; b.slider.max = f.fend; if (document.activeElement !== b.slider) b.slider.value = f.frame; b.fr.textContent = f.frame + ' / ' + f.fend; b.play.replaceChildren(svg(f.playing ? 'pause' : 'play')); b.play.title = f.playing ? 'Pause the animation' : 'Play the animation'; }
  el.classList.toggle('bl-tool-' + 'move', t === 'move'); el.classList.toggle('bl-tool-turn', t === 'turn'); el.classList.toggle('bl-tool-size', t === 'size');
}
function blRefreshBars() { for (const { o, el } of blWindows()) blBar(el, o); }
function blCamItems(id) {
  const o = doc && doc.objs[id], cams = blCameras();
  if (!cams.length) return [{ label: 'This Blender scene has no cameras (Blender: Add → Camera)', header: true }];
  return [{ label: 'Look through', header: true },
    ...cams.map((c) => ({ label: c, checked: !!(o && o.blCam === c), fn: () => blLookThrough(id, o && o.blCam === c ? null : c) })),
    { label: 'My own view (not a camera)', checked: !(o && o.blCam), fn: () => blLookThrough(id, null) },
    { sep: true }, { label: 'A window for a camera', header: true },
    ...cams.map((c) => ({ label: 'New window: ' + c, icon: 'cube', fn: () => blCamWindow(id, c) })),
    { label: 'A window for every camera', icon: 'grid', fn: () => { for (const c of cams) blCamWindow(id, c); } }];
}

/* ---- the right-click menu of a Blender window (before the 3D window's own items) ---- */
function blMenuItems(o) {
  const id = o.id, root = blRoot(o), on = BL.state === 'on', items = [{ label: 'Blender window: ' + (o.name || 'Blender'), header: true }];
  if (cur.ro) return items;
  if (!on) return [...items, { label: BlenderBridge.available ? 'Connect to Blender' : 'Blender works in the desktop app and the browser version', icon: 'link', fn: () => { if (BlenderBridge.available) { prefs.set('blenderUsed', true); blConnect(true); } } }, { label: 'How to set it up', icon: 'info', fn: blHelp }, { sep: true }];
  const nsel = blSelNames().length;
  items.push(
    { label: 'Tool', icon: 'pointer', sub: () => [['view', 'Look around (Esc)'], ['move', 'Move (G)'], ['turn', 'Turn (R)'], ['size', 'Size (S)']].map(([k, l]) => ({ label: l, checked: blTool(id) === k, fn: () => blSetTool(id, k) })) },
    { label: 'Add an object', icon: 'plus', sub: () => BL_ADD.map(([k, l]) => ({ label: l, fn: () => blAdd(k) })) },
    { label: nsel ? 'Chosen: ' + (nsel === 1 ? '“' + blSelNames()[0] + '”' : nsel + ' objects') : 'Chosen: nothing (click an object)', header: true },
    { label: 'Colour…', icon: 'palette', fn: () => blColor(pointAnchor(innerWidth / 2, innerHeight / 3)) },
    { label: 'Duplicate', icon: 'dup', fn: blDuplicate },
    { label: 'Rename…', icon: 'edit', fn: blRename },
    { label: 'Hide', icon: 'eye', fn: blHide },
    { label: 'Delete in Blender', icon: 'trash', danger: true, fn: blDelete },
    { label: 'Show all hidden objects', icon: 'eye', fn: () => blDo({ type: 'showall' }, 'Everything is shown again.') },
    { sep: true },
    { label: 'Blender’s cameras', icon: 'video', sub: () => blCamItems(id) },
    { label: 'Follow Blender’s view (both ways)', checked: !!o.blFollow, fn: () => blFollow(id, !o.blFollow) },
    { label: 'Show this view in Blender', icon: 'eye', fn: () => blViewToBlender(id) },
    { label: 'Render a picture onto the page', icon: 'image', sub: () => [{ label: 'Quick (half size)', fn: () => blRender('quick', id) }, { label: 'Full quality', fn: () => blRender('full', id) }] });
  if (BL.frame && BL.frame.fend > BL.frame.fstart) items.push({ label: 'Animation', icon: 'play', sub: () => [{ label: BL.frame.playing ? 'Pause' : 'Play', fn: blPlay }, { label: 'First frame', fn: () => blFrame(BL.frame.fstart) }, { label: 'Last frame', fn: () => blFrame(BL.frame.fend) }] });
  items.push({ label: 'Undo in Blender', icon: 'undo', fn: () => blUndo(false) }, { label: 'Redo in Blender', icon: 'redo', fn: () => blUndo(true) },
    { label: 'Ask the AI to change the scene (a Blender script)…', icon: 'cmd', fn: () => { const el = findObjEl(id); if (el && el._w3) { el._w3.cmdRow.hidden = false; el._w3.cmdRow.querySelector('input').focus(); } } },
    { sep: true });
  return items;
}
/* Pieces for a Blender window: arrange the objects (in this window only), X-ray, a window per object */
function blPiecesItems(o) {
  const r = blRoot(o) || o, objs = [...BL.objs.values()].filter((x) => x.meshes.length && x.e.vis).map((x) => x.e.n);
  const arr = (k) => { const ob = doc.objs[r.id]; ob.bl = { ...(ob.bl || {}), arr: k || undefined }; if (!k) delete ob.bl.arr; changed(ob); view.renderAll(); saveDoc('main'); };
  return [
    { label: 'See inside (X-ray)', checked: !!o.xray, fn: () => setOpt(o, 'xray', !o.xray) },
    { label: 'Arrange the objects (here only; Blender keeps them where they are)', icon: 'grid', sub: () => [
      { label: 'Exploded view', checked: (r.bl || {}).arr === 'explode', fn: () => arr('explode') },
      { label: 'In a row', checked: (r.bl || {}).arr === 'row', fn: () => arr('row') },
      { label: 'In a grid', checked: (r.bl || {}).arr === 'grid', fn: () => arr('grid') },
      { label: 'Put back together', checked: !(r.bl || {}).arr, fn: () => arr(null) }] },
    { label: 'A 3D window for every object' + (objs.length ? ' (' + objs.length + ')' : ''), icon: 'cube', fn: () => blObjWindows(r.id, objs) },
    { label: 'A 3D window for the chosen objects', icon: 'blocks', fn: () => { const n = blNeedSel(); if (n) blObjWindows(r.id, [n]); } },
  ];
}
/* windows that show only some objects (live): one per object, or one for a list of names */
function blObjWindows(id, groups) {
  const o = doc && doc.objs[id]; if (!o || cur.ro || !groups.length) return;
  pushUndo();
  const made = [];
  groups.slice(0, 24).forEach((g, i) => {
    const names = Array.isArray(g) ? g : [g];
    const n = addObj({ t: 'm3d', name: names.length === 1 ? names[0] : names.length + ' objects', bl: { only: names }, w: Math.round(o.w * 0.6), h: Math.round(o.h * 0.6), sc: o.sc, x: Math.round(o.x + o.w + 40 + (i % 3) * (o.w * 0.6 + 24)), y: Math.round(o.y + Math.floor(i / 3) * (o.h * 0.6 + 24)), sh: o.sh, lay: o.lay });
    made.push(n.id);
  });
  view.renderAll(); saveDoc('main');
  const s = view.kind === 'a4' ? view.surf(o.sh || 0) : view.surf(0); selectOnly(s, made);
  if (view.kind === 'board') { const f = doc.objs[made[0]]; view.centerOn(f.x + f.w / 2, f.y + f.h / 2); }
  toast(made.length === 1 ? 'A window showing only that, live from Blender.' : made.length + ' windows, each showing one object live from Blender.');
}

/* ---- snapshots: each Blender window keeps a small picture for when Blender isn't open. Taken a few seconds after
   the scene changed, at most once a minute per window (pictures are kept with the page and in its history; in the
   browser version all of that shares a few megabytes) ---- */
let blSnapT = 0;
const blSnapAt = new Map();
function blSnapshotSoon() {
  clearTimeout(blSnapT);
  blSnapT = setTimeout(async () => {
    if (!cur || cur.ro || BL.state !== 'on') return;
    for (const o of objList((x) => x.t === 'm3d' && !!x.bl)) {
      if (now() - (blSnapAt.get(o.id) || 0) < 60000) { blSnapshotSoon(); continue; }
      blSnapAt.set(o.id, now());
      const items = itemsForObj(o); if (!items || !items.length || !(await v3Init())) continue;
      const url = snapshotItems(items, 320, 240); if (!url) continue;
      const src = await storeBlobSrc(dataURLtoBlob(url), url);
      const o2 = doc && doc.objs[o.id]; if (!o2 || o2.del) continue;
      o2.src = src; saveDoc('main');
    }
  }, 5000);
}

/* ---- adding a Blender window ---- */
async function insertBlenderWin() {
  if (!cur || cur.ro) return;
  if (!(await v3Init())) { toast('3D can’t start in this browser.'); return; }
  prefs.set('blenderUsed', true);
  const o = insertObj({ t: 'm3d', name: 'Blender', bl: {}, w: 520, h: 360 });
  if (!o) return;
  if (!BlenderBridge.available) toast('Blender windows connect to Blender ' + 'in the desktop app and the browser version on your computer. Here it shows the last picture.');
  else if (BL.state === 'on') toast('Blender window added: it shows Blender’s scene live. Click an object to choose it; the bar at the top has the tools.');
  else { blConnect(true); toast('Blender window added. Open Blender with the Cortex Scribe add-on (Blender tab → How to set it up).'); }
  return o;
}

/* ---- the Blender tab in the ribbon ---- */
function blRibbon(add, ro) {
  const st = BL.state, on = st === 'on';
  const dot = h('span', { class: 'bl-dot' + (on ? ' on' : '') });
  const label = !BlenderBridge.available ? 'Blender links work in the desktop app and the browser version on your computer.' : on ? 'Blender ' + ((BL.info && BL.info.blender) || '') + ' · ' + ((BL.info && BL.info.file) || 'Untitled') : st === 'connecting' ? 'Connecting…' : st === 'code' ? 'Type the code Blender shows' : st === 'no3d' ? '3D can’t start in this browser.' : 'Not connected';
  add(h('span', { class: 'rlabel bl-rstatus' }, dot, label));
  if (BlenderBridge.available && st === 'code') {
    const inp = h('input', { class: 'bl-codein', id: 'blCode', inputmode: 'numeric', maxlength: 6, placeholder: '123456', 'aria-label': 'Code from Blender (sidebar → Cortex Scribe)', onkeydown: (e) => { e.stopPropagation(); if (e.key === 'Enter') blCodeGo(); } });
    add(inp, rb('link', 'Connect with this code', blCodeGo, { text: 'Connect' }));
    if (BL.err) add(h('span', { class: 'rlabel bl-err' }, BL.err));
  } else if (BlenderBridge.available && !on) {
    add(rb('link', 'Connect to Blender on this computer', () => { prefs.set('blenderUsed', true); BL.tries = 0; blConnect(true); }, { text: 'Connect' }));
    if (BL.err) add(h('span', { class: 'rlabel bl-err' }, BL.err));
  } else if (on) add(rb('unlink', 'Disconnect from Blender', blDisconnect, { text: 'Disconnect' }));
  add(rsep());
  if (!ro) add(rb('cube', 'A Blender window: Blender’s scene live on the page, to look at and change', insertBlenderWin, { big: true, text: 'Blender window' }));
  if (on && !ro) {
    add(rb('plus', 'Add an object in Blender', (e) => openMenu(e.currentTarget, BL_ADD.map(([k, l]) => ({ label: l, fn: () => blAdd(k) }))), { big: true, text: 'Add' }),
      rb('upload', 'Send a 3D model from Cortex Scribe to Blender', (e) => openMenu(e.currentTarget, blSendItems()), { big: true, text: 'Send model' }),
      rb('video', 'Windows for Blender’s cameras', (e) => { const w = blFirstWin(); if (!w) { toast('Add a Blender window first.'); return; } openMenu(e.currentTarget, blCamItems(w.id)); }, { big: true, text: 'Cameras' }),
      rb('image', 'Render a picture with Blender’s camera and put it on the page', (e) => openMenu(e.currentTarget, [{ label: 'Quick (half size)', fn: () => blRender('quick', (blFirstWin() || {}).id) }, { label: 'Full quality', fn: () => blRender('full', (blFirstWin() || {}).id) }]), { big: true, text: 'Render' }), rsep(),
      rb('undo', 'Undo in Blender', () => blUndo(false), { text: 'Undo' }), rb('redo', 'Redo in Blender', () => blUndo(true), { text: 'Redo' }));
    const f = BL.frame;
    if (f && f.fend > f.fstart) add(rsep(), rb(f.playing ? 'pause' : 'play', f.playing ? 'Pause the animation' : 'Play the animation', blPlay, { text: f.playing ? 'Pause' : 'Play' }), h('span', { class: 'rlabel', id: 'blRFrame' }, 'Frame ' + f.frame + ' / ' + f.fend));
  }
  add(rsep(), rb('download', 'Download the Cortex Scribe add-on for Blender (install it once in Blender)', blDownloadAddon, { text: 'Get the add-on' }), rb('info', 'How to set up the Blender link', blHelp, { text: 'How to' }));
}
function blRibbonFrame() { const x = $('#blRFrame'); if (x && BL.frame) x.textContent = 'Frame ' + BL.frame.frame + ' / ' + BL.frame.fend; else if (rtab === 'blender') renderRibbon(); }
function blCodeGo() { const i = $('#blCode'); const v = i ? i.value.replace(/\D/g, '') : ''; if (v.length !== 6) { BL.err = 'The code has 6 digits.'; blRefresh(); return; } prefs.set('blenderCode', v); prefs.set('blenderUsed', true); BL.err = ''; BL.state = 'off'; blConnect(true); }
const blFirstWin = () => { const sel0 = selObjs().find((o) => o.t === 'm3d' && blRoot(o)); return sel0 || objList((o) => o.t === 'm3d' && !!o.bl)[0] || null; };
function blSendItems() {
  const wins = objList((o) => o.t === 'm3d' && !blRoot(o) && !o.camOf);
  const models = lib3d.items || [];
  const out = [];
  if (wins.length) out.push({ label: '3D windows on this page', header: true }, ...wins.slice(0, 12).map((o) => ({ label: o.name || '3D model', icon: 'cube', fn: () => blSendWin(o.id) })));
  if (models.length) out.push({ label: '3D models in this notebook', header: true }, ...models.slice(0, 16).map((m) => ({ label: m.name, icon: 'cube', fn: () => blSendModel(itemsForModel(m), m.name) })));
  return out.length ? out : [{ label: 'No 3D models yet: make one with the pad’s 3D button or the 3D studio', header: true }];
}
function blRefresh() { if (rtab === 'blender' && cur && !secOpen) renderRibbon(); blRefreshBars(); for (const { el, o } of blWindows()) update3DWindow(el, doc.objs[o.id]); }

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
    h('p', null, 'A Blender window shows the scene of Blender on your computer live on the page, and changes it: choose, move, turn and resize objects, add and colour them, look through Blender’s cameras, play the animation and render pictures. It works in the desktop app and the browser version (not inside Claude).'),
    h('ol', { class: 'wl-steps' },
      h('li', null, h('b', null, 'Once: '), 'Blender tab → ', h('b', null, 'Get the add-on'), '. In Blender: Edit → Preferences → Add-ons → the arrow at the top right → ', h('b', null, 'Install from Disk…'), ' → choose cortex_scribe_link.zip, and tick it. (Blender 3.3 or newer.)'),
      h('li', null, h('b', null, 'In Blender: '), 'press N in the 3D View → the ', h('b', null, 'Cortex Scribe'), ' tab shows a 6-digit code (the link starts by itself when Blender opens).'),
      h('li', null, h('b', null, 'Here: '), 'Blender tab → Connect → type the code. It is remembered for next time.'),
      h('li', null, h('b', null, 'Then: '), h('b', null, 'Blender window'), ' puts the scene on the page. Click an object to choose it (Shift + click for more), then Move (G), Turn (R) or Size (S) and drag. Right-click for everything else.')),
    h('p', { class: 'hint' }, 'The link only works on this computer, and only with the code. Pictures and textures show in their plain colour; meshes over 400 000 triangles show as a box. Your Blender file is changed only by what you do (Undo in Blender takes it back).')],
    actions: [{ label: 'Get the add-on', fn: () => { blDownloadAddon(); return false; } }, { label: 'Close', kind: 'primary' }] });
}
// the page opened: connect when it has a Blender window
function blPageOpened() { if (cur && doc && objList((o) => !!o.bl).length) blConnect(); }
setTimeout(() => { if (BlenderBridge.available && prefs.get('blenderUsed', false) && prefs.get('blenderCode', '')) blConnect(); }, 1500);
/* for the tests (test35): what the Blender link knows, and where an object is on the screen */
window.__csBlender = {
  get state() { return BL.state; }, get info() { return BL.info; }, get err() { return BL.err; },
  names: () => [...BL.objs.keys()].sort(), shown: () => [...BL.objs.values()].filter((o) => o.meshes.length && o.e.vis).map((o) => o.e.n).sort(),
  sel: () => [...BL.sel].sort(), m: (n) => (BL.objs.get(n) ? BL.objs.get(n).e.m.slice() : null), color: (n) => { const o = BL.objs.get(n); return o && o.meshes[0] ? '#' + o.meshes[0].material.color.getHexString() : null; },
  tool: (id) => blTool(id), frame: () => BL.frame, view: () => BL.view,
  cam(id) { const v = w3View(id); return v && v.st.tgt ? { th: v.st.th, ph: v.st.ph, dist: v.st.dist, tgt: [v.st.tgt.x, v.st.tgt.y, v.st.tgt.z], fov: v.st.fov || 0 } : null; },
  eye(id) { const c = this.cam(id); if (!c) return null; return [c.tgt[0] + c.dist * Math.sin(c.ph) * Math.sin(c.th), c.tgt[1] + c.dist * Math.cos(c.ph), c.tgt[2] + c.dist * Math.sin(c.ph) * Math.cos(c.th)]; },
  offset(id, n) { const o = doc && doc.objs[id]; const it = o && itemsForObj(o); const ob = BL.objs.get(n); if (!it || !ob) return null; const x = it.find((i) => i.scene === ob.sc); return x ? x.pos : null; },
  screenOf(id, n) {
    const v = w3View(id), ob = BL.objs.get(n); if (!v || !ob || !v.st.tgt) return null;
    const items = itemsForObj(doc.objs[id]); showOnly(items); V3.scene.updateMatrixWorld(true);
    const r = v.cv.getBoundingClientRect(), cam = camSetup(v.st, r.width, r.height);
    const c = blBox(ob).getCenter(new V3.T.Vector3()).add(new V3.T.Vector3(...((items.find((i) => i.scene === ob.sc) || {}).pos || [0, 0, 0]))).project(cam);
    return [r.left + (c.x + 1) / 2 * r.width, r.top + (1 - c.y) / 2 * r.height];
  },
};
