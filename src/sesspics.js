// ---------- "Player pictures" in a session (core: every game system) ----------
// One item per session, type 'pics': {pics: [{id, src: 'vimg:<id>', name}], shared, shareId, shareSig, gen}.
// gen is bumped by "New link" (a new shareId; the old link stops working).
// Pictures are stored like pictures in pages (VIMG / IndexedDB, synced with the books), up to 2400 px so maps
// stay readable. Sharing needs sync: the pictures go through sync.php (share_*) to
// .vanadium-data/pictures/sessions/<shareId>/ and players open pics.php?s=<shareId> (one QR code per session).
// shareId = 22 characters from the key's private salt + the session id: the same on every device, unguessable.
// While shared, every change (add, remove, rename, reorder, session name) updates the players' page.
const SESS_PICS = { icon: '🖼', label: 'Player pictures', summary: x => { const n = (x.pics || []).length; return ` · ${n} picture${n === 1 ? '' : 's'}${x.shared ? ' · shared with players' : ''}`; } };
const picsState = {}, picsTimers = {};
let picsCur = null;   // {S, d} while a "Player pictures" page is open (for pasting anywhere on it)
const picsUrl = sid => { const u = new URL('pics.php', location.href); u.hash = ''; u.search = '?s=' + sid; return u.href; };
const picsSig = (S, d) => JSON.stringify([S.name, (d.pics || []).map(p => [p.src, p.name])]);
const picsOn = () => !!(window.VSync && VSync.status().enabled);
async function picsShareId(S, d) { return cardImageId(await VSync.cardSalt(), 'session-pictures\n' + S.id + (d && d.gen ? '\n' + d.gen : '')); }
const picsShown = d => picsCur && picsCur.d === d && $('#pp-grid');

