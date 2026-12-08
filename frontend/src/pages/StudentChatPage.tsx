import RichMessageText from "../components/RichMessageText";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  Send,
  Copy,
  Check,
  Paperclip,
  Menu,
  CheckCircle2,
  Loader2,
  FileCheck2,
  GraduationCap,
  PanelLeftOpen,
  ShieldAlert,
  X,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import authService from "../services/authService";
import suratService from "../services/suratService";
import { extractErrorMessage } from "../services/api";
import StudentSidebar from "../components/StudentSidebar";
import NotificationBell from "../components/NotificationBell";
import SuratActionCard from "../components/SuratActionCard";
import PdfPreviewModal from "../components/PdfPreviewModal";
import AgentProgress from "../components/AgentProgress";

const ACADEMIC_TITLES = new Set([
  "dr", "drs", "dra", "ir", "prof", "h", "hj", "kh", "ust", "ustadz", "ustadzah", "apt", "ns",
]);

/** Ambil nama panggilan yang wajar: lewati gelar di depan (Dr., Ir., Prof., H., dst) dan gelar di belakang koma. */
function displayFirstName(fullName: string): string {
  const base = (fullName || "").split(",")[0].trim();
  const parts = base.split(/\s+/).filter(Boolean);
  const first = parts.find((p) => !ACADEMIC_TITLES.has(p.replace(/\./g, "").toLowerCase()));
  return first || parts[0] || "";
}

import type {
  ChatActionOption,
  ChatMessageItem,
  ChatThreadItem,
  NotificationItem,
  SuratRequestDetail,
  SuratType,
} from "../types";
const SUBMIT_TRIGGER_PHRASES = new Set([
  "terbitkan",
  "terbitkan surat",
  "terbitkan ulang",
  "buat dan terbitkan surat",
  "buat & terbitkan surat",
  "buat surat",
  "buat surat custom",
  "ajukan",
  "ajukan surat",
  "ajukan ulang",
  "ajukan sekarang",
  "lanjut",
  "submit",
]);
const formatMessageTime = (msg: { created_at?: string; timestamp?: string }) => {
  if (msg.created_at) {
    const d = new Date(msg.created_at);
    if (!Number.isNaN(d.getTime())) {
      return d.toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit", hour12: false }).replace(".", ":");
    }
  }
  return (msg.timestamp || "").replace(".", ":");
};

const copyTextToClipboard = async (text: string): Promise<boolean> => {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return ok;
    } catch {
      return false;
    }
  }
};

const MessageMeta: React.FC<{ text: string; time: string; align: "left" | "right" }> = ({ text, time, align }) => {
  const [copied, setCopied] = useState(false);
  const onCopy = async () => {
    if (await copyTextToClipboard(text)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    }
  };
  return (
    <div className={`mt-1 flex items-center gap-2 text-[10px] text-[#a89b92] ${align === "right" ? "justify-end" : "justify-start"}`}>
      {time && <span>{time}</span>}
      <button
        type="button"
        onClick={() => void onCopy()}
        title="Salin teks"
        aria-label="Salin teks"
        className="inline-flex items-center gap-1 hover:text-[#d76b3e] transition cursor-pointer"
      >
        {copied ? <Check className="w-3 h-3" /> : <Copy className="w-3 h-3" />}
        <span>{copied ? "Tersalin" : "Salin"}</span>
      </button>
    </div>
  );
};

