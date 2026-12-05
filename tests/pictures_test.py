"""Checks pictures in session pages (paste, drop, pick), in both game systems.

  python tests/pictures_test.py [--shots DIR]        (after npm run build)

Paste a large transparent PNG into a page being edited: it is shrunk to 1600 px, stored as JPEG in IndexedDB
(not in the page text), inserted as ![Picture](vimg:<id>) and shown in the preview and the page. Drop and the
🖼 Picture button work too; web pictures keep their address; a missing picture shows a placeholder; the page
PDF and the session export contain the picture; it survives a reload; unused pictures older than a week are
swept, used ones kept. Prints PASS/FAIL per check; exits 1 on any failure.
"""
import asyncio, os, re, socket, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
SHOTS = sys.argv[sys.argv.index('--shots') + 1] if '--shots' in sys.argv else None
results = []
def check(name, ok, detail=''):
    results.append(bool(ok)); print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'  [{detail}]'))

MAKE_FILE = """async ([w, h, name]) => { const c = document.createElement('canvas'); c.width = w; c.height = h; const x = c.getContext('2d');
  x.fillStyle = '#2e6fd8'; x.fillRect(0, 0, w / 2, h); x.fillStyle = '#d0312d'; x.beginPath(); x.arc(w * 0.75, h / 2, h / 3, 0, 7); x.fill();
  const b = await new Promise(r => c.toBlob(r, 'image/png')); return new File([b], name, { type: 'image/png' }); }"""
IDB_ALL = """() => new Promise(res => { const q = indexedDB.open('steeltools', 1); q.onupgradeneeded = () => q.result.createObjectStore('packs', { keyPath: 'id' });
  q.onsuccess = () => { const t = q.result.transaction('packs').objectStore('packs').getAll(); t.onsuccess = () => { res(t.result.filter(p => p.vimg).map(p => ({ id: p.id, w: p.w, h: p.h, t: p.t, type: p.data.slice(0, 23), len: p.data.length }))); q.result.close(); }; }; })"""