function picsStatusHtml(S, d) {
  const st = picsState[d.id] || {};
  if (st.busy) return `Updating the players’ page…${st.total ? ` ${st.done}/${st.total}` : ''}`;
  if (st.err) return `<span class="pperr">${esc(st.err)}</span> <button class="btn ghost sm" id="pp-retry">Try again</button>`;
  return d.shareSig === picsSig(S, d) ? 'The players’ page is up to date.' : 'Updating soon…';
}
function picsHtml(S, d, top) {
  const list = d.pics || [];
  let share;
  if (!picsOn()) share = `<p class="note">To show these to your players with one QR code, turn on <a href="#sync">sync</a> (it needs this site’s PHP server). Sharing uploads the pictures to the server.</p>`;
  else if (!d.shared) share = `<div class="ppsh"><p>Your players scan one QR code to see and download these pictures. Anyone with the code or link can see them.</p><div class="row"><button class="btn" id="pp-share" ${list.length ? '' : 'disabled'}>Share with players</button></div></div>`;
  else share = `<div class="ppqr" id="pp-qr" title="QR code for the players’ page"></div><div class="ppsh"><p><b>Shared with players.</b> <span id="pp-status">${picsStatusHtml(S, d)}</span></p>
    <p class="note">Players scan the code or open the link. Changes here update their page. The PDF button prints the code with the pictures.</p>
    <div class="row"><a class="btn ghost sm" id="pp-open" target="_blank" rel="noopener">Open players’ page</a><button class="btn ghost sm" id="pp-copy">Copy link</button><button class="btn ghost sm" id="pp-new" title="If the link got to people who shouldn’t have it">New link</button><button class="btn ghost sm danger" id="pp-stop">Stop sharing</button></div></div>`;
  return top + `<div class="ppshare">${share}</div>
    <div class="ppdrop" id="pp-drop"><b>Add pictures:</b> paste (Ctrl+V), drop them here or <button class="btn ghost sm" id="pp-add">choose files</button><input type="file" id="pp-file" accept="image/*" multiple hidden></div>
    <div class="ppgrid" id="pp-grid">${list.map((p, i) => { const src = mdImgSrc(p.src); return `<figure class="ppf">${src ? `<img src="${src}" alt="">` : '<div class="mdimg-miss">Not on this device yet (it arrives with sync)</div>'}
      <input class="ppn" data-pn="${i}" value="${esc(p.name)}" aria-label="Name of the picture" maxlength="120"><div class="ppb"><button class="ibtn" data-pl="${i}" title="Move earlier" ${i ? '' : 'disabled'}>←</button><button class="ibtn" data-pr="${i}" title="Move later" ${i < list.length - 1 ? '' : 'disabled'}>→</button><span></span><button class="ibtn" data-px="${i}" title="Remove">✕</button></div></figure>`; }).join('') || '<div class="empty">No pictures yet. The names you give them are what players see (and the names of their downloads).</div>'}</div>`;
}
function picsRedraw(S, d) { if (picsShown(d)) sessionPage(S.id, d.id); }
function picsChanged(S, d) { saveSessions(); if (d.shared) picsSchedule(S, d); picsRedraw(S, d); }
async function picsAdd(S, d, files) {
  const imgs = [...files].filter(f => /^image\//.test(f.type)); if (!imgs.length) return;
  toast(imgs.length > 1 ? `Adding ${imgs.length} pictures…` : 'Adding picture…', 1500);
  d.pics = d.pics || [];
  for (const f of imgs) {
    let id; try { id = await sessSaveImage(f, 2400, 0.88); } catch (e) { toast('Couldn’t add that picture: ' + esc(e.message || e)); continue; }
    const base = String(f.name || '').replace(/\.[a-z0-9]+$/i, '').replace(/[_]+/g, ' ').trim();
    d.pics.push({ id: 'p' + id.slice(5), src: 'vimg:' + id, name: !base || /^(image|clipboard|screenshot)\b/i.test(base) && base.length < 12 ? 'Picture ' + (d.pics.length + 1) : base.slice(0, 120) });
  }
  picsChanged(S, d);
}
function wirePics(S, d) {
  picsCur = { S, d };
  $('#pp-add').onclick = () => $('#pp-file').click();
  $('#pp-file').onchange = e => { const fs = [...e.target.files]; e.target.value = ''; picsAdd(S, d, fs); };
  const bm = $('#bmain');
  bm.addEventListener('dragover', e => { if ([...(e.dataTransfer?.items || [])].some(i => i.kind === 'file')) { e.preventDefault(); $('#pp-drop')?.classList.add('on'); } });
  bm.addEventListener('dragleave', e => { if (e.target === bm || e.target.id === 'pp-drop') $('#pp-drop')?.classList.remove('on'); });
  bm.addEventListener('drop', e => { const fs = [...(e.dataTransfer?.files || [])]; if (fs.some(f => /^image\//.test(f.type))) { e.preventDefault(); picsAdd(S, d, fs); } });
  $$('[data-pn]').forEach(inp => inp.onchange = () => { const p = d.pics[+inp.dataset.pn]; if (!p) return; p.name = inp.value.trim().slice(0, 120) || 'Picture'; saveSessions(); if (d.shared) { picsSchedule(S, d); const s = $('#pp-status'); if (s) s.innerHTML = picsStatusHtml(S, d); } });
  const swap = (i, j) => { if (j < 0 || j >= d.pics.length) return; [d.pics[i], d.pics[j]] = [d.pics[j], d.pics[i]]; picsChanged(S, d); };
  $$('[data-pl]').forEach(b => b.onclick = () => swap(+b.dataset.pl, +b.dataset.pl - 1));
  $$('[data-pr]').forEach(b => b.onclick = () => swap(+b.dataset.pr, +b.dataset.pr + 1));
  $$('[data-px]').forEach(b => b.onclick = async () => { const p = d.pics[+b.dataset.px]; if (p && await confirmSheet(`Remove “${p.name}”${d.shared ? ' (also from the players’ page)' : ''}?`, 'Remove')) { d.pics.splice(d.pics.indexOf(p), 1); picsChanged(S, d); } });
  if ($('#pp-share')) $('#pp-share').onclick = async () => {
    const b = $('#pp-share'); b.disabled = true; b.textContent = 'Sharing…';
    try { d.shareId = await picsShareId(S, d); d.shared = true; saveSessions(); sessionPage(S.id, d.id); await picsSync(S, d); }
    catch (e) { toast(esc(e.message || e), 6000); picsRedraw(S, d); }
  };
  if (d.shared) {
    const fill = sid => { const url = picsUrl(sid); if ($('#pp-open')) $('#pp-open').href = url; if ($('#pp-copy')) $('#pp-copy').onclick = async () => { try { await navigator.clipboard.writeText(url); toast('Link copied'); } catch (e) { prompt('Copy this link:', url); } };
      loadQr().then(() => { const el = $('#pp-qr'); if (!el) return; const qr = qrcode(0, 'M'); qr.addData(url); qr.make(); el.innerHTML = qr.createSvgTag({ cellSize: 4, margin: 2, scalable: true }); }).catch(() => { }); };
    if (d.shareId) fill(d.shareId); else if (picsOn()) picsShareId(S, d).then(sid => { d.shareId = sid; saveSessions(); fill(sid); }).catch(() => { });
    if ($('#pp-stop')) $('#pp-stop').onclick = async () => {
      if (!await confirmSheet('Stop sharing these pictures? The players’ page and its QR code stop working (sharing again later gives the same code).', 'Stop sharing')) return;
      try { if (d.shareId) await VSync.shareDel(d.shareId); d.shared = false; delete d.shareSig; saveSessions(); sessionPage(S.id, d.id); toast('No longer shared'); }
      catch (e) { toast(esc(e.message || e), 6000); }
    };
    if ($('#pp-retry')) $('#pp-retry').onclick = () => picsSync(S, d);
    if ($('#pp-new')) $('#pp-new').onclick = async () => {
      if (!await confirmSheet('Make a new link and QR code? The old ones stop working at once: only people you give the new code to can see these pictures.', 'New link')) return;
      try { if (d.shareId) await VSync.shareDel(d.shareId); d.gen = (d.gen || 0) + 1; d.shareId = await picsShareId(S, d); delete d.shareSig; saveSessions(); sessionPage(S.id, d.id); await picsSync(S, d); toast('New link ready. The old link no longer works.', 4000); }
      catch (e) { toast(esc(e.message || e), 6000); }
    };
    const st = picsState[d.id] || {};
    if (picsOn() && !st.busy && !st.err && d.shareSig !== picsSig(S, d)) picsSchedule(S, d, 300);
  }
}
// paste works anywhere on the page (not only in a text box)
document.addEventListener('paste', e => {
  if (!picsCur || !picsShown(picsCur.d)) return;
  const fs = [...(e.clipboardData?.files || [])]; if (!fs.some(f => /^image\//.test(f.type))) return;
  e.preventDefault(); picsAdd(picsCur.S, picsCur.d, fs);
});

function picsSchedule(S, d, ms = 800) { clearTimeout(picsTimers[d.id]); picsTimers[d.id] = setTimeout(() => picsSync(S, d), ms); }
const picsBlob = dataUrl => { const i = dataUrl.indexOf(','), bin = atob(dataUrl.slice(i + 1)), u = new Uint8Array(bin.length); for (let k = 0; k < bin.length; k++) u[k] = bin.charCodeAt(k); return new Blob([u], { type: 'image/jpeg' }); };
async function picsSync(S, d) {
  const V = window.VSync; if (!d.shared || !picsOn()) return;
  const st = picsState[d.id] = picsState[d.id] || {};
  if (st.busy) { st.again = true; return; }
  const show = () => { const s = picsShown(d) && $('#pp-status'); if (s) { s.innerHTML = picsStatusHtml(S, d); const r = $('#pp-retry'); if (r) r.onclick = () => picsSync(S, d); } };
  Object.assign(st, { busy: true, err: '', done: 0, total: 0 }); show();
  try {
    const sid = d.shareId || (d.shareId = await picsShareId(S, d)), sig = picsSig(S, d);
    const have = new Set(await V.shareHas(sid)), missing = [];
    const send = (d.pics || []).filter(p => /^vimg:/.test(p.src) && !have.has(p.src.slice(5)));
    st.total = send.length; show();
    for (const p of send) {
      const data = VIMG[p.src.slice(5)]; if (!data) { missing.push(p.name); continue; }
      await V.sharePut(sid, p.src.slice(5), picsBlob(data)); st.done++; show();
    }
    await V.shareSet(sid, { title: S.name, pics: (d.pics || []).filter(p => /^vimg:/.test(p.src)).map(p => ({ f: p.src.slice(5), name: p.name })) });
    if (missing.length) st.err = `${missing.length === 1 ? '1 picture isn’t' : missing.length + ' pictures aren’t'} on this device yet (they arrive with sync), so players don’t see ${missing.length === 1 ? 'it' : 'them'} yet.`;
    else if (picsSig(S, d) === sig) { d.shareSig = sig; saveSessions(); }
  } catch (e) { st.err = 'Couldn’t update the players’ page: ' + (e.message || e); }
  st.busy = false; show();
  if (st.again) { st.again = false; picsSchedule(S, d, 100); }
  else if (!st.err && d.shareSig !== picsSig(S, d)) picsSchedule(S, d, 300);   // changed while uploading
}
// session renamed / deleted, item removed: keep the players' page in step
function picsSessionRenamed(S) { for (const d of S.docs) if (d.type === 'pics' && d.shared) picsSchedule(S, d); }
function picsUnshare(d) { if (d && d.type === 'pics' && d.shared && d.shareId && picsOn()) VSync.shareDel(d.shareId).catch(() => { }); }

// PDF: the QR code (when shared), then every picture with its name
async function picsPdf(S, d) {
  const list = (d.pics || []).filter(p => mdImgSrc(p.src)); if (!list.length) return null;
  const w = await makeWriter(d.title); w.newPage(); w.header(d.title, S.name);
  if (d.shared && d.shareId) {
    try {
      await loadQr(); const url = picsUrl(d.shareId), size = 150, x0 = w.MG, y0 = w.y - size;
      const qr = qrcode(0, 'M'); qr.addData(url); qr.make();
      const n = qr.getModuleCount(), m = size / (n + 4);
      for (let r = 0; r < n; r++) for (let c = 0; c < n;) { if (!qr.isDark(r, c)) { c++; continue; } let e = c; while (e < n && qr.isDark(r, e)) e++; w.page.drawRectangle({ x: x0 + (2 + c) * m, y: y0 + size - (2 + r + 1) * m - 0.02, width: (e - c) * m, height: m + 0.04, color: w.rgb(0, 0, 0) }); c = e; }
      w.T('Scan to see and download these pictures', x0 + size + 14, w.y - 24, 13, w.FB);
      w.T(url, x0 + size + 14, w.y - 42, 8, w.F, w.grey);
      w.y -= size + 14;
    } catch (e) { }
  }
  for (const p of list) { w.h(p.name, 3); await mdPdfImage(w, { src: p.src, alt: p.name }); }   // names exactly as players see them
  return w.bytes();
}
