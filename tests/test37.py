# The Word link inside the desktop app (no Node.js): the stand-in desktop app (mock_desk.js) plays the app's built-in
# relay (src-tauri/src/wordrelay.rs, tested on its own with `cargo test --lib wordrelay`), and this test plays a Word
# panel by sending its messages as 'word-relay' events and reading what the page sends back (word_relay_send).
# Checks: no certificate yet → Set up Word on the card → the setup modal → the link starts by itself; a panel says
# hello with its document → it is listed → Open it here → the page shows Word's text; typing here goes to the panel;
# the panel's change comes here; the same document in a second Word window takes over (the first is told and closed);
# the panel leaving; the Word setup card (ticks, take the button out of Word).
import os, pathlib, json, asyncio
HERE = os.path.dirname(os.path.abspath(__file__)); os.chdir(HERE)
ROOT = pathlib.Path(HERE).parent
APP = ROOT.joinpath('inkling.html').as_uri()
from playwright.async_api import async_playwright

KEY = 'C:\\Users\\Kawi\\Documents\\Aufsatz.docx'
SETUP = """window.__desk.wordReply = { state: 'nocert', detail: 'Press Set up Word first (once).', mode: 'builtin' };
window.__desk.setupReply = { ok: true, cert: true, button: true };
localStorage.setItem('inkling:pref:theme', JSON.stringify('light')); localStorage.setItem('inkling:pref:intro', 'false');"""


async def until(pg, js, secs=8):
    for _ in range(int(secs * 10)):
        if await pg.evaluate(js): return True
        await pg.wait_for_timeout(100)
    return False

def panel(pg, id, kind, msg=None):
    p = {'id': id, 'kind': kind}
    if kind == 'open': p['origin'] = 'https://localhost:3456'
    if msg is not None: p['data'] = json.dumps(msg)
    return pg.evaluate("(p) => __desk.emit('word-relay', p)", p)

SENT = "(id) => (__desk.relaySent || []).filter(x => x.id === id).map(x => x.msg)"


