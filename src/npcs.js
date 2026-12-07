// ---------- NPC roster (core: every game system) ----------
// store 'npcs' (per system): {title, list: [{id, code, name, race, location, gm, player, pt, pdirty, hist}], shared, shareId, shareSig, gen}
//   code   = the "ID" the GM and players see (001, 002… by default; free text)
//   gm     = GM notes: never leave this device / the GM's sync
//   player = player notes: players see and edit them on npcs.php; pt = the server time of the text we have,
//            pdirty = changed here and not yet on the players' page
//   hist   = earlier player notes [{text, at}] (anyone with the link can change them: this undoes vandalism):
//            the 3 newest + how the note looked at the start of each of the last 7 days (npcKeep)
//   gen    = bumped by "New link": a new roster id, the old link stops working
// Sharing needs sync: sync.php npc_set publishes ID, name, race and location (+ seeds new player notes) to
// .vanadium-data/rosters/<rid>/; players open npcs.php?r=<rid> (one QR code per game system).
// rid = 22 characters from the key's private salt + the system id: the same on every device, unguessable.
let NPCR = null;
const npcState = {};
let npcTimer = null, npcPoll = null;
const npcR = () => {
  if (NPCR) return NPCR;
  const r = store.get('npcs', null);
  NPCR = r && typeof r === 'object' && Array.isArray(r.list) ? r : { title: '', list: [] };
  return NPCR;
};
const npcSave = () => store.set('npcs', npcR());
const npcOn = () => !!(window.VSync && VSync.status().enabled);
const npcTitle = R => (R.title || '').trim() || 'NPCs';
const npcUrl = rid => { const u = new URL('npcs.php', location.href); u.hash = ''; u.search = '?r=' + rid; return u.href; };
const npcSig = R => JSON.stringify([npcTitle(R), R.list.map(n => [n.id, n.code || '', n.name || '', n.race || '', n.location || ''])]);
async function npcRosterId(R) { return cardImageId(await VSync.cardSalt(), 'npc-roster\n' + SYS.id + (R.gen ? '\n' + R.gen : '')); }
const NPC_HIST_DAYS = 7, NPC_HIST_CHARS = 10000;
function npcKeep(n, text) {
  if (!text || !String(text).trim()) return;
  const now = Date.now();
  const h = [{ text: String(text).slice(0, 4000), at: now }, ...(Array.isArray(n.hist) ? n.hist : []).filter(x => x && typeof x.text === 'string' && x.text !== text && +x.at)];
  const out = h.slice(0, 3), days = new Set(out.map(x => new Date(x.at).toDateString()));
  // older ones: the oldest of each day (from before anything that happened that day), for a week
  for (const x of h.slice(3).filter(x => now - x.at < NPC_HIST_DAYS * 864e5).reverse()) { const d = new Date(x.at).toDateString(); if (!days.has(d)) { days.add(d); out.push(x); } }
  out.sort((a, b) => b.at - a.at);
  let total = 0; n.hist = out.filter(x => (total += x.text.length) <= NPC_HIST_CHARS || x === out[0]);
}
const npcNextCode = R => { const m = Math.max(0, ...R.list.map(n => /^\d+$/.test(n.code || '') ? +n.code : 0)); return String(m + 1).padStart(3, '0'); };
const npcSorted = R => [...R.list].sort((a, b) => String(a.code || '').localeCompare(String(b.code || ''), undefined, { numeric: true }) || String(a.name || '').localeCompare(String(b.name || '')));
const npcShown = () => !!$('#npc-list');

