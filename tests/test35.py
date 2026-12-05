# Blender link: a real Blender (the bpy module, run by tests/blender_host.py with the add-on from blender-addon/)
# and Cortex Scribe in the browser. Checks: the Blender tab (wrong code, right code), a Blender window with Blender's
# objects and colours, Blender → page (an object moved in Blender moves here), choosing objects by clicking (and
# Shift + click), the Move / Size tools (G, S) changing Blender, adding, colouring, duplicating and deleting objects,
# a window looking through Blender's camera (turning it moves the camera in Blender), a camera-angle window and
# X-ray / arranging like any 3D window, the animation (play, frame), following Blender's view, rendering a picture
# onto the page, sending a Cortex Scribe 3D model to Blender, the AI's Blender script (shown, then run), the page
# reloaded (connects again by itself), Blender closed and opened again, the add-on downloaded from the app and
# installed into Blender, and a web page from elsewhere refused by the add-on.
# Needs a Python with Blender's bpy module: CS_BPY_PYTHON=/path/to/python (pip install bpy==5.3.0 with Python 3.13).
# Without it the test says SKIPPED.
import os, sys, json, asyncio, subprocess, pathlib, threading, queue, tempfile, zipfile, socket, base64, re
HERE = os.path.dirname(os.path.abspath(__file__)); os.chdir(HERE)
ROOT = pathlib.Path(HERE).parent
APP = ROOT.joinpath('inkling.html').as_uri()
PORT, CODE = 3485, '482913'


def find_bpy():
    for py in [os.environ.get('CS_BPY_PYTHON'), sys.executable]:
        if py and subprocess.run([py, '-c', 'import bpy'], capture_output=True).returncode == 0:
            return py
    return None


BPY = find_bpy()
if not BPY:
    print("SKIPPED: no Python with Blender's bpy module (set CS_BPY_PYTHON; pip install bpy==5.3.0 with Python 3.13)")
    print('ERRORS []')
    sys.exit(0)
from playwright.async_api import async_playwright  # noqa: E402

HOME = tempfile.mkdtemp()


