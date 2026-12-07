<?php
/*
 * The NPC roster for players. The Game Master shares it from Vanadium (NPC Roster → Share with players,
 * uploaded through sync.php npc_set); the QR code / link points here:
 *   GET  npcs.php?r=<id>[&q=search]   the roster: ID, name, race, location (read only) and the players' notes
 *   POST npcs.php?r=<id>&a=note       save one NPC's player notes (form fields id, text, base). Anyone with the
 *                                     link may edit them. base = the note's time when the page was loaded: if
 *                                     someone saved in between, both texts are kept instead of one overwriting the other.
 *   GET  npcs.php?r=<id>&a=notes      all players' notes as JSON (the GM's app reads them)
 * GM notes never reach the server. Files: .vanadium-data/rosters/<id>/roster.json ({title, npcs:[{id, code, name,
 * race, location}], t}) and notes.json ({npcId: {text, t}}), written under rosters/<id>/notes.lock.
 * Ids are 22 random-looking characters derived from the Game Master's private key: they can't be guessed or listed.
 * Anyone with the link can change the player notes (by design): the GM's app keeps earlier versions, so vandalism can be
 * undone, and "New link" there retires a link that got around. Limits: 4000 characters per note, 4 MB per roster,
 * 60 saves per address (IPv6: per /64) per 10 minutes. No scripts on the page (strict CSP), never indexed.
 */
const NOTE_MAX = 4000;          // characters per note
const NOTES_MAX = 4 << 20;      // bytes of all notes of one roster together
const RATE = [60, 600];         // note saves per address per 10 minutes (per roster; IPv6: per /64 network)
@ini_set('display_errors', '0');
header('X-Content-Type-Options: nosniff');
header('Referrer-Policy: no-referrer');
header('X-Robots-Tag: noindex, nofollow');
header('Cache-Control: no-store');

function str($v): string { return is_string($v) || is_int($v) || is_float($v) ? (string)$v : ''; }   // ?x[]= / JSON objects → ''
// who is saving, for the rate limit: never stored in the clear; IPv6 grouped per /64 (one phone or home gets a whole /64)
function client(): string {
    $ip = (string)($_SERVER['REMOTE_ADDR'] ?? '?');
    if (filter_var($ip, FILTER_VALIDATE_IP, FILTER_FLAG_IPV6) && strpos($ip, '.') === false) $ip = substr(bin2hex(inet_pton($ip)), 0, 16) . '::/64';
    return substr(hash('sha256', 'vanadium-npc:' . $ip), 0, 16);
}
// the private folder (see sync.php): found by listing .vanadium-data, which the web can't
function priv_dir(string $DATA): ?string {
    $find = function () use ($DATA) { foreach (@scandir($DATA) ?: [] as $f) if (preg_match('/^private-[0-9a-f]{32}$/', $f) && is_dir("$DATA/$f")) return "$DATA/$f"; return null; };
    if ($p = $find()) return $p;
    if (!is_dir($DATA)) return null;
    $fp = @fopen("$DATA/private.lock", 'c'); if ($fp) flock($fp, LOCK_EX);
    if (!($p = $find())) { $p = "$DATA/private-" . bin2hex(random_bytes(16)); if (@mkdir($p, 0700)) @file_put_contents("$p/index.html", ''); else $p = null; }
    if ($fp) { flock($fp, LOCK_UN); fclose($fp); }
    return $p;
}

