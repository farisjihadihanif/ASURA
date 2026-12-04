import React from "react";
import { Crown } from "lucide-react";
import { normalizedOrigin } from "../adminDashboardFilters.mjs";
import type { AccountOrigin } from "../adminDashboardFilters.mjs";
import { getInitials, INPUT_CLS, ORIGIN_NAMES } from "./types";
import type { AdminSection, DailyActivity } from "./types";

function buildSmoothPath(points: Array<{ x: number; y: number }>) {
  if (!points.length) return "";
  if (points.length === 1) return `M ${points[0].x} ${points[0].y}`;
  return points.reduce((path, pt, i, arr) => {
    if (i === 0) return `M ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`;
    const prev = arr[i - 1];
    const cx = ((prev.x + pt.x) / 2).toFixed(1);
    return `${path} C ${cx} ${prev.y.toFixed(1)}, ${cx} ${pt.y.toFixed(1)}, ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`;
  }, "");
}

export function ActivityTrendSpline({ dailyActivity }: { dailyActivity: DailyActivity[] }) {
  const width = 460;
  const height = 186;
  const padX = 28;
  const padTop = 18;
  const plotW = width - padX * 2;
  const plotH = height - padTop - 30;
  const maxVal = Math.max(4, ...dailyActivity.map((d) => Math.max(d.chat_threads, d.requests, d.eligibility_denials)));
  const stepX = dailyActivity.length > 1 ? plotW / (dailyActivity.length - 1) : 0;
  const baseline = padTop + plotH;

  const mapPts = (fn: (d: DailyActivity) => number) =>
    dailyActivity.map((d, i) => ({ x: padX + i * stepX, y: padTop + plotH - (fn(d) / maxVal) * plotH, v: fn(d), date: d.date }));

  const chatPts = mapPts((d) => d.chat_threads);
  const reqPts = mapPts((d) => d.requests);
  const chatLine = buildSmoothPath(chatPts);
  const reqLine = buildSmoothPath(reqPts);
  const closeArea = (line: string, pts: typeof chatPts) =>
    pts.length ? `${line} L ${pts[pts.length - 1].x.toFixed(1)} ${baseline} L ${pts[0].x.toFixed(1)} ${baseline} Z` : "";

  return (
    <div className="admin-spline-wrap">
      <svg viewBox={`0 0 ${width} ${height}`} className="admin-spline-svg" role="img" aria-label="Tren percakapan dan permohonan surat 7 hari">
        <defs>
          <linearGradient id="asuraChatFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#ea580c" stopOpacity="0.32" />
            <stop offset="100%" stopColor="#ea580c" stopOpacity="0" />
          </linearGradient>
          <linearGradient id="asuraReqFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#0f766e" stopOpacity="0.24" />
            <stop offset="100%" stopColor="#0f766e" stopOpacity="0" />
          </linearGradient>
        </defs>
        {[0, 0.33, 0.66, 1].map((r, i) => {
          const y = padTop + plotH - r * plotH;
          return (
            <g key={i}>
              <line x1={padX} y1={y} x2={width - padX} y2={y} stroke="rgba(120,86,62,0.16)" strokeDasharray="3 5" />
              <text x={padX - 8} y={y + 3} textAnchor="end" className="admin-spline-axis">{Math.round(maxVal * r)}</text>
            </g>
          );
        })}
        {reqLine && <path d={closeArea(reqLine, reqPts)} fill="url(#asuraReqFill)" />}
        {chatLine && <path d={closeArea(chatLine, chatPts)} fill="url(#asuraChatFill)" />}
        {reqLine && <path d={reqLine} fill="none" stroke="#0f766e" strokeWidth="2.5" strokeLinecap="round" />}
        {chatLine && <path d={chatLine} fill="none" stroke="#d76b3e" strokeWidth="2.8" strokeLinecap="round" />}
        {reqPts.map((p) => (
          <circle key={`r-${p.date}`} cx={p.x} cy={p.y} r="3.4" fill="#fff" stroke="#0f766e" strokeWidth="2">
            <title>{`${p.date}: ${p.v} permohonan`}</title>
          </circle>
        ))}
        {chatPts.map((p) => (
          <circle key={`c-${p.date}`} cx={p.x} cy={p.y} r="3.6" fill="#fff" stroke="#d76b3e" strokeWidth="2">
            <title>{`${p.date}: ${p.v} chat`}</title>
          </circle>
        ))}
        {dailyActivity.map((d, i) => (
          <text key={d.date} x={padX + i * stepX} y={height - 8} textAnchor="middle" className="admin-spline-axis">
            {new Intl.DateTimeFormat("id-ID", { weekday: "short" }).format(new Date(`${d.date}T12:00:00`))}
          </text>
        ))}
      </svg>
    </div>
  );
}

