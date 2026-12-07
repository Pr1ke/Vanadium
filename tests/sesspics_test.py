"""Player pictures in a session, shared with players through one QR code (against the real PHP server).

  python tests/sesspics_test.py [--shots DIR]        (after npm run build; needs PHP, see php_test.py)

GM browser (sync on): a session "Session 3: The Mill" gets a "Player pictures" item; pictures are pasted
(anywhere on the page), picked (file name -> picture name) and dropped; big ones are kept at up to 2400 px.
Sharing shows a QR code + link; a separate player browser (no key, no data) opens the link, sees the names,
downloads one picture (distinct name) and all as a zip. Removing / renaming updates the players' page; the
PDF has the QR code and the pictures; "Stop sharing" makes the page say so. Also in 5e: the button exists.
Prints PASS/FAIL per check; exits 1 on any failure.
"""
import asyncio, io, os, re, shutil, subprocess, sys, tempfile, time, zipfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from php_test import find_php, Server

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
SHOTS = sys.argv[sys.argv.index('--shots') + 1] if '--shots' in sys.argv else None
results = []
def check(name, ok, detail=''):
    results.append(bool(ok)); print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'  [{detail}]'))

MAKE = """async ([w, h, name, c]) => { const cv = document.createElement('canvas'); cv.width = w; cv.height = h; const x = cv.getContext('2d');
  x.fillStyle = c; x.fillRect(0, 0, w, h); x.fillStyle = '#fff'; x.fillRect(w / 4, h / 4, w / 2, h / 2);
  const b = await new Promise(r => cv.toBlob(r, 'image/png')); return new File([b], name, { type: 'image/png' }); }"""