function npcStatusHtml(R) {
  const st = npcState;
  if (st.busy) return 'Updating the players’ page…';
  if (st.err) return `<span class="pperr">${esc(st.err)}</span> <button class="btn ghost sm" id="npc-retry">Try again</button>`;
  return R.shareSig === npcSig(R) && !R.list.some(n => n.pdirty) ? `The players’ page is up to date.${st.at ? ` Player notes checked ${new Date(st.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}.` : ''}` : 'Updating soon…';
}
function npcRows(R) {
  const list = npcSorted(R);
  if (!list.length) return '<tr class="npcempty"><td colspan="5">No NPCs yet. Add the people your group meets with “+ NPC”.</td></tr>';
  const snip = s => { s = String(s || '').replace(/\s+/g, ' ').trim(); return s.length > 90 ? s.slice(0, 88) + '…' : s; };
  return list.map(n => `<tr data-ni="${esc(n.id)}" tabindex="0" data-s="${esc([n.code, n.name, n.race, n.location, n.gm, n.player].join(' ').toLowerCase())}">
    <td class="npcc">${esc(n.code || '')}</td><td><b>${esc(n.name || 'Unnamed')}</b></td><td>${esc(n.race || '')}</td><td>${esc(n.location || '')}</td>
    <td class="npcn">${n.gm ? '<span class="npcgm" title="Has GM notes">GM</span>' : ''}${esc(snip(n.player))}${n.pdirty && R.shared ? ' <span class="npcpend" title="Not on the players’ page yet">•</span>' : ''}</td></tr>`).join('');
}
function npcsPage() {
  document.title = 'NPC Roster — Vanadium';
  const R = npcR();
  let share;
  if (!npcOn()) share = `<p class="note">To show the roster to your players with one QR code, turn on <a href="#sync">sync</a> (it needs this site’s PHP server).</p>`;
  else if (!R.shared) share = `<p>Players scan one QR code to see everyone’s ID, name, race and location, and to read and write the player notes. GM notes are never shared. Anyone with the code or link can see the roster and change the player notes.</p><div class="row"><button class="btn" id="npc-share">Share with players</button></div>`;
  else share = `<div class="npcsh"><div class="ppqr" id="npc-qr" title="QR code for the players’ page"></div><div><p><b>Shared with players.</b> <span id="npc-status">${npcStatusHtml(R)}</span></p>
    <p class="note">Players see ID, name, race, location and the player notes, and can edit the player notes. Their changes show up here.</p>
    <div class="row"><a class="btn ghost sm" id="npc-open" target="_blank" rel="noopener">Open players’ page</a><button class="btn ghost sm" id="npc-copy">Copy link</button><button class="btn ghost sm" id="npc-refresh">Check for player notes</button><button class="btn ghost sm" id="npc-new" title="If the link got to people who shouldn’t have it">New link</button><button class="btn ghost sm danger" id="npc-stop">Stop sharing</button></div></div></div>`;
  $('#main').innerHTML = `<div class="lib npcp"><h1>NPC Roster</h1>
    <p class="note">The people your group meets. GM notes stay with you. Player notes are for your players: once the roster is shared, they can read and edit them on their phones.</p>
    <div class="synccard"><h2>Players’ page</h2>
      <label class="npctl">Title on the players’ page<input id="npc-title" maxlength="120" placeholder="NPCs" value="${esc(R.title || '')}"></label>
      ${share}</div>
    <div class="npcbar"><input type="search" id="npc-q" placeholder="Search names, races, places, notes…" aria-label="Search the roster"><button class="btn" id="npc-add">+ NPC</button></div>
    <div class="npctw"><table class="npct"><thead><tr><th>ID</th><th>Name</th><th>Race</th><th>Location</th><th>Notes</th></tr></thead><tbody id="npc-list">${npcRows(R)}</tbody></table></div></div>`;
  wireNpcs(R);
}
function npcFilter() {
  const q = ($('#npc-q')?.value || '').trim().toLowerCase();
  $$('#npc-list tr[data-ni]').forEach(tr => tr.hidden = !!q && !q.split(/\s+/).every(w => tr.dataset.s.includes(w)));
}
function npcRedraw() {
  if (!npcShown()) return;
  const R = npcR();
  $('#npc-list').innerHTML = npcRows(R); npcWireRows(); npcFilter();
  const s = $('#npc-status'); if (s) { s.innerHTML = npcStatusHtml(R); const r = $('#npc-retry'); if (r) r.onclick = () => npcSync(); }
}
function npcWireRows() {
  $$('#npc-list tr[data-ni]').forEach(tr => {
    tr.onclick = () => { const n = npcR().list.find(x => x.id === tr.dataset.ni); if (n) npcEdit(n, false); };
    tr.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); tr.onclick(); } };
  });
}
function wireNpcs(R) {
  npcWireRows();
  $('#npc-q').oninput = npcFilter;
  $('#npc-add').onclick = () => npcEdit({ id: uid('n'), code: npcNextCode(R), name: '', race: '', location: '', gm: '', player: '' }, true);
  $('#npc-title').onchange = e => { R.title = e.target.value.trim().slice(0, 120); npcSave(); if (R.shared) npcSchedule(); };
  if ($('#npc-share')) $('#npc-share').onclick = async () => {
    const b = $('#npc-share'); b.disabled = true; b.textContent = 'Sharing…';
    try { R.shareId = await npcRosterId(R); R.shared = true; delete R.shareSig; R.list.forEach(n => { if (n.player) n.pdirty = true; }); npcSave(); npcsPage(); await npcSync(); }
    catch (e) { toast(esc(e.message || e), 6000); npcsPage(); }
  };
  if (R.shared) {
    const fill = rid => {
      const url = npcUrl(rid); if ($('#npc-open')) $('#npc-open').href = url;
      if ($('#npc-copy')) $('#npc-copy').onclick = async () => { try { await navigator.clipboard.writeText(url); toast('Link copied'); } catch (e) { prompt('Copy this link:', url); } };
      loadQr().then(() => { const el = $('#npc-qr'); if (!el) return; const qr = qrcode(0, 'M'); qr.addData(url); qr.make(); el.innerHTML = qr.createSvgTag({ cellSize: 4, margin: 2, scalable: true }); }).catch(() => { });
    };
    if (R.shareId) fill(R.shareId); else if (npcOn()) npcRosterId(R).then(rid => { R.shareId = rid; npcSave(); fill(rid); }).catch(() => { });
    if ($('#npc-stop')) $('#npc-stop').onclick = async () => {
      if (!await confirmSheet('Stop sharing the roster? The players’ page and its QR code stop working and the player notes on it are removed from the server (your copy here stays). Sharing again later gives the same code.', 'Stop sharing')) return;
      try { if (R.shareId) await VSync.npcDel(R.shareId); R.shared = false; delete R.shareSig; npcSave(); npcsPage(); toast('No longer shared'); }
      catch (e) { toast(esc(e.message || e), 6000); }
    };
    if ($('#npc-refresh')) $('#npc-refresh').onclick = () => npcSync();
    if ($('#npc-new')) $('#npc-new').onclick = async () => {
      if (!await confirmSheet('Make a new link and QR code? The old ones stop working at once: only people you give the new code to can open the roster. Player notes are kept.', 'New link')) return;
      await npcSync();   // first fetch what the players wrote, so nothing is lost
      if (npcState.err) { toast(esc(npcState.err), 6000); return; }
      try {
        if (R.shareId) await VSync.npcDel(R.shareId);
        R.gen = (R.gen || 0) + 1; R.shareId = await npcRosterId(R); delete R.shareSig; npcSave(); npcsPage();
        await npcSync(); toast('New link ready. The old link no longer works.', 4000);
      } catch (e) { toast(esc(e.message || e), 6000); npcsPage(); }
    };
    if (npcOn()) npcSchedule(200);   // fetch what the players wrote
    clearInterval(npcPoll);
    npcPoll = setInterval(() => { if (!npcShown()) { clearInterval(npcPoll); npcPoll = null; return; } if (!document.hidden && !document.querySelector('.npcdlg')) npcSync(); }, 60000);
  }
}

