# Deleting recordings and blocks for good. Browser version: recordings, screenshots and sound recordings kept in this
# browser (IndexedDB) are deleted from Recordings and files (one, then several ticked at once with Delete chosen), the
# file itself goes, a window on this page that showed one goes back to its live view, a window on another page lets go
# of it when that page is opened, deleted ones never come back into the library, and a window's Recordings folder can
# delete too. Saved blocks: Delete on a row, Delete in the right-click menu, Choose blocks to delete → Delete chosen
# (the Paste button lets go of a deleted block). Desktop app (mock_desk.js): the file in the media folder is deleted
# (file_del).
import os, pathlib, json, asyncio
HERE = os.path.dirname(os.path.abspath(__file__)); os.chdir(HERE)
ROOT = pathlib.Path(HERE).parent
APP = ROOT.joinpath('inkling.html').as_uri()
from playwright.async_api import async_playwright

P = lambda **k: dict({'rot': [0, 0, 0], 'scale': [1, 1, 1], 'metal': 0, 'rough': 0.5, 'opacity': 1}, **k)
SCENE = {'parts': [P(type='box', size=[1, 1, 1], pos=[0, 0.5, 0], color='#1c5bcb')]}
PIX = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='

def seed(desk):
    src = (lambda k: 'inkf:' + k + '.webm') if desk else (lambda k: 'idb:' + k)
    items = [
        {'id': 'v1', 'kind': 'video', 'src': src('mdA'), 'name': 'Aufnahme Zelle', 'win': 'w1', 'winName': 'Zelle', 'page': 'p1', 'created': 1},
        {'id': 's1', 'kind': 'shot', 'src': src('mdB'), 'name': 'Bild Motor', 'win': 'w2', 'winName': 'Motor', 'page': 'p2', 'created': 2},
        {'id': 'a1', 'kind': 'audio', 'src': src('mdC'), 'name': 'Bio Stunde', 'page': 'p1', 'created': 3, 'dur': 4000},
        {'id': 'v2', 'kind': 'video', 'src': src('mdD'), 'name': 'Aufnahme zwei', 'win': 'w1', 'winName': 'Zelle', 'page': 'p1', 'created': 4},
        {'id': 'f1', 'kind': 'file', 'src': src('mdE'), 'fileType': 'video', 'name': 'Video Datei', 'win': 'w1', 'winName': 'Zelle', 'page': 'p1', 'created': 5}]
    win = lambda id, name, extra: dict({'id': id, 't': 'm3d', 'name': name, 'scene': SCENE, 'x': 80, 'y': 80, 'w': 320, 'h': 240, 'z': 1, 'u': 1, 'lay': 'front', 'sh': 0, 'src': PIX}, **extra)
    blocks = [{'id': 'b%d' % i, 'kind': 'text', 'cat': 'text', 'name': n, 'info': 'Text', 'created': i} for i, n in enumerate(['Formel', 'Definition', 'Merksatz', 'Tabelle Kopf'])]
    js = """(async () => { try { localStorage.length; } catch { return; }      // frames without storage (sandboxed) are left alone
  localStorage.setItem('inkling:pref:theme', JSON.stringify('light')); localStorage.setItem('inkling:pref:intro', 'false');
  const pre = %s ? 'deskfs:data/' : 'inkling:data:';      // the desktop app keeps its data as files (mock_desk.js)
  if (localStorage.getItem(pre + 'tree')) return;
  const t = 1, put = (k, v) => localStorage.setItem(pre + k, JSON.stringify(v));
  put('tree', { v: 2, nodes: { nb: { id: 'nb', type: 'folder', name: 'Schule', parent: null, order: 1, created: t, updated: t },
    p1: { id: 'p1', type: 'note', name: 'Zellen', parent: 'nb', kind: 'board', order: 2, created: t, updated: t },
    p2: { id: 'p2', type: 'note', name: 'Motor', parent: 'nb', kind: 'board', order: 3, created: t, updated: t } } });
  const doc = (objs) => ({ v: 2, kind: 'board', bg: 'dots', margin: false, flows: [], fu: [], ink: {}, mu: t, objs });
  put('note_p1', doc({ w1: %s }));
  put('note_p2', doc({ w2: %s }));
  put('media', { items: %s });
  put('blocks', { items: %s, folders: [] });
  for (const b of %s) put('block_' + b.id, { kind: 'text', html: '<p>' + b.name + '</p>' });
  localStorage.setItem('inkling:pref:pasteArm', JSON.stringify({ type: 'block', id: 'b2', name: 'Merksatz' }));
  localStorage.setItem('inkling:pref:last', JSON.stringify('p1'));
  const blob = new Blob([new Uint8Array(2000)], { type: 'video/webm' });
  if (%s) { for (const k of ['mdA', 'mdB', 'mdC', 'mdD', 'mdE']) localStorage.setItem('deskfs:media/' + k + '.webm', btoa('x'.repeat(100))); return; }
  const db = await new Promise((res, rej) => { const r = indexedDB.open('inkling-media', 1); r.onupgradeneeded = () => r.result.createObjectStore('m'); r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
  await new Promise((res) => { const tx = db.transaction('m', 'readwrite'); for (const k of ['mdA', 'mdB', 'mdC', 'mdD', 'mdE']) tx.objectStore('m').put(blob, k); tx.oncomplete = res; });
  db.close();
})();""" % ('true' if desk else 'false', json.dumps(win('w1', 'Zelle', {'rec': src('mdA'), 'recId': 'v1', 'disp': 'video', 'vmode': 'video'})),
           json.dumps(win('w2', 'Motor', {'shot': src('mdB'), 'disp': 'img'})), json.dumps(items), json.dumps(blocks), json.dumps(blocks), 'true' if desk else 'false')
    return js

