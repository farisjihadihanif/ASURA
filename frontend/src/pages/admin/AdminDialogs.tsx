import React, { useEffect, useRef, useState } from "react";
import { Camera, Crop, Trash2, X } from "lucide-react";
import { matchesDeletionConfirmation } from "../adminAccountActions.mjs";
import { INPUT_CLS } from "./types";
import AvatarCropModal from "../../components/AvatarCropModal";
import type { ReasonAction, RegistrationRow, StudentAcademicUpdate } from "./types";
import { UserAvatar } from "./AdminWidgets";

export function ReasonDialog({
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
  const ref = useRef<HTMLDialogElement>(null);
  const [confirmation, setConfirmation] = useState("");
  useEffect(() => { ref.current?.showModal(); }, []);

  return (
    <dialog ref={ref} className="admin-dialog" aria-labelledby="admin-dialog-title" onClose={onDismiss}>
      <form
        className="admin-dialog-content"
        onSubmit={async (e) => {
          e.preventDefault();
          const reason = String(new FormData(e.currentTarget).get("reason") || "").trim();
          const trimmed = confirmation.trim();
          if (!action.confirmationPhrase || matchesDeletionConfirmation(trimmed, action.confirmationPhrase)) {
            if (await onConfirm(reason, trimmed)) ref.current?.close();
          }
        }}
      >
        <p className="admin-eyebrow text-xs font-bold uppercase tracking-[0.16em]">Konfirmasi tindakan</p>
        <h2 id="admin-dialog-title" className="mt-2 text-xl font-extrabold">{action.title}</h2>
        <p className="admin-muted mt-2 text-sm">{action.description}</p>
        <label className="admin-field-label mt-5 block text-sm font-semibold">
          Alasan untuk jejak audit
          <textarea
            name="reason"
            className={`${INPUT_CLS} min-h-24 resize-y`}
            minLength={5}
            maxLength={500}
            required
            autoFocus={!action.confirmationPhrase}
            placeholder="Minimal 5 karakter untuk log audit admin"
          />
        </label>
        {action.confirmationPhrase && (
          <label className="admin-field-label mt-4 block text-sm font-semibold">
            Ketik <span className="font-extrabold text-rose-700">{action.confirmationPhrase}</span> untuk melanjutkan
            <input
              className={INPUT_CLS}
              autoComplete="off"
              value={confirmation}
              onChange={(e) => setConfirmation(e.target.value)}
              required
            />
          </label>
        )}
        {error && <p role="alert" className="admin-alert admin-alert-error mt-3 rounded-xl p-3 text-sm">{error}</p>}
        <div className="mt-6 flex flex-wrap justify-end gap-2.5">
          <button type="button" autoFocus={Boolean(action.confirmationPhrase)} className="admin-button admin-button-secondary rounded-xl px-4 py-2.5 text-sm font-semibold" onClick={() => ref.current?.close()}>
            Batal
          </button>
          <button
            type="submit"
            className={`admin-button ${action.tone === "primary" ? "admin-button-primary" : "admin-button-danger"} rounded-xl px-4 py-2.5 text-sm font-semibold`}
            disabled={busy || Boolean(action.confirmationPhrase && !matchesDeletionConfirmation(confirmation, action.confirmationPhrase))}
          >
            {busy ? "Memproses..." : action.confirmLabel}
          </button>
        </div>
      </form>
    </dialog>
  );
}

export interface AccountSavePayload {
  name: string;
  username: string;
  email: string;
  role?: string;
  avatar_url: string;
  password?: string;
  student_email_verified?: boolean;
  student_academic?: StudentAcademicUpdate;
  reason?: string;
}

export function AccountEditModal({
  account,
  isSelf,
  busy,
  onClose,
  onSave,
  onRequestDelete,
}: {
  account: RegistrationRow;
  isSelf: boolean;
  busy: boolean;
  onClose: () => void;
  onSave: (payload: AccountSavePayload) => Promise<boolean>;
  onRequestDelete: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const sa = account.student_academic;

  const [name, setName] = useState(account.name);
  const [username, setUsername] = useState(account.username || "");
  const [email, setEmail] = useState(account.email || "");
  const [role, setRole] = useState(account.role);
  const [avatarUrl, setAvatarUrl] = useState(account.avatar_url || "");
  const [cropSource, setCropSource] = useState<File | string | null>(null);
  const [password, setPassword] = useState("");
  const [studentVerified, setStudentVerified] = useState(Boolean(account.student_email_verified));
  const [academic, setAcademic] = useState<StudentAcademicUpdate>({
    status_akademik: sa?.status_akademik || "AKTIF",
    status_pembayaran_ukt: sa?.status_pembayaran_ukt || "LUNAS",
    semester_aktif: sa?.semester_aktif ?? 7,
    total_sks_lulus: sa?.total_sks_lulus ?? 114,
    ipk_kumulatif: sa?.ipk_kumulatif ?? 3.7,
    status_beasiswa_aktif: Boolean(sa?.status_beasiswa_aktif),
    nama_beasiswa_aktif: sa?.nama_beasiswa_aktif || "",
    status_krs_skripsi: Boolean(sa?.status_krs_skripsi),
    catatan_pelanggaran_etik: Boolean(sa?.catatan_pelanggaran_etik),
    status_disiplin_kampus: sa ? Boolean(sa.status_disiplin_kampus) : true,
  });
  const [reason, setReason] = useState("");
  const [localError, setLocalError] = useState("");

  useEffect(() => { ref.current?.showModal(); }, []);

  const handleFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (!/^image\/(png|jpe?g|webp)$/i.test(file.type)) return setLocalError("Hanya gambar JPG, PNG, atau WebP yang didukung.");
    if (file.size > 5 * 1024 * 1024) return setLocalError("Ukuran gambar maksimal 5 MB.");
    setLocalError("");
    setCropSource(file);
  };

  return (
    <>
    <dialog ref={ref} className="admin-dialog admin-dialog-wide" aria-labelledby="edit-acc-title" onClose={onClose}>
      <form
        className="admin-dialog-content space-y-4"
        onSubmit={async (e) => {
          e.preventDefault();
          setLocalError("");
          if (password.trim() && password.trim().length < 6) return setLocalError("Kata sandi baru minimal 6 karakter.");
          const ok = await onSave({
            name: name.trim(),
            username: username.trim(),
            email: email.trim(),
            role: isSelf ? undefined : role,
            avatar_url: avatarUrl,
            password: password.trim() || undefined,
            student_email_verified: role === "STUDENT" ? studentVerified : undefined,
            student_academic:
              role === "STUDENT" && sa
                ? { ...academic, nama_beasiswa_aktif: academic.status_beasiswa_aktif ? academic.nama_beasiswa_aktif.trim() : "" }
                : undefined,
            reason: reason.trim() || undefined,
          });
          if (ok) ref.current?.close();
        }}
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <p className="admin-eyebrow text-xs font-bold uppercase tracking-[0.16em]">Kelola Akun Pengguna</p>
            <h2 id="edit-acc-title" className="mt-1 text-xl font-extrabold">{account.name}</h2>
            <p className="admin-muted mt-0.5 text-xs">ID: {account.id}{account.nip_nim ? ` · NIM/NIP: ${account.nip_nim}` : ""}</p>
          </div>
          <button type="button" aria-label="Tutup dialog" className="admin-icon-btn" onClick={() => ref.current?.close()}>
            <X size={16} aria-hidden="true" />
          </button>
        </div>

        <div className="admin-edit-avatar-box">
          <UserAvatar name={name} avatarUrl={avatarUrl} />
          <div className="min-w-0 flex-1">
            <p className="text-xs font-bold">Foto Profil</p>
            <div className="mt-2 flex flex-wrap gap-2">
              <input ref={fileRef} type="file" accept="image/png,image/jpeg,image/webp" className="hidden" onChange={handleFile} />
              <button type="button" className="admin-button admin-button-secondary inline-flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-xs font-semibold" onClick={() => fileRef.current?.click()}>
                <Camera size={14} />Ganti foto
              </button>
              {avatarUrl && (
                <>
                  <button type="button" className="admin-button admin-button-secondary inline-flex items-center gap-1 rounded-xl px-3 py-1.5 text-xs font-semibold" onClick={() => setCropSource(avatarUrl)}>
                    <Crop size={14} />Sesuaikan
                  </button>
                  <button type="button" className="admin-button admin-button-secondary inline-flex items-center gap-1 rounded-xl px-3 py-1.5 text-xs font-semibold" onClick={() => setAvatarUrl("")}>
                    <X size={14} />Hapus foto
                  </button>
                </>
              )}
            </div>
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="admin-field-label text-xs font-bold uppercase tracking-wide">
            Nama Lengkap
            <input className={INPUT_CLS} value={name} onChange={(e) => setName(e.target.value)} maxLength={255} required />
          </label>
          <label className="admin-field-label text-xs font-bold uppercase tracking-wide">
            Username (login)
            <input className={INPUT_CLS} value={username} onChange={(e) => setUsername(e.target.value)} maxLength={50} autoCapitalize="none" spellCheck={false} placeholder="otomatis jika kosong" />
          </label>
          <label className="admin-field-label text-xs font-bold uppercase tracking-wide sm:col-span-2">
            Email Aktif (wajib untuk login email/username &amp; Google)
            <input type="email" className={INPUT_CLS} value={email} onChange={(e) => setEmail(e.target.value)} maxLength={254} placeholder="nama@student.uin-suka.ac.id / gmail.com" />
          </label>
          <label className="admin-field-label text-xs font-bold uppercase tracking-wide">
            Peran / Hak Akses
            <select className={INPUT_CLS} value={role} onChange={(e) => setRole(e.target.value)} disabled={isSelf}>
              <option value="ADMIN">ADMIN (Administrator Penuh)</option>
              <option value="LECTURER">LECTURER (Dosen)</option>
              <option value="STUDENT">STUDENT (Mahasiswa)</option>
              <option value="GENERAL">GENERAL (Pengguna Umum)</option>
            </select>
          </label>
          <label className="admin-field-label text-xs font-bold uppercase tracking-wide">
            Setel Kata Sandi Baru (Opsional)
            <input type="password" className={INPUT_CLS} value={password} onChange={(e) => setPassword(e.target.value)} minLength={6} maxLength={128} placeholder="Kosongkan jika tidak diubah" autoComplete="new-password" />
          </label>
        </div>

        {role === "STUDENT" && (
          <div className="space-y-3 rounded-2xl border border-[#d76b3e]/25 bg-white/45 p-4">
            <p className="text-xs font-extrabold uppercase tracking-wider text-[#b84d22]">Data Akademik &amp; Syarat Surat Kampus</p>
            <label className="flex items-center gap-2 text-xs font-bold">
              <input type="checkbox" checked={studentVerified} onChange={(e) => setStudentVerified(e.target.checked)} className="h-4 w-4 accent-[#d76b3e]" />
              <span>Aktifkan All Access Surat Kampus (mahasiswa terverifikasi)</span>
            </label>
            {sa && (
              <>
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  <label className="admin-field-label text-[0.7rem] font-bold uppercase">Status Akademik
                    <select className={INPUT_CLS} value={academic.status_akademik} onChange={(e) => setAcademic({ ...academic, status_akademik: e.target.value })}>
                      <option value="AKTIF">AKTIF</option><option value="CUTI">CUTI</option><option value="NON-AKTIF">NON-AKTIF</option><option value="LULUS">LULUS</option>
                    </select>
                  </label>
                  <label className="admin-field-label text-[0.7rem] font-bold uppercase">Status UKT
                    <select className={INPUT_CLS} value={academic.status_pembayaran_ukt} onChange={(e) => setAcademic({ ...academic, status_pembayaran_ukt: e.target.value })}>
                      <option value="LUNAS">LUNAS</option><option value="BELUM_LUNAS">BELUM_LUNAS</option>
                    </select>
                  </label>
                  <label className="admin-field-label text-[0.7rem] font-bold uppercase">Semester
                    <input type="number" min={1} max={14} className={INPUT_CLS} value={academic.semester_aktif} onChange={(e) => setAcademic({ ...academic, semester_aktif: Number(e.target.value) || 1 })} />
                  </label>
                  <label className="admin-field-label text-[0.7rem] font-bold uppercase">SKS Lulus (HT ≥ 138)
                    <input type="number" min={0} max={200} className={INPUT_CLS} value={academic.total_sks_lulus} onChange={(e) => setAcademic({ ...academic, total_sks_lulus: Number(e.target.value) || 0 })} />
                  </label>
                  <label className="admin-field-label text-[0.7rem] font-bold uppercase">IPK
                    <input type="number" step="0.01" min={0} max={4} className={INPUT_CLS} value={academic.ipk_kumulatif} onChange={(e) => setAcademic({ ...academic, ipk_kumulatif: Number(e.target.value) || 0 })} />
                  </label>
                  <label className="admin-field-label text-[0.7rem] font-bold uppercase">Nama Beasiswa
                    <input type="text" className={INPUT_CLS} value={academic.nama_beasiswa_aktif} disabled={!academic.status_beasiswa_aktif} onChange={(e) => setAcademic({ ...academic, nama_beasiswa_aktif: e.target.value })} placeholder="Jika penerima aktif" />
                  </label>
                </div>
                <div className="grid gap-2 pt-1 sm:grid-cols-2">
                  <label className="flex items-center gap-2 text-xs font-semibold">
                    <input type="checkbox" checked={academic.status_beasiswa_aktif} onChange={(e) => setAcademic({ ...academic, status_beasiswa_aktif: e.target.checked })} className="h-4 w-4 accent-[#d76b3e]" />
                    <span>Penerima beasiswa aktif (blokir SK-TB &amp; SR-BEA)</span>
                  </label>
                  <label className="flex items-center gap-2 text-xs font-semibold">
                    <input type="checkbox" checked={academic.status_krs_skripsi} onChange={(e) => setAcademic({ ...academic, status_krs_skripsi: e.target.checked })} className="h-4 w-4 accent-[#d76b3e]" />
                    <span>Sudah memprogram KRS Skripsi/TA (SI-PTA)</span>
                  </label>
                  <label className="flex items-center gap-2 text-xs font-semibold">
                    <input type="checkbox" checked={academic.catatan_pelanggaran_etik} onChange={(e) => setAcademic({ ...academic, catatan_pelanggaran_etik: e.target.checked })} className="h-4 w-4 accent-rose-600" />
                    <span>Ada catatan pelanggaran etik</span>
                  </label>
                  <label className="flex items-center gap-2 text-xs font-semibold">
                    <input type="checkbox" checked={academic.status_disiplin_kampus} onChange={(e) => setAcademic({ ...academic, status_disiplin_kampus: e.target.checked })} className="h-4 w-4 accent-[#d76b3e]" />
                    <span>Status disiplin kampus baik</span>
                  </label>
                </div>
              </>
            )}
          </div>
        )}

        <label className="admin-field-label text-xs font-bold uppercase tracking-wide">
          Catatan Perubahan (Opsional)
          <input className={INPUT_CLS} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} placeholder="Misal: Pembaruan data akademik / pengangkatan admin" />
        </label>

        {localError && <p role="alert" className="admin-alert admin-alert-error rounded-xl p-3 text-xs">{localError}</p>}

        <div className="flex flex-wrap items-center justify-between gap-2.5 border-t border-black/10 pt-4">
          {!isSelf ? (
            <button type="button" className="admin-button admin-button-danger inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-bold" onClick={() => { ref.current?.close(); onRequestDelete(); }}>
              <Trash2 size={14} />Hapus Permanen
            </button>
          ) : (
            <span className="admin-muted text-xs">Akun Anda yang sedang aktif</span>
          )}
          <div className="flex flex-wrap gap-2">
            <button type="button" className="admin-button admin-button-secondary rounded-xl px-4 py-2 text-sm font-semibold" onClick={() => ref.current?.close()}>Batal</button>
            <button type="submit" disabled={busy || !name.trim()} className="admin-button admin-button-primary rounded-xl px-5 py-2 text-sm font-bold">
              {busy ? "Menyimpan..." : "Simpan Perubahan"}
            </button>
          </div>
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
    </>
  );
}
