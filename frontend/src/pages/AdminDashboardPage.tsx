import React, { useEffect, useRef, useState } from "react";
import {
  Activity,
  Archive,
  Ban,
  FileText,
  History,
  LayoutDashboard,
  LogOut,
  Plus,
  RefreshCw,
  ScrollText,
  Settings,
  ShieldAlert,
  UserCheck,
  UserRound,
  UserX,
  Users,
} from "lucide-react";
import { Link } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import api, { extractErrorMessage } from "../services/api";
import {
  ADMIN_ACCOUNT_DELETE_CONFIRMATION,
  buildAccountPatchPayload,
  matchesDeletionConfirmation,
} from "./adminAccountActions.mjs";
import {
  groupLecturersByFaculty,
  matchesOrigin,
  matchesSearch,
  normalizedOrigin,
} from "./adminDashboardFilters.mjs";
import type { AccountOrigin } from "./adminDashboardFilters.mjs";
import "./AdminDashboardPage.css";

type AdminSection =
  | "overview"
  | "signatories"
  | "lecturers"
  | "issued"
  | "history"
  | "registrations"
  | "denials"
  | "audit";
type RequestRow = {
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
};
type LecturerRow = {
  id: string;
  name: string;
  title: string;
  faculty_id: string;
  faculty: string;
  program: string;
  program_id: string;
  account_origin: AccountOrigin;
  email: string;
  nip_nim: string;
  is_active: boolean;
};
type FacultyRow = {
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
};
type DepartmentRow = {
  id: string;
  name: string;
  faculty_id: string;
  program_head_id: string | null;
  program_head_name: string;
};
type RegistrationRow = {
  id: string;
  name: string;
  role: string;
  email: string;
  student_email_verified: boolean;
  google_linked: boolean;
  account_origin: AccountOrigin;
  is_active: boolean;
  phone: string;
  created_at: string;
};
type DenialRow = {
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
};
type AuditRow = {
  id: number;
  actor_name: string;
  target_type: string;
  target_id: string;
  action: string;
  reason: string;
  metadata: Record<string, unknown>;
  created_at: string;
};
type DailyActivity = {
  date: string;
  chat_threads: number;
  requests: number;
  eligibility_denials: number;
  total: number;
};
type ReasonAction = {
  title: string;
  description: string;
  confirmLabel: string;
  confirmationPhrase?: string;
  run: (reason: string, confirmation: string) => Promise<unknown>;
};
type Overview = {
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
};

const sectionNames: Record<AdminSection, string> = {
  overview: "Ringkasan",
  signatories: "Penandatangan fakultas",
  lecturers: "Data dosen",
  issued: "Surat terbit",
  history: "Riwayat surat",
  registrations: "Akun terdaftar",
  denials: "Penolakan kelayakan",
  audit: "Audit admin",
};
const sectionOrder = Object.keys(sectionNames) as AdminSection[];
const sectionIcons = {
  overview: LayoutDashboard,
  signatories: ShieldAlert,
  lecturers: Users,
  issued: FileText,
  history: History,
  registrations: UserRound,
  denials: Ban,
  audit: ScrollText,
};
const originNames: Record<AccountOrigin, string> = {
  APP_REGISTRATION: "Masuk lewat aplikasi",
  ADMIN_CREATED: "Dibuat admin",
  SEED_IMPORT: "Data demo/seed",
  UNKNOWN: "Asal tidak diketahui",
};
const searchLabels: Partial<Record<AdminSection, string>> = {
  signatories: "fakultas atau penandatangan",
  lecturers: "dosen, fakultas, jabatan, atau program",
  issued: "pemohon, jenis surat, nomor, status, atau tanggal",
  history: "pemohon, jenis surat, nomor, status, atau tanggal",
  registrations: "nama, peran, email, ID akun, atau status Google",
  denials: "pemohon, jenis surat, alasan, atau waktu",
  audit: "admin, aksi, objek, alasan, atau waktu",
};
const cardClass = "admin-glass rounded-2xl p-5";
const inputClass = "admin-input mt-1 w-full rounded-xl px-3 py-2.5 text-sm";
const thClass = "admin-table-head sticky top-0 z-10 px-4 py-3 text-left text-xs font-bold uppercase tracking-wide";
const tdClass = "admin-table-cell border-t px-4 py-3 align-top text-sm";

function ProvenanceBadge({ origin }: { origin?: string }) {
  const value = normalizedOrigin(origin);
  return <span className={`admin-origin admin-origin-${value.toLowerCase()}`}>{originNames[value]}</span>;
}

function SearchControls({
  section,
  query,
  onQueryChange,
  origin,
  onOriginChange,
  searchLabel,
  includeOrigin = true,
}: {
  section: AdminSection;
  query: string;
  onQueryChange: (value: string) => void;
  origin: AccountOrigin | "ALL";
  onOriginChange: (value: AccountOrigin | "ALL") => void;
  searchLabel: string;
  includeOrigin?: boolean;
}) {
  return (
    <div className="admin-filters mb-4">
      <label className="admin-field-label" htmlFor={`admin-search-${section}`}>
        Cari {searchLabel}
        <input
          id={`admin-search-${section}`}
          className={inputClass}
          type="search"
          value={query}
          onChange={(event) => onQueryChange(event.target.value)}
          placeholder={`Cari ${searchLabel.toLowerCase()}...`}
        />
      </label>
      {includeOrigin && (
        <label className="admin-field-label" htmlFor={`admin-origin-${section}`}>
          Asal akun terkait
          <select
            id={`admin-origin-${section}`}
            className={inputClass}
            value={origin}
            onChange={(event) => onOriginChange(event.target.value as AccountOrigin | "ALL")}
          >
            <option value="ALL">Semua asal</option>
            <option value="APP_REGISTRATION">{originNames.APP_REGISTRATION}</option>
            <option value="ADMIN_CREATED">{originNames.ADMIN_CREATED}</option>
            <option value="SEED_IMPORT">{originNames.SEED_IMPORT}</option>
            <option value="UNKNOWN">{originNames.UNKNOWN}</option>
          </select>
        </label>
      )}
    </div>
  );
}

function TableRegion({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div
      role="region"
      aria-label={label}
      tabIndex={0}
      className="admin-table-region max-w-full overflow-auto rounded-xl focus-visible:outline focus-visible:outline-2"
    >
      {children}
    </div>
  );
}

function EmptyState({ query }: { query: string }) {
  return (
    <p className="admin-empty-state rounded-xl p-4 text-sm">
      {query.trim()
        ? "Tidak ada hasil yang cocok. Coba ubah kata pencarian atau filter asal akun."
        : "Belum ada data untuk ditampilkan."}
    </p>
  );
}

