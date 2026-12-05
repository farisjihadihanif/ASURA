import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  Archive,
  Ban,
  ChevronDown,
  ChevronRight,
  Crown,
  FileText,
  History,
  LayoutDashboard,
  LogOut,
  Menu,
  Pencil,
  Plus,
  RefreshCw,
  ScrollText,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  TrendingUp,
  UserCheck,
  UserRound,
  UserX,
  Users,
  X,
} from "lucide-react";
import { Link } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { useDismiss } from "../hooks/useDismiss";
import api, { extractErrorMessage } from "../services/api";
import { ADMIN_ACCOUNT_DELETE_CONFIRMATION } from "./adminAccountActions.mjs";
import { groupLecturersByFaculty, matchesOrigin, matchesSearch } from "./adminDashboardFilters.mjs";
import type { AccountOrigin } from "./adminDashboardFilters.mjs";
import {
  CARD_CLS,
  formatDate,
  INPUT_CLS,
  MANAGEMENT_SECTIONS,
  ORIGIN_BAR_TONES,
  ORIGIN_NAMES,
  PRIMARY_SECTIONS,
  SEARCH_LABELS,
  SECTION_NAMES,
  SEED_CLEANUP_CONFIRMATION,
  TD_CLS,
  TH_CLS,
} from "./admin/types";
import type {
  AccountQuickFilter,
  AdminSection,
  AuditQuickFilter,
  AuditRow,
  DenialRow,
  DepartmentRow,
  FacultyRow,
  LecturerRow,
  Overview,
  ReasonAction,
  RegistrationRow,
  RequestRow,
} from "./admin/types";
import {
  ActivityTrendSpline,
  EmptyState,
  ProvenanceBadge,
  RoleBadge,
  SearchControls,
  TableRegion,
  UserAvatar,
} from "./admin/AdminWidgets";
import { AccountEditModal, ReasonDialog } from "./admin/AdminDialogs";
import type { AccountSavePayload } from "./admin/AdminDialogs";
import "./AdminDashboardPage.css";

const SECTION_ICONS = {
  overview: LayoutDashboard,
  signatories: ShieldAlert,
  lecturers: Users,
  issued: FileText,
  history: History,
  registrations: UserRound,
  denials: Ban,
  audit: ScrollText,
};

