"""Backup & restore, and connecting sync without losing anything (the lost-session bug).

  python tests/backup_test.py [--shots DIR]        (after npm run build; needs PHP, see php_test.py)

Runs the site under PHP's built-in server (temporary copy of site/, without update.php) with two browsers:
- A has sessions in both systems, an "imported book" and a picture. Backup page: download a backup (with
  books), check the file (gzip, JSON lines, no sync key); delete a session; restore the file -> it's back,
  an automatic "Before restoring" backup appears; restoring that one goes back again.
- A turns sync on. B has its own prepared session and connects with A's key -> B keeps its session and
  gets A's, A gets B's after a sync, and B got an automatic "Before connecting sync" backup.
Prints PASS/FAIL per check; exits 1 on any failure.
"""
import asyncio, gzip, json, os, shutil, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from php_test import find_php, Server

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
SHOTS = sys.argv[sys.argv.index('--shots') + 1] if '--shots' in sys.argv else None
results = []
def check(name, ok, detail=''):
    results.append(bool(ok)); print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'  [{detail}]'))

SEED_A = """if (!sessionStorage.getItem('x')) { sessionStorage.setItem('x', 1); localStorage.clear(); indexedDB.deleteDatabase('steeltools'); indexedDB.deleteDatabase('vanadium-backups');
  localStorage.setItem('vanadium_system', 'drawsteel');
  localStorage.setItem('st_sessions', JSON.stringify([{ id: 'sA1', name: 'Prepped on A', date: '2026-12-01', docs: [{ id: 'dA1', type: 'md', title: 'Notes', md: '# Notes\\n\\n![Picture](vimg:vimg-testpic1)' }] }, { id: 'sA2', name: 'Second on A', docs: [] }]));
  localStorage.setItem('st_srd5_sessions', JSON.stringify([{ id: 's5', name: 'A 5e session', docs: [] }]));
  localStorage.setItem('st_theme2', '"dark"');
  const q = indexedDB.open('steeltools', 1); q.onupgradeneeded = () => q.result.createObjectStore('packs', { keyPath: 'id' });
  q.onsuccess = () => { const t = q.result.transaction('packs', 'readwrite'), s = t.objectStore('packs');
    s.put({ id: 'imp-testbook', title: 'Test Book', kind: 'adventure', system: 'drawsteel', chapters: [{ id: 'c1', title: 'One', blocks: [{ t: 'p', html: 'Hello from the test book.' }] }], monsters: [] });
    s.put({ id: 'vimg-testpic1', vimg: true, title: 'Picture', data: 'data:image/jpeg;base64,/9j/4AAQ', w: 1, h: 1, t: Date.now() });
    t.oncomplete = () => q.result.close(); }; }"""
SEED_B = """if (!sessionStorage.getItem('x')) { sessionStorage.setItem('x', 1); localStorage.clear(); indexedDB.deleteDatabase('steeltools'); indexedDB.deleteDatabase('vanadium-backups');
  localStorage.setItem('vanadium_system', 'drawsteel');
  localStorage.setItem('st_sessions', JSON.stringify([{ id: 'sB1', name: 'Prepped on B', docs: [{ id: 'dB1', type: 'md', title: 'B notes', md: 'Only on B' }] }])); }"""