function ReasonDialog({
  action,
  busy,
  error,
  onDismiss,
  onConfirm,
}: {
  action: ReasonAction;
  busy: boolean;
  error: string;
  onDismiss: () => void;
  onConfirm: (reason: string, confirmation: string) => Promise<boolean>;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [confirmation, setConfirmation] = useState("");

  useEffect(() => {
    dialogRef.current?.showModal();
  }, []);

  return (
    <dialog
      ref={dialogRef}
      className="admin-dialog"
      aria-labelledby="admin-dialog-title"
      onClose={onDismiss}
    >
      <form
        className="admin-dialog-content"
        onSubmit={async (event) => {
          event.preventDefault();
          const reason = String(new FormData(event.currentTarget).get("reason") || "").trim();
          if (
            !action.confirmationPhrase ||
            matchesDeletionConfirmation(confirmation, action.confirmationPhrase)
          ) {
            if (await onConfirm(reason, confirmation)) dialogRef.current?.close();
          }
        }}
      >
        <p className="admin-eyebrow text-xs font-bold uppercase tracking-[0.16em]">Konfirmasi tindakan</p>
        <h2 id="admin-dialog-title" className="mt-2 text-xl font-bold">{action.title}</h2>
        <p className="admin-muted mt-2 text-sm">{action.description}</p>
        <label className="admin-field-label mt-5 block text-sm font-semibold">
          Alasan untuk jejak audit
          <textarea
            name="reason"
            className={`${inputClass} min-h-24 resize-y`}
            minLength={5}
            maxLength={500}
            required
            autoFocus={!action.confirmationPhrase}
            aria-describedby="admin-dialog-reason-hint"
          />
        </label>
        <p id="admin-dialog-reason-hint" className="admin-muted mt-1 text-xs">
          Minimal 5 karakter; alasan tersimpan bersama tindakan admin.
        </p>
        {action.confirmationPhrase && (
          <label className="admin-field-label mt-4 block text-sm font-semibold">
            Ketik <span className="font-extrabold">{action.confirmationPhrase}</span> untuk melanjutkan
            <input
              className={inputClass}
              autoComplete="off"
              value={confirmation}
              onChange={(event) => setConfirmation(event.target.value)}
              aria-describedby="admin-dialog-confirmation-hint"
              required
            />
          </label>
        )}
        {action.confirmationPhrase && (
          <p id="admin-dialog-confirmation-hint" className="admin-muted mt-1 text-xs">
            Penghapusan permanen tidak dapat dibatalkan. Surat terbit dan catatan audit tetap dipertahankan.
          </p>
        )}
        {error && <p role="alert" className="admin-alert admin-alert-error mt-3 rounded-xl p-3 text-sm">{error}</p>}
        <div className="mt-5 flex flex-wrap justify-end gap-2">
          <button type="button" autoFocus={Boolean(action.confirmationPhrase)} className="admin-button admin-button-secondary rounded-xl px-4 py-2.5 text-sm font-semibold" onClick={() => dialogRef.current?.close()}>
            Batal
          </button>
          <button type="submit" className="admin-button admin-button-danger rounded-xl px-4 py-2.5 text-sm font-semibold" disabled={busy || Boolean(action.confirmationPhrase && !matchesDeletionConfirmation(confirmation, action.confirmationPhrase))}>
            {busy ? "Memproses..." : action.confirmLabel}
          </button>
        </div>
      </form>
    </dialog>
  );
}

function formatDate(value: string) {
  return new Intl.DateTimeFormat("id-ID", { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}

export default function AdminDashboardPage() {
  const { user, logout } = useAuth();
  const [section, setSection] = useState<AdminSection>("overview");
  const [overview, setOverview] = useState<Overview | null>(null);
  const [requests, setRequests] = useState<RequestRow[]>([]);
  const [history, setHistory] = useState<RequestRow[]>([]);
  const [lecturers, setLecturers] = useState<LecturerRow[]>([]);
  const [faculties, setFaculties] = useState<FacultyRow[]>([]);
  const [departments, setDepartments] = useState<DepartmentRow[]>([]);
  const [registrations, setRegistrations] = useState<RegistrationRow[]>([]);
  const [denials, setDenials] = useState<DenialRow[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditRow[]>([]);
  const [queries, setQueries] = useState<Partial<Record<AdminSection, string>>>({});
  const [originFilters, setOriginFilters] = useState<Partial<Record<AdminSection, AccountOrigin | "ALL">>>({});
  const [pendingAction, setPendingAction] = useState<ReasonAction | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const loadData = async () => {
    setBusy(true);
    setError("");
    try {
      const results = await Promise.all([
        api.get<Overview>("/api/accounts/admin/overview/"),
        api.get<RequestRow[]>("/api/accounts/admin/surat/issued/"),
        api.get<RequestRow[]>("/api/accounts/admin/surat/history/"),
        api.get<LecturerRow[]>("/api/accounts/admin/lecturers/"),
        api.get<{ faculties: FacultyRow[]; departments: DepartmentRow[] }>("/api/accounts/admin/faculty-signatories/"),
        api.get<RegistrationRow[]>("/api/accounts/admin/registrations/"),
        api.get<DenialRow[]>("/api/accounts/admin/eligibility-denials/"),
        api.get<AuditRow[]>("/api/accounts/admin/audit-events/"),
      ]);
      setOverview(results[0].data);
      setRequests(results[1].data);
      setHistory(results[2].data);
      setLecturers(results[3].data);
      setFaculties(results[4].data.faculties);
      setDepartments(results[4].data.departments);
      setRegistrations(results[5].data);
      setDenials(results[6].data);
      setAuditEvents(results[7].data);
    } catch (loadError) {
      setError(extractErrorMessage(loadError, "Data administrasi tidak dapat dimuat. Coba muat ulang halaman."));
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    void loadData();
  }, []);

  const updateLecturer = async (lecturer: LecturerRow, form: HTMLFormElement) => {
    const formData = new FormData(form);
    setNotice("");
    setError("");
    try {
      await api.patch(`/api/accounts/admin/lecturers/${lecturer.id}/`, {
        name: formData.get("name"),
        title: formData.get("title"),
      });
      setNotice("Data dosen berhasil diperbarui.");
      await loadData();
    } catch (saveError) {
      setError(extractErrorMessage(saveError, "Perubahan data dosen gagal disimpan."));
    }
  };

  const updateAccount = async (account: RegistrationRow, form: HTMLFormElement) => {
    const formData = new FormData(form);
    setNotice("");
    setError("");
    try {
      await api.patch(`/api/accounts/admin/users/${account.id}/`, {
        ...buildAccountPatchPayload(formData),
      });
      setNotice("Data akun berhasil diperbarui.");
      await loadData();
    } catch (saveError) {
      setError(extractErrorMessage(saveError, "Perubahan akun gagal disimpan."));
    }
  };

  const createAccount = async (form: HTMLFormElement) => {
    const formData = new FormData(form);
    setNotice("");
    setError("");
    try {
      await api.post("/api/accounts/admin/registrations/", {
        name: formData.get("name"),
        email: formData.get("email"),
      });
      form.reset();
      setNotice("Akun umum dibuat. Pemiliknya dapat masuk menggunakan Google dengan email terdaftar.");
      await loadData();
    } catch (saveError) {
      setError(extractErrorMessage(saveError, "Akun tidak dapat dibuat."));
    }
  };

  const createLecturer = async (form: HTMLFormElement) => {
    const formData = new FormData(form);
    setNotice("");
    setError("");
    try {
      await api.post("/api/accounts/admin/lecturers/", Object.fromEntries(formData.entries()));
      form.reset();
      setNotice("Data dosen berhasil dibuat.");
      await loadData();
    } catch (saveError) {
      setError(extractErrorMessage(saveError, "Data dosen tidak dapat dibuat."));
    }
  };

  const updateSignatory = async (faculty: FacultyRow, form: HTMLFormElement) => {
    const formData = new FormData(form);
    setNotice("");
    setError("");
    try {
      await api.patch(`/api/accounts/admin/faculty-signatories/${faculty.id}/`, {
        dean_id: formData.get("dean_id") || null,
        vice_dean_1_id: formData.get("vice_dean_1_id") || null,
        vice_dean_3_id: formData.get("vice_dean_3_id") || null,
      });
      setNotice(`Penandatangan ${faculty.name} berhasil diperbarui.`);
      await loadData();
    } catch (saveError) {
      setError(extractErrorMessage(saveError, "Penandatangan gagal diperbarui."));
    }
  };

  const updateProgramHead = async (department: DepartmentRow, lecturerId: string) => {
    setNotice("");
    setError("");
    try {
      await api.patch(`/api/accounts/admin/department-signatories/${department.id}/`, {
        lecturer_id: lecturerId || null,
      });
      setNotice(`Kaprodi ${department.name} berhasil diperbarui.`);
      await loadData();
    } catch (saveError) {
      setError(extractErrorMessage(saveError, "Kaprodi gagal diperbarui."));
    }
  };

  const runReasonAction = async (reason: string, confirmation: string) => {
    if (!pendingAction) return false;
    setBusy(true);
    setError("");
    try {
      await pendingAction.run(reason, confirmation);
      setNotice("Tindakan berhasil dicatat.");
      await loadData();
      return true;
    } catch (actionError) {
      setError(extractErrorMessage(actionError, "Tindakan tidak dapat diselesaikan."));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const requestDeactivation = (account: RegistrationRow) => {
    setPendingAction({
      title: `Nonaktifkan akun ${account.name}?`,
      description: "Akun tidak dapat masuk lagi. Data akun, permohonan, dan riwayat terkait tetap disimpan.",
      confirmLabel: "Nonaktifkan akun",
      run: (reason) =>
        api.patch(`/api/accounts/admin/users/${account.id}/`, { is_active: false, reason }).then(() => undefined),
    });
  };

  const requestPermanentDeletion = (account: RegistrationRow) => {
    setPendingAction({
      title: `Hapus akun ${account.name} secara permanen?`,
      description:
        "Akun dan profil akan dihapus. Chat dan isi draf yang belum terbit akan dihapus; surat terbit serta catatan audit dipertahankan dan dilepas dari akun.",
      confirmLabel: "Hapus permanen",
      confirmationPhrase: ADMIN_ACCOUNT_DELETE_CONFIRMATION,
      run: (reason, confirmation) =>
        api
          .delete(`/api/accounts/admin/users/${account.id}/`, {
            data: { reason, confirmation },
          })
          .then(() => undefined),
    });
  };

  const requestActivation = (account: RegistrationRow) => {
    setPendingAction({
      title: `Aktifkan kembali akun ${account.name}?`,
      description: "Akun dapat masuk kembali menggunakan metode autentikasi yang telah terhubung.",
      confirmLabel: "Aktifkan akun",
      run: (reason) =>
        api.patch(`/api/accounts/admin/users/${account.id}/`, { is_active: true, reason }).then(() => undefined),
    });
  };

  const requestLecturerDeactivation = (lecturer: LecturerRow) => {
    setPendingAction({
      title: `Nonaktifkan ${lecturer.name}?`,
      description: "Profil dosen dan referensi surat dipertahankan. Penugasan penandatangan aktif akan dilepas.",
      confirmLabel: "Nonaktifkan dosen",
      run: (reason) =>
        api.delete(`/api/accounts/admin/lecturers/${lecturer.id}/`, { data: { reason } }).then(() => undefined),
    });
  };

  const requestLecturerActivation = (lecturer: LecturerRow) => {
    setPendingAction({
      title: `Aktifkan kembali ${lecturer.name}?`,
      description: "Profil dosen tetap tersedia. Penugasan penandatangan harus dipilih kembali secara terpisah.",
      confirmLabel: "Aktifkan dosen",
      run: (reason) =>
        api.patch(`/api/accounts/admin/lecturers/${lecturer.id}/`, { is_active: true, reason }).then(() => undefined),
    });
  };

  const requestLetterLifecycle = (item: RequestRow, action: "ARCHIVE" | "VOID" | "RESTORE") => {
    const actionLabels = { ARCHIVE: "Arsipkan", VOID: "Batalkan surat", RESTORE: "Pulihkan arsip" };
    setPendingAction({
      title: `${actionLabels[action]} ${item.nomor_surat || item.nama_surat}?`,
      description:
        action === "VOID"
          ? "Status dan nomor penerbitan asli tetap tersimpan; pembatalan akan ditampilkan sebagai status siklus hidup terpisah."
          : "Tindakan ini tidak menghapus atau menulis ulang riwayat surat.",
      confirmLabel: actionLabels[action],
      run: (reason) =>
        api.patch(`/api/accounts/admin/surat/${item.id}/lifecycle/`, { action, reason }).then(() => undefined),
    });
  };

  const query = queries[section] || "";
  const originFilter = originFilters[section] || "ALL";
  const changeQuery = (value: string) => setQueries((current) => ({ ...current, [section]: value }));
  const changeOrigin = (value: AccountOrigin | "ALL") =>
    setOriginFilters((current) => ({ ...current, [section]: value }));

  const visibleLecturers = lecturers.filter(
    (lecturer) =>
      matchesOrigin(originFilter, lecturer.account_origin) &&
      matchesSearch(
        query,
        lecturer.name,
        lecturer.title,
        lecturer.faculty,
        lecturer.program,
        lecturer.nip_nim,
        lecturer.is_active ? "aktif" : "nonaktif",
      ),
  );
  const lecturerGroups = groupLecturersByFaculty(faculties, visibleLecturers);

  const visibleSignatories = faculties.filter((faculty) => {
    const dean = lecturers.find((lecturer) => lecturer.id === faculty.dean_id);
    return (
      (
        originFilter === "ALL" ||
        [faculty.dean_origin, faculty.vice_dean_1_origin, faculty.vice_dean_3_origin].some((value) =>
          matchesOrigin(originFilter, value),
        )
      ) &&
      matchesSearch(
        query,
        faculty.name,
        faculty.dean_name,
        faculty.dean_title,
        dean?.account_origin,
        faculty.vice_dean_1_name,
        faculty.vice_dean_3_name,
      )
    );
  });
  const visibleDepartments = departments.filter((department) =>
    matchesSearch(query, department.name, department.program_head_name, department.faculty_id),
  );
  const visibleRequests = (section === "issued" ? requests : history).filter(
    (item) =>
      matchesOrigin(originFilter, item.account_origin) &&
      matchesSearch(
        query,
        item.requester_name,
        item.requester_id,
        item.requester_role,
        item.nama_surat,
        item.kode_surat,
        item.nomor_surat,
        item.status,
        item.lifecycle_status,
        item.lifecycle_reason,
        item.created_at,
        formatDate(item.created_at),
      ),
  );
  const visibleRegistrations = registrations.filter(
    (item) =>
      matchesOrigin(originFilter, item.account_origin) &&
      matchesSearch(
        query,
        item.name,
        item.role,
        item.email,
        item.id,
        item.google_linked ? "google terhubung" : "google belum",
        item.is_active ? "aktif" : "nonaktif",
      ),
  );
  const visibleDenials = denials.filter(
    (item) =>
      matchesOrigin(originFilter, item.account_origin) &&
      matchesSearch(query, item.name, item.user_id, item.role, item.kode_surat, item.reason, item.created_at, formatDate(item.created_at)),
  );
  const visibleRepeated = (overview?.repeated_requests_24h || []).filter(
    (item) =>
      matchesOrigin(originFilter, item.account_origin) &&
      matchesSearch(query, item.user_id, item.kode_surat, item.attempts),
  );
  const visibleAuditEvents = auditEvents.filter((event) =>
    matchesSearch(
      query,
      event.actor_name,
      event.action,
      event.target_type,
      event.target_id,
      event.reason,
      JSON.stringify(event.metadata),
      formatDate(event.created_at),
    ),
  );
  const activeSection = sectionNames[section];

  return (
    <main className="admin-dashboard min-h-screen px-4 py-5 sm:px-7 lg:px-10">
      <a className="admin-skip-link" href="#admin-main-content">Lewati ke konten utama</a>
      <div className="admin-shell mx-auto max-w-[1640px]">
        <header className={`${cardClass} admin-topbar mb-5 flex flex-wrap items-center justify-between gap-4`}>
          <div>
            <p className="admin-eyebrow text-xs font-bold uppercase tracking-[0.18em]">PANEL PENGELOLAAN · ASURA</p>
            <h1 className="mt-1 text-2xl font-extrabold tracking-tight sm:text-3xl">Administrasi ASURA</h1>
            <p className="admin-muted mt-1 text-sm">Ruang kerja administrasi persuratan kampus.</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="admin-role-chip"><span className="admin-role-dot" aria-hidden="true" />Admin · {user?.nama || "Administrator"}</span>
            <Link to="/settings" className="admin-button admin-button-secondary inline-flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold">
              <Settings size={16} aria-hidden="true" />Pengaturan
            </Link>
            <button type="button" onClick={() => void loadData()} disabled={busy} className="admin-button admin-button-secondary inline-flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold disabled:opacity-50">
              <RefreshCw size={16} aria-hidden="true" />{busy ? "Memuat..." : "Muat ulang"}
            </button>
            <button type="button" onClick={() => void logout()} className="admin-button admin-button-primary inline-flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold">
              <LogOut size={16} aria-hidden="true" />Keluar
            </button>
          </div>
        </header>

        <div className="admin-dashboard-layout">
          <aside className="admin-sidebar admin-glass rounded-2xl p-3 sm:p-4">
            <div className="admin-sidebar-brand mb-5 flex items-center gap-3 px-3 pt-2">
              <span className="admin-brand-mark" aria-hidden="true">A</span>
              <span><strong className="block text-sm">ASURA</strong><small className="admin-sidebar-heading">Administrasi</small></span>
            </div>
            <p className="admin-sidebar-heading px-3 pb-2 text-[0.68rem] font-bold uppercase tracking-[0.16em]">Navigasi utama</p>
            <nav aria-label="Modul administrasi" className="admin-nav">
              {sectionOrder.map((key) => (
                <button
                  key={key}
                  type="button"
                  aria-current={section === key ? "page" : undefined}
                  onClick={() => setSection(key)}
                  className={`admin-nav-item rounded-xl px-3 py-3 text-left text-sm font-semibold ${
                    section === key ? "admin-nav-item-active" : ""
                  }`}
                >
                  {React.createElement(sectionIcons[key], { size: 18, "aria-hidden": true })}
                  <span>{sectionNames[key]}</span>
                </button>
              ))}
            </nav>
            <div className="admin-sidebar-foot mt-6 rounded-xl p-3">
              <span className="admin-status-indicator" aria-hidden="true" />
              <span><strong className="block text-xs">Data aktual</strong><small>Terhubung ke aktivitas backend</small></span>
            </div>
          </aside>

          <div id="admin-main-content" className="admin-content min-w-0">
            {error && <div role="alert" className="admin-alert admin-alert-error mb-4 rounded-xl p-4 text-sm"><span>{error}</span><button type="button" aria-label="Tutup pesan kesalahan" onClick={() => setError("")}>×</button></div>}
            {notice && <div role="status" aria-live="polite" className="admin-alert admin-alert-success mb-4 rounded-xl p-4 text-sm"><span>{notice}</span><button type="button" aria-label="Tutup pemberitahuan" onClick={() => setNotice("")}>×</button></div>}

            <section aria-labelledby="admin-section-heading" className={`${cardClass} admin-section-panel`}>
              <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
                <div>
                  <p className="admin-eyebrow text-xs font-bold uppercase tracking-widest">Manajemen ASURA</p>
                  <h2 id="admin-section-heading" className="mt-1 text-xl font-bold">{activeSection}</h2>
                  {section === "overview" && overview && <p className="admin-muted mt-1 text-xs">Diperbarui {formatDate(overview.as_of)}</p>}
                </div>
                {section !== "overview" && <p className="admin-muted text-xs">Asal akun ditandai terpisah dari status akademik.</p>}
              </div>

              {section !== "overview" && (
                <SearchControls
                  section={section}
                  query={query}
                  onQueryChange={changeQuery}
                  origin={originFilter}
                  onOriginChange={changeOrigin}
                  searchLabel={searchLabels[section] || "data"}
                  includeOrigin={section !== "audit"}
                />
              )}

              {section === "overview" && overview && (
                <div className="space-y-6">
                  <div className="admin-stat-grid">
                    {[
                      { label: "Total akun", count: overview.accounts_total, icon: Users, tone: "violet" },
                      { label: "Akun baru · 7 hari", count: overview.accounts_new_7d, icon: UserRound, tone: "blue" },
                      { label: "Percakapan · 7 hari", count: overview.chat_threads_7d, icon: Activity, tone: "cyan" },
                      { label: "Permohonan · 7 hari", count: overview.requests_7d, icon: FileText, tone: "amber" },
                      { label: "Surat terbit · 7 hari", count: overview.issued_7d, icon: ScrollText, tone: "green" },
                      { label: "Penolakan syarat · 7 hari", count: overview.eligibility_denied_7d, icon: ShieldAlert, tone: "rose" },
                    ].map((stat) => (
                      <article key={stat.label} className={`admin-stat-card admin-stat-${stat.tone} rounded-2xl p-4`}>
                        <div className="flex items-start justify-between gap-2">
                          <p className="admin-muted text-sm">{stat.label}</p>
                          {React.createElement(stat.icon, { size: 19, "aria-hidden": true })}
                        </div>
                        <p className="mt-3 text-3xl font-extrabold tabular-nums">{stat.count.toLocaleString("id-ID")}</p>
                      </article>
                    ))}
                  </div>
                  <div className="admin-overview-grid">
                    <article className="admin-panel-card rounded-2xl p-5">
                      <div className="mb-4 flex flex-wrap items-end justify-between gap-2">
                        <div><h3 className="text-base font-bold">Aktivitas administrasi</h3><p className="admin-muted mt-1 text-xs">Percakapan, permohonan, dan penolakan yang tercatat · 7 hari kalender</p></div>
                        <span className="admin-data-key"><i className="admin-key-chat" /> Chat <i className="admin-key-request" /> Permohonan <i className="admin-key-denial" /> Penolakan</span>
                      </div>
                      {overview.daily_activity.length ? (
                        <ol className="admin-activity-chart" aria-label="Grafik aktivitas harian dari catatan backend">
                          {overview.daily_activity.map((day) => {
                            const scale = Math.max(1, ...overview.daily_activity.map((entry) => entry.total));
                            const label = new Intl.DateTimeFormat("id-ID", { weekday: "short", day: "numeric" }).format(new Date(`${day.date}T12:00:00`));
                            return (
                              <li
                                key={day.date}
                                className="admin-chart-day"
                                aria-label={`${label}: ${day.chat_threads} chat, ${day.requests} permohonan, ${day.eligibility_denials} penolakan`}
                              >
                                <span className="admin-chart-total">{day.total}</span>
                                <span className="admin-chart-track" aria-hidden="true">
                                  <span className="admin-chart-stack">
                                    <span className="admin-chart-segment admin-key-chat" style={{ height: `${(day.chat_threads / scale) * 100}%` }} />
                                    <span className="admin-chart-segment admin-key-request" style={{ height: `${(day.requests / scale) * 100}%` }} />
                                    <span className="admin-chart-segment admin-key-denial" style={{ height: `${(day.eligibility_denials / scale) * 100}%` }} />
                                  </span>
                                </span>
                                <span className="admin-chart-label">{label}</span>
                              </li>
                            );
                          })}
                        </ol>
                      ) : <EmptyState query="" />}
                      <details className="admin-chart-data mt-4">
                        <summary className="cursor-pointer text-sm font-semibold">Lihat angka sumber</summary>
                        <div className="mt-3 grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
                          {overview.daily_activity.map((day) => <p key={`data-${day.date}`} className="text-xs">{formatDate(`${day.date}T12:00:00Z`)}: {day.chat_threads} chat · {day.requests} permohonan · {day.eligibility_denials} penolakan</p>)}
                        </div>
                      </details>
                    </article>
                    <article className="admin-panel-card rounded-2xl p-5">
                      <div className="mb-4 flex items-center justify-between gap-2">
                        <div><h3 className="text-base font-bold">Asal akun</h3><p className="admin-muted mt-1 text-xs">Provenance yang tersimpan di backend</p></div>
                        <UserCheck size={19} aria-hidden="true" />
                      </div>
                      <div className="admin-origin-summary">
                        {(["APP_REGISTRATION", "ADMIN_CREATED", "SEED_IMPORT", "UNKNOWN"] as AccountOrigin[]).map((origin) => (
                          <div key={origin} className="admin-origin-line"><ProvenanceBadge origin={origin} /><strong>{(overview.account_origins[origin] || 0).toLocaleString("id-ID")}</strong></div>
                        ))}
                      </div>
                      <p className="admin-muted mt-4 text-xs">OTP mahasiswa dan provenance akun tidak membuktikan status akademik.</p>
                    </article>
                  </div>
                  <article className="admin-panel-card rounded-2xl p-5">
                    <div className="mb-4"><h3 className="text-base font-bold">Pola permohonan berulang</h3><p className="admin-muted mt-1 text-xs">Sedikitnya lima percobaan pada jenis surat sama dalam 24 jam; bukan kesimpulan otomatis sebagai spam.</p></div>
                    {visibleRepeated.length ? (
                      <TableRegion label="Pola permohonan berulang">
                        <table className="admin-table w-full min-w-[690px] border-collapse">
                          <caption className="sr-only">Akun dengan sedikitnya lima percobaan untuk jenis surat yang sama dalam 24 jam</caption>
                          <thead><tr><th scope="col" className={thClass}>ID akun</th><th scope="col" className={thClass}>Jenis surat</th><th scope="col" className={thClass}>Percobaan</th><th scope="col" className={thClass}>Asal akun</th></tr></thead>
                          <tbody>{visibleRepeated.map((item) => <tr key={`${item.user_id}-${item.kode_surat}`}><th scope="row" className={`${tdClass} text-left font-medium`}>{item.user_id}</th><td className={tdClass}>{item.kode_surat}</td><td className={tdClass}>{item.attempts}</td><td className={tdClass}><ProvenanceBadge origin={item.account_origin} /></td></tr>)}</tbody>
                        </table>
                      </TableRegion>
                    ) : <EmptyState query="" />}
                  </article>
                </div>
              )}

              {section === "signatories" && (
                <div className="space-y-7">
                  <div><div className="mb-3"><h3 className="text-base font-bold">Penandatangan fakultas</h3><p className="admin-muted mt-1 text-xs">Hanya dosen aktif dari fakultas yang sama dapat dipilih.</p></div>
                    <div className="space-y-3">
                      {visibleSignatories.map((faculty) => {
                        const facultyLecturers = lecturers.filter((item) => item.faculty_id === faculty.id && item.is_active);
                        return (
                          <form key={faculty.id} className="admin-record-card grid gap-3 rounded-xl p-4 lg:grid-cols-[minmax(150px,1fr)_repeat(3,minmax(170px,1.25fr))_auto]" onSubmit={(event) => {
                            event.preventDefault();
                            void updateSignatory(faculty, event.currentTarget);
                          }}>
                            <div><p className="admin-muted text-xs font-semibold uppercase tracking-wide">Fakultas</p><p className="mt-1 font-bold">{faculty.name}</p><div className="mt-2"><ProvenanceBadge origin={faculty.dean_origin} /></div></div>
                            {([
                              ["dean_id", "Dekan", faculty.dean_id],
                              ["vice_dean_1_id", "Wakil Dekan I", faculty.vice_dean_1_id],
                              ["vice_dean_3_id", "Wakil Dekan III", faculty.vice_dean_3_id],
                            ] as const).map(([field, label, value]) => (
                              <label key={field} className="admin-field-label text-sm font-semibold">{label}
                                <select name={field} defaultValue={value || ""} className={inputClass}>
                                  <option value="">Belum ditetapkan</option>
                                  {facultyLecturers.map((lecturer) => <option key={lecturer.id} value={lecturer.id}>{lecturer.name}{lecturer.title ? ` · ${lecturer.title}` : ""}</option>)}
                                </select>
                              </label>
                            ))}
                            <button type="submit" className="admin-button admin-button-primary self-end rounded-xl px-4 py-2.5 text-sm font-bold">Simpan</button>
                          </form>
                        );
                      })}
                      {!visibleSignatories.length && <EmptyState query={query || (originFilter !== "ALL" ? "filter asal" : "")} />}
                    </div>
                  </div>
                  <div><div className="mb-3"><h3 className="text-base font-bold">Ketua program studi</h3><p className="admin-muted mt-1 text-xs">Penugasan Kaprodi mengikuti fakultas dan program dosen.</p></div>
                    {visibleDepartments.length ? <div className="admin-record-grid">
                      {visibleDepartments.map((department) => (
                        <label key={department.id} className="admin-record-card block rounded-xl p-4 text-sm font-semibold">
                          <span className="admin-muted block text-xs">{faculties.find((faculty) => faculty.id === department.faculty_id)?.name}</span>
                          <span className="mt-1 block">{department.name}</span>
                          <select className={inputClass} value={department.program_head_id || ""} onChange={(event) => void updateProgramHead(department, event.target.value)}>
                            <option value="">Belum ditetapkan</option>
                            {lecturers.filter((item) => item.program_id === department.id && item.is_active).map((lecturer) => <option key={lecturer.id} value={lecturer.id}>{lecturer.name}</option>)}
                          </select>
                        </label>
                      ))}
                    </div> : <EmptyState query={query} />}
                  </div>
                </div>
              )}

              {section === "lecturers" && (
                <section aria-label="Data dosen dikelompokkan berdasarkan fakultas" className="admin-accordion space-y-4">
                  <details className="admin-create-panel rounded-2xl">
                    <summary className="admin-create-summary cursor-pointer rounded-2xl px-4 py-4 font-bold"><Plus size={18} aria-hidden="true" />Tambah data dosen</summary>
                    <form className="admin-create-form grid gap-3 p-4 sm:grid-cols-2 xl:grid-cols-3" onSubmit={(event) => {
                      event.preventDefault();
                      void createLecturer(event.currentTarget);
                    }}>
                      <label className="admin-field-label text-sm font-semibold">Nama lengkap<input name="name" className={inputClass} autoComplete="name" maxLength={255} required /></label>
                      <label className="admin-field-label text-sm font-semibold">NIP/NIM<input name="nip_nim" className={inputClass} autoComplete="off" maxLength={50} required /></label>
                      <label className="admin-field-label text-sm font-semibold">Email Google (opsional)<input name="email" type="email" className={inputClass} autoComplete="email" maxLength={254} /></label>
                      <label className="admin-field-label text-sm font-semibold">Fakultas<select name="faculty_id" className={inputClass} required defaultValue=""><option value="" disabled>Pilih fakultas</option>{faculties.map((faculty) => <option key={faculty.id} value={faculty.id}>{faculty.name}</option>)}</select></label>
                      <label className="admin-field-label text-sm font-semibold">Program studi<select name="department_id" className={inputClass} required defaultValue=""><option value="" disabled>Pilih program studi</option>{departments.map((department) => <option key={department.id} value={department.id}>{faculties.find((faculty) => faculty.id === department.faculty_id)?.name} · {department.name}</option>)}</select></label>
                      <label className="admin-field-label text-sm font-semibold">Jabatan<input name="title" className={inputClass} maxLength={120} /></label>
                      <div className="sm:col-span-2 xl:col-span-3"><p className="admin-muted mb-3 text-xs">Profil dibuat tanpa kata sandi; tidak ada hak admin. Penugasan penandatangan dikelola terpisah.</p><button type="submit" className="admin-button admin-button-primary inline-flex items-center gap-2 rounded-xl px-4 py-2.5 text-sm font-bold"><Plus size={16} aria-hidden="true" />Buat dosen</button></div>
                    </form>
                  </details>
                  {lecturerGroups.map((faculty) => (
                    <details key={faculty.id} className="admin-accordion-item rounded-xl" open={Boolean(query.trim())}>
                      <summary className="admin-accordion-summary rounded-xl px-4 py-4 font-bold">
                        <span>{faculty.name}</span>
                        <span className="admin-muted text-sm font-medium">{faculty.lecturers.length} dosen</span>
                      </summary>
                      <div className="space-y-3 px-3 pb-3">
                        {faculty.lecturers.map((lecturer) => (
                          <article key={lecturer.id} className={`admin-record-card rounded-xl p-4 ${lecturer.is_active ? "" : "admin-record-inactive"}`}>
                            <div className="admin-lecturer-card-head">
                              <div><p className="font-bold">{lecturer.name}</p><p className="admin-muted mt-1 text-xs">{lecturer.nip_nim || "NIP/NIM tidak tersedia"} · {lecturer.program}</p></div>
                              <div className="flex flex-wrap items-center gap-2"><ProvenanceBadge origin={lecturer.account_origin} /><span className={`admin-state-pill ${lecturer.is_active ? "is-active" : "is-inactive"}`}>{lecturer.is_active ? "Aktif" : "Nonaktif"}</span></div>
                            </div>
                            <div className="admin-lecturer-card-actions mt-4">
                              <details className="admin-inline-edit">
                                <summary className="admin-button admin-button-secondary cursor-pointer rounded-xl px-3 py-2 text-sm font-semibold">Ubah data</summary>
                                <form className="admin-inline-edit-form mt-3 grid gap-3 sm:grid-cols-[1fr_1fr_auto]" onSubmit={(event) => {
                                  event.preventDefault();
                                  void updateLecturer(lecturer, event.currentTarget);
                                }}>
                                  <label className="admin-field-label text-sm font-semibold">Nama<input name="name" className={inputClass} defaultValue={lecturer.name} maxLength={255} required /></label>
                                  <label className="admin-field-label text-sm font-semibold">Jabatan<input name="title" className={inputClass} defaultValue={lecturer.title} maxLength={120} /></label>
                                  <button type="submit" className="admin-button admin-button-primary self-end rounded-xl px-4 py-2.5 text-sm font-bold">Simpan perubahan</button>
                                </form>
                              </details>
                              {lecturer.is_active
                                ? <button type="button" className="admin-button admin-button-danger inline-flex items-center gap-2 rounded-xl px-3 py-2 text-sm font-semibold" onClick={() => requestLecturerDeactivation(lecturer)}><UserX size={16} aria-hidden="true" />Nonaktifkan</button>
                                : <button type="button" className="admin-button admin-button-secondary inline-flex items-center gap-2 rounded-xl px-3 py-2 text-sm font-semibold" onClick={() => requestLecturerActivation(lecturer)}><UserCheck size={16} aria-hidden="true" />Aktifkan</button>}
                            </div>
                          </article>
                        ))}
                      </div>
                    </details>
                  ))}
                  {!lecturerGroups.length && <EmptyState query={query || (originFilter !== "ALL" ? "filter asal" : "")} />}
                </section>
              )}

              {(section === "issued" || section === "history") && (
                visibleRequests.length ? (
                  <TableRegion label={section === "issued" ? "Daftar surat terbit" : "Riwayat permohonan surat"}>
                    <table className="admin-table w-full min-w-[1270px] border-collapse">
                      <caption className="sr-only">{section === "issued" ? "Surat yang telah diterbitkan" : "Riwayat permohonan surat ASURA"}</caption>
                      <thead><tr><th scope="col" className={thClass}>Tanggal</th><th scope="col" className={thClass}>Pemohon</th><th scope="col" className={thClass}>Jenis surat</th><th scope="col" className={thClass}>Nomor surat</th><th scope="col" className={thClass}>Status proses</th><th scope="col" className={thClass}>Siklus hidup</th><th scope="col" className={thClass}>Asal akun</th><th scope="col" className={thClass}>Tindakan</th></tr></thead>
                      <tbody>{visibleRequests.map((item) => <tr key={item.id}>
                        <td className={tdClass}>{formatDate(item.created_at)}</td>
                        <th scope="row" className={`${tdClass} text-left font-medium`}>{item.requester_name || item.requester_id || "Akun"}</th>
                        <td className={tdClass}>{item.nama_surat} <span className="admin-muted">({item.kode_surat})</span></td>
                        <td className={tdClass}>{item.nomor_surat || "—"}</td>
                        <td className={tdClass}>{item.status}</td>
                        <td className={tdClass}><span className={`admin-state-pill ${item.lifecycle_status.toLowerCase()}`}>{item.lifecycle_status}</span>{item.lifecycle_reason && <span className="admin-muted mt-1 block max-w-48 text-xs">{item.lifecycle_reason}</span>}</td>
                        <td className={tdClass}><ProvenanceBadge origin={item.account_origin} /></td>
                        <td className={tdClass}><div className="flex flex-wrap gap-2">
                          {item.lifecycle_status === "ACTIVE" && <button type="button" className="admin-button admin-button-secondary inline-flex items-center gap-1 rounded-lg px-2.5 py-2 text-xs font-semibold" onClick={() => requestLetterLifecycle(item, "ARCHIVE")}><Archive size={14} aria-hidden="true" />Arsipkan</button>}
                          {item.lifecycle_status === "ARCHIVED" && <button type="button" className="admin-button admin-button-secondary rounded-lg px-2.5 py-2 text-xs font-semibold" onClick={() => requestLetterLifecycle(item, "RESTORE")}>Pulihkan</button>}
                          {item.nomor_surat && item.lifecycle_status !== "VOIDED" && <button type="button" className="admin-button admin-button-danger inline-flex items-center gap-1 rounded-lg px-2.5 py-2 text-xs font-semibold" onClick={() => requestLetterLifecycle(item, "VOID")}><Ban size={14} aria-hidden="true" />Batalkan</button>}
                        </div></td>
                      </tr>)}</tbody>
                    </table>
                  </TableRegion>
                ) : <EmptyState query={query || (originFilter !== "ALL" ? "filter asal" : "")} />
              )}

              {section === "registrations" && (
                <div className="space-y-4">
                  <details className="admin-create-panel rounded-2xl">
                    <summary className="admin-create-summary cursor-pointer rounded-2xl px-4 py-4 font-bold"><Plus size={18} aria-hidden="true" />Tambah akun umum</summary>
                    <form className="admin-create-form grid gap-3 p-4 sm:grid-cols-[1fr_1fr_auto] sm:items-end" onSubmit={(event) => {
                      event.preventDefault();
                      void createAccount(event.currentTarget);
                    }}>
                      <label className="admin-field-label text-sm font-semibold">Nama<input name="name" className={inputClass} autoComplete="name" maxLength={255} required /></label>
                      <label className="admin-field-label text-sm font-semibold">Email Google<input name="email" type="email" className={inputClass} autoComplete="email" maxLength={254} required /></label>
                      <button type="submit" className="admin-button admin-button-primary inline-flex items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-sm font-bold"><Plus size={16} aria-hidden="true" />Buat akun</button>
                      <p className="admin-muted text-xs sm:col-span-3">Akun dibuat sebagai pengguna umum tanpa kata sandi dan tanpa hak admin. Pengguna masuk dengan Google memakai email ini.</p>
                    </form>
                  </details>
                  {visibleRegistrations.length ? (
                    <TableRegion label="Akun ASURA yang terdaftar">
                      <table className="admin-table w-full min-w-[1240px] border-collapse">
                        <caption className="sr-only">Maksimal 100 akun terbaru. Email dikelola administrator. OTP student bukan validasi status akademik.</caption>
                        <thead><tr><th scope="col" className={thClass}>Terdaftar</th><th scope="col" className={thClass}>Nama / ID</th><th scope="col" className={thClass}>Kategori</th><th scope="col" className={thClass}>Email</th><th scope="col" className={thClass}>Google</th><th scope="col" className={thClass}>Asal</th><th scope="col" className={thClass}>Status</th><th scope="col" className={thClass}>Kelola</th></tr></thead>
                        <tbody>{visibleRegistrations.map((item) => <tr key={item.id}>
                          <td className={tdClass}>{formatDate(item.created_at)}</td>
                          <th scope="row" className={`${tdClass} text-left font-medium`}><span className="block">{item.name}</span><span className="admin-muted mt-1 block text-xs">{item.id}</span></th>
                          <td className={tdClass}>{item.role}{item.student_email_verified ? <span className="admin-muted block text-xs">OTP student · bukan validasi akademik</span> : null}</td>
                          <td className={tdClass}>{item.email || "—"}</td>
                          <td className={tdClass}>{item.google_linked ? "Terhubung" : "Belum"}</td>
                          <td className={tdClass}><ProvenanceBadge origin={item.account_origin} /></td>
                          <td className={tdClass}><span className={`admin-state-pill ${item.is_active ? "is-active" : "is-inactive"}`}>{item.is_active ? "Aktif" : "Nonaktif"}</span></td>
                          <td className={tdClass}><div className="min-w-52 space-y-2">
                            <details className="admin-inline-edit">
                              <summary className="admin-button admin-button-secondary cursor-pointer rounded-lg px-2.5 py-2 text-xs font-semibold">Ubah nama/email</summary>
                              <form className="admin-inline-edit-form mt-2 space-y-2" onSubmit={(event) => {
                                event.preventDefault();
                                void updateAccount(item, event.currentTarget);
                              }}>
                                <label className="admin-field-label text-xs font-semibold">Nama<input name="name" className={inputClass} defaultValue={item.name} autoComplete="name" maxLength={255} required /></label>
                                <label className="admin-field-label text-xs font-semibold">Email<input name="email" type="email" className={inputClass} defaultValue={item.email} autoComplete="email" maxLength={254} required disabled={item.google_linked} /></label>
                                {item.google_linked && <p className="admin-muted text-xs">Email akun tertaut Google tidak dapat diubah dari panel.</p>}
                                <button type="submit" className="admin-button admin-button-primary rounded-lg px-3 py-2 text-xs font-bold">Simpan</button>
                              </form>
                            </details>
                            {item.id !== user?.id && (
                              <div className="flex flex-col gap-2">
                                {item.is_active
                                  ? <button type="button" className="admin-button admin-button-danger inline-flex items-center gap-1 rounded-lg px-2.5 py-2 text-xs font-semibold" onClick={() => requestDeactivation(item)}><UserX size={14} aria-hidden="true" />Nonaktifkan</button>
                                  : <button type="button" className="admin-button admin-button-secondary inline-flex items-center gap-1 rounded-lg px-2.5 py-2 text-xs font-semibold" onClick={() => requestActivation(item)}><UserCheck size={14} aria-hidden="true" />Aktifkan</button>}
                                <button type="button" className="admin-button admin-button-danger inline-flex items-center gap-1 rounded-lg px-2.5 py-2 text-xs font-semibold" onClick={() => requestPermanentDeletion(item)}><UserX size={14} aria-hidden="true" />Hapus permanen</button>
                              </div>
                            )}
                          </div></td>
                        </tr>)}</tbody>
                      </table>
                    </TableRegion>
                  ) : <EmptyState query={query || (originFilter !== "ALL" ? "filter asal" : "")} />}
                </div>
              )}

              {section === "denials" && (
                visibleDenials.length ? (
                  <TableRegion label="Percobaan surat yang ditolak karena syarat kelayakan">
                    <table className="admin-table w-full min-w-[1080px] border-collapse">
                      <caption className="sr-only">Penolakan persyaratan akademik, terpisah dari surat terbit</caption>
                      <thead><tr><th scope="col" className={thClass}>Waktu</th><th scope="col" className={thClass}>Pemohon</th><th scope="col" className={thClass}>Jenis surat</th><th scope="col" className={thClass}>Alasan</th><th scope="col" className={thClass}>Status</th><th scope="col" className={thClass}>Asal akun</th></tr></thead>
                      <tbody>{visibleDenials.map((item) => <tr key={item.id}><td className={tdClass}>{formatDate(item.created_at)}</td><th scope="row" className={`${tdClass} text-left font-medium`}>{item.name} · {item.role}</th><td className={tdClass}>{item.kode_surat}</td><td className={tdClass}>{item.reason}</td><td className={tdClass}>Ditolak · tidak diterbitkan</td><td className={tdClass}><ProvenanceBadge origin={item.account_origin} /></td></tr>)}</tbody>
                    </table>
                  </TableRegion>
                ) : <EmptyState query={query || (originFilter !== "ALL" ? "filter asal" : "")} />
              )}

              {section === "audit" && (
                visibleAuditEvents.length ? (
                  <TableRegion label="Riwayat tindakan administrator">
                    <table className="admin-table w-full min-w-[1050px] border-collapse">
                      <caption className="sr-only">Tindakan administrasi beserta pelaku, sasaran, alasan, dan waktu.</caption>
                      <thead><tr><th scope="col" className={thClass}>Waktu</th><th scope="col" className={thClass}>Admin</th><th scope="col" className={thClass}>Tindakan</th><th scope="col" className={thClass}>Objek</th><th scope="col" className={thClass}>Alasan</th></tr></thead>
                      <tbody>{visibleAuditEvents.map((event) => <tr key={event.id}>
                        <td className={tdClass}>{formatDate(event.created_at)}</td>
                        <th scope="row" className={`${tdClass} text-left font-medium`}>{event.actor_name}</th>
                        <td className={tdClass}>{event.action}</td>
                        <td className={tdClass}>{event.target_type} · {event.target_id}</td>
                        <td className={tdClass}>{event.reason || "—"}</td>
                      </tr>)}</tbody>
                    </table>
                  </TableRegion>
                ) : <EmptyState query={query} />
              )}
            </section>
          </div>
          {pendingAction && (
            <ReasonDialog
              action={pendingAction}
              busy={busy}
              error={error}
              onDismiss={() => setPendingAction(null)}
              onConfirm={runReasonAction}
            />
          )}
        </div>
      </div>
    </main>
  );
}