IDB = """(async () => { const db = await new Promise((res) => { const r = indexedDB.open('inkling-media', 1); r.onsuccess = () => res(r.result); });
  const keys = await new Promise((res) => { const rq = db.transaction('m').objectStore('m').getAllKeys(); rq.onsuccess = () => res(rq.result); }); db.close(); return keys.sort(); })()"""
DOC = "(k) => { const d = JSON.parse(localStorage.getItem('inkling:data:note_' + k)); return Object.values(d.objs).filter(o => !o.del).map(o => [o.id, o.disp || 'live', o.rec || null, o.shot || null]); }"
LIB = "() => (JSON.parse(localStorage.getItem('inkling:data:media') || '{}').items || []).map(x => x.id).sort()"
ROWS = "() => [...document.querySelectorAll('.modal .mrow')].map(r => r.dataset.id).sort()"


async def yes(pg):      # the newest dialog's red button (the question "Delete … for good?")
    await pg.locator('.modal').last.locator('.btn.danger').click(); await pg.wait_for_timeout(1300)      # pages save 0.8 s after a change


async def main():
    errs, must = [], {}
    async with async_playwright() as p:
        b = await p.chromium.launch()
        # ---------------- the browser version ----------------
        ctx = await b.new_context(viewport={'width': 1400, 'height': 900}, color_scheme='light')
        local_three = ROOT / 'node_modules/three/build/three.min.js'
        if local_three.exists(): await ctx.route('**/three.min.js', lambda route: route.fulfill(path=str(local_three), content_type='application/javascript'))
        await ctx.add_init_script(seed(False))
        pg = await ctx.new_page(); pg.on('pageerror', lambda e: errs.append(str(e)))
        await pg.goto(APP); await pg.wait_for_timeout(1500)
        print('files at the start:', await pg.evaluate(IDB), '| page:', await pg.evaluate(DOC, 'p1'))

        # 1. one recording: Delete → asks → the file goes, the window here goes back to live
        await pg.click('#libraryBtn'); await pg.wait_for_timeout(400)
        rows = await pg.evaluate(ROWS)
        await pg.click('.modal .mrow[data-id="v1"] button:has-text("Delete")')
        ask = await pg.locator('.modal').last.inner_text()
        await yes(pg)
        files = await pg.evaluate(IDB); lib = await pg.evaluate(LIB); d1 = await pg.evaluate(DOC, 'p1')
        print('library rows:', rows, '| asked:', 'for good' in ask and 'can’t be brought back' in ask, '| files now:', files, '| library:', lib, '| window:', d1)
        must['delete one recording'] = rows == ['a1', 'f1', 's1', 'v1', 'v2'] and 'for good' in ask and files == ['mdB', 'mdC', 'mdD', 'mdE'] and 'v1' not in lib and d1[0][1] == 'live' and d1[0][2] is None

        # 2. several at once: tick the screenshot (shown on the other page) and the sound recording → Delete chosen (2)
        await pg.check('.modal .mrow[data-id="s1"] input.mpick'); await pg.check('.modal .mrow[data-id="a1"] input.mpick')
        label = await pg.inner_text('.modal .mpick-bar .btn.danger')
        await pg.click('.modal .mpick-bar .btn.danger'); ask2 = await pg.locator('.modal').last.inner_text()
        await yes(pg)
        files = await pg.evaluate(IDB); rows = await pg.evaluate(ROWS)
        print('ticked:', label, '| asked about the sound recording:', 'sound recording' in ask2, '| files now:', files, '| rows:', rows)
        must['delete several'] = label == 'Delete chosen (2)' and 'sound recording' in ask2 and files == ['mdD', 'mdE'] and rows == ['f1', 'v2']

        # 3. Choose all / Choose none
        await pg.click('.modal .mpick-bar button:has-text("Choose all")')
        alln = await pg.inner_text('.modal .mpick-bar .btn.danger')
        await pg.click('.modal .mpick-bar button:has-text("Choose none")')
        none = await pg.evaluate("document.querySelector('.modal .mpick-bar .btn.danger').disabled")
        print('choose all:', alln, '| choose none → nothing to delete:', none)
        must['choose all and none'] = alln == 'Delete chosen (2)' and none
        await pg.keyboard.press('Escape'); await pg.wait_for_timeout(200)

        # 4. the other page: its window lets go of the deleted screenshot when the page opens
        before = await pg.evaluate(DOC, 'p2')
        await pg.click('#tree .t-row:has-text("Motor")'); await pg.wait_for_timeout(1200)
        after = await pg.evaluate(DOC, 'p2')
        print('other page, before:', before, '→ after opening it:', after)
        must['other pages let go'] = before[0][1] == 'img' and after[0][1] == 'live' and after[0][3] is None

        # 5. deleted ones don't come back, and a window's own Recordings folder can delete too
        await pg.click('#tree .t-row:has-text("Zellen")'); await pg.wait_for_timeout(1200)
        await pg.click('#libraryBtn'); await pg.wait_for_timeout(400)
        back = await pg.evaluate(ROWS); await pg.keyboard.press('Escape'); await pg.wait_for_timeout(200)
        box = await (await pg.query_selector('.obj-m3d .w3-body')).bounding_box()
        await pg.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2, button='right'); await pg.wait_for_timeout(200)
        await pg.hover('.menu button:has-text("Recording")'); await pg.wait_for_timeout(250); await pg.click('.menu button:has-text("Recordings folder")'); await pg.wait_for_timeout(400)
        mine = await pg.evaluate("[...document.querySelectorAll('.modal .mlist')][0] ? [...[...document.querySelectorAll('.modal .mlist')][0].querySelectorAll('.mrow')].map(r => r.dataset.id) : []")
        await pg.click('.modal .mrow[data-id="v2"] button:has-text("Delete")'); await yes(pg)
        files = await pg.evaluate(IDB); mine2 = await pg.evaluate("[...[...document.querySelectorAll('.modal .mlist')][0].querySelectorAll('.mrow')].map(r => r.dataset.id)")
        print('library after a reopen:', back, '| window folder:', mine, '→', mine2, '| files:', files)
        must['no coming back; window folder'] = back == ['f1', 'v2'] and set(mine) == {'v2', 'f1'} and mine2 == ['f1'] and files == ['mdE']
        await pg.keyboard.press('Escape'); await pg.wait_for_timeout(200)

        # 6. blocks: Delete on a row, Delete from the right-click menu, Choose blocks to delete → Delete chosen
        BL = "() => (JSON.parse(localStorage.getItem('inkling:data:blocks') || '{}').items || []).map(x => x.name).sort()"
        BK = "() => Object.keys(localStorage).filter(k => k.startsWith('inkling:data:block_')).sort()"
        await pg.click('#blocksBtn'); await pg.wait_for_timeout(500)
        await pg.click('.modal .mrow:has-text("Formel") button:has-text("Delete")'); await yes(pg)
        one = await pg.evaluate(BL)
        await pg.click('.modal .blk-tile:has-text("Definition")', button='right'); await pg.click('.menu button:has-text("Delete “Definition”")')
        await yes(pg)
        two = await pg.evaluate(BL)
        await pg.click('.modal .blk-choose'); await pg.wait_for_timeout(200)
        await pg.check('.modal .mrow:has-text("Merksatz") input.mpick'); await pg.check('.modal .mrow:has-text("Tabelle Kopf") input.mpick')
        lbl = await pg.inner_text('.modal .blk-pickbar .btn.danger')
        await pg.click('.modal .blk-pickbar .btn.danger'); await yes(pg)
        left, keys, arm = await pg.evaluate(BL), await pg.evaluate(BK), await pg.evaluate("localStorage.getItem('inkling:pref:pasteArm')")
        print('blocks: after one Delete:', one, '| after the menu:', two, '| chosen:', lbl, '→', left, '| block data left:', keys, '| Paste button:', arm)
        must['delete blocks'] = one == ['Definition', 'Merksatz', 'Tabelle Kopf'] and two == ['Merksatz', 'Tabelle Kopf'] and lbl == 'Delete chosen (2)' and left == [] and keys == [] and arm == 'null'
        await ctx.close()

        # ---------------- the desktop app (stand-in): the media folder's file goes ----------------
        ctx = await b.new_context(viewport={'width': 1400, 'height': 900}, color_scheme='light')
        if local_three.exists(): await ctx.route('**/three.min.js', lambda route: route.fulfill(path=str(local_three), content_type='application/javascript'))
        await ctx.add_init_script(open('mock_desk.js').read()); await ctx.add_init_script(seed(True))
        pg = await ctx.new_page(); pg.on('pageerror', lambda e: errs.append('desk: ' + str(e)))
        await pg.goto(APP); await pg.wait_for_timeout(1500)
        DF = "() => Object.keys(localStorage).filter(k => k.startsWith('deskfs:media/')).map(k => k.slice(13)).sort()"
        f0 = await pg.evaluate(DF)
        await pg.click('#libraryBtn'); await pg.wait_for_timeout(400)
        await pg.click('.modal .mrow[data-id="v1"] button:has-text("Delete")'); await yes(pg)
        f1 = await pg.evaluate(DF); calls = await pg.evaluate("__desk.calls.filter(c => (c.cmd || c[0] || c) === 'file_del' || JSON.stringify(c).includes('file_del')).length")
        print('desktop media folder:', f0, '→', f1, '| file_del calls:', calls)
        must['desktop deletes the file'] = 'mdA.webm' in f0 and 'mdA.webm' not in f1 and len(f1) == 4
        await ctx.close()
        await b.close()
    errs += ['check failed: ' + k for k, v in must.items() if not v]
    print('ERRORS', errs)

asyncio.run(main())