async def run_system(p, port, system):
    errors = []
    b = await p.chromium.launch(); ctx = await b.new_context(viewport={'width': 1300, 'height': 950}, accept_downloads=True)
    await ctx.add_init_script('if (!sessionStorage.getItem("x")) { sessionStorage.setItem("x", 1); localStorage.clear(); indexedDB.deleteDatabase("steeltools"); localStorage.setItem("vanadium_system", "%s"); }' % system)
    pg = await ctx.new_page()
    pg.on('pageerror', lambda e: errors.append(str(e)))
    ready = lambda: pg.wait_for_function("document.querySelector('#loading')?.style.display === 'none'", timeout=60000)
    await pg.goto(f'http://127.0.0.1:{port}/index.html'); await ready(); await pg.wait_for_timeout(1200)
    key = 'st_sessions' if system == 'drawsteel' else f'st_{system}_sessions'
    page = lambda: pg.evaluate(f"(() => {{ const h = location.hash.split('--'); return JSON.parse(localStorage.getItem('{key}'))[0].docs.find(d => d.id === h[2]); }})()")
    tag = f'[{system}] '
    async def pdf_text(sel):
        async with pg.expect_download(timeout=90000) as dl: await pg.click(sel)
        path = str(await (await dl.value).path()); raw = open(path, 'rb').read()
        return subprocess.run(['node', os.path.join(HERE, 'pdftext.mjs'), path], capture_output=True, text=True, encoding='utf-8', cwd=HERE).stdout, raw

    await pg.evaluate("location.hash = '#sessions'"); await pg.wait_for_timeout(400); await pg.click('#snew'); await pg.wait_for_timeout(600)
    await pg.click('[data-add="page"]'); await pg.wait_for_timeout(500)
    phash = await pg.evaluate("location.hash")
    check(tag + 'a page being edited has a 🖼 Picture button and mentions pasting', await pg.evaluate("!!document.querySelector('#d-img')") and 'paste or drop' in await pg.inner_text('#bmain'))
    # paste a 3000×1500 transparent PNG at the end of the text
    await pg.evaluate("() => { const t = document.querySelector('#d-md'); t.focus(); t.setSelectionRange(t.value.length, t.value.length); }")
    await pg.evaluate("""async ([mk]) => { const f = await (eval(mk))([3000, 1500, 'image.png']); const dt = new DataTransfer(); dt.items.add(f);
      document.querySelector('#d-md').dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true })); }""", [MAKE_FILE])
    await pg.wait_for_timeout(1500)
    md = (await page())['md']; ids = re.findall(r'!\[Picture\]\(vimg:(vimg-[a-z0-9]+)\)', md)
    check(tag + 'paste inserts ![Picture](vimg:<id>) into the text', len(ids) == 1, md[-120:])
    store = await pg.evaluate(IDB_ALL)
    check(tag + 'stored once in IndexedDB as a JPEG shrunk to 1600 px (3000×1500 -> 1600×800)', len(store) == 1 and store[0]['w'] == 1600 and store[0]['h'] == 800 and store[0]['type'] == 'data:image/jpeg;base64,', store)
    check(tag + 'the page text stays small (no picture data in it)', 'data:image' not in md and len(md) < 2000, len(md))
    nat = await pg.evaluate("(() => { const i = document.querySelector('#d-prev img.mdimg'); return i && [i.naturalWidth, i.complete]; })()")
    check(tag + 'live preview shows the picture', nat and nat[0] == 1600, nat)
    # drop and the file picker
    await pg.evaluate("""async ([mk]) => { const f = await (eval(mk))([400, 300, 'map.png']); const dt = new DataTransfer(); dt.items.add(f);
      document.querySelector('#d-md').dispatchEvent(new DragEvent('drop', { dataTransfer: dt, bubbles: true, cancelable: true })); }""", [MAKE_FILE])
    await pg.wait_for_timeout(1200)
    tmp = os.path.join(tempfile.mkdtemp(), 'pick.png')
    png = await pg.evaluate("""async ([mk]) => { const f = await (eval(mk))([200, 200, 'p.png']); return Array.from(new Uint8Array(await f.arrayBuffer())); }""", [MAKE_FILE])
    open(tmp, 'wb').write(bytes(png))
    await pg.set_input_files('#d-imgf', tmp); await pg.wait_for_timeout(1200)
    md = (await page())['md']; ids = re.findall(r'vimg:(vimg-[a-z0-9]+)', md)
    check(tag + 'dropping a picture and the 🖼 Picture button add more (3 in total)', len(ids) == 3 and len(await pg.evaluate(IDB_ALL)) == 3, md[-300:])
    # web picture keeps its address (underscores untouched), missing picture shows a placeholder
    await pg.evaluate("""() => { const t = document.querySelector('#d-md'); t.value += '\\n![Map of the town](https://example.com/maps/old_mill_v2.png)\\n\\nText with ![inline](vimg:vimg-missing) picture.\\n'; t.dispatchEvent(new Event('input')); }""")
    await pg.wait_for_timeout(600)
    srcs = await pg.evaluate("[...document.querySelectorAll('#d-prev img.mdimg')].map(i => i.getAttribute('src').slice(0, 60))")
    check(tag + 'web pictures keep their address', 'https://example.com/maps/old_mill_v2.png' in srcs, srcs)
    check(tag + 'a picture that isn\'t on this device shows a placeholder', 'not on this device yet' in await pg.inner_text('#d-prev'))
    if SHOTS: await pg.screenshot(path=os.path.join(SHOTS, f'pics-edit-{system}.png'))
    await pg.click('#d-edit'); await pg.wait_for_timeout(500)
    check(tag + 'the page shows the pictures when not editing', await pg.evaluate("document.querySelectorAll('.mdview img.mdimg').length") >= 3)
    if SHOTS: await pg.screenshot(path=os.path.join(SHOTS, f'pics-view-{system}.png'))
    # PDF
    pt, raw = await pdf_text('#d-pdf')
    check(tag + 'page PDF contains the pictures (a web picture that cannot be fetched gets a note)', raw.count(b'/Subtype /Image') >= 3 and '[Picture not available: Map of the town]' in pt, (raw.count(b'/Subtype /Image'), pt[:200]))
    sid = (await pg.evaluate("location.hash")).split('--')[1]
    await pg.evaluate(f"location.hash = '#session--{sid}'"); await pg.wait_for_timeout(500)
    pt, raw = await pdf_text('#s-export')
    check(tag + 'session export contains the pictures', raw.count(b'/Subtype /Image') >= 3, raw.count(b'/Subtype /Image'))
    # reload; sweep: an old unused picture goes, an old used one stays
    used = ids[0]
    await pg.evaluate("""([used]) => new Promise(res => { const q = indexedDB.open('steeltools', 1); q.onsuccess = () => { const db = q.result, tx = db.transaction('packs', 'readwrite'), st = tx.objectStore('packs');
      st.put({ id: 'vimg-oldunused', vimg: true, title: 'Picture', data: 'data:image/jpeg;base64,AA==', w: 1, h: 1, t: Date.now() - 30 * 864e5 });
      const g = st.get(used); g.onsuccess = () => { const r = g.result; r.t = Date.now() - 30 * 864e5; st.put(r); }; tx.oncomplete = () => { db.close(); res(); }; }; })""", [used])
    await pg.reload(); await ready(); await pg.wait_for_timeout(6000)
    left = [x['id'] for x in await pg.evaluate(IDB_ALL)]
    check(tag + 'after a reload: old unused picture swept, used ones kept', 'vimg-oldunused' not in left and used in left and len(left) == 3, left)
    await pg.evaluate(f"location.hash = '#session--{sid}'"); await pg.wait_for_timeout(300)
    await pg.evaluate(f"location.hash = '{phash}'"); await pg.wait_for_timeout(600)
    check(tag + 'pictures still show after a reload', await pg.evaluate("document.querySelectorAll('.mdview img.mdimg').length") >= 3)
    check(tag + 'pictures are not listed as books', 'vimg' not in await pg.evaluate("(location.hash = '#library', new Promise(r => setTimeout(() => r(document.querySelector('#main').innerText), 600)))"))
    check(tag + 'no JS errors', not errors, errors[:3])
    await b.close()


async def main():
    from playwright.async_api import async_playwright
    port = (lambda s: (s.bind(('127.0.0.1', 0)), s.getsockname()[1], s.close())[1])(socket.socket())
    srv = subprocess.Popen([sys.executable, os.path.join(ROOT, 'serve.py'), '--no-update', '--port', str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.2)
    try:
        async with async_playwright() as p:
            for system in ['drawsteel', 'srd5']: await run_system(p, port, system)
    finally:
        srv.terminate()
    print(f'\n{sum(results)}/{len(results)} passed'); sys.exit(0 if all(results) else 1)

asyncio.run(main())
