import React, { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { KeyRound, Loader2 } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { extractErrorMessage } from "../services/api";

interface PendingGoogleOtp {
  challengeId: string;
  email: string;
  role: string;
  expiresIn: number;
}

const GoogleCallbackPage: React.FC = () => {
  const { completeGoogleLogin, verifyRegistrationOtp } = useAuth();
  const navigate = useNavigate();
  const started = useRef(false);
  const [error, setError] = useState("");
  const [otpPending, setOtpPending] = useState<PendingGoogleOtp | null>(null);
  const [otpCode, setOtpCode] = useState("");
  const [verifyingOtp, setVerifyingOtp] = useState(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;

    const hashParams = new URLSearchParams(window.location.hash.slice(1));
    const otpChallenge = hashParams.get("otp_challenge");
    if (otpChallenge) {
      const email = hashParams.get("email") || "";
      const role = hashParams.get("role") || "GENERAL";
      const expiresIn = Number(hashParams.get("expires_in") || "300");
      window.history.replaceState(null, "", window.location.pathname);
      setOtpPending({
        challengeId: otpChallenge,
        email,
        role,
        expiresIn: Number.isFinite(expiresIn) && expiresIn > 0 ? expiresIn : 300,
      });
      return;
    }

    void completeGoogleLogin()
      .then((user) =>
        navigate(
          user.role === "ADMIN" ? "/admin" : user.role === "LECTURER" ? "/approvals" : "/chat",
          { replace: true },
        ),
      )
      .catch((reason: unknown) => {
        setError(reason instanceof Error ? reason.message : "Masuk dengan Google gagal.");
      });
  }, [completeGoogleLogin, navigate]);

  const handleVerifyGoogleOtp = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!otpPending) return;
    setError("");
    setVerifyingOtp(true);
    try {
      const user = await verifyRegistrationOtp(otpPending.challengeId, otpCode.trim());
      navigate(
        user.role === "ADMIN" ? "/admin" : user.role === "LECTURER" ? "/approvals" : "/chat",
        { replace: true },
      );
    } catch (verifyErr) {
      setError(extractErrorMessage(verifyErr, "Kode OTP tidak valid atau sudah kedaluwarsa."));
    } finally {
      setVerifyingOtp(false);
    }
  };

  if (otpPending) {
    const isUinStudent = otpPending.role === "STUDENT";
    return (
      <main className="min-h-screen flex items-center justify-center bg-[#fffdfa] p-4">
        <section className="w-full max-w-md overflow-hidden rounded-3xl border border-[#eadfd7] bg-white shadow-lg">
          <header className="flex items-center gap-3 border-b border-[#eadfd7] bg-[#fbf5f0] p-6">
            <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-[#eadfd7] bg-white p-1.5 shadow-xs">
              <img src="/asura-mascot.png" alt="ASURA" className="h-full w-full object-contain" />
            </div>
            <div>
              <h1 className="text-lg font-extrabold tracking-tight text-[#27211e]">
                Verifikasi OTP Akun Google
              </h1>
              <p className="text-xs text-[#62564f]">
                {isUinStudent
                  ? "Terdeteksi mahasiswa UIN — OTP membuka akses penuh surat kampus & custom."
                  : "Akun umum — OTP mengaktifkan akun dengan akses surat custom."}
              </p>
            </div>
          </header>

          <form onSubmit={(e) => void handleVerifyGoogleOtp(e)} className="space-y-4 p-6">
            <div className="rounded-xl border border-[#eadfd7] bg-[#fbf5f0] p-3.5 text-xs leading-relaxed text-[#27211e]">
              Kode verifikasi 6 digit telah dikirim ke{" "}
              <strong className="break-all">{otpPending.email}</strong>. Berlaku{" "}
              {Math.ceil(otpPending.expiresIn / 60)} menit.
            </div>

            <div>
              <label htmlFor="google-otp-input" className="mb-1.5 block text-xs font-bold text-[#27211e]">
                Kode OTP 6 Digit
              </label>
              <input
                id="google-otp-input"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                pattern="[0-9]{6}"
                maxLength={6}
                required
                autoFocus
                value={otpCode}
                onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
                placeholder="000000"
                className="w-full rounded-xl border border-[#eadfd7] bg-[#fffdfa] px-3.5 py-3 text-center text-xl font-bold tracking-[0.35em] text-[#27211e] focus:border-[#d76b3e] focus:outline-none"
              />
            </div>

            {error && (
              <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-700">
                {error}
              </div>
            )}

            <button
              type="submit"
              disabled={verifyingOtp || otpCode.length !== 6}
              className="flex w-full items-center justify-center gap-2 rounded-xl bg-[#d76b3e] py-3 text-sm font-bold text-white hover:bg-[#c35d32] transition cursor-pointer disabled:opacity-50"
            >
              {verifyingOtp ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <KeyRound className="h-4 w-4" />
              )}
              <span>{verifyingOtp ? "Memverifikasi..." : "Verifikasi & Masuk ASURA"}</span>
            </button>

            <p className="text-center text-xs text-[#857870]">
              <a href="/login" className="font-bold underline hover:text-[#d76b3e]">
                Kembali ke halaman masuk
              </a>
            </p>
          </form>
        </section>
      </main>
    );
  }

  return (
    <main className="min-h-screen flex items-center justify-center bg-[#fffdfa] p-4">
      <div className="w-full max-w-sm rounded-2xl border border-[#eadfd7] bg-white p-6 text-center">
        {error ? (
          <>
            <h1 className="font-bold text-[#27211e]">Tidak dapat masuk</h1>
            <p role="alert" className="mt-2 text-sm text-rose-700">{error}</p>
            <a href="/login" className="mt-4 inline-block text-sm font-bold text-[#d76b3e] underline">
              Kembali ke halaman masuk
            </a>
          </>
        ) : (
          <div role="status" className="flex items-center justify-center gap-2 text-sm text-[#857870]">
            <Loader2 className="h-4 w-4 animate-spin" />
            Memverifikasi akun Google...
          </div>
        )}
      </div>
    </main>
  );
};

export default GoogleCallbackPage;
