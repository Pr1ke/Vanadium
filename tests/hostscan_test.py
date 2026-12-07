"""What a web host's malware scanner sees: no false positives from Vanadium's own files and data.

  python tests/hostscan_test.py        (after npm run build; needs PHP, see php_test.py)

Shared hosts scan the web space automatically (Imunify, ClamAV, maldet…). Their heuristics flag e.g. PHP files
written by a script, PHP files holding binary data or arbitrary text, obfuscated code (eval, base64, hex escapes,
very long lines), and "<?php" / "<script" inside images or other files. One such false alarm happened: card pictures
stored as "guarded" .php files (an exit line + the JPG) were reported as malware uploaded by someone else.

1. The code we deploy (site/): only the known PHP scripts, none with risky calls or obfuscation-like patterns,
   no handler tricks; the app's own JS without eval / new Function.
2. The data the server writes (.vanadium-data/): starting from the OLD layout (config.php, s-*/state.php, book
   chunks p-*.php, card-stats.php, ratelimit.php, cards/*.php), one realistic session (sync, books, card pictures,
   shared pictures, NPC roster with player notes, card views, text that looks like code) must leave
   - no file with an executable extension (or ".php" anywhere in its name), no HTML but empty index.html,
   - no "<?php" / "<script" in any file, pictures that are clean JPGs,
   - private data only inside private-<random>/, a name no response ever reveals (PHP's built-in server ignores
     .htaccess, like nginx, so this also checks the no-.htaccess case),
   - everything from the old layout readable with the old key.
If ClamAV (clamscan) is installed, it also scans both.
Prints PASS/FAIL per check; exits 1 on any failure.
"""
import glob, hashlib, json, os, random, re, shutil, subprocess, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from php_test import find_php, Server, jpeg, GUARD

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); SITE = os.path.join(ROOT, 'site')
results = []
def check(name, ok, detail=''):
    results.append(bool(ok)); print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'  [{detail}]'))

PHP_FILES = {'card.php', 'npcs.php', 'pics.php', 'sync.php', 'update.php'}
EXEC_EXT = re.compile(r'\.(php\d?|phtml|pht|phar|phps|inc|cgi|pl|py|sh|asp|aspx|jsp|shtml|htaccess|user\.ini)$', re.I)
RISKY_CALLS = re.compile(r'(?<![\w$>:])(eval|assert|base64_decode|base64_encode|gzinflate|gzuncompress|gzdecode|str_rot13|convert_uudecode|'
                         r'shell_exec|exec|system|passthru|popen|proc_open|pcntl_exec|create_function|call_user_func(?:_array)?|'
                         r'move_uploaded_file|extract|parse_str|unserialize|include|include_once|require|require_once|'
                         r'fsockopen|pfsockopen|mail|putenv|ini_restore|dl)\s*\(', re.I)
CODE_IN_DATA = [b'<?php', b'<script']


def static_scan():
    php = sorted(os.path.relpath(f, SITE).replace('\\', '/') for f in glob.glob(os.path.join(SITE, '**', '*'), recursive=True)
                 if os.path.isfile(f) and EXEC_EXT.search(f))
    check('site/: the only server scripts are ' + ', '.join(sorted(PHP_FILES)) + ' (top level), no .htaccess / .user.ini tricks', set(php) == PHP_FILES, php)
    for name in sorted(PHP_FILES):
        raw = open(os.path.join(SITE, name), 'rb').read()
        try: src = raw.decode('utf-8')
        except UnicodeDecodeError: check(f'{name}: plain UTF-8 text', False); continue
        code = re.sub(r'/\*.*?\*/', '', src, flags=re.S)                      # comments may say anything
        code = '\n'.join(re.sub(r'(^|\s)//.*$', r'\1', l) for l in code.split('\n'))
        issues = []
        if b'\0' in raw: issues.append('NUL bytes')
        if not src.startswith('<?php\n'): issues.append('does not start with <?php')
        if '?>' in code.replace("<?php http_response_code(404); exit; ?>", ''): issues.append('?> inside (text after it would be output / looks like a dropper)')
        issues += ['call: ' + m.group(0) for m in RISKY_CALLS.finditer(code)]
        issues += ['escape: ' + m.group(0) for m in re.finditer(r'\\x[0-9a-fA-F]{2}|\\[0-7]{3}', code)]
        issues += ['variable function on request data: ' + m.group(0) for m in re.finditer(r'\$_(GET|POST|REQUEST|COOKIE|SERVER|FILES)\[[^\]]*\]\s*\(', code)]
        issues += ['variable variable: ' + m.group(0) for m in re.finditer(r'\$\$\w', code)]
        issues += ['long base64-like literal' for m in re.finditer(r'[A-Za-z0-9+/]{120,}={0,2}', code)]
        issues += ['chr() chain' for m in re.finditer(r'(chr\(\d+\)\s*\.\s*){3,}', code)]
        issues += ['preg_replace /e' for m in re.finditer(r'preg_replace\s*\(\s*([\'"])(.).*?\2[a-zA-Z]*e[a-zA-Z]*\1', code)]
        longest = max(len(l) for l in src.split('\n'))
        if longest > 400: issues.append(f'a line of {longest} characters')
        check(f'{name}: no risky calls, escapes or obfuscation-like patterns', not issues, issues[:6])
    for name in ['app.js', 'sync.js', 'index.html']:
        s = open(os.path.join(SITE, name), encoding='utf-8').read()
        bad = re.findall(r'(?<![\w.])eval\s*\(|new Function\s*\(|document\.write\s*\(\s*unescape', s)
        check(f'site/{name}: no eval / new Function', not bad, bad[:3])


