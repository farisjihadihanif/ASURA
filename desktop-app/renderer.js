const $ = (id) => document.getElementById(id);
const SUBMIT_TRIGGER_PHRASES = new Set([
  'terbitkan',
  'terbitkan surat',
  'terbitkan ulang',
  'buat dan terbitkan surat',
  'buat surat',
  'buat surat custom',
  'ajukan',
  'ajukan surat',
  'ajukan ulang',
  'ajukan sekarang',
  'lanjut',
  'submit',
]);
const state = {
  user: null,
  threadId: null,
  intent: null,
  slots: {},
  isReadyToDraft: false,
  latestRequest: null,
  lastKnownStatus: null,
  pollTimer: null,
  showEmailBox: false,
  isPrinting: false,
  lastMessagesSig: '',
  lastActionSig: '',
};
function isCustomIntent(code) {
  return String(code || '').toUpperCase().startsWith('CUSTOM');
}
function canSubmitNow() {
  return Boolean(
    state.isReadyToDraft &&
      state.intent &&
      (!state.latestRequest ||
        state.latestRequest.kode_surat !== state.intent ||
        ['FAILED', 'REJECTED'].includes(state.latestRequest.status))
  );
}
function stripEmojiText(str) {
  return String(str || '')
    .replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\uFE0F]/gu, '')
    .replace(/\s{2,}/g, ' ')
    .trim();
}
function formatRichBubbleHtml(rawText) {
  const cleanedRaw = stripEmojiText(rawText);
  const escaped = cleanedRaw
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
  return escaped
    .split('\n')
    .map((line) => {
      const trimmed = line.trim();
      if (!trimmed) return '<div style="height:6px;"></div>';
      let formatted = line
        .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
        .replace(/\*([^*\n]+?)\*/g, '<em>$1</em>')
        .replace(
          /`([^`\n]+?)`/g,
          '<code style="background:#fbf5f0;border:1px solid #eadfd7;padding:1px 5px;border-radius:5px;font-family:monospace;font-size:11px;color:#b85328;">$1</code>'
        )
        .replace(/\*\*/g, '')
        .replace(/`/g, '');
      if (/^[-•]\s+/.test(trimmed)) {
        formatted = formatted.replace(
          /^\s*[-•]\s+/,
          '<span style="color:#d76b3e;font-weight:bold;margin-right:5px;">•</span>'
        );
        return `<div style="padding-left:4px;margin:2px 0;">${formatted}</div>`;
      }
      return `<div style="margin:2px 0;">${formatted}</div>`;
    })
    .join('');
}
function formatBubbleTime(value) {
  const d = value ? new Date(value) : new Date();
  const ok = !Number.isNaN(d.getTime());
  return (ok ? d : new Date()).toLocaleTimeString('id-ID', { hour: '2-digit', minute: '2-digit', hour12: false }).replace('.', ':');
}
async function copyPlainText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      document.body.removeChild(ta);
      return ok;
    } catch {
      return false;
    }
  }
}
function appendBubble(text, sender = 'assistant', createdAt = null) {
  const div = document.createElement('div');
  div.className = `bubble ${sender}`;
  const body = document.createElement('div');
  body.innerHTML = formatRichBubbleHtml(text);
  div.appendChild(body);
  const meta = document.createElement('div');
  meta.className = 'bubble-meta';
  const time = document.createElement('span');
  time.textContent = formatBubbleTime(createdAt);
  const copyBtn = document.createElement('button');
  copyBtn.type = 'button';
  copyBtn.textContent = 'Salin';
  copyBtn.title = 'Salin teks';
  copyBtn.addEventListener('click', async () => {
    if (await copyPlainText(String(text || ''))) {
      copyBtn.textContent = 'Tersalin';
      setTimeout(() => { copyBtn.textContent = 'Salin'; }, 1500);
    }
  });
  meta.appendChild(time);
  meta.appendChild(copyBtn);
  div.appendChild(meta);
  $('messages-box').appendChild(div);
  $('messages-box').scrollTop = $('messages-box').scrollHeight;
}
const ATTACH_MAX_FILES = 5;
const ATTACH_MAX_BYTES = 10 * 1024 * 1024;
const ATTACH_OK_TYPES = /^(application\/pdf|image\/(png|jpe?g|webp|heic|heif|gif))$/i;
const pendingFiles = [];
function renderAttachStrip() {
  const strip = $('attach-strip');
  strip.innerHTML = '';
  strip.hidden = pendingFiles.length === 0;
  pendingFiles.forEach((f, idx) => {
    const chip = document.createElement('div');
    chip.className = 'attach-chip';
    const name = document.createElement('span');
    name.textContent = f.name;
    const rm = document.createElement('button');
    rm.type = 'button';
    rm.textContent = '×';
    rm.title = 'Hapus lampiran';
    rm.addEventListener('click', () => {
      pendingFiles.splice(idx, 1);
      renderAttachStrip();
    });
    chip.appendChild(name);
    chip.appendChild(rm);
    strip.appendChild(chip);
  });
}
function addPendingFiles(fileList) {
  for (const f of Array.from(fileList || [])) {
    if (pendingFiles.length >= ATTACH_MAX_FILES) {
      showPopupModal(`Maksimal ${ATTACH_MAX_FILES} lampiran per pesan.`, { title: 'Lampiran', type: 'error' });
      break;
    }
    if (!ATTACH_OK_TYPES.test(f.type || '')) {
      showPopupModal('Lampiran harus berupa PDF atau gambar (PNG, JPG, WEBP).', { title: 'Lampiran', type: 'error' });
      continue;
    }
    if (f.size > ATTACH_MAX_BYTES) {
      showPopupModal('Ukuran lampiran maksimal 10 MB per berkas.', { title: 'Lampiran', type: 'error' });
      continue;
    }
    let file = f;
    if (!file.name || file.name === 'image.png') {
      const ext = (file.type.split('/')[1] || 'png').replace('jpeg', 'jpg');
      file = new File([f], `tempel-${Date.now()}.${ext}`, { type: f.type });
    }
    pendingFiles.push(file);
  }
  renderAttachStrip();
}
function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || '').split(',')[1] || '');
    reader.onerror = () => reject(reader.error || new Error('Gagal membaca berkas.'));
    reader.readAsDataURL(file);
  });
}
let agentProgressTimer = null;
function hideAgentProgress() {
  if (agentProgressTimer) clearInterval(agentProgressTimer);
  agentProgressTimer = null;
  const el = $('agent-progress');
  if (el) el.remove();
}
// Indikator "ASURA sedang bekerja": mengganti langkah tiap beberapa detik agar pengguna tahu agen masih memproses.
function showAgentProgress(mode = 'chat') {
  hideAgentProgress();
  const steps = mode === 'issue'
    ? ['Menyusun draf surat', 'Menentukan penandatangan', 'Membuat nomor surat dan QR verifikasi', 'Menerbitkan PDF']
    : ['Membaca permintaanmu', 'Memeriksa data akademik', 'Memilih jenis surat yang tepat', 'Menyusun jawaban'];
  const div = document.createElement('div');
  div.id = 'agent-progress';
  div.className = 'bubble assistant agent-progress';
  div.setAttribute('role', 'status');
  const title = document.createElement('div');
  title.className = 'ap-title';
  title.textContent = 'ASURA sedang bekerja';
  const dots = document.createElement('span');
  dots.className = 'ap-dots';
  dots.innerHTML = '<i></i><i></i><i></i>';
  title.appendChild(dots);
  const step = document.createElement('div');
  step.className = 'ap-step';
  step.textContent = `${steps[0]}...`;
  div.appendChild(title);
  div.appendChild(step);
  $('messages-box').appendChild(div);
  $('messages-box').scrollTop = $('messages-box').scrollHeight;
  let i = 0;
  agentProgressTimer = setInterval(() => {
    i = Math.min(i + 1, steps.length - 1);
    step.textContent = `${steps[i]}...`;
  }, 2600);
}
async function apiCall(request) {
  try {
    return await window.asuraAPI.api.call(request);
  } catch (err) {
    if (/SESSION_INVALID/.test(String(err?.message || ''))) {
      handleSessionInvalid();
      const e = new Error('Sesi berakhir. Silakan masuk kembali.');
      e.sessionInvalid = true;
      throw e;
    }
    throw err;
  }
}
function handleSessionInvalid() {
  const loginVisible = $('view-login') && !$('view-login').hidden;
  if (state.sessionInvalid && loginVisible) return;
  state.sessionInvalid = true;
  hideAgentProgress();
  applyAuthState(null);
  showPopupModal(
    'Akun Anda tidak ditemukan atau sesi telah berakhir. Silakan masuk kembali.',
    { title: 'Akun Tidak Ditemukan', type: 'error', force: true },
  );
}
function cleanIpcError(err, fallback = 'Terjadi kesalahan.') {
  const raw = typeof err === 'string' ? err : (err?.message || '');
  const stripped = String(raw)
    .replace(/^Error invoking remote method '[^']+':\s*/i, '')
    .replace(/^(ReferenceError|TypeError|Error):\s*/i, '')
    .trim();
  return stripped || fallback;
}
function hidePopupModal() {
  const backdrop = $('asura-modal-backdrop');
  if (backdrop) backdrop.hidden = true;
  // Pengguna sudah menutup popup sesi berakhir: popup berikutnya (mis. Login Gagal) harus boleh tampil.
  state.sessionInvalid = false;
}
function showPopupModal(message, options = {}) {
  // Setelah sesi tidak valid, popup lain (mis. "Gagal") tidak boleh menimpa popup "Akun Tidak Ditemukan".
  if (state.sessionInvalid && !options.force) return;
  const cleanMsg = cleanIpcError(message, 'Terjadi kesalahan.');
  const lower = cleanMsg.toLowerCase();
  const type = options.type || (
    lower.includes('berhasil') ? 'success'
      : lower.includes('dibatalkan') || lower.includes('ditutup') ? 'info'
        : 'error'
  );
  const title = options.title || (
    type === 'success' ? 'Berhasil'
      : type === 'info' ? 'Informasi'
        : 'Terjadi Kendala'
  );
  const iconEl = $('asura-modal-icon');
  if (iconEl) {
    iconEl.className = `asura-modal-icon is-${type}`;
    iconEl.textContent = type === 'success' ? '✓' : type === 'info' ? 'i' : '!';
  }
  if ($('asura-modal-title')) $('asura-modal-title').textContent = title;
  if ($('asura-modal-message')) $('asura-modal-message').textContent = cleanMsg;
  if ($('asura-modal-backdrop')) {
    $('asura-modal-backdrop').hidden = false;
    $('asura-modal-ok')?.focus();
  }
}
function showPersistentNotice(message, options = {}) {
  showPopupModal(message, options);
}
async function uploadCustomSignatureDesktop(requestId) {
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = 'image/png,image/jpeg,image/webp';
  input.onchange = async () => {
    const file = input.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        await apiCall({
          method: 'POST',
          endpoint: `/api/surat/requests/${requestId}/upload-signature/`,
          body: { signature_data_uri: String(reader.result || '') },
        });
        appendBubble('Tanda tanganmu berhasil dipasang ke dokumen PDF.');
      } catch (err) {
        appendBubble(`Gagal memasang tanda tangan: ${err.message}`);
      }
    };
    reader.readAsDataURL(file);
  };
  if (window.asuraAPI?.window?.setAutoCloseLock) { void window.asuraAPI.window.setAutoCloseLock(true); }
  window.addEventListener('focus', () => { if (window.asuraAPI?.window?.setAutoCloseLock) { setTimeout(() => void window.asuraAPI.window.setAutoCloseLock(false), 300); } }, { once: true });
  input.click();
}
function renderActionBar(options = [], force = false) {
  const reqIsCustom = isCustomIntent(state.latestRequest?.kode_surat);
  const reqReady =
    state.latestRequest &&
    (reqIsCustom || ['APPROVED', 'SENT', 'PRINTED'].includes(state.latestRequest.status));
  const rawSigMode =
    state.latestRequest?.signature_mode ||
    state.latestRequest?.payload_data?._signature_mode ||
    'barcode';
  const sigMode = rawSigMode === 'wet' ? 'wet' : 'barcode';
  const actionSig = JSON.stringify({
    options,
    canSubmit: canSubmitNow(),
    intent: state.intent,
    reqId: state.latestRequest?.id || null,
    reqStatus: state.latestRequest?.status || null,
    reqIsCustom,
    sigMode,
    showEmailBox: state.showEmailBox,
    isPrinting: state.isPrinting,
  });
  if (!force && actionSig === state.lastActionSig) {
    return;
  }
  state.lastActionSig = actionSig;
  const bar = $('action-bar');
  bar.innerHTML = '';
  bar.style.flexDirection = 'column';
  bar.style.alignItems = 'stretch';
  const row = document.createElement('div');
  row.style.display = 'flex';
  row.style.flexWrap = 'wrap';
  row.style.gap = '6px';
  options.forEach((opt) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'chip-btn';
    btn.textContent = stripEmojiText(opt.label);
    btn.onclick = () => void sendMessage(opt.value);
    row.appendChild(btn);
  });
  if (canSubmitNow()) {
    const submitBtn = document.createElement('button');
    submitBtn.type = 'button';
    submitBtn.className = 'chip-btn primary-chip';
    submitBtn.textContent = isCustomIntent(state.intent)
      ? 'Buat Surat Custom'
      : 'Terbitkan Surat';
    submitBtn.onclick = () => void createAndIssueSurat();
    row.appendChild(submitBtn);
  }
  if (reqReady) {
    if (reqIsCustom) {
      const sigBtn = document.createElement('button');
      sigBtn.type = 'button';
      sigBtn.className = 'chip-btn';
      sigBtn.textContent = 'Upload TTD Saya';
      sigBtn.onclick = () => void uploadCustomSignatureDesktop(state.latestRequest.id);
      row.appendChild(sigBtn);
    } else {
      [
        { mode: 'barcode', label: 'Barcode (QR)' },
        { mode: 'wet', label: 'TTD Basah' },
      ].forEach(({ mode, label }) => {
        const modeBtn = document.createElement('button');
        modeBtn.type = 'button';
        modeBtn.className = sigMode === mode ? 'chip-btn dark-chip' : 'chip-btn';
        modeBtn.textContent = label;
        modeBtn.onclick = () => void updateSignatureModeDesktop(state.latestRequest.id, mode);
        row.appendChild(modeBtn);
      });
    }
    const emailBtn = document.createElement('button');
    emailBtn.type = 'button';
    emailBtn.className = 'chip-btn primary-chip';
    emailBtn.textContent = 'Kirim ke Email';
    emailBtn.onclick = () => {
      state.showEmailBox = !state.showEmailBox;
      renderActionBar(options, true);
    };
    row.appendChild(emailBtn);
    const printBtn = document.createElement('button');
    printBtn.type = 'button';
    printBtn.className = 'chip-btn dark-chip';
    printBtn.disabled = state.isPrinting;
    printBtn.textContent = state.isPrinting ? 'Menyiapkan cetak...' : 'Cetak ke Printer';
    printBtn.onclick = () => void printApprovedSurat(state.latestRequest.id);
    row.appendChild(printBtn);
    const downloadBtn = document.createElement('button');
    downloadBtn.type = 'button';
    downloadBtn.className = 'chip-btn';
    downloadBtn.disabled = state.isPrinting;
    downloadBtn.textContent = 'Unduh PDF';
    downloadBtn.onclick = () => void downloadSuratPdf(state.latestRequest.id);
    row.appendChild(downloadBtn);
  }
  bar.appendChild(row);
  if (state.showEmailBox && state.latestRequest) {
    const box = document.createElement('div');
    box.style.marginTop = '8px';
    box.style.padding = '8px';
    box.style.background = '#ffffff';
    box.style.border = '1px solid #eadfd7';
    box.style.borderRadius = '12px';
    box.style.display = 'flex';
    box.style.gap = '6px';
    const inp = document.createElement('input');
    inp.type = 'email';
    inp.placeholder = 'Masukkan email tujuan...';
    inp.value = state.latestRequest.target_destination_address || state.user?.email || '';
    inp.style.flex = '1';
    inp.style.padding = '6px 9px';
    inp.style.fontSize = '11.5px';
    inp.style.border = '1px solid #eadfd7';
    inp.style.borderRadius = '8px';
    const sendBtn = document.createElement('button');
    sendBtn.type = 'button';
    sendBtn.className = 'chip-btn primary-chip';
    sendBtn.textContent = 'Kirim';
    sendBtn.onclick = async () => {
      const target = inp.value.trim();
      if (!target) return;
      sendBtn.disabled = true;
      sendBtn.textContent = '...';
      await sendEmailInline(state.latestRequest.id, target);
    };
    box.appendChild(inp);
    box.appendChild(sendBtn);
    bar.appendChild(box);
  }
}
async function loadHistoryList() {
  try {
    const threads = await apiCall({
      method: 'GET',
      endpoint: '/api/surat/chat/threads/',
    });
    const listEl = $('history-list');
    listEl.innerHTML = '';
    if (!Array.isArray(threads) || threads.length === 0) {
      listEl.innerHTML = '<div style="font-size:11px;color:#857870;">Belum ada riwayat chat.</div>';
      return;
    }
    threads.forEach((t) => {
      const row = document.createElement('div');
      row.className = `history-item ${t.thread_id === state.threadId ? 'active' : ''}`;
      const openBtn = document.createElement('button');
      openBtn.type = 'button';
      openBtn.className = 'history-open-btn';
      openBtn.textContent = t.title || 'Permohonan Surat Baru';
      openBtn.onclick = async () => {
        state.threadId = t.thread_id;
        state.lastMessagesSig = '';
        state.lastActionSig = '';
        $('history-drawer').hidden = true;
        await refreshThreadState(true);
      };
      const delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.className = 'history-del-btn';
      delBtn.textContent = '×';
      delBtn.title = 'Hapus riwayat';
      delBtn.onclick = async (e) => {
        e.stopPropagation();
        await apiCall({
          method: 'DELETE',
          endpoint: `/api/surat/chat/${t.thread_id}/`,
        });
        if (state.threadId === t.thread_id) {
          await initNewThread();
        }
        await loadHistoryList();
      };
      row.appendChild(openBtn);
      row.appendChild(delBtn);
      listEl.appendChild(row);
    });
  } catch {}
}
async function openPopup() {
  $('mascot-btn').hidden = true;
  $('popup-panel').hidden = false;
  await window.asuraAPI.window.setMode(true);
}
async function closePopup() {
  $('header-dropdown').hidden = true;
  $('popup-panel').hidden = true;
  $('mascot-btn').hidden = false;
  await window.asuraAPI.window.closePopup();
}
function applyAuthState(user) {
  state.user = user;
  const loggedIn = Boolean(user);
  if (loggedIn) state.sessionInvalid = false;
  $('view-login').hidden = loggedIn;
  $('view-register').hidden = true;
  $('view-chat').hidden = !loggedIn || user?.role === 'ADMIN';
  $('admin-desktop-note').hidden = !loggedIn || user.role !== 'ADMIN';
  $('btn-menu-dropdown').hidden = !loggedIn;
  $('btn-logout').hidden = !loggedIn;
  $('header-dropdown').hidden = true;
  if (loggedIn) {
    $('user-banner').textContent = `${user.nama} (${user.nip_nim || user.email || user.phone || user.role})`;
    // Mahasiswa kampus yang datanya belum sinkron dari SIA: ingatkan sekali per sesi aplikasi.
    if (
      user.role === 'STUDENT' &&
      user.campus_documents_enabled &&
      user.profile?.sia_synced === false &&
      !state.siaNoticeShown
    ) {
      state.siaNoticeShown = true;
      showPopupModal(
        'Data akademik Anda (semester, IPK, status UKT, beasiswa) belum disinkronkan dari SIA. Buka asura-autosurat.vercel.app, masuk ke Pengaturan, lalu pilih Sinkronkan Data SIA agar surat resmi dibuat dengan data yang benar.',
        { title: 'Sinkronkan Data SIA', type: 'info' },
      );
    }
    if (user.role !== 'ADMIN' && !state.threadId) {
      void initNewThread();
    }
  } else {
    state.threadId = null;
    state.intent = null;
    state.slots = {};
    state.isReadyToDraft = false;
    state.latestRequest = null;
    state.lastKnownStatus = null;
    state.lastMessagesSig = '';
    state.lastActionSig = '';
    $('messages-box').innerHTML = '';
    $('action-bar').innerHTML = '';
  }
}
async function initNewThread() {
  $('messages-box').innerHTML = '';
  $('action-bar').innerHTML = '';
  $('history-drawer').hidden = true;
  $('header-dropdown').hidden = true;
  state.intent = null;
  state.slots = {};
  state.isReadyToDraft = false;
  state.latestRequest = null;
  state.lastKnownStatus = null;
  state.showEmailBox = false;
  state.isPrinting = false;
  state.lastMessagesSig = '';
  state.lastActionSig = '';
  try {
    const res = await apiCall({
      method: 'POST',
      endpoint: '/api/surat/chat/init/',
      body: { title: 'Permohonan Surat (Desktop)' },
    });
    state.threadId = res.thread_id;
    appendBubble('Halo, saya ASURA. Sebutkan surat kampus atau surat custom yang ingin kamu buat.');
    state.lastMessagesSig = 'init';
  } catch (err) {
    if (!err?.sessionInvalid) appendBubble(`Gagal terhubung ke server ASURA: ${cleanIpcError(err)}`);
  }
}
let isRefreshingThread = false;
async function refreshThreadState(forceRender = false) {
  if (!state.threadId || isRefreshingThread) return;
  isRefreshingThread = true;
  try {
    const detail = await apiCall({
      method: 'GET',
      endpoint: `/api/surat/chat/${state.threadId}/`,
    });
    const msgs = detail.messages || [];
    const newMsgSig = msgs.map((m) => `${m.sender}:${m.text}`).join('||');
    if (forceRender || newMsgSig !== state.lastMessagesSig) {
      state.lastMessagesSig = newMsgSig;
      $('messages-box').innerHTML = '';
      msgs.forEach((m) => appendBubble(m.text, m.sender, m.created_at));
    }
    state.intent = detail.kode_surat || detail.intent || null;
    state.slots = detail.collected_slots || {};
    state.isReadyToDraft = Boolean(detail.is_ready_to_draft);
    state.latestRequest = detail.latest_surat_request || null;
    const newStatus = state.latestRequest?.status || null;
    if (
      newStatus === 'APPROVED' &&
      state.lastKnownStatus &&
      state.lastKnownStatus !== 'APPROVED' &&
      !isCustomIntent(state.latestRequest?.kode_surat)
    ) {
      await window.asuraAPI.notifications.show({
        title: 'Surat Resmi Terbit',
        body: `${state.latestRequest.nama_surat} telah diterbitkan otomatis. Pilih Kirim ke Email atau Cetak ke Printer.`,
      });
    }
    state.lastKnownStatus = newStatus;
    renderActionBar(detail.action_options || [], forceRender);
  } catch {
  } finally {
    isRefreshingThread = false;
  }
}
async function sendMessage(text) {
  const clean = String(text || '').trim();
  const files = pendingFiles.slice();
  if (!clean && files.length === 0) return;
  if (!state.threadId) await initNewThread();
  if (files.length === 0 && canSubmitNow() && SUBMIT_TRIGGER_PHRASES.has(clean.toLowerCase())) {
    $('chat-input').value = '';
    await createAndIssueSurat();
    return;
  }
  state.lastMessagesSig = '';
  const shown = clean || `Mengunggah ${files.length} berkas lampiran`;
  appendBubble(files.length ? `${shown}\n(Lampiran: ${files.map((f) => f.name).join(', ')})` : shown, 'user');
  $('chat-input').value = '';
  $('btn-send').disabled = true;
  $('action-bar').innerHTML = '';
  state.lastActionSig = '';
  showAgentProgress('chat');
  try {
    const request = {
      method: 'POST',
      endpoint: `/api/surat/chat/${state.threadId}/`,
      body: { message: clean },
    };
    if (files.length) {
      request.attachments = await Promise.all(
        files.map(async (f) => ({ name: f.name, type: f.type, dataBase64: await fileToBase64(f) })),
      );
    }
    await apiCall(request);
    pendingFiles.length = 0;
    renderAttachStrip();
    await refreshThreadState(true);
  } catch (err) {
    showPopupModal(cleanIpcError(err, "Terjadi kendala."), { title: "Gagal", type: "error" });
  } finally {
    hideAgentProgress();
    $('btn-send').disabled = false;
  }
}
async function createAndIssueSurat() {
  if (!state.intent || !state.threadId) return;
  $('action-bar').innerHTML = '';
  state.lastActionSig = '';
  showAgentProgress('issue');
  try {
    await apiCall({
      method: 'POST',
      endpoint: '/api/surat/request/',
      body: {
        kode_surat: state.intent,
        user_prompt_context: `Permohonan ${state.intent} via ASURA Desktop`,
        payload_data: state.slots,
        thread_id: state.threadId,
      },
    });
    await refreshThreadState(true);
  } catch (err) {
    showPopupModal(cleanIpcError(err, "Gagal memproses surat."), { title: "Gagal Memproses Surat", type: "error" });
  } finally {
    hideAgentProgress();
  }
}
async function updateSignatureModeDesktop(requestId, nextMode) {
  const currentMode =
    state.latestRequest?.signature_mode ||
    state.latestRequest?.payload_data?._signature_mode ||
    'barcode';
  if (currentMode === nextMode) return;
  try {
    const res = await apiCall({
      method: 'POST',
      endpoint: `/api/surat/requests/${requestId}/signature-mode/`,
      body: { signature_mode: nextMode },
    });
    await refreshThreadState(true);
    appendBubble(res?.message || 'Mode tanda tangan diperbarui.');
  } catch (err) {
    showPopupModal(cleanIpcError(err, 'Gagal mengubah mode tanda tangan.'), {
      title: 'Mode Tanda Tangan Gagal',
      type: 'error',
    });
  }
}
async function sendEmailInline(requestId, targetEmail) {
  try {
    await apiCall({
      method: 'POST',
      endpoint: `/api/surat/requests/${requestId}/deliver-email/`,
      body: { recipient_email: targetEmail },
    });
    state.showEmailBox = false;
    await refreshThreadState(true);
  } catch (err) {
    state.showEmailBox = false;
    renderActionBar([], true);
    showPopupModal(cleanIpcError(err, "Gagal mengirim email."), { title: "Kirim Email Gagal", type: "error" });
  }
}
async function printApprovedSurat(requestId) {
  if (state.isPrinting) return;
  state.isPrinting = true;
  renderActionBar([], true);
  try {
    const printRes = await window.asuraAPI.printer.printRequest({ requestId, deviceName: '' });
    if (printRes?.cancelled) {
      showPopupModal('Dialog cetak ditutup; surat belum dicetak.', { title: 'Cetak Dibatalkan', type: 'info' });
      return;
    }
    await apiCall({
      method: 'POST',
      endpoint: `/api/surat/requests/${requestId}/mark-printed/`,
      body: {},
    });
    await refreshThreadState(true);
    showPopupModal(`Surat berhasil dikirim ke printer (${printRes?.deviceName || 'printer pilihan Anda'}).`, {
      title: 'Cetak Berhasil',
      type: 'success',
    });
  } catch (err) {
    const code = cleanIpcError(err, 'PRINT_FAILED');
    const message =
      code.includes('NO_PRINTER_AVAILABLE') || code.includes('NO_PHYSICAL_PRINTER')
        ? 'Printer tidak ditemukan. Hubungkan laptop ke printer terlebih dahulu, atau gunakan tombol Unduh PDF.'
        : code.includes('PRINT_FAILED')
          ? 'Pencetakan gagal. Periksa koneksi printer Anda lalu coba lagi, atau gunakan tombol Unduh PDF.'
          : `Pencetakan tidak berhasil: ${code}`;
    showPopupModal(message, {
      title: code.includes('NO_PRINTER_AVAILABLE') || code.includes('NO_PHYSICAL_PRINTER') ? 'Printer Tidak Ditemukan' : 'Cetak ke Printer Gagal',
      type: 'error',
    });
  } finally {
    state.isPrinting = false;
    renderActionBar([], true);
  }
}
async function downloadSuratPdf(requestId) {
  try {
    const result = await window.asuraAPI.printer.savePdf({ requestId });
    if (result?.cancelled) {
      return;
    }
    showPopupModal(`Salinan PDF berhasil disimpan di: ${result?.filePath || 'folder pilihan Anda'}`, {
      title: 'Unduh PDF Berhasil',
      type: 'success',
    });
  } catch (err) {
    showPopupModal(`Unduh PDF gagal: ${cleanIpcError(err, 'Gagal menyimpan berkas PDF.')}`, {
      title: 'Unduh PDF Gagal',
      type: 'error',
    });
  }
}
document.addEventListener('DOMContentLoaded', async () => {
  $('persistent-notice-close')?.addEventListener('click', hidePopupModal);
  $('asura-modal-ok')?.addEventListener('click', hidePopupModal);
  $('asura-modal-backdrop')?.addEventListener('click', (e) => {
    if (e.target === $('asura-modal-backdrop')) hidePopupModal();
  });
  $('mascot-btn').addEventListener('click', () => void openPopup());
  $('btn-close').addEventListener('click', () => void closePopup());
  $('btn-minimize').addEventListener('click', () => void closePopup());
  window.asuraAPI.auth.onGoogleLoginComplete((user) => {
    $('google-login-status').hidden = true;
    $('login-error').hidden = true;
    applyAuthState(user);
  });
  window.asuraAPI.auth.onGoogleLoginError((message) => {
    $('google-login-status').hidden = true;
    showPersistentNotice(message);
  });
  if (window.asuraAPI.auth.onGoogleOtpRequired) {
    window.asuraAPI.auth.onGoogleOtpRequired((challenge) => {
      $('google-login-status').hidden = true;
      $('login-error').hidden = true;
      showRegister(true);
      const roleVal = challenge.role === 'STUDENT' ? 'STUDENT' : 'GENERAL';
      const roleRadio = document.querySelector(`input[name="role"][value="${roleVal}"]`);
      if (roleRadio) roleRadio.checked = true;
      const emailRadio = document.querySelector('input[name="channel"][value="email"]');
      if (emailRadio) emailRadio.checked = true;
      syncRegistrationFields();
      $('reg-name').value = challenge.name || '';
      $('reg-destination').value = challenge.email || '';
      registrationChallengeId = challenge.challenge_id || '';
      $('reg-otp-fields').hidden = false;
      $('reg-otp').required = true;
      $('btn-edit-registration').hidden = false;
      $('btn-register-submit').textContent = 'Verifikasi OTP & Masuk';
      $('register-form').action = '/api/accounts/register/otp/verify/';
      $('reg-otp-hint').textContent = `Kode OTP 6 digit telah dikirim ke ${challenge.email || 'email Google Anda'}. Berlaku ${Math.ceil((challenge.expires_in || 300) / 60)} menit.`;
      $('register-status').textContent = challenge.message || 'Masukkan kode OTP 6 digit untuk mengaktifkan akun Google Anda.';
      $('register-status').hidden = false;
      $('reg-otp').focus();
    });
  }
  const savedGoogleLoginError = await window.asuraAPI.auth.getGoogleLoginError();
  if (savedGoogleLoginError) {
    showPersistentNotice(savedGoogleLoginError);
  }
  try {
    const cfg = await window.asuraAPI.config.get();
    if (!cfg?.demoAccounts) $('btn-fill-demo').hidden = true;
  } catch {}
  async function enterAccount(userOrNull) {
    state.threadId = null;
    $('account-list').hidden = true;
    $('header-dropdown').hidden = true;
    applyAuthState(userOrNull);
    if (!userOrNull) {
      $('input-nim').value = '';
      $('input-pass').value = '';
      $('input-nim').focus();
    }
  }
  $('menu-switch').addEventListener('click', async (e) => {
    e.stopPropagation();
    const box = $('account-list');
    if (!box.hidden) { box.hidden = true; return; }
    box.innerHTML = '';
    let accounts = [];
    try { accounts = await window.asuraAPI.auth.listAccounts(); } catch {}
    accounts.forEach((a) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'account-choice';
      btn.disabled = a.active;
      btn.setAttribute('aria-current', a.active ? 'true' : 'false');
      btn.setAttribute(
        'aria-label',
        `${a.nama}, ${a.email || a.nip_nim || a.role}${a.active ? ', akun aktif' : ', ganti ke akun ini'}`
      );
      const avatar = document.createElement('span');
      avatar.className = 'account-avatar';
      avatar.setAttribute('aria-hidden', 'true');
      avatar.textContent = String(a.nama || '?').trim().charAt(0).toUpperCase() || '?';
      const copy = document.createElement('span');
      copy.className = 'account-copy';
      const name = document.createElement('span');
      name.className = 'account-name';
      name.textContent = a.nama || a.email || a.role;
      const identity = document.createElement('span');
      identity.className = 'account-email';
      identity.textContent = a.email || a.nip_nim || a.role;
      copy.append(name, identity);
      const role = document.createElement('span');
      role.className = 'account-role';
      role.textContent = a.role;
      btn.append(avatar, copy, role);
      if (a.active) {
        const active = document.createElement('span');
        active.className = 'account-current';
        active.textContent = 'Aktif';
        btn.appendChild(active);
      }
      btn.addEventListener('click', async () => {
        try {
          const u = await window.asuraAPI.auth.switchAccount(a.id);
          await enterAccount(u);
        } catch (err) {
          await enterAccount(null);
          showPersistentNotice(err.message);
        }
      });
      box.appendChild(btn);
    });
    const add = document.createElement('button');
    add.type = 'button';
    add.className = 'dropdown-item';
    add.textContent = '+ Tambah akun lain';
    add.addEventListener('click', async () => {
      await window.asuraAPI.auth.addAccount();
      await enterAccount(null);
    });
    box.appendChild(add);
    box.hidden = false;
  });
  if (window.asuraAPI?.window?.onAutoCollapsed) { window.asuraAPI.window.onAutoCollapsed(() => { $('header-dropdown').hidden = true; $('popup-panel').hidden = true; $('mascot-btn').hidden = false; }); }
  // Dropdown Menu (Gabungan Chat Baru + Riwayat Chat)
  $('btn-menu-dropdown').addEventListener('click', (e) => {
    e.stopPropagation();
    $('header-dropdown').hidden = !$('header-dropdown').hidden;
  });
  $('menu-new-chat').addEventListener('click', () => {
    $('header-dropdown').hidden = true;
    void initNewThread();
  });
  $('menu-history').addEventListener('click', async () => {
    $('header-dropdown').hidden = true;
    const drawer = $('history-drawer');
    drawer.hidden = !drawer.hidden;
    if (!drawer.hidden) {
      await loadHistoryList();
    }
  });
  $('btn-close-history').addEventListener('click', () => {
    $('history-drawer').hidden = true;
  });
  document.addEventListener('click', (e) => {
    const menuBtn = $('btn-menu-dropdown');
    if (!$('header-dropdown').hidden && !$('header-dropdown').contains(e.target) && !menuBtn.contains(e.target)) {
      $('header-dropdown').hidden = true;
    }
    const drawer = $('history-drawer');
    if (!drawer.hidden && !drawer.contains(e.target) && !$('header-dropdown').contains(e.target)) {
      drawer.hidden = true;
    }
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if ($('asura-modal-backdrop') && !$('asura-modal-backdrop').hidden) { hidePopupModal(); return; }
      const menuWasOpen = !$('header-dropdown').hidden;
      $('header-dropdown').hidden = true;
      $('history-drawer').hidden = true;
      if (menuWasOpen) $('btn-menu-dropdown').focus();
    }
  });
  $('btn-fill-demo').addEventListener('click', () => {
    $('input-nim').value = 'INF24001';
    $('input-pass').value = '12345678';
  });
  let registrationChallengeId = '';
  function selectedRegistrationRole() {
    return document.querySelector('input[name="role"]:checked')?.value || 'GENERAL';
  }
  function selectedRegistrationChannel() {
    return selectedRegistrationRole() === 'STUDENT'
      ? 'email'
      : document.querySelector('input[name="channel"]:checked')?.value || 'email';
  }
  function syncRegistrationFields() {
    const isStudent = selectedRegistrationRole() === 'STUDENT';
    const isPhone = selectedRegistrationChannel() === 'phone';
    $('reg-channel-fieldset').hidden = isStudent;
    $('reg-student-hint').hidden = !isStudent;
    $('reg-destination-label').textContent = isPhone ? 'Nomor HP (format internasional)' : 'Email';
    $('reg-destination').type = isPhone ? 'tel' : 'email';
    $('reg-destination').inputMode = isPhone ? 'tel' : 'email';
    $('reg-destination').autoComplete = isPhone ? 'tel' : 'email';
    $('reg-destination').placeholder = isStudent
      ? 'nama@student.uin-suka.ac.id'
      : isPhone ? '+6281234567890' : '';
  }
  function resetRegisterForm() {
    registrationChallengeId = '';
    $('reg-otp-fields').hidden = true;
    $('reg-otp').required = false;
    $('reg-otp').value = '';
    $('btn-edit-registration').hidden = true;
    $('btn-register-submit').textContent = 'Kirim kode verifikasi';
    $('register-form').action = '/api/accounts/register/otp/request/';
    $('register-error').hidden = true;
    $('register-status').hidden = true;
    syncRegistrationFields();
  }
  function showRegister(show) {
    $('view-login').hidden = show;
    $('view-register').hidden = !show;
    if (show) resetRegisterForm();
  }
  $('btn-show-register').addEventListener('click', () => showRegister(true));
  $('btn-back-login').addEventListener('click', () => showRegister(false));
  document.querySelectorAll('input[name="role"], input[name="channel"]').forEach((input) => {
    input.addEventListener('change', () => {
      resetRegisterForm();
    });
  });
  $('btn-edit-registration').addEventListener('click', () => resetRegisterForm());
  $('register-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    $('register-error').hidden = true;
    $('register-status').hidden = true;
    $('btn-register-submit').disabled = true;
    try {
      if (!registrationChallengeId) {
        const challenge = await window.asuraAPI.auth.requestRegistrationOtp({
          role: selectedRegistrationRole(),
          channel: selectedRegistrationChannel(),
          name: $('reg-name').value.trim(),
          destination: $('reg-destination').value.trim(),
        });
        registrationChallengeId = challenge.challenge_id;
        $('reg-otp-fields').hidden = false;
        $('reg-otp').required = true;
        $('btn-edit-registration').hidden = false;
        $('btn-register-submit').textContent = 'Verifikasi dan buat akun';
        $('register-form').action = '/api/accounts/register/otp/verify/';
        $('reg-otp-hint').textContent = `Masukkan kode 6 digit yang dikirim. Berlaku ${Math.ceil(challenge.expires_in / 60)} menit; kode hanya dapat dipakai satu kali.`;
        $('register-status').textContent = challenge.message;
        $('register-status').hidden = false;
        $('reg-otp').focus();
      } else {
        const user = await window.asuraAPI.auth.verifyRegistrationOtp({
          challenge_id: registrationChallengeId,
          code: $('reg-otp').value.trim(),
        });
        $('view-register').hidden = true;
        applyAuthState(user);
      }
    } catch (err) {
      $('register-error').textContent = err.message || 'Verifikasi pendaftaran gagal.';
      $('register-error').hidden = false;
    } finally {
      $('btn-register-submit').disabled = false;
    }
  });
  syncRegistrationFields();
  $('login-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    $('login-error').hidden = true;
    $('btn-login-submit').disabled = true;
    try {
      const user = await window.asuraAPI.auth.login({
        identifier: $('input-nim').value.trim(),
        password: $('input-pass').value,
      });
      applyAuthState(user);
    } catch (err) {
      showPopupModal(cleanIpcError(err, 'Email/username atau kata sandi salah.'), { title: 'Login Gagal', type: 'error' });
    } finally {
      $('btn-login-submit').disabled = false;
    }
  });
  $('btn-google-login').addEventListener('click', async () => {
    $('login-error').hidden = true;
    $('google-login-status').hidden = true;
    $('btn-google-login').disabled = true;
    try {
      await window.asuraAPI.auth.loginGoogle();
      $('google-login-status').textContent = 'Selesaikan login di browser; ASURA akan terbuka kembali setelah berhasil.';
      $('google-login-status').hidden = false;
    } catch (err) {
      showPopupModal(cleanIpcError(err, 'Login Google gagal.'), { title: 'Login Google Gagal', type: 'error' });
    } finally {
      $('btn-google-login').disabled = false;
    }
  });
  $('btn-logout').addEventListener('click', async () => {
    await window.asuraAPI.auth.logout();
    applyAuthState(null);
  });
  $('chat-form').addEventListener('submit', (e) => {
    e.preventDefault();
    void sendMessage($('chat-input').value);
  });
  // Dialog pilih berkas membuat jendela kehilangan fokus; tahan auto-kecil selama dialog terbuka.
  let attachLockTimer = null;
  const lockAutoClose = (locked) => {
    if (window.asuraAPI?.window?.setAutoCloseLock) void window.asuraAPI.window.setAutoCloseLock(locked);
  };
  const unlockAutoCloseSoon = () => {
    if (attachLockTimer) clearTimeout(attachLockTimer);
    attachLockTimer = setTimeout(() => {
      lockAutoClose(false);
      attachLockTimer = null;
    }, 600);
  };
  $('btn-attach').addEventListener('click', () => {
    lockAutoClose(true);
    if (attachLockTimer) clearTimeout(attachLockTimer);
    attachLockTimer = setTimeout(() => lockAutoClose(false), 5 * 60 * 1000);
    window.addEventListener('focus', unlockAutoCloseSoon, { once: true });
    $('attach-input').click();
  });
  $('attach-input').addEventListener('cancel', unlockAutoCloseSoon);
  $('attach-input').addEventListener('change', (e) => {
    addPendingFiles(e.target.files);
    e.target.value = '';
    unlockAutoCloseSoon();
  });
  $('chat-input').addEventListener('paste', (e) => {
    const files = Array.from(e.clipboardData?.files || []);
    if (files.length) {
      e.preventDefault();
      addPendingFiles(files);
    }
  });
  $('chat-input').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      void sendMessage($('chat-input').value);
    }
  });
  const savedUser = await window.asuraAPI.auth.getUser();
  applyAuthState(savedUser);
  let pollTick = 0;
  state.pollTimer = window.setInterval(() => {
    pollTick += 1;
    if (!state.user || !state.threadId || $('popup-panel').hidden || document.hidden) return;
    const isProcessing = Boolean(
      state.latestRequest && ['SUBMITTED', 'PENDING_APPROVAL', 'IN_REVIEW'].includes(state.latestRequest.status)
    );
    if (isProcessing || pollTick % 4 === 0) {
      void refreshThreadState(false);
    }
  }, 2500);
});

