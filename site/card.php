<?php
/*
 * Public card images: the QR code on a printed card's back points to card.php?id=<id>,
 * which returns that card as a JPG. Images are uploaded by the Director's browser through
 * sync.php (card_put, needs a sync key). Ids are 22 random-looking characters derived from
 * the uploader's private key, so they can't be guessed or listed.
 *
 * Pictures are plain JPGs in .vanadium-data/pictures/cards/<id>.jpg. Older versions stored
 * them as .vanadium-data/cards/<id>.php (a PHP guard line + the JPG); those are converted
 * when first asked for (sync.php converts all of them on its next request).
 *
 * Counts views per day in .vanadium-data/private-<random>/card-stats.json (shown to the server
 * owner on the Sync page), so you can keep an eye on traffic. Never writes a .php file.
 */
const GUARD = "<?php http_response_code(404); exit; ?>\n";   // only to read pictures stored by older versions
@ini_set('display_errors', '0');   // never show visitors PHP warnings (they contain server paths)
header('X-Content-Type-Options: nosniff');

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
function missing(): void {
    http_response_code(404); header('Content-Type: text/plain; charset=utf-8');
    echo "This card image isn't available (any more).\n"; exit;
}

$id = $_GET['id'] ?? '';
if (!is_string($id) || !preg_match('/^[A-Za-z0-9_-]{22}$/', $id)) missing();
$DATA = __DIR__ . '/.vanadium-data';
$f = "$DATA/pictures/cards/$id.jpg";
if (!is_file($f) && is_file("$DATA/cards/$id.php")) {   // stored by an older version: convert it
    $s = @file_get_contents("$DATA/cards/$id.php");
    if ($s !== false && strncmp($s, GUARD, strlen(GUARD)) === 0) {
        @mkdir("$DATA/pictures/cards", 0700, true);
        if (@file_put_contents($f, substr($s, strlen(GUARD))) !== false) @unlink("$DATA/cards/$id.php");
    }
}
$jpg = @file_get_contents($f);
if ($jpg === false || bin2hex(substr($jpg, 0, 3)) !== 'ffd8ff') missing();

$etag = '"' . $id . '"';
header('Cache-Control: public, max-age=86400');   // a day; the id always means the same picture
header('ETag: ' . $etag);
if (trim($_SERVER['HTTP_IF_NONE_MATCH'] ?? '') === $etag) { http_response_code(304); exit; }

header('Content-Type: image/jpeg');
header('Content-Disposition: inline; filename="vanadium-card.jpg"');
header('Content-Length: ' . strlen($jpg));
echo $jpg;

// ---- daily view counter (best effort: skipped if another request holds the lock) ----
// (in the private folder; counts kept by older versions in card-stats.php are added by sync.php)
$PRIV = priv_dir($DATA); $sf = $PRIV ? "$PRIV/card-stats.json" : null;
if ($sf && ($fp = @fopen("$sf.lock", 'c'))) {
    if (flock($fp, LOCK_EX | LOCK_NB)) {
        $st = json_decode((string)@file_get_contents($sf), true);
        if (!is_array($st)) $st = [];
        $day = date('Y-m-d');
        $st[$day] = [($st[$day][0] ?? 0) + 1, ($st[$day][1] ?? 0) + strlen($jpg)];
        $cut = date('Y-m-d', time() - 90 * 86400);
        foreach (array_keys($st) as $d) if ($d < $cut) unset($st[$d]);   // keep 90 days
        @file_put_contents($sf, json_encode($st));
        flock($fp, LOCK_UN);
    }
    fclose($fp);
}
