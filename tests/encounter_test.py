"""Checks the Draw Steel encounter builder: adding from the list, group stone colours, and notes.

  python tests/encounter_test.py [--shots DIR]        (after npm run build)

Every + in the monster list starts a new initiative group (the empty first group is filled first); amounts
only change with − / +; moving a creature into a group that has it adds to that count. A group can use one
stone colour for all its creatures or a colour each. Notes: typed and pasted (PDF text is tidied into
markdown), shown rendered, kept after a reload, printed in the encounter PDF and shown in a session.
Prints PASS/FAIL per check; exits 1 on any failure.
"""
import asyncio, json, os, socket, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
SHOTS = sys.argv[sys.argv.index('--shots') + 1] if '--shots' in sys.argv else None
PASTE = open(os.path.join(HERE, 'fixtures', 'pdf_paste.txt'), encoding='utf-8').read()
results = []
def check(name, ok, detail=''):
    results.append(bool(ok)); print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'  [{detail}]'))


async def main():
    from playwright.async_api import async_playwright
    port = (lambda s: (s.bind(('127.0.0.1', 0)), s.getsockname()[1], s.close())[1])(socket.socket())
    srv = subprocess.Popen([sys.executable, os.path.join(ROOT, 'serve.py'), '--no-update', '--port', str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.2)
    try:
        async with async_playwright() as p:
            errors = []
            b = await p.chromium.launch(); ctx = await b.new_context(viewport={'width': 1400, 'height': 950}, accept_downloads=True)
            await ctx.add_init_script('if (!sessionStorage.getItem("x")) { sessionStorage.setItem("x", 1); localStorage.clear(); localStorage.setItem("vanadium_system", "drawsteel"); }')
            pg = await ctx.new_page(); pg.on('pageerror', lambda e: errors.append(str(e)))
            ready = lambda: pg.wait_for_function("document.querySelector('#loading')?.style.display === 'none'", timeout=60000)
            await pg.goto(f'http://127.0.0.1:{port}/index.html'); await ready(); await pg.wait_for_timeout(1200)
            enc = lambda: pg.evaluate("JSON.parse(localStorage.getItem('st_enc'))")
            await pg.evaluate("location.hash = '#encounter'"); await pg.wait_for_selector('#dok'); await pg.click('#dok'); await pg.wait_for_timeout(400)
            # pick a regular creature and a minion from the list
            gids = await pg.evaluate("""() => { const rows = [...document.querySelectorAll('#plist .prow')];
              const f = re => rows.find(r => re.test(r.querySelector('.pn span').textContent) && !/Minion/.test(r.querySelector('.pn span').textContent) === !/Minion/.test(String(re)));
              const reg = rows.find(r => !/Minion|Solo|Leader/.test(r.querySelector('.pn span').textContent)), mn = rows.find(r => /Minion/.test(r.querySelector('.pn span').textContent));
              return [reg.querySelector('[data-add]').dataset.add, mn.querySelector('[data-add]').dataset.add]; }""")
            reg, mn = gids
            add = lambda g: pg.evaluate("g => document.querySelector(`#plist [data-add=\"${g}\"]`).click()", g)
            await add(reg); await pg.wait_for_timeout(300); await add(reg); await pg.wait_for_timeout(300); await add(mn); await pg.wait_for_timeout(300)
            E = await enc(); G = E['groups']
            check('each + from the list starts its own group (empty Group 1 filled first)', len(G) == 3 and G[0]['id'] == 'g1' and [g['entries'] for g in G] == [[{'gid': reg, 'n': 1}], [{'gid': reg, 'n': 1}], [{'gid': mn, 'n': 4}]], G)
            await pg.click('[data-inc="0:0"]'); await pg.wait_for_timeout(300); await pg.click('[data-inc="0:0"]'); await pg.wait_for_timeout(300)
            check('the amount tool changes the count in place', [len((await enc())['groups']), (await enc())['groups'][0]['entries'][0]['n']] == [3, 3])
            await pg.select_option('[data-mv="1:0"]', '0'); await pg.wait_for_timeout(300)
            G = (await enc())['groups']
            check('moving a creature into a group that has it adds to that count', G[0]['entries'] == [{'gid': reg, 'n': 4}] and not G[1]['entries'], G)
            await pg.click('[data-delg="1"]'); await pg.wait_for_timeout(300)
            # stones: group 0 has 4 creatures, group 1 is one minion squad (no setting needed)
            check('groups with several creatures get a stone colour setting', await pg.evaluate("[...document.querySelectorAll('[data-gs]')].map(s => s.dataset.gs)") == ['0'])
            st = lambda: pg.evaluate("(() => { const E = JSON.parse(localStorage.getItem('st_enc')); return Object.entries(E.stones || {}).filter(([k]) => k.startsWith(E.groups[0].id + '|')).map(([, v]) => v); })()")
            c0 = await st()
            check('by default each creature has its own colour', len(c0) == 4 and len(set(c0)) == 4, c0)
            await pg.select_option('[data-gs="0"]', '1'); await pg.wait_for_timeout(400)
            E = await enc(); c1 = await st(); other = [v for k, v in E['stones'].items() if not k.startswith(E['groups'][0]['id'] + '|')]
            check('"One colour": the whole group shares one stone colour, other groups keep theirs', E['groups'][0].get('shareStones') and len(c1) == 4 and len(set(c1)) == 1 and c1[0] not in other, (c1, other))
            check('the shared colour shows on every creature in the group', await pg.evaluate("new Set([...document.querySelectorAll('.grp[data-g=\"0\"] .stone')].map(s => s.style.background)).size") == 1)
            await pg.click('#stonebtn'); await pg.wait_for_timeout(300)
            check('rerolling stones keeps the group on one colour', len(set(await st())) == 1)
            if SHOTS: await pg.screenshot(path=os.path.join(SHOTS, 'enc-groups.png'))
            # notes
            check('Notes box is there, empty', await pg.input_value('#encnotes') == '')
            await pg.fill('#encnotes', 'Hand-written note.\n\n'); await pg.wait_for_timeout(200)
            await pg.evaluate("() => { const t = document.querySelector('#encnotes'); t.setSelectionRange(t.value.length, t.value.length); }")
            await pg.evaluate("""txt => { const dt = new DataTransfer(); dt.setData('text/plain', txt); document.querySelector('#encnotes').dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true })); }""", PASTE)
            await pg.wait_for_timeout(400)
            notes = (await enc()).get('notes', '')
            check('pasted PDF text is tidied: CAPITALS -> headings, • -> list item, label -> bold',
                  notes.startswith('Hand-written note.') and '### REED BEDS' in notes and '- About the stolen bell: “Ask the boss, she sold it to someone in town before dawn. We only carried it.”' in notes and '**Asking the Bandits:**' in notes, notes)
            await pg.evaluate("""txt => { const t = document.querySelector('#encnotes'); const dt = new DataTransfer(); dt.setData('text/plain', txt); t.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true })); }""", 'just one line')
            await pg.wait_for_timeout(200)
            check('an ordinary paste is left to the browser', (await enc())['notes'] == notes)
            if SHOTS: await pg.screenshot(path=os.path.join(SHOTS, 'enc-notes-edit.png'), full_page=True)
            await pg.click('#encnotes-ed'); await pg.wait_for_timeout(300)
            hs = await pg.evaluate("[...document.querySelectorAll('.encnotes-v h4')].map(h => h.textContent)")
            check('Done shows the notes rendered (headings, list)', 'REED BEDS' in hs and 'TACTICS' in hs and await pg.evaluate("document.querySelectorAll('.encnotes-v li').length") == 1, hs)
            if SHOTS:
                el = await pg.query_selector('.encnotes'); await el.screenshot(path=os.path.join(SHOTS, 'enc-notes-view.png'))
            await pg.reload(); await ready(); await pg.wait_for_timeout(800); await pg.evaluate("location.hash = '#encounter'"); await pg.wait_for_timeout(500)
            check('notes and the shared colour survive a reload', await pg.evaluate("!!document.querySelector('.encnotes-v')") and await pg.input_value('[data-gs="0"]') == '1')
            await pg.dblclick('.encnotes-v p'); await pg.wait_for_timeout(300)
            check('double-click opens the notes for editing', await pg.evaluate("document.activeElement?.id") == 'encnotes')
            await pg.click('#encnotes-ed'); await pg.wait_for_timeout(300)
            async with pg.expect_download(timeout=90000) as dl: await pg.click('#encpdf')
            pdfp = str(await (await dl.value).path())
            if SHOTS: open(os.path.join(SHOTS, 'encounter.pdf'), 'wb').write(open(pdfp, 'rb').read())
            pt = subprocess.run(['node', os.path.join(HERE, 'pdftext.mjs'), pdfp], capture_output=True, text=True, encoding='utf-8', cwd=HERE).stdout
            pages = {int(x.split('\n', 1)[0]): (x.split('\n', 1) + [''])[1] for x in pt.split('--- page ')[1:]}
            np = min([n for n, x in pages.items() if 'REED BEDS' in x] or [0]); sb = min([n for n, x in pages.items() if 'STAT BLOCK REFERENCE' in x] or [0])
            check('encounter PDF has a Notes page before the stat blocks', np and 0 < np < sb and 'NOTES' in pages[np] and 'sold it to someone in town before dawn' in pages[np], (np, sb))
            # in a session
            await pg.evaluate("location.hash = '#sessions'"); await pg.wait_for_timeout(400); await pg.click('#snew'); await pg.wait_for_timeout(500)
            await pg.click('[data-add="enc"]'); await pg.wait_for_timeout(300); await pg.click('[data-pk="cur"]'); await pg.wait_for_timeout(600)
            check('a session encounter shows its notes', 'REED BEDS' in await pg.inner_text('#bmain'))
            # monster page "Add to encounter" also makes a new group
            n0 = len((await enc())['groups'])
            await pg.evaluate(f"location.hash = '#monsters--{reg}'"); await pg.wait_for_timeout(500)
            if await pg.query_selector('#main [data-addenc]'):
                await pg.click('#main [data-addenc]'); await pg.wait_for_timeout(300)
                check('"Add to encounter" on a monster page starts a new group too', len((await enc())['groups']) == n0 + 1)
            check('no JS errors', not errors, errors[:3])
            await b.close()
    finally:
        srv.terminate()
    print(f'\n{sum(results)}/{len(results)} passed'); sys.exit(0 if all(results) else 1)

asyncio.run(main())