function npcEdit(n, isNew) {
  const R = npcR();
  const el = document.createElement('div'); el.className = 'dlg npcdlg';
  el.innerHTML = `<div class="dlg-b"><h2>${isNew ? 'New NPC' : 'NPC'}</h2>
    <div class="npcf"><label class="npcfc">ID<input id="nf-code" maxlength="20"></label><label class="npcfn">Name<input id="nf-name" maxlength="120"></label>
      <label>Race<input id="nf-race" maxlength="80"></label><label>Location<input id="nf-loc" maxlength="120"></label></div>
    <label class="npcfl">GM notes <span>only you see these</span><textarea id="nf-gm" rows="5"></textarea></label>
    <label class="npcfl">Player notes <span>${R.shared ? 'your players see and can edit these' : 'your players see and can edit these once the roster is shared'}</span><textarea id="nf-pl" rows="4" maxlength="4000"></textarea></label>
    ${(n.hist || []).length ? `<details class="npchist"><summary>Earlier versions of the player notes (${n.hist.length})</summary>${n.hist.map((h, i) => `<div class="npch"><div><span>${esc(new Date(h.at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }))}</span><button class="btn ghost sm" data-hr="${i}">Use this</button></div><pre>${esc(h.text)}</pre></div>`).join('')}</details>` : ''}
    <div class="dlgfoot">${isNew ? '' : '<button class="btn ghost danger" id="nf-del">Delete</button>'}<span style="flex:1"></span>${isNew ? '<button class="btn ghost" id="nf-no">Cancel</button>' : ''}<button class="btn" id="nf-ok">${isNew ? 'Add' : 'Done'}</button></div></div>`;
  document.body.appendChild(el);
  const f = { code: '#nf-code', name: '#nf-name', race: '#nf-race', location: '#nf-loc', gm: '#nf-gm', player: '#nf-pl' };
  for (const k in f) el.querySelector(f[k]).value = n[k] || '';
  el.querySelectorAll('[data-hr]').forEach(b => b.onclick = e => { e.preventDefault(); const h = n.hist[+b.dataset.hr]; if (h) { el.querySelector('#nf-pl').value = h.text; el.querySelector('#nf-pl').focus(); } });
  let done = false, downOut = false;
  const close = save => {
    if (done) return; done = true; el.remove(); document.removeEventListener('keydown', key);
    if (!save) return;
    const v = {}; for (const k in f) v[k] = el.querySelector(f[k]).value;
    ['code', 'name', 'race', 'location'].forEach(k => v[k] = v[k].trim());
    v.player = v.player.replace(/\s+$/, '').slice(0, 4000);
    if (isNew && !Object.values(v).some(x => x.trim() && x !== n.code)) return;   // nothing typed
    const playerChanged = (n.player || '') !== v.player;
    if (playerChanged && !isNew) npcKeep(n, n.player);
    Object.assign(n, v);
    if (playerChanged) n.pdirty = true;
    if (isNew) R.list.push(n);
    npcSave(); npcRedraw();
    if (R.shared) npcSchedule();
  };
  const key = e => { if (e.key === 'Escape') close(!isNew); };
  document.addEventListener('keydown', key);
  el.addEventListener('mousedown', e => { downOut = e.target === el; });
  el.addEventListener('click', e => { if (e.target === el && downOut) close(!isNew); });
  el.querySelector('#nf-ok').onclick = () => close(true);
  if (el.querySelector('#nf-no')) el.querySelector('#nf-no').onclick = () => close(false);
  if (el.querySelector('#nf-del')) el.querySelector('#nf-del').onclick = async () => {
    if (!await confirmSheet(`Delete “${n.name || 'this NPC'}”${R.shared ? ' (also from the players’ page, with its player notes)' : ''}?`, 'Delete')) return;
    done = true; el.remove(); document.removeEventListener('keydown', key);
    R.list = R.list.filter(x => x !== n); npcSave(); npcRedraw();
    if (R.shared) npcSchedule();
  };
  el.querySelector(isNew ? '#nf-name' : '#nf-gm').focus();   // at once: a delayed focus could move typing that already started
}

