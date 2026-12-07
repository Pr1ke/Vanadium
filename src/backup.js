// ---------- backup & restore (core: every game system) ----------
// A backup is one file (.vbak): gzip of JSON lines. Line 1 is the header
//   {format: 'vanadium-backup', version, created, label, books, bookCount, picCount, storage: {key: value}}
// then one line per IndexedDB "packs" record (imported books, pictures from pages), so a big book never has
// to become part of one giant string. "storage" is everything sync would sync: st_* keys of every system
// (except st_sync_* and st_updchk) and the Respite key; never the sync key.
// Restoring replaces those keys on this device (with sync on, that is an ordinary change that reaches the
// other devices too) and adds the backup's books and pictures; books on this device are kept.
// Automatic backups (before connecting sync, before restoring) stay on this device in the IndexedDB
// database "vanadium-backups": the newest BK_KEEP, without imported books (connecting never removes books).
const BK_RESPITE = 'drawsteel-respite-v1', BK_KEEP = 5;
const bkKey = k => typeof k === 'string' && ((k.startsWith('st_') && !k.startsWith('st_sync_') && k !== 'st_updchk') || k === BK_RESPITE);
function bkStorage() { const o = {}; for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (bkKey(k)) o[k] = localStorage.getItem(k); } return o; }
const bkStamp = (t = Date.now()) => { const d = new Date(t), p = n => String(n).padStart(2, '0'); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}`; };
const bkWhen = t => new Date(t).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
const bkMB = n => n < 1048576 ? Math.max(1, Math.round(n / 1024)) + ' KB' : (n / 1048576).toFixed(1) + ' MB';

async function bkMake(label, withBooks) {
  const packs = (await IDB.all()).filter(p => p && (withBooks || p.vimg));
  const head = { format: 'vanadium-backup', version: 1, created: Date.now(), label, books: !!withBooks,
    bookCount: packs.filter(p => !p.vimg).length, picCount: packs.filter(p => p.vimg).length, storage: bkStorage() };
  const blob = new Blob([JSON.stringify(head), ...packs.map(p => '\n' + JSON.stringify(p))], { type: 'application/json' });
  if (typeof CompressionStream === 'undefined') return blob;
  return await new Response(blob.stream().pipeThrough(new CompressionStream('gzip'))).blob();
}
// reads a backup line by line; onPack(record) for every book/picture. Returns the header.
async function bkRead(blob, onPack, headOnly) {
  const magic = new Uint8Array(await blob.slice(0, 2).arrayBuffer());
  let stream = blob.stream();
  if (magic[0] === 0x1f && magic[1] === 0x8b) {
    if (typeof DecompressionStream === 'undefined') throw new Error('This browser can’t open compressed backups. Try a current Chrome, Edge, Firefox or Safari.');
    stream = stream.pipeThrough(new DecompressionStream('gzip'));
  }
  const rd = stream.pipeThrough(new TextDecoderStream()).getReader();
  let buf = '', from = 0, head = null;
  const bad = () => new Error('This isn’t a Vanadium backup file.');
  const line = async l => {
    if (!l.trim()) return;
    let o; try { o = JSON.parse(l); } catch (e) { throw head ? new Error('The backup file is damaged.') : bad(); }
    if (!head) { if (!o || o.format !== 'vanadium-backup' || typeof o.storage !== 'object') throw bad(); head = o; }
    else if (onPack && o && typeof o.id === 'string') { try { await onPack(o); } catch (e) { e.vkeep = true; throw e; } }
  };
  try {
    for (;;) {
      const { value, done } = await rd.read(); if (done) break;
      buf += value; let i;
      while ((i = buf.indexOf('\n', from)) >= 0) { await line(buf.slice(0, i)); buf = buf.slice(i + 1); from = 0; if (headOnly && head) return head; }
      from = buf.length;
    }
    await line(buf);
  } catch (e) { throw e.vkeep || /backup/.test(e.message) ? e : bad(); }
  finally { try { rd.cancel(); } catch (e) { } }
  if (!head) throw bad();
  return head;
}
// what's in a backup, for the confirmation
function bkSummary(head) {
  const out = [];
  for (const [k, v] of Object.entries(head.storage || {})) {
    const m = k.match(/^st_(?:([a-z0-9]+)_)?sessions$/); if (!m) continue;
    let n = 0; try { n = (JSON.parse(v) || []).length; } catch (e) { }
    if (n) out.push(`${n} session${n === 1 ? '' : 's'} (${esc(m[1] === 'srd5' ? '5e' : m[1] ? m[1] : 'Draw Steel')})`);
  }
  if (head.bookCount) out.push(`${head.bookCount} imported book${head.bookCount === 1 ? '' : 's'}`);
  if (head.picCount) out.push(`${head.picCount} picture${head.picCount === 1 ? '' : 's'}`);
  out.push(`${Object.keys(head.storage || {}).length} saved lists and settings`);
  return out.join(', ');
}

// ---- automatic backups on this device ----
const BKDB = {
  db: null,
  async open() {
    if (this.db) return this.db;
    this.db = await new Promise((res, rej) => { const q = indexedDB.open('vanadium-backups', 1); q.onupgradeneeded = () => q.result.createObjectStore('b', { keyPath: 'id' }); q.onsuccess = () => res(q.result); q.onerror = () => rej(q.error); });
    return this.db;
  },
  async run(mode, f) { const db = await this.open(); return new Promise((res, rej) => { const t = db.transaction('b', mode); const r = f(t.objectStore('b')); t.oncomplete = () => res(r && r.result); t.onerror = () => rej(t.error); }); },
  all() { return this.run('readonly', s => s.getAll()); },
  put(x) { return this.run('readwrite', s => s.put(x)); },
  del(id) { return this.run('readwrite', s => s.delete(id)); }
};
async function bkAuto(label) {   // never throws: a failed automatic backup must not block what the user is doing
  try {
    const blob = await bkMake(label, false), t = Date.now();
    await BKDB.put({ id: 'b' + t.toString(36), t, label, size: blob.size, blob });
    const all = (await BKDB.all()).sort((a, b) => b.t - a.t);
    for (const x of all.slice(BK_KEEP)) await BKDB.del(x.id);
    return true;
  } catch (e) { console.warn('automatic backup failed', e); return false; }
}

async function bkRestore(blob, label) {
  const head = await bkRead(blob, null, true);
  await bkAuto('Before restoring ' + label);
  const keep = head.storage || {};
  const now = []; for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (bkKey(k)) now.push(k); }
  for (const k of now) if (!(k in keep)) localStorage.removeItem(k);
  for (const [k, v] of Object.entries(keep)) if (bkKey(k) && typeof v === 'string' && localStorage.getItem(k) !== v) localStorage.setItem(k, v);
  const ids = [];
  await bkRead(blob, async p => { await IDB.put(p); ids.push(p.id); });
  if (window.VSync && ids.length) VSync.packsRestored(ids);
  return { head, packs: ids.length };
}

// ---- page ----
let bkPending = null;   // {blob, name, head} chosen in "Restore a backup", waiting for confirmation
async function backupPage() {
  document.title = 'Backup & restore — Vanadium';
  const packs = await IDB.all(), books = packs.filter(p => !p.vimg).length, pics = packs.filter(p => p.vimg).length;
  let autos = []; try { autos = (await BKDB.all()).sort((a, b) => b.t - a.t); } catch (e) { }
  const syncOn = window.VSync && VSync.status().enabled;
  $('#main').innerHTML = `<div class="lib syncp bkp"><h1>Backup &amp; restore</h1>
    <p class="note">A backup is one file with everything on this device, for every game system: sessions, encounters, cards, characters, notes, pinned items, settings, pictures in your pages and, if you like, your imported books. Keep it somewhere safe; load it here to go back to that state. Your sync key is never included.</p>
    <div class="synccard"><h2>Download a backup</h2>
      <label class="sychk"><input type="checkbox" id="bk-books" ${books ? 'checked' : 'disabled'}> Include imported books (${books} on this device)</label>
      <p class="note">${pics ? `${pics} picture${pics === 1 ? '' : 's'} from your pages ${pics === 1 ? 'is' : 'are'} always included. ` : ''}Books you imported yourself can make the file large.</p>
      <div class="row"><button class="btn" id="bk-dl">Download backup</button></div></div>
    <div class="synccard"><h2>Restore a backup</h2>
      <p>Replaces the sessions, cards, settings and everything else on this device with the backup. Books and pictures from the backup are added; books already here are kept. What’s here now is saved as an automatic backup first, so you can go back.${syncOn ? ' <b>Sync is on:</b> the restored state is synced to your other devices too.' : ''}</p>
      <div class="row"><button class="btn ghost" id="bk-pick">Choose a backup file…</button><input type="file" id="bk-file" accept=".vbak,.gz,.json,application/gzip,application/json" hidden></div>
      <div id="bk-conf"></div></div>
    <div class="synccard"><h2>Automatic backups on this device</h2>
      <p class="note">Made before connecting sync and before restoring a backup. The newest ${BK_KEEP} are kept, without imported books (connecting never removes books).</p>
      ${autos.length ? `<div class="bklist">${autos.map(x => `<div class="bkrow"><div><b>${esc(x.label)}</b><span>${esc(bkWhen(x.t))} · ${bkMB(x.size)}</span></div><button class="btn ghost sm" data-bkr="${x.id}">Restore</button><button class="btn ghost sm" data-bkd="${x.id}">Download</button><button class="ibtn" data-bkx="${x.id}" title="Delete">✕</button></div>`).join('')}</div>` : '<p class="note">None yet.</p>'}
    </div></div>`;
  const conf = () => {
    const el = $('#bk-conf'); if (!el) return;
    if (!bkPending) { el.innerHTML = ''; return; }
    const h = bkPending.head;
    el.innerHTML = `<div class="bkconf"><p><b>${esc(bkPending.name)}</b><br>${esc(h.label || 'Backup')} from ${esc(bkWhen(h.created))}: ${bkSummary(h)}.</p>
      <div class="row"><button class="btn" id="bk-go">Restore this backup</button><button class="btn ghost" id="bk-no">Cancel</button></div></div>`;
    $('#bk-no').onclick = () => { bkPending = null; conf(); };
    $('#bk-go').onclick = async () => {
      const b = $('#bk-go'); b.disabled = true; b.textContent = 'Restoring…';
      try { const r = await bkRestore(bkPending.blob, bkPending.name); bkPending = null; toast(`Restored${r.packs ? ` (${r.packs} book${r.packs === 1 ? '' : 's'} and pictures)` : ''}. Reloading…`); setTimeout(() => location.reload(), 900); }
      catch (e) { toast(esc(e.message), 6000); b.disabled = false; b.textContent = 'Restore this backup'; }
    };
  };
  conf();
  $('#bk-dl').onclick = async () => {
    const b = $('#bk-dl'), withBooks = $('#bk-books').checked; b.disabled = true; b.textContent = 'Preparing…';
    try { const blob = await bkMake('Backup', withBooks); await deliverFile(`vanadium-backup-${bkStamp()}.vbak`, blob); toast('Backup saved (' + bkMB(blob.size) + ')'); }
    catch (e) { toast('Couldn’t make the backup: ' + esc(e.message), 6000); }
    b.disabled = false; b.textContent = 'Download backup';
  };
  $('#bk-pick').onclick = () => $('#bk-file').click();
  $('#bk-file').onchange = async e => {
    const f = e.target.files[0]; e.target.value = ''; if (!f) return;
    try { bkPending = { blob: f, name: f.name, head: await bkRead(f, null, true) }; conf(); }
    catch (err) { bkPending = null; conf(); toast(esc(err.message), 6000); }
  };
  const byId = id => autos.find(x => x.id === id);
  $$('[data-bkr]').forEach(b => b.onclick = async () => { const x = byId(b.dataset.bkr); try { bkPending = { blob: x.blob, name: x.label + ' (' + bkWhen(x.t) + ')', head: await bkRead(x.blob, null, true) }; conf(); $('#bk-conf').scrollIntoView({ block: 'center', behavior: 'smooth' }); } catch (e) { toast(esc(e.message), 6000); } });
  $$('[data-bkd]').forEach(b => b.onclick = () => { const x = byId(b.dataset.bkd); deliverFile(`vanadium-backup-${bkStamp(x.t)}-auto.vbak`, x.blob); });
  $$('[data-bkx]').forEach(b => b.onclick = async () => { if (await confirmSheet('Delete this automatic backup?', 'Delete')) { await BKDB.del(b.dataset.bkx); backupPage(); } });
}