export function UserAvatar({ name, avatarUrl, size = "md" }: { name?: string; avatarUrl?: string; size?: "sm" | "md" }) {
  const cls = size === "sm" ? "admin-avatar admin-avatar-sm" : "admin-avatar";
  return avatarUrl ? (
    <img src={avatarUrl} alt={name || "Avatar"} className={`${cls} object-cover`} />
  ) : (
    <span className={cls} aria-hidden="true">{getInitials(name)}</span>
  );
}

export function ProvenanceBadge({ origin }: { origin?: string }) {
  const value = normalizedOrigin(origin);
  return <span className={`admin-origin admin-origin-${value.toLowerCase()}`}>{ORIGIN_NAMES[value]}</span>;
}

export function RoleBadge({ role }: { role: string }) {
  const r = role.toUpperCase();
  const map: Record<string, string> = { ADMIN: "is-admin", LECTURER: "is-lecturer", STUDENT: "is-student" };
  return (
    <span className={`admin-role-pill ${map[r] || "is-general"}`}>
      {r === "ADMIN" && <Crown size={11} aria-hidden="true" />}
      {r}
    </span>
  );
}

export function SearchControls({
  section,
  query,
  onQueryChange,
  origin,
  onOriginChange,
  searchLabel,
  includeOrigin = true,
}: {
  section: AdminSection;
  query: string;
  onQueryChange: (v: string) => void;
  origin: AccountOrigin | "ALL";
  onOriginChange: (v: AccountOrigin | "ALL") => void;
  searchLabel: string;
  includeOrigin?: boolean;
}) {
  return (
    <div className="admin-filters mb-5">
      <label className="admin-field-label text-xs font-bold uppercase tracking-wide" htmlFor={`admin-search-${section}`}>
        Cari {searchLabel}
        <input
          id={`admin-search-${section}`}
          className={INPUT_CLS}
          type="search"
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          placeholder={`Cari ${searchLabel.toLowerCase()}...`}
        />
      </label>
      {includeOrigin && (
        <label className="admin-field-label text-xs font-bold uppercase tracking-wide" htmlFor={`admin-origin-${section}`}>
          Asal akun terkait
          <select
            id={`admin-origin-${section}`}
            className={INPUT_CLS}
            value={origin}
            onChange={(e) => onOriginChange(e.target.value as AccountOrigin | "ALL")}
          >
            <option value="ALL">Semua asal</option>
            {(Object.keys(ORIGIN_NAMES) as AccountOrigin[]).map((k) => (
              <option key={k} value={k}>{ORIGIN_NAMES[k]}</option>
            ))}
          </select>
        </label>
      )}
    </div>
  );
}

export function TableRegion({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div role="region" aria-label={label} tabIndex={0} className="admin-table-region max-w-full overflow-x-auto rounded-2xl">
      {children}
    </div>
  );
}

export function EmptyState({ query }: { query: string }) {
  return (
    <p className="admin-empty-state rounded-2xl p-5 text-sm">
      {query.trim() ? "Tidak ada hasil yang cocok. Coba ubah kata pencarian atau filter." : "Belum ada data untuk ditampilkan."}
    </p>
  );
}
