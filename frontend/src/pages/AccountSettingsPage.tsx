import React, { useEffect, useRef, useState } from "react";
import { ArrowLeft, ShieldAlert, Trash2 } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { extractErrorMessage } from "../services/api";
import {
  SELF_ACCOUNT_DELETE_CONFIRMATION,
  matchesDeletionConfirmation,
} from "./adminAccountActions.mjs";
import "./AccountSettingsPage.css";

export default function AccountSettingsPage() {
  const { user, deleteAccount } = useAuth();
  const navigate = useNavigate();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [confirmation, setConfirmation] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (dialogOpen && !dialogRef.current?.open) dialogRef.current?.showModal();
  }, [dialogOpen]);

  const dismissDialog = () => {
    if (!deleting) dialogRef.current?.close();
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

  return (
    <main className="account-settings min-h-screen px-4 py-8 sm:px-8">
      <div className="account-settings-shell mx-auto max-w-4xl">
        <Link to={user?.role === "ADMIN" ? "/admin" : user?.role === "LECTURER" ? "/approvals" : "/chat"} className="account-settings-back">
          <ArrowLeft size={17} aria-hidden="true" />
          Kembali
        </Link>
        <header className="account-settings-card account-settings-header mt-5">
          <p className="account-settings-eyebrow">PENGATURAN AKUN</p>
          <h1>Pengaturan</h1>
          <p className="account-settings-muted">Kelola akses dan data akun ASURA Anda.</p>
        </header>

        <section className="account-settings-card mt-5" aria-labelledby="account-identity-heading">
          <h2 id="account-identity-heading">Identitas akun</h2>
          <dl className="account-settings-identity">
            <div><dt>Nama</dt><dd>{user?.nama || "—"}</dd></div>
            <div><dt>Email</dt><dd>{user?.email || "Tidak ditautkan"}</dd></div>
            <div><dt>Peran</dt><dd>{user?.role || "—"}</dd></div>
          </dl>
        </section>

        <section className="account-settings-card account-settings-danger mt-5" aria-labelledby="account-delete-heading">
          <div className="account-settings-danger-mark"><ShieldAlert size={20} aria-hidden="true" /></div>
          <div className="min-w-0 flex-1">
            <h2 id="account-delete-heading">Hapus akun</h2>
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
            <button type="button" className="account-settings-delete-button mt-5" onClick={() => {
              setConfirmation("");
              setError("");
              setDialogOpen(true);
            }}>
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
    </main>
  );
}