class Blender:
    def start(self):
        env = dict(os.environ, CS_BLENDER_PORT=str(PORT), CS_BLENDER_CODE=CODE, HOME=HOME)
        self.p = subprocess.Popen([BPY, os.path.join(HERE, 'blender_host.py')], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.res, self.log = queue.Queue(), []
        ready = threading.Event()

        def read():
            for line in self.p.stdout:
                if line.startswith('RESULT '): self.res.put(json.loads(line[7:]))
                else:
                    self.log.append(line.rstrip())
                    if line.startswith('READY'): ready.set()
        threading.Thread(target=read, daemon=True).start()
        if not ready.wait(60): raise RuntimeError('Blender did not start: ' + '\n'.join(self.log[-20:]))
        return self

    def ask(self, c):
        self.p.stdin.write(json.dumps(c) + '\n'); self.p.stdin.flush()
        r = self.res.get(timeout=30)
        if not r['ok']: raise RuntimeError('in Blender: ' + r['err'])
        return r.get('v')

    def ev(self, expr): return self.ask({'eval': expr})
    def ex(self, code): return self.ask({'exec': code})
    def stop(self): self.p.kill(); self.p.wait()


async def until(pg, js, secs=10):
    for _ in range(int(secs * 10)):
        try:
            if await pg.evaluate(js): return True
        except Exception: pass
        await pg.wait_for_timeout(100)
    return False


async def fit(pg):        # View → Fit everything, then back to the Blender tab (new windows move the board to themselves)
    await pg.click('.rtab:has-text("View")'); await pg.click('.ribbon button[aria-label="Fit everything"]'); await pg.wait_for_timeout(500)
    await pg.click('.rtab:has-text("Blender")'); await pg.wait_for_timeout(200)


async def until_b(bl, expr, secs=8):
    for _ in range(int(secs * 10)):
        if bl.ev(expr): return True
        await asyncio.sleep(0.1)
    return False

SHOTS = os.environ.get('CS_SHOTS')
async def shot(pg, name):
    if SHOTS: await pg.screenshot(path=os.path.join(SHOTS, name))

P = lambda **k: dict({'rot': [0, 0, 0], 'scale': [1, 1, 1], 'metal': 0, 'rough': 0.5, 'opacity': 1}, **k)
STAR = {'parts': [P(type='box', size=[1, 0.4, 0.6], pos=[0, 0.2, 0], color='#1c5bcb', name='Base'), P(type='sphere', r=0.3, pos=[0, 0.7, 0], color='#ffd700', name='Knob')]}
SEED = r"""(() => {
  localStorage.setItem('inkling:pref:blenderPort', '%d'); localStorage.setItem('inkling:pref:theme', JSON.stringify('light')); localStorage.setItem('inkling:pref:intro', 'false');
  if (localStorage.getItem('inkling:data:tree')) return;
  const t = Date.now();
  localStorage.setItem('inkling:data:tree', JSON.stringify({ v: 2, nodes: {
    nb: { id: 'nb', type: 'folder', name: 'Technik', parent: null, order: 1, created: t, updated: t },
    pw: { id: 'pw', type: 'note', name: 'Werkstatt', parent: 'nb', kind: 'board', order: 2, created: t, updated: t } } }));
  localStorage.setItem('inkling:data:note_pw', JSON.stringify({ v: 2, kind: 'board', bg: 'dots', margin: false, flows: [], fu: [], ink: {}, mu: t,
    objs: { o1: { id: 'o1', t: 'm3d', name: 'Lampe', scene: %s, x: 900, y: 80, w: 300, h: 220, z: 1, u: t, lay: 'front', sh: 0 } } }));
  localStorage.setItem('inkling:pref:last', JSON.stringify('pw'));
})();""" % (PORT, json.dumps(STAR))
WIN = "(() => { const el = [...document.querySelectorAll('.obj-m3d')].find(e => e._w3 ? false : false) || [...document.querySelectorAll('.obj-m3d')].find(e => e.querySelector('.bl-bar:not([hidden])') && !e.querySelector('.w3-name').textContent.includes('Top') && !e.querySelector('.w3-name').textContent.includes('Camera') && !e.querySelector('.w3-name').textContent.includes('camera')); return el ? el.dataset.id : null; })()"
SCRIPT = "import bpy\nfor ob in bpy.data.objects:\n    if ob.name == 'Ball':\n        ob.scale = (2, 2, 2)\n"


def sse_openai(text):
    return 'data: ' + json.dumps({'choices': [{'index': 0, 'delta': {'content': text}}]}) + '\n\ndata: ' + json.dumps({'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]}) + '\n\ndata: [DONE]\n\n'
CORS = {'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*'}
asked = []
async def ai(route):
    req = route.request
    if req.method == 'OPTIONS': return await route.fulfill(status=204, headers=CORS)
    if '/models' in req.url: return await route.fulfill(status=200, headers={**CORS, 'content-type': 'application/json'}, body=json.dumps({'data': [{'id': 'gpt-5'}]}))
    body = json.loads(req.post_data or '{}'); txt = json.dumps(body); asked.append(txt)
    out = 'Here is the script:\n```python\n' + SCRIPT + '```' if 'Blender' in txt else 'OK'
    await route.fulfill(status=200, headers={**CORS, 'content-type': 'text/event-stream'}, body=sse_openai(out))


async def main():
    errs, must = [], {}
    bl = Blender().start()
    try:
        # the add-on refuses a web page from elsewhere (only this computer's apps, with the code)
        s = socket.create_connection(('127.0.0.1', PORT)); s.sendall(b'GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: ' + base64.b64encode(b'0123456789abcdef') + b'\r\nSec-WebSocket-Version: 13\r\nOrigin: https://evil.example\r\n\r\n')
        refused = s.recv(200).decode(); s.close()
        print('a web page from elsewhere:', refused.split('\r\n')[0])
        must['other web pages refused'] = '403' in refused

        async with async_playwright() as p:
            # a browser profile on disk, like a real browser (a temporary in-memory profile once lost its storage on a reload under load)
            ctx = await p.chromium.launch_persistent_context(tempfile.mkdtemp(), viewport={'width': 1500, 'height': 950}, color_scheme='light', accept_downloads=True)
            b = ctx
            local_three = ROOT / 'node_modules/three/build/three.min.js'
            if local_three.exists(): await ctx.route('**/three.min.js', lambda route: route.fulfill(path=str(local_three), content_type='application/javascript'))
            await ctx.route(re.compile(r'^https://api\.openai\.com/.*'), ai)
            await ctx.add_init_script(SEED)
            if os.environ.get('CS_DEBUG_STORAGE'):      # log every removal from localStorage, with where it came from
                await ctx.add_init_script("(() => { const S = Storage.prototype, rm = S.removeItem, cl = S.clear; S.removeItem = function (k) { if (/^inkling:(pref|data):/.test(k) && !/^inkling:data:verd_/.test(k)) console.log('STORAGE remove ' + k + ' ' + new Error().stack.split('\\n').slice(1, 4).join(' | ')); return rm.call(this, k); }; S.clear = function () { console.log('STORAGE clear ' + new Error().stack); return cl.call(this); }; addEventListener('pagehide', () => console.log('STORAGE keys at pagehide ' + localStorage.length)); console.log('STORAGE keys at start ' + localStorage.length + ' ' + location.href.slice(-30)); })()")
            pg = ctx.pages[0] if ctx.pages else await ctx.new_page(); pg.on('pageerror', lambda e: errs.append('app: ' + str(e))); pg.on('crash', lambda *_: errs.append('the page crashed'))
            pg.on('console', lambda m: print('CONSOLE', m.text[:300]) if m.type == 'error' or m.text.startswith('STORAGE') else None)
            await pg.goto(APP); await pg.wait_for_timeout(1200)

            # 1. the Blender tab: a wrong code, then the right one
            await pg.click('.rtab:has-text("Blender")'); await pg.wait_for_timeout(200)
            await pg.click('.ribbon button.tb:has-text("Connect")')
            await until(pg, "!!document.querySelector('#blCode')")
            await pg.fill('#blCode', '111111'); await pg.click('.ribbon button.tb:has-text("Connect")')
            wrong = await until(pg, "__csBlender.state === 'code' && /didn’t match/.test(document.querySelector('.ribbon').innerText)")
            await pg.fill('#blCode', CODE); await pg.press('#blCode', 'Enter')
            on = await until(pg, "__csBlender.state === 'on'")
            status = await pg.evaluate("document.querySelector('.bl-rstatus').innerText")
            print('Blender tab: wrong code refused:', wrong, '| connected:', on, '|', status)
            must['connect with the code'] = wrong and on and 'Blender 5.' in status

            # 2. a Blender window with Blender's objects and colours
            await pg.click('.ribbon button.tb:has-text("Blender window")')
            await until(pg, WIN.replace('return el ? el.dataset.id : null', 'return !!el'))
            wid = await pg.evaluate(WIN)
            got = await until(pg, "__csBlender.shown().join() === 'Ball,Cube'")
            names = await pg.evaluate("__csBlender.names()")
            ball = await pg.evaluate("__csBlender.color('Ball')")
            bar = await pg.evaluate("document.querySelector('.obj-m3d[data-id=\"%s\"] .bl-st').innerText" % wid)
            await pg.wait_for_timeout(500); await shot(pg, 'bl_1_window.png')
            print('Blender window:', got, names, '| Ball colour:', ball, '|', bar)
            must['Blender objects and colours'] = got and set(names) >= {'Ball', 'Cube', 'Camera', 'Top', 'Light'} and ball == '#e5383b' and '2 objects' in bar

            # 3. Blender → page: the ball moved in Blender moves here (Blender's x is x here; its z is up, y here)
            bl.ex("bpy.data.objects['Ball'].location = (3.0, 0.0, 1.5)")
            moved = await until(pg, "(() => { const m = __csBlender.m('Ball'); return m && Math.abs(m[12] - 3) < 1e-3 && Math.abs(m[13] - 1.5) < 1e-3 && Math.abs(m[14]) < 1e-3; })()")
            print('moved in Blender → here:', moved)
            must['Blender moves come here'] = moved

            # 4. click to choose (in Blender too), Shift + click for one more, click on nothing to choose nothing
            await pg.wait_for_timeout(400)
            xy = await pg.evaluate("__csBlender.screenOf('%s', 'Ball')" % wid)
            await pg.mouse.click(xy[0], xy[1])
            sel1 = await until_b(bl, "[o.name for o in bpy.context.selected_objects] == ['Ball']")
            xy2 = await pg.evaluate("__csBlender.screenOf('%s', 'Cube')" % wid)
            await pg.keyboard.down('Shift'); await pg.mouse.click(xy2[0], xy2[1]); await pg.keyboard.up('Shift')
            sel2 = await until_b(bl, "sorted(o.name for o in bpy.context.selected_objects) == ['Ball', 'Cube']")
            await pg.mouse.click(xy[0], xy[1])
            sel3 = await until_b(bl, "[o.name for o in bpy.context.selected_objects] == ['Ball'] and bpy.context.view_layer.objects.active.name == 'Ball'")
            print('click chooses in Blender:', sel1, '| Shift + click adds:', sel2, '| click again:', sel3, '| here:', await pg.evaluate("__csBlender.sel()"))
            must['choose by clicking'] = sel1 and sel2 and sel3

            # 5. G (move) and S (size) with the pointer over the window, then drag: Blender follows
            x0 = bl.ev("list(bpy.data.objects['Ball'].location)")
            await pg.mouse.move(xy[0], xy[1]); await pg.keyboard.press('g')
            tool = await pg.evaluate("__csBlender.tool('%s')" % wid)
            await pg.mouse.down(); await pg.mouse.move(xy[0] + 60, xy[1], steps=6); await pg.mouse.move(xy[0] + 120, xy[1], steps=6); await pg.mouse.up()
            mv = await until_b(bl, "bpy.data.objects['Ball'].location.x > %f + 0.3" % x0[0])
            x1 = bl.ev("list(bpy.data.objects['Ball'].location)")
            await pg.wait_for_timeout(500)
            here = await pg.evaluate("__csBlender.m('Ball')")
            same = abs(here[12] - x1[0]) < 1e-3 and abs(here[13] - x1[2]) < 1e-3 and abs(here[14] + x1[1]) < 1e-3
            xy = await pg.evaluate("__csBlender.screenOf('%s', 'Ball')" % wid)
            await pg.mouse.move(xy[0], xy[1]); await pg.keyboard.press('s')
            await pg.mouse.down(); await pg.mouse.move(xy[0], xy[1] - 60, steps=8); await pg.mouse.up()
            big = await until_b(bl, "bpy.data.objects['Ball'].scale.x > 1.15")
            await pg.mouse.move(xy[0], xy[1]); await pg.keyboard.press('Escape')
            print('G:', tool, '| moved in Blender:', mv, x0, '→', x1, '| same here:', same, '| S made it bigger:', big, bl.ev("list(bpy.data.objects['Ball'].scale)"), '| Esc:', await pg.evaluate("__csBlender.tool('%s')" % wid))
            must['move and size tools'] = tool == 'move' and mv and same and big

            # 6. add, colour, duplicate, delete (the bar and the right-click menu)
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Add an object"]' % wid); await pg.click('.menu button:has-text("Monkey")')
            added = await until_b(bl, "'Suzanne' in bpy.data.objects") and await until(pg, "__csBlender.shown().includes('Suzanne')")
            await until(pg, "__csBlender.sel().join() === 'Suzanne'")
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Colour"]' % wid); await pg.click('.pal button[aria-label="#2F855A"]')
            col = await until_b(bl, "A.mat_info(bpy.data.objects['Suzanne'].active_material)['c'] == '#2f855a'") and await until(pg, "__csBlender.color('Suzanne') === '#2f855a'")
            cxy = await pg.evaluate("__csBlender.screenOf('%s', 'Suzanne')" % wid)
            await pg.mouse.click(cxy[0], cxy[1], button='right'); await pg.hover('.menu button:has-text("Chosen:")'); await pg.wait_for_timeout(250); await pg.click('.menu.sub button:has-text("Duplicate (Shift")')
            dup = await until_b(bl, "'Suzanne.001' in bpy.data.objects")
            await until(pg, "__csBlender.sel().join() === 'Suzanne.001'")
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Delete"]' % wid)
            gone = await until_b(bl, "'Suzanne.001' not in bpy.data.objects") and await until(pg, "!__csBlender.names().includes('Suzanne.001')")
            print('added in Blender:', added, '| coloured:', col, '| duplicated:', dup, '| deleted:', gone)
            must['add colour duplicate delete'] = added and col and dup and gone
            await shot(pg, 'bl_2_edited.png')

            # 7. a window looking through Blender's camera "Top"; turning it moves the camera in Blender
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Blender’s cameras"]' % wid); await pg.click('.menu button:has-text("New window: Top")')
            await until(pg, "[...document.querySelectorAll('.obj-m3d')].some(e => e.querySelector('.w3-name').textContent === 'Top')")
            cid = await pg.evaluate("[...document.querySelectorAll('.obj-m3d')].find(e => e.querySelector('.w3-name').textContent === 'Top').dataset.id")
            await pg.wait_for_timeout(600); await shot(pg, 'bl_2b_camera.png')
            eye = await pg.evaluate("__csBlender.eye('%s')" % cid); fov = (await pg.evaluate("__csBlender.cam('%s')" % cid))['fov']
            looks = eye and abs(eye[0]) < 0.2 and abs(eye[1] - 12) < 0.05 and abs(eye[2]) < 0.2 and fov > 10      # straight down: the view keeps a hair off the pole
            box = await (await pg.query_selector('.obj-m3d[data-id="%s"] canvas' % cid)).bounding_box()
            await pg.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2); await pg.mouse.down()
            await pg.mouse.move(box['x'] + box['width'] / 2 + 40, box['y'] + box['height'] / 2 - 70, steps=10); await pg.mouse.up()
            camv = await until_b(bl, "(bpy.data.objects['Top'].location - __import__('mathutils').Vector((0, 0, 12))).length > 1")
            print('camera window: looks from Blender’s camera:', looks, [round(x, 2) for x in eye], 'fov', round(fov, 1), '| turning it moved the camera in Blender:', camv, bl.ev("[round(v, 2) for v in bpy.data.objects['Top'].location]"))
            must['camera window both ways'] = looks and camv
            await fit(pg)

            # 8. like any 3D window: a camera-angle window (a new camera in Blender, looked through), arranging (here only, in ⚙ Settings)
            wxy = await pg.evaluate("__csBlender.screenOf('%s', 'Cube')" % wid)
            await pg.mouse.click(wxy[0] + 150, wxy[1] - 90, button='right'); await pg.click('.menu button:has-text("New camera angle window")')
            ang = await until(pg, "document.querySelectorAll('.obj-m3d').length >= 4") and await until_b(bl, "'Cortex camera' in bpy.data.objects and bpy.data.objects['Cortex camera'].type == 'CAMERA'")
            angw = await until(pg, "[...document.querySelectorAll('.obj-m3d')].some(e => /camera “Cortex camera”/.test((e.querySelector('.bl-st') || {}).innerText || ''))")
            await fit(pg); wxy = await pg.evaluate("__csBlender.screenOf('%s', 'Cube')" % wid)
            await pg.click('.obj-m3d[data-id="%s"] .w3-cog' % wid); await pg.click('.winset .chip:has-text("Exploded")')
            await pg.wait_for_timeout(400)
            off = await pg.evaluate("__csBlender.offset('%s', 'Ball')" % wid)
            stays = bl.ev("list(bpy.data.objects['Ball'].location)") == x1
            menu_ok = await pg.evaluate("1")
            print('camera-angle window: a camera in Blender:', ang, '| the window looks through it:', angw, '| exploded view here:', off, '| Blender unchanged:', stays)
            must['3D window features'] = ang and angw and off and any(abs(v) > 0.05 for v in off) and stays
            await pg.click('.winset .chip:has-text("Together")'); await pg.keyboard.press('Escape'); await pg.mouse.click(30, 900); await pg.wait_for_timeout(200)

            # 9. the animation: the bar's slider and Play
            await shot(pg, 'bl_2c_fit.png')
            await until(pg, "!document.querySelector('.obj-m3d[data-id=\"%s\"] .bl-anim').hidden" % wid)
            await pg.evaluate("(() => { const s = document.querySelector('.obj-m3d[data-id=\"%s\"] .bl-frame'); s.value = 15; s.dispatchEvent(new Event('input')); })()" % wid)
            f15 = await until_b(bl, "bpy.context.scene.frame_current == 15")
            zb = bl.ev("bpy.data.objects['Cube'].matrix_world.translation.z")
            zc = zb > 0.2 and await until(pg, "(() => { const m = __csBlender.m('Cube'); return m && Math.abs(m[13] - %f) < 1e-3; })()" % zb)
            await pg.click('.obj-m3d[data-id="%s"] .bl-anim .bl-b' % wid)
            playing = await until_b(bl, "bpy.context.scene.frame_current != 15 and A.LINK.playing")
            await pg.wait_for_timeout(300)
            await pg.click('.obj-m3d[data-id="%s"] .bl-anim .bl-b' % wid)
            stopped = await until_b(bl, "not A.LINK.playing")
            print('frame 15 in Blender:', f15, '| the cube follows its animation here:', zc, '| play:', playing, '| pause:', stopped)
            must['animation'] = f15 and zc and playing and stopped

            # 10. follow Blender's view (Blender sends its view; turning the window sends it back)
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Follow"]' % wid)
            bl.ex("A.LINK.srv.broadcast({'type': 'view', 'th': 0.5, 'ph': 1.0, 'dist': 9.0, 'tgt': [1.0, 0.5, 0.0]})")
            fol = await until(pg, "(() => { const c = __csBlender.cam('%s'); return c && Math.abs(c.th - 0.5) < 1e-3 && Math.abs(c.dist - 9) < 1e-3; })()" % wid)
            print('follows Blender’s view:', fol)
            must['follow Blender’s view'] = fol
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Follow"]' % wid)

            # 11. render a picture onto the page
            await pg.click('.ribbon button.tb:has-text("Render")'); await pg.click('.menu button:has-text("Quick")')
            rend = await until(pg, "[...document.querySelectorAll('.obj-image img')].some(i => /Render from Blender/.test(i.alt) && i.naturalWidth > 0)", 60)
            print('render on the page:', rend)
            must['render a picture'] = rend

            # 12. a Cortex Scribe 3D model goes to Blender
            await pg.click('.ribbon button.tb:has-text("Send model")'); await pg.click('.menu button:has-text("Lampe")')
            sent = await until_b(bl, "'Base' in bpy.data.objects and 'Knob' in bpy.data.objects and 'Lampe' in bpy.data.collections", 15)
            kn = bl.ev("[round(v, 2) for v in bpy.data.objects['Knob'].matrix_world.translation]") if sent else None
            kc = bl.ev("A.mat_info(bpy.data.objects['Knob'].active_material)['c']") if sent else None
            here = await until(pg, "__csBlender.shown().includes('Knob')")
            print('3D model sent to Blender:', sent, '| Knob at', kn, kc, '| and shows here:', here)
            must['send a model to Blender'] = sent and kn == [0.0, 0.0, 0.7] and kc == '#ffd700' and here

            # 13. the AI writes a Blender script: shown first, then run
            await pg.click('#aiBtn'); await pg.select_option('#aiProv', 'openai'); await pg.fill('#aiKey', 'sk-test-123'); await pg.press('#aiKey', 'Tab'); await pg.wait_for_timeout(500)
            await pg.click('.modal .btn.primary:has-text("Save")'); await pg.wait_for_timeout(300)
            await pg.click('.obj-m3d[data-id="%s"] .w3-btn[title^="Command"]' % wid)
            await pg.fill('.obj-m3d[data-id="%s"] .w3-in' % wid, 'make the ball twice as big'); await pg.press('.obj-m3d[data-id="%s"] .w3-in' % wid, 'Enter')
            shown = await until(pg, "!!document.querySelector('.modal pre.bl-code') && document.querySelector('.modal pre.bl-code').textContent.includes(\"ob.scale = (2, 2, 2)\")", 15)
            prompt_ok = any('make the ball twice as big' in a and '\\"Ball\\" mesh' in a and 'Blender' in a for a in asked)
            await pg.click('.modal button:has-text("Run in Blender")')
            ran = await until_b(bl, "tuple(round(v, 3) for v in bpy.data.objects['Ball'].scale) == (2.0, 2.0, 2.0)")
            print('AI script shown first:', shown, '| the prompt had the scene:', prompt_ok, '| ran in Blender:', ran)
            must['AI Blender script'] = shown and prompt_ok and ran
            await shot(pg, 'bl_3_after.png')

            # 13b. Blender's panels in the window (the bar's button, like N in Blender): Object → location, Modifiers → add one
            # and set its levels, Material → the base colour; each change lands in Blender
            bl.ex("[o.select_set(False) for o in bpy.data.objects]; c = bpy.data.objects['Cube']; c.select_set(True); bpy.context.view_layer.objects.active = c")
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Blender’s panels"]' % wid)
            P = '.obj-m3d[data-id="%s"] .blp' % wid
            pan = await until(pg, "(() => { const p = document.querySelector('%s'); return p && !p.hidden && /Cube/.test(p.querySelector('.blp-head').innerText) && !!p.querySelector('.blp-tab.on'); })()" % P, 15)
            await pg.click(P + ' .blp-tab:has-text("Object")')
            await until(pg, "!!document.querySelector('%s .blp-num[aria-label=\"Location X\"]')" % P)
            await pg.click(P + ' .blp-num[aria-label="Location X"]'); await pg.keyboard.press('Control+A'); await pg.keyboard.type('1.25'); await pg.keyboard.press('Enter')
            locx = await until_b(bl, "abs(bpy.data.objects['Cube'].location.x - 1.25) < 1e-4")
            await pg.click(P + ' .blp-tab:has-text("Modifiers")')
            await until(pg, "!!document.querySelector('%s .blp-btn.blp-opm')" % P)
            await pg.click(P + ' .blp-btn.blp-opm:has-text("Add Modifier")'); await pg.click('.menu button:has-text("Subdivision Surface")')
            modok = await until_b(bl, "any(m.type == 'SUBSURF' for m in bpy.data.objects['Cube'].modifiers)")
            await until(pg, "!!document.querySelector('%s .blp-num[aria-label=\"Levels\"]')" % P)
            await pg.click(P + ' .blp-num[aria-label="Levels"]'); await pg.keyboard.press('Control+A'); await pg.keyboard.type('2'); await pg.keyboard.press('Enter')
            lev = await until_b(bl, "[m.levels for m in bpy.data.objects['Cube'].modifiers if m.type == 'SUBSURF'] == [2]")
            await pg.click(P + ' .blp-tab:has-text("Material")')
            col_ok = await until(pg, "!!document.querySelector('%s input.blp-color[aria-label=\"Base Color\"]')" % P)
            if col_ok:
                await pg.fill(P + ' input.blp-color[aria-label="Base Color"]', '#ff0000')
                await pg.evaluate("document.querySelector('%s input.blp-color[aria-label=\"Base Color\"]').dispatchEvent(new Event('change'))" % P)
            colb = col_ok and await until_b(bl, "[round(x, 2) for x in bpy.data.objects['Cube'].active_material.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value][:3] == [1.0, 0.0, 0.0]")
            await shot(pg, 'bl_3_panels.png')
            await pg.click(P + ' .blp-tab:has-text("Constraints")')
            await until(pg, "!!document.querySelector('%s .blp-btn.blp-opm')" % P)
            await pg.click(P + ' .blp-btn.blp-opm:has-text("Add Object Constraint")'); await pg.click('.menu button:has-text("Copy Location")')
            con = await until_b(bl, "[c.type for c in bpy.data.objects['Cube'].constraints] == ['COPY_LOCATION']")
            await until(pg, "!!document.querySelector('%s select.blp-sel[aria-label=\"Target\"]')" % P)
            await pg.select_option(P + ' select.blp-sel[aria-label="Target"]', 'Ball')
            tgt = await until_b(bl, "bpy.data.objects['Cube'].constraints[0].target == bpy.data.objects['Ball']")
            await pg.click(P + ' .blp-btn.danger:has-text("Delete")')
            gone = await until_b(bl, "len(bpy.data.objects['Cube'].constraints) == 0")
            await pg.click('.obj-m3d[data-id="%s"] .bl-b[title^="Blender’s panels"]' % wid)
            print('Blender’s panels:', pan, '| location in Blender:', locx, '| a modifier added:', modok, '| its levels:', lev, '| the material’s colour:', colb, '| a constraint added, its target, deleted:', con, tgt, gone)
            must['Blender’s panels'] = pan and locx and modok and lev and colb and con and tgt and gone

            # 14. the page reloaded: connects again by itself, and the camera window still looks through "Top"
            keys0 = await pg.evaluate("Object.keys(localStorage).sort()"); url0 = pg.url
            await pg.reload(); await pg.wait_for_timeout(1500)
            back = await until(pg, "__csBlender.state === 'on' && __csBlender.shown().includes('Ball')", 15)
            await pg.wait_for_timeout(800)
            ceye = await pg.evaluate("__csBlender.eye('%s')" % cid); bt = bl.ev("[round(v, 2) for v in A.p3(bpy.data.objects['Top'].location)]")
            ctop = ceye and all(abs(ceye[i] - bt[i]) < 0.05 for i in range(3))
            used = await pg.evaluate("Object.keys(localStorage).reduce((a, k) => a + k.length + (localStorage.getItem(k) || '').length, 0)")
            print('   browser storage used:', round(used / 1e6, 2), 'MB')
            if not back:
                keys1 = await pg.evaluate("Object.keys(localStorage).sort()")
                print('   keys before:', keys0); print('   keys after: ', keys1, '| url same:', url0 == pg.url)
            if not back: print('   state after the reload:', await pg.evaluate("[__csBlender.state, __csBlender.err, document.querySelectorAll('.obj-m3d').length, localStorage.getItem('inkling:pref:blenderCode')]"), bl.log[-6:])
            print('after a reload: connected by itself:', back, '| the camera window still at Blender’s camera:', ctop)
            must['reload'] = back and ctop

            # 15. Blender closed: the window keeps its picture and says so; Blender opened again: it comes back
            await pg.wait_for_timeout(5500)       # the snapshot is taken a few seconds after a change
            bl.stop()
            off = await until(pg, "__csBlender.state === 'nobridge' && /isn’t connected/.test(document.querySelector('.obj-m3d[data-id=\"%s\"] .bl-st').innerText)" % wid)
            pic = await pg.evaluate("(() => { const i = document.querySelector('.obj-m3d[data-id=\"%s\"] .w3-fallback'); return !!i && !i.hidden && !!i.getAttribute('src'); })()" % wid)
            bl = Blender().start()
            again = await until(pg, "__csBlender.state === 'on' && __csBlender.shown().join() === 'Ball,Cube'", 25)
            print('Blender closed: says so:', off, '| shows its last picture:', pic, '| Blender back: connected again:', again)
            must['Blender closed and opened'] = off and pic and again

            # 16. the add-on from the app: a zip that Blender installs
            if not await until(pg, "[...document.querySelectorAll('.ribbon button.tb')].some(b => b.textContent.includes('Get the add-on'))", 10):
                print('   no “Get the add-on”: ribbon says', json.dumps(await pg.evaluate("(document.querySelector('.ribbon') || {}).innerText || null")), '| tab:', await pg.evaluate("localStorage.getItem('inkling:pref:rtab')"), '| crumbs:', json.dumps(await pg.evaluate("document.querySelector('#crumbs').innerText")), '| modal:', await pg.evaluate("!!document.querySelector('.modal')"), '| state:', await pg.evaluate("__csBlender.state"))
                await shot(pg, 'bl_fail_addon.png')
            async with pg.expect_download() as dl:
                await pg.click('.ribbon button.tb:has-text("Get the add-on")')
            path = os.path.join(HOME, 'cortex_scribe_link.zip'); await (await dl.value).save_as(path)
            with zipfile.ZipFile(path) as z:
                listed = sorted(z.namelist()); same = z.read('cortex_scribe_link/__init__.py') == (ROOT / 'blender-addon/cortex_scribe_link/__init__.py').read_bytes()
            inst = subprocess.run([BPY, '-c', "import bpy, sys\nbpy.ops.preferences.addon_install(filepath=sys.argv[1])\nbpy.ops.preferences.addon_enable(module='cortex_scribe_link')\nimport addon_utils\nprint('ENABLED', addon_utils.check('cortex_scribe_link'))", path], capture_output=True, text=True, env=dict(os.environ, HOME=HOME, CS_BLENDER_PORT=str(PORT + 1)))
            ok_inst = 'ENABLED (True, True)' in inst.stdout
            print('add-on download:', listed, '| same as blender-addon/:', same, '| Blender installs and enables it:', ok_inst, (inst.stdout + inst.stderr).strip().splitlines()[-1:])
            must['add-on download installs'] = listed == ['cortex_scribe_link/__init__.py', 'cortex_scribe_link/blender_manifest.toml'] and same and ok_inst
            await b.close()
    finally:
        try: bl.stop()
        except Exception: pass
    errs += ['check failed: ' + k for k, v in must.items() if not v]
    print('ERRORS', errs)

asyncio.run(main())