async def main():
    from playwright.async_api import async_playwright
    php = find_php()
    tmp = tempfile.mkdtemp(prefix='vanadium-pp-'); root = os.path.join(tmp, 'site')
    shutil.copytree(os.path.join(ROOT, 'site'), root, ignore=shutil.ignore_patterns('.vanadium-*', 'img', 'vanadium-img', 'update.php'))
    srv = Server(php, root); base = f'http://127.0.0.1:{srv.port}/index.html'
    try:
        async with async_playwright() as p:
            b = await p.chromium.launch(); errors = []
            ctx = await b.new_context(viewport={'width': 1300, 'height': 950}, accept_downloads=True)
            await ctx.add_init_script("if (!sessionStorage.getItem('x')) { sessionStorage.setItem('x', 1); localStorage.clear(); indexedDB.deleteDatabase('steeltools'); localStorage.setItem('vanadium_system', 'drawsteel'); }")
            G = await ctx.new_page(); G.on('pageerror', lambda e: errors.append(str(e)))
            ready = lambda pg: pg.wait_for_function("document.querySelector('#loading')?.style.display === 'none'", timeout=60000)
            await G.goto(base); await ready(G); await G.wait_for_timeout(800)
            await G.evaluate("location.hash = '#sync'"); await G.wait_for_selector('#sycreate'); await G.click('#sycreate'); await G.wait_for_selector('#syshow', timeout=30000); await G.wait_for_timeout(1500)
            await G.evaluate("location.hash = '#sessions'"); await G.wait_for_timeout(300); await G.click('#snew'); await G.wait_for_timeout(500)
            await G.fill('#s-name', 'Session 3: The Mill'); await G.dispatch_event('#s-name', 'change'); await G.wait_for_timeout(200)
            check('sidebar has "🖼 Player pictures"', await G.evaluate("!!document.querySelector('[data-add=\"pics\"]')"))
            await G.click('[data-add="pics"]'); await G.wait_for_selector('#pp-grid')
            check('empty: share button is disabled until there are pictures', await G.is_disabled('#pp-share'))
            doc = lambda: G.evaluate("(() => JSON.parse(localStorage.getItem('st_sessions'))[0].docs.find(d => d.type === 'pics'))()")
            # paste on the page (nothing focused), pick a file, drop one
            await G.evaluate("document.activeElement?.blur()")
            await G.evaluate("""async ([mk]) => { const f = await (eval(mk))([3000, 2000, 'image.png', '#2e6fd8']); const dt = new DataTransfer(); dt.items.add(f);
              document.body.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true })); }""", [MAKE])
            await G.wait_for_timeout(1500)
            pick = os.path.join(tmp, 'old_mill_map.png')
            png = await G.evaluate("""async ([mk]) => { const f = await (eval(mk))([600, 400, 'x.png', '#3a9d3a']); return Array.from(new Uint8Array(await f.arrayBuffer())); }""", [MAKE])
            open(pick, 'wb').write(bytes(png))
            await G.set_input_files('#pp-file', pick); await G.wait_for_timeout(1200)
            await G.evaluate("""async ([mk]) => { const f = await (eval(mk))([500, 500, 'The Miller.png', '#d0312d']); const dt = new DataTransfer(); dt.items.add(f);
              document.querySelector('#pp-grid').dispatchEvent(new DragEvent('drop', { dataTransfer: dt, bubbles: true, cancelable: true })); }""", [MAKE])
            await G.wait_for_timeout(1200)
            d = await doc(); names = [x['name'] for x in d['pics']]
            check('paste, pick and drop add pictures; file names become picture names', names == ['Picture 1', 'old mill map', 'The Miller'], names)
            big = await G.evaluate("(async () => { const d = JSON.parse(localStorage.getItem('st_sessions'))[0].docs.find(d => d.type === 'pics'); const id = d.pics[0].src.slice(5); return await new Promise(r => { const q = indexedDB.open('steeltools', 1); q.onsuccess = () => { const t = q.result.transaction('packs').objectStore('packs').get(id); t.onsuccess = () => r([t.result.w, t.result.h]); }; }); })()")
            check('big pictures are kept at up to 2400 px (maps stay readable)', big == [2400, 1600], big)
            await G.fill('[data-pn="0"]', 'Tavern'); await G.dispatch_event('[data-pn="0"]', 'change'); await G.wait_for_timeout(300)
            check('renaming a picture saves it', (await doc())['pics'][0]['name'] == 'Tavern')
            # share
            await G.click('#pp-share'); await G.wait_for_function("document.querySelector('#pp-status')?.textContent.includes('up to date')", timeout=30000)
            url = await G.get_attribute('#pp-open', 'href')
            check('sharing shows a QR code and the players\' link (pics.php?s=<22 chars>)', await G.evaluate("!!document.querySelector('#pp-qr svg')") and re.search(r'/pics\.php\?s=[A-Za-z0-9_-]{22}$', url or ''), url)
            if SHOTS: await G.screenshot(path=os.path.join(SHOTS, 'pp-gm.png'))
            # the player: no key, no data
            pctx = await b.new_context(viewport={'width': 420, 'height': 900}, accept_downloads=True); P = await pctx.new_page()
            await P.goto(url); await P.wait_for_load_state('load')
            figs = await P.evaluate("[...document.querySelectorAll('figcaption b')].map(b => b.textContent)")
            check('player page: the session name and every picture by name', await P.inner_text('h1') == 'Session 3: The Mill' and figs == ['Tavern', 'old mill map', 'The Miller'], figs)
            check('player page: the pictures load', await P.evaluate("Promise.all([...document.images].map(i => i.decode().then(() => i.naturalWidth)))") == [2400, 600, 500])
            if SHOTS: await P.screenshot(path=os.path.join(SHOTS, 'pp-player.png'), full_page=True)
            async with P.expect_download() as dl: await P.click('figure:nth-child(1) figcaption a')
            fn = (await dl.value).suggested_filename
            check('a download gets a distinct name: "<session> - <picture> (<id>).jpg"', re.fullmatch(r'Session 3 The Mill - Tavern \([a-z0-9]{4}\)\.jpg', fn), fn)
            async with P.expect_download() as dl: await P.click('a.all')
            zp = os.path.join(tmp, 'all.zip'); await (await dl.value).save_as(zp); z = zipfile.ZipFile(zp)
            check('"Download all" gives a zip with all three, distinct names', len(z.namelist()) == 3 and len(set(z.namelist())) == 3 and z.testzip() is None and (await dl.value).suggested_filename == 'Session 3 The Mill - pictures.zip', z.namelist())
            # changes reach the players' page
            await G.click('[data-px="1"]'); await G.click('[data-r="1"]'); await G.wait_for_timeout(300)
            await G.wait_for_function("document.querySelector('#pp-status')?.textContent.includes('up to date')", timeout=30000)
            await P.reload(); figs = await P.evaluate("[...document.querySelectorAll('figcaption b')].map(b => b.textContent)")
            check('removing a picture removes it from the players\' page', figs == ['Tavern', 'The Miller'], figs)
            await G.fill('#s-name', 'Session 3: Fire at the Mill'); await G.dispatch_event('#s-name', 'change'); await G.wait_for_timeout(2500)
            await P.reload()
            check('renaming the session renames the players\' page', await P.inner_text('h1') == 'Session 3: Fire at the Mill')
            await G.click('[data-add="pics"]'); await G.wait_for_timeout(400)
            check('"Player pictures" again opens the same item (one per session)', len([x for x in (await G.evaluate("JSON.parse(localStorage.getItem('st_sessions'))[0].docs")) if x['type'] == 'pics']) == 1)
            async with G.expect_download(timeout=90000) as dl: await G.click('#d-pdf')
            pdfp = str(await (await dl.value).path()); raw = open(pdfp, 'rb').read()
            pt = subprocess.run(['node', os.path.join(HERE, 'pdftext.mjs'), pdfp], capture_output=True, text=True, encoding='utf-8', cwd=HERE).stdout
            check('PDF: the QR code line, the link and both pictures', 'Scan to see and download these pictures' in pt and 'pics.php?s=' in pt and 'Tavern' in pt and raw.count(b'/Subtype /Image') >= 2, repr(pt[:600]) + ' images=' + str(raw.count(b'/Subtype /Image')))
            old = url
            await G.click('#pp-new'); await G.click('[data-r="1"]')
            await G.wait_for_function("(o => document.querySelector('#pp-open')?.href !== o && document.querySelector('#pp-status')?.textContent.includes('up to date'))(" + repr(old) + ")", timeout=30000)
            url = await G.get_attribute('#pp-open', 'href')
            await P.goto(old); gone = 'aren’t shared' in await P.inner_text('h1')
            await P.goto(url); figs = await P.evaluate("[...document.querySelectorAll('figcaption b')].map(b => b.textContent)")
            check('"New link": the old link stops working, the new one shows the pictures', url != old and gone and figs == ['Tavern', 'The Miller'], (gone, figs))
            await G.click('#pp-stop'); await G.click('[data-r="1"]'); await G.wait_for_timeout(1200)
            await P.reload()
            check('stop sharing: the players\' page says it isn\'t shared any more', 'aren’t shared' in await P.inner_text('h1') and await G.evaluate("!!document.querySelector('#pp-share')"))
            # 5e has it too
            await G.evaluate("localStorage.setItem('vanadium_system', 'srd5')"); await G.reload(); await ready(G); await G.wait_for_timeout(800)
            await G.evaluate("location.hash = '#sessions'"); await G.wait_for_timeout(300); await G.click('#snew'); await G.wait_for_timeout(500)
            await G.click('[data-add="pics"]'); await G.wait_for_timeout(400)
            check('5e sessions have "Player pictures" too', await G.evaluate("!!document.querySelector('#pp-grid')"))
            check('no JS errors', not errors, errors[:3])
            await b.close()
    finally:
        srv.stop(); time.sleep(0.3); shutil.rmtree(tmp, ignore_errors=True)
    print(f'\n{sum(results)}/{len(results)} passed'); sys.exit(0 if all(results) else 1)

asyncio.run(main())
