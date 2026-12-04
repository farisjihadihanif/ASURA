import React, { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Loader2 } from "lucide-react";
import { useAuth } from "../context/AuthContext";

const GoogleCallbackPage: React.FC = () => {
  const { completeGoogleLogin } = useAuth();
  const navigate = useNavigate();
  const started = useRef(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    void completeGoogleLogin()
      .then((user) => navigate(
        user.role === "ADMIN" ? "/admin" : user.role === "LECTURER" ? "/approvals" : "/chat",
        { replace: true },
      ))
      .catch((reason: unknown) => {
        setError(reason instanceof Error ? reason.message : "Masuk dengan Google gagal.");
      });
  }, [completeGoogleLogin, navigate]);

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
