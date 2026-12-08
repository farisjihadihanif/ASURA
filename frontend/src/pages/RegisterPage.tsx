import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Loader2 } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { extractErrorMessage } from "../services/api";

type RegistrationRole = "GENERAL" | "STUDENT";
type RegistrationChannel = "email" | "phone";

const inputCls =
  "w-full rounded-xl border border-[#eadfd7] bg-[#fffdfa] px-3.5 py-2.5 text-sm text-[#27211e] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d76b3e]";

export const RegisterPage: React.FC = () => {
  const { requestRegistrationOtp, verifyRegistrationOtp } = useAuth();
  const navigate = useNavigate();
  const [role, setRole] = useState<RegistrationRole>("GENERAL");
  const [channel, setChannel] = useState<RegistrationChannel>("email");
  const [name, setName] = useState("");
  const [username, setUsername] = useState("");
  const [destination, setDestination] = useState("");
  const [code, setCode] = useState("");
  const [challengeId, setChallengeId] = useState("");
  const [expiresIn, setExpiresIn] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const requestCode = async (event: React.FormEvent) => {
    event.preventDefault();
    setError("");
    setNotice("");
    setLoading(true);
    try {
      const challenge = await requestRegistrationOtp({
        role,
        channel: role === "STUDENT" ? "email" : channel,
        name: name.trim(),
        username: username.trim() || undefined,
        destination: destination.trim(),
      });
      setChallengeId(challenge.challenge_id);
      setExpiresIn(challenge.expires_in);
      setCode("");
      setNotice(challenge.message);
    } catch (requestError) {
      setError(extractErrorMessage(requestError, "Kode verifikasi belum dapat dikirim."));
    } finally {
      setLoading(false);
    }
  };

  const verifyCode = async (event: React.FormEvent) => {
    event.preventDefault();
    setError("");
    setLoading(true);
    try {
      const user = await verifyRegistrationOtp(challengeId, code.trim());
      navigate(user.role === "ADMIN" ? "/admin" : user.role === "LECTURER" ? "/approvals" : "/chat", { replace: true });
    } catch (verificationError) {
      setError(extractErrorMessage(verificationError, "Kode tidak valid atau kedaluwarsa."));
    } finally {
      setLoading(false);
    }
  };

  const setRegistrationRole = (nextRole: RegistrationRole) => {
    setRole(nextRole);
    setChannel("email");
    setChallengeId("");
    setError("");
    setNotice("");
  };

  return (
    <main className="flex min-h-screen items-center justify-center bg-[#fffdfa] p-4">
      <section className="w-full max-w-lg overflow-hidden rounded-3xl border border-[#eadfd7] bg-white shadow-lg">
        <header className="flex items-center gap-3 border-b border-[#eadfd7] bg-[#fbf5f0] p-6">
          <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-[#eadfd7] bg-white p-1.5 shadow-xs">
            <img src="/asura-mascot.png" alt="ASURA" className="h-full w-full object-contain" />
          </div>
          <div>
            <h1 className="text-lg font-extrabold tracking-tight text-[#27211e]">Daftar akun ASURA</h1>
            <p className="text-xs text-[#62564f]">Verifikasi email atau nomor HP dengan kode sekali pakai.</p>
          </div>
        </header>

        <form
          method="post"
          action={challengeId ? "/api/accounts/register/otp/verify/" : "/api/accounts/register/otp/request/"}
          onSubmit={challengeId ? verifyCode : requestCode}
          className="space-y-5 p-6"
        >
          {!challengeId && (
            <>
              <fieldset>
                <legend className="mb-2 text-sm font-bold text-[#27211e]">Jenis akun</legend>
                <div className="grid grid-cols-2 gap-3">
                  {(["GENERAL", "STUDENT"] as const).map((value) => (
                    <label
                      key={value}
                      className={`flex cursor-pointer items-start gap-2 rounded-xl border p-3 text-sm ${
                        role === value ? "border-[#d76b3e] bg-[#fff6f1]" : "border-[#eadfd7]"
                      }`}
                    >
                      <input
                        type="radio"
                        name="registration-role"
                        value={value}
                        checked={role === value}
                        onChange={() => setRegistrationRole(value)}
                        className="mt-1 accent-[#d76b3e]"
                      />
                      <span>
                        <span className="block font-semibold text-[#27211e]">{value === "GENERAL" ? "Umum" : "Mahasiswa"}</span>
                        <span className="text-xs text-[#62564f]">
                          {value === "GENERAL" ? "Email atau nomor HP" : "Email student UIN"}
                        </span>
                      </span>
                    </label>
                  ))}
                </div>
              </fieldset>

              {role === "GENERAL" && (
                <fieldset>
                  <legend className="mb-2 text-sm font-bold text-[#27211e]">Kanal verifikasi</legend>
                  <div className="flex gap-5">
                    {(["email", "phone"] as const).map((value) => (
                      <label key={value} className="flex items-center gap-2 text-sm text-[#27211e]">
                        <input
                          type="radio"
                          name="registration-channel"
                          value={value}
                          checked={channel === value}
                          onChange={() => setChannel(value)}
                          className="accent-[#d76b3e]"
                        />
                        {value === "email" ? "Email" : "Nomor HP"}
                      </label>
                    ))}
                  </div>
                </fieldset>
              )}

              <div>
                <label htmlFor="registration-name" className="mb-1.5 block text-sm font-semibold text-[#27211e]">Nama</label>
                <input
                  id="registration-name"
                  name="name"
                  className={inputCls}
                  autoComplete="name"
                  maxLength={255}
                  required
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                />
              </div>

              <div>
                <label htmlFor="registration-username" className="mb-1.5 block text-sm font-semibold text-[#27211e]">
                  Username <span className="text-xs font-normal text-[#857870]">(opsional)</span>
                </label>
                <input
                  id="registration-username"
                  name="username"
                  className={inputCls}
                  autoComplete="username"
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  maxLength={50}
                  placeholder="contoh: nama.belakang (dipakai untuk login selain email)"
                  value={username}
                  onChange={(event) => setUsername(event.target.value)}
                />
                <p className="mt-1 text-xs text-[#62564f]">
                  Kosongkan untuk dibuat otomatis. Nanti bisa diubah di Pengaturan.
                </p>
              </div>

              <div>
                <label htmlFor="registration-destination" className="mb-1.5 block text-sm font-semibold text-[#27211e]">
                  {role === "STUDENT" || channel === "email" ? "Email" : "Nomor HP"}
                </label>
                <input
                  id="registration-destination"
                  name="destination"
                  className={inputCls}
                  type={role === "STUDENT" || channel === "email" ? "email" : "tel"}
                  inputMode={role === "STUDENT" || channel === "email" ? "email" : "tel"}
                  autoComplete={role === "STUDENT" || channel === "email" ? "email" : "tel"}
                  placeholder={role === "STUDENT" ? "nama@student.uin-suka.ac.id" : channel === "phone" ? "+6281234567890" : undefined}
                  required
                  value={destination}
                  spellCheck={false}
                  autoCorrect="off"
                  autoCapitalize="none"
                  onChange={(event) => setDestination(event.target.value)}
                />
                {role === "STUDENT" && (
                  <p className="mt-1.5 text-xs leading-5 text-[#62564f]">
                    Email harus menggunakan domain persis <strong>student.uin-suka.ac.id</strong>. Verifikasi OTP otomatis membuka akses penuh fitur surat kampus ASURA.
                  </p>
                )}
              </div>
            </>
          )}

          {challengeId && (
            <>
              <div className="rounded-xl border border-[#eadfd7] bg-[#fbf5f0] p-3 text-sm text-[#27211e]">
                Kode dikirim ke tujuan yang dipilih. Masukkan kode 6 digit sebelum kedaluwarsa.
                {expiresIn > 0 && <span className="mt-1 block text-xs text-[#62564f]">Berlaku {Math.ceil(expiresIn / 60)} menit.</span>}
              </div>
              <div>
                <label htmlFor="registration-otp" className="mb-1.5 block text-sm font-semibold text-[#27211e]">Kode verifikasi</label>
                <p id="otp-hint" className="mb-2 text-sm text-[#62564f]">Masukkan kode 6 digit yang dikirim. Berlaku {Math.ceil(expiresIn / 60)} menit.</p>
                <input
                  id="registration-otp"
                  name="code"
                  className={`${inputCls} text-center text-lg tracking-[0.3em]`}
                  type="text"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  pattern="[0-9]{6}"
                  maxLength={6}
                  required
                  autoFocus
                  value={code}
                  onChange={(event) => setCode(event.target.value.replace(/\D/g, "").slice(0, 6))}
                  aria-describedby="otp-hint"
                />
                <p className="mt-1 text-xs text-[#62564f]">Kode hanya dapat digunakan satu kali.</p>
              </div>
              <button
                type="button"
                className="text-sm font-semibold text-[#a44222] underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d76b3e]"
                onClick={() => {
                  setChallengeId("");
                  setCode("");
                  setNotice("");
                  setError("");
                }}
              >
                Ubah data pendaftaran
              </button>
            </>
          )}

          {error && <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">{error}</div>}
          {notice && <div role="status" aria-live="polite" className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-900">{notice}</div>}

          <button
            type="submit"
            disabled={loading}
            className="flex w-full items-center justify-center gap-2 rounded-xl bg-[#d76b3e] py-3 text-sm font-bold text-white hover:bg-[#c35d32] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#8f3c1f] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {loading && <Loader2 aria-hidden="true" className="h-4 w-4 animate-spin" />}
            {loading ? "Memproses..." : challengeId ? "Verifikasi dan buat akun" : "Kirim kode verifikasi"}
          </button>
          <p className="text-center text-xs text-[#62564f]">
            Sudah punya akun? <Link to="/login" className="font-semibold text-[#a44222] underline">Masuk</Link>
          </p>
        </form>
      </section>
    </main>
  );
};

export default RegisterPage;
