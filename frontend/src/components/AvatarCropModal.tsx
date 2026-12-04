import React, { useCallback, useEffect, useRef, useState } from "react";
import { Check, Move, RotateCcw, X, ZoomIn, ZoomOut } from "lucide-react";

const STAGE_SIZE = 280;
const CROP_SIZE = 240;
const MIN_ZOOM = 1;
const MAX_ZOOM = 3;

interface AvatarCropModalProps {
  source: File | string;
  outputSize?: number;
  onCancel: () => void;
  onConfirm: (dataUrl: string) => void;
}

export const AvatarCropModal: React.FC<AvatarCropModalProps> = ({
  source,
  outputSize = 256,
  onCancel,
  onConfirm,
}) => {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const dragRef = useRef<{ startX: number; startY: number; origX: number; origY: number } | null>(null);

  const [objectUrl, setObjectUrl] = useState("");
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null);
  const [zoom, setZoom] = useState(1);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const el = dialogRef.current;
    if (el && !el.open) el.showModal();
  }, []);

  useEffect(() => {
    if (typeof source === "string") {
      setObjectUrl(source);
      return;
    }
    const url = URL.createObjectURL(source);
    setObjectUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [source]);

  const clampOffset = useCallback(
    (x: number, y: number, nextZoom: number, nat: { w: number; h: number } | null) => {
      if (!nat) return { x: 0, y: 0 };
      const scale = (CROP_SIZE / Math.min(nat.w, nat.h)) * nextZoom;
      const maxX = Math.max(0, (nat.w * scale - CROP_SIZE) / 2);
      const maxY = Math.max(0, (nat.h * scale - CROP_SIZE) / 2);
      return {
        x: Math.min(maxX, Math.max(-maxX, x)),
        y: Math.min(maxY, Math.max(-maxY, y)),
      };
    },
    [],
  );

  const handleImageLoad = (e: React.SyntheticEvent<HTMLImageElement>) => {
    const { naturalWidth: w, naturalHeight: h } = e.currentTarget;
    if (!w || !h) {
      setError("Gambar tidak valid atau gagal dimuat.");
      return;
    }
    const nat = { w, h };
    setNatural(nat);
    setZoom(1);
    // Untuk foto potret, geser awal sedikit ke atas agar wajah/kepala langsung proporsional
    const scale = CROP_SIZE / Math.min(w, h);
    const maxY = Math.max(0, (h * scale - CROP_SIZE) / 2);
    setOffset({ x: 0, y: h > w ? Math.round(maxY * 0.35) : 0 });
  };

  const applyZoom = useCallback(
    (nextZoom: number) => {
      const clampedZoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Number(nextZoom.toFixed(2))));
      setZoom(clampedZoom);
      setOffset((prev) => clampOffset(prev.x, prev.y, clampedZoom, natural));
    },
    [clampOffset, natural],
  );

  const handleReset = () => {
    if (!natural) return;
    setZoom(1);
    const scale = CROP_SIZE / Math.min(natural.w, natural.h);
    const maxY = Math.max(0, (natural.h * scale - CROP_SIZE) / 2);
    setOffset({ x: 0, y: natural.h > natural.w ? Math.round(maxY * 0.35) : 0 });
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!natural) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    dragRef.current = { startX: e.clientX, startY: e.clientY, origX: offset.x, origY: offset.y };
    setDragging(true);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragRef.current || !natural) return;
    const dx = e.clientX - dragRef.current.startX;
    const dy = e.clientY - dragRef.current.startY;
    setOffset(clampOffset(dragRef.current.origX + dx, dragRef.current.origY + dy, zoom, natural));
  };

  const handlePointerUp = () => {
    dragRef.current = null;
    setDragging(false);
  };

  const handleWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    e.preventDefault();
    applyZoom(zoom + (e.deltaY < 0 ? 0.12 : -0.12));
  };

  const handleExport = () => {
    const img = imgRef.current;
    if (!img || !natural) return;
    const scale = (CROP_SIZE / Math.min(natural.w, natural.h)) * zoom;
    const dispW = natural.w * scale;
    const dispH = natural.h * scale;
    const sx = ((dispW - CROP_SIZE) / 2 - offset.x) / scale;
    const sy = ((dispH - CROP_SIZE) / 2 - offset.y) / scale;
    const sSize = CROP_SIZE / scale;

    const canvas = document.createElement("canvas");
    canvas.width = outputSize;
    canvas.height = outputSize;
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      setError("Browser tidak mendukung pemrosesan gambar.");
      return;
    }
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, outputSize, outputSize);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(img, sx, sy, sSize, sSize, 0, 0, outputSize, outputSize);
    onConfirm(canvas.toDataURL("image/jpeg", 0.88));
  };

  const scale = natural ? (CROP_SIZE / Math.min(natural.w, natural.h)) * zoom : 1;
  const dispW = natural ? natural.w * scale : CROP_SIZE;
  const dispH = natural ? natural.h * scale : CROP_SIZE;
  const imgLeft = STAGE_SIZE / 2 - dispW / 2 + offset.x;
  const imgTop = STAGE_SIZE / 2 - dispH / 2 + offset.y;

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="avatar-crop-title"
      onClose={onCancel}
      onCancel={(e) => {
        e.preventDefault();
        onCancel();
      }}
      className="m-auto w-[min(calc(100%-2rem),26rem)] overflow-hidden rounded-[1.7rem] border border-white/85 bg-white/85 p-0 text-[#27211e] shadow-[0_28px_80px_rgba(96,52,26,0.26)] backdrop-blur-2xl backdrop:bg-[#27211e]/40 backdrop:backdrop-blur-md"
    >
      <div className="p-5 sm:p-6">
        <div className="flex items-start justify-between gap-3">
          <div>
            <p className="text-[0.68rem] font-extrabold uppercase tracking-[0.16em] text-[#d76b3e]">
              PRATINJAU FOTO PROFIL
            </p>
            <h2 id="avatar-crop-title" className="mt-1 text-lg font-extrabold tracking-tight text-[#27211e]">
              Sesuaikan Posisi &amp; Zoom
            </h2>
          </div>
          <button
            type="button"
            onClick={onCancel}
            aria-label="Tutup pratinjau foto"
            className="grid h-9 w-9 place-items-center rounded-full border border-[#d76b3e]/20 bg-white/75 text-[#685950] transition hover:bg-white hover:text-[#d76b3e] cursor-pointer"
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>

        <p className="mt-1.5 flex items-center gap-1.5 text-xs text-[#685950]">
          <Move size={13} className="text-[#d76b3e] shrink-0" aria-hidden="true" />
          Geser foto untuk mengatur posisi wajah, lalu atur zoom sesuai keinginan.
        </p>

        {/* Interactive Circular Crop Stage */}
        <div className="mt-4 flex justify-center">
          <div
            role="application"
            aria-label="Area geser dan perbesar foto profil"
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerUp}
            onPointerCancel={handlePointerUp}
            onWheel={handleWheel}
            style={{ width: STAGE_SIZE, height: STAGE_SIZE, touchAction: "none" }}
            className={`relative overflow-hidden rounded-2xl border border-white/80 bg-[#1c1715] shadow-inner select-none ${
              dragging ? "cursor-grabbing" : "cursor-grab"
            }`}
          >
            {objectUrl && (
              <img
                ref={imgRef}
                src={objectUrl}
                alt="Pratinjau foto profil"
                draggable={false}
                onLoad={handleImageLoad}
                onError={() => setError("File gambar tidak dapat dibaca.")}
                style={{
                  position: "absolute",
                  left: `${imgLeft}px`,
                  top: `${imgTop}px`,
                  width: `${dispW}px`,
                  height: `${dispH}px`,
                  maxWidth: "none",
                  maxHeight: "none",
                  pointerEvents: "none",
                  userSelect: "none",
                }}
              />
            )}

            {/* Circular Dimmed Overlay Mask + Crisp Ring */}
            <svg
              width={STAGE_SIZE}
              height={STAGE_SIZE}
              viewBox={`0 0 ${STAGE_SIZE} ${STAGE_SIZE}`}
              className="pointer-events-none absolute inset-0"
              aria-hidden="true"
            >
              <defs>
                <mask id="asura-avatar-circle-mask">
                  <rect width={STAGE_SIZE} height={STAGE_SIZE} fill="#ffffff" />
                  <circle cx={STAGE_SIZE / 2} cy={STAGE_SIZE / 2} r={CROP_SIZE / 2} fill="#000000" />
                </mask>
              </defs>
              <rect
                width={STAGE_SIZE}
                height={STAGE_SIZE}
                fill="rgba(24, 19, 17, 0.56)"
                mask="url(#asura-avatar-circle-mask)"
              />
              <circle
                cx={STAGE_SIZE / 2}
                cy={STAGE_SIZE / 2}
                r={CROP_SIZE / 2}
                fill="none"
                stroke="rgba(255, 255, 255, 0.92)"
                strokeWidth="2"
              />
              {dragging && (
                <g stroke="rgba(255, 255, 255, 0.32)" strokeWidth="1">
                  <line x1={STAGE_SIZE / 2} y1={(STAGE_SIZE - CROP_SIZE) / 2} x2={STAGE_SIZE / 2} y2={(STAGE_SIZE + CROP_SIZE) / 2} />
                  <line x1={(STAGE_SIZE - CROP_SIZE) / 2} y1={STAGE_SIZE / 2} x2={(STAGE_SIZE + CROP_SIZE) / 2} y2={STAGE_SIZE / 2} />
                </g>
              )}
            </svg>
          </div>
        </div>

        {/* Zoom Controls */}
        <div className="mt-4 flex items-center gap-2.5 rounded-2xl border border-[#d76b3e]/15 bg-white/65 px-3.5 py-2.5">
          <button
            type="button"
            aria-label="Perkecil zoom"
            onClick={() => applyZoom(zoom - 0.15)}
            disabled={zoom <= MIN_ZOOM}
            className="rounded-lg p-1.5 text-[#5c4e46] transition hover:bg-white hover:text-[#d76b3e] disabled:opacity-40 cursor-pointer"
          >
            <ZoomOut size={16} aria-hidden="true" />
          </button>
          <input
            type="range"
            aria-label="Tingkat perbesaran foto"
            min={MIN_ZOOM}
            max={MAX_ZOOM}
            step={0.02}
            value={zoom}
            onChange={(e) => applyZoom(Number(e.target.value))}
            className="h-1.5 flex-1 cursor-pointer accent-[#d76b3e]"
          />
          <button
            type="button"
            aria-label="Perbesar zoom"
            onClick={() => applyZoom(zoom + 0.15)}
            disabled={zoom >= MAX_ZOOM}
            className="rounded-lg p-1.5 text-[#5c4e46] transition hover:bg-white hover:text-[#d76b3e] disabled:opacity-40 cursor-pointer"
          >
            <ZoomIn size={16} aria-hidden="true" />
          </button>
          <span className="w-10 text-right text-xs font-bold tabular-nums text-[#685950]">
            {Math.round(zoom * 100)}%
          </span>
          <button
            type="button"
            title="Reset posisi & zoom"
            aria-label="Reset posisi dan zoom"
            onClick={handleReset}
            className="rounded-lg p-1.5 text-[#5c4e46] transition hover:bg-white hover:text-[#d76b3e] cursor-pointer"
          >
            <RotateCcw size={15} aria-hidden="true" />
          </button>
        </div>

        {error && (
          <p role="alert" className="mt-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-semibold text-rose-800">
            {error}
          </p>
        )}

        <div className="mt-5 flex justify-end gap-2.5">
          <button
            type="button"
            onClick={onCancel}
            className="rounded-xl border border-[#a88066]/30 bg-white/80 px-4 py-2 text-sm font-bold text-[#3d312a] transition hover:bg-white hover:text-[#d76b3e] cursor-pointer"
          >
            Batal
          </button>
          <button
            type="button"
            disabled={!natural || Boolean(error)}
            onClick={handleExport}
            className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-br from-[#f97316] to-[#d76b3e] px-5 py-2 text-sm font-bold text-white shadow-[0_8px_20px_rgba(215,107,62,0.3)] transition hover:brightness-105 disabled:opacity-50 cursor-pointer"
          >
            <Check size={16} aria-hidden="true" />
            Terapkan Foto
          </button>
        </div>
      </div>
    </dialog>
  );
};

export default AvatarCropModal;
