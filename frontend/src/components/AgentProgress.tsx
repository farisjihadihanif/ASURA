import { useEffect, useState } from "react";

const CHAT_STEPS = [
  "Membaca permintaanmu",
  "Memeriksa data akademik",
  "Memilih jenis surat yang tepat",
  "Menyusun jawaban",
];

const ISSUE_STEPS = [
  "Menyusun draf surat",
  "Menentukan penandatangan",
  "Membuat nomor surat dan QR verifikasi",
  "Menerbitkan PDF",
];

interface AgentProgressProps {
  mode?: "chat" | "issue";
}

/** Indikator "ASURA sedang bekerja": mengganti langkah tiap beberapa detik agar pengguna tahu agen masih memproses. */
export default function AgentProgress({ mode = "chat" }: AgentProgressProps) {
  const steps = mode === "issue" ? ISSUE_STEPS : CHAT_STEPS;
  const [index, setIndex] = useState(0);

  useEffect(() => {
    setIndex(0);
    const timer = window.setInterval(() => {
      setIndex((prev) => Math.min(prev + 1, steps.length - 1));
    }, 2600);
    return () => window.clearInterval(timer);
  }, [steps]);

  return (
    <div
      className="flex items-start gap-3 justify-start"
      role="status"
      aria-live="polite"
    >
      <div className="w-8 h-8 rounded-xl bg-[#fbf5f0] border border-[#eadfd7] flex items-center justify-center shrink-0 mt-0.5 p-1 overflow-hidden">
        <img
          src="/asura-mascot.png"
          alt="ASURA"
          className="w-full h-full object-contain"
        />
      </div>
      <div className="pt-1 text-xs sm:text-sm text-[#574c46]">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-[#27211e]">
            ASURA sedang bekerja
          </span>
          <span className="inline-flex items-center gap-1" aria-hidden="true">
            {[0, 1, 2].map((i) => (
              <span
                key={i}
                className="w-1.5 h-1.5 rounded-full bg-[#d76b3e] animate-bounce"
                style={{ animationDelay: `${i * 150}ms` }}
              />
            ))}
          </span>
        </div>
        <p className="text-[#857870] mt-0.5">{steps[index]}...</p>
      </div>
    </div>
  );
}
