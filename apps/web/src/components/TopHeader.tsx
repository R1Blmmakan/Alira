"use client";

import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Cloud,
  CloudLightning,
  CloudRain,
  Copy,
  Cpu,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Thermometer,
  X,
} from "lucide-react";
import type { AuditVerifyResponse, WeatherSnapshot } from "@/lib/types";
import {
  shortHash,
  toNumber,
  translateWeatherCondition,
} from "@/lib/workspace";

interface TopHeaderProps {
  workspaceId: string;
  weather: WeatherSnapshot | Record<string, unknown> | null;
  audit: AuditVerifyResponse | null;
  activeProvider: string | null;
  isResetting: boolean;
  isVerifyingAudit: boolean;
  openAuditSignal?: number;
  onResetDemo: () => Promise<void> | void;
  onVerifyAudit: () => Promise<AuditVerifyResponse | null>;
}

function parseWeather(
  raw: WeatherSnapshot | Record<string, unknown> | null
): WeatherSnapshot | null {
  if (!raw || typeof raw !== "object") return null;
  const candidate = raw as Partial<WeatherSnapshot>;
  if (candidate.ambient_temp_c === undefined && candidate.condition_label === undefined) {
    return null;
  }
  const effectiveMultiplier =
    candidate.effective_speed_multiplier ?? candidate.speed_multiplier ?? 1;
  return {
    lat: typeof candidate.lat === "number" ? candidate.lat : -6.26,
    lng: typeof candidate.lng === "number" ? candidate.lng : 106.85,
    ambient_temp_c: candidate.ambient_temp_c ?? 30,
    precipitation_mm: candidate.precipitation_mm ?? 0,
    rain_mm: candidate.rain_mm ?? 0,
    wind_speed_kmh: candidate.wind_speed_kmh ?? 0,
    weather_code: typeof candidate.weather_code === "number" ? candidate.weather_code : 2,
    condition_label:
      typeof candidate.condition_label === "string"
        ? candidate.condition_label
        : "Partly cloudy",
    risk_level:
      typeof candidate.risk_level === "string" ? candidate.risk_level : "LOW",
    speed_multiplier: effectiveMultiplier,
    live_speed_multiplier: candidate.live_speed_multiplier,
    effective_speed_multiplier: candidate.effective_speed_multiplier,
    hazard_speed_override: candidate.hazard_speed_override ?? null,
    hazard_overlay_active: Boolean(candidate.hazard_overlay_active),
    is_fallback: Boolean(candidate.is_fallback),
    observed_at:
      typeof candidate.observed_at === "string" ? candidate.observed_at : "",
  };
}

function WeatherIcon({ riskLevel, code }: { riskLevel: string; code: number }) {
  if (code >= 95) {
    return <CloudLightning className="h-3.5 w-3.5 text-amber-400" />;
  }
  if (riskLevel === "SEVERE" || code >= 61) {
    return <CloudRain className="h-3.5 w-3.5 text-amber-400" />;
  }
  if (riskLevel === "MODERATE") {
    return <CloudRain className="h-3.5 w-3.5 text-sky-400" />;
  }
  return <Cloud className="h-3.5 w-3.5 text-slate-300" />;
}

