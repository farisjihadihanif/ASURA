import api from "./api";
import type { AuthResponse, User } from "../types";

const ACCOUNTS_KEY = "asura_accounts";

export interface RegistrationOtpRequest {
  role: "GENERAL" | "STUDENT";
  channel: "email" | "phone";
  name: string;
  username?: string;
  destination: string;
}

export interface RegistrationOtpChallenge {
  challenge_id: string;
  message: string;
  expires_in: number;
}

export interface SiaCaptchaChallenge {
  status: string;
  sia_session_id: string;
  captcha_image_data_uri: string;
  expires_in: number;
  nim: string;
}

export interface SiaSyncResponse {
  status: string;
  message: string;
  synced_data: {
    nim: string;
    nama: string;
    prodi: string;
    fakultas: string;
    jenjang: string;
    semester_aktif: number;
    tahun_akademik: string;
    ipk_kumulatif: number;
    total_sks_lulus: number;
    sks_ambil: number;
    status_akademik: string;
    status_pembayaran_ukt: string;
    status_beasiswa_aktif: boolean;
    nama_beasiswa_aktif: string;
    status_krs_skripsi: boolean;
    jumlah_mk_krs_aktif: number;
  };
  user: User;
}

export interface SavedAccount {
  id: string;
  nama: string;
  role: string;
  access: string;
  refresh: string;
  user: User;
}

function readAccounts(): SavedAccount[] {
  try {
    const stored = JSON.parse(localStorage.getItem(ACCOUNTS_KEY) || "[]") as Array<Partial<SavedAccount>>;
    if (!Array.isArray(stored)) return [];
    const seen = new Set<string>();
    return stored.flatMap((account) => {
      const id = account.id || account.user?.id;
      const dedupeKey = String(account.user?.email || id || "");
      if (dedupeKey && seen.has(dedupeKey)) return [];
      if (dedupeKey) seen.add(dedupeKey);
      return id && account.user && account.access && account.refresh
        ? [{
            id,
            nama: account.nama || account.user.nama,
            role: account.role || String(account.user.role),
            access: account.access,
            refresh: account.refresh,
            user: account.user,
          }]
        : [];
    });
  } catch {
    return [];
  }
}

function writeAccounts(list: SavedAccount[]) {
  try {
    localStorage.setItem(ACCOUNTS_KEY, JSON.stringify(list));
  } catch {
    // abaikan jika penyimpanan lokal tidak tersedia
  }
}

function snapshotActive() {
  const access = localStorage.getItem("asura_access_token");
  const refresh = localStorage.getItem("asura_refresh_token");
  const raw = localStorage.getItem("asura_user_info");
  if (!access || !refresh || !raw) return;
  try {
    const user = JSON.parse(raw) as User;
    const list = readAccounts().filter(
      (a) => String(a.id) !== String(user.id) && !(user.email && a.user?.email === user.email),
    );
    list.unshift({ id: user.id, nama: user.nama, role: String(user.role), access, refresh, user });
    writeAccounts(list.slice(0, 5));
  } catch {
    // abaikan data rusak
  }
}

