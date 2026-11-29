# The Blender portal and several Blenders: two real Blenders with their windows (Blender's own drawing, under
# xvfb-run, tests/blender_ui_host.py) and Cortex Scribe in the browser. Checks: the second Blender takes the next
# port and both are found; a new Blender window asks which Blender; each window shows Blender's own picture (its
# grey background, grid and outlines), not the copy; turning the window gets a new picture from Blender; choosing an
# object in Blender shows its orange outline in the picture; a window looking through Blender's camera; X-ray; the
# expanded view; a screenshot of the window is Blender's picture; windows on different pages show the same Blender;
# Which Blender moves a window to the other Blender; Save As in Blender keeps the windows; one Blender closed: its
# window says so and the other keeps going.
# Needs Blender (the program, 4.0 or newer) and xvfb-run; without them the test says SKIPPED.
import os, sys, json, asyncio, subprocess, pathlib, threading, queue, tempfile, re, shutil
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
    def start(self, scene, file):
        env = dict(os.environ, CS_BLENDER_PORT=str(PORT), CS_BLENDER_CODE=CODE, HOME=HOME, CS_SCENE=scene, CS_FILE=file)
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
            print('Motor closed: its window says so:', gone, await pg.evaluate("document.querySelector('.obj-m3d[data-id=\"%s\"] .bl-st').innerText" % w2), '| shows its saved picture:', kept, '| Werkstatt keeps going:', still)
            must['one Blender closed'] = gone and kept and still
            await br.close()
    finally:
        b1.stop(); b2.stop()
    errs += ['check failed: ' + k for k, v in must.items() if not v]
    print('ERRORS', errs)

asyncio.run(main())
