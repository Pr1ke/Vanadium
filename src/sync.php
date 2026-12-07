<?php
/*
 * Vanadium sync server (PHP). Keeps app data and imported books in step across devices.
 *
 * Every sync key owns a private "space". The data lives in .vanadium-data/ inside the
 * web root (shared hosts often have nothing above it), protected three ways:
 *   1. .htaccess denies all web access to the folder (Apache / LiteSpeed),
 *   2. private data sits in .vanadium-data/private-<32 random hex>/, a name that is never sent
 *      anywhere and can't be listed (index.html, Options -Indexes): it can't be requested
 *      even where .htaccess is ignored (nginx),
 *   3. a space's folder name is sha256(key), so it can't be guessed either.
 * Files are plain data (.json, .bin, .jpg). This script never writes a .php file: hosts'
 * malware scanners flag PHP files written by a script that hold data (older versions stored
 * everything as "guarded" .php files, an exit line + the data; migrate_private() converts them).
 * Pictures and rosters are meant for players (QR codes): .vanadium-data/pictures/ (cards/,
 * sessions/) and rosters/ (see card.php, pics.php, npcs.php). Back up .vanadium-data/ to keep
 * everything; the updater never touches it.
 * Data from one key is never readable with another key.
 *
 * The first key ever created on a server becomes the owner. After that new keys can only
 * be created if the owner allows it (so strangers can't fill the disk).
 * Lost the owner key? Delete .vanadium-data/config.php via FTP to reset ownership.
 *
 * API: sync.php?a=<action>, key in the X-Sync-Key header.
 *   POST create                  → {key}
 *   GET  state&since=<rev>       → {rev, items:{k:{t,v}}, packs:{id:meta}, owner, open, usage, quota}
 *   POST put  {items:{k:{t,v}}}  → {rev, rejected:{k:{t,v}}}  (last write wins by t)
 *   POST pack_chunk&id&n (body = raw bytes)
 *   POST pack_done {id,title,t,chunks,size}
 *   GET  pack_chunk&id&n         → raw bytes
 *   POST pack_del {id,t}
 *   POST rotate                  → {key}   (new key, same data; old key stops working)
 *   POST setopen {open}          (owner only)
 *   POST card_has {ids}          → {have:[ids already uploaded]}
 *   POST card_put&id (body = JPG) stores a public card image (see card.php) as pictures/cards/<id>.jpg
 *   POST card_clear              deletes all card images of this key (printed QR codes stop working)
 *   POST share_has&s {}          → {have:[picture ids]}   session pictures shared with players (see pics.php)
 *   POST share_put&s&f (body = JPG) stores pictures/sessions/<s>/<f>.jpg
 *   POST share_set&s {title, pics:[{f, name}]}  writes the list players see; pictures not in it are deleted
 *   POST share_del&s             stops sharing: deletes the folder
 *   A share belongs to the key that created it; other keys can't change it.
 *   POST npc_set&r {title, npcs:[{id, code, name, race, location, player}]}  publishes the NPC roster players see
 *        (npcs.php; never GM notes). "player" only seeds notes the server doesn't have yet. → {notes:{id:{text,t}}}
 *   POST npc_del&r               stops sharing the roster (deletes it and the players' notes)
 */

const QUOTA = 1024 * 1024 * 1024;   // bytes per space
const CHUNK_MAX = 4 * 1024 * 1024;  // client sends 1 MB chunks
const FAIL_LIMIT = 30;              // unknown-key attempts per IP per 15 minutes
const CREATE_LIMIT = 5;             // new spaces per IP per day (only when the owner allows others)
const JF = JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE | JSON_HEX_TAG;   // HEX_TAG: stored text never holds a literal "<?php" or "<script" (scanners match those in any file)
const GUARD = "<?php http_response_code(404); exit; ?>\n";   // only to read data stored by older versions

@ini_set('display_errors', '0');
header('Cache-Control: no-store');
header('X-Content-Type-Options: nosniff');

$DATA = __DIR__ . '/.vanadium-data';

function fail(int $code, string $msg): void { http_response_code($code); header('Content-Type: application/json'); echo json_encode(['error' => $msg]); exit; }
function ok(array $r): void { header('Content-Type: application/json'); echo json_encode($r, JF); exit; }

