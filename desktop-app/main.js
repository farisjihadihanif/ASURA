const {
  app,
  BrowserWindow,
  ipcMain,
  nativeImage,
  screen,
  shell,
  Tray,
  Menu,
  Notification,
  dialog,
  safeStorage,
} = require("electron");
const crypto = require("node:crypto");
const path = require("node:path");
const fs = require("node:fs");
const http = require("node:http");
const {
  isTrustedGoogleAuthorizeUrl,
  parseDesktopGoogleCallback,
} = require("./oauth-link");
app.disableHardwareAcceleration();
let mainWindow;
let tray;
let localBridgeServer;
let isExpanded = false;
let suppressAutoCollapse = false;
let suppressUntil = 0;
function holdCollapse(ms = 5000) {
  suppressUntil = Date.now() + ms;
}
let blurCollapseTimer = null;
const API_BASE_URL = (
  process.env.ASURA_API_BASE_URL || "https://asura-backend-pzi0.onrender.com"
).replace(/\/+$/, "");
const APP_PROTOCOL = "asura";
const PUBLIC_AUTH_PATHS = new Set([
  "/api/accounts/login",
  "/api/accounts/register",
  "/api/accounts/register/lookup",
  "/api/accounts/register/otp/request",
  "/api/accounts/register/otp/verify",
  "/api/accounts/google/login",
  "/api/accounts/google/callback",
  "/api/accounts/google/desktop/start",
  "/api/accounts/google/desktop/exchange",
]);
let pendingDesktopOAuth = null;
let queuedDesktopOAuthUrl =
  process.argv.find((arg) => arg.startsWith(`${APP_PROTOCOL}://`)) || null;