async def main():
    from playwright.async_api import async_playwright
    php = find_php()
    tmp = tempfile.mkdtemp(prefix='vanadium-bk-'); root = os.path.join(tmp, 'site')
    shutil.copytree(os.path.join(ROOT, 'site'), root, ignore=shutil.ignore_patterns('.vanadium-*', 'img', 'vanadium-img', 'update.php'))
    srv = Server(php, root); base = f'http://127.0.0.1:{srv.port}/index.html'
    try:
        async with async_playwright() as p:
            b = await p.chromium.launch(); errors = []
            async def browser(seed):
                ctx = await b.new_context(viewport={'width': 1300, 'height': 950}, accept_downloads=True)
                await ctx.add_init_script(seed); pg = await ctx.new_page(); pg.on('pageerror', lambda e: errors.append(str(e)))
                await pg.goto(base); await ready(pg); await pg.wait_for_timeout(1000); return pg
            ready = lambda pg: pg.wait_for_function("document.querySelector('#loading')?.style.display === 'none'", timeout=60000)
            sess = lambda pg, k='st_sessions': pg.evaluate(f"(JSON.parse(localStorage.getItem('{k}')) || []).map(s => s.name)")
            A = await browser(SEED_A)
            # ---- backup page
            check('Utilities menu has "Backup & restore"', await A.evaluate("!![...document.querySelectorAll('#menu a')].find(a => a.getAttribute('href') === '#backup')"))
            await A.evaluate("location.hash = '#backup'"); await A.wait_for_selector('#bk-dl'); await A.wait_for_timeout(300)
            check('backup page offers books (1 on this device) and a restore', '(1 on this device)' in await A.inner_text('#main') and await A.is_checked('#bk-books'))
            async with A.expect_download() as dl: await A.click('#bk-dl')
            d = await dl.value; path = os.path.join(tmp, d.suggested_filename); await d.save_as(path)
            raw = open(path, 'rb').read(); lines = gzip.decompress(raw).decode('utf-8').split('\n'); head = json.loads(lines[0]); recs = [json.loads(l) for l in lines[1:]]
            check('file: vanadium-backup-<date>.vbak, gzip of JSON lines', d.suggested_filename.startswith('vanadium-backup-') and d.suggested_filename.endswith('.vbak') and raw[:2] == b'\x1f\x8b' and head['format'] == 'vanadium-backup', d.suggested_filename)
            check('it holds both systems\' sessions, settings, the book and the picture',
                  'st_sessions' in head['storage'] and 'st_srd5_sessions' in head['storage'] and head['storage'].get('st_theme2') == '"dark"' and sorted(r['id'] for r in recs) == ['imp-testbook', 'vimg-testpic1'] and head['bookCount'] == 1 and head['picCount'] == 1, (list(head['storage']), [r['id'] for r in recs]))
            check('no sync bookkeeping or device choice in it', not any(k.startswith('st_sync_') for k in head['storage']) and 'vanadium_system' not in head['storage'])
            # ---- lose a session, then restore
            await A.evaluate("localStorage.setItem('st_sessions', JSON.stringify(JSON.parse(localStorage.getItem('st_sessions')).slice(1)))")
            await A.evaluate("new Promise(r => { const q = indexedDB.open('steeltools', 1); q.onsuccess = () => { const t = q.result.transaction('packs', 'readwrite'); t.objectStore('packs').delete('imp-testbook'); t.oncomplete = () => { q.result.close(); r(); }; }; })")
            await A.reload(); await ready(A); await A.evaluate("location.hash = '#backup'"); await A.wait_for_selector('#bk-pick')
            await A.set_input_files('#bk-file', path); await A.wait_for_selector('#bk-go')
            conf = await A.inner_text('#bk-conf')
            check('choosing the file shows what\'s in it before restoring', '2 sessions (Draw Steel)' in conf and '1 session (5e)' in conf and '1 imported book' in conf, conf)
            if SHOTS: await A.screenshot(path=os.path.join(SHOTS, 'backup-page.png'), full_page=True)
            await A.click('#bk-go'); await A.wait_for_timeout(2500); await ready(A); await A.wait_for_timeout(800)
            check('restore brings the deleted session back', await sess(A) == ['Prepped on A', 'Second on A'], await sess(A))
            check('...and the deleted book', 'Test Book' in await A.evaluate("(location.hash = '#library', new Promise(r => setTimeout(() => r(document.querySelector('#main').innerText), 700)))"))
            await A.evaluate("location.hash = '#backup'"); await A.wait_for_selector('.bkrow'); await A.wait_for_timeout(200)
            rows = await A.evaluate("[...document.querySelectorAll('.bkrow b')].map(b => b.textContent)")
            check('an automatic backup was made before restoring', len(rows) == 1 and rows[0].startswith('Before restoring vanadium-backup-'), rows)
            await A.click('[data-bkr]'); await A.wait_for_selector('#bk-go'); await A.click('#bk-go'); await A.wait_for_timeout(2500); await ready(A); await A.wait_for_timeout(800)
            check('restoring the automatic backup goes back to the state before', await sess(A) == ['Second on A'], await sess(A))
            # put the full state back for the sync part
            await A.evaluate("location.hash = '#backup'"); await A.wait_for_selector('#bk-pick'); await A.set_input_files('#bk-file', path); await A.wait_for_selector('#bk-go'); await A.click('#bk-go'); await A.wait_for_timeout(2500); await ready(A); await A.wait_for_timeout(800)
            bad = os.path.join(tmp, 'not-a-backup.vbak'); open(bad, 'wb').write(b'hello world')
            await A.evaluate("location.hash = '#backup'"); await A.wait_for_selector('#bk-pick'); await A.set_input_files('#bk-file', bad); await A.wait_for_timeout(600)
            check('a file that isn\'t a backup is refused', 'isn’t a Vanadium backup' in await A.inner_text('#toast') and not await A.query_selector('#bk-go'))
            # ---- sync: A turns it on, B connects with its own prepared session
            await A.evaluate("location.hash = '#sync'"); await A.wait_for_selector('#sycreate'); await A.click('#sycreate'); await A.wait_for_selector('#syshow', timeout=30000); await A.wait_for_timeout(2500)
            key = await A.evaluate("localStorage.getItem('st_sync_key')")
            check('A turned on sync', bool(key))
            B = await browser(SEED_B)
            await B.evaluate("location.hash = '#sync'"); await B.wait_for_selector('#sykey'); await B.fill('#sykey', key); await B.click('#syconn')
            await B.wait_for_selector('#syshow', timeout=30000); await B.wait_for_timeout(3000)
            await B.reload(); await ready(B); await B.wait_for_timeout(1500)
            check('B keeps its own prepared session and gets A\'s (lost-session bug)', sorted(await sess(B)) == ['Prepped on A', 'Prepped on B', 'Second on A'], await sess(B))
            check('B also got A\'s 5e sessions and settings', await sess(B, 'st_srd5_sessions') == ['A 5e session'] and await B.evaluate("localStorage.getItem('st_theme2')") == '"dark"')
            await B.evaluate("location.hash = '#backup'"); await B.wait_for_selector('.bkrow')
            check('B made an automatic backup before connecting', 'Before connecting sync' in await B.inner_text('.bklist'))
            await A.evaluate("location.hash = '#sync'"); await A.wait_for_selector('#synow'); await A.click('#synow'); await A.wait_for_timeout(2500)
            await A.reload(); await ready(A); await A.wait_for_timeout(1500)
            check('A gets the session prepared on B', 'Prepped on B' in await sess(A), await sess(A))
            check('B got the book through sync', await B.evaluate("new Promise(r => { const q = indexedDB.open('steeltools', 1); q.onsuccess = () => { const t = q.result.transaction('packs').objectStore('packs').get('imp-testbook'); t.onsuccess = () => r(!!t.result); }; })"))
            check('no JS errors', not errors, errors[:3])
            await b.close()
    finally:
        srv.stop(); time.sleep(0.3); shutil.rmtree(tmp, ignore_errors=True)
    print(f'\n{sum(results)}/{len(results)} passed'); sys.exit(0 if all(results) else 1)

asyncio.run(main())