// ---- the players' page ----
function npcSchedule(ms = 800) { clearTimeout(npcTimer); npcTimer = setTimeout(() => npcSync(), ms); }
// what the server has → here. Returns the NPCs whose player notes changed here and still have to go up.
function npcApplyNotes(R, notes) {
  const push = []; let changed = false;
  for (const n of R.list) {
    const s = notes && notes[n.id];
    if (n.pdirty) {
      if (s && s.text === (n.player || '')) { n.pt = s.t; delete n.pdirty; changed = true; } else push.push(n);
    } else if (s && s.t !== n.pt && typeof s.text === 'string') { if (s.text !== (n.player || '')) npcKeep(n, n.player); n.player = s.text; n.pt = s.t; changed = true; }
  }
  return { push, changed };
}
async function npcSync() {
  const R = npcR(), st = npcState;
  if (!R.shared || !npcOn()) return;
  if (st.busy) { st.again = true; return; }
  const show = () => { const s = npcShown() && $('#npc-status'); if (s) { s.innerHTML = npcStatusHtml(R); const r = $('#npc-retry'); if (r) r.onclick = () => npcSync(); } };
  Object.assign(st, { busy: true, err: '' }); show();
  let merged = 0, changed = false;
  try {
    const rid = R.shareId || (R.shareId = await npcRosterId(R)), sig = npcSig(R);
    let notes;
    if (R.shareSig !== sig) {
      notes = await VSync.npcSet(rid, { title: npcTitle(R), npcs: R.list.map(n => ({ id: n.id, code: n.code || '', name: n.name || '', race: n.race || '', location: n.location || '', player: n.player || '' })) });
      if (npcSig(R) === sig) R.shareSig = sig;
      changed = true;
    } else {
      const r = await fetch(npcUrl(rid) + '&a=notes', { cache: 'no-store' });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || 'HTTP ' + r.status);
      notes = j.notes || {};
    }
    const a = npcApplyNotes(R, notes); changed = changed || a.changed;
    for (const n of a.push) {
      if (!R.list.includes(n)) continue;
      const text = n.player || '';
      const r = await fetch(npcUrl(rid) + '&a=note', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: n.id, text, base: n.pt == null ? '' : String(n.pt) }) });
      const j = await r.json().catch(() => ({}));
      if (r.status === 404) continue;   // not on the players' page yet: goes up with the next npc_set
      if (!r.ok) throw new Error(j.error || 'HTTP ' + r.status);
      if ((n.player || '') === text) { if (typeof j.text === 'string') n.player = j.text; delete n.pdirty; }
      n.pt = j.t; changed = true;
      if (j.merged) merged++;
    }
    st.at = Date.now();
  } catch (e) { st.err = 'Couldn’t update the players’ page: ' + (e.message || e); }
  if (changed) npcSave();
  st.busy = false;
  if (merged) toast(`Players changed ${merged === 1 ? 'a note' : merged + ' notes'} at the same time: both texts were kept.`, 5000);
  if (changed && !document.querySelector('.npcdlg')) npcRedraw(); else show();
  if (st.again) { st.again = false; npcSchedule(100); }
  else if (!st.err && (R.shareSig !== npcSig(R))) npcSchedule(300);
}