let pendingGoogleLoginError = "";
const SESSION_FILE = path.join(app.getPath("userData"), "asura-session.json");
const PRINT_BRIDGE_PORT = 38911;
const SESSION_ENC_PREFIX = "ENC1:";
function readSession() {
  try {
    if (fs.existsSync(SESSION_FILE)) {
      const text = fs.readFileSync(SESSION_FILE, "utf8").replace(/^\uFEFF/, "");
      if (text.startsWith(SESSION_ENC_PREFIX)) {
        if (safeStorage.isEncryptionAvailable()) {
          return JSON.parse(
            safeStorage.decryptString(
              Buffer.from(text.slice(SESSION_ENC_PREFIX.length), "base64"),
            ),
          );
        }
      } else {
        // Sesi lama (teks biasa) tetap dibaca, lalu otomatis terenkripsi saat disimpan berikutnya.
        return JSON.parse(text);
      }
    }
  } catch {}
  return { access: null, refresh: null, user: null };
}
function writeSession(data) {
  try {
    fs.mkdirSync(path.dirname(SESSION_FILE), { recursive: true });
    const json = JSON.stringify(data);
    const payload = safeStorage.isEncryptionAvailable()
      ? SESSION_ENC_PREFIX + safeStorage.encryptString(json).toString("base64")
      : json;
    fs.writeFileSync(SESSION_FILE, payload, { encoding: "utf8", mode: 0o600 });
  } catch (err) {
    console.error("[ASURA] Gagal menyimpan sesi:", err);
  }
}
function withActiveAccount(session) {
  const accounts = (session.accounts || []).filter(
    (a) => a.user?.id !== session.user?.id,
  );
  if (session.user && session.access) {
    accounts.unshift({
      access: session.access,
      refresh: session.refresh,
      user: session.user,
    });
  }
  return { ...session, accounts: accounts.slice(0, 5) };
}
function clearSession() {
  try {
    if (fs.existsSync(SESSION_FILE)) fs.unlinkSync(SESSION_FILE);
  } catch {}
}
function extractApiError(payload, fallback) {
  if (!payload || typeof payload !== "object") return fallback;
  if (typeof payload.detail === "string") return payload.detail;
  if (typeof payload.message === "string") return payload.message;
  if (typeof payload.error === "string") return payload.error;
  return fallback;
}
async function callBackend({ method = "GET", endpoint, path: reqPath, body, attachments }) {
  const targetPath = endpoint || reqPath || "/";
  const url = targetPath.startsWith("http")
    ? targetPath
    : `${API_BASE_URL}${targetPath.startsWith("/") ? "" : "/"}${targetPath}`;
  const requestPath = targetPath.split("?", 1)[0].replace(/\/+$/, "") || "/";
  const isPublicAuthRequest = PUBLIC_AUTH_PATHS.has(requestPath);
  const session = readSession();
  if (!isPublicAuthRequest && !session.access) {
    // Tidak ada sesi aktif (akun dihapus/dinonaktifkan atau sudah keluar): jangan kirim permintaan tanpa kredensial.
    throw new Error("SESSION_INVALID: Akun tidak ditemukan atau sesi telah berakhir.");
  }
  const attachList = Array.isArray(attachments) ? attachments : [];
  if (attachList.length > 5) throw new Error("Maksimal 5 lampiran per pesan.");
  let formData = null;
  if (attachList.length > 0) {
    formData = new FormData();
    if (body && typeof body === "object") {
      for (const [k, v] of Object.entries(body)) formData.append(k, String(v ?? ""));
    }
    for (const f of attachList) {
      const buf = Buffer.from(String(f.dataBase64 || ""), "base64");
      if (buf.length > 10 * 1024 * 1024) throw new Error("Ukuran lampiran maksimal 10 MB per berkas.");
      formData.append(
        "attachments",
        new Blob([buf], { type: String(f.type || "application/octet-stream") }),
        String(f.name || "lampiran"),
      );
    }
  }
  const headers = formData ? {} : { "Content-Type": "application/json" };
  if (session.access && !isPublicAuthRequest) {
    headers["Authorization"] = `Bearer ${session.access}`;
  }
  const doFetch = async (hdrs) => {
    const opts = { method: method.toUpperCase(), headers: hdrs };
    if (formData) {
      opts.body = formData;
    } else if (body !== undefined && opts.method !== "GET" && opts.method !== "HEAD") {
      opts.body = typeof body === "string" ? body : JSON.stringify(body);
    }
    return fetch(url, opts);
  };
  let res;
  for (let attempt = 0; attempt < 5; attempt++) {
    try {
      res = await doFetch(headers);
      break;
    } catch (netErr) {
      if (attempt === 4) throw netErr;
      await new Promise((r) => setTimeout(r, 1000));
    }
  }
  if (res.status === 401 && session.refresh && !isPublicAuthRequest) {
    try {
      const refRes = await fetch(
        `${API_BASE_URL}/api/accounts/token/refresh/`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ refresh: session.refresh }),
        },
      );
      if (refRes.ok) {
        const refData = await refRes.json();
        if (refData.access) {
          session.access = refData.access;
          writeSession(session);
          headers["Authorization"] = `Bearer ${refData.access}`;
          res = await doFetch(headers);
        }
      }
    } catch {}
  }
  const text = await res.text();
  let parsed = null;
  try {
    parsed = text ? JSON.parse(text) : {};
  } catch {
    parsed = { detail: text };
  }
  if (
    !res.ok &&
    (res.status === 401 || res.status === 403) &&
    !isPublicAuthRequest &&
    session.access
  ) {
    // Pastikan penyebabnya sesi/akun (mis. akun dihapus admin), bukan sekadar izin aksi tertentu.
    const alive = await isSessionAlive();
    if (!alive) {
      clearActiveSession();
      throw new Error("SESSION_INVALID: Akun tidak ditemukan atau sesi telah berakhir.");
    }
  }
  if (!res.ok) {
    throw new Error(extractApiError(parsed, `HTTP ${res.status}`));
  }
  return parsed;
}
async function isSessionAlive() {
  try {
    const current = readSession();
    if (!current.access) return false;
    const probe = await fetch(`${API_BASE_URL}/api/accounts/me/`, {
      headers: { Authorization: `Bearer ${current.access}` },
    });
    if (probe.ok) return true;
    if (probe.status === 401 && current.refresh) {
      const refRes = await fetch(`${API_BASE_URL}/api/accounts/token/refresh/`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh: current.refresh }),
      });
      if (refRes.ok) return true;
    }
    return !(probe.status === 401 || probe.status === 403 || probe.status === 404);
  } catch {
    // Gagal jaringan: jangan mengeluarkan pengguna.
    return true;
  }
}
function clearActiveSession() {
  const s = readSession();
  const rest = (s.accounts || []).filter((a) => a.user?.id !== s.user?.id);
  writeSession({ access: null, refresh: null, user: null, accounts: rest });
}
function showGoogleLoginError(message) {
  pendingGoogleLoginError = message;
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.show();
    resizeWidget(true);
    mainWindow.focus();
    mainWindow.webContents.send("auth:google-error", message);
  }
}
async function beginDesktopGoogleLogin() {
  if (pendingDesktopOAuth && Date.now() <= pendingDesktopOAuth.expiresAt) {
    throw new Error("Proses masuk Google sedang berlangsung.");
  }
  pendingDesktopOAuth = null;
  const verifier = crypto.randomBytes(32).toString("base64url");
  const codeChallenge = crypto
    .createHash("sha256")
    .update(verifier)
    .digest("base64url");
  const result = await callBackend({
    method: "POST",
    endpoint: "/api/accounts/google/desktop/start/",
    body: { code_challenge: codeChallenge },
  });
  const authorizationUrl = new URL(result.authorization_url);
  if (
    !isTrustedGoogleAuthorizeUrl(authorizationUrl.toString()) ||
    typeof result.state !== "string" ||
    !/^[A-Za-z0-9_-]{43}$/.test(result.state)
  ) {
    throw new Error("Respons konfigurasi login Google tidak valid.");
  }
  pendingDesktopOAuth = {
    state: result.state,
    verifier,
    expiresAt: Date.now() + 10 * 60 * 1000,
  };
  pendingGoogleLoginError = "";
  holdCollapse(10 * 60 * 1000);
  try {
    await shell.openExternal(authorizationUrl.toString());
  } catch {
    pendingDesktopOAuth = null;
    throw new Error("Browser untuk login Google tidak dapat dibuka.");
  }
  return true;
}
function desktopGoogleErrorMessage(code) {
  const messages = {
    oauth_cancelled: "Masuk dengan Google dibatalkan.",
    oauth_state_invalid:
      "Sesi login Google tidak cocok atau sudah kedaluwarsa. Mulai login lagi dari aplikasi ASURA.",
    oauth_code_missing: "Google tidak mengirim kode login. Silakan coba lagi.",
    oauth_token_exchange_failed:
      "Google menolak proses login. Periksa konfigurasi Redirect URI desktop di Google OAuth Client.",
    oauth_identity_invalid:
      "Identitas Google tidak dapat diverifikasi. Silakan coba lagi.",
    oauth_account_failed:
      "Akun Google tidak dapat diproses. Silakan coba lagi.",
    oauth_unavailable: "Layanan login Google sementara tidak tersedia.",
  };
  return messages[code] || "Masuk dengan Google gagal. Silakan coba lagi.";
}
async function completeDesktopGoogleLogin(callbackUrl) {
  const pending = pendingDesktopOAuth;
  if (!pending) return;
  if (Date.now() > pending.expiresAt) {
    pendingDesktopOAuth = null;
    showGoogleLoginError(desktopGoogleErrorMessage("oauth_state_invalid"));
    return;
  }
  const callback = parseDesktopGoogleCallback(callbackUrl, pending.state);
  if (!callback) return;
  pendingDesktopOAuth = null;
  if (callback.error) {
    showGoogleLoginError(desktopGoogleErrorMessage(callback.error));
    return;
  }

  try {
    const result = await callBackend({
      method: "POST",
      endpoint: "/api/accounts/google/desktop/exchange/",
      body: { ticket: callback.ticket, code_verifier: pending.verifier },
    });
    if (
      result &&
      result.otp_required &&
      typeof result.challenge_id === "string"
    ) {
      pendingGoogleLoginError = "";
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.show();
        resizeWidget(true);
        mainWindow.focus();
        mainWindow.webContents.send("auth:google-otp-required", result);
      }
      return;
    }
    if (
      typeof result.access !== "string" ||
      typeof result.refresh !== "string" ||
      !result.user ||
      typeof result.user.id !== "string"
    ) {
      throw new Error("Respons login Google tidak valid.");
    }
    const previous = readSession();
    writeSession(
      withActiveAccount({
        access: result.access,
        refresh: result.refresh,
        user: result.user,
        accounts: previous.accounts || [],
      }),
    );
    pendingGoogleLoginError = "";
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.show();
      resizeWidget(true);
      mainWindow.focus();
      mainWindow.webContents.send("auth:google-complete", result.user);
    }
  } catch {
    showGoogleLoginError(desktopGoogleErrorMessage("oauth_account_failed"));
  }
}
function receiveDesktopGoogleCallback(url) {
  if (!String(url || "").startsWith(`${APP_PROTOCOL}://`)) return;
  suppressUntil = 0;
  if (!app.isReady() || !mainWindow) {
    queuedDesktopOAuthUrl = url;
    return;
  }
  void completeDesktopGoogleLogin(url);
}
const isAllowedExternalUrl = (value) => {
  try {
    return new URL(value).protocol === "https:";
  } catch {
    return false;
  }
};
function widgetBounds(expanded) {
  const display = screen.getPrimaryDisplay();
  const { x, y, width, height } = display.workArea;
  const windowWidth = expanded ? Math.min(440, width - 32) : 170;
  const windowHeight = expanded ? Math.min(720, height - 32) : 185;
  return {
    width: windowWidth,
    height: windowHeight,
    x: x + width - windowWidth - 20,
    y: y + height - windowHeight - 20,
  };
}
function resizeWidget(expanded) {
  isExpanded = Boolean(expanded);
  if (!mainWindow || mainWindow.isDestroyed()) return;
  mainWindow.setBounds(widgetBounds(isExpanded), false);
  mainWindow.setIgnoreMouseEvents(false);
  mainWindow.show();
  if (isExpanded) {
    mainWindow.focus();
  }
}
function collapseToMascot() {
  if (!isExpanded) return;
  resizeWidget(false);
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("widget:auto-collapsed");
  }
}
function assertTrustedSender(event) {
  const senderUrl = event.senderFrame?.url || "";
  if (!senderUrl.startsWith("file://"))
    throw new Error("Sumber IPC tidak dipercaya.");
}
async function createWindow() {
  mainWindow = new BrowserWindow({
    ...widgetBounds(false),
    transparent: true,
    backgroundColor: "#00000000",
    frame: false,
    resizable: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    show: false,
    hasShadow: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
    },
  });
  mainWindow.setAlwaysOnTop(true, "floating");
  mainWindow.setIgnoreMouseEvents(false);
  mainWindow.loadFile(path.join(__dirname, "index.html"));
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (isAllowedExternalUrl(url)) {
      holdCollapse();
      shell.openExternal(url);
    }
    return { action: "deny" };
  });
  mainWindow.webContents.on("will-navigate", (event) => event.preventDefault());
  // Ketika user klik di luar area chat pop-up, otomatis minimize kembali ke ikon maskot
  mainWindow.on("blur", () => {
    if (blurCollapseTimer) clearTimeout(blurCollapseTimer);
    blurCollapseTimer = setTimeout(() => {
      if (
        isExpanded &&
        !suppressAutoCollapse &&
        Date.now() >= suppressUntil &&
        mainWindow &&
        !mainWindow.isFocused()
      ) {
        collapseToMascot();
      }
    }, 150);
  });
  mainWindow.on("focus", () => {
    if (blurCollapseTimer) {
      clearTimeout(blurCollapseTimer);
      blurCollapseTimer = null;
    }
  });
  mainWindow.once("ready-to-show", () => {
    mainWindow.show();
  });
}
async function resolveTargetPrinter(preferredDeviceName = "") {
  if (!mainWindow || mainWindow.isDestroyed()) {
    return { name: "", isVirtual: false, hasAnyPrinter: false };
  }
  const printers = await mainWindow.webContents.getPrintersAsync();
  if (!Array.isArray(printers) || printers.length === 0) {
    return { name: "", isVirtual: false, hasAnyPrinter: false };
  }
  const isVirtualName = (n) =>
    /pdf|xps|onenote|fax|webex|document writer|print to|snagit|cutepdf|bullzip|anydesk/i.test(n || "");
  // Windows: bit 0x80 = offline, 0x1000 = tidak tersedia. Printer seperti itu dianggap tidak tersambung.
  const isOffline = (p) => (Number(p.status) & (0x80 | 0x1000)) !== 0;
  const physicalPrinters = printers.filter(
    (printer) => !isVirtualName(printer.name) && !isOffline(printer),
  );
  if (preferredDeviceName) {
    const exact = printers.find(
      (p) =>
        p.name === preferredDeviceName &&
        !isVirtualName(p.name) &&
        !isOffline(p),
    );
    if (exact)
      return {
        name: exact.name,
        isVirtual: isVirtualName(exact.name),
        hasAnyPrinter: true,
      };
  }
  const physicalDefault = physicalPrinters.find((p) => p.isDefault);
  if (physicalDefault)
    return {
      name: physicalDefault.name,
      isVirtual: false,
      hasAnyPrinter: true,
    };
  if (physicalPrinters.length > 0)
    return {
      name: physicalPrinters[0].name,
      isVirtual: false,
      hasAnyPrinter: true,
    };
  // Hanya printer virtual (Microsoft Print to PDF, XPS, OneNote, dll) = tidak ada printer fisik terdeteksi.
  // Pengguna diarahkan memakai tombol Unduh PDF, bukan dialog cetak ke printer virtual.
  return { name: "", isVirtual: true, hasAnyPrinter: false };
}
async function createTempHtmlFile(htmlContent, prefix = "asura-print") {
  const tmpFile = path.join(
    app.getPath("temp"),
    `${prefix}-${Date.now()}-${crypto.randomBytes(4).toString("hex")}.html`,
  );
  await fs.promises.writeFile(tmpFile, String(htmlContent || ""), {
    encoding: "utf8",
    mode: 0o600,
  });
  return tmpFile;
}
async function printPdfDirectToPrinter(requestId, deviceName = "") {
  const res = await callBackend({
    method: "GET",
    endpoint: `/api/surat/requests/${requestId}/preview-pdf/?encoding=base64`,
  });
  if (!res || !res.print_html) {
    throw new Error("Dokumen surat belum tersedia untuk dicetak.");
  }
  const targetPrinter = await resolveTargetPrinter(deviceName);
  if (!targetPrinter.hasAnyPrinter) {
    throw new Error("NO_PRINTER_AVAILABLE");
  }
  const tmpHtmlPath = await createTempHtmlFile(
    res.print_html,
    `asura-print-${requestId}`,
  );
  const printWin = new BrowserWindow({
    width: 794,
    height: 1123,
    show: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      javascript: false,
      paintWhenInitiallyHidden: true,
    },
  });
  const collapseWasSuppressed = suppressAutoCollapse;
  suppressAutoCollapse = true;
  holdCollapse(120000);
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.setAlwaysOnTop(false);
  }
  try {
    await printWin.loadFile(tmpHtmlPath);
    await new Promise((resolve) => setTimeout(resolve, 450));
    const printResult = await new Promise((resolve, reject) => {
      const printOpts = {
        silent: false,
        printBackground: true,
        pageSize: "A4",
        ...(targetPrinter.name ? { deviceName: targetPrinter.name } : {}),
      };
      printWin.webContents.print(printOpts, (success, failureReason) => {
        if (success)
          resolve({
            printed: true,
            deviceName: targetPrinter.name || "Printer pilihan Anda",
          });
        else if (failureReason === "cancelled" || failureReason === "canceled")
          resolve({ cancelled: true });
        else
          reject(
            new Error(
              failureReason ? `PRINT_FAILED:${failureReason}` : "PRINT_FAILED",
            ),
          );
      });
    });
    return printResult;
  } finally {
    suppressAutoCollapse = collapseWasSuppressed;
    holdCollapse(1500);
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.setAlwaysOnTop(true, "floating");
      mainWindow.show();
      mainWindow.focus();
    }
    if (!printWin.isDestroyed()) {
      printWin.close();
    }
    fs.promises.unlink(tmpHtmlPath).catch(() => {});
  }
}
async function savePdfCopy(requestId) {
  const res = await callBackend({
    method: "GET",
    endpoint: `/api/surat/requests/${requestId}/preview-pdf/?encoding=base64`,
  });
  let pdfBuffer = null;
  if (typeof res?.pdf_base64 === "string" && res.pdf_base64.trim()) {
    pdfBuffer = Buffer.from(res.pdf_base64, "base64");
  } else if (typeof res?.print_html === "string" && res.print_html.trim()) {
    const tmpHtmlPath = await createTempHtmlFile(
      res.print_html,
      `asura-save-${requestId}`,
    );
    const pdfWin = new BrowserWindow({
      width: 794,
      height: 1123,
      show: false,
      webPreferences: {
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
        javascript: false,
        paintWhenInitiallyHidden: true,
      },
    });
    try {
      await pdfWin.loadFile(tmpHtmlPath);
      await new Promise((resolve) => setTimeout(resolve, 350));
      pdfBuffer = await pdfWin.webContents.printToPDF({
        printBackground: true,
        pageSize: "A4",
      });
    } finally {
      if (!pdfWin.isDestroyed()) pdfWin.close();
      fs.promises.unlink(tmpHtmlPath).catch(() => {});
    }
  }
  if (!pdfBuffer || pdfBuffer.length === 0) {
    throw new Error("Dokumen surat belum tersedia untuk diunduh.");
  }
  const rawName = path
    .basename(String(res?.filename || `surat_${requestId}.pdf`))
    .replace(/[<>:"/\|?*]+/g, "_");
  const defaultFileName = rawName.toLowerCase().endsWith(".pdf")
    ? rawName
    : `${rawName}.pdf`;
  const defaultSavePath = path.join(app.getPath("downloads"), defaultFileName);

  const collapseWasSuppressed = suppressAutoCollapse;
  suppressAutoCollapse = true;
  holdCollapse(120000);
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.setAlwaysOnTop(false);
  }
  let result;
  try {
    result = await dialog.showSaveDialog(mainWindow || undefined, {
      title: "Simpan Salinan PDF Surat",
      defaultPath: defaultSavePath,
      filters: [{ name: "Dokumen PDF", extensions: ["pdf"] }],
    });
  } finally {
    suppressAutoCollapse = collapseWasSuppressed;
    holdCollapse(1500);
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.setAlwaysOnTop(true, "floating");
      mainWindow.show();
      mainWindow.focus();
    }
  }
  if (result.canceled || !result.filePath) return { cancelled: true };
  const outputPath = result.filePath.toLowerCase().endsWith(".pdf")
    ? result.filePath
    : `${result.filePath}.pdf`;
  await fs.promises.writeFile(outputPath, pdfBuffer);
  return { saved: true, filePath: outputPath };
}
const ALLOWED_BRIDGE_ORIGINS = new Set([
  "http://localhost:5173",
  "http://127.0.0.1:5173",
  "http://localhost:4173",
  "http://127.0.0.1:4173",
  "https://asura-autosurat.vercel.app",
]);
function startLocalPrintBridge() {
  localBridgeServer = http.createServer((req, res) => {
    const origin = String(req.headers.origin || "");
    const isAllowedOrigin = !origin || ALLOWED_BRIDGE_ORIGINS.has(origin);
    if (origin && isAllowedOrigin) {
      res.setHeader("Access-Control-Allow-Origin", origin);
      res.setHeader("Vary", "Origin");
    }
    res.setHeader("Access-Control-Allow-Methods", "POST, GET, OPTIONS");
    res.setHeader("Access-Control-Allow-Headers", "Content-Type");
    if (!isAllowedOrigin) {
      res.writeHead(403, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "Origin tidak diizinkan." }));
      return;
    }
    if (req.method === "OPTIONS") {
      res.writeHead(204);
      res.end();
      return;
    }
    if (req.method === "GET" && req.url === "/health") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ ok: true, agent: "ASURA Print Bridge" }));
      return;
    }
    if (req.method === "POST" && req.url === "/print") {
      let bodyStr = "";
      let tooLarge = false;
      req.on("data", (chunk) => {
        bodyStr += chunk;
        if (bodyStr.length > 16384) {
          tooLarge = true;
          req.destroy();
        }
      });
      req.on("end", async () => {
        if (tooLarge) return;
        try {
          const payload = bodyStr ? JSON.parse(bodyStr) : {};
          const requestId = Number(payload.requestId);
          if (!requestId) {
            res.writeHead(400, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ error: "requestId wajib diisi." }));
            return;
          }
          const result = await printPdfDirectToPrinter(
            requestId,
            payload.deviceName || "",
          );
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify(result));
        } catch (err) {
          res.writeHead(500, { "Content-Type": "application/json" });
          res.end(
            JSON.stringify({ error: err.message || "Gagal mencetak dokumen." }),
          );
        }
      });
      return;
    }
    res.writeHead(404);
    res.end();
  });
  localBridgeServer.on("error", (err) => {
    console.warn("[ASURA] Local print bridge port warning:", err.message);
  });
  localBridgeServer.listen(PRINT_BRIDGE_PORT, "127.0.0.1");
}
function registerIpc() {
  ipcMain.handle("window:set-mode", (event, expanded) => {
    assertTrustedSender(event);
    resizeWidget(Boolean(expanded));
  });
  ipcMain.handle("window:close-popup", (event) => {
    assertTrustedSender(event);
    resizeWidget(false);
  });
  ipcMain.handle("window:set-auto-close-lock", (event, locked) => {
    assertTrustedSender(event);
    suppressAutoCollapse = Boolean(locked);
  });
  ipcMain.handle("config:get", (event) => {
    assertTrustedSender(event);
    return { apiBaseUrl: API_BASE_URL, demoAccounts: !app.isPackaged };
  });
  ipcMain.handle("config:set", (event) => {
    assertTrustedSender(event);
    return { apiBaseUrl: API_BASE_URL, demoAccounts: !app.isPackaged };
  });
  ipcMain.handle("session:get-user", async (event) => {
    assertTrustedSender(event);
    const session = readSession();
    if (!session.access || !session.user) return null;
    try {
      const currentUser = await callBackend({
        method: "GET",
        endpoint: "/api/accounts/me/",
      });
      writeSession(
        withActiveAccount({
          ...readSession(),
          user: { ...session.user, ...currentUser },
        }),
      );
      return readSession().user;
    } catch {
      return session.user;
    }
  });
  ipcMain.handle("auth:google-get-error", (event) => {
    assertTrustedSender(event);
    const message = pendingGoogleLoginError;
    pendingGoogleLoginError = "";
    return message;
  });
  ipcMain.handle("auth:google-login", async (event) => {
    assertTrustedSender(event);
    return beginDesktopGoogleLogin();
  });
  ipcMain.handle("auth:login", async (event, credentials) => {
    assertTrustedSender(event);
    const result = await callBackend({
      method: "POST",
      endpoint: "/api/accounts/login/",
      body: credentials,
    });
    const prev = readSession();
    writeSession(
      withActiveAccount({
        access: result.access,
        refresh: result.refresh,
        user: result.user,
        accounts: prev.accounts || [],
      }),
    );
    return result.user;
  });
  ipcMain.handle("auth:logout", async (event) => {
    assertTrustedSender(event);
    const s = readSession();
    try {
      if (s.refresh) {
        await callBackend({
          method: "POST",
          endpoint: "/api/accounts/logout/",
          body: { refresh: s.refresh },
        });
      }
    } catch {
    } finally {
      const rest = (s.accounts || []).filter((a) => a.user?.id !== s.user?.id);
      if (rest.length)
        writeSession({
          access: null,
          refresh: null,
          user: null,
          accounts: rest,
        });
      else clearSession();
    }
  });
  ipcMain.handle("auth:register-otp-request", async (event, payload) => {
    assertTrustedSender(event);
    return callBackend({
      method: "POST",
      endpoint: "/api/accounts/register/otp/request/",
      body: payload,
    });
  });
  ipcMain.handle("auth:register-otp-verify", async (event, payload) => {
    assertTrustedSender(event);
    const result = await callBackend({
      method: "POST",
      endpoint: "/api/accounts/register/otp/verify/",
      body: payload,
    });
    const prev = readSession();
    writeSession(
      withActiveAccount({
        access: result.access,
        refresh: result.refresh,
        user: result.user,
        accounts: prev.accounts || [],
      }),
    );
    return result.user;
  });
  ipcMain.handle("auth:list-accounts", (event) => {
    assertTrustedSender(event);
    const s = withActiveAccount(readSession());
    return s.accounts.map((a) => ({
      id: a.user.id,
      nip_nim: a.user.nip_nim,
      nama: a.user.nama,
      email: a.user.email || "",
      role: a.user.role,
      active: a.user.id === readSession().user?.id,
    }));
  });
  ipcMain.handle("auth:add-account", (event) => {
    assertTrustedSender(event);
    const s = withActiveAccount(readSession());
    writeSession({
      access: null,
      refresh: null,
      user: null,
      accounts: s.accounts,
    });
    return true;
  });
  ipcMain.handle("auth:switch-account", async (event, userId) => {
    assertTrustedSender(event);
    const s = withActiveAccount(readSession());
    const target = s.accounts.find((a) => a.user.id === userId);
    if (!target) throw new Error("Akun tidak ditemukan.");
    writeSession({
      access: target.access,
      refresh: target.refresh,
      user: target.user,
      accounts: s.accounts,
    });
    try {
      const me = await callBackend({
        method: "GET",
        endpoint: "/api/accounts/me/",
      });
      const cur = readSession();
      writeSession(
        withActiveAccount({
          ...cur,
          user: me?.id ? { ...cur.user, ...me } : cur.user,
        }),
      );
      return readSession().user;
    } catch {
      const rest = s.accounts.filter((a) => a.user.id !== userId);
      writeSession({ access: null, refresh: null, user: null, accounts: rest });
      throw new Error("Sesi akun sudah kedaluwarsa, silakan masuk lagi.");
    }
  });
  ipcMain.handle("api:call", async (event, request) => {
    assertTrustedSender(event);
    return callBackend(request);
  });
  ipcMain.handle("email:open-compose", async (event, options) => {
    assertTrustedSender(event);
    const subject = encodeURIComponent(options.subject || "Surat ASURA");
    const body = encodeURIComponent(options.body || "");
    holdCollapse(15000);
    await shell.openExternal(
      `mailto:${encodeURIComponent(options.to || "")}?subject=${subject}&body=${body}`,
    );
    return { mode: "mailto" };
  });
  ipcMain.handle("printer:list", async (event) => {
    assertTrustedSender(event);
    if (!mainWindow) return [];
    return mainWindow.webContents.getPrintersAsync();
  });
  ipcMain.handle(
    "printer:print-request",
    async (event, { requestId, deviceName }) => {
      assertTrustedSender(event);
      return printPdfDirectToPrinter(requestId, deviceName);
    },
  );
  ipcMain.handle(
    "printer:print-pdf",
    async (event, { filePath, requestId, deviceName }) => {
      assertTrustedSender(event);
      if (requestId) return printPdfDirectToPrinter(requestId, deviceName);
      if (!filePath) throw new Error("Berkas PDF tidak ditemukan.");
      // Hanya PDF di folder Unduhan/Temp/data aplikasi yang boleh dibuka (cegah pembukaan berkas/program sembarang).
      const resolvedPdf = path.resolve(String(filePath));
      const allowedRoots = [
        app.getPath("downloads"),
        app.getPath("temp"),
        app.getPath("userData"),
      ].map((p) => path.resolve(p));
      const isAllowedPdf =
        resolvedPdf.toLowerCase().endsWith(".pdf") &&
        allowedRoots.some(
          (root) =>
            resolvedPdf.toLowerCase() === root.toLowerCase() ||
            resolvedPdf.toLowerCase().startsWith(root.toLowerCase() + path.sep),
        );
      if (!isAllowedPdf) throw new Error("Berkas tidak diizinkan untuk dibuka.");
      await shell.openPath(resolvedPdf);
      return { mode: "open-pdf" };
    },
  );
  ipcMain.handle("printer:save-pdf", async (event, { requestId }) => {
    assertTrustedSender(event);
    if (!requestId) throw new Error("ID surat tidak valid.");
    return savePdfCopy(requestId);
  });
  ipcMain.handle("notifications:show", (event, payload, bodyArg) => {
    assertTrustedSender(event);
    const title = typeof payload === "object" ? payload.title : payload;
    const body = typeof payload === "object" ? payload.body : bodyArg;
    if (Notification.isSupported())
      new Notification({
        title: String(title || "ASURA"),
        body: String(body || ""),
      }).show();
  });
  ipcMain.handle("app:quit", (event) => {
    assertTrustedSender(event);
    app.quit();
  });
}
function createTray() {
  const iconPath = path.join(__dirname, "assets", "asura-mascot.png");
  const trayIcon = fs.existsSync(iconPath)
    ? nativeImage.createFromPath(iconPath).resize({ width: 16, height: 16 })
    : nativeImage.createEmpty();
  tray = new Tray(trayIcon);
  tray.setToolTip("ASURA");
  tray.setContextMenu(
    Menu.buildFromTemplate([
      {
        label: "Tampilkan ASURA",
        click: () => {
          mainWindow.show();
          resizeWidget(true);
        },
      },
      { label: "Sembunyikan", click: () => mainWindow.hide() },
      { type: "separator" },
      { label: "Keluar", click: () => app.quit() },
    ]),
  );
}
app.on("window-all-closed", (event) => event.preventDefault());
process.on("uncaughtException", (error) =>
  console.error("[ASURA] uncaughtException", error),
);
process.on("unhandledRejection", (error) =>
  console.error("[ASURA] unhandledRejection", error),
);
app.on("open-url", (event, url) => {
  event.preventDefault();
  receiveDesktopGoogleCallback(url);
});
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) app.quit();
else {
  app.on("second-instance", (_event, commandLine) => {
    const callbackUrl = commandLine.find((arg) =>
      arg.startsWith(`${APP_PROTOCOL}://`),
    );
    if (callbackUrl) receiveDesktopGoogleCallback(callbackUrl);
    if (mainWindow) {
      mainWindow.show();
      mainWindow.focus();
    }
  });
  app.whenReady().then(async () => {
    if (process.defaultApp && process.argv.length >= 2) {
      app.setAsDefaultProtocolClient(APP_PROTOCOL, process.execPath, [
        path.resolve(process.argv[1]),
      ]);
    } else {
      app.setAsDefaultProtocolClient(APP_PROTOCOL);
    }
    registerIpc();
    startLocalPrintBridge();
    createTray();
    await createWindow();
    if (queuedDesktopOAuthUrl) {
      const callbackUrl = queuedDesktopOAuthUrl;
      queuedDesktopOAuthUrl = null;
      receiveDesktopGoogleCallback(callbackUrl);
    }
  });
}
