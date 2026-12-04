import type { AccountOrigin } from "../adminDashboardFilters.mjs";

export const SEED_CLEANUP_CONFIRMATION = "HAPUS DUMMY";

export type AdminSection =
  | "overview"
  | "signatories"
  | "lecturers"
  | "issued"
  | "history"
  | "registrations"
  | "denials"
  | "audit";

export type AccountQuickFilter = "ALL" | "LOGIN_READY" | "DUMMY_NO_EMAIL" | "ADMINS";
export type AuditQuickFilter = "ALL" | "PASSWORD" | "ACCOUNT" | "SURAT";

export interface RequestRow {
  id: number;
  kode_surat: string;
  nama_surat: string;
  nomor_surat: string | null;
  status: string;
  requester_role: string;
  requester_name: string;
  requester_id: string | null;
  account_origin: AccountOrigin;
  created_at: string;
  lifecycle_status: "ACTIVE" | "ARCHIVED" | "VOIDED";
  lifecycle_reason: string;
  lifecycle_changed_at: string | null;
}

export interface LecturerRow {
  id: string;
  user_id: string;
  role: string;
  name: string;
  title: string;
  faculty_id: string;
  faculty: string;
  program: string;
  program_id: string;
  account_origin: AccountOrigin;
  email: string;
  avatar_url: string;
  can_login: boolean;
  nip_nim: string;
  is_active: boolean;
}

export interface FacultyRow {
  id: string;
  name: string;
  dean_id: string | null;
  dean_name: string;
  dean_title: string;
  dean_origin: AccountOrigin;
  dean_active: boolean;
  vice_dean_1_id: string | null;
  vice_dean_1_name: string;
  vice_dean_1_origin: AccountOrigin;
  vice_dean_3_id: string | null;
  vice_dean_3_name: string;
  vice_dean_3_origin: AccountOrigin;
}

export interface DepartmentRow {
  id: string;
  name: string;
  faculty_id: string;
  program_head_id: string | null;
  program_head_name: string;
}

export interface StudentAcademic {
  nim: string;
  fakultas: string;
  prodi: string;
  semester_aktif: number;
  status_akademik: string;
  status_pembayaran_ukt: string;
  ipk_kumulatif: number;
  total_sks_lulus: number;
  status_beasiswa_aktif: boolean;
  nama_beasiswa_aktif: string;
  status_krs_skripsi: boolean;
  catatan_pelanggaran_etik: boolean;
  status_disiplin_kampus: boolean;
}

export interface StudentAcademicUpdate {
  status_akademik: string;
  status_pembayaran_ukt: string;
  semester_aktif: number;
  total_sks_lulus: number;
  ipk_kumulatif: number;
  status_beasiswa_aktif: boolean;
  nama_beasiswa_aktif: string;
  status_krs_skripsi: boolean;
  catatan_pelanggaran_etik: boolean;
  status_disiplin_kampus: boolean;
}

export interface RegistrationRow {
  id: string;
  name: string;
  username?: string;
  nip_nim: string;
  role: string;
  email: string;
  avatar_url: string;
  student_email_verified: boolean;
  campus_documents_enabled?: boolean;
  google_linked: boolean;
  has_password?: boolean;
  can_login: boolean;
  has_lecturer_profile: boolean;
  has_student_profile: boolean;
  student_academic?: StudentAcademic | null;
  account_origin: AccountOrigin;
  is_active: boolean;
  phone: string;
  created_at: string;
}

export interface DenialRow {
  id: number;
  user_id: string;
  name: string;
  role: string;
  kode_surat: string;
  reason: string;
  account_origin: AccountOrigin;
  created_at: string;
  status: "ELIGIBILITY_DENIED";
  issued: false;
}

export interface AuditRow {
  id: number;
  actor_name: string;
  target_type: string;
  target_id: string;
  action: string;
  reason: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface DailyActivity {
  date: string;
  chat_threads: number;
  requests: number;
  eligibility_denials: number;
  total: number;
}

export interface ReasonAction {
  title: string;
  description: string;
  confirmLabel: string;
  confirmationPhrase?: string;
  tone?: "danger" | "primary";
  run: (reason: string, confirmation: string) => Promise<unknown>;
}

export interface Overview {
  accounts_total: number;
  accounts_new_7d: number;
  chat_threads_7d: number;
  requests_7d: number;
  issued_7d: number;
  eligibility_denied_7d: number;
  account_origins: Partial<Record<AccountOrigin, number>>;
  daily_activity: DailyActivity[];
  repeated_requests_24h: Array<{
    user_id: string;
    kode_surat: string;
    attempts: number;
    window_hours: number;
    account_origin: AccountOrigin;
  }>;
  as_of: string;
}

export const SECTION_NAMES: Record<AdminSection, string> = {
  overview: "Ringkasan",
  signatories: "Penandatangan fakultas",
  lecturers: "Data dosen",
  issued: "Surat terbit",
  history: "Riwayat surat",
  registrations: "Akun terdaftar",
  denials: "Penolakan kelayakan",
  audit: "Audit admin",
};

export const PRIMARY_SECTIONS: AdminSection[] = ["overview", "signatories", "lecturers"];
export const MANAGEMENT_SECTIONS: AdminSection[] = ["issued", "history", "registrations", "denials", "audit"];

export const ORIGIN_NAMES: Record<AccountOrigin, string> = {
  APP_REGISTRATION: "Masuk lewat aplikasi",
  ADMIN_CREATED: "Dibuat admin",
  SEED_IMPORT: "Data demo/seed",
  UNKNOWN: "Asal tidak diketahui",
};

export const ORIGIN_BAR_TONES: Record<AccountOrigin, string> = {
  APP_REGISTRATION: "is-orange",
  ADMIN_CREATED: "is-amber",
  SEED_IMPORT: "is-sand",
  UNKNOWN: "is-slate",
};

export const SEARCH_LABELS: Partial<Record<AdminSection, string>> = {
  signatories: "fakultas atau penandatangan",
  lecturers: "dosen, fakultas, jabatan, NIP, atau program",
  issued: "pemohon, jenis surat, nomor, status, atau tanggal",
  history: "pemohon, jenis surat, nomor, status, atau tanggal",
  registrations: "nama, username, NIM/NIP, peran, email, atau status",
  denials: "pemohon, jenis surat, alasan, atau waktu",
  audit: "pelaku, aksi, objek, alasan, atau waktu",
};

export const CARD_CLS = "admin-glass rounded-3xl p-5 sm:p-6";
export const INPUT_CLS = "admin-input mt-1.5 w-full rounded-xl px-3.5 py-2.5 text-sm";
export const TH_CLS = "admin-table-head sticky top-0 z-10 px-3.5 py-3 text-left text-[0.7rem] font-bold uppercase tracking-[0.07em]";
export const TD_CLS = "admin-table-cell border-t px-3.5 py-3 align-middle text-sm";

export function formatDate(value: string) {
  return new Intl.DateTimeFormat("id-ID", { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}

export function getInitials(name?: string) {
  const parts = (name || "AD").trim().split(/\s+/).filter(Boolean);
  return parts.length >= 2 ? `${parts[0][0]}${parts[1][0]}`.toUpperCase() : (parts[0] || "AD").slice(0, 2).toUpperCase();
}