function h($s): string { return htmlspecialchars((string)$s, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8'); }
function clip(string $s, int $n): string { return preg_match('/^.{0,' . $n . '}/su', $s, $m) ? $m[0] : substr($s, 0, $n); }
function json_out(int $code, array $j): void { http_response_code($code); header('Content-Type: application/json'); echo json_encode($j, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE | JSON_HEX_TAG); exit; }
function page(int $code, string $title, string $body): void {
    http_response_code($code);
    header('Content-Type: text/html; charset=utf-8');
    header("Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'");
    echo '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">',
        '<title>', h($title), '</title><style>
:root{color-scheme:light dark;--bg:#f6f4f1;--card:#fff;--ink:#1d1b19;--ink2:#6b6560;--line:#e3ded8;--acc:#c8602a;--field:#fbfaf8}
@media(prefers-color-scheme:dark){:root{--bg:#161514;--card:#222120;--ink:#eeeae6;--ink2:#a49d96;--line:#353331;--acc:#e07a43;--field:#1a1918}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:900px;margin:0 auto;padding:22px 16px 40px}h1{font-size:26px;margin:0 0 4px}.sub{color:var(--ink2);margin:0 0 14px}
form.q{display:flex;gap:8px;margin:0 0 16px}input,textarea,button{font:inherit;color:inherit}
input[type=search]{flex:1;min-width:0;padding:9px 12px;border:1px solid var(--line);border-radius:8px;background:var(--field)}
button{background:var(--acc);color:#fff;border:0;border-radius:8px;padding:9px 14px;font-weight:600;cursor:pointer}
a.clear{align-self:center;color:var(--acc)}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:12px}
section h2{font-size:19px;margin:0}.code{color:var(--ink2);font-size:13px;font-weight:600;margin-right:6px}
.meta{color:var(--ink2);margin:2px 0 10px}.meta b{color:var(--ink);font-weight:600}
label{display:block;font-size:13px;font-weight:600;color:var(--ink2);margin-bottom:4px}
textarea{width:100%;min-height:80px;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--field);resize:vertical}
.row{display:flex;align-items:center;gap:10px;margin-top:8px}.ok{color:#3a8a3a;font-weight:600}.warn{color:#b9621c;font-weight:600}
.empty{color:var(--ink2)}footer{color:var(--ink2);font-size:12px;margin-top:28px}
</style></head><body><main>', $body, '</main></body></html>';
    exit;
}
function gone(): void {
    page(404, 'Roster not available', '<h1>This roster isn’t shared (any more)</h1><p class="sub">Ask your Game Master for a new link or QR code.</p>');
}

$rid = str($_GET['r'] ?? '');
if (!preg_match('/^[A-Za-z0-9_-]{22}$/', $rid)) gone();
$dir = __DIR__ . "/.vanadium-data/rosters/$rid";
$R = json_decode((string)@file_get_contents("$dir/roster.json"), true);
$a = str($_GET['a'] ?? '');
if (!is_array($R) || !is_array($R['npcs'] ?? null)) { if ($a !== '') json_out(404, ['error' => 'This roster isn’t shared (any more).']); gone(); }
$readNotes = function () use ($dir) { $n = json_decode((string)@file_get_contents("$dir/notes.json"), true); return is_array($n) ? $n : []; };

if ($a === 'notes') json_out(200, ['notes' => (object)$readNotes()]);

if ($a === 'note') {
    $json = stripos($_SERVER['CONTENT_TYPE'] ?? '', 'application/json') === 0;
    if (($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST') json_out(405, ['error' => 'use POST']);
    if ((int)($_SERVER['CONTENT_LENGTH'] ?? 0) > 64 * 1024) $json ? json_out(413, ['error' => 'too long']) : page(413, 'Too long', '<h1>That note is too long</h1>');
    $in = $json ? json_decode((string)file_get_contents('php://input', false, null, 0, 64 * 1024), true) : $_POST;
    if (!is_array($in)) $in = [];
    $id = str($in['id'] ?? ''); $text = str_replace("\r\n", "\n", str($in['text'] ?? '')); $base = str($in['base'] ?? '');
    $known = false; foreach ($R['npcs'] as $n) if (is_array($n) && ($n['id'] ?? '') === $id) $known = true;
    if (!$known) $json ? json_out(404, ['error' => 'unknown NPC']) : gone();
    if (strlen($text) > NOTE_MAX * 8) $json ? json_out(413, ['error' => 'too long']) : page(413, 'Too long', '<h1>That note is too long</h1>');
    $fp = @fopen("$dir/notes.lock", 'c'); if (!$fp || !flock($fp, LOCK_EX)) $json ? json_out(404, ['error' => 'This roster isn’t shared (any more).']) : gone();
    $unlock = function () use ($fp) { flock($fp, LOCK_UN); fclose($fp); };
    if (!is_file("$dir/roster.json")) { $unlock(); $json ? json_out(404, ['error' => 'This roster isn’t shared (any more).']) : gone(); }   // stopped meanwhile
    // rate limit per address (hashed), per roster: in the private folder, so even where .htaccess is ignored it can't be read
    $PRIV = priv_dir(__DIR__ . '/.vanadium-data'); $rf = $PRIV ? "$PRIV/npc-rate/$rid.json" : null;
    if ($rf && !is_dir(dirname($rf))) @mkdir(dirname($rf), 0700);
    $rl = $rf ? json_decode((string)@file_get_contents($rf), true) : null;
    if (!is_array($rl)) $rl = [];
    $ip = client(); $now = time();
    foreach ($rl as $k => $v) if (!is_array($v) || ($v[1] ?? 0) < $now - RATE[1]) unset($rl[$k]);
    $hit = $rl[$ip] ?? [0, $now];
    if ($hit[0] >= RATE[0]) { $unlock(); $json ? json_out(429, ['error' => 'Too many changes from this device. Try again in a few minutes.']) : page(429, 'Slow down', '<h1>Too many changes</h1><p class="sub">Please try again in a few minutes.</p>'); }
    $rl[$ip] = [$hit[0] + 1, $hit[1]]; if ($rf) @file_put_contents($rf, json_encode($rl));
    $text = clip(rtrim($text), NOTE_MAX);
    $notes = $readNotes(); $cur = $notes[$id] ?? null; $merged = false;
    if ($cur && (string)$cur['t'] !== $base && trim($cur['text']) !== '' && trim($cur['text']) !== trim($text) && trim($text) !== '') {
        $text = clip(rtrim($cur['text']) . "\n\n" . $text, NOTE_MAX); $merged = true;   // someone saved in between: keep both
    }
    $t = max($now, (int)($cur['t'] ?? 0) + 1);
    $notes[$id] = ['text' => $text, 't' => $t];
    $enc = json_encode($notes, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE | JSON_HEX_TAG);
    if (strlen($enc) > NOTES_MAX) { $unlock(); $json ? json_out(413, ['error' => 'The notes of this roster are full.']) : page(413, 'Full', '<h1>The notes are full</h1><p class="sub">Ask your Game Master to tidy them up.</p>'); }
    $tmp = "$dir/.tmp-" . bin2hex(random_bytes(4));
    $okw = file_put_contents($tmp, $enc) !== false && rename($tmp, "$dir/notes.json");
    $unlock();
    if (!$okw) { @unlink($tmp); $json ? json_out(500, ['error' => 'could not save']) : page(500, 'Not saved', '<h1>Couldn’t save the notes</h1><p class="sub">Please try again.</p>'); }
    if ($json) json_out(200, ['ok' => true, 'text' => $text, 't' => $t, 'merged' => $merged]);
    $q = clip(trim(str($_GET['q'] ?? '')), 200);
    header('Location: npcs.php?r=' . rawurlencode($rid) . ($q !== '' ? '&q=' . rawurlencode($q) : '') . '&saved=' . rawurlencode($id) . ($merged ? '&both=1' : '') . '#n-' . rawurlencode($id), true, 303);
    exit;
}

// ---- the page
$notes = $readNotes();
$q = clip(trim(str($_GET['q'] ?? '')), 200); $ql = function_exists('mb_strtolower') ? mb_strtolower($q) : strtolower($q);
$low = fn($s) => function_exists('mb_strtolower') ? mb_strtolower((string)$s) : strtolower((string)$s);
$list = array_values(array_filter($R['npcs'], fn($n) => is_array($n) && preg_match('/^[A-Za-z0-9_-]{1,40}$/', $n['id'] ?? '') &&
    ($q === '' || strpos($low(($n['code'] ?? '') . ' ' . ($n['name'] ?? '') . ' ' . ($n['race'] ?? '') . ' ' . ($n['location'] ?? '') . ' ' . ($notes[$n['id']]['text'] ?? '')), $ql) !== false)));
$self = 'npcs.php?r=' . rawurlencode($rid);
$saved = str($_GET['saved'] ?? '');
$body = '<h1>' . h($R['title'] ?? 'NPCs') . '</h1><p class="sub">Who’s who: the people you’ve met. Your group can write notes about each of them; everyone with this link sees and can change them.</p>'
    . '<form class="q" method="get" action="npcs.php"><input type="hidden" name="r" value="' . h($rid) . '"><input type="search" name="q" value="' . h($q) . '" placeholder="Search names, places, notes…" aria-label="Search"><button>Search</button>'
    . ($q !== '' ? '<a class="clear" href="' . h($self) . '">Show all</a>' : '') . '</form>';
if (!$list) $body .= '<p class="empty">' . ($q !== '' ? 'Nobody matches “' . h($q) . '”.' : 'No one here yet.') . '</p>';
foreach ($list as $n) {
    $id = $n['id']; $note = is_array($notes[$id] ?? null) ? $notes[$id] + ['text' => '', 't' => ''] : ['text' => '', 't' => ''];
    $meta = array_filter([($n['race'] ?? '') !== '' ? '<b>' . h($n['race']) . '</b>' : '', ($n['location'] ?? '') !== '' ? h($n['location']) : '']);
    $body .= '<section id="n-' . h($id) . '"><h2>' . (($n['code'] ?? '') !== '' ? '<span class="code">#' . h($n['code']) . '</span>' : '') . h($n['name'] ?? '') . '</h2>'
        . ($meta ? '<p class="meta">' . implode(' · ', $meta) . '</p>' : '<p class="meta"></p>')
        . '<form method="post" action="' . h($self . '&a=note' . ($q !== '' ? '&q=' . rawurlencode($q) : '')) . '"><input type="hidden" name="id" value="' . h($id) . '"><input type="hidden" name="base" value="' . h($note['t']) . '">'
        . '<label for="t-' . h($id) . '">Our notes</label><textarea id="t-' . h($id) . '" name="text" maxlength="' . NOTE_MAX . '">' . h($note['text']) . '</textarea>'
        . '<div class="row"><button>Save notes</button>' . ($saved === $id ? (str($_GET['both'] ?? '') !== '' ? '<span class="warn">Someone else saved at the same time: both texts were kept.</span>' : '<span class="ok">Saved</span>') : '') . '</div></form></section>';
}
$body .= '<footer>Shared with Vanadium.</footer>';
page(200, ($R['title'] ?? 'NPCs') . ' — who’s who', $body);
