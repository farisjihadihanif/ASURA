import axios from "axios";
import type { AxiosError, InternalAxiosRequestConfig } from "axios";
import { extractApiErrorMessage } from "./apiErrorMessages.mjs";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "";

export const api = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    "Content-Type": "application/json",
  },
});

api.interceptors.request.use(
  (config: InternalAxiosRequestConfig) => {
    const token = localStorage.getItem("asura_access_token");
    if (token && config.headers) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => Promise.reject(error),
);

let refreshInFlight: Promise<string | null> | null = null;

// Perbarui access token diam-diam memakai refresh token agar pengguna tidak terlempar ke halaman login.
function refreshAccessToken(): Promise<string | null> {
  if (!refreshInFlight) {
    const refresh = localStorage.getItem("asura_refresh_token");
    refreshInFlight = (async () => {
      if (!refresh) return null;
      try {
        const res = await axios.post(`${API_BASE_URL}/api/accounts/token/refresh/`, { refresh });
        const access = res.data?.access as string | undefined;
        if (access) {
          localStorage.setItem("asura_access_token", access);
          return access;
        }
      } catch {
        // refresh token tidak valid / kedaluwarsa -> lanjut ke alur logout di bawah
      }
      return null;
    })().finally(() => {
      refreshInFlight = null;
    });
  }
  return refreshInFlight;
}

api.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const original = error.config as (InternalAxiosRequestConfig & { _retried?: boolean }) | undefined;
    const requestUrl = String(original?.url || "");
    const isAuthCall = /\/accounts\/(login|register|token\/refresh|google)/.test(requestUrl);
    if (error.response && error.response.status === 401 && original && !original._retried && !isAuthCall) {
      original._retried = true;
      const freshAccess = await refreshAccessToken();
      if (freshAccess) {
        original.headers.Authorization = `Bearer ${freshAccess}`;
        return api(original);
      }
    }
    if (error.response && error.response.status === 401) {
      const path = window.location.pathname;
      if (!path.includes("/login") && !path.includes("/verify")) {
        try {
          if (localStorage.getItem("asura_access_token") || localStorage.getItem("asura_refresh_token")) {
            sessionStorage.setItem(
              "asura_session_notice",
              "Akun Anda tidak ditemukan atau sesi telah berakhir. Silakan masuk kembali.",
            );
          }
        } catch {
          // abaikan
        }
        localStorage.removeItem("asura_access_token");
        localStorage.removeItem("asura_refresh_token");
        localStorage.removeItem("asura_user_info");
        window.location.href = "/login";
      }
    }
    return Promise.reject(error);
  },
);

export function extractErrorMessage(
  error: unknown,
  fallback = "Terjadi kesalahan pada server.",
): string {
  const err = error as {
    response?: { data?: Record<string, unknown> };
    message?: string;
  };
  const data = err?.response?.data;
  if (!data) return err?.message || fallback;
  return extractApiErrorMessage(data, fallback);
}

export default api;
