"""Runs the PHP server code (sync.php, card.php, ...) under PHP's built-in web server.

  python tests/php_test.py            (after npm run build; needs php on PATH, or PHP=path\\to\\php.exe)

Copies site/ to a temporary folder (its .vanadium-data/ is created there, never in site/) and checks:
card pictures are stored as plain .jpg files in .vanadium-data/pictures/cards/, only real JPGs are
accepted, card pictures stored by older versions (.vanadium-data/cards/<id>.php) are converted (by
card.php on first view and by sync.php on its next request) and printed QR links keep working.
Session pictures shared with players: sync.php share_* and the player page pics.php (escaping, one picture,
downloads with distinct safe names, a valid zip, other keys can't touch a share, stop sharing).
Prints PASS/FAIL per check; exits 1 on any failure.
"""
import glob, io, json, os, shutil, socket, subprocess, sys, tempfile, time, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
GUARD = b'<?php http_response_code(404); exit; ?>\n'
results = []
def check(name, ok, detail=''):
    results.append(bool(ok)); print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'  [{detail}]'))

def find_php():
    if os.environ.get('PHP'): return os.environ['PHP']
    p = shutil.which('php')
    if p: return p
    hits = glob.glob(os.path.expandvars(r'%LOCALAPPDATA%\Microsoft\WinGet\Packages\PHP.PHP*\php.exe'))
    if hits: return hits[0]
    sys.exit('php not found: install it or set PHP=path/to/php')

def jpeg(w=320, h=200, color=(46, 111, 216)):
    from PIL import Image
    b = io.BytesIO(); Image.new('RGB', (w, h), color).save(b, 'JPEG', quality=85); return b.getvalue()