// ---- data files: plain bytes, written atomically ----
function bread(string $f): ?string { $s = @file_get_contents($f); return $s === false ? null : $s; }
function bwrite(string $f, string $data): void {
    $tmp = dirname($f) . '/.tmp-' . bin2hex(random_bytes(4));
    if (file_put_contents($tmp, $data) === false || !rename($tmp, $f)) { @unlink($tmp); fail(500, 'cannot write sync data (is the folder writable by PHP?)'); }
}
function jread(string $f): array { $j = json_decode((string)bread($f), true); return is_array($j) ? $j : []; }
function jwrite(string $f, array $j): void { bwrite($f, json_encode($j, JF)); }
function unguard(string $f): ?string { $s = @file_get_contents($f); return $s !== false && strncmp($s, GUARD, strlen(GUARD)) === 0 ? substr($s, strlen(GUARD)) : null; }   // old .php data file
// lock a file for the rest of the request (released automatically on exit)
function lock(string $f) { $fp = fopen($f . '.lock', 'c'); if (!$fp || !flock($fp, LOCK_EX)) fail(500, 'cannot lock'); return $fp; }

function ensure_data_dir(string $DATA): void {
    if (!is_dir($DATA) && !@mkdir($DATA, 0700, true)) fail(500, 'cannot create .vanadium-data (is the folder writable by PHP?)');
    if (!is_file("$DATA/.htaccess"))
        file_put_contents("$DATA/.htaccess", "# Vanadium sync data: never serve anything from here\n<IfModule mod_authz_core.c>\n  Require all denied\n</IfModule>\n<IfModule !mod_authz_core.c>\n  Order allow,deny\n  Deny from all\n</IfModule>\nOptions -Indexes\n");
    if (!is_file("$DATA/index.html")) file_put_contents("$DATA/index.html", '');
}
// the private folder: found by listing .vanadium-data (which the web can't), created once
function priv_dir(string $DATA): ?string {
    $find = function () use ($DATA) { foreach (@scandir($DATA) ?: [] as $f) if (preg_match('/^private-[0-9a-f]{32}$/', $f) && is_dir("$DATA/$f")) return "$DATA/$f"; return null; };
    if ($p = $find()) return $p;
    $fp = @fopen("$DATA/private.lock", 'c'); if ($fp) flock($fp, LOCK_EX);
    if (!($p = $find())) { $p = "$DATA/private-" . bin2hex(random_bytes(16)); if (@mkdir($p, 0700)) @file_put_contents("$p/index.html", ''); else $p = null; }
    if ($fp) { flock($fp, LOCK_UN); fclose($fp); }
    return $p;
}
// Data stored by older versions as guarded .php files → plain files in the private folder. Config, spaces and
// states at once (cheap: spaces are renamed); book chunks a few seconds per request (and on demand, chunk()).
function migrate_private(string $DATA, string $PRIV): void {
    $old = glob("$DATA/s-*", GLOB_ONLYDIR) ?: [];
    $todo = $old || is_file("$DATA/config.php") || is_file("$DATA/card-stats.php") || is_file("$DATA/ratelimit.php") || glob("$PRIV/s-*/*.php") || glob("$DATA/rosters/*/rate.php");
    if (!$todo) return;
    $conv = function (string $from, string $to) {
        if (is_file($to)) { @unlink($from); return; }
        $d = unguard($from); $tmp = dirname($to) . '/.tmp-' . bin2hex(random_bytes(4));
        if ($d !== null && @file_put_contents($tmp, $d) !== false && @rename($tmp, $to)) @unlink($from); else @unlink($tmp);
    };
    $fp = fopen("$DATA/migrate.lock", 'c'); if (!$fp || !flock($fp, LOCK_EX)) return;
    if (is_file("$DATA/config.php")) $conv("$DATA/config.php", "$PRIV/config.json");
    if (is_file("$DATA/card-stats.php")) {
        $all = jread("$PRIV/card-stats.json"); $o = json_decode((string)unguard("$DATA/card-stats.php"), true);
        foreach (is_array($o) ? $o : [] as $day => $v) if (is_array($v)) $all[$day] = [($all[$day][0] ?? 0) + (int)($v[0] ?? 0), ($all[$day][1] ?? 0) + (int)($v[1] ?? 0)];
        if (@file_put_contents("$PRIV/card-stats.json", json_encode($all)) !== false) @unlink("$DATA/card-stats.php");
    }
    foreach ($old as $d) { $b = basename($d); if (preg_match('/^s-[0-9a-f]{64}$/', $b) && !file_exists("$PRIV/$b")) @rename($d, "$PRIV/$b"); }
    foreach (glob("$PRIV/s-*", GLOB_ONLYDIR) ?: [] as $d) if (is_file("$d/state.php")) $conv("$d/state.php", "$d/state.json");
    foreach (array_merge(["$DATA/ratelimit.php", "$DATA/config.php.lock", "$DATA/ratelimit.php.lock", "$DATA/card-stats.php.lock"],
        glob("$PRIV/s-*/*.php.lock") ?: [], glob("$PRIV/s-*/*.php.tmp*") ?: [], glob("$DATA/rosters/*/rate.php") ?: []) as $f) @unlink($f);
    flock($fp, LOCK_UN); fclose($fp);
    $cfp = fopen("$DATA/migrate-chunks.lock", 'c');   // book chunks: one request at a time, at most ~4 s each
    if ($cfp && flock($cfp, LOCK_EX | LOCK_NB)) {
        $t0 = microtime(true);
        foreach (glob("$PRIV/s-*/p-*.php") ?: [] as $f) { if (microtime(true) - $t0 > 4) break; $conv($f, substr($f, 0, -4) . '.bin'); }
        flock($cfp, LOCK_UN);
    }
    if ($cfp) fclose($cfp);
}
// a book chunk's file (converted now if an older version stored it)
function chunk(string $dir, string $pid, $n): string {
    $f = "$dir/p-$pid-$n.bin";
    if (!is_file($f) && is_file("$dir/p-$pid-$n.php")) { $d = unguard("$dir/p-$pid-$n.php"); if ($d !== null && @file_put_contents($f, $d) !== false) @unlink("$dir/p-$pid-$n.php"); }
    return $f;
}