export const StudentChatPage: React.FC = () => {
  const { user, logout, refreshUser } = useAuth();
  const canRequestCampusDocs = Boolean(
    user?.role === "STUDENT" && user.campus_documents_enabled,
  );
  const { threadId } = useParams<{ threadId?: string }>();
  const navigate = useNavigate();
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [sidebarWidth, setSidebarWidth] = useState<number>(() => {
    try {
      const saved = Number(localStorage.getItem("asura_sidebar_width"));
      return Number.isFinite(saved) && saved >= 200 && saved <= 420
        ? saved
        : 270;
    } catch {
      return 270;
    }
  });
  const [resizingSidebar, setResizingSidebar] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [suratTypes, setSuratTypes] = useState<SuratType[]>([]);
  const [threads, setThreads] = useState<ChatThreadItem[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string | undefined>(
    threadId,
  );
  const [threadTitle, setThreadTitle] = useState<string>(
    "Permohonan Surat Baru",
  );
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [detectedIntent, setDetectedIntent] = useState<string | null>(null);
  const [collectedSlots, setCollectedSlots] = useState<Record<string, unknown>>(
    {},
  );
  const [isReadyToDraft, setIsReadyToDraft] = useState<boolean>(false);
  const [actionOptions, setActionOptions] = useState<ChatActionOption[]>([]);
  const [latestRequest, setLatestRequest] = useState<SuratRequestDetail | null>(
    null,
  );
  const [inputText, setInputText] = useState("");
  const [attachments, setAttachments] = useState<File[]>([]);
  const [sending, setSending] = useState(false);
  const [loadingThread, setLoadingThread] = useState(false);
  const [submittingRequest, setSubmittingRequest] = useState(false);
  const [persistentError, setPersistentError] = useState("");
  const [previewPdfId, setPreviewPdfId] = useState<number | null>(null);
  const [campusPopupMessage, setCampusPopupMessage] = useState<string | null>(null);
  const [siaPopupOpen, setSiaPopupOpen] = useState(false);
  const [siaFormOpen, setSiaFormOpen] = useState(false);
  const [siaSessionId, setSiaSessionId] = useState("");
  const [siaCaptchaImg, setSiaCaptchaImg] = useState("");
  const [siaPassword, setSiaPassword] = useState("");
  const [siaCaptchaInput, setSiaCaptchaInput] = useState("");
  const [siaLoadingCaptcha, setSiaLoadingCaptcha] = useState(false);
  const [siaSyncing, setSiaSyncing] = useState(false);
  const [siaError, setSiaError] = useState("");
  const [siaDone, setSiaDone] = useState("");
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const pollInFlightRef = useRef(false);
  const isCampusIntent = Boolean(
    detectedIntent && !detectedIntent.toUpperCase().startsWith("CUSTOM"),
  );
  const canSubmitNow = Boolean(
    isReadyToDraft &&
    detectedIntent &&
    (canRequestCampusDocs || !isCampusIntent) &&
    (!latestRequest ||
      latestRequest.kode_surat !== detectedIntent ||
      ["FAILED", "REJECTED"].includes(latestRequest.status)),
  );

  // Tampilkan pop-up otomatis sekali per sesi bagi akun email umum (non-kampus)
  useEffect(() => {
    if (!user || user.role !== "GENERAL" || canRequestCampusDocs) return;
    try {
      const key = `asura_general_campus_popup_${user.id || "guest"}`;
      if (!sessionStorage.getItem(key)) {
        sessionStorage.setItem(key, "1");
        setCampusPopupMessage(
          "Akun dengan email umum tidak dapat menggunakan fitur surat resmi kampus. Fitur surat kampus hanya diperuntukkan bagi mahasiswa UIN Sunan Kalijaga Yogyakarta (@student.uin-suka.ac.id). Anda tetap dapat membuat Surat Umum (ASURA Created) langsung lewat chat tanpa katalog.",
        );
      }
    } catch {
      setCampusPopupMessage(
        "Akun dengan email umum tidak dapat menggunakan fitur surat resmi kampus. Fitur surat kampus hanya diperuntukkan bagi mahasiswa UIN Sunan Kalijaga Yogyakarta (@student.uin-suka.ac.id).",
      );
    }
  }, [user, canRequestCampusDocs]);

  // Mahasiswa kampus yang datanya belum disinkronkan dari SIA: tawarkan sinkronisasi sekali per sesi.
  const needsSiaSync = Boolean(
    user?.role === "STUDENT" &&
      canRequestCampusDocs &&
      user.profile &&
      user.profile.sia_synced === false,
  );
  useEffect(() => {
    if (!user || !needsSiaSync) return;
    try {
      const key = `asura_sia_sync_popup_${user.id || "guest"}`;
      if (!sessionStorage.getItem(key)) {
        sessionStorage.setItem(key, "1");
        setSiaPopupOpen(true);
      }
    } catch {
      setSiaPopupOpen(true);
    }
  }, [user, needsSiaSync]);

  const loadSiaCaptcha = async () => {
    setSiaLoadingCaptcha(true);
    setSiaError("");
    setSiaCaptchaInput("");
    try {
      const c = await authService.requestSiaCaptcha();
      setSiaSessionId(c.sia_session_id);
      setSiaCaptchaImg(c.captcha_image_data_uri);
    } catch (err) {
      setSiaError(extractErrorMessage(err, "Gagal memuat CAPTCHA SIA. Coba muat ulang."));
    } finally {
      setSiaLoadingCaptcha(false);
    }
  };
  const closeSiaPopup = () => {
    setSiaPopupOpen(false);
    setSiaFormOpen(false);
    setSiaPassword("");
    setSiaCaptchaInput("");
    setSiaError("");
    setSiaDone("");
  };
  const submitSiaSync = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!siaSessionId || !siaPassword || !siaCaptchaInput.trim()) return;
    setSiaSyncing(true);
    setSiaError("");
    try {
      const res = await authService.syncSiaAcademicData({
        sia_session_id: siaSessionId,
        password: siaPassword,
        captcha: siaCaptchaInput.trim(),
      });
      setSiaPassword("");
      setSiaCaptchaInput("");
      setSiaDone(res.message || "Data akademik berhasil disinkronkan dari SIA.");
      await refreshUser();
    } catch (err) {
      setSiaError(extractErrorMessage(err, "Sinkronisasi SIA gagal. Periksa kata sandi SIA dan kode CAPTCHA."));
      setSiaCaptchaInput("");
      void loadSiaCaptcha();
    } finally {
      setSiaSyncing(false);
    }
  };

  // Drag-to-resize desktop sidebar (200px - 420px) + persistensi localStorage
  useEffect(() => {
    if (!resizingSidebar) return;
    const onMove = (e: MouseEvent) => {
      const next = Math.min(420, Math.max(200, e.clientX));
      setSidebarWidth(next);
    };
    const onUp = () => setResizingSidebar(false);
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    return () => {
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
  }, [resizingSidebar]);

  useEffect(() => {
    try {
      localStorage.setItem("asura_sidebar_width", String(sidebarWidth));
    } catch {
      // Abaikan bila localStorage tidak tersedia
    }
  }, [sidebarWidth]);

  const loadThreadsOnly = useCallback(async () => {
    try {
      setThreads(await suratService.getChatThreads());
    } catch {
      // Abaikan error sementara
    }
  }, []);
  const loadSidebarData = useCallback(async () => {
    await loadThreadsOnly();
  }, [loadThreadsOnly]);
  const loadThreadDetail = useCallback(async (tid: string) => {
    setLoadingThread(true);
    try {
      const detail = await suratService.getChatSession(tid);
      setActiveThreadId(detail.thread_id);
      setThreadTitle(detail.title || "Permohonan Surat Baru");
      setMessages(detail.messages || []);
      setDetectedIntent(detail.kode_surat || detail.intent || null);
      setCollectedSlots(detail.collected_slots || {});
      setIsReadyToDraft(Boolean(detail.is_ready_to_draft));
      setActionOptions(detail.action_options || []);
      setLatestRequest(detail.latest_surat_request || null);
    } catch {
      // Thread tidak ditemukan
    } finally {
      setLoadingThread(false);
    }
  }, []);
  // Katalog jenis surat statis: cukup dimuat 1 kali saat halaman dibuka
  useEffect(() => {
    let mounted = true;
    void Promise.all([
      suratService.getSuratTypes(),
      suratService.getChatThreads(),
    ])
      .then(([typesList, threadsList]) => {
        if (!mounted) return;
        setSuratTypes(typesList);
        setThreads(threadsList);
      })
      .catch(() => undefined);
    return () => {
      mounted = false;
    };
  }, []);
  useEffect(() => {
    setActiveThreadId(threadId);
    if (threadId) {
      void loadThreadDetail(threadId);
    } else {
      setThreadTitle("Permohonan Surat Baru");
      setMessages([]);
      setDetectedIntent(null);
      setCollectedSlots({});
      setIsReadyToDraft(false);
      setActionOptions([]);
      setLatestRequest(null);
    }
  }, [threadId, loadThreadDetail]);
  const isSuratProcessing = Boolean(
    latestRequest &&
    ["SUBMITTED", "PENDING_APPROVAL", "IN_REVIEW"].includes(
      latestRequest.status,
    ),
  );
  useEffect(() => {
    const intervalMs = isSuratProcessing ? 2000 : 12000;
    const tick = async () => {
      if (document.hidden || sending || pollInFlightRef.current) return;
      pollInFlightRef.current = true;
      try {
        if (activeThreadId) await loadThreadDetail(activeThreadId);
        if (!isSuratProcessing) await loadThreadsOnly();
      } finally {
        pollInFlightRef.current = false;
      }
    };
    const timer = window.setInterval(() => void tick(), intervalMs);
    const onFocus = () => void tick();
    window.addEventListener("focus", onFocus);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [
    activeThreadId,
    sending,
    isSuratProcessing,
    loadThreadDetail,
    loadThreadsOnly,
  ]);
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending, submittingRequest, latestRequest, canSubmitNow]);
  const handleDeleteThread = async (tid: string) => {
    try {
      await suratService.deleteChatThread(tid);
      await loadSidebarData();
      if (activeThreadId === tid) {
        navigate("/chat");
      }
    } catch {
      // Abaikan
    }
  };

  const handleNewChat = async () => {
    setMobileMenuOpen(false);
    try {
      const initRes = await suratService.initChat("Permohonan Surat Baru");
      await loadSidebarData();
      navigate(`/chat/${initRes.thread_id}`);
    } catch {
      navigate("/chat");
    }
  };
  const handleCreateAndIssueSurat = async () => {
    if (!detectedIntent || !activeThreadId || submittingRequest) return;
    setSubmittingRequest(true);
    try {
      const contextSummary = messages
        .filter((m) => m.sender === "user")
        .map((m) => m.text)
        .join("\n");
      await suratService.createSuratRequest({
        kode_surat: detectedIntent,
        user_prompt_context: contextSummary || `Permohonan ${detectedIntent}`,
        payload_data: collectedSlots,
        thread_id: activeThreadId,
      });
      await Promise.all([loadThreadDetail(activeThreadId), loadSidebarData()]);
    } catch (err) {
      setPersistentError(
        extractErrorMessage(err, "Gagal memproses dan menerbitkan surat."),
      );
    } finally {
      setSubmittingRequest(false);
    }
  };
  const handleSendMessage = async (overrideText?: string) => {
    const textToSend = (overrideText ?? inputText).trim();
    if (!textToSend && attachments.length === 0) return;
    if (sending) return;
    // Jika data sudah lengkap dan user mengetik kata kunci terbitkan/buat surat, langsung proses
    if (
      canSubmitNow &&
      attachments.length === 0 &&
      SUBMIT_TRIGGER_PHRASES.has(textToSend.toLowerCase())
    ) {
      setInputText("");
      await handleCreateAndIssueSurat();
      return;
    }
    setSending(true);
    setInputText("");
    const currentFiles = [...attachments];
    setAttachments([]);
    let targetThreadId = activeThreadId;
    try {
      if (!targetThreadId) {
        const initRes = await suratService.initChat("Permohonan Surat Baru");
        targetThreadId = initRes.thread_id;
        setActiveThreadId(targetThreadId);
        navigate(`/chat/${targetThreadId}`, { replace: true });
      }
      const optimisticUserMsg: ChatMessageItem = {
        id: `temp-${Date.now()}`,
        sender: "user",
        text: textToSend || `Mengunggah ${currentFiles.length} berkas lampiran`,
        timestamp: new Date().toLocaleTimeString("id-ID", {
          hour: "2-digit",
          minute: "2-digit",
        }),
      };
      setMessages((prev) => [...prev, optimisticUserMsg]);
      const chatRes = await suratService.sendChatMessage(
        targetThreadId,
        textToSend,
        currentFiles,
      );
      if (
        chatRes?.campus_access_denied ||
        chatRes?.status === "campus_access_denied"
      ) {
        setIsReadyToDraft(false);
        setDetectedIntent(null);
        setPersistentError("");
        setCampusPopupMessage(
          "Akun dengan email umum tidak dapat menggunakan fitur surat resmi kampus. Fitur surat kampus hanya diperuntukkan bagi mahasiswa UIN Sunan Kalijaga Yogyakarta (@student.uin-suka.ac.id). Silakan gunakan Surat Umum (ASURA Created) langsung lewat chat atau masuk dengan akun kampus Anda.",
        );
      }
      if (chatRes?.latest_surat_request) {
        setLatestRequest(chatRes.latest_surat_request);
        setIsReadyToDraft(false);
      }
      await Promise.all([loadThreadDetail(targetThreadId), loadThreadsOnly()]);
    } catch (err) {
      const errMsg = extractErrorMessage(
        err,
        "Maaf, pesan gagal diproses oleh ASURA.",
      );
      if (
        errMsg.toLowerCase().includes("surat kampus") ||
        errMsg.toLowerCase().includes("mahasiswa uin")
      ) {
        setPersistentError("");
        setCampusPopupMessage(
          "Akun dengan email umum tidak dapat menggunakan fitur surat resmi kampus. Fitur surat kampus hanya diperuntukkan bagi mahasiswa UIN Sunan Kalijaga Yogyakarta (@student.uin-suka.ac.id).",
        );
      } else {
        setPersistentError(errMsg);
      }
    } finally {
      setSending(false);
    }
  };
  const handleNotificationSelect = async (notif: NotificationItem) => {
    if (notif.surat_request_id) {
      try {
        const detail = await suratService.getSuratRequestDetail(
          notif.surat_request_id,
        );
        setLatestRequest(detail);
        if (activeThreadId) await loadThreadDetail(activeThreadId);
      } catch {
        // Abaikan
      }
    }
  };
  if (!user) return null;
  return (
    <div className="h-[100dvh] flex bg-[#fffdfa] text-[#27211e] overflow-hidden">
      {sidebarOpen && (
        <div className="hidden lg:flex h-full shrink-0 relative">
          <StudentSidebar
            width={sidebarWidth}
            user={user}
            suratTypes={suratTypes}
            threads={threads}
            activeThreadId={activeThreadId}
            onNewChat={() => void handleNewChat()}
            onSelectThread={(tid) => navigate(`/chat/${tid}`)}
            onDeleteThread={(tid) => void handleDeleteThread(tid)}
            onPickSuratPrompt={(st) => {
              setInputText(
                `Saya ingin membuat ${st.nama_surat}.`,
              );
            }}
            onLogout={() => void logout()}
            onCollapseSidebar={() => setSidebarOpen(false)}
            onBackToLecturerDashboard={
              user.role === "LECTURER"
                ? () => navigate("/approvals")
                : undefined
            }
          />
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="Ubah lebar sidebar (geser atau klik ganda untuk reset)"
            tabIndex={0}
            title="Geser untuk mengubah lebar sidebar · Klik ganda untuk reset"
            onMouseDown={(e) => {
              e.preventDefault();
              setResizingSidebar(true);
            }}
            onDoubleClick={() => setSidebarWidth(270)}
            onKeyDown={(e) => {
              if (e.key === "ArrowLeft")
                setSidebarWidth((w) => Math.max(200, w - 16));
              if (e.key === "ArrowRight")
                setSidebarWidth((w) => Math.min(420, w + 16));
            }}
            className={`w-1.5 -ml-0.5 cursor-col-resize transition-colors focus-visible:outline-none focus-visible:bg-[#d76b3e] ${
              resizingSidebar
                ? "bg-[#d76b3e]"
                : "bg-transparent hover:bg-[#d76b3e]/50"
            }`}
          />
        </div>
      )}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-40 lg:hidden flex">
          <StudentSidebar
            user={user}
            suratTypes={suratTypes}
            threads={threads}
            activeThreadId={activeThreadId}
            onNewChat={() => void handleNewChat()}
            onSelectThread={(tid) => {
              setMobileMenuOpen(false);
              navigate(`/chat/${tid}`);
            }}
            onDeleteThread={(tid) => void handleDeleteThread(tid)}
            onPickSuratPrompt={(st) => {
              setMobileMenuOpen(false);
              setInputText(
                `Saya ingin membuat ${st.nama_surat}.`,
              );
            }}
            onLogout={() => void logout()}
            onCollapseSidebar={() => setMobileMenuOpen(false)}
            onBackToLecturerDashboard={
              user.role === "LECTURER"
                ? () => {
                    setMobileMenuOpen(false);
                    navigate("/approvals");
                  }
                : undefined
            }
          />
          <div
            className="flex-1 bg-[#27211e]/40"
            onClick={() => setMobileMenuOpen(false)}
          />
        </div>
      )}
      <div className="flex-1 flex flex-col min-w-0 h-full bg-[#fffdfa]">
        <header className="min-h-14 sm:h-16 px-3 sm:px-6 pt-[max(0.65rem,env(safe-area-inset-top))] pb-2.5 sm:py-0 border-b border-[#eadfd7] flex items-center justify-between gap-2 shrink-0 bg-[#fffdfa]">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              className="lg:hidden p-2 rounded-xl text-[#857870] hover:bg-[#fbf5f0] cursor-pointer"
            >
              <Menu className="w-5 h-5" />
            </button>
            {!sidebarOpen && (
              <button
                type="button"
                onClick={() => setSidebarOpen(true)}
                className="hidden lg:inline-flex p-2 rounded-xl border border-[#eadfd7] bg-[#fbf5f0] text-[#857870] hover:text-[#27211e] cursor-pointer"
                title="Tampilkan sidebar"
              >
                <PanelLeftOpen className="w-4 h-4" />
              </button>
            )}
            <div className="min-w-0">
              <div className="text-[10px] font-bold uppercase tracking-wider text-[#857870]">
                Percakapan Aktif
              </div>
              <h2 className="text-sm font-bold text-[#27211e] truncate">
                {threadTitle}
              </h2>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#857870]">
              <span className="w-2 h-2 rounded-full bg-emerald-500" />
              Online
            </span>
            <NotificationBell
              onSelectNotification={(n) => void handleNotificationSelect(n)}
            />
          </div>
        </header>
        <div className="flex-1 overflow-y-auto px-4 sm:px-8 py-6">
          <div className="max-w-3xl mx-auto space-y-5">
            {messages.length === 0 && loadingThread && threadId ? (
              <div className="py-24 text-center space-y-3" role="status" aria-live="polite">
                <div className="mx-auto h-8 w-8 animate-spin rounded-full border-2 border-[#eadfd7] border-t-[#d76b3e]" />
                <p className="text-sm text-[#76685f]">Memuat percakapan…</p>
              </div>
            ) : messages.length === 0 ? (
              <div className="py-14 text-center space-y-5">
                <div className="w-16 h-16 rounded-2xl bg-[#fbf5f0] border border-[#eadfd7] mx-auto flex items-center justify-center p-2 shadow-xs">
                  <img
                    src="/asura-mascot.png"
                    alt="Maskot ASURA"
                    className="w-full h-full object-contain"
                  />
                </div>
                <div>
                  <h3 className="text-xl font-bold text-[#27211e]">
                    Halo, {displayFirstName(user.nama)}
                  </h3>
                  <p className="text-xs text-[#857870] mt-1.5 max-w-md mx-auto leading-relaxed">
                    {canRequestCampusDocs
                      ? "Ceritakan surat kampus yang kamu butuhkan. ASURA akan mengumpulkan detail, memeriksa kelayakan akademik terkini, dan menerbitkan surat Anda secara otomatis."
                      : "Ceritakan surat yang ingin dibuat."}{" "}
                    Setelah terbit, kamu bisa mengunduh PDF, mengirimnya ke
                    email, atau mencetaknya.
                  </p>
                </div>
                <div className="flex flex-wrap justify-center gap-2 pt-2">
                  {(canRequestCampusDocs
                    ? [
                        "Saya ingin membuat Surat Keterangan Masih Kuliah.",
                        "Saya butuh Surat Permohonan Izin Magang.",
                        "Saya ingin membuat Surat Keterangan Berkelakuan Baik.",
                      ]
                    : user.role === "LECTURER"
                    ? [
                        "Buatkan surat undangan rapat untuk dosen dan staf prodi.",
                        "Saya ingin membuat surat tugas untuk kegiatan penelitian.",
                        "Saya ingin membuat surat umum untuk keperluan pribadi.",
                      ]
                    : [
                        "Buatkan surat pribadi untuk mengajukan izin kepada dosen.",
                        "Saya ingin membuat surat umum untuk keperluan pribadi.",
                      ]
                  ).map((sample) => (
                    <button
                      key={sample}
                      type="button"
                      onClick={() => void handleSendMessage(sample)}
                      className="px-3.5 py-2 rounded-2xl border border-[#eadfd7] bg-[#fbf5f0] hover:bg-white text-xs text-[#27211e] transition cursor-pointer text-left"
                    >
                      {sample}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              messages.map((msg) => {
                const isUser = msg.sender === "user";
                if (isUser) {
                  return (
                    <div key={msg.id} className="flex justify-end">
                      <div className="max-w-[80%] sm:max-w-[72%]">
                        <div className="rounded-2xl rounded-br-sm px-4 py-3 bg-[#f3ebe4] text-[#27211e] text-xs sm:text-sm leading-relaxed whitespace-pre-wrap">
                          <RichMessageText
                            text={msg.text}
                            isUser={msg.sender === "user"}
                          />
                        </div>
                        <MessageMeta text={msg.text} time={formatMessageTime(msg)} align="right" />
                      </div>
                    </div>
                  );
                }
                return (
                  <div
                    key={msg.id}
                    className="flex items-start gap-3 justify-start"
                  >
                    <div className="w-8 h-8 rounded-xl bg-[#fbf5f0] border border-[#eadfd7] flex items-center justify-center shrink-0 mt-0.5 p-1 overflow-hidden">
                      <img
                        src="/asura-mascot.png"
                        alt="ASURA"
                        className="w-full h-full object-contain"
                      />
                    </div>
                    <div className="max-w-[85%] text-[#27211e] text-xs sm:text-sm leading-relaxed whitespace-pre-wrap pt-1">
                      <RichMessageText
                        text={msg.text}
                        isUser={msg.sender === "user"}
                      />
                      <MessageMeta text={msg.text} time={formatMessageTime(msg)} align="left" />
                    </div>
                  </div>
                );
              })
            )}
            {(sending || submittingRequest) && (
              <AgentProgress mode={submittingRequest ? "issue" : "chat"} />
            )}
            {actionOptions.length > 0 && !sending && !submittingRequest && (
              <div className="flex flex-wrap gap-2 pl-10">
                {actionOptions.map((opt) => (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => void handleSendMessage(opt.value)}
                    className="px-3.5 py-2 rounded-xl bg-[#fbf5f0] border border-[#eadfd7] text-[#d76b3e] hover:bg-white text-xs font-semibold transition cursor-pointer"
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            )}
            {/* Tombol Buat & Terbitkan Surat */}
            {canSubmitNow && (
              <div className="ml-10 rounded-2xl border border-[#eadfd7] bg-[#fbf5f0] p-4 max-w-xl">
                <div className="flex items-center gap-2 text-xs font-bold text-[#27211e]">
                  <FileCheck2 className="w-4 h-4 text-[#d76b3e]" />
                  <span>Data Permohonan Lengkap</span>
                </div>
                <p className="text-xs text-[#857870] mt-1">
                  {String(detectedIntent || "")
                    .toUpperCase()
                    .startsWith("CUSTOM")
                    ? "Klik tombol di bawah agar ASURA langsung menyusun suratmu. Surat pribadi ini tidak memakai kop pejabat."
                    : "Klik tombol di bawah agar ASURA menyusun draf resmi dan langsung menerbitkan surat Anda secara otomatis."}
                </p>
                <button
                  type="button"
                  onClick={() => void handleCreateAndIssueSurat()}
                  disabled={submittingRequest}
                  className="mt-3 inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-[#d76b3e] hover:bg-[#c35d32] text-white text-xs font-bold transition cursor-pointer disabled:opacity-60"
                >
                  {submittingRequest ? (
                    <Loader2 className="w-4 h-4 animate-spin" />
                  ) : (
                    <CheckCircle2 className="w-4 h-4" />
                  )}
                  <span>
                    {String(detectedIntent || "")
                      .toUpperCase()
                      .startsWith("CUSTOM")
                      ? "Buat Surat Umum (ASURA)"
                      : "Buat & Terbitkan Surat"}
                  </span>
                </button>
              </div>
            )}
            {/* Kartu Status & Opsi PDF / Email / Print setelah Terbit (sembunyikan kartu lama saat mengumpulkan data surat baru) */}
            {latestRequest &&
              !(
                detectedIntent &&
                ["APPROVED", "SENT", "PRINTED", "REJECTED", "FAILED"].includes(
                  latestRequest.status,
                )
              ) && (
              <div className="pl-10">
                <SuratActionCard
                  suratRequest={latestRequest}
                  defaultEmail={user.email || ""}
                  onUpdated={async () => {
                    if (activeThreadId) await loadThreadDetail(activeThreadId);
                  }}
                  onPreviewPdf={(reqId) => setPreviewPdfId(reqId)}
                />
              </div>
            )}
            {sending && (
              <div className="flex items-center gap-2.5 pl-10 text-xs text-[#857870]">
                <Loader2 className="w-4 h-4 animate-spin text-[#d76b3e]" />
                <span>ASURA sedang memproses...</span>
              </div>
            )}
            <div ref={bottomRef} />
          </div>
        </div>
        <div className="px-3 sm:px-8 pt-2 pb-[max(0.85rem,env(safe-area-inset-bottom))] bg-[#fffdfa] shrink-0">
          <div className="max-w-3xl mx-auto">
            {persistentError && (
              <div
                role="alert"
                aria-live="assertive"
                className="mb-3 flex items-start gap-3 rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs leading-relaxed text-rose-800"
              >
                <p className="min-w-0 flex-1 break-words">{persistentError}</p>
                <button
                  type="button"
                  onClick={() => setPersistentError("")}
                  className="shrink-0 font-bold underline"
                  aria-label="Tutup pesan kesalahan"
                >
                  Tutup
                </button>
              </div>
            )}
            {attachments.length > 0 && (
              <div className="flex flex-wrap gap-2 mb-2">
                {attachments.map((file, idx) => (
                  <span
                    key={`${file.name}-${idx}`}
                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[#fbf5f0] border border-[#eadfd7] text-xs text-[#27211e]"
                  >
                    {file.name}
                    <button
                      type="button"
                      onClick={() =>
                        setAttachments((prev) =>
                          prev.filter((_, itemIdx) => itemIdx !== idx),
                        )
                      }
                      className="text-[#857870] hover:text-rose-600 font-bold cursor-pointer"
                    >
                      ×
                    </button>
                  </span>
                ))}
              </div>
            )}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void handleSendMessage();
              }}
              className="flex items-center gap-2 rounded-2xl border border-[#eadfd7] bg-white px-4 py-2.5 shadow-2xs focus-within:border-[#d76b3e] transition"
            >
              <input
                ref={fileInputRef}
                type="file"
                multiple
                accept=".pdf,image/*"
                className="hidden"
                onChange={(e) => {
                  if (e.target.files) {
                    setAttachments((prev) => [
                      ...prev,
                      ...Array.from(e.target.files!),
                    ]);
                  }
                }}
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                title="Lampirkan dokumen pendukung (PDF / Gambar)"
                className="p-2 rounded-xl text-[#857870] hover:text-[#27211e] hover:bg-[#fbf5f0] transition cursor-pointer"
              >
                <Paperclip className="w-4 h-4" />
              </button>
              <textarea
                rows={1}
                value={inputText}
                onChange={(e) => setInputText(e.target.value)}
                onPaste={(e) => {
                  // Tempel (Ctrl+V) screenshot/gambar/PDF dari clipboard sebagai lampiran.
                  const files = Array.from(e.clipboardData?.files || []).filter(
                    (f) => f.type.startsWith("image/") || f.type === "application/pdf",
                  );
                  if (files.length === 0) return;
                  e.preventDefault();
                  const stamp = new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14);
                  setAttachments((prev) => [
                    ...prev,
                    ...files.map((f, i) => {
                      const ext = (f.type.split("/")[1] || "png").replace("jpeg", "jpg");
                      const generic = !f.name || /^image\.\w+$/i.test(f.name);
                      return generic
                        ? new File([f], `tempel-${stamp}-${prev.length + i + 1}.${ext}`, { type: f.type })
                        : f;
                    }),
                  ]);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    void handleSendMessage();
                  }
                }}
                placeholder={
                  user.role === "LECTURER"
                    ? "Ceritakan surat resmi atau surat pribadi yang ingin Anda buat..."
                    : "Ceritakan surat yang ingin kamu buat..."
                }
                className="flex-1 bg-transparent resize-none border-0 text-sm text-[#27211e] placeholder:text-[#857870] focus:outline-none py-1 max-h-36"
              />
              <button
                type="submit"
                disabled={
                  sending || (!inputText.trim() && attachments.length === 0)
                }
                className="w-9 h-9 rounded-xl bg-[#f3ebe4] hover:bg-[#d76b3e] text-[#857870] hover:text-white flex items-center justify-center transition cursor-pointer disabled:opacity-40"
                aria-label="Kirim pesan"
              >
                <Send className="w-4 h-4" />
              </button>
            </form>
            <p className="text-center text-[10px] text-[#857870] mt-2">
              ASURA menyusun draf dengan AI dan memverifikasi kelayakan akademik
              secara otomatis.
            </p>
          </div>
        </div>
      </div>
      {campusPopupMessage && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="campus-restriction-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#27211e]/50 px-4 py-6 backdrop-blur-[2px]"
          onClick={() => setCampusPopupMessage(null)}
        >
          <div
            className="w-full max-w-md rounded-2xl border border-[#eadfd7] bg-[#fffdfa] p-5 sm:p-6 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="w-10 h-10 rounded-xl bg-amber-50 border border-amber-200 text-[#d76b3e] flex items-center justify-center shrink-0">
                  <ShieldAlert className="w-5 h-5" />
                </div>
                <div>
                  <p className="text-[10px] font-bold uppercase tracking-wider text-[#d76b3e]">
                    Akses Akun Umum
                  </p>
                  <h3
                    id="campus-restriction-title"
                    className="text-sm sm:text-base font-bold text-[#27211e]"
                  >
                    Fitur Surat Kampus Khusus Mahasiswa UIN Sunan Kalijaga
                  </h3>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setCampusPopupMessage(null)}
                className="p-1.5 rounded-lg text-[#857870] hover:bg-[#fbf5f0] hover:text-[#27211e] transition cursor-pointer"
                aria-label="Tutup pemberitahuan"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="mt-3 text-xs sm:text-sm leading-relaxed text-[#574c46]">
              {campusPopupMessage}
            </p>
            <div className="mt-5 flex flex-col-reverse sm:flex-row sm:justify-end gap-2">
              <button
                type="button"
                onClick={() => {
                  setCampusPopupMessage(null);
                  void logout().finally(() => navigate("/login"));
                }}
                className="w-full sm:w-auto px-4 py-2.5 rounded-xl border border-[#eadfd7] bg-white hover:bg-[#fbf5f0] text-xs font-semibold text-[#27211e] transition cursor-pointer"
              >
                Masuk dengan Akun Kampus
              </button>
              <button
                type="button"
                onClick={() => setCampusPopupMessage(null)}
                className="w-full sm:w-auto px-4 py-2.5 rounded-xl bg-[#d76b3e] hover:bg-[#c35d32] text-xs font-bold text-white transition cursor-pointer"
              >
                Mengerti, Lanjut Surat Umum
              </button>
            </div>
          </div>
        </div>
      )}
      {siaPopupOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="sia-sync-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#27211e]/50 px-4 py-6 backdrop-blur-[2px]"
          onClick={closeSiaPopup}
        >
          <div
            className="w-full max-w-md rounded-2xl border border-[#eadfd7] bg-[#fffdfa] p-5 sm:p-6 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="w-10 h-10 rounded-xl bg-amber-50 border border-amber-200 text-[#d76b3e] flex items-center justify-center shrink-0">
                  <GraduationCap className="w-5 h-5" />
                </div>
                <div>
                  <p className="text-[10px] font-bold uppercase tracking-wider text-[#d76b3e]">
                    Data Akademik
                  </p>
                  <h3
                    id="sia-sync-title"
                    className="text-sm sm:text-base font-bold text-[#27211e]"
                  >
                    Sinkronkan Data SIA Anda
                  </h3>
                </div>
              </div>
              <button
                type="button"
                onClick={closeSiaPopup}
                className="p-1.5 rounded-lg text-[#857870] hover:bg-[#fbf5f0] hover:text-[#27211e] transition cursor-pointer"
                aria-label="Tutup pemberitahuan"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="mt-3 text-xs sm:text-sm leading-relaxed text-[#574c46]">
              Data akademik Anda (semester, IPK, status UKT, dan beasiswa) belum
              disinkronkan dari SIA UIN Sunan Kalijaga. Sinkronkan sekarang agar
              surat resmi dibuat dengan data yang benar dan pengecekan
              kelayakan berjalan akurat.
            </p>
            <p className="mt-2 text-[11px] leading-relaxed text-[#857870]">
              Kata sandi SIA hanya dipakai sekali untuk menarik data dan tidak
              disimpan. Kalau memilih Nanti Saja, Anda tetap bisa melakukannya
              kapan saja di menu Pengaturan, bagian Status Akademik Mahasiswa.
            </p>
            {siaDone ? (
              <div className="mt-4 space-y-3">
                <p className="rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
                  {siaDone}
                </p>
                <div className="flex justify-end">
                  <button
                    type="button"
                    onClick={closeSiaPopup}
                    className="px-4 py-2.5 rounded-xl bg-[#d76b3e] hover:bg-[#c35d32] text-xs font-bold text-white transition cursor-pointer"
                  >
                    Selesai
                  </button>
                </div>
              </div>
            ) : siaFormOpen ? (
              <form className="mt-4 space-y-3" onSubmit={(e) => void submitSiaSync(e)}>
                <label className="block text-xs font-bold text-[#27211e]">
                  Kata sandi SIA (akademik.uin-suka.ac.id)
                  <input
                    type="password"
                    value={siaPassword}
                    onChange={(e) => setSiaPassword(e.target.value)}
                    autoComplete="off"
                    placeholder="Masukkan kata sandi SIA Anda"
                    required
                    className="mt-1 w-full rounded-xl border border-[#eadfd7] bg-white px-3 py-2.5 text-sm font-normal outline-none focus:border-[#d76b3e]"
                  />
                </label>
                <div>
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-bold text-[#27211e]">Kode CAPTCHA SIA</span>
                    <button
                      type="button"
                      onClick={() => void loadSiaCaptcha()}
                      disabled={siaLoadingCaptcha || siaSyncing}
                      className="text-xs font-semibold text-[#d76b3e] hover:underline cursor-pointer disabled:opacity-50"
                    >
                      Muat ulang
                    </button>
                  </div>
                  <div className="mt-1 flex items-center gap-3">
                    <div className="h-11 min-w-[130px] rounded-xl border border-[#eadfd7] bg-[#fbf5f0] flex items-center justify-center overflow-hidden px-2">
                      {siaLoadingCaptcha ? (
                        <span className="text-[11px] text-[#73675f]">Memuat...</span>
                      ) : siaCaptchaImg ? (
                        <img src={siaCaptchaImg} alt="CAPTCHA SIA" className="h-9 w-auto object-contain" />
                      ) : (
                        <span className="text-[11px] text-rose-600">Gagal muat</span>
                      )}
                    </div>
                    <input
                      type="text"
                      inputMode="numeric"
                      value={siaCaptchaInput}
                      onChange={(e) => setSiaCaptchaInput(e.target.value)}
                      autoComplete="off"
                      placeholder="Ketik angka"
                      maxLength={10}
                      required
                      className="flex-1 min-w-0 rounded-xl border border-[#eadfd7] bg-white px-3 py-2.5 text-sm outline-none focus:border-[#d76b3e]"
                    />
                  </div>
                </div>
                {siaError && (
                  <p className="text-xs text-rose-600" role="alert">{siaError}</p>
                )}
                <div className="flex flex-col-reverse sm:flex-row sm:justify-end gap-2 pt-1">
                  <button
                    type="button"
                    onClick={closeSiaPopup}
                    disabled={siaSyncing}
                    className="w-full sm:w-auto px-4 py-2.5 rounded-xl border border-[#eadfd7] bg-white hover:bg-[#fbf5f0] text-xs font-semibold text-[#27211e] transition cursor-pointer disabled:opacity-50"
                  >
                    Nanti Saja
                  </button>
                  <button
                    type="submit"
                    disabled={siaSyncing || siaLoadingCaptcha || !siaSessionId || !siaPassword || !siaCaptchaInput.trim()}
                    className="w-full sm:w-auto px-4 py-2.5 rounded-xl bg-[#d76b3e] hover:bg-[#c35d32] text-xs font-bold text-white transition cursor-pointer disabled:opacity-50"
                  >
                    {siaSyncing ? "Menarik data dari SIA..." : "Sinkronkan"}
                  </button>
                </div>
              </form>
            ) : (
              <div className="mt-5 flex flex-col-reverse sm:flex-row sm:justify-end gap-2">
                <button
                  type="button"
                  onClick={closeSiaPopup}
                  className="w-full sm:w-auto px-4 py-2.5 rounded-xl border border-[#eadfd7] bg-white hover:bg-[#fbf5f0] text-xs font-semibold text-[#27211e] transition cursor-pointer"
                >
                  Nanti Saja
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setSiaFormOpen(true);
                    void loadSiaCaptcha();
                  }}
                  className="w-full sm:w-auto px-4 py-2.5 rounded-xl bg-[#d76b3e] hover:bg-[#c35d32] text-xs font-bold text-white transition cursor-pointer"
                >
                  Sinkronkan Sekarang
                </button>
              </div>
            )}
          </div>
        </div>
      )}
      <PdfPreviewModal
        requestId={previewPdfId}
        onClose={() => setPreviewPdfId(null)}
      />
    </div>
  );
};
export default StudentChatPage;