class Server:
    def __init__(self, php, root):
        self.port = (lambda s: (s.bind(('127.0.0.1', 0)), s.getsockname()[1], s.close())[1])(socket.socket())
        self.p = subprocess.Popen([php, '-S', f'127.0.0.1:{self.port}', '-t', root], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try: socket.create_connection(('127.0.0.1', self.port), 0.2).close(); break
            except OSError: time.sleep(0.1)
    def req(self, path, data=None, key=None, method=None, ctype=None):
        headers = {}
        if key: headers['X-Sync-Key'] = key
        if isinstance(data, (dict, list)): data = json.dumps(data).encode(); headers['Content-Type'] = 'application/json'
        elif data is not None: headers['Content-Type'] = ctype or 'application/octet-stream'
        r = urllib.request.Request(f'http://127.0.0.1:{self.port}/{path}', data=data, headers=headers, method=method or ('POST' if data is not None else 'GET'))
        try:
            with urllib.request.urlopen(r) as resp: return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e: return e.code, dict(e.headers), e.read()
    def api(self, a, body=None, key=None, query=''):
        st, h, b = self.req(f'sync.php?a={a}{query}', body if body is not None else ({} if a not in ('state',) else None), key)
        try: return st, json.loads(b)
        except Exception: return st, b
    def stop(self): self.p.terminate()


def main():
    php = find_php()
    tmp = tempfile.mkdtemp(prefix='vanadium-php-'); root = os.path.join(tmp, 'site')
    shutil.copytree(os.path.join(ROOT, 'site'), root, ignore=shutil.ignore_patterns('.vanadium-*', 'img', 'vanadium-img'))
    D = os.path.join(root, '.vanadium-data')
    srv = Server(php, root)
    try:
        # ---- an old-format card picture, viewed before sync.php ever ran
        os.makedirs(os.path.join(D, 'cards')); old1 = 'OldCardOne_aaaaaaaaaaa'; j1 = jpeg(200, 300)
        open(os.path.join(D, 'cards', old1 + '.php'), 'wb').write(GUARD + j1)
        st, h, b = srv.req(f'card.php?id={old1}')
        check('card.php serves a picture stored the old way (.php)', st == 200 and h.get('Content-Type') == 'image/jpeg' and b == j1, (st, h.get('Content-Type')))
        check('...and converts it to pictures/cards/<id>.jpg', os.path.isfile(os.path.join(D, 'pictures', 'cards', old1 + '.jpg')) and not os.path.exists(os.path.join(D, 'cards', old1 + '.php')))
        st, h, b = srv.req(f'card.php?id={old1}')
        check('the QR link keeps working after the conversion', st == 200 and b == j1)
        check('card.php: unknown id -> 404', srv.req('card.php?id=Nope_bbbbbbbbbbbbbbbbbb')[0] == 404)
        check('card.php: bad id -> 404', srv.req('card.php?id=../config')[0] == 404)
        # ---- more old files + view stats, then the first sync.php request converts all of them
        old2 = 'OldCardTwo_ccccccccccc'; j2 = jpeg(100, 140, (200, 30, 30))
        open(os.path.join(D, 'cards', old2 + '.php'), 'wb').write(GUARD + j2)
        open(os.path.join(D, 'cards', 'stats.php'), 'wb').write(GUARD + b'{"2026-12-01":[3,1000]}')
        st, r = srv.api('create')
        key = r.get('key') if isinstance(r, dict) else None
        check('sync.php: create a key', st == 200 and key, (st, r))
        check('sync.php converts all old card pictures and removes the old cards/ folder',
              open(os.path.join(D, 'pictures', 'cards', old2 + '.jpg'), 'rb').read() == j2 and not os.path.exists(os.path.join(D, 'cards')), os.listdir(D))
        check('view statistics are kept (card-stats.php)', b'2026-12-01' in open(os.path.join(D, 'card-stats.php'), 'rb').read())
        # ---- uploads
        st, r = srv.api('state', key=key); salt = r.get('salt')
        cid = 'NewCardAbc_ddddddddddd'; j3 = jpeg(630, 880, (60, 160, 60))
        st, h, b = srv.req(f'sync.php?a=card_put&id={cid}', j3, key)
        check('card_put stores a plain .jpg (same bytes, no PHP in front)', st == 200 and open(os.path.join(D, 'pictures', 'cards', cid + '.jpg'), 'rb').read() == j3, (st, b[:100]))
        check('card.php serves the new picture', srv.req(f'card.php?id={cid}')[2] == j3)
        st, r = srv.api('card_has', {'ids': [cid, old1, 'x']}, key)
        check('card_has finds it', st == 200 and r.get('have') == [cid], r)
        bad = {
            'not a JPG': b'GIF89a' + b'0' * 300,
            'JPG header with PHP code inside': j3[:-2] + b'<?php system($_GET["c"]); ?>' + b'\xff\xd9',
            'JPG header + junk': b'\xff\xd8\xff\xe0' + os.urandom(400) + b'\xff\xd9',
            'cut-off JPG': j3[:len(j3) // 2],
        }
        for name, data in bad.items():
            st, h, b = srv.req(f'sync.php?a=card_put&id=BadCard{len(name):02d}_eeeeeeeeeeee'[:39 + 13], data, key)
            check(f'card_put refuses: {name}', st == 400, (st, b[:80]))
        st, h, b = srv.req('sync.php?a=card_put&id=../../x', j3, key)
        check('card_put refuses a bad id', st == 400)
        check('no .php files and no leftovers in pictures/', [os.path.relpath(f, D) for f in glob.glob(os.path.join(D, 'pictures', '**', '*'), recursive=True) if os.path.isfile(f) and not f.endswith(('.jpg', 'index.html'))] == [])
        st, r = srv.api('state', key=key)
        check('state still reports card pictures', st == 200 and r['cards']['count'] == 1, r.get('cards'))
        st, r = srv.api('card_clear', {}, key)
        check('card_clear removes this key\'s pictures', st == 200 and r.get('removed') == 1 and not os.path.exists(os.path.join(D, 'pictures', 'cards', cid + '.jpg')))
        check('sync.php refuses requests without a key', srv.api('card_has', {'ids': []})[0] == 401)
        # ---- session pictures shared with players (sync.php share_* + pics.php)
        import zipfile, re as _re
        S = 'SessPics_abcdefghijklm'; pa, pb = jpeg(800, 500, (10, 120, 200)), jpeg(300, 300, (220, 180, 40))
        for f, data in [('vimg-aaaa1111', pa), ('vimg-bbbb2222', pb)]:
            st, h, b = srv.req(f'sync.php?a=share_put&s={S}&f={f}', data, key); assert st == 200, b
        st, r = srv.api('share_has', {}, key, f'&s={S}')
        check('share_put stores the pictures as .jpg; share_has lists them', st == 200 and sorted(r['have']) == ['vimg-aaaa1111', 'vimg-bbbb2222'] and os.path.isfile(os.path.join(D, 'pictures', 'sessions', S, 'vimg-aaaa1111.jpg')), r)
        st, r = srv.api('share_set', {'title': 'Session 3: The Mill', 'pics': [{'f': 'vimg-aaaa1111', 'name': 'Old mill map'}, {'f': 'vimg-bbbb2222', 'name': 'The <b>"miller"</b>'}, {'f': 'vimg-missing', 'name': 'x'}, 'junk']}, key, f'&s={S}')
        check('share_set accepts the list (skips unknown pictures and junk)', st == 200, r)
        st, h, page = srv.req(f'pics.php?s={S}'); page = page.decode('utf-8')
        check('player page: title, both pictures, download-all link', st == 200 and 'Session 3: The Mill' in page and page.count('<figure>') == 2 and 'Download all (2 pictures' in page, page[:300])
        check('player page escapes names and has no scripts', '&lt;b&gt;&quot;miller&quot;&lt;/b&gt;' in page and '<b>"miller"' not in page and '<script' not in page.lower() and "default-src 'none'" in h.get('Content-Security-Policy', ''))
        st, h, b = srv.req(f'pics.php?s={S}&f=vimg-aaaa1111')
        check('one picture inline', st == 200 and h.get('Content-Type') == 'image/jpeg' and b == pa and h.get('Content-Disposition', '').startswith('inline'))
        st, h, b = srv.req(f'pics.php?s={S}&f=vimg-aaaa1111&dl=1')
        cd = h.get('Content-Disposition', '')
        check('download name: "<session> - <picture> (<id>).jpg", safe for every system', cd.startswith('attachment') and 'filename="Session 3 The Mill - Old mill map (1111).jpg"' in cd, cd)
        st, h, b = srv.req(f'pics.php?s={S}&zip=1')
        z = zipfile.ZipFile(io.BytesIO(b)); names = z.namelist()
        check('"Download all" is a valid zip with distinct file names', st == 200 and z.testzip() is None and len(names) == 2 and len(set(names)) == 2 and z.read(names[0]) == pa and int(h.get('Content-Length', 0)) == len(b), names)
        check('zip names: no characters that break on Windows/phones', all(not _re.search(r'[<>:"/\|?*]', n) for n in names), names)
        check('a picture that is not in the list -> 404', srv.req(f'pics.php?s={S}&f=vimg-missing')[0] == 404 and srv.req(f'pics.php?s={S}&f=../share')[0] == 404)
        srv.api('setopen', {'open': True}, key); st, r2 = srv.api('create'); key2 = r2['key']
        check('another sync key cannot change or delete the share', srv.req(f'sync.php?a=share_put&s={S}&f=vimg-evil', pa, key2)[0] == 403 and srv.api('share_set', {'pics': []}, key2, f'&s={S}')[0] == 403 and srv.api('share_del', {}, key2, f'&s={S}')[0] == 403)
        srv.api('share_set', {'title': 'Session 3: The Mill', 'pics': [{'f': 'vimg-bbbb2222', 'name': 'Miller'}]}, key, f'&s={S}')
        st, h, page = srv.req(f'pics.php?s={S}'); page = page.decode('utf-8')
        check('removing a picture from the list deletes it; one picture -> no zip button', page.count('<figure>') == 1 and 'Download all' not in page and not os.path.exists(os.path.join(D, 'pictures', 'sessions', S, 'vimg-aaaa1111.jpg')))
        st, r = srv.api('state', key=key)
        check('shared pictures count toward the storage of the key', st == 200 and r['usage'] > len(pb))
        st, r = srv.api('share_del', {}, key, f'&s={S}')
        check('stop sharing: the folder is gone and the page says so', st == 200 and not os.path.exists(os.path.join(D, 'pictures', 'sessions', S)) and srv.req(f'pics.php?s={S}')[0] == 404)
        check('bad share ids are refused', srv.req('pics.php?s=../../x')[0] == 404 and srv.api('share_has', {}, key, '&s=../x')[0] == 400)
    finally:
        srv.stop(); time.sleep(0.3); shutil.rmtree(tmp, ignore_errors=True)
    print(f'\n{sum(results)}/{len(results)} passed'); sys.exit(0 if all(results) else 1)

if __name__ == '__main__':
    main()