export default function AdminDashboardPage() {
  const { user, logout, refreshUser } = useAuth();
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
  const [accountQuickFilter, setAccountQuickFilter] = useState<AccountQuickFilter>("ALL");
  const [auditQuickFilter, setAuditQuickFilter] = useState<AuditQuickFilter>("ALL");
  const [editingAccount, setEditingAccount] = useState<RegistrationRow | null>(null);
  const [pendingAction, setPendingAction] = useState<ReasonAction | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [profileMenuOpen, setProfileMenuOpen] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const profileMenuRef = useRef<HTMLDivElement | null>(null);
  const closeProfileMenu = useCallback(() => setProfileMenuOpen(false), []);
  useDismiss(profileMenuRef, profileMenuOpen, closeProfileMenu);

  const openSection = useCallback(
    (
      target: AdminSection,
      opts?: {
        origin?: AccountOrigin | "ALL";
        accountFilter?: AccountQuickFilter;
        searchQuery?: string;
      },
    ) => {
      if (opts?.origin !== undefined) {
        setOriginFilters((c) => ({ ...c, [target]: opts.origin }));
      }
      if (opts?.accountFilter !== undefined) {
        setAccountQuickFilter(opts.accountFilter);
      }
      if (opts?.searchQuery !== undefined) {
        setQueries((c) => ({ ...c, [target]: opts.searchQuery }));
      }
      setSection(target);
      setMobileNavOpen(false);
      window.scrollTo({ top: 0, behavior: "smooth" });
    },
    [],
  );

  // Lazy per-section data loader — hanya memanggil endpoint yang dibutuhkan tab aktif (bukan 8 sekaligus)
  const loadSectionData = useCallback(async (target: AdminSection) => {
    setBusy(true);
    setError("");
    try {
      if (target === "overview") {
        setOverview((await api.get<Overview>("/api/accounts/admin/overview/")).data);
      } else if (target === "signatories" || target === "lecturers") {
        const [lecRes, sigRes] = await Promise.all([
          api.get<LecturerRow[]>("/api/accounts/admin/lecturers/"),
          api.get<{ faculties: FacultyRow[]; departments: DepartmentRow[] }>("/api/accounts/admin/faculty-signatories/"),
        ]);
        setLecturers(lecRes.data);
        setFaculties(sigRes.data.faculties);
        setDepartments(sigRes.data.departments);
      } else if (target === "issued") {
        setRequests((await api.get<RequestRow[]>("/api/accounts/admin/surat/issued/")).data);
      } else if (target === "history") {
        setHistory((await api.get<RequestRow[]>("/api/accounts/admin/surat/history/")).data);
      } else if (target === "registrations") {
        setRegistrations((await api.get<RegistrationRow[]>("/api/accounts/admin/registrations/")).data);
      } else if (target === "denials") {
        setDenials((await api.get<DenialRow[]>("/api/accounts/admin/eligibility-denials/")).data);
      } else if (target === "audit") {
        setAuditEvents((await api.get<AuditRow[]>("/api/accounts/admin/audit-events/")).data);
      }
    } catch (err) {
      setError(extractErrorMessage(err, "Data administrasi tidak dapat dimuat."));
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    void loadSectionData(section);
  }, [section, loadSectionData]);

  const mutate = async (task: () => Promise<unknown>, successMsg: string, onSuccess?: () => void) => {
    setBusy(true);
    setNotice("");
    setError("");
    try {
      const res = await task();
      onSuccess?.();
      const serverMsg =
        res && typeof res === "object" && "message" in res && typeof (res as { message?: unknown }).message === "string"
          ? String((res as { message: string }).message)
          : successMsg;
      setNotice(serverMsg);
      await loadSectionData(section);
      return true;
    } catch (err) {
      setError(extractErrorMessage(err, "Tindakan gagal diproses."));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const saveAccountModal = (account: RegistrationRow, payload: AccountSavePayload) =>
    mutate(
      async () => {
        const body: Record<string, unknown> = {
          name: payload.name,
          username: payload.username,
          email: payload.email,
          avatar_url: payload.avatar_url,
        };
        if (payload.role && payload.role !== account.role) body.role = payload.role;
        if (payload.password) body.password = payload.password;
        if (typeof payload.student_email_verified === "boolean") body.student_email_verified = payload.student_email_verified;
        if (payload.student_academic) body.student_academic = payload.student_academic;
        if (payload.reason) body.reason = payload.reason;
        await api.patch(`/api/accounts/admin/users/${account.id}/`, body);
        if (account.id === user?.id) await refreshUser();
      },
      `Data akun ${payload.name} berhasil diperbarui.`,
    );

  const runReasonAction = async (reason: string, confirmation: string) =>
    pendingAction ? mutate(() => pendingAction.run(reason, confirmation), "Tindakan berhasil dicatat.") : false;

  const confirmDeleteUser = (target: { id: string; name: string }) =>
    setPendingAction({
      title: `Hapus akun ${target.name} secara permanen?`,
      description: "Akun dan profil akan dihapus permanen. Surat terbit serta jejak audit tetap dipertahankan tanpa tautan akun.",
      confirmLabel: "Hapus permanen",
      confirmationPhrase: ADMIN_ACCOUNT_DELETE_CONFIRMATION,
      run: (reason, confirmation) =>
        api.delete(`/api/accounts/admin/users/${target.id}/`, { data: { reason, confirmation } }).then((r) => r.data),
    });

  const confirmRoleChange = (target: { id: string; name: string; nextRole: string }) => {
    const promote = target.nextRole === "ADMIN";
    setPendingAction({
      title: promote ? `Jadikan ${target.name} sebagai Administrator?` : `Cabut hak Administrator ${target.name}?`,
      description: promote
        ? "Akun ini akan memperoleh akses penuh ke dashboard administrasi ASURA. Profil dosen/mahasiswa tetap aman."
        : `Peran akun akan dikembalikan menjadi ${target.nextRole}.`,
      confirmLabel: promote ? "Jadikan Admin" : `Ubah ke ${target.nextRole}`,
      tone: promote ? "primary" : "danger",
      run: (reason) =>
        api.patch(`/api/accounts/admin/users/${target.id}/`, { role: target.nextRole, reason }).then(() => ({
          message: `Peran ${target.name} berhasil diubah menjadi ${target.nextRole}.`,
        })),
    });
  };

  const confirmSeedCleanup = (scope: "students_only" | "all_unclaimed") =>
    setPendingAction({
      title: scope === "students_only" ? "Bersihkan semua mahasiswa dummy tanpa email?" : "Bersihkan semua akun dummy tanpa email?",
      description:
        scope === "students_only"
          ? "Menghapus mahasiswa dummy tanpa email/sandi. Struktur dosen & penandatangan fakultas tetap aman."
          : "Menghapus seluruh akun dummy (mahasiswa & dosen) yang belum punya email/sandi.",
      confirmLabel: "Bersihkan data dummy",
      confirmationPhrase: SEED_CLEANUP_CONFIRMATION,
      run: (reason, confirmation) =>
        api.post("/api/accounts/admin/seed-cleanup/", { scope, reason, confirmation }).then((r) => r.data),
    });

  const query = queries[section] || "";
  const originFilter = originFilters[section] || "ALL";
  const setQuery = (v: string) => setQueries((c) => ({ ...c, [section]: v }));
  const setOrigin = (v: AccountOrigin | "ALL") => setOriginFilters((c) => ({ ...c, [section]: v }));

  const visibleLecturers = lecturers.filter(
    (l) =>
      matchesOrigin(originFilter, l.account_origin) &&
      matchesSearch(query, l.name, l.title, l.email, l.role, l.faculty, l.program, l.nip_nim, l.is_active ? "aktif" : "nonaktif"),
  );
  const lecturerGroups = groupLecturersByFaculty(faculties, visibleLecturers);
  const visibleSignatories = faculties.filter(
    (f) =>
      (originFilter === "ALL" || [f.dean_origin, f.vice_dean_1_origin, f.vice_dean_3_origin].some((o) => matchesOrigin(originFilter, o))) &&
      matchesSearch(query, f.name, f.dean_name, f.dean_title, f.vice_dean_1_name, f.vice_dean_3_name),
  );
  const visibleDepartments = departments.filter((d) => matchesSearch(query, d.name, d.program_head_name, d.faculty_id));
  const visibleRequests = (section === "issued" ? requests : history).filter(
    (r) =>
      matchesOrigin(originFilter, r.account_origin) &&
      matchesSearch(query, r.requester_name, r.requester_id, r.nama_surat, r.kode_surat, r.nomor_surat, r.status, r.lifecycle_status, formatDate(r.created_at)),
  );

  const isDummySeedAccount = (i: RegistrationRow) =>
    i.account_origin === "SEED_IMPORT" && !i.can_login && i.role !== "ADMIN";
  const dummyCount = registrations.filter(isDummySeedAccount).length;
  const loginReadyCount = registrations.filter((i) => i.can_login).length;
  const adminCount = registrations.filter((i) => i.role === "ADMIN").length;
  const visibleRegistrations = registrations.filter((i) => {
    if (accountQuickFilter === "LOGIN_READY" && !i.can_login) return false;
    if (accountQuickFilter === "DUMMY_NO_EMAIL" && !isDummySeedAccount(i)) return false;
    if (accountQuickFilter === "ADMINS" && i.role !== "ADMIN") return false;
    return (
      matchesOrigin(originFilter, i.account_origin) &&
      matchesSearch(query, i.name, i.username, i.nip_nim, i.role, i.email, i.id, i.is_active ? "aktif" : "nonaktif")
    );
  });

  const visibleDenials = denials.filter(
    (d) => matchesOrigin(originFilter, d.account_origin) && matchesSearch(query, d.name, d.user_id, d.role, d.kode_surat, d.reason, formatDate(d.created_at)),
  );
  const visibleRepeated = (overview?.repeated_requests_24h || []).filter(
    (r) => matchesOrigin(originFilter, r.account_origin) && matchesSearch(query, r.user_id, r.kode_surat, r.attempts),
  );
  const passwordAuditCount = auditEvents.filter((e) => e.action.includes("PASSWORD")).length;
  const visibleAuditEvents = auditEvents.filter((e) => {
    if (auditQuickFilter === "PASSWORD" && !e.action.includes("PASSWORD")) return false;
    if (auditQuickFilter === "ACCOUNT" && !["USER", "LECTURER"].includes(e.target_type)) return false;
    if (auditQuickFilter === "SURAT" && !["SURAT", "FACULTY", "DEPARTMENT"].includes(e.target_type)) return false;
    return matchesSearch(query, e.actor_name, e.action, e.target_type, e.target_id, e.reason, formatDate(e.created_at));
  });

  const activeSection = SECTION_NAMES[section];
  const firstName = (user?.nama || "Administrator").trim().split(/\s+/)[0];
  const originList: AccountOrigin[] = ["APP_REGISTRATION", "ADMIN_CREATED", "SEED_IMPORT", "UNKNOWN"];
  const maxOrigin = Math.max(1, ...originList.map((o) => overview?.account_origins[o] || 0));

  const renderNavBtn = (key: AdminSection, chevron = false) => (
    <button
      key={key}
      type="button"
      aria-current={section === key ? "page" : undefined}
      onClick={() => openSection(key)}
      className={`admin-nav-item rounded-2xl px-3.5 py-2.5 text-left text-sm font-semibold ${section === key ? "admin-nav-item-active" : ""}`}
    >
      <span className="admin-nav-icon">{React.createElement(SECTION_ICONS[key], { size: 17, "aria-hidden": true })}</span>
      <span className="min-w-0 flex-1 truncate">{SECTION_NAMES[key]}</span>
      {chevron && <ChevronRight size={14} className="admin-nav-chevron" aria-hidden="true" />}
    </button>
  );

  return (
    <main className="admin-dashboard min-h-screen">
      <a className="admin-skip-link" href="#admin-main-content">Lewati ke konten utama</a>
      {mobileNavOpen && (
        <button
          type="button"
          aria-label="Tutup menu navigasi"
          className="admin-mobile-backdrop"
          onClick={() => setMobileNavOpen(false)}
        />
      )}
      <div className="admin-app-frame mx-auto max-w-[1680px]">
        <div className="admin-dashboard-layout">
          <aside className={`admin-sidebar admin-glass ${mobileNavOpen ? "is-mobile-open" : ""}`}>
            <div className="admin-sidebar-brand">
              <span className="admin-brand-mark" aria-hidden="true">
                <img src="/asura-mascot.png" alt="" className="h-8 w-8 object-contain" />
              </span>
              <div className="min-w-0 flex-1">
                <strong className="block truncate text-base font-extrabold tracking-tight">ASURA</strong>
                <small className="admin-sidebar-sub">Admin Console</small>
              </div>
              <button
                type="button"
                aria-label="Tutup menu"
                onClick={() => setMobileNavOpen(false)}
                className="admin-icon-btn admin-mobile-close-btn"
              >
                <X size={17} aria-hidden="true" />
              </button>
            </div>
            <nav aria-label="Modul administrasi" className="admin-nav-groups">
              <div className="admin-nav-group">
                <p className="admin-sidebar-heading">UTAMA</p>
                <div className="admin-nav">{PRIMARY_SECTIONS.map((k) => renderNavBtn(k, false))}</div>
              </div>
              <div className="admin-nav-group">
                <p className="admin-sidebar-heading">OPERASIONAL &amp; AUDIT</p>
                <div className="admin-nav">{MANAGEMENT_SECTIONS.map((k) => renderNavBtn(k, true))}</div>
              </div>
            </nav>
            <div className="admin-sidebar-foot">
              <span className="admin-status-indicator" aria-hidden="true" />
              <div className="min-w-0">
                <strong className="block text-xs font-bold">Backend Terhubung</strong>
                <small className="block truncate">Data aktual persuratan</small>
              </div>
            </div>
          </aside>

          <div id="admin-main-content" className="admin-workspace min-w-0">
            <header className="admin-topbar admin-glass">
              <div className="flex min-w-0 flex-1 items-center gap-3">
                <button
                  type="button"
                  aria-label="Buka menu navigasi"
                  aria-expanded={mobileNavOpen}
                  onClick={() => setMobileNavOpen(true)}
                  className="admin-icon-btn admin-mobile-menu-btn"
                >
                  <Menu size={18} aria-hidden="true" />
                </button>
                <div className="min-w-0">
                  <p className="admin-eyebrow text-[0.68rem] font-extrabold uppercase tracking-[0.18em]">{activeSection}</p>
                  <h1 className="mt-0.5 truncate text-lg font-extrabold tracking-tight sm:text-2xl">Selamat datang kembali, {firstName}</h1>
                </div>
              </div>
              <div className="admin-topbar-actions">
                <button type="button" onClick={() => void loadSectionData(section)} disabled={busy} title="Muat ulang data" aria-label="Muat ulang data" className="admin-icon-btn">
                  <RefreshCw size={17} className={busy ? "animate-spin" : ""} aria-hidden="true" />
                </button>
                <div ref={profileMenuRef} className="admin-profile-menu-wrap">
                  <button
                    type="button"
                    aria-haspopup="menu"
                    aria-expanded={profileMenuOpen}
                    onClick={() => setProfileMenuOpen((prev) => !prev)}
                    title="Menu profil & akun"
                    className="admin-profile-pill"
                  >
                    <UserAvatar name={user?.nama} avatarUrl={user?.avatar_url} size="sm" />
                    <div className="hidden min-w-0 text-left sm:block">
                      <span className="block max-w-36 truncate text-xs font-bold">{user?.nama || "Administrator"}</span>
                      <span className="admin-muted block text-[0.66rem]">Admin Console</span>
                    </div>
                    <ChevronDown
                      size={14}
                      className={`admin-muted ml-0.5 shrink-0 transition-transform ${profileMenuOpen ? "rotate-180" : ""}`}
                      aria-hidden="true"
                    />
                  </button>
                  {profileMenuOpen && (
                    <div role="menu" className="admin-profile-dropdown">
                      <div className="admin-profile-dropdown-head">
                        <span className="block truncate text-xs font-extrabold">{user?.nama || "Administrator"}</span>
                        <span className="admin-muted block truncate text-[0.7rem]">{user?.email || "Administrator ASURA"}</span>
                      </div>
                      <Link
                        to="/settings"
                        role="menuitem"
                        onClick={() => setProfileMenuOpen(false)}
                        className="admin-profile-dropdown-item"
                      >
                        <Settings size={15} aria-hidden="true" />
                        <span>Pengaturan Akun</span>
                      </Link>
                      <button
                        type="button"
                        role="menuitem"
                        onClick={() => {
                          setProfileMenuOpen(false);
                          void logout();
                        }}
                        className="admin-profile-dropdown-item is-danger"
                      >
                        <LogOut size={15} aria-hidden="true" />
                        <span>Keluar</span>
                      </button>
                    </div>
                  )}
                </div>
              </div>
            </header>

            {error && <div role="alert" className="admin-alert admin-alert-error rounded-2xl p-4 text-sm"><span>{error}</span><button type="button" onClick={() => setError("")}>×</button></div>}
            {notice && <div role="status" aria-live="polite" className="admin-alert admin-alert-success rounded-2xl p-4 text-sm"><span>{notice}</span><button type="button" onClick={() => setNotice("")}>×</button></div>}

            {section === "overview" ? (
              <section aria-labelledby="admin-section-heading" className="space-y-5">
                <h2 id="admin-section-heading" className="sr-only">{activeSection}</h2>
                {overview ? (
                  <>
                    <div className="admin-bento-top">
                      <article
                        role="button"
                        tabIndex={0}
                        onClick={() => openSection("history")}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            openSection("history");
                          }
                        }}
                        className={`${CARD_CLS} admin-bento-card admin-interactive-card`}
                      >
                        <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
                          <div>
                            <div className="flex items-center gap-2">
                              <h2 className="text-lg font-extrabold tracking-tight">Aktivitas Administrasi</h2>
                              <ChevronRight size={16} className="admin-card-arrow" aria-hidden="true" />
                            </div>
                            <p className="admin-muted mt-0.5 text-xs">7 hari kalender · Diperbarui {formatDate(overview.as_of)}</p>
                          </div>
                          <div className="admin-data-key">
                            <span><i className="admin-key-chat" /> Chat</span>
                            <span><i className="admin-key-request" /> Permohonan</span>
                            <span><i className="admin-key-denial" /> Penolakan</span>
                          </div>
                        </div>
                        {overview.daily_activity.length ? (
                          <ol className="admin-activity-chart" aria-label="Grafik aktivitas harian">
                            {overview.daily_activity.map((day) => {
                              const scale = Math.max(1, ...overview.daily_activity.map((e) => e.total));
                              const label = new Intl.DateTimeFormat("id-ID", { weekday: "short", day: "numeric" }).format(new Date(`${day.date}T12:00:00`));
                              return (
                                <li key={day.date} className="admin-chart-day">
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
                      </article>

                      <article className={`${CARD_CLS} admin-bento-card flex flex-col justify-between`}>
                        <div>
                          <button
                            type="button"
                            onClick={() => openSection("registrations", { origin: "ALL", accountFilter: "ALL" })}
                            className="mb-5 flex w-full items-center justify-between gap-2 text-left cursor-pointer group"
                          >
                            <div>
                              <div className="flex items-center gap-1.5">
                                <h2 className="text-lg font-extrabold tracking-tight group-hover:text-[#b84d22] transition-colors">Distribusi Asal Akun</h2>
                                <ChevronRight size={16} className="admin-card-arrow" aria-hidden="true" />
                              </div>
                              <p className="admin-muted mt-0.5 text-xs">Klik baris untuk membuka filter akun</p>
                            </div>
                            <span className="admin-mini-badge"><UserCheck size={16} /></span>
                          </button>
                          <div className="admin-origin-bars">
                            {originList.map((o) => {
                              const count = overview.account_origins[o] || 0;
                              return (
                                <button
                                  key={o}
                                  type="button"
                                  onClick={() => openSection("registrations", { origin: o, accountFilter: "ALL" })}
                                  className="admin-origin-row-btn"
                                >
                                  <div className="mb-1.5 flex items-center justify-between gap-2 text-xs">
                                    <span className="font-semibold">{ORIGIN_NAMES[o]}</span>
                                    <strong className="tabular-nums">{count.toLocaleString("id-ID")}</strong>
                                  </div>
                                  <div className="admin-progress-track">
                                    <div className={`admin-progress-fill ${ORIGIN_BAR_TONES[o]}`} style={{ width: `${Math.max(count > 0 ? 10 : 3, Math.round((count / maxOrigin) * 100))}%` }} />
                                  </div>
                                </button>
                              );
                            })}
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() => openSection("registrations", { origin: "ALL", accountFilter: "ALL" })}
                          className="admin-muted mt-5 flex w-full items-center justify-between rounded-xl border border-white/50 bg-white/35 px-3 py-2.5 text-left text-[0.72rem] transition hover:bg-white/65 cursor-pointer"
                        >
                          <span>Kelola seluruh pengguna di menu <strong className="text-[#c2410c]">Akun terdaftar</strong></span>
                          <ChevronRight size={14} className="shrink-0 text-[#c2410c]" aria-hidden="true" />
                        </button>
                      </article>
                    </div>

                    <div className="admin-bento-bottom">
                      <div className="space-y-4">
                        <div className="admin-kpi-grid">
                          {(
                            [
                              { label: "Total Akun", count: overview.accounts_total, sub: `+${overview.accounts_new_7d} baru (7h)`, icon: Users, tone: "orange", target: "registrations" as AdminSection, origin: "ALL" as const },
                              { label: "Permohonan · 7h", count: overview.requests_7d, sub: `${overview.chat_threads_7d} sesi chat`, icon: FileText, tone: "teal", target: "history" as AdminSection },
                              { label: "Surat Terbit · 7h", count: overview.issued_7d, sub: "Bernomor resmi", icon: ScrollText, tone: "emerald", target: "issued" as AdminSection },
                              { label: "Penolakan · 7h", count: overview.eligibility_denied_7d, sub: "Syarat kelayakan", icon: ShieldAlert, tone: "rose", target: "denials" as AdminSection },
                            ]
                          ).map((s) => (
                            <button
                              key={s.label}
                              type="button"
                              onClick={() => openSection(s.target, s.origin ? { origin: s.origin, accountFilter: "ALL" } : undefined)}
                              className={`admin-glass admin-stat-card admin-stat-${s.tone} admin-interactive-card rounded-3xl p-5 text-left`}
                            >
                              <div className="admin-stat-orb" aria-hidden="true" />
                              <div className="relative z-10 flex w-full items-start justify-between gap-2">
                                <span className={`admin-stat-icon admin-stat-icon-${s.tone}`}>{React.createElement(s.icon, { size: 19 })}</span>
                                <span className="admin-stat-chip">{s.sub}</span>
                              </div>
                              <div className="relative z-10 mt-5 flex w-full items-end justify-between gap-2">
                                <div>
                                  <p className="admin-muted text-xs font-bold uppercase tracking-wide">{s.label}</p>
                                  <p className="mt-1 text-3xl font-extrabold tabular-nums">{s.count.toLocaleString("id-ID")}</p>
                                </div>
                                <ChevronRight size={16} className="admin-card-arrow mb-1 shrink-0" aria-hidden="true" />
                              </div>
                            </button>
                          ))}
                        </div>
                        <div className="grid gap-3 sm:grid-cols-2">
                          <button
                            type="button"
                            onClick={() => openSection("registrations", { origin: "APP_REGISTRATION", accountFilter: "ALL" })}
                            className="admin-glass admin-mini-kpi admin-interactive-card rounded-2xl px-4 py-3.5 text-left"
                          >
                            <span className="admin-stat-icon admin-stat-icon-amber"><UserRound size={16} /></span>
                            <div className="min-w-0 flex-1">
                              <p className="admin-muted text-xs font-semibold">Akun Baru · 7 Hari</p>
                              <p className="text-lg font-extrabold tabular-nums">{overview.accounts_new_7d.toLocaleString("id-ID")}</p>
                            </div>
                            <ChevronRight size={15} className="admin-card-arrow shrink-0" aria-hidden="true" />
                          </button>
                          <button
                            type="button"
                            onClick={() => openSection("history")}
                            className="admin-glass admin-mini-kpi admin-interactive-card rounded-2xl px-4 py-3.5 text-left"
                          >
                            <span className="admin-stat-icon admin-stat-icon-orange"><Activity size={16} /></span>
                            <div className="min-w-0 flex-1">
                              <p className="admin-muted text-xs font-semibold">Percakapan · 7 Hari</p>
                              <p className="text-lg font-extrabold tabular-nums">{overview.chat_threads_7d.toLocaleString("id-ID")}</p>
                            </div>
                            <ChevronRight size={15} className="admin-card-arrow shrink-0" aria-hidden="true" />
                          </button>
                        </div>
                      </div>

                      <article
                        role="button"
                        tabIndex={0}
                        onClick={() => openSection("history")}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            openSection("history");
                          }
                        }}
                        className={`${CARD_CLS} admin-bento-card admin-interactive-card flex flex-col justify-between`}
                      >
                        <div>
                          <div className="mb-3 flex items-start justify-between gap-2">
                            <div>
                              <div className="flex items-center gap-1.5">
                                <h2 className="text-lg font-extrabold tracking-tight">Tren Aktivitas Mingguan</h2>
                                <ChevronRight size={16} className="admin-card-arrow" aria-hidden="true" />
                              </div>
                              <p className="admin-muted mt-0.5 text-xs">Perbandingan percakapan vs permohonan surat</p>
                            </div>
                            <span className="admin-mini-badge"><TrendingUp size={16} /></span>
                          </div>
                          <div className="admin-data-key mb-2">
                            <span><i className="admin-key-chat" /> Percakapan</span>
                            <span><i className="admin-key-request" /> Permohonan</span>
                          </div>
                        </div>
                        {overview.daily_activity.length ? <ActivityTrendSpline dailyActivity={overview.daily_activity} /> : <EmptyState query="" />}
                      </article>
                    </div>

                    {visibleRepeated.length > 0 && (
                      <article className={`${CARD_CLS} admin-bento-card`}>
                        <div className="mb-3 flex items-center justify-between gap-2">
                          <h2 className="text-base font-extrabold">Pola Permohonan Berulang (24 Jam)</h2>
                          <button
                            type="button"
                            onClick={() => openSection("denials")}
                            className="inline-flex items-center gap-1 text-xs font-bold text-[#c2410c] hover:underline cursor-pointer"
                          >
                            <span>Buka Penolakan</span>
                            <ChevronRight size={14} aria-hidden="true" />
                          </button>
                        </div>
                        <TableRegion label="Pola permohonan berulang">
                          <table className="admin-table w-full border-collapse">
                            <thead><tr><th className={TH_CLS}>ID Akun</th><th className={TH_CLS}>Jenis Surat</th><th className={TH_CLS}>Percobaan</th><th className={TH_CLS}>Asal</th></tr></thead>
                            <tbody>
                              {visibleRepeated.map((i) => (
                                <tr
                                  key={`${i.user_id}-${i.kode_surat}`}
                                  className="admin-clickable-row"
                                  onClick={() => openSection("denials", { searchQuery: i.user_id })}
                                >
                                  <th className={`${TD_CLS} text-left font-semibold`}>{i.user_id}</th>
                                  <td className={TD_CLS}>{i.kode_surat}</td>
                                  <td className={TD_CLS}>{i.attempts}</td>
                                  <td className={TD_CLS}><ProvenanceBadge origin={i.account_origin} /></td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </TableRegion>
                      </article>
                    )}
                  </>
                ) : <div className={CARD_CLS}><EmptyState query="" /></div>}
              </section>
            ) : (
              <section aria-labelledby="admin-section-heading" className={`${CARD_CLS} admin-section-panel`}>
                <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
                  <div>
                    <p className="admin-eyebrow text-xs font-extrabold uppercase tracking-widest">Manajemen ASURA</p>
                    <h2 id="admin-section-heading" className="mt-1 text-xl font-extrabold">{activeSection}</h2>
                  </div>
                  <p className="admin-muted text-xs">Kelola akun, profil akademik, penandatangan, dan jejak audit.</p>
                </div>

                <SearchControls section={section} query={query} onQueryChange={setQuery} origin={originFilter} onOriginChange={setOrigin} searchLabel={SEARCH_LABELS[section] || "data"} includeOrigin={section !== "audit"} />

                {section === "signatories" && (
                  <div className="space-y-7">
                    <div>
                      <h3 className="mb-3 text-base font-extrabold">Penandatangan Fakultas</h3>
                      <div className="space-y-3">
                        {visibleSignatories.map((f) => {
                          const fl = lecturers.filter((l) => l.faculty_id === f.id && l.is_active);
                          return (
                            <form
                              key={f.id}
                              className="admin-record-card grid gap-3 rounded-2xl p-4 lg:grid-cols-[minmax(150px,1fr)_repeat(3,minmax(160px,1.2fr))_auto]"
                              onSubmit={(e) => {
                                e.preventDefault();
                                const fd = new FormData(e.currentTarget);
                                void mutate(
                                  () => api.patch(`/api/accounts/admin/faculty-signatories/${f.id}/`, { dean_id: fd.get("dean_id") || null, vice_dean_1_id: fd.get("vice_dean_1_id") || null, vice_dean_3_id: fd.get("vice_dean_3_id") || null }),
                                  `Penandatangan ${f.name} diperbarui.`,
                                );
                              }}
                            >
                              <div><p className="admin-muted text-xs font-bold uppercase">Fakultas</p><p className="mt-1 font-extrabold">{f.name}</p><div className="mt-2"><ProvenanceBadge origin={f.dean_origin} /></div></div>
                              {([["dean_id", "Dekan", f.dean_id], ["vice_dean_1_id", "Wadek I", f.vice_dean_1_id], ["vice_dean_3_id", "Wadek III", f.vice_dean_3_id]] as const).map(([field, lbl, val]) => (
                                <label key={field} className="admin-field-label text-xs font-bold uppercase">{lbl}
                                  <select name={field} defaultValue={val || ""} className={INPUT_CLS}>
                                    <option value="">Belum ditetapkan</option>
                                    {fl.map((l) => <option key={l.id} value={l.id}>{l.name}{l.title ? ` · ${l.title}` : ""}</option>)}
                                  </select>
                                </label>
                              ))}
                              <button type="submit" className="admin-button admin-button-primary self-end rounded-xl px-4 py-2.5 text-sm font-bold">Simpan</button>
                            </form>
                          );
                        })}
                        {!visibleSignatories.length && <EmptyState query={query} />}
                      </div>
                    </div>
                    <div>
                      <h3 className="mb-3 text-base font-extrabold">Ketua Program Studi</h3>
                      {visibleDepartments.length ? (
                        <div className="admin-record-grid">
                          {visibleDepartments.map((d) => (
                            <label key={d.id} className="admin-record-card block rounded-2xl p-4 text-sm font-semibold">
                              <span className="admin-muted block text-xs">{faculties.find((f) => f.id === d.faculty_id)?.name}</span>
                              <span className="mt-1 block font-bold">{d.name}</span>
                              <select
                                className={INPUT_CLS}
                                value={d.program_head_id || ""}
                                onChange={(e) => void mutate(() => api.patch(`/api/accounts/admin/department-signatories/${d.id}/`, { lecturer_id: e.target.value || null }), `Kaprodi ${d.name} diperbarui.`)}
                              >
                                <option value="">Belum ditetapkan</option>
                                {lecturers.filter((l) => l.program_id === d.id && l.is_active).map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
                              </select>
                            </label>
                          ))}
                        </div>
                      ) : <EmptyState query={query} />}
                    </div>
                  </div>
                )}

                {section === "lecturers" && (
                  <div className="admin-accordion space-y-4">
                    <details className="admin-create-panel rounded-2xl">
                      <summary className="admin-create-summary cursor-pointer rounded-2xl px-4 py-3.5 font-bold"><Plus size={18} />Tambah data dosen</summary>
                      <form
                        className="admin-create-form grid gap-3 p-4 sm:grid-cols-2 xl:grid-cols-3"
                        onSubmit={(e) => {
                          e.preventDefault();
                          const form = e.currentTarget;
                          void mutate(() => api.post("/api/accounts/admin/lecturers/", Object.fromEntries(new FormData(form).entries())), "Data dosen berhasil dibuat.", () => form.reset());
                        }}
                      >
                        <label className="admin-field-label text-xs font-bold uppercase">Nama lengkap<input name="name" className={INPUT_CLS} maxLength={255} required /></label>
                        <label className="admin-field-label text-xs font-bold uppercase">NIP<input name="nip_nim" className={INPUT_CLS} maxLength={50} required /></label>
                        <label className="admin-field-label text-xs font-bold uppercase">Email (opsional)<input name="email" type="email" className={INPUT_CLS} maxLength={254} /></label>
                        <label className="admin-field-label text-xs font-bold uppercase">Fakultas<select name="faculty_id" className={INPUT_CLS} required defaultValue=""><option value="" disabled>Pilih fakultas</option>{faculties.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}</select></label>
                        <label className="admin-field-label text-xs font-bold uppercase">Prodi<select name="department_id" className={INPUT_CLS} required defaultValue=""><option value="" disabled>Pilih prodi</option>{departments.map((d) => <option key={d.id} value={d.id}>{faculties.find((f) => f.id === d.faculty_id)?.name} · {d.name}</option>)}</select></label>
                        <label className="admin-field-label text-xs font-bold uppercase">Jabatan<input name="title" className={INPUT_CLS} maxLength={120} /></label>
                        <div className="sm:col-span-2 xl:col-span-3"><button type="submit" className="admin-button admin-button-primary inline-flex items-center gap-2 rounded-xl px-4 py-2.5 text-sm font-bold"><Plus size={16} />Buat dosen</button></div>
                      </form>
                    </details>
                    {lecturerGroups.map((f) => (
                      <details key={f.id} className="admin-accordion-item rounded-2xl" open={Boolean(query.trim())}>
                        <summary className="admin-accordion-summary rounded-2xl px-4 py-4 font-extrabold"><span>{f.name}</span><span className="admin-muted text-sm font-semibold">{f.lecturers.length} dosen</span></summary>
                        <div className="space-y-3 px-3 pb-3 pt-2">
                          {f.lecturers.map((l) => {
                            const isAdm = l.role === "ADMIN";
                            const isSelf = l.user_id === user?.id;
                            return (
                              <article key={l.id} className={`admin-record-card rounded-2xl p-4 ${l.is_active ? "" : "admin-record-inactive"}`}>
                                <div className="admin-lecturer-card-head">
                                  <div className="flex items-start gap-3">
                                    <UserAvatar name={l.name} avatarUrl={l.avatar_url} size="sm" />
                                    <div><p className="font-extrabold">{l.name}</p><p className="admin-muted mt-0.5 text-xs">{l.nip_nim || "NIP kosong"} · {l.program}{l.email ? ` · ${l.email}` : " · Belum ada email"}</p></div>
                                  </div>
                                  <div className="flex flex-wrap items-center gap-1.5">
                                    <RoleBadge role={l.role} /><ProvenanceBadge origin={l.account_origin} />
                                    <span className={`admin-state-pill ${l.is_active ? "is-active" : "is-inactive"}`}>{l.is_active ? "Aktif" : "Nonaktif"}</span>
                                  </div>
                                </div>
                                <div className="admin-lecturer-card-actions mt-4">
                                  <details className="admin-inline-edit">
                                    <summary className="admin-button admin-button-secondary cursor-pointer rounded-xl px-3 py-2 text-xs font-bold"><Pencil size={13} className="mr-1.5" />Ubah data</summary>
                                    <form
                                      className="admin-inline-edit-form mt-3 grid gap-3 sm:grid-cols-3"
                                      onSubmit={(e) => {
                                        e.preventDefault();
                                        const fd = new FormData(e.currentTarget);
                                        void mutate(() => api.patch(`/api/accounts/admin/lecturers/${l.id}/`, { name: fd.get("name"), email: fd.get("email"), title: fd.get("title") }), "Data dosen diperbarui.");
                                      }}
                                    >
                                      <label className="admin-field-label text-xs font-bold uppercase">Nama<input name="name" className={INPUT_CLS} defaultValue={l.name} required /></label>
                                      <label className="admin-field-label text-xs font-bold uppercase">Email<input name="email" type="email" className={INPUT_CLS} defaultValue={l.email} /></label>
                                      <label className="admin-field-label text-xs font-bold uppercase">Jabatan<input name="title" className={INPUT_CLS} defaultValue={l.title} /></label>
                                      <div className="flex justify-end sm:col-span-3"><button type="submit" className="admin-button admin-button-primary rounded-xl px-4 py-2 text-xs font-bold">Simpan</button></div>
                                    </form>
                                  </details>
                                  {!isSelf && (
                                    <>
                                      <button type="button" className={`admin-button inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-bold ${isAdm ? "admin-button-secondary" : "admin-button-accent-soft"}`} onClick={() => confirmRoleChange({ id: l.user_id, name: l.name, nextRole: isAdm ? "LECTURER" : "ADMIN" })}>
                                        <Crown size={14} />{isAdm ? "Cabut Admin" : "Jadikan Admin"}
                                      </button>
                                      {l.is_active ? (
                                        <button type="button" className="admin-button admin-button-secondary inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-bold" onClick={() => setPendingAction({ title: `Nonaktifkan ${l.name}?`, description: "Profil dosen dipertahankan; penugasan penandatangan dilepas.", confirmLabel: "Nonaktifkan", run: (reason) => api.delete(`/api/accounts/admin/lecturers/${l.id}/`, { data: { reason } }) })}>
                                          <UserX size={14} />Nonaktifkan
                                        </button>
                                      ) : (
                                        <button type="button" className="admin-button admin-button-secondary inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-bold" onClick={() => setPendingAction({ title: `Aktifkan ${l.name}?`, description: "Dosen dapat aktif kembali.", confirmLabel: "Aktifkan", tone: "primary", run: (reason) => api.patch(`/api/accounts/admin/lecturers/${l.id}/`, { is_active: true, reason }) })}>
                                          <UserCheck size={14} />Aktifkan
                                        </button>
                                      )}
                                      <button type="button" className="admin-button admin-button-danger inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-bold" onClick={() => confirmDeleteUser({ id: l.user_id, name: l.name })}>
                                        <Trash2 size={14} />Hapus permanen
                                      </button>
                                    </>
                                  )}
                                </div>
                              </article>
                            );
                          })}
                        </div>
                      </details>
                    ))}
                    {!lecturerGroups.length && <EmptyState query={query} />}
                  </div>
                )}

                {(section === "issued" || section === "history") && (
                  visibleRequests.length ? (
                    <TableRegion label="Daftar surat">
                      <table className="admin-table w-full border-collapse">
                        <thead><tr><th className={TH_CLS}>Tanggal</th><th className={TH_CLS}>Pemohon</th><th className={TH_CLS}>Jenis surat</th><th className={TH_CLS}>Nomor surat</th><th className={TH_CLS}>Status</th><th className={TH_CLS}>Siklus hidup</th><th className={TH_CLS}>Tindakan</th></tr></thead>
                        <tbody>
                          {visibleRequests.map((item) => (
                            <tr key={item.id}>
                              <td className={`${TD_CLS} whitespace-nowrap text-xs`}>{formatDate(item.created_at)}</td>
                              <th className={`${TD_CLS} text-left font-semibold`}><span className="block">{item.requester_name || item.requester_id || "Akun"}</span><span className="mt-1 inline-block"><ProvenanceBadge origin={item.account_origin} /></span></th>
                              <td className={TD_CLS}>{item.nama_surat} <span className="admin-muted text-xs">({item.kode_surat})</span></td>
                              <td className={TD_CLS}>{item.nomor_surat || "—"}</td>
                              <td className={`${TD_CLS} text-xs font-semibold`}>{item.status}</td>
                              <td className={TD_CLS}><span className={`admin-state-pill ${item.lifecycle_status.toLowerCase()}`}>{item.lifecycle_status}</span>{item.lifecycle_reason && <span className="admin-muted mt-1 block max-w-44 text-xs">{item.lifecycle_reason}</span>}</td>
                              <td className={TD_CLS}>
                                <div className="flex flex-wrap gap-1.5">
                                  {item.lifecycle_status === "ACTIVE" && <button type="button" className="admin-button admin-button-secondary inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-semibold" onClick={() => setPendingAction({ title: `Arsipkan ${item.nomor_surat || item.nama_surat}?`, description: "Arsip tidak menghapus riwayat surat.", confirmLabel: "Arsipkan", run: (reason) => api.patch(`/api/accounts/admin/surat/${item.id}/lifecycle/`, { action: "ARCHIVE", reason }) })}><Archive size={13} />Arsipkan</button>}
                                  {item.lifecycle_status === "ARCHIVED" && <button type="button" className="admin-button admin-button-secondary rounded-lg px-2.5 py-1.5 text-xs font-semibold" onClick={() => setPendingAction({ title: `Pulihkan ${item.nomor_surat || item.nama_surat}?`, description: "Kembalikan status surat ke aktif.", confirmLabel: "Pulihkan", tone: "primary", run: (reason) => api.patch(`/api/accounts/admin/surat/${item.id}/lifecycle/`, { action: "RESTORE", reason }) })}>Pulihkan</button>}
                                  {item.nomor_surat && item.lifecycle_status !== "VOIDED" && <button type="button" className="admin-button admin-button-danger inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-semibold" onClick={() => setPendingAction({ title: `Batalkan ${item.nomor_surat}?`, description: "Pembatalan dicatat terpisah pada siklus hidup surat.", confirmLabel: "Batalkan", run: (reason) => api.patch(`/api/accounts/admin/surat/${item.id}/lifecycle/`, { action: "VOID", reason }) })}><Ban size={13} />Batalkan</button>}
                                </div>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </TableRegion>
                  ) : <EmptyState query={query} />
                )}

                {section === "registrations" && (
                  <div className="space-y-4">
                    <div className="admin-pill-tabs" role="tablist">
                      {([["ALL", `Semua (${registrations.length})`], ["LOGIN_READY", `Bisa Login (${loginReadyCount})`], ["DUMMY_NO_EMAIL", `Dummy Tanpa Email (${dummyCount})`], ["ADMINS", `Administrator (${adminCount})`]] as const).map(([k, lbl]) => (
                        <button key={k} type="button" role="tab" aria-selected={accountQuickFilter === k} onClick={() => setAccountQuickFilter(k)} className={`admin-pill-tab ${accountQuickFilter === k ? "is-active" : ""}`}>{lbl}</button>
                      ))}
                    </div>

                    {dummyCount > 0 && (
                      <div className="admin-dummy-banner">
                        <div className="min-w-0 flex-1">
                          <p className="text-sm font-extrabold">Terdapat {dummyCount.toLocaleString("id-ID")} akun dummy seed tanpa email</p>
                          <p className="admin-muted mt-0.5 text-xs">Klik akun untuk menambahkan email/sandi agar aktif, atau bersihkan massal:</p>
                        </div>
                        <div className="flex flex-wrap gap-2">
                          <button type="button" className="admin-button admin-button-secondary inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-bold" onClick={() => confirmSeedCleanup("students_only")}><Trash2 size={14} />Bersihkan Mahasiswa Dummy</button>
                          <button type="button" className="admin-button admin-button-danger inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-bold" onClick={() => confirmSeedCleanup("all_unclaimed")}><Trash2 size={14} />Bersihkan Semua Dummy</button>
                        </div>
                      </div>
                    )}

                    <details className="admin-create-panel rounded-2xl">
                      <summary className="admin-create-summary cursor-pointer rounded-2xl px-4 py-3.5 font-bold"><Plus size={18} />Tambah akun baru (Umum / Administrator)</summary>
                      <form
                        className="admin-create-form grid gap-3 p-4 sm:grid-cols-2 lg:grid-cols-5 sm:items-end"
                        onSubmit={(e) => {
                          e.preventDefault();
                          const form = e.currentTarget;
                          const fd = new FormData(form);
                          void mutate(() => api.post("/api/accounts/admin/registrations/", { name: fd.get("name"), username: fd.get("username") || undefined, email: fd.get("email"), password: fd.get("password") || undefined, role: fd.get("role") || "GENERAL" }), "Akun baru berhasil dibuat.", () => form.reset());
                        }}
                      >
                        <label className="admin-field-label text-xs font-bold uppercase">Nama<input name="name" className={INPUT_CLS} required /></label>
                        <label className="admin-field-label text-xs font-bold uppercase">Username<input name="username" className={INPUT_CLS} placeholder="otomatis" /></label>
                        <label className="admin-field-label text-xs font-bold uppercase">Email<input name="email" type="email" className={INPUT_CLS} required /></label>
                        <label className="admin-field-label text-xs font-bold uppercase">Sandi (opsional)<input name="password" type="password" className={INPUT_CLS} minLength={6} placeholder="min. 6 karakter" /></label>
                        <div className="flex items-end gap-2">
                          <label className="admin-field-label flex-1 text-xs font-bold uppercase">Peran<select name="role" className={INPUT_CLS} defaultValue="GENERAL"><option value="GENERAL">Umum</option><option value="ADMIN">Admin</option></select></label>
                          <button type="submit" className="admin-button admin-button-primary inline-flex items-center gap-1.5 rounded-xl px-4 py-2.5 text-sm font-bold"><Plus size={16} />Buat</button>
                        </div>
                      </form>
                    </details>

                    {visibleRegistrations.length ? (
                      <TableRegion label="Akun ASURA">
                        <table className="admin-table w-full border-collapse">
                          <thead><tr><th className={TH_CLS}>Pengguna</th><th className={TH_CLS}>Peran &amp; Akses</th><th className={TH_CLS}>Email &amp; Asal</th><th className={TH_CLS}>Status</th><th className={TH_CLS}>Aksi</th></tr></thead>
                          <tbody>
                            {visibleRegistrations.map((item) => {
                              const isSelf = item.id === user?.id;
                              const isAdm = item.role === "ADMIN";
                              const fallbackRole = item.has_lecturer_profile ? "LECTURER" : item.has_student_profile ? "STUDENT" : "GENERAL";
                              return (
                                <tr key={item.id} className="admin-clickable-row" onClick={() => setEditingAccount(item)}>
                                  <th className={`${TD_CLS} text-left`}>
                                    <div className="flex items-center gap-3">
                                      <UserAvatar name={item.name} avatarUrl={item.avatar_url} size="sm" />
                                      <div className="min-w-0">
                                        <span className="block font-bold">{item.name}</span>
                                        <span className="admin-muted block text-[0.72rem]">{item.username ? `@${item.username}` : ""}{item.username && item.nip_nim ? " · " : ""}{item.nip_nim || (!item.username ? item.id : "")}</span>
                                      </div>
                                    </div>
                                  </th>
                                  <td className={TD_CLS}>
                                    <div className="flex flex-col items-start gap-1">
                                      <RoleBadge role={item.role} />
                                      <span className={`admin-login-flag ${item.can_login ? "is-ready" : "is-dummy"}`}>{item.can_login ? "Bisa login" : (item.role === "LECTURER" && item.account_origin !== "SEED_IMPORT" ? "Direktori UIN" : "Belum ada email")}</span>
                                    </div>
                                  </td>
                                  <td className={TD_CLS}>
                                    <span className="block break-all text-xs font-semibold">{item.email || "—"}</span>
                                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                                      <ProvenanceBadge origin={item.account_origin} />
                                      {item.google_linked && <span className="admin-google-tag">Google</span>}
                                      {item.campus_documents_enabled && <span className="admin-campus-tag">All Access Kampus</span>}
                                      {item.student_academic && <span className="admin-muted text-[0.68rem] font-semibold">Sem {item.student_academic.semester_aktif} · {item.student_academic.total_sks_lulus} SKS{item.student_academic.status_beasiswa_aktif ? " · Beasiswa" : ""}</span>}
                                    </div>
                                  </td>
                                  <td className={TD_CLS}><span className={`admin-state-pill ${item.is_active ? "is-active" : "is-inactive"}`}>{item.is_active ? "Aktif" : "Nonaktif"}</span></td>
                                  <td className={TD_CLS} onClick={(e) => e.stopPropagation()}>
                                    <div className="flex flex-wrap gap-1.5">
                                      <button type="button" className="admin-button admin-button-secondary inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-bold" onClick={() => setEditingAccount(item)}><Pencil size={13} />Edit</button>
                                      {!isSelf && (
                                        <>
                                          <button type="button" className={`admin-button inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-bold ${isAdm ? "admin-button-secondary" : "admin-button-accent-soft"}`} onClick={() => confirmRoleChange({ id: item.id, name: item.name, nextRole: isAdm ? fallbackRole : "ADMIN" })}>
                                            <ShieldCheck size={13} />{isAdm ? "Cabut Admin" : "Jadikan Admin"}
                                          </button>
                                          {item.is_active ? (
                                            <button type="button" className="admin-button admin-button-secondary inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-bold" onClick={() => setPendingAction({ title: `Nonaktifkan ${item.name}?`, description: "Akun tidak dapat login sementara.", confirmLabel: "Nonaktifkan", run: (reason) => api.patch(`/api/accounts/admin/users/${item.id}/`, { is_active: false, reason }) })}><UserX size={13} />Nonaktifkan</button>
                                          ) : (
                                            <button type="button" className="admin-button admin-button-secondary inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-bold" onClick={() => setPendingAction({ title: `Aktifkan ${item.name}?`, description: "Akun dapat masuk kembali.", confirmLabel: "Aktifkan", tone: "primary", run: (reason) => api.patch(`/api/accounts/admin/users/${item.id}/`, { is_active: true, reason }) })}><UserCheck size={13} />Aktifkan</button>
                                          )}
                                          <button type="button" className="admin-button admin-button-danger inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-bold" onClick={() => confirmDeleteUser({ id: item.id, name: item.name })}><Trash2 size={13} />Hapus</button>
                                        </>
                                      )}
                                    </div>
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </TableRegion>
                    ) : <EmptyState query={query} />}
                  </div>
                )}

                {section === "denials" && (
                  visibleDenials.length ? (
                    <TableRegion label="Penolakan kelayakan">
                      <table className="admin-table w-full border-collapse">
                        <thead><tr><th className={TH_CLS}>Waktu</th><th className={TH_CLS}>Pemohon</th><th className={TH_CLS}>Surat</th><th className={TH_CLS}>Alasan</th><th className={TH_CLS}>Asal</th></tr></thead>
                        <tbody>{visibleDenials.map((d) => <tr key={d.id}><td className={`${TD_CLS} whitespace-nowrap text-xs`}>{formatDate(d.created_at)}</td><th className={`${TD_CLS} text-left font-semibold`}>{d.name} · {d.role}</th><td className={TD_CLS}>{d.kode_surat}</td><td className={TD_CLS}>{d.reason}</td><td className={TD_CLS}><ProvenanceBadge origin={d.account_origin} /></td></tr>)}</tbody>
                      </table>
                    </TableRegion>
                  ) : <EmptyState query={query} />
                )}

                {section === "audit" && (
                  <div className="space-y-4">
                    <div className="admin-pill-tabs" role="tablist">
                      {([["ALL", `Semua Log (${auditEvents.length})`], ["PASSWORD", `Perubahan Sandi (${passwordAuditCount})`], ["ACCOUNT", "Akun & Peran"], ["SURAT", "Surat & Penandatangan"]] as const).map(([k, lbl]) => (
                        <button key={k} type="button" role="tab" aria-selected={auditQuickFilter === k} onClick={() => setAuditQuickFilter(k)} className={`admin-pill-tab ${auditQuickFilter === k ? "is-active" : ""}`}>{lbl}</button>
                      ))}
                    </div>
                    {visibleAuditEvents.length ? (
                      <TableRegion label="Audit admin">
                        <table className="admin-table w-full border-collapse">
                          <thead><tr><th className={TH_CLS}>Waktu</th><th className={TH_CLS}>Pelaku</th><th className={TH_CLS}>Tindakan</th><th className={TH_CLS}>Objek</th><th className={TH_CLS}>Keterangan</th></tr></thead>
                          <tbody>
                            {visibleAuditEvents.map((e) => (
                              <tr key={e.id}>
                                <td className={`${TD_CLS} whitespace-nowrap text-xs`}>{formatDate(e.created_at)}</td>
                                <th className={`${TD_CLS} text-left font-semibold`}>{e.actor_name}</th>
                                <td className={TD_CLS}><span className="block text-xs font-bold">{e.action}</span>{e.action.includes("PASSWORD") && <span className="admin-campus-tag mt-1">Sandi dirahasiakan</span>}</td>
                                <td className={`${TD_CLS} text-xs`}>{e.target_type} · {e.target_id}</td>
                                <td className={TD_CLS}>{e.reason || "—"}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </TableRegion>
                    ) : <EmptyState query={query} />}
                  </div>
                )}
              </section>
            )}
          </div>

          {editingAccount && (
            <AccountEditModal
              account={editingAccount}
              isSelf={editingAccount.id === user?.id}
              busy={busy}
              onClose={() => setEditingAccount(null)}
              onSave={(p) => saveAccountModal(editingAccount, p)}
              onRequestDelete={() => confirmDeleteUser({ id: editingAccount.id, name: editingAccount.name })}
            />
          )}
          {pendingAction && (
            <ReasonDialog action={pendingAction} busy={busy} error={error} onDismiss={() => setPendingAction(null)} onConfirm={runReasonAction} />
          )}
        </div>
      </div>
    </main>
  );
}
