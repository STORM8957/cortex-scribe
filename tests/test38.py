# The Blender portal and several Blenders: two real Blenders with their windows (Blender's own drawing, under
# xvfb-run, tests/blender_ui_host.py) and Cortex Scribe in the browser. Checks: the second Blender takes the next
# port and both are found; a new Blender window asks which Blender; each window shows Blender's own picture (its
# grey background, grid and outlines), not the copy; turning the window gets a new picture from Blender; choosing an
# object in Blender shows its orange outline in the picture; a window looking through Blender's camera; X-ray; the
# expanded view; a screenshot of the window is Blender's picture; windows on different pages show the same Blender;
# Which Blender moves a window to the other Blender; Save As in Blender keeps the windows; one Blender closed: its
# window says so and the other keeps going.
# Needs Blender (the program, 4.0 or newer) and xvfb-run; without them the test says SKIPPED.
import os, sys, json, asyncio, subprocess, pathlib, threading, queue, tempfile, re, shutil, zipfile
HERE = os.path.dirname(os.path.abspath(__file__)); os.chdir(HERE)
ROOT = pathlib.Path(HERE).parent
APP = ROOT.joinpath('inkling.html').as_uri()
PORT, CODE = 3590, '731906'
BLENDER = os.environ.get('CS_BLENDER') or shutil.which('blender')
if not BLENDER or not shutil.which('xvfb-run'):
    print('SKIPPED: needs Blender (set CS_BLENDER or put blender on the PATH) and xvfb-run')
    print('ERRORS []')
    sys.exit(0)
from playwright.async_api import async_playwright  # noqa: E402

HOME = tempfile.mkdtemp()
SHOTS = os.environ.get('CS_SHOTS')


class Blender:
    def start(self, scene, file, addon_zip=None):
        env = dict(os.environ, CS_BLENDER_PORT=str(PORT), CS_BLENDER_CODE=CODE, HOME=HOME, CS_SCENE=scene, CS_FILE=file)
        if addon_zip: env['CS_ADDON_ZIP'] = addon_zip
        self.p = subprocess.Popen(['xvfb-run', '-a', '-s', '-screen 0 1600x1000x24', BLENDER, '--factory-startup', '--python', os.path.join(HERE, 'blender_ui_host.py')],
                                  env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, start_new_session=True)
        self.res, self.log, self.port = queue.Queue(), [], None
        ready = threading.Event()

        def read():
            for line in self.p.stdout:
                if line.startswith('RESULT '): self.res.put(json.loads(line[7:]))
                else:
                    self.log.append(line.rstrip())
                    if line.startswith('READY'): self.port = int(line.split('port=')[1]); ready.set()
                    if line.startswith('FAILED'): ready.set()
        threading.Thread(target=read, daemon=True).start()
        if not ready.wait(90) or not self.port: raise RuntimeError('Blender did not start: ' + '\n'.join(self.log[-20:]))
        return self

    def ask(self, c):
        self.p.stdin.write(json.dumps(c) + '\n'); self.p.stdin.flush()
        r = self.res.get(timeout=30)
        if not r['ok']: raise RuntimeError('in Blender: ' + r['err'])
        return r.get('v')

    def ev(self, expr): return self.ask({'eval': expr})
    def ex(self, code): return self.ask({'exec': code})

    def stop(self):
        try: os.killpg(self.p.pid, 9)
        except Exception: pass
        self.p.wait()


async def until(pg, js, secs=15):
    for _ in range(int(secs * 10)):
        try:
            if await pg.evaluate(js): return True
        except Exception: pass
        await pg.wait_for_timeout(100)
    return False


async def until_b(bl, expr, secs=10):        # until something is true in Blender
    for _ in range(int(secs * 10)):
        try:
            if bl.ev(expr): return True
        except Exception: pass
        await asyncio.sleep(0.1)
    return False


async def shot(pg, name):
    if SHOTS: await pg.screenshot(path=os.path.join(SHOTS, name))