export function TopHeader({
  workspaceId,
  weather: rawWeather,
  audit,
  activeProvider,
  isResetting,
  isVerifyingAudit,
  openAuditSignal = 0,
  onResetDemo,
  onVerifyAudit,
}: TopHeaderProps) {
  const [auditModalOpen, setAuditModalOpen] = useState(false);
  const [resetConfirmOpen, setResetConfirmOpen] = useState(false);
  const [copiedHash, setCopiedHash] = useState(false);
  const lastHandledAuditSignalRef = useRef(0);

  const weather = parseWeather(rawWeather);

  useEffect(() => {
    if (
      openAuditSignal > 0 &&
      openAuditSignal !== lastHandledAuditSignalRef.current
    ) {
      lastHandledAuditSignalRef.current = openAuditSignal;
      setAuditModalOpen(true);
      void onVerifyAudit();
    }
  }, [openAuditSignal, onVerifyAudit]);

  useEffect(() => {
    if (!auditModalOpen && !resetConfirmOpen) return;
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setAuditModalOpen(false);
        setResetConfirmOpen(false);
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [auditModalOpen, resetConfirmOpen]);

  const handleOpenAudit = () => {
    setAuditModalOpen(true);
    void onVerifyAudit();
  };

  const handleCopyHash = async () => {
    if (!audit?.latest_hash) return;
    try {
      await navigator.clipboard.writeText(audit.latest_hash);
      setCopiedHash(true);
      window.setTimeout(() => setCopiedHash(false), 1800);
    } catch {
      // Ignore clipboard permission errors cleanly.
    }
  };

  const handleConfirmReset = async () => {
    setResetConfirmOpen(false);
    await onResetDemo();
  };

  const effectiveSpeedMultiplier = weather
    ? toNumber(weather.effective_speed_multiplier ?? weather.speed_multiplier)
    : 1;
  const liveSpeedMultiplier = weather
    ? toNumber(weather.live_speed_multiplier ?? weather.speed_multiplier)
    : 1;

  const riskBadgeClass =
    weather?.risk_level === "SEVERE"
      ? "bg-red-500/15 text-red-300 border-red-500/30"
      : weather?.risk_level === "MODERATE"
        ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
        : "bg-slate-800/80 text-slate-300 border-slate-700/70";

  return (
    <>
      <header className="sticky top-0 z-30 flex min-h-14 flex-wrap items-center justify-between gap-2 border-b border-[#1F2937] bg-[#111827]/95 px-3 py-2 backdrop-blur-md lg:flex-nowrap lg:px-4 lg:py-0">
        {/* Left: Brand Wordmark */}
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-emerald-500/30 bg-emerald-500/10 shadow-[0_0_16px_rgba(16,185,129,0.18)]">
            <svg
              viewBox="0 0 24 24"
              className="h-4.5 w-4.5 text-emerald-400"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M12 2 4 6v6c0 5 3.4 9.7 8 10 4.6-.3 8-5 8-10V6l-8-4Z" />
              <path d="M8 14c2-4 5-4 8-6" />
              <circle cx="8" cy="14" r="1.2" fill="currentColor" />
              <circle cx="16" cy="8" r="1.2" fill="currentColor" />
            </svg>
          </div>
          <div className="min-w-0 leading-tight">
            <div className="flex items-center gap-2">
              <span className="text-[17px] font-semibold tracking-tight text-slate-50">
                Alira
              </span>
              <span className="hidden h-3.5 w-px bg-slate-700 sm:inline-block" />
              <span className="hidden truncate text-xs font-medium text-slate-400 sm:inline">
                Penyelamatan Rute Truk Pendingin • Jabodetabek
              </span>
            </div>
            <p className="truncate font-mono text-[10px] text-slate-500 sm:hidden">
              Jabodetabek Command
            </p>
          </div>
        </div>

        {/* Right: Telemetry Pills, Audit Chain, Reset */}
        <div className="flex flex-wrap items-center justify-end gap-1.5 sm:gap-2">
          {/* Open-Meteo Live Weather Pill */}
          <div
            className="flex items-center gap-1.5 rounded-full border border-[#334155] bg-[#0F172A] px-2.5 py-1 text-xs"
            title={
              weather
                ? weather.hazard_overlay_active
                  ? `Open-Meteo: ${translateWeatherCondition(weather.condition_label)} | Hujan ${toNumber(weather.rain_mm).toFixed(1)} mm | Angin ${toNumber(weather.wind_speed_kmh).toFixed(0)} km/jam | Kecepatan live ${liveSpeedMultiplier.toFixed(2)}x | Overlay hazard simulasi ${effectiveSpeedMultiplier.toFixed(2)}x`
                  : `Open-Meteo: ${translateWeatherCondition(weather.condition_label)} | Hujan ${toNumber(weather.rain_mm).toFixed(1)} mm | Angin ${toNumber(weather.wind_speed_kmh).toFixed(0)} km/jam | Faktor kecepatan ${effectiveSpeedMultiplier.toFixed(2)}x`
                : "Memuat data cuaca Open-Meteo"
            }
          >
            {weather ? (
              <>
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    weather.is_fallback
                      ? "bg-amber-400"
                      : "bg-emerald-400 shadow-[0_0_6px_rgba(16,185,129,0.8)]"
                  }`}
                />
                <WeatherIcon
                  riskLevel={weather.risk_level}
                  code={weather.weather_code}
                />
                <Thermometer className="hidden h-3 w-3 text-slate-400 sm:inline" />
                <span className="font-mono font-medium text-slate-100 tabular-nums">
                  {toNumber(weather.ambient_temp_c).toFixed(1)}°C
                </span>
                <span className="hidden max-w-[130px] truncate text-slate-300 md:inline">
                  {translateWeatherCondition(weather.condition_label)}
                </span>
                <span
                  className={`hidden rounded border px-1.5 py-0.5 text-[10px] font-medium sm:inline ${
                    weather.is_fallback
                      ? "border-amber-500/30 bg-amber-500/10 text-amber-300"
                      : "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                  }`}
                >
                  {weather.is_fallback ? "Perkiraan" : "Live"}
                </span>
                {weather.risk_level !== "LOW" && (
                  <span
                    className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${riskBadgeClass}`}
                  >
                    {weather.risk_level === "SEVERE" ? "Ekstrem" : "Waspada"}
                  </span>
                )}
                {weather.hazard_overlay_active && (
                  <span
                    className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-amber-200 tabular-nums"
                    title={`Cuaca live Open-Meteo (${liveSpeedMultiplier.toFixed(2)}x) dipadukan simulasi banjir (${effectiveSpeedMultiplier.toFixed(2)}x)`}
                  >
                    Simulasi Banjir {effectiveSpeedMultiplier.toFixed(2)}x
                  </span>
                )}
              </>
            ) : (
              <span className="text-slate-400">Cuaca…</span>
            )}
          </div>

          {/* Active LLM Provider Pill */}
          {activeProvider && (
            <div
              className="hidden items-center gap-1.5 rounded-full border border-sky-500/30 bg-sky-500/10 px-2.5 py-1 text-[11px] font-medium text-sky-300 xl:flex"
              title={`Provider penalaran aktif: ${activeProvider}`}
            >
              <Cpu className="h-3 w-3 shrink-0" />
              <span className="max-w-[170px] truncate font-mono">
                {activeProvider}
              </span>
            </div>
          )}

          {/* Audit Chain Verified Badge */}
          <button
            type="button"
            onClick={handleOpenAudit}
            className={`flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 ${
              audit === null
                ? "border-[#334155] bg-[#0F172A] text-slate-300 hover:border-slate-500"
                : audit.valid
                  ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/15"
                  : "border-red-500/45 bg-red-500/15 text-red-300 hover:bg-red-500/20"
            }`}
            aria-label="Periksa integritas rantai audit SHA-256"
          >
            {audit?.valid ? (
              <ShieldCheck className="h-3.5 w-3.5 shrink-0" />
            ) : audit === null ? (
              <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            ) : (
              <ShieldAlert className="h-3.5 w-3.5 shrink-0" />
            )}
            <span className="hidden sm:inline">
              {audit === null
                ? "Log Bukti"
                : audit.valid
                  ? "Log Aman (SHA-256)"
                  : "Log Bermasalah"}
            </span>
            <span className="sm:hidden">
              {audit?.valid ? "Log ✓" : audit === null ? "Log" : "Alert!"}
            </span>
            {audit && (
              <span className="hidden font-mono text-[10px] opacity-80 tabular-nums md:inline">
                ({audit.total_entries})
              </span>
            )}
          </button>

          {/* Reset Simulasi Button */}
          <button
            type="button"
            onClick={() => setResetConfirmOpen(true)}
            disabled={isResetting}
            className="flex items-center gap-1.5 rounded-lg border border-[#334155] bg-[#0F172A] px-2.5 py-1 text-xs font-medium text-slate-200 transition-colors hover:border-amber-500/40 hover:bg-slate-800 hover:text-amber-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-500 disabled:cursor-not-allowed disabled:opacity-60"
            aria-label="Reset simulasi ke kondisi awal"
          >
            <RotateCcw
              className={`h-3.5 w-3.5 ${isResetting ? "animate-spin" : ""}`}
            />
            <span className="hidden sm:inline">
              {isResetting ? "Mereset…" : "Reset Simulasi"}
            </span>
          </button>
        </div>
      </header>

      {/* Audit Verification Modal */}
      {auditModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-xs"
          onClick={() => setAuditModalOpen(false)}
          role="dialog"
          aria-modal="true"
          aria-labelledby="audit-modal-title"
        >
          <div
            className="w-full max-w-lg rounded-xl border border-[#334155] bg-[#111827] shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-[#1F2937] px-5 py-3.5">
              <div className="flex items-center gap-2.5">
                {audit?.valid ? (
                  <CheckCircle2 className="h-5 w-5 text-emerald-400" />
                ) : (
                  <AlertTriangle className="h-5 w-5 text-red-400" />
                )}
                <div>
                  <h2
                    id="audit-modal-title"
                    className="text-sm font-semibold text-slate-50"
                  >
                    Verifikasi Rantai Audit SHA-256
                  </h2>
                  <p className="font-mono text-[11px] text-slate-400">
                    Workspace: {workspaceId}
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setAuditModalOpen(false)}
                className="rounded-lg p-1 text-slate-400 transition-colors hover:bg-slate-800 hover:text-slate-100"
                aria-label="Tutup modal audit"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="space-y-4 p-5">
              <div
                className={`rounded-lg border p-3.5 ${
                  audit?.valid
                    ? "border-emerald-500/30 bg-emerald-500/10"
                    : "border-red-500/35 bg-red-500/10"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span
                    className={`text-sm font-semibold ${
                      audit?.valid ? "text-emerald-300" : "text-red-300"
                    }`}
                  >
                    {audit?.valid
                      ? "Integritas Rantai Utuh & Terverifikasi"
                      : "Peringatan: Integritas Rantai Terputus"}
                  </span>
                  <span className="rounded border border-slate-700 bg-slate-900/70 px-2 py-0.5 font-mono text-[11px] text-slate-200 tabular-nums">
                    {audit?.total_entries ?? 0} entri
                  </span>
                </div>
                {audit?.message && (
                  <p className="mt-1.5 text-xs leading-relaxed text-slate-300">
                    {audit.message}
                  </p>
                )}
                {audit?.broken_at_id !== null && audit?.broken_at_id !== undefined && (
                  <p className="mt-1 font-mono text-xs text-red-300 tabular-nums">
                    Putus pada ID entri: #{audit.broken_at_id}
                  </p>
                )}
              </div>

              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-medium tracking-wider text-slate-400 uppercase">
                    Latest Hash (SHA-256)
                  </span>
                  <button
                    type="button"
                    onClick={() => void handleCopyHash()}
                    disabled={!audit?.latest_hash}
                    className="flex items-center gap-1 rounded border border-[#334155] bg-[#0F172A] px-2 py-0.5 text-[11px] text-slate-300 hover:bg-slate-800 disabled:opacity-40"
                  >
                    {copiedHash ? (
                      <>
                        <Check className="h-3 w-3 text-emerald-400" />
                        Tersalin
                      </>
                    ) : (
                      <>
                        <Copy className="h-3 w-3" />
                        Salin
                      </>
                    )}
                  </button>
                </div>
                <div className="break-all rounded-lg border border-[#1F2937] bg-[#0B1120] p-3 font-mono text-xs text-emerald-300">
                  {audit?.latest_hash ?? "Belum ada entri audit pada workspace ini."}
                </div>
                {audit?.latest_hash && (
                  <p className="text-[11px] text-slate-500">
                    Ringkas: <span className="font-mono text-slate-400">{shortHash(audit.latest_hash)}</span> — setiap baris baru meng-hash{" "}
                    <code className="text-slate-300">prev_hash</code> sehingga manipulasi historis langsung terdeteksi.
                  </p>
                )}
              </div>

              <div className="flex items-center justify-end gap-2 border-t border-[#1F2937] pt-3.5">
                <button
                  type="button"
                  onClick={() => void onVerifyAudit()}
                  disabled={isVerifyingAudit}
                  className="flex items-center gap-1.5 rounded-lg border border-[#334155] bg-[#0F172A] px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:bg-slate-800 disabled:opacity-50"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${isVerifyingAudit ? "animate-spin" : ""}`}
                  />
                  {isVerifyingAudit ? "Memverifikasi…" : "Verifikasi Ulang"}
                </button>
                <button
                  type="button"
                  onClick={() => setAuditModalOpen(false)}
                  className="rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-emerald-500"
                >
                  Tutup
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Reset Demo Confirmation Modal */}
      {resetConfirmOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-xs"
          onClick={() => setResetConfirmOpen(false)}
          role="dialog"
          aria-modal="true"
          aria-labelledby="reset-modal-title"
        >
          <div
            className="w-full max-w-md rounded-xl border border-[#334155] bg-[#111827] p-5 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start gap-3">
              <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-2 text-amber-400">
                <RotateCcw className="h-4 w-4" />
              </div>
              <div className="min-w-0 flex-1">
                <h2
                  id="reset-modal-title"
                  className="text-sm font-semibold text-slate-50"
                >
                  Reset Database Demo Workspace?
                </h2>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                  Seluruh armada, muatan, riwayat run, dan log audit pada workspace{" "}
                  <span className="font-mono text-slate-200">{workspaceId}</span>{" "}
                  akan dikembalikan ke kondisi awal seed Jabodetabek. Workspace pengunjung lain tidak terpengaruh.
                </p>
              </div>
            </div>
            <div className="mt-5 flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setResetConfirmOpen(false)}
                className="rounded-lg border border-[#334155] bg-[#0F172A] px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800"
              >
                Batal
              </button>
              <button
                type="button"
                onClick={() => void handleConfirmReset()}
                className="rounded-lg bg-amber-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-amber-500"
              >
                Ya, Reset Sekarang
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
