<?php
/*
 * Session pictures for players. The Game Master shares a session's "Player pictures" from Vanadium
 * (uploaded through sync.php, share_*); the QR code / link points here:
 *   pics.php?s=<id>             a page with all pictures (no scripts), each to open or download
 *   pics.php?s=<id>&f=<pic>     one picture (add &dl=1 to download it)
 *   pics.php?s=<id>&zip=1       all pictures as one .zip
 * Downloads are named "<session> - <picture name> (<4 characters of its id>).jpg", so pictures from
 * different sessions never overwrite each other on a player's device.
 * Files: .vanadium-data/pictures/sessions/<id>/<pic>.jpg and share.json ({title, pics:[{f, name}], t}).
 * Ids are 22 random-looking characters derived from the Game Master's private key: they can't be guessed or listed.
 */
@ini_set('display_errors', '0');   // never show visitors PHP warnings (they contain server paths)
header('X-Content-Type-Options: nosniff');
header('Referrer-Policy: no-referrer');
header('X-Robots-Tag: noindex, nofollow');

function page(int $code, string $title, string $body): void {
    http_response_code($code);
    header('Content-Type: text/html; charset=utf-8');
    header('Cache-Control: no-cache');
    header("Content-Security-Policy: default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'");
    echo '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">',
        '<title>', h($title), '</title><style>
:root{color-scheme:light dark;--bg:#f6f4f1;--card:#fff;--ink:#1d1b19;--ink2:#6b6560;--line:#e3ded8;--acc:#c8602a}
@media(prefers-color-scheme:dark){:root{--bg:#161514;--card:#222120;--ink:#eeeae6;--ink2:#a49d96;--line:#353331;--acc:#e07a43}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:1100px;margin:0 auto;padding:22px 16px 40px}h1{font-size:26px;margin:0 0 4px}.sub{color:var(--ink2);margin:0 0 16px}
.all{display:inline-block;background:var(--acc);color:#fff;text-decoration:none;font-weight:600;padding:10px 16px;border-radius:8px;margin-bottom:18px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px}
figure{margin:0;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden;display:flex;flex-direction:column}
figure a.pic{display:block;background:var(--line)}figure img{display:block;width:100%;height:220px;object-fit:contain}
figcaption{display:flex;align-items:center;gap:10px;padding:10px 12px}figcaption b{flex:1;min-width:0;overflow-wrap:anywhere}
figcaption a{color:var(--acc);font-weight:600;text-decoration:none;white-space:nowrap}.empty{color:var(--ink2)}
footer{color:var(--ink2);font-size:12px;margin-top:28px}
</style></head><body><main>', $body, '</main></body></html>';
    exit;
}
function h($s): string { return htmlspecialchars((string)$s, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8'); }
function clip(string $s, int $n): string { return preg_match('/^.{0,' . $n . '}/su', $s, $m) ? $m[0] : substr($s, 0, $n); }
function safe_name(string $s): string {   // usable as a file name on every system
    $s = preg_replace('/[[:cntrl:]\\\\\/:*?"<>|]+/u', ' ', $s) ?? '';
    $s = trim(preg_replace('/\s+/u', ' ', $s) ?? '', " .");
    return $s === '' ? 'Picture' : $s;
}
function file_name(array $sh, array $p): string { return clip(safe_name($sh['title']), 60) . ' - ' . clip(safe_name($p['name']), 80) . ' (' . substr($p['f'], -4) . ')'; }
function disposition(string $type, string $name): string {
    $ascii = preg_replace('/[^ -~]/', '_', $name);   // printable ASCII only $ascii = str_replace(['"', '\\'], '_', $ascii);
    return "$type; filename=\"$ascii\"; filename*=UTF-8''" . rawurlencode($name);
}
function gone(): void {
    page(404, 'Pictures not available', '<h1>These pictures aren’t shared (any more)</h1><p class="sub">Ask your Game Master for a new link or QR code.</p>');
}

$sid = $_GET['s'] ?? '';
if (!is_string($sid) || !preg_match('/^[A-Za-z0-9_-]{22}$/', $sid)) gone();
$dir = __DIR__ . "/.vanadium-data/pictures/sessions/$sid";
$sh = json_decode((string)@file_get_contents("$dir/share.json"), true);
if (!is_array($sh) || !is_array($sh['pics'] ?? null)) gone();
$sh['title'] = (string)($sh['title'] ?? 'Pictures');
$pics = array_values(array_filter($sh['pics'], fn($p) => is_array($p) && preg_match('/^[a-z0-9-]{1,40}$/', $p['f'] ?? '') && is_file("$dir/{$p['f']}.jpg")));

// ---- one picture
if (isset($_GET['f'])) {
    $p = null; foreach ($pics as $x) if ($x['f'] === $_GET['f']) $p = $x;
    if (!$p) { http_response_code(404); header('Content-Type: text/plain; charset=utf-8'); echo "This picture isn't shared (any more).\n"; exit; }
    $f = "$dir/{$p['f']}.jpg"; $etag = '"' . $p['f'] . '-' . filesize($f) . '"';
    header('Cache-Control: public, max-age=86400');
    header('ETag: ' . $etag);
    if (trim($_SERVER['HTTP_IF_NONE_MATCH'] ?? '') === $etag) { http_response_code(304); exit; }
    header('Content-Type: image/jpeg');
    header('Content-Disposition: ' . disposition(empty($_GET['dl']) ? 'inline' : 'attachment', file_name($sh, $p) . '.jpg'));
    header('Content-Length: ' . filesize($f));
    readfile($f); exit;
}

// ---- all pictures as one zip (stored, not compressed: JPGs don't shrink; written by hand, so no PHP extension is needed)
if (!empty($_GET['zip'])) {
    if (!$pics) gone();
    $files = []; $total = 22;
    foreach ($pics as $p) {
        $name = file_name($sh, $p) . '.jpg'; $path = "$dir/{$p['f']}.jpg"; $size = filesize($path);
        $files[] = [$name, $path, $size]; $total += 30 + strlen($name) + $size + 46 + strlen($name);
    }
    @set_time_limit(300);
    header('Content-Type: application/zip');
    header('Content-Disposition: ' . disposition('attachment', clip(safe_name($sh['title']), 60) . ' - pictures.zip'));
    header('Content-Length: ' . $total);
    header('Cache-Control: no-cache');
    $cd = ''; $off = 0; $n = 0;
    $t = getdate((int)($sh['t'] ?? time()));
    $dt = (($t['hours'] << 11) | ($t['minutes'] << 5) | intdiv($t['seconds'], 2)); $dd = ((max(0, $t['year'] - 1980) << 9) | ($t['mon'] << 5) | $t['mday']);
    foreach ($files as [$name, $path, $size]) {
        $data = (string)@file_get_contents($path);
        $crc = (int)hexdec(hash('crc32b', $data));
        $hd = pack('VvvvvvVVVvv', 0x04034b50, 20, 0x0800, 0, $dt, $dd, $crc, $size, $size, strlen($name), 0) . $name;
        echo $hd, $data;
        $cd .= pack('VvvvvvvVVVvvvvvVV', 0x02014b50, 20, 20, 0x0800, 0, $dt, $dd, $crc, $size, $size, strlen($name), 0, 0, 0, 0, 0, $off) . $name;
        $off += strlen($hd) + $size; $n++;
    }
    echo $cd, pack('VvvvvVVv', 0x06054b50, 0, 0, $n, $n, strlen($cd), $off, 0);
    exit;
}

// ---- the page
$q = 'pics.php?s=' . rawurlencode($sid);
$bytes = 0; foreach ($pics as $p) $bytes += filesize("$dir/{$p['f']}.jpg");
$mb = $bytes < 1048576 ? max(1, round($bytes / 1024)) . ' KB' : round($bytes / 1048576, 1) . ' MB';
$body = '<h1>' . h($sh['title']) . '</h1><p class="sub">Pictures from your Game Master. Tap a picture to open it in full size.'
    . (!empty($sh['t']) ? ' Updated ' . h(gmdate('j M Y, H:i', (int)$sh['t'])) . ' UTC.' : '') . '</p>';
if (!$pics) $body .= '<p class="empty">No pictures yet. Check back later.</p>';
else {
    if (count($pics) > 1) $body .= '<a class="all" href="' . h("$q&zip=1") . '">Download all (' . count($pics) . ' pictures, ' . h($mb) . ')</a>';
    $body .= '<div class="grid">';
    foreach ($pics as $p) {
        $u = h($q . '&f=' . rawurlencode($p['f']));
        $body .= '<figure><a class="pic" href="' . $u . '" target="_blank" rel="noopener"><img src="' . $u . '" alt="' . h($p['name']) . '" loading="lazy"></a>'
            . '<figcaption><b>' . h($p['name']) . '</b><a href="' . $u . '&amp;dl=1" download>Download</a></figcaption></figure>';
    }
    $body .= '</div>';
}
$body .= '<footer>Shared with Vanadium.</footer>';
page(200, $sh['title'] . ' — pictures', $body);
