/* ================= ⚙ Settings of a window (3D, Blender and screen windows) =================
   The window's on/off choices in one panel instead of a long right-click menu: how it looks (spin, speed, X-ray),
   Blender's (which Blender, the camera it looks through, following Blender's view, Blender's panels, Blender's
   shading, views from the front / right / top, arranging the objects), what it shows (live, screenshot, video, GIF;
   new windows for them; pausing the 3D engine) and on the page (lock, pin). Opened from the ⚙ in the window's title
   bar or ⚙ Settings at the top of its right-click menu. With several windows chosen (Ctrl + right-click) it changes
   all of them: a tick shows when it is on in all. The right-click menu keeps the things you do (actions). */
function winSettings(anchor, ids) {
  const objs = () => ids.map((id) => doc && doc.objs[id]).filter((o) => o && !o.del);
  if (!objs().length) return;
  const box = h('div', { class: 'winset' });
  const render = () => {
    const os = objs(); if (!os.length) { closeMenu(); return; }
    const n3d = os.filter((o) => o.t === 'm3d'), bls = n3d.filter((o) => blRoot(o)), one = os.length === 1 ? os[0] : null;
    const all = (list, f) => list.length > 0 && list.every(f);
    const set = (list, k, v) => { for (const o of list) { if (v === undefined || v === false && k !== 'engineOff') delete o[k]; else o[k] = v; changed(o); } view.renderAll(); saveDoc('main'); render(); };
    const check = (label, on, fn, hint, dis) => { const c = h('input', { type: 'checkbox', checked: on ? true : null, disabled: dis ? true : null }); c.addEventListener('change', () => fn(c.checked)); return h('label', { class: 'set-check', title: hint || '' }, c, h('span', null, label)); };
    const seg = (items, cur0, fn, label) => h('div', { class: 'set-seg', role: 'group', 'aria-label': label || '' }, items.map(([v, l, dis]) => h('button', { class: 'chip', 'aria-pressed': String(cur0 === v), disabled: dis ? true : null, onclick: () => { fn(v); render(); } }, l)));
    const row = (label, ctl) => h('div', { class: 'winset-row' }, h('span', { class: 'winset-l' }, label), ctl);
    const title = one ? (one.t === 'scr' ? 'Screen window: ' : bls.length ? 'Blender window: ' : '3D window: ') + (one.name || '') : os.length + ' windows (changes apply to all)';
    box.replaceChildren(h('div', { class: 'winset-head' }, svg('cog'), h('b', null, title), h('button', { class: 'icon-btn', 'aria-label': 'Close', onclick: () => closeMenu() }, svg('close'))));
    const ro = !!(cur && cur.ro);
    if (n3d.length) {
      const sp = all(n3d, (o) => !!o.spin), rate = one && one.t === 'm3d' ? spinRate(one) : (all(n3d, (o) => spinRate(o) === spinRate(n3d[0])) ? spinRate(n3d[0]) : null);
      box.append(h('h3', null, 'View'),
        check('Spin', sp, (v) => set(n3d, 'spin', v ? true : undefined), bls.length ? 'In a Blender window looking through a camera, the camera circles in Blender; following Blender’s view, Blender’s view turns too.' : ''),
        row('Speed', seg(SPIN_SPEEDS.map(([l, v]) => [v, l]), rate, (v) => { for (const o of n3d) { o.spinSpeed = v; o.spin = true; changed(o); } view.renderAll(); saveDoc('main'); }, 'Spin speed')),
        check('See inside (X-ray)', all(n3d, (o) => !!o.xray), (v) => set(n3d, 'xray', v ? true : undefined)));
    }
    if (bls.length) {
      const L = one ? blLinkOf(one) : null, on = blOnList();
      box.append(h('h3', null, 'Blender'));
      if (one && on.length) {
        const sel = h('select', { class: 'field winset-sel', 'aria-label': 'Which Blender' }, ...on.map((x) => h('option', { value: x.port, selected: x === L }, blLabel(x) + ' · Blender ' + ((x.info && x.info.blender) || ''))));
        if (!L) sel.prepend(h('option', { value: '', selected: true }, ((blRoot(one).bl.src || {}).file || 'Not open') + ' (not open)'));
        sel.addEventListener('change', () => { const x = BL.links.get(+sel.value); if (x) { blUse(one.id, x); render(); } });
        box.append(row('Which Blender', sel));
      }
      if (one && L) {
        const cams = blCameras(L);
        const cs = h('select', { class: 'field winset-sel', 'aria-label': 'Look through' }, h('option', { value: '' }, 'My own view'), ...cams.map((c) => h('option', { value: c, selected: one.blCam === c }, 'Camera “' + c + '”')));
        cs.addEventListener('change', () => { blLookThrough(one.id, cs.value || null); render(); });
        box.append(row('Look through', cs),
          row('View from', h('div', { class: 'set-seg' }, ...[['Front', 1], ['Right', 3], ['Top', 7], ['Camera', 0], ['Flat ⇄ 3D', 5]].map(([l, k]) => h('button', { class: 'chip', title: 'Like the number pad in Blender (' + k + '). Over the window you can press it too.', onclick: () => blNumView(one.id, k, false) }, l)))));
      }
      box.append(check('Follow Blender’s view (both ways)', all(bls, (o) => !!o.blFollow), (v) => { for (const o of bls) blFollow(o.id, v); render(); }, 'The window shows what Blender’s 3D View shows, and turning the window turns Blender’s view.'),
        check('Blender’s panels in the window (N)', all(bls, (o) => !!o.blPan), (v) => { for (const o of bls) blPanToggle(o.id, v); render(); }, 'Blender’s own Object, Modifiers, Material, Render… panels on the right of the window.'));
      if (one && L && L.info && L.info.portal) {
        const shade = (L.view && L.view.shading) || L.info.shading || 'SOLID';
        box.append(row('Shading', seg([['WIREFRAME', 'Wireframe'], ['SOLID', 'Solid'], ['MATERIAL', 'Material'], ['RENDERED', 'Rendered']], shade, (v) => blShading(L, v), 'Blender’s shading')),
          h('p', { class: 'hint' }, 'Shading is Blender’s own: it changes Blender’s 3D View too.'));
      }
      const r = one ? blRoot(one) : null;
      if (r) box.append(row('Objects', seg([['', 'Together'], ['explode', 'Exploded'], ['row', 'In a row'], ['grid', 'In a grid']], (r.bl && r.bl.arr) || '', (v) => { const ob = doc.objs[r.id]; ob.bl = { ...(ob.bl || {}) }; if (v) ob.bl.arr = v; else delete ob.bl.arr; changed(ob); view.renderAll(); saveDoc('main'); }, 'Arrange the objects')),
        h('p', { class: 'hint' }, 'Arranging moves them apart in this window only (Blender keeps them where they are); the window then shows a simple copy.'));
    }
    const media = os;
    if (media.length) {
      box.append(h('h3', null, 'Shows'));
      if (one) {
        const mode = w3Mode(one), opts = [['live', one.t === 'm3d' ? 'Live' : 'Live view'], ['img', 'Screenshot', !one.shot], ['video', 'Video', !one.rec], ['gif', 'GIF', !(one.gif || recFrames.has(one.id))]];
        box.append(seg(opts, mode, (v) => { const o = doc.objs[one.id]; if (v === 'live') setDisp(o, 'live'); else if (v === 'img') showOrSpawn(o, 'img'); else if (v === 'video') showOrSpawn(o, 'video', 'video'); else gifOrSpawn(o); }, 'Show in the window'));
      }
      box.append(check('Put screenshots and videos in a new window (keep this one live)', all(media, (o) => !!o.newWin), (v) => set(media, 'newWin', v ? true : undefined)),
        check(n3d.length === media.length ? 'Pause the 3D engine behind pictures and videos' : 'Pause the live view behind pictures and videos', all(media, (o) => o.engineOff !== false), (v) => { for (const o of media) { o.engineOff = v ? true : false; changed(o); } view.renderAll(); saveDoc('main'); render(); }));
    }
    box.append(h('h3', null, 'On the page'),
      check('Lock (can’t be moved or changed by accident)', all(os, (o) => !!o.lock), (v) => { lockSel(v); render(); }),
      check('Stay in place on screen (pin)', all(os, (o) => !!o.pin), (v) => { if (v) pinSel(); else unpinSel(); render(); }));
    if (ro) for (const x of box.querySelectorAll('input,select,button.chip')) x.disabled = true;
  };
  render();
  const pop = openPop(anchor, box, 'Window settings');
  pop.classList.add('winset-pop');
  const esc = (e) => { if (!pop.isConnected) { document.removeEventListener('keydown', esc, true); return; } if (e.key === 'Escape') { e.stopPropagation(); e.preventDefault(); closeMenu(); document.removeEventListener('keydown', esc, true); } };
  document.addEventListener('keydown', esc, true);
  return pop;
}
/* the ⚙ of a window: choose it (so lock and pin act on it), then its settings */
function winSettingsFor(id, anchor) {
  const o = doc && doc.objs[id]; if (!o) return;
  if (!(sel.ids && sel.ids.has(id))) { const s = view.kind === 'a4' ? view.surf(o.sh || 0) : view.surf(0); selectOnly(o.pin ? view.pinSurf : s, [id]); }
  const ids = [...(sel.ids || [id])].filter((x) => { const ob = doc.objs[x]; return ob && (ob.t === 'm3d' || ob.t === 'scr'); });
  return winSettings(anchor, ids.length ? ids : [id]);
}
