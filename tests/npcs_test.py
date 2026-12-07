"""NPC roster: the GM's page and the players' page behind one QR code (against the real PHP server).

  python tests/npcs_test.py [--shots DIR]        (after npm run build; needs PHP, see php_test.py)

GM browser (sync on, Draw Steel): "NPC Roster" in the Director menu; NPCs are added with ID (001, 002… by
default), name, race, location, GM notes and player notes; search filters the table. Sharing shows a QR code +
link; a player browser (no key, no data) sees ID, name, race, location and the player notes but never the GM
notes, and saves notes with a plain form. The GM sees the players' notes; a note the GM changes reaches the
players; two players saving at once keep both texts; deleting an NPC removes it from the players' page;
an overwritten note can be restored from "Earlier versions"; "New link" retires the old link;
"Stop sharing" makes the page say so. 5e has the roster too (its own, under Game Master).
Prints PASS/FAIL per check; exits 1 on any failure.
"""
import asyncio, json, os, re, shutil, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from php_test import find_php, Server

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
SHOTS = sys.argv[sys.argv.index('--shots') + 1] if '--shots' in sys.argv else None
results = []
def check(name, ok, detail=''):
    results.append(bool(ok)); print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'  [{detail}]'))


async def main():
    from playwright.async_api import async_playwright
    php = find_php()
    tmp = tempfile.mkdtemp(prefix='vanadium-npc-'); root = os.path.join(tmp, 'site')
    shutil.copytree(os.path.join(ROOT, 'site'), root, ignore=shutil.ignore_patterns('.vanadium-*', 'img', 'vanadium-img', 'update.php'))
    srv = Server(php, root); base = f'http://127.0.0.1:{srv.port}/index.html'
    try:
        async with async_playwright() as p:
            b = await p.chromium.launch(); errors = []
            ctx = await b.new_context(viewport={'width': 1300, 'height': 950})
            await ctx.add_init_script("if (!sessionStorage.getItem('x')) { sessionStorage.setItem('x', 1); localStorage.clear(); indexedDB.deleteDatabase('steeltools'); localStorage.setItem('vanadium_system', 'drawsteel'); }")
            G = await ctx.new_page(); G.on('pageerror', lambda e: errors.append(str(e)))
            ready = lambda pg: pg.wait_for_function("document.querySelector('#loading')?.style.display === 'none'", timeout=60000)
            await G.goto(base); await ready(G); await G.wait_for_timeout(800)
            check('Director menu has "NPC Roster"', await G.evaluate("!!document.querySelector('a[href=\"#npcs\"]')"))
            await G.evaluate("location.hash = '#npcs'"); await G.wait_for_selector('#npc-list')
            check('without sync: the page says sharing needs sync', 'turn on sync' in await G.inner_text('.npcp .synccard'))
            R = lambda: G.evaluate("JSON.parse(localStorage.getItem('st_npcs'))")

            async def add(name, race, loc, gm, pl):
                await G.click('#npc-add'); await G.wait_for_selector('.npcdlg')
                await G.fill('#nf-name', name); await G.fill('#nf-race', race); await G.fill('#nf-loc', loc); await G.fill('#nf-gm', gm); await G.fill('#nf-pl', pl)
                await G.click('#nf-ok'); await G.wait_for_timeout(200)
            await add('Mara Quill', 'Human', 'Old Mill', 'Secretly runs the <smuggling> ring', 'Owes us 5 gold')
            await add('Bram <b>& Sons</b>', 'Dwarf', 'Rivergate', '', '')
            await G.click('#npc-add'); await G.wait_for_selector('.npcdlg'); await G.click('#nf-no'); await G.wait_for_timeout(150)
            r = await R()
            check('NPCs are saved with ID 001, 002… and every field; "Cancel" adds nothing', [(n['code'], n['name'], n['race'], n['location']) for n in r['list']] == [('001', 'Mara Quill', 'Human', 'Old Mill'), ('002', 'Bram <b>& Sons</b>', 'Dwarf', 'Rivergate')] and r['list'][0]['gm'] == 'Secretly runs the <smuggling> ring' and r['list'][0]['player'] == 'Owes us 5 gold', r)
            rows = await G.evaluate("[...document.querySelectorAll('#npc-list tr[data-ni]')].map(t => [...t.cells].map(c => c.textContent.trim()))")
            check('the table shows ID, name, race, location and notes (names escaped)', rows[0][:4] == ['001', 'Mara Quill', 'Human', 'Old Mill'] and rows[1][1] == 'Bram <b>& Sons</b>' and 'Owes us 5 gold' in rows[0][4] and 'GM' in rows[0][4], rows)
            await G.fill('#npc-q', 'dwarf')
            vis = await G.evaluate("[...document.querySelectorAll('#npc-list tr[data-ni]')].filter(t => !t.hidden).length")
            await G.fill('#npc-q', 'smuggling')
            vis2 = await G.evaluate("[...document.querySelectorAll('#npc-list tr[data-ni]')].filter(t => !t.hidden).map(t => t.cells[0].textContent)")
            check('search filters the table (also by GM notes)', vis == 1 and vis2 == ['001'], (vis, vis2))
            await G.fill('#npc-q', '')
            # edit: change the location, press Escape (saves for existing NPCs)
            await G.click('#npc-list tr[data-ni]:nth-child(2)'); await G.wait_for_selector('.npcdlg')
            await G.fill('#nf-loc', 'Rivergate docks'); await G.keyboard.press('Escape'); await G.wait_for_timeout(200)
            check('editing an NPC saves (Escape closes)', (await R())['list'][1]['location'] == 'Rivergate docks')
            # sync on, share
            await G.evaluate("location.hash = '#sync'"); await G.wait_for_selector('#sycreate'); await G.click('#sycreate'); await G.wait_for_selector('#syshow', timeout=30000); await G.wait_for_timeout(1500)
            await G.evaluate("location.hash = '#npcs'"); await G.wait_for_selector('#npc-share')
            await G.fill('#npc-title', 'Folk of Rivergate'); await G.dispatch_event('#npc-title', 'change')
            await G.click('#npc-share'); await G.wait_for_function("document.querySelector('#npc-status')?.textContent.includes('up to date')", timeout=30000)
            url = await G.get_attribute('#npc-open', 'href')
            check('sharing shows a QR code and the players\' link (npcs.php?r=<22 chars>)', await G.evaluate("!!document.querySelector('#npc-qr svg')") and re.search(r'/npcs\.php\?r=[A-Za-z0-9_-]{22}$', url or ''), url)
            if SHOTS: await G.screenshot(path=os.path.join(SHOTS, 'npc-gm.png'))
            # the players: no key, no data
            pctx = await b.new_context(viewport={'width': 420, 'height': 900}); P = await pctx.new_page()
            await P.goto(url); await P.wait_for_load_state('load')
            html = await P.content()
            secs = await P.evaluate("[...document.querySelectorAll('section')].map(s => [s.querySelector('h2').textContent, s.querySelector('.meta').textContent, s.querySelector('textarea').value])")
            check('player page: title and everyone with ID, name, race, location, player notes', await P.inner_text('h1') == 'Folk of Rivergate' and secs == [['#001Mara Quill', 'Human · Old Mill', 'Owes us 5 gold'], ['#002Bram <b>& Sons</b>', 'Dwarf · Rivergate docks', '']], secs)
            check('player page: GM notes are never there, and no scripts', 'smuggling' not in html and 'Secretly' not in html and '<script' not in html.lower())
            if SHOTS: await P.screenshot(path=os.path.join(SHOTS, 'npc-player.png'), full_page=True)
            # a second player opens the page too (same base), then both save Mara's notes
            P2 = await pctx.new_page(); await P2.goto(url); await P2.wait_for_load_state('load')
            await P.fill('#n-' + (await R())['list'][1]['id'] + ' textarea', 'Sells rope cheap')
            await P.click('#n-' + (await R())['list'][1]['id'] + ' button'); await P.wait_for_load_state('load')
            check('a player saves notes: "Saved", the text stays', 'Saved' in await P.inner_text('#n-' + (await R())['list'][1]['id']) and await P.input_value('#n-' + (await R())['list'][1]['id'] + ' textarea') == 'Sells rope cheap')
            mid = (await R())['list'][0]['id']
            await P.fill(f'#n-{mid} textarea', 'Owes us 5 gold. Paid 2 back.'); await P.click(f'#n-{mid} button'); await P.wait_for_load_state('load')
            await P2.fill(f'#n-{mid} textarea', 'Owes us 5 gold\n\nHas a limp'); await P2.click(f'#n-{mid} button'); await P2.wait_for_load_state('load')
            t2 = await P2.input_value(f'#n-{mid} textarea')
            check('two players saving at once: both texts are kept, and the page says so', 'Paid 2 back.' in t2 and 'Has a limp' in t2 and 'both texts were kept' in await P2.inner_text(f'#n-{mid}'), t2)
            # the GM sees the players' notes
            await G.click('#npc-refresh'); await G.wait_for_timeout(1500)
            r = await R()
            check('the GM gets the players\' notes', r['list'][1]['player'] == 'Sells rope cheap' and 'Has a limp' in r['list'][0]['player'] and 'Sells rope cheap' in await G.inner_text('#npc-list'), [n.get('player') for n in r['list']])
            # the GM changes a player note -> players see it
            await G.click(f'#npc-list tr[data-ni="{mid}"]'); await G.wait_for_selector('.npcdlg')
            await G.fill('#nf-pl', 'Paid in full.'); await G.click('#nf-ok')
            await G.wait_for_function("document.querySelector('#npc-status')?.textContent.includes('up to date')", timeout=30000)
            await P.reload()
            check('a player note the GM changes reaches the players\' page', await P.input_value(f'#n-{mid} textarea') == 'Paid in full.')
            check('...and the GM keeps it without a pending mark', not (await R())['list'][0].get('pdirty'))
            # a new NPC and a deleted one
            await add('Old Tam', 'Halfling', 'Ferry', 'knows the way', 'Ferryman')
            await G.wait_for_function("document.querySelector('#npc-status')?.textContent.includes('up to date')", timeout=30000)
            bid = (await R())['list'][1]['id']
            await G.click(f'#npc-list tr[data-ni="{bid}"]'); await G.wait_for_selector('.npcdlg'); await G.click('#nf-del'); await G.click('[data-r="1"]')
            await G.wait_for_timeout(300); await G.wait_for_function("document.querySelector('#npc-status')?.textContent.includes('up to date')", timeout=30000)
            await P.reload()
            names = await P.evaluate("[...document.querySelectorAll('section h2')].map(h => h.textContent)")
            check('new NPCs appear on the players\' page (with their notes), deleted ones are gone', names == ['#001Mara Quill', '#003Old Tam'] and await P.input_value('section:nth-of-type(2) textarea') == 'Ferryman' and 'knows the way' not in await P.content(), names)
            await P.goto(url + '&q=ferry')
            check('player page: search', await P.evaluate("[...document.querySelectorAll('section h2')].map(h => h.textContent)") == ['#003Old Tam'])
            # vandalism: someone overwrites Mara's notes; the GM gets the old text back from "Earlier versions"
            await P.goto(url)
            await P.fill(f'#n-{mid} textarea', 'lol'); await P.click(f'#n-{mid} button'); await P.wait_for_load_state('load')
            await G.click('#npc-refresh'); await G.wait_for_timeout(1500)
            check('an overwritten note reaches the GM…', (await R())['list'][0]['player'] == 'lol')
            await G.click(f'#npc-list tr[data-ni="{mid}"]'); await G.wait_for_selector('.npcdlg')
            hist = await G.evaluate("[...document.querySelectorAll('.npch pre')].map(p => p.textContent)")
            check('…but the editor keeps earlier versions of the player notes', hist[:1] == ['Paid in full.'] and len(hist) >= 2, hist)
            await G.click('.npchist summary'); await G.click('[data-hr="0"]'); await G.click('#nf-ok')
            await G.wait_for_timeout(300); await G.wait_for_function("document.querySelector('#npc-status')?.textContent.includes('up to date')", timeout=30000)
            await P.reload()
            check('"Use this" puts the old text back, for the players too', await P.input_value(f'#n-{mid} textarea') == 'Paid in full.')
            # a new link: the old one stops working, notes are kept
            old = url
            await G.click('#npc-new'); await G.click('[data-r="1"]')
            await G.wait_for_function("(o => document.querySelector('#npc-open')?.href !== o && document.querySelector('#npc-status')?.textContent.includes('up to date'))(" + json.dumps(old) + ")", timeout=30000)
            url = await G.get_attribute('#npc-open', 'href')
            await P.goto(old); gone = 'isn’t shared' in await P.inner_text('h1')
            await P.goto(url)
            check('"New link": the old link stops working; the new one has everyone and the notes', url != old and gone and await P.input_value(f'#n-{mid} textarea') == 'Paid in full.' and await P.evaluate("[...document.querySelectorAll('section h2')].map(h => h.textContent)") == ['#001Mara Quill', '#003Old Tam'], (url, old, gone))
            # the rest of the GM's data never went to the server
            data = ''.join(open(os.path.join(dp, f), encoding='utf-8', errors='replace').read() for dp, _, fs in os.walk(os.path.join(root, '.vanadium-data', 'rosters')) for f in fs)
            check('the roster on the server has no GM notes', 'smuggling' not in data and 'knows the way' not in data and 'Mara Quill' in data)
            await G.click('#npc-stop'); await G.click('[data-r="1"]'); await G.wait_for_timeout(1200)
            await P.goto(url)
            check('stop sharing: the players\' page says it isn\'t shared any more', 'isn’t shared' in await P.inner_text('h1') and await G.evaluate("!!document.querySelector('#npc-share')"))
            check('...and the GM keeps everything', len((await R())['list']) == 2)
            # 5e has its own roster
            await G.evaluate("localStorage.setItem('vanadium_system', 'srd5')"); await G.reload(); await ready(G); await G.wait_for_timeout(800)
            check('5e: "NPC Roster" in the menu, its own (empty) roster', await G.evaluate("!!document.querySelector('a[href=\"#npcs\"]')") and (await G.evaluate("location.hash = '#npcs'", ) or True) and (await G.wait_for_selector('#npc-list')) and 'No NPCs yet' in await G.inner_text('#npc-list'))
            check('no JS errors', not errors, errors[:3])
            await b.close()
    finally:
        srv.stop(); time.sleep(0.3); shutil.rmtree(tmp, ignore_errors=True)
    print(f'\n{sum(results)}/{len(results)} passed'); sys.exit(0 if all(results) else 1)

asyncio.run(main())
