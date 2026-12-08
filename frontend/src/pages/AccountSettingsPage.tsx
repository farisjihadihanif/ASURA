import React, { useEffect, useRef, useState } from "react";
import { ArrowLeft, Camera, CheckCircle2, Crop, GraduationCap, KeyRound, Lock, RefreshCw, Save, ShieldAlert, Trash2, X } from "lucide-react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import authService from "../services/authService";
import { extractErrorMessage } from "../services/api";
import {
  SELF_ACCOUNT_DELETE_CONFIRMATION,
  matchesDeletionConfirmation,
} from "./adminAccountActions.mjs";
import AvatarCropModal from "../components/AvatarCropModal";
import "./AccountSettingsPage.css";

function getInitials(name?: string) {
  const clean = (name || "AS").trim();
  const parts = clean.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  return clean.slice(0, 2).toUpperCase();
}

export default function AccountSettingsPage() {
  const { user, updateProfile, changePassword, deleteAccount, refreshUser } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [nama, setNama] = useState(user?.nama || "");
  const [username, setUsername] = useState(user?.username || "");
  const [email, setEmail] = useState(user?.email || "");
  const [avatarUrl, setAvatarUrl] = useState(user?.avatar_url || "");
  const [cropSource, setCropSource] = useState<File | string | null>(null);
  const [savingProfile, setSavingProfile] = useState(false);
  const [profileNotice, setProfileNotice] = useState("");
  const [profileError, setProfileError] = useState("");

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [savingPassword, setSavingPassword] = useState(false);
  const [passwordNotice, setPasswordNotice] = useState("");
  const [passwordError, setPasswordError] = useState("");

  const [dialogOpen, setDialogOpen] = useState(false);
  const [confirmation, setConfirmation] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState("");

  // State Sinkronisasi Langsung SIA UIN Sunan Kalijaga (akademik.uin-suka.ac.id)
  const [siaOpen, setSiaOpen] = useState(false);
  const [siaLoadingCaptcha, setSiaLoadingCaptcha] = useState(false);
  const [siaSyncing, setSiaSyncing] = useState(false);
  const [siaSessionId, setSiaSessionId] = useState("");
  const [siaCaptchaImg, setSiaCaptchaImg] = useState("");
  const [siaPassword, setSiaPassword] = useState("");
  const [siaCaptchaInput, setSiaCaptchaInput] = useState("");
  const [siaError, setSiaError] = useState("");
  const [siaNotice, setSiaNotice] = useState("");

  useEffect(() => {
    if (user) {
      setNama(user.nama || "");
      setUsername(user.username || "");
      setEmail(user.email || "");
      setAvatarUrl(user.avatar_url || "");
    }
  }, [user]);

  useEffect(() => {
    if (dialogOpen && !dialogRef.current?.open) dialogRef.current?.showModal();
  }, [dialogOpen]);

  const dismissDialog = () => {
    if (!deleting) dialogRef.current?.close();
  };

  const handleAvatarFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (!/^image\/(png|jpe?g|webp)$/i.test(file.type)) {
      setProfileError("Pilih file gambar berformat JPG, PNG, atau WebP.");
      return;
    }
    if (file.size > 5 * 1024 * 1024) {
      setProfileError("Ukuran file gambar maksimal 5 MB.");
      return;
    }
    setProfileError("");
    setCropSource(file);
  };

  const handleSaveProfile = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSavingProfile(true);
    setProfileError("");
    setProfileNotice("");
    try {
      await updateProfile({
        nama: nama.trim(),
        username: username.trim(),
        email: email.trim(),
        avatar_url: avatarUrl,
      });
      setProfileNotice("Profil berhasil diperbarui.");
    } catch (saveErr) {
      setProfileError(extractErrorMessage(saveErr, "Perubahan profil gagal disimpan."));
    } finally {
      setSavingProfile(false);
    }
  };

  const handleChangePassword = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setPasswordError("");
    setPasswordNotice("");
    const cleanNew = newPassword.trim();
    const cleanConfirm = confirmPassword.trim();
    if (cleanNew.length < 6) {
      setPasswordError("Kata sandi baru minimal 6 karakter.");
      return;
    }
    if (cleanNew !== cleanConfirm) {
      setPasswordError("Konfirmasi kata sandi baru tidak cocok.");
      return;
    }
    setSavingPassword(true);
    try {
      const res = await changePassword({
        current_password: user?.has_password ? currentPassword : "",
        new_password: cleanNew,
        confirm_password: cleanConfirm,
      });
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setPasswordNotice(res.message || "Kata sandi berhasil diperbarui.");
    } catch (pwdErr) {
      setPasswordError(extractErrorMessage(pwdErr, "Kata sandi belum berhasil diperbarui."));
    } finally {
      setSavingPassword(false);
    }
  };

  const handleDelete = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!matchesDeletionConfirmation(confirmation, SELF_ACCOUNT_DELETE_CONFIRMATION)) return;
    setDeleting(true);
    setError("");
    try {
      await deleteAccount(SELF_ACCOUNT_DELETE_CONFIRMATION);
      navigate("/login", { replace: true });
    } catch (deleteError) {
      setError(extractErrorMessage(deleteError, "Akun belum dihapus. Coba lagi."));
    } finally {
      setDeleting(false);
    }
  };

  const loadSiaCaptcha = async () => {
    setSiaLoadingCaptcha(true);
    setSiaError("");
    setSiaCaptchaInput("");
    try {
      const challenge = await authService.requestSiaCaptcha();
      setSiaSessionId(challenge.sia_session_id);
      setSiaCaptchaImg(challenge.captcha_image_data_uri);
    } catch (siaErr) {
      setSiaError(
        extractErrorMessage(
          siaErr,
          "Gagal memuat CAPTCHA dari akademik.uin-suka.ac.id. Coba muat ulang.",
        ),
      );
    } finally {
      setSiaLoadingCaptcha(false);
    }
  };

  const handleOpenSiaSync = () => {
    setSiaOpen(true);
    setSiaNotice("");
    setSiaError("");
    setSiaPassword("");
    setSiaCaptchaInput("");
    void loadSiaCaptcha();
  };

  // Dibuka dari pop-up rekomendasi di halaman chat (/settings?sia=1): langsung tampilkan form sinkronisasi SIA.
  const autoOpenSia = searchParams.get("sia") === "1" && user?.role === "STUDENT";
  useEffect(() => {
    if (autoOpenSia) handleOpenSiaSync();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoOpenSia]);

  const handleSubmitSiaSync = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!siaSessionId || !siaPassword || !siaCaptchaInput.trim()) return;
    setSiaSyncing(true);
    setSiaError("");
    setSiaNotice("");
    try {
      const res = await authService.syncSiaAcademicData({
        sia_session_id: siaSessionId,
        password: siaPassword,
        captcha: siaCaptchaInput.trim(),
      });
      setSiaPassword("");
      setSiaCaptchaInput("");
      setSiaOpen(false);
      setSiaNotice(res.message || "Data akademik berhasil disinkronkan dari SIA UIN Sunan Kalijaga.");
      await refreshUser();
    } catch (syncErr) {
      setSiaError(
        extractErrorMessage(
          syncErr,
          "Sinkronisasi SIA gagal. Periksa kata sandi SIA dan kode CAPTCHA.",
        ),
      );
      setSiaCaptchaInput("");
      void loadSiaCaptcha();
    } finally {
      setSiaSyncing(false);
    }
  };

  return (
    <main className="account-settings min-h-screen px-4 py-8 sm:px-8">
      <div className="account-settings-shell mx-auto max-w-4xl">
        <Link
          to={user?.role === "ADMIN" ? "/admin" : user?.role === "LECTURER" ? "/approvals" : "/chat"}
          className="account-settings-back"
        >
          <ArrowLeft size={17} aria-hidden="true" />
          Kembali
        </Link>

        <header className="account-settings-card account-settings-header mt-5">
          <p className="account-settings-eyebrow">PENGATURAN AKUN · ASURA</p>
          <h1>Pengaturan Profil</h1>
          <p className="account-settings-muted">
            Perbarui nama, email, foto profil, dan kelola akses akun ASURA Anda.
          </p>
        </header>

        <section className="account-settings-card mt-5" aria-labelledby="account-identity-heading">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 id="account-identity-heading">Edit Profil</h2>
              <p className="account-settings-muted">
                Perubahan langsung diterapkan pada tampilan dashboard, sidebar, dan sesi Anda.
              </p>
            </div>
            <span className="account-settings-role-pill">{user?.role || "USER"}</span>
          </div>

          <form className="mt-6 space-y-5" onSubmit={(event) => void handleSaveProfile(event)}>
            <div className="account-settings-avatar-row">
              {avatarUrl ? (
                <img src={avatarUrl} alt={nama || "Foto profil"} className="account-settings-avatar-img" />
              ) : (
                <div className="account-settings-avatar-fallback" aria-hidden="true">
                  {getInitials(nama || user?.nama)}
                </div>
              )}
              <div className="min-w-0 flex-1 space-y-2">
                <p className="text-sm font-bold text-[#27211e]">Foto Profil</p>
                <p className="text-xs text-[#73675f]">
                  Format JPG, PNG, atau WebP. Setelah dipilih, geser & zoom pada pratinjau sebelum disimpan.
                </p>
                <div className="flex flex-wrap gap-2 pt-1">
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept="image/png,image/jpeg,image/webp"
                    className="hidden"
                    onChange={handleAvatarFileChange}
                  />
                  <button
                    type="button"
                    className="account-settings-secondary-button"
                    onClick={() => fileInputRef.current?.click()}
                  >
                    <Camera size={15} aria-hidden="true" />
                    Unggah foto
                  </button>
                  {avatarUrl && (
                    <>
                      <button
                        type="button"
                        className="account-settings-secondary-button"
                        onClick={() => setCropSource(avatarUrl)}
                      >
                        <Crop size={15} aria-hidden="true" />
                        Sesuaikan
                      </button>
                      <button
                        type="button"
                        className="account-settings-secondary-button"
                        onClick={() => setAvatarUrl("")}
                      >
                        <X size={15} aria-hidden="true" />
                        Hapus foto
                      </button>
                    </>
                  )}
                </div>
              </div>
            </div>

            <div className="grid gap-4 sm:grid-cols-3">
              <label className="account-settings-label-block">
                <span>Nama lengkap</span>
                <input
                  type="text"
                  className="account-settings-input"
                  value={nama}
                  onChange={(event) => setNama(event.target.value)}
                  maxLength={255}
                  required
                />
              </label>

              <label className="account-settings-label-block">
                <span>Username (untuk login)</span>
                <input
                  type="text"
                  className="account-settings-input"
                  value={username}
                  onChange={(event) => setUsername(event.target.value)}
                  maxLength={50}
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  placeholder="contoh: nama.belakang"
                />
              </label>

              <label className="account-settings-label-block">
                <span>Email (untuk login / profil)</span>
                <input
                  type="email"
                  className="account-settings-input"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  maxLength={254}
                  placeholder="nama@domain.com"
                />
              </label>
            </div>

            {user?.nip_nim && (
              <p className="text-xs text-[#73675f]">
                NIM / NIP terdaftar: <strong className="text-[#27211e]">{user.nip_nim}</strong>
              </p>
            )}

            {profileError && (
              <p className="account-settings-error" role="alert">{profileError}</p>
            )}
            {profileNotice && (
              <p className="account-settings-success" role="status">
                <CheckCircle2 size={16} aria-hidden="true" />
                {profileNotice}
              </p>
            )}

            <div className="flex justify-end">
              <button
                type="submit"
                className="account-settings-primary-button"
                disabled={savingProfile || !nama.trim()}
              >
                <Save size={16} aria-hidden="true" />
                {savingProfile ? "Menyimpan..." : "Simpan perubahan"}
              </button>
            </div>
          </form>
        </section>



        {user?.role === "STUDENT" && user?.profile?.nim && (
          <section className="account-settings-card mt-5" aria-labelledby="account-academic-heading">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-start gap-3">
                <div className="account-settings-password-mark" aria-hidden="true">
                  <GraduationCap size={19} />
                </div>
                <div>
                  <h2 id="account-academic-heading">Status Akademik Mahasiswa</h2>
                  <p className="account-settings-muted">
                    Data ini digunakan ASURA untuk memverifikasi kelayakan pengajuan surat kampus secara otomatis.
                  </p>
                </div>
              </div>
              <span className="account-settings-role-pill">
                {user.profile.status_akademik || "AKTIF"}
              </span>
            </div>

            {user.profile.sia_synced === false && (
              <div className="mt-4 rounded-2xl border border-amber-300/60 bg-amber-50/80 px-4 py-3 text-xs leading-relaxed text-[#574c46]">
                <strong className="text-[#27211e]">Data perkiraan ASURA.</strong> Angka di bawah belum diambil dari SIA.
                Klik <em>Sinkronkan Data SIA</em> agar semester, IPK, UKT, dan beasiswa sesuai data asli.
              </div>
            )}

            <dl className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              <div className="rounded-2xl border border-[#d76b3e]/15 bg-white/70 px-4 py-3">
                <dt className="text-[0.68rem] font-bold uppercase tracking-wider text-[#76685f]">NIM · Prodi</dt>
                <dd className="mt-1 text-sm font-bold text-[#27211e]">
                  {user.profile.nim} · {user.profile.prodi || "—"}
                </dd>
              </div>
              <div className="rounded-2xl border border-[#d76b3e]/15 bg-white/70 px-4 py-3">
                <dt className="text-[0.68rem] font-bold uppercase tracking-wider text-[#76685f]">Semester · SKS Lulus</dt>
                <dd className="mt-1 text-sm font-bold text-[#27211e]">
                  Semester {user.profile.semester_aktif ?? "—"} · {user.profile.total_sks_lulus ?? 0} SKS
                </dd>
              </div>
              <div className="rounded-2xl border border-[#d76b3e]/15 bg-white/70 px-4 py-3">
                <dt className="text-[0.68rem] font-bold uppercase tracking-wider text-[#76685f]">IPK · Status UKT</dt>
                <dd className="mt-1 text-sm font-bold text-[#27211e]">
                  IPK {(user.profile.ipk_kumulatif ?? 0).toFixed(2)} · UKT {user.profile.status_pembayaran_ukt || "LUNAS"}
                </dd>
              </div>
              <div className="rounded-2xl border border-[#d76b3e]/15 bg-white/70 px-4 py-3">
                <dt className="text-[0.68rem] font-bold uppercase tracking-wider text-[#76685f]">Status Beasiswa</dt>
                <dd className="mt-1 text-sm font-bold text-[#27211e]">
                  {user.profile.status_beasiswa_aktif
                    ? `Aktif (${user.profile.nama_beasiswa_aktif || "Penerima Beasiswa"})`
                    : "Tidak sedang menerima beasiswa"}
                </dd>
              </div>
              <div className="rounded-2xl border border-[#d76b3e]/15 bg-white/70 px-4 py-3">
                <dt className="text-[0.68rem] font-bold uppercase tracking-wider text-[#76685f]">KRS Skripsi / TA</dt>
                <dd className="mt-1 text-sm font-bold text-[#27211e]">
                  {user.profile.status_krs_skripsi ? "Sudah memprogram KRS Skripsi" : "Belum memprogram KRS Skripsi"}
                </dd>
              </div>
              <div className="rounded-2xl border border-[#d76b3e]/15 bg-white/70 px-4 py-3">
                <dt className="text-[0.68rem] font-bold uppercase tracking-wider text-[#76685f]">Etik &amp; Disiplin</dt>
                <dd className="mt-1 text-sm font-bold text-[#27211e]">
                  {user.profile.catatan_pelanggaran_etik || user.profile.status_disiplin_kampus === false
                    ? "Ada catatan etik/disiplin"
                    : "Baik (bebas pelanggaran)"}
                </dd>
              </div>
            </dl>

            {siaNotice && (
              <p className="account-settings-success mt-4" role="status">
                <CheckCircle2 size={16} aria-hidden="true" />
                {siaNotice}
              </p>
            )}

            <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-[#d76b3e]/15 pt-4">
              <p className="text-xs text-[#73675f] max-w-xl">
                Data SKS, IPK, semester, KRS aktif, UKT, dan beasiswa dapat ditarik langsung secara real-time dari{" "}
                <strong className="text-[#27211e]">akademik.uin-suka.ac.id</strong>.
              </p>
              {!siaOpen ? (
                <button
                  type="button"
                  className="account-settings-primary-button"
                  onClick={handleOpenSiaSync}
                >
                  <RefreshCw size={15} aria-hidden="true" />
                  Sinkronkan Data SIA
                </button>
              ) : (
                <button
                  type="button"
                  className="account-settings-secondary-button"
                  onClick={() => {
                    setSiaOpen(false);
                    setSiaPassword("");
                    setSiaCaptchaInput("");
                    setSiaError("");
                  }}
                >
                  <X size={15} aria-hidden="true" />
                  Tutup Form SIA
                </button>
              )}
            </div>

            {siaOpen && (
              <form
                className="mt-4 rounded-2xl border border-[#d76b3e]/25 bg-white/85 p-4 sm:p-5 space-y-4"
                onSubmit={(event) => void handleSubmitSiaSync(event)}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-sm font-bold text-[#27211e]">
                      Sinkronisasi Langsung SIA UIN Sunan Kalijaga
                    </p>
                    <p className="text-xs text-[#73675f] mt-0.5">
                      NIM akun Anda: <strong className="text-[#27211e]">{user.profile.nim}</strong>
                    </p>
                  </div>
                </div>

                <div className="grid gap-4 sm:grid-cols-2">
                  <label className="account-settings-label-block">
                    <span>Kata Sandi SIA (akademik.uin-suka.ac.id)</span>
                    <input
                      type="password"
                      className="account-settings-input"
                      value={siaPassword}
                      onChange={(event) => setSiaPassword(event.target.value)}
                      autoComplete="off"
                      placeholder="Masukkan kata sandi SIA Anda"
                      required
                    />
                  </label>

                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-bold text-[#27211e]">Kode CAPTCHA SIA</span>
                      <button
                        type="button"
                        onClick={() => void loadSiaCaptcha()}
                        disabled={siaLoadingCaptcha || siaSyncing}
                        className="inline-flex items-center gap-1 text-xs font-semibold text-[#d76b3e] hover:underline cursor-pointer disabled:opacity-50"
                      >
                        <RefreshCw size={12} className={siaLoadingCaptcha ? "animate-spin" : ""} />
                        Muat ulang
                      </button>
                    </div>
                    <div className="flex items-center gap-3">
                      <div className="h-11 min-w-[130px] rounded-xl border border-[#eadfd7] bg-[#fbf5f0] flex items-center justify-center overflow-hidden px-2">
                        {siaLoadingCaptcha ? (
                          <span className="text-[11px] text-[#73675f]">Memuat...</span>
                        ) : siaCaptchaImg ? (
                          <img
                            src={siaCaptchaImg}
                            alt="CAPTCHA SIA UIN Sunan Kalijaga"
                            className="h-9 w-auto object-contain"
                          />
                        ) : (
                          <span className="text-[11px] text-rose-600">Gagal muat</span>
                        )}
                      </div>
                      <input
                        type="text"
                        inputMode="numeric"
                        className="account-settings-input flex-1"
                        value={siaCaptchaInput}
                        onChange={(event) => setSiaCaptchaInput(event.target.value)}
                        autoComplete="off"
                        placeholder="Ketik angka"
                        maxLength={10}
                        required
                      />
                    </div>
                  </div>
                </div>

                <p className="text-[11px] text-[#73675f] inline-flex items-start gap-1.5">
                  <Lock size={13} className="shrink-0 mt-0.5" aria-hidden="true" />
                  <span>
                    Kata sandi SIA hanya digunakan sekali di memori untuk menarik KHS, KRS, UKT, dan status beasiswa, lalu sesi SIA langsung di-logout. Kata sandi tidak pernah disimpan.
                  </span>
                </p>

                {siaError && (
                  <p className="account-settings-error" role="alert">{siaError}</p>
                )}

                <div className="flex justify-end">
                  <button
                    type="submit"
                    className="account-settings-primary-button"
                    disabled={siaSyncing || siaLoadingCaptcha || !siaSessionId || !siaPassword || !siaCaptchaInput.trim()}
                  >
                    <RefreshCw size={15} className={siaSyncing ? "animate-spin" : ""} aria-hidden="true" />
                    {siaSyncing ? "Menarik data dari SIA..." : "Sinkronkan Sekarang"}
                  </button>
                </div>
              </form>
            )}
          </section>
        )}

        <section className="account-settings-card mt-5" aria-labelledby="account-password-heading">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-start gap-3">
              <div className="account-settings-password-mark" aria-hidden="true">
                <KeyRound size={19} />
              </div>
              <div>
                <h2 id="account-password-heading">
                  {user?.has_password ? "Ganti Kata Sandi" : "Buat Kata Sandi Akun"}
                </h2>
                <p className="account-settings-muted">
                  {user?.has_password
                    ? "Ubah kata sandi akun Anda secara mandiri. Riwayat waktu perubahan dicatat untuk keamanan tanpa menampilkan sandi baru Anda kepada administrator."
                    : "Akun Anda belum memiliki kata sandi (daftar via OTP/Google). Buat kata sandi agar bisa masuk langsung memakai email atau username."}
                </p>
              </div>
            </div>
          </div>

          <form className="mt-5 space-y-4" onSubmit={(event) => void handleChangePassword(event)}>
            {user?.has_password && (
              <label className="account-settings-label-block">
                <span>Kata sandi saat ini</span>
                <input
                  type="password"
                  className="account-settings-input"
                  value={currentPassword}
                  onChange={(event) => setCurrentPassword(event.target.value)}
                  autoComplete="current-password"
                  placeholder="Masukkan kata sandi saat ini"
                  required
                />
              </label>
            )}

            <div className="grid gap-4 sm:grid-cols-2">
              <label className="account-settings-label-block">
                <span>Kata sandi baru</span>
                <input
                  type="password"
                  className="account-settings-input"
                  value={newPassword}
                  onChange={(event) => setNewPassword(event.target.value)}
                  autoComplete="new-password"
                  minLength={6}
                  maxLength={128}
                  placeholder="Minimal 6 karakter"
                  required
                />
              </label>

              <label className="account-settings-label-block">
                <span>Ulangi kata sandi baru</span>
                <input
                  type="password"
                  className="account-settings-input"
                  value={confirmPassword}
                  onChange={(event) => setConfirmPassword(event.target.value)}
                  autoComplete="new-password"
                  minLength={6}
                  maxLength={128}
                  placeholder="Ketik ulang kata sandi baru"
                  required
                />
              </label>
            </div>

            {passwordError && (
              <p className="account-settings-error" role="alert">{passwordError}</p>
            )}
            {passwordNotice && (
              <p className="account-settings-success" role="status">
                <CheckCircle2 size={16} aria-hidden="true" />
                {passwordNotice}
              </p>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="text-xs text-[#73675f] inline-flex items-center gap-1.5">
                <Lock size={13} aria-hidden="true" />
                Kata sandi dienkripsi (PBKDF2) dan tidak dapat dilihat oleh siapa pun termasuk admin.
              </p>
              <button
                type="submit"
                className="account-settings-primary-button"
                disabled={savingPassword || newPassword.trim().length < 6 || !confirmPassword.trim()}
              >
                <KeyRound size={15} aria-hidden="true" />
                {savingPassword
                  ? "Menyimpan..."
                  : user?.has_password
                    ? "Perbarui kata sandi"
                    : "Simpan kata sandi"}
              </button>
            </div>
          </form>
        </section>

        <section className="account-settings-card account-settings-danger mt-5" aria-labelledby="account-delete-heading">
          <div className="account-settings-danger-mark"><ShieldAlert size={20} aria-hidden="true" /></div>
          <div className="min-w-0 flex-1">
            <h2 id="account-delete-heading">Hapus akun saya</h2>
            <p className="account-settings-muted">
              Menghapus akun akan mengakhiri akses dan menghapus profil serta riwayat percakapan pribadi.
              Tindakan ini tidak dapat dibatalkan.
            </p>
            <ul className="account-settings-retention">
              <li>Surat yang sudah disetujui/terbit dan jejak audit tetap disimpan untuk keperluan administrasi, lalu dilepas dari akun.</li>
              <li>Dokumen resmi yang dipertahankan dapat tetap memuat nama atau identitas yang tercetak.</li>
              <li>Isi draf yang belum terbit akan dihapus dari ASURA; catatan status/audit terkait tetap tersimpan tanpa tautan akun.</li>
              {user?.role === "ADMIN" && <li>Penghapusan ditolak jika Anda adalah satu-satunya admin aktif.</li>}
            </ul>
            {error && <p className="account-settings-error mt-4" role="alert">{error}</p>}
            <button
              type="button"
              className="account-settings-delete-button mt-5"
              onClick={() => {
                setConfirmation("");
                setError("");
                setDialogOpen(true);
              }}
            >
              <Trash2 size={17} aria-hidden="true" />
              Hapus akun saya
            </button>
          </div>
        </section>
      </div>

      <dialog
        ref={dialogRef}
        className="account-settings-dialog"
        aria-labelledby="account-delete-dialog-title"
        onClose={() => {
          setDialogOpen(false);
          setConfirmation("");
        }}
      >
        <form className="account-settings-dialog-content" onSubmit={(event) => void handleDelete(event)}>
          <p className="account-settings-eyebrow">KONFIRMASI PENGHAPUSAN</p>
          <h2 id="account-delete-dialog-title">Hapus akun secara permanen?</h2>
          <p className="account-settings-muted">
            Ketik <strong>{SELF_ACCOUNT_DELETE_CONFIRMATION}</strong> untuk menghapus akun ini.
          </p>
          <label htmlFor="account-delete-confirmation" className="account-settings-label">
            Frasa konfirmasi
          </label>
          <input
            id="account-delete-confirmation"
            className="account-settings-input"
            value={confirmation}
            onChange={(event) => setConfirmation(event.target.value)}
            autoComplete="off"
            aria-describedby="account-delete-confirmation-hint"
            required
          />
          <p id="account-delete-confirmation-hint" className="account-settings-muted account-settings-hint">
            Penghapusan akun menghapus sesi dan data profil. Surat resmi tetap tunduk pada retensi administrasi.
          </p>
          {error && <p className="account-settings-error" role="alert">{error}</p>}
          <div className="account-settings-dialog-actions">
            <button type="button" className="account-settings-secondary-button" onClick={dismissDialog} autoFocus>
              Batal
            </button>
            <button
              type="submit"
              className="account-settings-delete-button"
              disabled={deleting || !matchesDeletionConfirmation(confirmation, SELF_ACCOUNT_DELETE_CONFIRMATION)}
            >
              {deleting ? "Menghapus..." : "Hapus permanen"}
            </button>
          </div>
        </form>
      </dialog>

      {cropSource && (
        <AvatarCropModal
          source={cropSource}
          onCancel={() => setCropSource(null)}
          onConfirm={(croppedDataUrl) => {
            setAvatarUrl(croppedDataUrl);
            setCropSource(null);
          }}
        />
      )}
    </main>
  );
}
