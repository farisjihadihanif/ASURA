const ACCOUNTS_KEY = "asura_accounts";
export const SESSION_GONE_MESSAGE = "Akun Anda tidak ditemukan atau sesi telah berakhir. Silakan masuk kembali.";

/** Bersihkan sesi aktif + hapus akun itu dari daftar akun tersimpan, lalu siapkan pemberitahuan untuk halaman login. */
export function handleAccountGone(): void {
  try {
    const hadSession = Boolean(
      localStorage.getItem("asura_access_token") || localStorage.getItem("asura_refresh_token"),
    );
    let activeId = "";
    try {
      const raw = localStorage.getItem("asura_user_info");
      if (raw) activeId = String((JSON.parse(raw) as { id?: unknown }).id ?? "");
    } catch {
      // abaikan
    }
    if (activeId) {
      try {
        const list = JSON.parse(localStorage.getItem(ACCOUNTS_KEY) || "[]") as Array<{ id?: unknown; user?: { id?: unknown } }>;
        const kept = (Array.isArray(list) ? list : []).filter(
          (a) => String(a.id ?? a.user?.id ?? "") !== activeId,
        );
        localStorage.setItem(ACCOUNTS_KEY, JSON.stringify(kept));
      } catch {
        // abaikan
      }
    }
    localStorage.removeItem("asura_access_token");
    localStorage.removeItem("asura_refresh_token");
    localStorage.removeItem("asura_user_info");
    if (hadSession) sessionStorage.setItem("asura_session_notice", SESSION_GONE_MESSAGE);
  } catch {
    // abaikan
  }
}