SEED = r"""(() => {
  localStorage.setItem('inkling:pref:blenderPort', '%d'); localStorage.setItem('inkling:pref:blenderCode', JSON.stringify('%s'));
  localStorage.setItem('inkling:pref:theme', JSON.stringify('light')); localStorage.setItem('inkling:pref:intro', 'false');
  if (localStorage.getItem('inkling:data:tree')) return;
  const t = Date.now();
  localStorage.setItem('inkling:data:tree', JSON.stringify({ v: 2, nodes: {
    nb: { id: 'nb', type: 'folder', name: 'Technik', parent: null, order: 1, created: t, updated: t },
    pw: { id: 'pw', type: 'note', name: 'Werkstatt', parent: 'nb', kind: 'board', order: 2, created: t, updated: t },
    pm: { id: 'pm', type: 'note', name: 'Notizen', parent: 'nb', kind: 'board', order: 3, created: t, updated: t } } }));
  localStorage.setItem('inkling:pref:last', JSON.stringify('pw'));
})();""" % (PORT, CODE)
# a window's picture: Blender's background grey in the corner, and how many pixels are Blender's orange outline
PIX = """(id) => { const el = document.querySelector('.obj-m3d[data-id="' + id + '"]'); const cv = el && el.querySelector('canvas.v3-canvas'); if (!cv || !cv.width) return null;
  const c = cv.getContext('2d'), d = c.getImageData(0, 0, cv.width, cv.height).data; let orange = 0, grey = 0;
  for (let i = 0; i < d.length; i += 16) { const r = d[i], g = d[i + 1], b = d[i + 2]; if (r > 200 && g > 60 && g < 190 && b < 90) orange++; if (Math.abs(r - g) < 6 && Math.abs(g - b) < 6 && r > 45 && r < 80) grey++; }
  const k = (cv.height - 3) * cv.width * 4 + 3 * 4; return { corner: [d[k], d[k + 1], d[k + 2]], orange, grey: grey / (d.length / 16), w: cv.width, h: cv.height }; }"""
WINS = "[...document.querySelectorAll('.obj-m3d')].map(e => e.dataset.id)"