function is_https(): bool {
    if (!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off') return true;
    if (strtolower($_SERVER['HTTP_X_FORWARDED_PROTO'] ?? '') === 'https') return true;
    return in_array($_SERVER['REMOTE_ADDR'] ?? '', ['127.0.0.1', '::1'], true); // local testing
}

function new_key(): string {   // 43 characters of A-Z a-z 0-9 - _ (258 random bits)
    $abc = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'; $k = '';
    foreach (str_split(random_bytes(43)) as $c) $k .= $abc[ord($c) & 63];
    return $k;
}
function space_id(string $key): string { return hash('sha256', 'vanadium-sync:' . $key); }

// ---- per-IP rate limiting for unknown keys and new spaces ----
function rl_hit(string $DATA, string $kind, int $limit, int $window): bool {
    $f = "$DATA/ratelimit.json"; $fp = lock($f);
    $rl = jread($f); $now = time(); $ip = hash('sha256', $_SERVER['REMOTE_ADDR'] ?? '?');
    foreach ($rl as $k => $v) if ($v[1] + 86400 < $now) unset($rl[$k]);   // forget old entries
    $id = "$kind:$ip"; $e = $rl[$id] ?? [0, $now];
    if ($e[1] + $window < $now) $e = [0, $now];
    $e[0]++; $rl[$id] = $e; jwrite($f, $rl);
    flock($fp, LOCK_UN);
    return $e[0] <= $limit;
}
function rl_blocked(string $DATA, string $kind, int $limit, int $window): bool {
    $rl = jread("$DATA/ratelimit.json"); $ip = hash('sha256', $_SERVER['REMOTE_ADDR'] ?? '?');
    $e = $rl["$kind:$ip"] ?? null;
    return $e && $e[1] + $window >= time() && $e[0] >= $limit;
}

function dir_size(string $dir): int { $n = 0; foreach (glob("$dir/*") ?: [] as $f) $n += is_file($f) ? filesize($f) : 0; return $n; }
// ---- pictures: plain JPGs (never .php), checked to really be a JPG ----
function pic_dir(string $DATA, string $sub): string {
    $d = "$DATA/pictures/$sub";
    if (!is_dir($d) && !@mkdir($d, 0700, true)) fail(500, 'cannot create the pictures folder (is .vanadium-data writable by PHP?)');
    foreach (["$DATA/pictures", $d] as $x) if (!is_file("$x/index.html")) @file_put_contents("$x/index.html", '');
    return $d;
}
function valid_jpeg(string $b): bool {
    $n = strlen($b);
    if ($n < 100 || $n > CHUNK_MAX) return false;
    if (bin2hex(substr($b, 0, 3)) !== 'ffd8ff' || bin2hex(substr($b, -2)) !== 'ffd9') return false;   // JPG start / end markers
    foreach (['<?php', '<script'] as $code) if (stripos($b, $code) !== false) return false;   // never store anything a scanner reads as code
    $i = @getimagesizefromstring($b);
    return is_array($i) && ($i[2] ?? 0) === IMAGETYPE_JPEG && $i[0] > 0 && $i[1] > 0 && $i[0] <= 10000 && $i[1] <= 10000;
}
function pwrite(string $f, string $data): void {
    $tmp = dirname($f) . '/.tmp-' . bin2hex(random_bytes(4));
    if (file_put_contents($tmp, $data) === false || !rename($tmp, $f)) { @unlink($tmp); fail(500, 'cannot write the picture (is .vanadium-data writable by PHP?)'); }
}
// card pictures used to be .vanadium-data/cards/<id>.php (guard line + JPG): move them to pictures/cards/<id>.jpg
function migrate_cards(string $DATA, string $PRIV): void {
    $old = "$DATA/cards"; if (!is_dir($old)) return;
    $new = pic_dir($DATA, 'cards');
    foreach (glob("$old/*.php") ?: [] as $f) {
        $b = basename($f, '.php');
        if ($b === 'stats') {   // view counts: add them to the new file
            $fp = fopen("$PRIV/card-stats.json.lock", 'c'); if ($fp) flock($fp, LOCK_EX);
            $all = jread("$PRIV/card-stats.json"); $o = json_decode((string)unguard($f), true);
            foreach (is_array($o) ? $o : [] as $day => $v) if (is_array($v)) $all[$day] = [($all[$day][0] ?? 0) + (int)($v[0] ?? 0), ($all[$day][1] ?? 0) + (int)($v[1] ?? 0)];
            if (@file_put_contents("$PRIV/card-stats.json", json_encode($all)) !== false) @unlink($f);
            if ($fp) { flock($fp, LOCK_UN); fclose($fp); }
            continue;
        }
        if (!preg_match('/^[A-Za-z0-9_-]{22}$/', $b)) continue;
        $s = @file_get_contents($f);
        if ($s === false || strncmp($s, GUARD, strlen(GUARD)) !== 0) continue;
        if (is_file("$new/$b.jpg") || @file_put_contents("$new/$b.jpg", substr($s, strlen(GUARD))) !== false) @unlink($f);
    }
    foreach (array_merge(glob("$old/*.lock") ?: [], glob("$old/*.tmp*") ?: [], ["$old/index.html"]) as $f) @unlink($f);
    @rmdir($old);
}
function clip(string $s, int $n): string { return preg_match('/^.{0,' . $n . '}/su', $s, $m) ? $m[0] : substr($s, 0, $n); }   // first n characters (UTF-8)
function str($v): string { return is_string($v) || is_int($v) || is_float($v) ? (string)$v : ''; }   // arrays/objects from ?x[]= or JSON → ''
// all bytes a key uses: its space + card pictures + shared session pictures + NPC rosters
function used(string $dir, array $st): int { return dir_size($dir) + array_sum($st['cards'] ?? []) + array_sum($st['shares'] ?? []) + array_sum($st['rosters'] ?? []); }
function body_json(): array { $j = json_decode((string)file_get_contents('php://input'), true); return is_array($j) ? $j : []; }
function valid_pack_id($id): bool { return is_string($id) && preg_match('/^[A-Za-z0-9_-]{1,120}$/', $id) === 1; }

// ---------------------------------------------------------------------------
if (!is_https()) fail(403, 'Sync needs HTTPS, so your key is never sent unencrypted.');
ensure_data_dir($DATA);
$PRIV = priv_dir($DATA); if (!$PRIV) fail(500, 'cannot create the private data folder (is .vanadium-data writable by PHP?)');
migrate_private($DATA, $PRIV);
migrate_cards($DATA, $PRIV);
$a = $_GET['a'] ?? '';
$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
if ($method !== 'GET' && $method !== 'POST') fail(405, 'method not allowed');
// pack_chunk takes GET (download) and POST (upload); state is GET; everything else changes data and must be POST
if ($a === 'state' && $method !== 'GET') fail(405, 'use GET');
if (!in_array($a, ['state', 'pack_chunk'], true) && $method !== 'POST') fail(405, 'use POST');

$CFG = "$PRIV/config.json";

if ($a === 'create') {
    $fp = lock($CFG); $cfg = jread($CFG);
    if (!empty($cfg['owner'])) {
        if (empty($cfg['open'])) fail(403, 'This server only allows its owner to create sync keys. Ask the owner, or connect with an existing key.');
        if (!rl_hit($PRIV, 'create', CREATE_LIMIT, 86400)) fail(429, 'Too many new keys from this address today.');
    }
    $key = new_key(); $id = space_id($key); $dir = "$PRIV/s-$id";
    if (!@mkdir($dir, 0700)) fail(500, 'cannot create space');
    file_put_contents("$dir/index.html", '');
    jwrite("$dir/state.json", ['rev' => 0, 'items' => [], 'packs' => [], 'created' => time()]);
    if (empty($cfg['owner'])) { $cfg['owner'] = $id; $cfg['open'] = false; jwrite($CFG, $cfg); }
    ok(['key' => $key, 'owner' => $cfg['owner'] === $id]);
}

// everything else needs a valid key
$key = $_SERVER['HTTP_X_SYNC_KEY'] ?? '';
if (rl_blocked($PRIV, 'fail', FAIL_LIMIT, 900)) fail(429, 'Too many attempts with unknown keys. Try again in 15 minutes.');
if (!preg_match('/^[A-Za-z0-9_-]{43}$/', $key) || !is_dir($dir = "$PRIV/s-" . ($id = space_id($key)))) {
    rl_hit($PRIV, 'fail', FAIL_LIMIT, 900);
    fail(401, 'Unknown sync key.');
}
$ST = "$dir/state.json";
$cfg = jread($CFG);
$isOwner = ($cfg['owner'] ?? '') === $id;

switch ($a) {
case 'state': {
    $st = jread($ST); $since = (int)($_GET['since'] ?? 0); $items = [];
    if (empty($st['salt'])) {   // secret for card-image ids; kept when the key is replaced, so ids stay stable
        $fp = lock($ST); $st = jread($ST);
        if (empty($st['salt'])) { $st['salt'] = new_key(); jwrite($ST, $st); }
        flock($fp, LOCK_UN);
    }
    foreach ($st['items'] ?? [] as $k => $it) if (($it['r'] ?? 0) > $since) $items[$k] = ['t' => $it['t'], 'v' => $it['v']];
    $cards = $st['cards'] ?? [];
    $r = ['rev' => $st['rev'] ?? 0, 'items' => (object)$items, 'packs' => (object)($st['packs'] ?? []),
        'owner' => $isOwner, 'open' => !empty($cfg['open']), 'usage' => used($dir, $st), 'quota' => QUOTA,
        'cards' => ['count' => count($cards), 'bytes' => array_sum($cards)], 'salt' => $st['salt']];
    if ($isOwner) {   // traffic on card.php over the last 30 days (all keys; written by card.php)
        $views = 0; $sent = 0; $cut = date('Y-m-d', time() - 30 * 86400);
        foreach (jread("$PRIV/card-stats.json") as $day => $v) if ($day >= $cut) { $views += $v[0]; $sent += $v[1]; }
        $r['cardTraffic'] = ['views' => $views, 'bytes' => $sent];
    }
    ok($r);
}
case 'put': {
    $in = body_json()['items'] ?? [];
    if (!is_array($in)) fail(400, 'bad items');
    $fp = lock($ST); $st = jread($ST); $rev = $st['rev'] ?? 0; $rejected = [];
    foreach ($in as $k => $it) {
        if (!is_string($k) || strlen($k) > 200 || !is_array($it) || !is_numeric($it['t'] ?? null)) continue;
        $v = $it['v'] ?? null;
        if ($v !== null && !is_string($v)) continue;
        $cur = $st['items'][$k] ?? null;
        if ($cur && $cur['t'] >= $it['t']) { if ($cur['t'] > $it['t']) $rejected[$k] = ['t' => $cur['t'], 'v' => $cur['v']]; continue; }
        $st['items'][$k] = ['t' => (float)$it['t'], 'v' => $v, 'r' => ++$rev];
    }
    $st['rev'] = $rev;
    if (strlen(json_encode($st, JF)) + used($dir, $st) > QUOTA) fail(413, 'Sync storage is full.');
    jwrite($ST, $st);
    ok(['rev' => $rev, 'rejected' => (object)$rejected]);
}
case 'pack_chunk': {
    $pid = $_GET['id'] ?? ''; $n = str($_GET['n'] ?? '');
    if (!valid_pack_id($pid) || !preg_match('/^\d{1,6}$/', $n)) fail(400, 'bad chunk');
    $f = chunk($dir, $pid, $n);
    if ($method === 'GET') {
        $data = bread($f);
        if ($data === null) fail(404, 'no such chunk');
        header('Content-Type: application/octet-stream'); echo $data; exit;
    }
    $data = file_get_contents('php://input');
    if ($data === false || $data === '' || strlen($data) > CHUNK_MAX) fail(400, 'bad chunk size');
    if (used($dir, jread($ST)) + strlen($data) > QUOTA) fail(413, 'Sync storage is full.');
    bwrite($f, $data); @unlink("$dir/p-$pid-$n.php");
    ok(['ok' => true]);
}
case 'pack_done': {
    $b = body_json(); $pid = $b['id'] ?? ''; $chunks = (int)($b['chunks'] ?? 0);
    if (!valid_pack_id($pid) || $chunks < 1) fail(400, 'bad pack');
    for ($i = 0; $i < $chunks; $i++) if (!is_file(chunk($dir, $pid, $i))) fail(400, "chunk $i missing");
    $fp = lock($ST); $st = jread($ST);
    $old = $st['packs'][$pid] ?? null;
    if ($old && !empty($old['deleted']) && $old['t'] >= ($b['t'] ?? 0)) fail(409, 'pack was deleted on another device');
    for ($i = $chunks; is_file("$dir/p-$pid-$i.bin") || is_file("$dir/p-$pid-$i.php"); $i++) { @unlink("$dir/p-$pid-$i.bin"); @unlink("$dir/p-$pid-$i.php"); }   // leftovers of an older upload
    $st['rev'] = ($st['rev'] ?? 0) + 1;
    $st['packs'][$pid] = ['t' => (float)($b['t'] ?? time() * 1000), 'title' => substr((string)($b['title'] ?? $pid), 0, 200),
                          'chunks' => $chunks, 'size' => (int)($b['size'] ?? 0), 'r' => $st['rev']];
    jwrite($ST, $st);
    ok(['ok' => true]);
}
case 'pack_del': {
    $b = body_json(); $pid = $b['id'] ?? '';
    if (!valid_pack_id($pid)) fail(400, 'bad pack');
    $fp = lock($ST); $st = jread($ST);
    foreach (array_merge(glob("$dir/p-$pid-*.bin") ?: [], glob("$dir/p-$pid-*.php") ?: []) as $f) @unlink($f);
    $st['rev'] = ($st['rev'] ?? 0) + 1;
    $st['packs'][$pid] = ['t' => (float)($b['t'] ?? time() * 1000), 'deleted' => true, 'r' => $st['rev']];
    jwrite($ST, $st);
    ok(['ok' => true]);
}
case 'rotate': {
    $cfp = lock($CFG); $fp = lock($ST);
    $nk = new_key(); $nid = space_id($nk);
    if (!rename($dir, "$PRIV/s-$nid")) fail(500, 'cannot rotate key');
    $cfg = jread($CFG);
    if (($cfg['owner'] ?? '') === $id) { $cfg['owner'] = $nid; jwrite($CFG, $cfg); }
    ok(['key' => $nk]);
}
// ---- card images (public JPGs behind the QR codes on printed card backs; served by card.php) ----
case 'card_has': {
    $ids = body_json()['ids'] ?? [];
    $st = jread($ST); $have = [];
    foreach (is_array($ids) ? $ids : [] as $cid)
        if (is_string($cid) && preg_match('/^[A-Za-z0-9_-]{22}$/', $cid) && isset($st['cards'][$cid]) && is_file("$DATA/pictures/cards/$cid.jpg")) $have[] = $cid;
    ok(['have' => $have]);
}
case 'card_put': {
    $cid = str($_GET['id'] ?? '');
    if (!preg_match('/^[A-Za-z0-9_-]{22}$/', $cid)) fail(400, 'bad card id');
    $data = file_get_contents('php://input');
    if ($data === false || !valid_jpeg($data)) fail(400, 'not a JPG (or larger than 4 MB)');
    $fp = lock($ST); $st = jread($ST);
    if (used($dir, $st) - ($st['cards'][$cid] ?? 0) + strlen($data) > QUOTA) fail(413, 'Sync storage is full.');
    pwrite(pic_dir($DATA, 'cards') . "/$cid.jpg", $data);
    $st['cards'][$cid] = strlen($data);
    jwrite($ST, $st);
    ok(['ok' => true]);
}
// ---- session pictures for players (public through pics.php) ----
case 'share_has': case 'share_put': case 'share_set': case 'share_del': {
    $sid = $_GET['s'] ?? '';
    if (!is_string($sid) || !preg_match('/^[A-Za-z0-9_-]{22}$/', $sid)) fail(400, 'bad share id');
    $fp = lock($ST); $st = jread($ST);
    $sd = "$DATA/pictures/sessions/$sid";
    $mine = isset($st['shares'][$sid]);
    if (!$mine && is_dir($sd)) fail(403, 'This share belongs to another sync key.');
    if ($a === 'share_has') {
        $have = [];
        foreach (glob("$sd/*.jpg") ?: [] as $f) $have[] = basename($f, '.jpg');
        ok(['have' => $have]);
    }
    if ($a === 'share_del') {
        foreach (is_dir($sd) ? scandir($sd) : [] as $f) if (is_file("$sd/$f")) @unlink("$sd/$f");
        @rmdir($sd);
        unset($st['shares'][$sid]); jwrite($ST, $st);
        ok(['ok' => true]);
    }
    if ($a === 'share_put') {
        $fid = $_GET['f'] ?? '';
        if (!is_string($fid) || !preg_match('/^[a-z0-9-]{1,40}$/', $fid)) fail(400, 'bad picture id');
        $data = file_get_contents('php://input');
        if ($data === false || !valid_jpeg($data)) fail(400, 'not a JPG (or larger than 4 MB)');
        if (used($dir, $st) + strlen($data) > QUOTA) fail(413, 'Sync storage is full.');
        pwrite(pic_dir($DATA, "sessions/$sid") . "/$fid.jpg", $data);
    } else {   // share_set
        $b = body_json(); $pics = [];
        $title = clip(trim(str($b['title'] ?? '')), 120) ?: 'Pictures';
        foreach (array_slice(is_array($b['pics'] ?? null) ? $b['pics'] : [], 0, 500) as $p) {
            $fid = is_array($p) ? ($p['f'] ?? '') : '';
            if (!is_string($fid) || !preg_match('/^[a-z0-9-]{1,40}$/', $fid) || !is_file("$sd/$fid.jpg")) continue;
            $pics[] = ['f' => $fid, 'name' => clip(trim(str($p['name'] ?? '')), 120) ?: 'Picture'];
        }
        $keep = array_column($pics, 'f');
        foreach (glob("$sd/*.jpg") ?: [] as $f) if (!in_array(basename($f, '.jpg'), $keep, true)) @unlink($f);
        $tmp = pic_dir($DATA, "sessions/$sid") . '/.tmp-' . bin2hex(random_bytes(4));
        if (file_put_contents($tmp, json_encode(['title' => $title, 'pics' => $pics, 't' => time()], JF)) === false || !rename($tmp, "$sd/share.json")) { @unlink($tmp); fail(500, 'cannot write the share'); }
    }
    $st['shares'][$sid] = dir_size($sd); jwrite($ST, $st);
    ok(['ok' => true]);
}
// ---- NPC roster for players (public through npcs.php: names, races, locations and the players' notes) ----
case 'npc_set': case 'npc_del': {
    $rid = $_GET['r'] ?? '';
    if (!is_string($rid) || !preg_match('/^[A-Za-z0-9_-]{22}$/', $rid)) fail(400, 'bad roster id');
    $fp = lock($ST); $st = jread($ST);
    $rd = "$DATA/rosters/$rid";
    if (!isset($st['rosters'][$rid]) && is_dir($rd)) fail(403, 'This roster belongs to another sync key.');
    if ($a === 'npc_del') {
        $nfp = is_dir($rd) ? fopen("$rd/notes.lock", 'c') : false; if ($nfp) flock($nfp, LOCK_EX);
        foreach (is_dir($rd) ? scandir($rd) : [] as $f) if ($f !== 'notes.lock' && is_file("$rd/$f")) @unlink("$rd/$f");
        if ($nfp) { flock($nfp, LOCK_UN); fclose($nfp); }
        @unlink("$rd/notes.lock"); @rmdir($rd); @unlink("$PRIV/npc-rate/$rid.json");
        unset($st['rosters'][$rid]); jwrite($ST, $st);
        ok(['ok' => true]);
    }
    $b = body_json(); $npcs = []; $seed = [];
    foreach (array_slice(is_array($b['npcs'] ?? null) ? $b['npcs'] : [], 0, 1000) as $n) {
        if (!is_array($n) || !is_string($n['id'] ?? null) || !preg_match('/^[A-Za-z0-9_-]{1,40}$/', $n['id'])) continue;
        $npcs[] = ['id' => $n['id'], 'code' => clip(trim(str($n['code'] ?? '')), 20), 'name' => clip(trim(str($n['name'] ?? '')), 120) ?: 'Unnamed',
            'race' => clip(trim(str($n['race'] ?? '')), 80), 'location' => clip(trim(str($n['location'] ?? '')), 120)];
        $seed[$n['id']] = clip(str($n['player'] ?? ''), 4000);
    }
    if (used($dir, $st) - ($st['rosters'][$rid] ?? 0) + strlen(json_encode($npcs, JF)) + strlen(json_encode($seed, JF)) > QUOTA) fail(413, 'Sync storage is full.');
    if (!is_dir($rd)) { if (!@mkdir($rd, 0700, true)) fail(500, 'cannot create the roster folder'); @file_put_contents("$rd/index.html", ''); @file_put_contents("$DATA/rosters/index.html", ''); }
    $put = function (string $f, array $j) use ($rd) { $tmp = "$rd/.tmp-" . bin2hex(random_bytes(4)); if (file_put_contents($tmp, json_encode($j, JF)) === false || !rename($tmp, "$rd/$f")) { @unlink($tmp); fail(500, 'cannot write the roster'); } };
    $put('roster.json', ['title' => clip(trim(str($b['title'] ?? '')), 120) ?: 'NPCs', 'npcs' => $npcs, 't' => time()]);
    $nfp = fopen("$rd/notes.lock", 'c'); if ($nfp) flock($nfp, LOCK_EX);   // npcs.php writes notes under the same lock
    $old = json_decode((string)@file_get_contents("$rd/notes.json"), true); if (!is_array($old)) $old = [];
    $notes = [];
    foreach ($npcs as $n) { $id = $n['id']; if (isset($old[$id])) $notes[$id] = $old[$id]; elseif ($seed[$id] !== '') $notes[$id] = ['text' => $seed[$id], 't' => time()]; }
    $put('notes.json', $notes);
    if ($nfp) { flock($nfp, LOCK_UN); fclose($nfp); }
    $st['rosters'][$rid] = dir_size($rd); jwrite($ST, $st);
    ok(['ok' => true, 'notes' => (object)$notes]);
}
case 'card_clear': {
    $fp = lock($ST); $st = jread($ST); $n = 0;
    foreach (array_keys($st['cards'] ?? []) as $cid) if (preg_match('/^[A-Za-z0-9_-]{22}$/', $cid) && @unlink("$DATA/pictures/cards/$cid.jpg")) $n++;
    $st['cards'] = [];
    jwrite($ST, $st);
    ok(['removed' => $n]);
}
case 'setopen': {
    if (!$isOwner) fail(403, 'Only the owner can change this.');
    $fp = lock($CFG); $cfg = jread($CFG); $cfg['open'] = !empty(body_json()['open']); jwrite($CFG, $cfg);
    ok(['open' => $cfg['open']]);
}
default:
    fail(400, 'unknown action');
}