async def main():
    errs, must = [], {}
    async with async_playwright() as p:
        b = await p.chromium.launch()
        ctx = await b.new_context(viewport={'width': 1400, 'height': 900}, color_scheme='light')
        await ctx.add_init_script(open('mock_desk.js').read()); await ctx.add_init_script(SETUP)
        pg = await ctx.new_page(); pg.on('pageerror', lambda e: errs.append(str(e)))
        await pg.goto(APP); await pg.wait_for_timeout(1200)
        await pg.click('#newNotebook'); await pg.fill('.modal input.field', 'Deutsch'); await pg.keyboard.press('Enter'); await pg.wait_for_timeout(300)
        await pg.keyboard.press('Escape'); await pg.wait_for_timeout(200)

        # 1. no certificate yet: the card says what to do, Set up Word does it, the link starts by itself
        await pg.click('.secnav-item[data-sec="word"]'); await pg.wait_for_timeout(600)
        card = await pg.inner_text('#sxWord')
        ticks = await pg.evaluate("[...document.querySelectorAll('#sxWordSetup .wl-setup li')].map(l => l.className)")
        await pg.click('#sxWord [data-act="wlsetup"]')
        done = await until(pg, "!!document.querySelector('.modal') && document.querySelector('.modal').innerText.includes('Word is set up')")
        said = await pg.inner_text('.modal')
        await pg.click('.modal .btn.primary:has-text("OK")')
        on = await until(pg, "document.querySelector('#sxWord') && document.querySelector('#sxWord').innerText.includes('Connected')")
        starts = await pg.evaluate("__desk.wordStarts.length")
        print('no certificate: card says', 'Set up Word' in card, '| setup ticks:', ticks, '| set up:', done, '| says restart Word:', 'Close Word completely' in said, '| connected:', on, '| starts:', starts)
        must['set up Word'] = 'Set up Word' in card and ticks == ['no', 'no'] and done and 'Close Word completely' in said and on and starts >= 2

        # 2. a Word panel connects and says hello with its document → listed → Open it here
        await panel(pg, 7, 'open')
        await panel(pg, 7, 'msg', {'type': 'hello', 'role': 'word', 'name': 'Aufsatz.docx', 'url': KEY, 'doc': [{'k': 'h1', 't': 'Aufsatz'}, {'k': 'p', 't': 'Hallo aus Word.'}], 'font': {'name': 'Aptos', 'size': 11, 'color': '#000000'}})
        listed = await until(pg, "!!document.querySelector('#sxWord [data-act=\"wlopen\"]') && document.querySelector('#sxWord').innerText.includes('Aufsatz.docx')")
        await pg.click('#sxWord [data-act="wlopen"]')
        page = await until(pg, "[...document.querySelectorAll('.flow p')].some(p => p.textContent === 'Hallo aus Word.') && [...document.querySelectorAll('.flow h1')].some(x => x.textContent === 'Aufsatz')", 15)
        chip = await until(pg, "document.querySelector('#wordChip') && document.querySelector('#wordChip').textContent.includes('linked')", 15)
        await until(pg, "(__desk.relaySent || []).some(x => x.id === 7 && x.msg.type === 'doc') && (__desk.relaySent || []).some(x => x.id === 7 && x.msg.type === 'status')")
        to7 = await pg.evaluate(SENT, 7)      # read after the page shows it (under load the messages can come a moment later)
        print('panel listed:', listed, '| the panel got:', [m['type'] for m in to7], '| page shows Word’s text:', page, '| chip:', chip)
        must['panel to page'] = listed and 'doc' in [m['type'] for m in to7] and 'status' in [m['type'] for m in to7] and page and chip

        # 3. typing here goes to the panel
        await pg.click('.flow p'); await pg.keyboard.press('End'); await pg.keyboard.type(' Und hier.')
        typed = await until(pg, "(__desk.relaySent || []).some(x => x.id === 7 && x.msg.type === 'doc' && JSON.stringify(x.msg.doc).includes('Hallo aus Word. Und hier.'))")
        print('typed here → the panel:', typed)
        must['page to panel'] = typed

        # 4. the panel's change comes here (it pushes against the last version it got)
        last = [m for m in await pg.evaluate(SENT, 7) if m['type'] == 'doc'][-1]
        await panel(pg, 7, 'msg', {'type': 'push', 'base': last['ver'], 'by': 'panel7', 'doc': last['doc'] + [{'k': 'p', 't': 'Neu aus Word.'}]})
        came = await until(pg, "[...document.querySelectorAll('.flow p')].some(p => p.textContent === 'Neu aus Word.') && [...document.querySelectorAll('.flow p')].some(p => p.textContent === 'Hallo aus Word. Und hier.')")
        print('Word’s change here (and the typing kept):', came)
        must['panel change to page'] = came

        # 5. the same document in a second Word window takes over; the first window is told and closed
        await panel(pg, 8, 'open')
        await panel(pg, 8, 'msg', {'type': 'hello', 'role': 'word', 'name': 'Aufsatz.docx', 'url': KEY, 'doc': last['doc'] + [{'k': 'p', 't': 'Neu aus Word.'}]})
        told = await until(pg, "(__desk.relaySent || []).some(x => x.id === 7 && x.msg.type === 'error' && x.msg.why === 'same-doc') && (__desk.relayClosed || []).includes(7)")
        await panel(pg, 7, 'close')
        gets8 = await until(pg, "(__desk.relaySent || []).some(x => x.id === 8 && x.msg.type === 'doc')")
        print('second window takes over: the first told and closed:', told, '| the second gets the document:', gets8)
        must['second window'] = told and gets8

        # 6. a web page can't pretend to be the app through the relay (only panels come through it)
        await panel(pg, 9, 'open'); await panel(pg, 9, 'msg', {'type': 'hello', 'role': 'app', 'key': KEY})
        refused = await until(pg, "(__desk.relaySent || []).some(x => x.id === 9 && x.msg.type === 'error' && x.msg.why === 'origin')")
        print('an app hello through the relay is refused:', refused)
        must['only panels through the relay'] = refused

        # 7. the panel leaves: the page waits for Word again
        await panel(pg, 8, 'close')
        waits = await until(pg, "document.querySelector('#wordChip') && document.querySelector('#wordChip').textContent.includes('waiting')")
        print('panel gone: the chip says waiting:', waits)
        must['panel leaves'] = waits

        # 8. the Word setup card: both ticks, and taking the button out of Word again
        await pg.evaluate("__desk.wordStatus = { cert: true, button: true, os: 'windows' }")
        await pg.click('.secnav-item[data-sec="word"]'); await pg.wait_for_timeout(600)
        ticks = await pg.evaluate("[...document.querySelectorAll('#sxWordSetup .wl-setup li')].map(l => l.className)")
        await pg.click('#sxWordSetup [data-act="wlunsetup"]'); await pg.locator('.modal').last.locator('.btn.primary').click(); await pg.wait_for_timeout(400)
        removed = await pg.evaluate("!!__desk.removed")
        print('setup card ticks:', ticks, '| button taken out of Word:', removed)
        must['setup card'] = ticks == ['ok', 'ok'] and removed
        await b.close()
    errs += ['check failed: ' + k for k, v in must.items() if not v]
    print('ERRORS', errs)

asyncio.run(main())