async def main():
    errs, must = [], {}
    tmp = tempfile.mkdtemp()
    b1 = Blender().start('werkstatt', os.path.join(tmp, 'Werkstatt.blend'))
    b2 = Blender().start('motor', os.path.join(tmp, 'Motor.blend'))
    print('two Blenders: ports', b1.port, b2.port)
    must['the second Blender takes the next port'] = b1.port == PORT and b2.port == PORT + 1
    try:
        async with async_playwright() as p:
            br = await p.chromium.launch()
            ctx = await br.new_context(viewport={'width': 1500, 'height': 950}, color_scheme='light')
            local_three = ROOT / 'node_modules/three/build/three.min.js'
            if local_three.exists(): await ctx.route('**/three.min.js', lambda route: route.fulfill(path=str(local_three), content_type='application/javascript'))
            await ctx.add_init_script(SEED)
            pg = await ctx.new_page(); pg.on('pageerror', lambda e: errs.append('app: ' + str(e)))
            await pg.goto(APP); await pg.wait_for_timeout(1200)

            # 1. both Blenders found (the code is remembered); a new Blender window asks which one
            await pg.click('.rtab:has-text("Blender")'); await pg.wait_for_timeout(200)
            await pg.click('.ribbon button.tb:has-text("Connect")')
            both = await until(pg, "__csBlender.links().filter(l => l.state === 'on' && l.portal).length === 2", 25)
            links = await pg.evaluate("__csBlender.links()")
            status = await pg.evaluate("document.querySelector('.bl-rstatus').innerText")
            print('both found:', both, links, '|', status)
            must['both Blenders found'] = both and 'Werkstatt.blend' in status and 'Motor.blend' in status
            await pg.click('.ribbon button.tb:has-text("Blender window")')
            asks = await until(pg, "!!document.querySelector('.menu') && document.querySelector('.menu').innerText.includes('Motor.blend')")
            await pg.click('.menu button:has-text("Werkstatt.blend")')
            await until(pg, WINS + ".length === 1")
            w1 = (await pg.evaluate(WINS))[0]
            which1 = await until(pg, "(() => { const w = __csBlender.which('%s'); return w && w.file === 'Werkstatt.blend'; })()" % w1)
            print('asks which Blender:', asks, '| the window shows Werkstatt.blend:', which1)
            must['a new window asks which Blender'] = asks and which1

            # 2. Blender's own picture in the window (grey background and grid, not the copy)
            pic = await until(pg, "!!__csBlender.portal('%s')" % w1, 20)
            await pg.wait_for_timeout(600)
            px = await pg.evaluate(PIX, w1)
            bar = await pg.evaluate("document.querySelector('.obj-m3d[data-id=\"%s\"] .bl-st').innerText" % w1)
            await shot(pg, 'bl38_1_portal.png')
            looks = bool(px) and all(abs(x - 61) < 14 for x in px['corner']) and px['grey'] > 0.3
            print('Blender’s picture:', pic, px, '|', bar)
            must['Blender’s own picture'] = pic and looks and 'a copy' not in bar

            # 3. turning the window: Blender draws the new view
            n0 = (await pg.evaluate("__csBlender.portal('%s')" % w1))['n']
            box = await (await pg.query_selector('.obj-m3d[data-id="%s"] canvas.v3-canvas' % w1)).bounding_box()
            cx, cy = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2 + 40
            await pg.mouse.move(cx, cy); await pg.mouse.down(); await pg.mouse.move(cx + 120, cy - 30, steps=8); await pg.mouse.up()
            turned = await until(pg, "(() => { const p = __csBlender.portal('%s'); return p && p.n > %d; })()" % (w1, n0), 15)
            print('turned: a new picture from Blender:', turned, await pg.evaluate("__csBlender.portal('%s')" % w1))
            must['turning gets Blender’s new picture'] = turned

            # 4. choosing an object in Blender: its orange outline shows in Blender's picture
            o0 = (await pg.evaluate(PIX, w1))['orange']
            b1.ex("bpy.data.objects['Cube'].select_set(True); bpy.context.view_layer.objects.active = bpy.data.objects['Cube']")
            outl = await until(pg, "(() => { const f = %s; const x = f('%s'); return x && x.orange > %d + 40; })()" % (PIX, w1, o0), 15)
            print('chosen in Blender → orange outline in the picture:', outl, o0, '→', (await pg.evaluate(PIX, w1))['orange'])
            must['Blender’s outline in the picture'] = outl

            # 5. a second window for the other Blender, on the same page
            await pg.click('.ribbon button.tb:has-text("Blender window")'); await pg.click('.menu button:has-text("Motor.blend")')
            await until(pg, WINS + ".length === 2")
            w2 = [x for x in await pg.evaluate(WINS) if x != w1][0]
            motor = await until(pg, "(() => { const w = __csBlender.which('%s'); return w && w.file === 'Motor.blend' && !!__csBlender.portal('%s'); })()" % (w2, w2), 20)
            names2 = await pg.evaluate("__csBlender.names(%d)" % b2.port)
            await pg.evaluate("__csBlender.nudge('%s', 640)" % w2); await pg.wait_for_timeout(600)
            print('second window shows Motor.blend:', motor, names2)
            must['a window per Blender'] = motor and 'Gear' in names2 and 'Ball' not in names2

            # 6. through Blender's camera, X-ray, expanded, screenshot
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Blender’s cameras"]' % w1); await pg.click('.menu button:has-text("Camera"):not(:has-text("New"))')
            camv = await until(pg, "(() => { const p = __csBlender.portal('%s'); return p && p.n > 0 && /camera/.test(document.querySelector('.obj-m3d[data-id=\"%s\"] .bl-st').innerText); })()" % (w1, w1), 15)
            await pg.wait_for_timeout(800)
            ca = await pg.evaluate(PIX, w1)
            print('through Blender’s camera:', camv, ca)
            must['through Blender’s camera'] = camv and ca and ca['orange'] > 20
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Blender’s cameras"]' % w1); await pg.click('.menu button:has-text("My own view")')
            await pg.wait_for_timeout(500)
            await pg.evaluate("__csBlender.xray('%s', true)" % w1)
            xr = await until(pg, "(() => { const d = __csBlender.drawn('%s'); return d && d.req.xray === true && d.got === d.n; })()" % w1, 15)
            xon = b1.ev("[a.spaces.active.shading.show_xray for a in bpy.context.screen.areas if a.type == 'VIEW_3D']")
            print('X-ray: Blender drew it:', xr, '| Blender’s own 3D View unchanged:', xon)
            must['X-ray in Blender’s picture'] = xr and xon == [False]
            await pg.evaluate("__csBlender.xray('%s', false)" % w1)
            await pg.evaluate("__csBlender.expand('%s')" % w1)
            ex = await until(pg, "!!__csBlender.expanded && __csBlender.expanded.portal", 25); await pg.wait_for_timeout(300)
            await shot(pg, 'bl38_2_expanded.png')
            await pg.keyboard.press('Escape'); await pg.wait_for_timeout(500)
            cap = await pg.evaluate("__csBlender.shotPx('%s', 400, 300, 2, 297)" % w1)
            print('expanded view shows Blender’s picture:', ex, '| screenshot is Blender’s picture (corner):', cap)
            must['expanded and screenshot'] = ex and all(abs(x - 61) < 14 for x in cap)

            # 6b. lined up with Blender: Blender's own angle of view (its 3D View's 50 mm lens), ⚙ Settings → View from Front
            # (flat like Blender's number pad), the number pad over the window, following Blender's view while Blender looks
            # through its camera, spinning while following turns Blender's view, Blender's shading, and Blender's panels
            fv = await pg.evaluate("(() => { const c = __csBlender.cam('%s'), cv = document.querySelector('.obj-m3d[data-id=\"%s\"] canvas.v3-canvas'); const a = cv.clientWidth / cv.clientHeight; return [c.fov, 2 * Math.atan(36 / (50 * a)) * 180 / Math.PI]; })()" % (w1, w1))
            print('angle of view like Blender’s 3D View:', [round(x, 2) for x in fv])
            must['Blender’s angle of view'] = abs(fv[0] - fv[1]) < 0.05
            await pg.click('.obj-m3d[data-id="%s"] .w3-cog' % w1); await pg.click('.winset .chip:has-text("Front")')
            front = await until(pg, "(() => { const d = __csBlender.drawn('%s'); return d && d.req.cam && Math.abs(d.req.cam.th) < 1e-3 && Math.abs(d.req.cam.ph - Math.PI / 2) < 1e-3 && d.req.cam.ortho > 0 && d.got === d.n; })()" % w1, 15)
            await pg.keyboard.press('Escape')
            box = await (await pg.query_selector('.obj-m3d[data-id="%s"] canvas.v3-canvas' % w1)).bounding_box()
            await pg.mouse.move(box['x'] + box['width'] * 0.3, box['y'] + box['height'] * 0.7); await pg.keyboard.press('Numpad7')
            top = await until(pg, "(() => { const d = __csBlender.drawn('%s'); return d && d.req.cam && d.req.cam.ph < 0.02 && d.got === d.n; })()" % w1, 15)
            await pg.keyboard.press('Numpad5')
            persp = await until(pg, "(() => { const d = __csBlender.drawn('%s'); return d && d.req.cam && !d.req.cam.ortho; })()" % w1, 5)
            await shot(pg, 'bl38_4_top.png')
            print('View from Front (flat, Blender drew it):', front, '| number pad 7 = top:', top, '| 5 = perspective again:', persp)
            must['views like Blender’s number pad'] = front and top and persp
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Follow"]' % w1)
            b1.ex("a = [a for a in bpy.context.screen.areas if a.type == 'VIEW_3D'][0]; a.spaces.active.region_3d.view_perspective = 'CAMERA'; a.tag_redraw()")
            camf = await until(pg, "(() => { const d = __csBlender.drawn('%s'); return d && d.req.blcam === 'Camera' && d.got === d.n; })()" % w1, 15)
            b1.ex("a = [a for a in bpy.context.screen.areas if a.type == 'VIEW_3D'][0]; a.spaces.active.region_3d.view_perspective = 'PERSP'; a.tag_redraw()")
            back3d = await until(pg, "(() => { const d = __csBlender.drawn('%s'); return d && d.req.cam && !d.req.blcam; })()" % w1, 10)
            q0 = b1.ev("list([a for a in bpy.context.screen.areas if a.type == 'VIEW_3D'][0].spaces.active.region_3d.view_rotation)")
            await pg.click('.obj-m3d[data-id="%s"] .w3-cog' % w1); await pg.click('.winset label.set-check:has-text("Spin")'); await pg.keyboard.press('Escape')
            await pg.wait_for_timeout(1500)
            q1 = b1.ev("list([a for a in bpy.context.screen.areas if a.type == 'VIEW_3D'][0].spaces.active.region_3d.view_rotation)")
            await pg.click('.obj-m3d[data-id="%s"] .w3-cog' % w1); await pg.click('.winset label.set-check:has-text("Spin")'); await pg.click('.winset label.set-check:has-text("Follow")'); await pg.keyboard.press('Escape')
            spun = sum(abs(a - b) for a, b in zip(q0, q1)) > 0.02
            print('following Blender’s view through its camera:', camf, '| back to 3D:', back3d, '| spinning turns Blender’s view too:', spun)
            must['follow and spin with Blender'] = camf and back3d and spun
            await pg.click('.obj-m3d[data-id="%s"] .w3-cog' % w1); await pg.click('.winset .chip:has-text("Wireframe")')
            wire = await until(pg, "true") and b1.ev("[a.spaces.active.shading.type for a in bpy.context.screen.areas if a.type == 'VIEW_3D'] == ['WIREFRAME']")
            await pg.wait_for_timeout(1500); wpx = await pg.evaluate(PIX, w1)
            await pg.click('.winset .chip:has-text("Solid")'); await pg.keyboard.press('Escape')
            print('Blender’s shading from the settings: wireframe in Blender:', wire, '| the picture (orange outline still there):', wpx and wpx['orange'])
            must['Blender’s shading'] = wire
            # a new camera-angle window: a camera in Blender, and Blender draws the window through it
            box = await (await pg.query_selector('.obj-m3d[data-id="%s"] canvas.v3-canvas' % w1)).bounding_box()
            await pg.mouse.click(box['x'] + 30, box['y'] + box['height'] - 30, button='right'); await pg.click('.menu button:has-text("New camera angle window")')
            newcam = await until(pg, "[...document.querySelectorAll('.obj-m3d')].some(e => /camera “Cortex camera”/.test((e.querySelector('.bl-st') || {}).innerText || ''))", 15)
            cw = await pg.evaluate("[...document.querySelectorAll('.obj-m3d')].find(e => /camera “Cortex camera”/.test((e.querySelector('.bl-st') || {}).innerText || '')).dataset.id") if newcam else None
            cwd = cw and await until(pg, "(() => { const d = __csBlender.drawn('%s'); return d && d.req.blcam === 'Cortex camera' && d.got === d.n; })()" % cw, 20)
            incam = b1.ev("'Cortex camera' in bpy.data.objects and bpy.data.objects['Cortex camera'].type == 'CAMERA'")
            print('new camera-angle window: a camera in Blender:', incam, '| Blender draws the window through it:', cwd)
            must['camera-angle window = Blender camera'] = incam and cwd
            if cw: await pg.evaluate("__csBlender.nudge('%s', 1400)" % cw)
            await pg.evaluate("__csBlender.nudge('%s', 0)" % w1)
            await pg.click('.rtab:has-text("View")'); await pg.click('.ribbon button[aria-label="Fit everything"]'); await pg.wait_for_timeout(800)
            await pg.click('.rtab:has-text("Blender")'); await pg.wait_for_timeout(200)
            # Blender's panels with Blender's window (its Properties editor is there)
            b1.ex("[o.select_set(False) for o in bpy.data.objects]; c = bpy.data.objects['Cube']; c.select_set(True); bpy.context.view_layer.objects.active = c")
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Blender’s panels"]' % w1)
            P = '.obj-m3d[data-id="%s"] .blp' % w1
            await until(pg, "(() => { const p = document.querySelector('%s'); return p && !p.hidden && /Cube/.test(p.innerText); })()" % P, 15)
            await pg.click(P + ' .blp-tab:has-text("Object")'); await until(pg, "!!document.querySelector('%s .blp-num[aria-label=\"Location Z\"]')" % P)
            await pg.click(P + ' .blp-num[aria-label="Location Z"]'); await pg.keyboard.press('Control+A'); await pg.keyboard.type('0.75'); await pg.keyboard.press('Enter')
            pz = False
            for _ in range(80):
                if abs(b1.ev("bpy.data.objects['Cube'].location.z") - 0.75) < 1e-4: pz = True; break
                await pg.wait_for_timeout(100)
            await pg.click(P + ' .blp-tab:has-text("Render")')
            rtab = await until(pg, "/Render Engine|Sampling/.test(document.querySelector('%s').innerText)" % P, 10)
            await shot(pg, 'bl38_5_panels.png')
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Blender’s panels"]' % w1)
            print('Blender’s panels (with Blender’s window): location Z in Blender:', pz, '| the Render tab:', rtab)
            must['Blender’s panels with its window'] = pz and rtab

            # 6c. Edit Mode through the window: faces, a click chooses one, E pulls it out, I insets by dragging (and the
            # amount changes afterwards), Ctrl + R cuts a loop through the clicked edge, B boxes points, Tab back
            BM = "A.bmesh.from_edit_mesh(bpy.data.objects['Cube'].data)"
            await pg.evaluate("__csBlender.focus('%s')" % w1); await pg.keyboard.press('Escape'); await pg.wait_for_timeout(800)
            b1.ex("[o.select_set(False) for o in bpy.data.objects]; c = bpy.data.objects['Cube']; c.location = (0, 0, 0); c.select_set(True); bpy.context.view_layer.objects.active = c")
            await until(pg, "__csBlender.sel().join() === 'Cube'")
            await pg.click('.obj-m3d[data-id="%s"] .bl-txt:has-text("Edit")' % w1)
            edit = await until(pg, "(() => { const r = document.querySelector('.obj-m3d[data-id=\"%s\"] .bl-edit'); return r && !r.hidden; })()" % w1) and b1.ev("bpy.context.mode") == 'EDIT_MESH'
            await pg.click('.obj-m3d[data-id="%s"] .bl-edit .bl-txt:has-text("Face")' % w1)
            fm = await until_b(b1, "tuple(bpy.context.tool_settings.mesh_select_mode) == (False, False, True)")
            await pg.wait_for_timeout(400)
            xy = await pg.evaluate("__csBlender.screenOf('%s', 'Cube')" % w1)
            await pg.mouse.click(xy[0], xy[1])
            one = await until_b(b1, "sum(f.select for f in %s.faces) == 1" % BM)
            f0 = b1.ev("len(%s.faces)" % BM)
            await pg.mouse.move(xy[0], xy[1]); await pg.keyboard.press('e')
            await until(pg, "__csBlender.tool('%s') === 'normal'" % w1)
            await pg.mouse.down(); await pg.mouse.move(xy[0] + 10, xy[1] - 70, steps=6); await pg.mouse.up()
            pulled = await until_b(b1, "len(%s.faces) == %d + 4" % (BM, f0)) and b1.ev("abs(max((bpy.data.objects['Cube'].matrix_world @ v.co).length for v in %s.verts if v.select) - 1.7320508) > 0.05" % BM)
            await pg.mouse.move(xy[0], xy[1]); await pg.keyboard.press('i')
            await pg.mouse.down(); await pg.mouse.move(xy[0] + 40, xy[1], steps=6); await pg.mouse.up()
            inset = await until_b(b1, "len(%s.faces) == %d + 8" % (BM, f0))
            a0 = b1.ev("round(sum(f.calc_area() for f in %s.faces if f.select), 4)" % BM)
            adj = await until(pg, "!!document.querySelector('.obj-m3d[data-id=\"%s\"] .ble-adjust input[aria-label=\"Thickness\"]')" % w1)
            if adj:
                await pg.fill('.obj-m3d[data-id="%s"] .ble-adjust input[aria-label="Thickness"]' % w1, '0.05'); await pg.press('.obj-m3d[data-id="%s"] .ble-adjust input[aria-label="Thickness"]' % w1, 'Enter')
            a1 = None
            for _ in range(60):
                a1 = b1.ev("round(sum(f.calc_area() for f in %s.faces if f.select), 4)" % BM)
                if a1 != a0: break
                await pg.wait_for_timeout(100)
            adjusted = adj and a1 is not None and a1 != a0 and b1.ev("len(%s.faces)" % BM) == f0 + 8
            print('Edit Mode:', edit, '| faces:', fm, '| click chose one face:', one, '| E pulled it out:', pulled, '| I inset:', inset, '| thickness changed afterwards:', adjusted, a0, '→', a1)
            must['Edit Mode: choose, extrude, inset'] = edit and fm and one and pulled and inset and adjusted
            # loop cut: Ctrl + R, then click an edge the window sees (found with the window's own camera)
            d = await pg.evaluate("__csBlender.drawn('%s')" % w1); cv = await pg.evaluate("__csBlender.canvas('%s')" % w1)
            b1.ex("import json\nP = A._Pix({'w': %f, 'h': %f, 'cam': json.loads(%r)})\nbm = %s\nob = bpy.data.objects['Cube']\nbvh = A.BVHTree.FromBMesh(bm)\nmi = ob.matrix_world.inverted()\nE = None\nfor e in bm.edges:\n    m = ob.matrix_world @ ((e.verts[0].co + e.verts[1].co) / 2)\n    p = P.px(m)\n    if p and 40 < p[0] < %f - 40 and 70 < p[1] < %f - 40 and P.visible(bvh, mi, m):\n        E = [p[0], p[1]]\n        break" % (cv['w'], cv['h'], json.dumps(d['req']['cam']), BM, cv['w'], cv['h']))
            ep = b1.ev("E"); f1 = b1.ev("len(%s.faces)" % BM)
            if not ep: print('   no visible edge found:', b1.ev("[len(bm.edges), sum(1 for e in bm.edges if P.px(ob.matrix_world @ ((e.verts[0].co + e.verts[1].co) / 2)))]"), d['req'], cv)
            await pg.mouse.move(cv['x'] + ep[0], cv['y'] + ep[1]); await pg.keyboard.press('Control+r')
            await until(pg, "__csBlender.tool('%s') === 'loopcut'" % w1)
            await pg.mouse.click(cv['x'] + ep[0], cv['y'] + ep[1])
            cut = await until_b(b1, "len(%s.faces) > %d" % (BM, f1))
            if not cut: print('   loop cut: tool', await pg.evaluate("__csBlender.tool('%s')" % w1), '| toast:', await pg.evaluate("(document.querySelector('#toast') || {}).innerText || ''"), '| edge pixel', ep, '| faces', f1, b1.ev("len(%s.faces)" % BM))
            await pg.mouse.move(cv['x'] + 30, cv['y'] + cv['h'] - 30); await pg.keyboard.press('1'); await pg.keyboard.press('b')
            await pg.mouse.move(cv['x'] + 5, cv['y'] + 60); await pg.mouse.down(); await pg.mouse.move(cv['x'] + cv['w'] - 5, cv['y'] + cv['h'] - 5, steps=6); await pg.mouse.up()
            boxed = await until_b(b1, "tuple(bpy.context.tool_settings.mesh_select_mode)[0] and sum(v.select for v in %s.verts) >= 6" % BM)
            nv, tv = b1.ev("sum(v.select for v in %s.verts)" % BM), b1.ev("len(%s.verts)" % BM)
            await shot(pg, 'bl38_6_edit.png')
            await pg.keyboard.press('Tab')
            back = await until_b(b1, "bpy.context.mode == 'OBJECT'") and await until(pg, "(() => { const r = document.querySelector('.obj-m3d[data-id=\"%s\"] .bl-edit'); return r && r.hidden; })()" % w1)
            print('Ctrl + R loop cut:', cut, '| B box chose the visible points:', boxed, nv, 'of', tv, '| Tab back to Object Mode:', back)
            must['Edit Mode: loop cut, box, back'] = cut and boxed and nv < tv and back
            # Blender's menus: Add → Mesh → Monkey
            await pg.click('.obj-m3d[data-id="%s"] .bl-tools .bl-txt:has-text("Menus")' % w1)
            await pg.hover('.menu button:has-text("Add")'); await pg.wait_for_timeout(300)
            await pg.hover('.menu.sub button:has-text("Mesh")'); await pg.wait_for_timeout(300)
            await pg.click('.menu.sub button:has-text("Monkey")')
            monkey = await until_b(b1, "any(o.type == 'MESH' and o.data.vertices and len(o.data.vertices) == 507 for o in bpy.data.objects)")
            print('Blender’s menus: Add → Mesh → Monkey:', monkey)
            must['Blender’s menus'] = monkey
            # lists in Blender's panels: Add Vertex Group, rename it
            b1.ex("[o.select_set(False) for o in bpy.data.objects]; c = bpy.data.objects['Cube']; c.select_set(True); bpy.context.view_layer.objects.active = c")
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Blender’s panels"]' % w1)
            P = '.obj-m3d[data-id="%s"] .blp' % w1
            await until(pg, "(() => { const p = document.querySelector('%s'); return p && !p.hidden && /Cube/.test(p.innerText); })()" % P, 15)
            await pg.click(P + ' .blp-tab:has-text("Mesh")')
            await until(pg, "[...document.querySelectorAll('%s .blp-btn')].some(b => /Add Vertex Group/.test(b.textContent))" % P, 10)
            await pg.click(P + ' .blp-btn:has-text("Add Vertex Group")')
            vg = await until_b(b1, "len(bpy.data.objects['Cube'].vertex_groups) == 1")
            await until(pg, "[...document.querySelectorAll('%s .blp-lrow')].some(r => r.textContent === 'Group')" % P, 10); await pg.wait_for_timeout(600)
            await pg.dblclick(P + ' .blp-lrow:has-text("Group")')
            await until(pg, "document.activeElement && document.activeElement.closest && !!document.activeElement.closest('.blp-lrow')", 5)
            await pg.keyboard.press('Control+A'); await pg.keyboard.type('Arm'); await pg.keyboard.press('Enter')
            ren = await until_b(b1, "[g.name for g in bpy.data.objects['Cube'].vertex_groups] == ['Arm']")
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Blender’s panels"]' % w1)
            print('a list in Blender’s panels: vertex group added:', vg, '| renamed:', ren)
            must['lists in the panels'] = vg and ren
            # Blender draws the window even when its own 3D View doesn't redraw (minimised): its draw handler taken away
            b1.ex("bpy.types.SpaceView3D.draw_handler_remove(A._portal_handle, 'WINDOW'); A._portal_handle = None")
            n2 = (await pg.evaluate("__csBlender.portal('%s')" % w1) or {}).get('n', 0)
            box = await (await pg.query_selector('.obj-m3d[data-id="%s"] canvas.v3-canvas' % w1)).bounding_box()
            await pg.mouse.move(box['x'] + box['width'] * 0.6, box['y'] + box['height'] * 0.75); await pg.mouse.down(); await pg.mouse.move(box['x'] + box['width'] * 0.6 + 80, box['y'] + box['height'] * 0.7, steps=6); await pg.mouse.up()
            nomin = await until(pg, "(() => { const p = __csBlender.portal('%s'); return p && p.n > %d; })()" % (w1, n2), 15)
            if not nomin: print('   minimised: tool', await pg.evaluate("__csBlender.tool('%s')" % w1), '| drawn', await pg.evaluate("__csBlender.drawn('%s')" % w1), '| n before', n2)
            b1.ex("A._portal_handle = bpy.types.SpaceView3D.draw_handler_add(A._portal_draw, (), 'WINDOW', 'POST_PIXEL')")
            print('pictures without Blender’s own redraw (like minimised):', nomin)
            must['drawing while minimised'] = nomin

            # 7. another page: a window for the same Blender (Werkstatt); back to the first page: both still show it
            await pg.click('#tree .t-row:has-text("Notizen")'); await pg.wait_for_timeout(800)
            await pg.click('.rtab:has-text("Blender")'); await pg.wait_for_timeout(200)
            await pg.click('.ribbon button.tb:has-text("Blender window")'); await pg.click('.menu button:has-text("Werkstatt.blend")')
            await until(pg, WINS + ".length === 1")
            w3 = (await pg.evaluate(WINS))[0]
            p2 = await until(pg, "(() => { const w = __csBlender.which('%s'); return w && w.file === 'Werkstatt.blend' && !!__csBlender.portal('%s'); })()" % (w3, w3), 20)
            await pg.click('#tree .t-row:has-text("Werkstatt")'); await pg.wait_for_timeout(800)
            back = await until(pg, "!!__csBlender.portal('%s') && !!__csBlender.portal('%s')" % (w1, w2), 20)
            print('a window on another page for the same Blender:', p2, '| back on the first page, both windows show Blender:', back)
            must['windows on different pages'] = p2 and back

            # 8. Which Blender: the second window moves to Werkstatt and back to Motor
            await pg.click('.obj-m3d[data-id="%s"] .bl-which' % w2); await pg.click('.menu button:has-text("Werkstatt.blend")')
            moved = await until(pg, "(() => { const w = __csBlender.which('%s'); return w && w.file === 'Werkstatt.blend' && __csBlender.src('%s').file === 'Werkstatt.blend'; })()" % (w2, w2))
            await pg.click('.obj-m3d[data-id="%s"] .bl-which' % w2); await pg.click('.menu button:has-text("Motor.blend")')
            moved2 = await until(pg, "(() => { const w = __csBlender.which('%s'); return w && w.file === 'Motor.blend' && !!__csBlender.portal('%s'); })()" % (w2, w2), 20)
            print('Which Blender: to Werkstatt:', moved, '| back to Motor:', moved2)
            must['Which Blender'] = moved and moved2

            # 9. Save As in Blender: the window keeps showing that Blender under the new name
            b2.ex("bpy.ops.wm.save_as_mainfile(filepath=%r)" % os.path.join(tmp, 'Motor2.blend'))
            saved = await until(pg, "(() => { const w = __csBlender.which('%s'); return w && w.file === 'Motor2.blend' && __csBlender.src('%s').file === 'Motor2.blend'; })()" % (w2, w2), 15)
            print('Save As in Blender: the window follows:', saved)
            must['Save As'] = saved

            # 10. one Blender closed: its window says so, the other window keeps Blender's picture
            b2.stop()
            gone = await until(pg, "/isn’t open in Blender/.test(document.querySelector('.obj-m3d[data-id=\"%s\"] .bl-st').innerText)" % w2, 15)
            kept = await until(pg, "(() => { const e = document.querySelector('.obj-m3d[data-id=\"%s\"]'); const i = e.querySelector('.w3-fallback'); return e.querySelector('canvas.v3-canvas').hidden && !i.hidden && !!i.getAttribute('src'); })()" % w2, 10)
            await pg.click('.rtab:has-text("View")'); await pg.click('.ribbon button[aria-label="Fit everything"]'); await pg.wait_for_timeout(800)
            n1 = (await pg.evaluate("__csBlender.portal('%s')" % w1) or {}).get('n', 0)
            box = await (await pg.query_selector('.obj-m3d[data-id="%s"] canvas.v3-canvas' % w1)).bounding_box()
            cx, cy = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2 + 40
            await pg.mouse.move(cx, cy); await pg.mouse.down(); await pg.mouse.move(cx - 100, cy, steps=6); await pg.mouse.up()
            still = await until(pg, "(() => { const p = __csBlender.portal('%s'); return p && p.n > %d; })()" % (w1, n1), 15)
            await shot(pg, 'bl38_3_one_closed.png')
            # 11. a Blender with an older add-on (installed like a user does): the app updates it with one click
            old = os.path.join(tmp, 'cortex_scribe_link.zip')
            src = (ROOT / 'blender-addon/cortex_scribe_link/__init__.py').read_text()
            with zipfile.ZipFile(old, 'w') as z:
                z.writestr('cortex_scribe_link/__init__.py', re.sub(r'"version": \(\d+, \d+, \d+\)', '"version": (1, 2, 9)', src))
                z.writestr('cortex_scribe_link/blender_manifest.toml', (ROOT / 'blender-addon/cortex_scribe_link/blender_manifest.toml').read_text())
            b3 = Blender().start('werkstatt', os.path.join(tmp, 'Alt.blend'), addon_zip=old)
            seen = await until(pg, "__csBlender.links().some(l => l.file === 'Alt.blend' && l.addon === '1.2.9')", 40)
            await pg.click('.rtab:has-text("Blender")'); await pg.wait_for_timeout(300)
            offer = await until(pg, "[...document.querySelectorAll('.ribbon button.tb')].some(b => b.textContent.includes('Update add-on'))")
            if offer: await pg.click('.ribbon button.tb:has-text("Update add-on")')
            updated = await until(pg, "__csBlender.links().some(l => l.file === 'Alt.blend' && l.addon === '1.3.0' && l.state === 'on')", 40)
            inb = b3.ev("list(__import__('sys').modules['cortex_scribe_link'].bl_info['version'])")
            b3.stop()
            print('an older add-on (1.2.9): the app offers Update:', seen and offer, '| Blender switched to', inb, '| connected again:', updated)
            must['one-click add-on update'] = seen and offer and updated and inb == [1, 3, 0]
            print('Motor closed: its window says so:', gone, await pg.evaluate("document.querySelector('.obj-m3d[data-id=\"%s\"] .bl-st').innerText" % w2), '| shows its saved picture:', kept, '| Werkstatt keeps going:', still)
            must['one Blender closed'] = gone and kept and still
            await br.close()
    finally:
        b1.stop(); b2.stop()
    errs += ['check failed: ' + k for k, v in must.items() if not v]
    print('ERRORS', errs)

asyncio.run(main())
