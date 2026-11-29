# The app's built-in Word link (src-tauri/src/wordrelay.rs) with a real browser as Word's panel: Chromium loads the
# panel over https from the relay (with the stand-in Word, mock_office.js), the panel connects over wss and says hello
# with its document, and a document sent back through the relay is written into the stand-in Word.
# Needs Rust: it builds `cargo build --example wordrelay_probe` first. Run: python3 tests/wordrelay_probe.py
import os, json, subprocess, tempfile, threading, queue, asyncio, pathlib
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = pathlib.Path(HERE).parent
from playwright.async_api import async_playwright
PORT = 3471

def main():
    d = tempfile.mkdtemp()
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', d + '/key.pem', '-out', d + '/cert.pem', '-days', '2', '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost'], check=True, capture_output=True)
    subprocess.run(['cargo', 'build', '--quiet', '--example', 'wordrelay_probe'], cwd=ROOT / 'src-tauri', check=True)
    exe = ROOT / 'src-tauri/target/debug/examples/wordrelay_probe'
    p = subprocess.Popen([str(exe), str(PORT)], env=dict(os.environ, CS_WORD_CERT=d + '/cert.pem', CS_WORD_KEY=d + '/key.pem'), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    lines = queue.Queue()
    threading.Thread(target=lambda: [lines.put(l.rstrip('\n')) for l in p.stdout], daemon=True).start()
    assert lines.get(timeout=20).startswith('READY')
    errs, must = [], {}

    def wait(prefix, secs=15):
        while True:
            l = lines.get(timeout=secs)
            if l.startswith(prefix): return l

    async def run():
        async with async_playwright() as pw:
            b = await pw.chromium.launch(args=['--ignore-certificate-errors'])
            ctx = await b.new_context(ignore_https_errors=True)
            await ctx.route('https://appsforoffice.microsoft.com/**', lambda r: r.fulfill(body=open(HERE + '/mock_office.js').read(), content_type='text/javascript'))
            pg = await ctx.new_page(); pg.on('pageerror', lambda e: errs.append(str(e)))
            await pg.add_init_script('window.FAKE_WORD_INIT = ' + json.dumps({'url': 'C:\\Users\\Kawi\\Documents\\Probe.docx', 'paras': [{'text': 'Aus Word', 'style': 'Heading1'}, {'text': 'Erster Absatz.'}]}))
            await pg.goto('https://localhost:%d/word/taskpane.html' % PORT)
            opened = await asyncio.to_thread(wait, 'OPEN')
            hello = await asyncio.to_thread(wait, 'TEXT')
            id = int(opened.split()[1]); m = json.loads(hello.split(' ', 2)[2])
            print('the panel loaded from the relay and connected:', opened, '| hello with', [x['t'] for x in m['doc'] if x['k'] != 'setup'])
            must['panel over https and wss'] = opened.endswith('https://localhost:%d' % PORT) and m['type'] == 'hello' and m['role'] == 'word' and [x['t'] for x in m['doc'] if x['k'] != 'setup'] == ['Aus Word', 'Erster Absatz.']
            key = m['url']
            p.stdin.write('SEND %d %s\n' % (id, json.dumps({'type': 'status', 'words': [], 'apps': [{'key': key, 'page': 'Probe'}]}))); p.stdin.flush()
            p.stdin.write('SEND %d %s\n' % (id, json.dumps({'type': 'doc', 'key': key, 'ver': 2, 'by': '', 'doc': m['doc'] + [{'k': 'p', 't': 'Aus Cortex Scribe.'}]}))); p.stdin.flush()
            got = False
            for _ in range(80):
                if await pg.evaluate("fakeWord.list().some(p => p.text === 'Aus Cortex Scribe.')"): got = True; break
                await pg.wait_for_timeout(100)
            state = await pg.inner_text('#state')
            print('a document through the relay is written into Word:', got, '| the panel says:', state)
            must['relay to Word'] = got and 'Linked' in state
            await b.close()
    try:
        asyncio.run(run())
    finally:
        p.kill()
    errs += ['check failed: ' + k for k, v in must.items() if not v]
    print('ERRORS', errs)

main()
