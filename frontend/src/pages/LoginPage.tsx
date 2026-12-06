import React, { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  Lock,
  User as UserIcon,
  ArrowRight,
  Loader2,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { extractErrorMessage } from "../services/api";
import authService from "../services/authService";

export const LoginPage: React.FC = () => {
  const { login } = useAuth();
  const navigate = useNavigate();

  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [sessionNotice, setSessionNotice] = useState("");
  useEffect(() => {
    try {
      const n = sessionStorage.getItem("asura_session_notice");
      if (n) {
        setSessionNotice(n);
        sessionStorage.removeItem("asura_session_notice");
      }
    } catch {
      // abaikan
    }
  }, []);
  const { switchAccount } = useAuth();
  const recent = authService.getSavedAccounts();

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const loggedUser = await login(identifier.trim(), password);
      navigate(loggedUser.role === "ADMIN" ? "/admin" : loggedUser.role === "LECTURER" ? "/approvals" : "/chat", { replace: true });
    } catch (err) {
      setError(
        extractErrorMessage(err, "Email/username atau kata sandi tidak valid."),
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#fffdfa] flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white rounded-3xl shadow-lg border border-[#eadfd7] overflow-hidden">
        <div className="bg-[#fbf5f0] border-b border-[#eadfd7] p-6">
          <div className="flex items-center gap-3">
            <div className="w-11 h-11 rounded-2xl bg-white border border-[#eadfd7] flex items-center justify-center p-1.5 shadow-xs">
              <img src="/asura-mascot.png" alt="ASURA" className="w-full h-full object-contain" />
            </div>
            <div>
              <h1 className="text-lg font-extrabold tracking-tight text-[#27211e]">
                ASURA
              </h1>
              <p className="text-xs text-[#857870]">
                Asisten Persuratan Resmi Akademik
              </p>
            </div>
          </div>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="p-6 space-y-4">
          {sessionNotice && (
            <div role="alert" className="rounded-xl border border-[#f0c9b5] bg-[#fdf1ea] px-4 py-3 text-xs font-semibold text-[#b4532a]">
              {sessionNotice}
            </div>
          )}
          {recent.length > 0 && (
            <div>
              <p className="text-[11px] font-bold uppercase tracking-wider text-[#857870] mb-2">Akun tersimpan (klik untuk langsung masuk)</p>
              <div className="flex flex-wrap gap-2">
                {recent.map((a) => (
                  <button
                    key={a.id}
                    type="button"
                    onClick={() => void switchAccount(a.id)}
                    className="px-3 py-1.5 rounded-full border border-[#eadfd7] bg-[#fbf5f0] text-xs font-semibold text-[#27211e] hover:border-[#d76b3e] cursor-pointer"
                  >
                    {a.nama} <span className="text-[#857870] font-medium">({a.user.email || (a.user.username ? `@${a.user.username}` : a.user.role)})</span>
                  </button>
                ))}
              </div>
            </div>
          )}
          <div>
            <label htmlFor="login-identifier" className="block text-xs font-bold text-[#27211e] mb-1.5">
              Email atau Username
            </label>
            <div className="relative">
              <UserIcon className="w-4 h-4 text-[#857870] absolute left-3.5 top-3" />
              <input
                id="login-identifier"
                name="username"
                type="text"
                required
                autoComplete="username"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={identifier}
                onChange={(e) => setIdentifier(e.target.value)}
                placeholder="nama@email.com atau username"
                className="w-full pl-10 pr-3.5 py-2.5 text-sm rounded-xl border border-[#eadfd7] bg-[#fffdfa] text-[#27211e] focus:outline-none focus:border-[#d76b3e]"
              />
            </div>
          </div>

          <div>
            <label htmlFor="login-password" className="block text-xs font-bold text-[#27211e] mb-1.5">
              Kata Sandi
            </label>
            <div className="relative">
              <Lock className="w-4 h-4 text-[#857870] absolute left-3.5 top-3" />
              <input
                id="login-password"
                name="password"
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Masukkan kata sandi"
                className="w-full pl-10 pr-3.5 py-2.5 text-sm rounded-xl border border-[#eadfd7] bg-[#fffdfa] text-[#27211e] focus:outline-none focus:border-[#d76b3e]"
              />
            </div>
          </div>

          {error && (
            <div role="alert" className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-700">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full py-2.5 px-4 rounded-xl bg-[#d76b3e] hover:bg-[#c35d32] text-white text-sm font-bold flex items-center justify-center gap-2 transition cursor-pointer disabled:opacity-60"
          >
            {loading ? (
              <Loader2 className="w-4 h-4 animate-spin" />
            ) : (
              <>
                <span>Masuk ke ASURA</span>
                <ArrowRight className="w-4 h-4" />
              </>
            )}
          </button>

          <div className="flex items-center gap-3 text-[10px] font-semibold uppercase tracking-wider text-[#a99c93]">
            <span className="h-px flex-1 bg-[#eadfd7]" />
            atau
            <span className="h-px flex-1 bg-[#eadfd7]" />
          </div>
          <a
            href={authService.getGoogleLoginUrl()}
            className="w-full min-h-11 px-4 rounded-xl border border-[#d8cec7] bg-white hover:bg-[#fbf5f0] text-sm font-bold text-[#27211e] flex items-center justify-center gap-2 transition"
          >
            <span aria-hidden="true" className="text-base font-extrabold text-[#4285f4]">G</span>
            Masuk dengan Google
          </a>

          <p className="text-center text-xs text-[#857870]">
            Belum punya akun?{" "}
            <Link to="/register" className="font-bold underline hover:text-[#d76b3e]">
              Daftar
            </Link>
          </p>

        </form>
      </div>
    </div>
  );
};

export default LoginPage;