def plant_old_layout(D, key):
    sid = hashlib.sha256(('vanadium-sync:' + key).encode()).hexdigest(); sd = os.path.join(D, f's-{sid}')
    os.makedirs(sd); os.makedirs(os.path.join(D, 'cards'))
    g = lambda f, data: open(f, 'wb').write(GUARD + (data if isinstance(data, bytes) else json.dumps(data).encode()))
    g(os.path.join(D, 'config.php'), {'owner': sid, 'open': False})
    g(os.path.join(D, 'card-stats.php'), {'2026-11-30': [5, 5000]})
    g(os.path.join(D, 'ratelimit.php'), {'fail:x': [1, int(time.time())]})
    rnd = random.Random(7); chunk = bytes(rnd.getrandbits(8) for _ in range(200000))
    while b'<?php' in chunk.lower() or b'<script' in chunk.lower(): chunk = bytes(rnd.getrandbits(8) for _ in range(200000))
    g(os.path.join(sd, 'p-oldbook-0.php'), chunk)
    g(os.path.join(sd, 'state.php'), {'rev': 3, 'salt': 'OldSalt_keep_me', 'items': {'st_sessions': {'t': 1, 'v': '[{"id":"s1","name":"Old session"}]', 'r': 2}},
                                      'packs': {'oldbook': {'t': 1, 'title': 'Old book', 'chunks': 1, 'size': len(chunk), 'r': 3}}})
    open(os.path.join(sd, 'state.php.lock'), 'wb').close(); open(os.path.join(sd, 'index.html'), 'wb').close()
    old_card = 'OldCardForScan_eeeeeee'; g(os.path.join(D, 'cards', old_card + '.php'), jpeg(120, 160))
    open(os.path.join(D, 'index.html'), 'wb').close()
    return chunk, old_card


