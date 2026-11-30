"""Checks "+ Create card" (your own cards) in both game systems.

  python tests/cards_test.py [--shots DIR]        (after npm run build)

Create a card with title, subtitle, text (paragraphs, **bold**, a "[] " tick box), colour; it lands in the
deck and shows on screen; clicking it reopens the editor; edits save; "add again" adds a second copy;
the cards PDF has its text; it survives a reload; deleting removes it from the deck. Prints PASS/FAIL per
check; exits 1 on any failure.
"""
import asyncio, os, socket, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
SHOTS = sys.argv[sys.argv.index('--shots') + 1] if '--shots' in sys.argv else None
results = []
def check(name, ok, detail=''):
    results.append(bool(ok)); print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'  [{detail}]'))


async def run_system(p, port, system):
    errors = []
    b = await p.chromium.launch(); ctx = await b.new_context(viewport={'width': 1300, 'height': 950}, accept_downloads=True)
    await ctx.add_init_script('if (!sessionStorage.getItem("x")) { sessionStorage.setItem("x", 1); localStorage.clear(); localStorage.setItem("vanadium_system", "%s"); }' % system)
    pg = await ctx.new_page()
    pg.on('pageerror', lambda e: errors.append(str(e)))
    ready = lambda: pg.wait_for_function("document.querySelector('#loading')?.style.display === 'none'", timeout=60000)
    await pg.goto(f'http://127.0.0.1:{port}/index.html'); await ready(); await pg.wait_for_timeout(1200)
    key = 'st_cards' if system == 'drawsteel' else f'st_{system}_cards'
    cards = lambda: pg.evaluate(f"JSON.parse(localStorage.getItem('{key}') || '{{}}')")
    tag = f'[{system}] '
    await pg.evaluate("location.hash = '#cards'"); await pg.wait_for_selector('#c-own', timeout=30000); await pg.wait_for_timeout(300)
    check(tag + 'Cards page has a "+ Create card" button', (await pg.inner_text('#c-own')).strip() == '+ Create card')
    await pg.click('#c-own'); await pg.wait_for_selector('#oc-t')
    await pg.fill('#oc-t', 'Key to the Old Mill'); await pg.wait_for_timeout(250)
    await pg.fill('#oc-s', 'Item · found in the cellar'); await pg.wait_for_timeout(250)
    await pg.fill('#oc-x', 'A **rusty** iron key.\n\nOpens the mill door.\n[] Used'); await pg.wait_for_timeout(400)
    await pg.click('.dlg [data-col="#a8322d"]'); await pg.wait_for_timeout(200)
    pv = await pg.evaluate("document.querySelector('.ccust-p .icard').innerHTML")
    check(tag + 'live preview: title, bold, paragraphs, tick box, colour', all(x in pv for x in ['Key to the Old Mill', '<b>rusty</b>', 'Opens the mill door.', 'ic-bx']) and '#a8322d' in await pg.evaluate("document.querySelector('.ccust-p .icard').getAttribute('style')"), pv[:300])
    if SHOTS: await pg.screenshot(path=os.path.join(SHOTS, f'own-editor-{system}.png'))
    await pg.click('#oc-ok'); await pg.wait_for_timeout(400)
    C = await cards(); own = C.get('own', [])
    check(tag + 'saved as your card and added to the deck', len(own) == 1 and own[0]['title'] == 'Key to the Old Mill' and {'k': 'own', 'id': own[0]['id'], 'n': 1} in C['deck'], C.get('deck'))
    check(tag + 'shows in the deck and the card grid', 'Key to the Old Mill' in await pg.inner_text('.cdeck') and 'Opens the mill door.' in await pg.inner_text('.cgrid'))
    if SHOTS: await pg.screenshot(path=os.path.join(SHOTS, f'own-deck-{system}.png'))
    await pg.click('.cgrid .icard'); await pg.wait_for_selector('#oc-t')
    check(tag + 'clicking the card reopens the editor with its text', await pg.input_value('#oc-t') == 'Key to the Old Mill' and 'rusty' in await pg.input_value('#oc-x'))
    await pg.fill('#oc-t', 'Key to the New Mill'); await pg.wait_for_timeout(250); await pg.click('#oc-ok'); await pg.wait_for_timeout(400)
    C = await cards()
    check(tag + 'edits save (no duplicate)', len(C['own']) == 1 and C['own'][0]['title'] == 'Key to the New Mill' and sum(1 for d in C['deck'] if d['k'] == 'own') == 1)
    await pg.select_option('#c-ownpick', C['own'][0]['id']); await pg.wait_for_timeout(300)
    check(tag + '"Add one of your cards again" adds a copy', [d['n'] for d in (await cards())['deck'] if d['k'] == 'own'] == [2])
    async with pg.expect_download(timeout=90000) as dl: await pg.click('#c-pdf')
    pt = subprocess.run(['node', os.path.join(HERE, 'pdftext.mjs'), str(await (await dl.value).path())], capture_output=True, text=True, encoding='utf-8', cwd=HERE).stdout
    check(tag + 'cards PDF contains the card', 'Key to the New Mill' in pt and 'Opens the mill door.' in pt, pt[:300])
    await pg.reload(); await ready(); await pg.wait_for_timeout(1200); await pg.evaluate("location.hash = '#cards'"); await pg.wait_for_selector('#c-own'); await pg.wait_for_timeout(300)
    check(tag + 'survives a reload', 'Key to the New Mill' in await pg.inner_text('.cgrid'))
    await pg.click('.cgrid .icard'); await pg.wait_for_selector('#oc-del'); await pg.click('#oc-del'); await pg.wait_for_timeout(200); await pg.click('[data-r="1"]'); await pg.wait_for_timeout(400)
    C = await cards()
    check(tag + 'deleting removes it from your cards and the deck', not C['own'] and not any(d['k'] == 'own' for d in C['deck']))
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