export const authService = {
  getGoogleLoginUrl(): string {
    return api.getUri({ url: "/api/accounts/google/login/" });
  },

  async completeGoogleLogin(): Promise<User> {
    const callback = new URLSearchParams(window.location.hash.slice(1));
    const access = callback.get("access");
    const refresh = callback.get("refresh");
    const error = new URLSearchParams(window.location.search).get("error");
    window.history.replaceState(null, "", window.location.pathname);

    if (error) {
      const messages: Record<string, string> = {
        oauth_cancelled: "Masuk dengan Google dibatalkan.",
        oauth_state_invalid:
          "Sesi login Google tidak cocok. Mulai lagi dari http://localhost:5173 dan jangan berganti ke 127.0.0.1.",
        oauth_code_missing:
          "Google tidak mengirim kode login. Silakan mulai ulang proses masuk.",
        oauth_token_exchange_failed:
          "Google menolak proses login. Pastikan Redirect URI backend terdaftar persis di Google OAuth Client dan coba lagi.",
        oauth_identity_invalid:
          "Identitas Google tidak dapat diverifikasi. Silakan coba lagi atau gunakan akun Google lain.",
        oauth_account_failed:
          "Akun Google tidak dapat diproses. Silakan coba lagi.",
        oauth_otp_delivery_failed:
          "Kode OTP tidak dapat dikirim ke email Google Anda. Periksa konfigurasi email server lalu coba lagi.",
      };
      throw new Error(messages[error] || "Masuk dengan Google gagal. Silakan coba lagi.");
    }
    if (!access || !refresh) {
      throw new Error("Respons masuk Google tidak lengkap. Silakan coba lagi.");
    }

    localStorage.setItem("asura_access_token", access);
    localStorage.setItem("asura_refresh_token", refresh);
    try {
      const user = await this.getMe();
      localStorage.setItem("asura_user_info", JSON.stringify(user));
      snapshotActive();
      return user;
    } catch (error) {
      localStorage.removeItem("asura_access_token");
      localStorage.removeItem("asura_refresh_token");
      localStorage.removeItem("asura_user_info");
      throw error;
    }
  },

  async requestRegistrationOtp(payload: RegistrationOtpRequest): Promise<RegistrationOtpChallenge> {
    const response = await api.post<RegistrationOtpChallenge>("/api/accounts/register/otp/request/", {
      ...payload,
    });
    return response.data;
  },

  async verifyRegistrationOtp(challengeId: string, code: string): Promise<AuthResponse> {
    const response = await api.post<AuthResponse>("/api/accounts/register/otp/verify/", {
      challenge_id: challengeId,
      code,
    });
    const data = response.data;
    if (data.access) {
      localStorage.setItem("asura_access_token", data.access);
      localStorage.setItem("asura_refresh_token", data.refresh);
      localStorage.setItem("asura_user_info", JSON.stringify(data.user));
      snapshotActive();
    }
    return data;
  },

  async login(identifier: string, password: string): Promise<AuthResponse> {
    const response = await api.post<AuthResponse>("/api/accounts/login/", { identifier, password });
    const data = response.data;
    if (data.access) {
      localStorage.setItem("asura_access_token", data.access);
      localStorage.setItem("asura_refresh_token", data.refresh);
      localStorage.setItem("asura_user_info", JSON.stringify(data.user));
      snapshotActive();
    }
    return data;
  },

  async logout(): Promise<void> {
    const refresh = localStorage.getItem("asura_refresh_token");
    try {
      if (refresh) {
        await api.post("/api/accounts/logout/", { refresh });
      }
    } catch {
      // Abaikan error network saat logout
    } finally {
      const raw = localStorage.getItem("asura_user_info");
      try {
        const me = raw ? (JSON.parse(raw) as User) : null;
        if (me) writeAccounts(readAccounts().filter((a) => a.id !== me.id));
      } catch {
        // abaikan
      }
      localStorage.removeItem("asura_access_token");
      localStorage.removeItem("asura_refresh_token");
      localStorage.removeItem("asura_user_info");
    }
  },

  async deleteCurrentAccount(confirmation: string): Promise<void> {
    const user = this.getCurrentUser();
    await api.delete("/api/accounts/me/delete/", { data: { confirmation } });
    if (user) writeAccounts(readAccounts().filter((account) => account.id !== user.id));
    localStorage.removeItem("asura_access_token");
    localStorage.removeItem("asura_refresh_token");
    localStorage.removeItem("asura_user_info");
  },

  async getMe(): Promise<User> {
    const response = await api.get<User>("/api/accounts/me/");
    localStorage.setItem("asura_user_info", JSON.stringify(response.data));
    return response.data;
  },

  async updateProfile(payload: { nama?: string; username?: string; email?: string; avatar_url?: string }): Promise<User> {
    const response = await api.patch<User>("/api/accounts/me/", payload);
    localStorage.setItem("asura_user_info", JSON.stringify(response.data));
    snapshotActive();
    return response.data;
  },

  async changePassword(payload: {
    current_password?: string;
    new_password: string;
    confirm_password: string;
  }): Promise<{ message: string; has_password: boolean }> {
    const response = await api.post<{ message: string; has_password: boolean }>(
      "/api/accounts/me/password/",
      payload,
    );
    return response.data;
  },

  async requestSiaCaptcha(): Promise<SiaCaptchaChallenge> {
    const response = await api.post<SiaCaptchaChallenge>("/api/accounts/me/sia/captcha/");
    return response.data;
  },

  async syncSiaAcademicData(payload: {
    sia_session_id: string;
    password: string;
    captcha: string;
  }): Promise<SiaSyncResponse> {
    const response = await api.post<SiaSyncResponse>("/api/accounts/me/sia/sync/", payload);
    if (response.data?.user) {
      localStorage.setItem("asura_user_info", JSON.stringify(response.data.user));
      snapshotActive();
    }
    return response.data;
  },

  getSavedAccounts(): SavedAccount[] {
    snapshotActive();
    return readAccounts();
  },

  /** Simpan akun aktif lalu kosongkan sesi aktif tanpa logout, agar bisa login akun lain. */
  addAccount(): void {
    snapshotActive();
    localStorage.removeItem("asura_access_token");
    localStorage.removeItem("asura_refresh_token");
    localStorage.removeItem("asura_user_info");
  },

  /** Pindah ke akun tersimpan tanpa password. Mengembalikan user, atau null jika sesi sudah kedaluwarsa. */
  async switchTo(userId: string): Promise<User | null> {
    snapshotActive();
    const target = readAccounts().find((a) => a.id === userId);
    if (!target) return null;
    localStorage.setItem("asura_access_token", target.access);
    localStorage.setItem("asura_refresh_token", target.refresh);
    localStorage.setItem("asura_user_info", JSON.stringify(target.user));
    try {
      return await this.getMe();
    } catch {
      try {
        const res = await api.post<{ access: string }>("/api/accounts/token/refresh/", { refresh: target.refresh });
        localStorage.setItem("asura_access_token", res.data.access);
        const me = await this.getMe();
        snapshotActive();
        return me;
      } catch {
        writeAccounts(readAccounts().filter((a) => a.id !== userId));
        localStorage.removeItem("asura_access_token");
        localStorage.removeItem("asura_refresh_token");
        localStorage.removeItem("asura_user_info");
        return null;
      }
    }
  },

  getToken(): string | null {
    return localStorage.getItem("asura_access_token");
  },

  getCurrentUser(): User | null {
    const raw = localStorage.getItem("asura_user_info");
    if (!raw) return null;
    try {
      return JSON.parse(raw) as User;
    } catch {
      return null;
    }
  },
};

export default authService;