def main():
    static_scan()
    php = find_php()
    tmp = tempfile.mkdtemp(prefix='vanadium-scan-'); root = os.path.join(tmp, 'site')
    shutil.copytree(SITE, root, ignore=shutil.ignore_patterns('.vanadium-*', 'img', 'vanadium-img'))
    D = os.path.join(root, '.vanadium-data'); os.makedirs(D)
    key = 'OldKeyForTheScanTest_' + 'a' * 22
    chunk, old_card = plant_old_layout(D, key)
    srv = Server(php, root); seen = []   # every response body, to check the private folder name never leaks
    def api(a, body=None, query='', k=key):
        st, r = srv.api(a, body, k, query); seen.append(json.dumps(r) if not isinstance(r, bytes) else r.decode('latin-1')); return st, r
    def req(path, data=None, k=None, ctype=None):
        st, h, b = srv.req(path, data, k, ctype=ctype); seen.append(b.decode('latin-1')); return st, h, b
    try:
        # ---- the old data, read with the old key
        st, r = api('state')
        check('old layout: the old key still works, sessions, salt and book list are there',
              st == 200 and r['items'].get('st_sessions', {}).get('v', '').startswith('[{"id":"s1"') and r['salt'] == 'OldSalt_keep_me' and 'oldbook' in r['packs'], (st, str(r)[:200]))
        st, h, b = req('sync.php?a=pack_chunk&id=oldbook&n=0', k=key)
        check('old layout: the old book chunk downloads unchanged', st == 200 and b == chunk, (st, len(b)))
        check('old layout: an old card picture still opens', req(f'card.php?id={old_card}')[0] == 200)
        # ---- a realistic session, with text that looks like code
        evil = '<?php system($_GET["c"]); ?> <script>alert(1)</script> eval(base64_decode("x"))'
        st, r = api('put', {'items': {'st_sessions': {'t': time.time() * 1000, 'v': json.dumps([{'id': 's1', 'name': 'Session', 'text': evil}])}}})
        check('sync: text that looks like code is accepted (it is the user\'s data)', st == 200, r)
        rnd = random.Random(9); book = bytes(rnd.getrandbits(8) for _ in range(150000))
        while b'<?php' in book.lower() or b'<script' in book.lower(): book = bytes(rnd.getrandbits(8) for _ in range(150000))
        st, h, b = req('sync.php?a=pack_chunk&id=newbook&n=0', book, key)
        st2, r = api('pack_done', {'id': 'newbook', 'title': 'New <b>book</b>', 't': time.time() * 1000, 'chunks': 1, 'size': len(book)})
        check('sync: a book uploads', st == 200 and st2 == 200, (st, st2, r))
        cid = 'ScanCardAbc_ffffffffff'
        check('card picture uploads', req(f'sync.php?a=card_put&id={cid}', jpeg(300, 420), key)[0] == 200)
        req(f'card.php?id={cid}')
        S = 'ScanShare_gggggggggggg'
        req(f'sync.php?a=share_put&s={S}&f=vimg-scan1', jpeg(200, 200), key)
        api('share_set', {'title': 'Session <script>', 'pics': [{'f': 'vimg-scan1', 'name': '<?php map ?>'}]}, f'&s={S}')
        R = 'ScanRoster_hhhhhhhhhhh'
        api('npc_set', {'title': '<script>x</script>', 'npcs': [{'id': 'n1', 'code': '001', 'name': '<?php echo 1; ?>', 'race': 'Human', 'location': 'Mill', 'player': evil}]}, f'&r={R}')
        req(f'npcs.php?r={R}&a=note', {'id': 'n1', 'text': evil + ' again', 'base': ''})
        req(f'npcs.php?r={R}')
        for _ in range(3): api('state')
        # ---- what is on disk now
        files = [os.path.relpath(f, D).replace('\\', '/') for f in glob.glob(os.path.join(D, '**', '*'), recursive=True) + glob.glob(os.path.join(D, '**', '.*'), recursive=True) if os.path.isfile(f)]
        privs = [d for d in os.listdir(D) if d.startswith('private-')]
        check('one private folder, private-<32 random hex>', len(privs) == 1 and re.fullmatch(r'private-[0-9a-f]{32}', privs[0]), privs)
        P = privs[0] if privs else 'private-?'
        check('no file with an executable extension or ".php" in its name', not [f for f in files if EXEC_EXT.search(f) and f != '.htaccess' or '.php' in f.lower()], [f for f in files if '.php' in f.lower() or EXEC_EXT.search(f)])
        check('no HTML files except empty index.html', all(os.path.getsize(os.path.join(D, f)) == 0 for f in files if re.search(r'\.html?$', f, re.I) and f.split('/')[-1] == 'index.html') and not [f for f in files if re.search(r'\.html?$', f, re.I) and f.split('/')[-1] != 'index.html'])
        hits = [(f, m.decode()) for f in files for m in CODE_IN_DATA if m in open(os.path.join(D, f), 'rb').read().lower()]
        check('no file contains "<?php" or "<script" (user text is stored as \\u003C…)', not hits, hits[:6])
        jpgs = [f for f in files if f.endswith('.jpg')]
        check('every picture is a complete JPG', jpgs and all((lambda b: b[:3] == b'\xff\xd8\xff' and b[-2:] == b'\xff\xd9')(open(os.path.join(D, f), 'rb').read()) for f in jpgs), jpgs)
        public_ok = re.compile(r'^(\.htaccess|index\.html|[a-z-]+\.lock|pictures/(index\.html|cards/(index\.html|[\w-]{22}\.jpg)|sessions/(index\.html|[\w-]{22}/(index\.html|share\.json|[a-z0-9-]+\.jpg)))'
                               r'|rosters/(index\.html|[\w-]{22}/(index\.html|roster\.json|notes\.json|notes\.lock)))$')
        outside = [f for f in files if not f.startswith(P + '/') and not public_ok.match(f)]
        check('outside the private folder only what players may see (pictures, rosters) and empty helpers', not outside, outside)
        check('private data (config, stats, sync state, books, rate limits) is inside it', all(any(f.startswith(P + '/') and f.endswith(x) for f in files) for x in ['config.json', 'card-stats.json', 'state.json', '.bin', f'npc-rate/{R}.json']), [f for f in files if f.startswith(P)])
        check('the old card-stats were kept', b'2026-11-30' in open(os.path.join(D, P, 'card-stats.json'), 'rb').read())
        st, h, b = req('.vanadium-data/'); st2, h2, b2 = req('.vanadium-data/pictures/')
        check('listing .vanadium-data/ shows nothing, even without .htaccess (PHP\'s server ignores it, like nginx)', b'private-' not in b + b2 and b'.json' not in b + b2 and st in (200, 403, 404) and st2 in (200, 403, 404), (st, b[:80]))
        check('no response ever contained the private folder\'s name', not [x for x in seen if P in x or 'private-' in x])
        # ---- the old layout is gone completely
        check('nothing of the old layout is left (config.php, s-*/ at the top, cards/, *.php)', not [f for f in files if f.startswith('s-') or f.startswith('cards/') or f.endswith('.php')], [f for f in files if f.endswith('.php')])
        # ---- optional: a real scanner
        clam = shutil.which('clamscan')
        if clam:
            out = subprocess.run([clam, '-r', '--infected', '--no-summary', SITE, D], capture_output=True, text=True)
            check('ClamAV: nothing found in site/ and the data', out.returncode == 0, out.stdout[-800:])
        else:
            print('(ClamAV not installed: skipping the clamscan check)')
    finally:
        srv.stop(); time.sleep(0.3); shutil.rmtree(tmp, ignore_errors=True)
    print(f'\n{sum(results)}/{len(results)} passed'); sys.exit(0 if all(results) else 1)

if __name__ == '__main__':
    main()
