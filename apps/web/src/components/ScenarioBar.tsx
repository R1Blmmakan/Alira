"use client";

import { useEffect, useRef, useState } from "react";
import {
  AlertOctagon,
  CloudRain,
  Crosshair,
  Loader2,
  MapPin,
  MessageSquarePlus,
  Play,
  Syringe,
  X,
} from "lucide-react";
import type {
  AnalyzeIncidentRequest,
  CustomCoordinates,
  FleetResponse,
  ScenarioKey,
} from "@/lib/types";

interface ScenarioBarProps {
  fleets: FleetResponse[];
  activeScenarioKey: string | null;
  isAnalyzing: boolean;
  disabled?: boolean;
  customCoords: CustomCoordinates | null;
  isPickingMapPoint: boolean;
  onTogglePickMapPoint: (active: boolean) => void;
  onClearCustomCoords: () => void;
  onTriggerScenario: (req: AnalyzeIncidentRequest) => Promise<void> | void;
}

const PRESETS: Array<{
  key: Exclude<ScenarioKey, "custom">;
  label: string;
  shortLabel: string;
  subtitle: string;
  accent: string;
  activeAccent: string;
  icon: "thermal" | "flood" | "surge";
}> = [
  {
    key: "breakdown_thermal",
    label: "Truk #04 Mogok + Suhu Kritis",
    shortLabel: "Truk #04 Mogok",
    subtitle: "KM 19 Jagorawi • Dual-Zone",
    accent: "text-red-400",
    activeAccent: "border-red-500/50 bg-red-500/12 text-red-100",
    icon: "thermal",
  },
  {
    key: "weather_flood",
    label: "Banjir Koridor Bekasi",
    shortLabel: "Banjir Bekasi",
    subtitle: "Tol Cikampek • Cold-Hub Bypass",
    accent: "text-amber-400",
    activeAccent: "border-amber-500/50 bg-amber-500/12 text-amber-100",
    icon: "flood",
  },
  {
    key: "priority_surge",
    label: "Order Vaksin Darurat Depok",
    shortLabel: "Vaksin Depok",
    subtitle: "SHP-VAC-099 • SLA 45 mnt",
    accent: "text-sky-400",
    activeAccent: "border-sky-500/50 bg-sky-500/12 text-sky-100",
    icon: "surge",
  },
];

const QUICK_EXAMPLES = [
  "TRK-01 bocor ban dekat BSD, bawa susu segar 120kg",
  "Truk TRK-05 macet parah di Cawang, kompresor melemah",
  "Banjir setinggi 50cm di akses Exit Tol Pluit, muatan dingin tertahan",
];

function PresetIcon({
  icon,
  className,
}: {
  icon: "thermal" | "flood" | "surge";
  className: string;
}) {
  if (icon === "thermal") return <AlertOctagon className={className} />;
  if (icon === "flood") return <CloudRain className={className} />;
  return <Syringe className={className} />;
}

export function ScenarioBar({
  fleets,
  activeScenarioKey,
  isAnalyzing,
  disabled = false,
  customCoords,
  isPickingMapPoint,
  onTogglePickMapPoint,
  onClearCustomCoords,
  onTriggerScenario,
}: ScenarioBarProps) {
  const buttonsDisabled = isAnalyzing || disabled;
  const [modalOpen, setModalOpen] = useState(false);
  const [reportText, setReportText] = useState("");
  const [selectedFleetCode, setSelectedFleetCode] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const coordsBeforePickRef = useRef<CustomCoordinates | null>(null);

  useEffect(() => {
    if (!modalOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setModalOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [modalOpen]);

  // Re-open modal only when a NEW coordinate is picked after entering pick mode.
  useEffect(() => {
    if (
      isPickingMapPoint &&
      customCoords &&
      customCoords !== coordsBeforePickRef.current
    ) {
      coordsBeforePickRef.current = customCoords;
      onTogglePickMapPoint(false);
      setModalOpen(true);
    }
  }, [customCoords, isPickingMapPoint, onTogglePickMapPoint]);

  const handleOpenCustomModal = () => {
    setValidationError(null);
    setModalOpen(true);
  };

  const handleStartPickOnMap = () => {
    coordsBeforePickRef.current = customCoords;
    setModalOpen(false);
    onTogglePickMapPoint(true);
  };

  const handleSubmitCustom = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = reportText.trim();
    if (!trimmed) {
      setValidationError(
        "Tuliskan laporan insiden pengemudi terlebih dahulu."
      );
      return;
    }
    setValidationError(null);
    setModalOpen(false);
    onTogglePickMapPoint(false);

    await onTriggerScenario({
      scenario_key: "custom",
      raw_report_text: trimmed,
      fleet_code: selectedFleetCode || null,
      lat: customCoords?.lat ?? null,
      lng: customCoords?.lng ?? null,
    });
  };

  return (
    <>
      <section
        aria-label="Bar skenario simulasi"
        className="border-b border-[#1F2937] bg-[#0F172A]/95 px-3 py-2 lg:px-4"
      >
        {/* Mobile & Tablet (< 1024px): Prominent 1-Click CTA + Compact Chips */}
        <div className="flex flex-col gap-2 lg:hidden">
          <button
            type="button"
            disabled={buttonsDisabled}
            onClick={() =>
              void onTriggerScenario({ scenario_key: "breakdown_thermal" })
            }
            className="flex w-full items-center justify-center gap-2 rounded-lg border border-emerald-400/40 bg-emerald-600 px-3.5 py-2.5 text-sm font-semibold text-white shadow-[0_0_20px_rgba(16,185,129,0.22)] transition-colors hover:bg-emerald-500 active:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-65"
          >
            {isAnalyzing && activeScenarioKey === "breakdown_thermal" ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Play className="h-4 w-4 fill-current" />
            )}
            <span>Simulasi Penyelamatan 1-Klik</span>
          </button>

          <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
            {PRESETS.map((preset) => {
              const isActive = activeScenarioKey === preset.key;
              return (
                <button
                  key={preset.key}
                  type="button"
                  disabled={buttonsDisabled}
                  onClick={() =>
                    void onTriggerScenario({ scenario_key: preset.key })
                  }
                  className={`flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] font-medium transition-colors disabled:opacity-60 ${
                    isActive
                      ? preset.activeAccent
                      : "border-[#334155] bg-[#111827] text-slate-300 hover:border-slate-500"
                  }`}
                >
                  {isAnalyzing && isActive ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <PresetIcon
                      icon={preset.icon}
                      className={`h-3 w-3 ${preset.accent}`}
                    />
                  )}
                  <span>{preset.shortLabel}</span>
                </button>
              );
            })}
            <button
              type="button"
              disabled={buttonsDisabled}
              onClick={handleOpenCustomModal}
              className={`flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] font-medium transition-colors disabled:opacity-60 ${
                activeScenarioKey === "custom"
                  ? "border-emerald-500/50 bg-emerald-500/12 text-emerald-100"
                  : "border-[#334155] bg-[#111827] text-slate-200 hover:border-emerald-500/40"
              }`}
            >
              <MessageSquarePlus className="h-3 w-3 text-emerald-400" />
              <span>Lapor Bebas</span>
            </button>
          </div>
        </div>

        {/* Desktop (>= 1024px): Institutional Horizontal 1-Click Scenario Bar */}
        <div className="hidden items-center gap-2 lg:flex">
          <span className="mr-1 shrink-0 text-[11px] font-semibold tracking-wider text-slate-500 uppercase">
            Skenario
          </span>

          <div className="flex min-w-0 flex-1 items-center gap-2">
            {PRESETS.map((preset, idx) => {
              const isActive = activeScenarioKey === preset.key;
              const isSuggestedStart = !activeScenarioKey && !isAnalyzing && idx === 0;
              return (
                <button
                  key={preset.key}
                  type="button"
                  disabled={buttonsDisabled}
                  onClick={() =>
                    void onTriggerScenario({ scenario_key: preset.key })
                  }
                  className={`group flex min-w-0 flex-1 items-center gap-2.5 rounded-lg border px-3 py-2 text-left transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 disabled:cursor-not-allowed disabled:opacity-60 ${
                    isActive
                      ? preset.activeAccent
                      : isSuggestedStart
                        ? "border-emerald-500/45 bg-[#111827] text-slate-100 shadow-[0_0_16px_rgba(16,185,129,0.12)] hover:border-emerald-400/70 hover:bg-slate-800/80"
                        : "border-[#1F2937] bg-[#111827] text-slate-200 hover:border-[#334155] hover:bg-slate-800/80"
                  }`}
                >
                  <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-slate-700/70 bg-[#0B1120]">
                    {isAnalyzing && isActive ? (
                      <Loader2 className={`h-3.5 w-3.5 animate-spin ${preset.accent}`} />
                    ) : (
                      <PresetIcon
                        icon={preset.icon}
                        className={`h-3.5 w-3.5 ${preset.accent}`}
                      />
                    )}
                  </div>
                  <div className="min-w-0 flex-1 leading-tight">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate text-xs font-semibold">
                        {preset.label}
                      </span>
                      {isSuggestedStart && (
                        <span className="shrink-0 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[9px] font-semibold text-emerald-300">
                          Mulai
                        </span>
                      )}
                    </div>
                    <div className="truncate text-[10px] text-slate-400">
                      {preset.subtitle}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>

          <div className="h-7 w-px shrink-0 bg-[#1F2937]" />

          <button
            type="button"
            disabled={buttonsDisabled}
            onClick={handleOpenCustomModal}
            className={`flex shrink-0 items-center gap-2 rounded-lg border px-3.5 py-2 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 disabled:cursor-not-allowed disabled:opacity-60 ${
              activeScenarioKey === "custom"
                ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-200"
                : "border-[#334155] bg-[#111827] text-slate-100 hover:border-emerald-500/50 hover:bg-emerald-500/10 hover:text-emerald-200"
            }`}
          >
            <MessageSquarePlus className="h-4 w-4 text-emerald-400" />
            <span>Lapor Insiden Bebas</span>
            {customCoords && (
              <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] text-amber-300 tabular-nums">
                PIN
              </span>
            )}
          </button>
        </div>
      </section>

      {/* Custom Free-Text + Map-Click Incident Modal */}
      {modalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-xs"
          onClick={() => setModalOpen(false)}
          role="dialog"
          aria-modal="true"
          aria-labelledby="custom-incident-title"
        >
          <div
            className="w-full max-w-xl rounded-xl border border-[#334155] bg-[#111827] shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-[#1F2937] px-5 py-3.5">
              <div className="flex items-center gap-2.5">
                <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-emerald-500/30 bg-emerald-500/10 text-emerald-400">
                  <MessageSquarePlus className="h-4 w-4" />
                </div>
                <div>
                  <h2
                    id="custom-incident-title"
                    className="text-sm font-semibold text-slate-50"
                  >
                    Lapor Insiden Bebas
                  </h2>
                  <p className="text-[11px] text-slate-400">
                    Kirim laporan pengemudi bebas atau tandai titik koordinat di peta Jabodetabek.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                aria-label="Tutup modal laporan insiden"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <form onSubmit={(e) => void handleSubmitCustom(e)} className="space-y-4 p-5">
              <div>
                <label
                  htmlFor="custom-report-input"
                  className="mb-1.5 block text-xs font-medium text-slate-300"
                >
                  Laporan Pengemudi (Bahasa Indonesia)
                </label>
                <textarea
                  id="custom-report-input"
                  rows={3}
                  maxLength={2000}
                  value={reportText}
                  onChange={(e) => {
                    setReportText(e.target.value);
                    if (validationError) setValidationError(null);
                  }}
                  placeholder='Contoh: "TRK-01 bocor ban dekat BSD, bawa susu segar 120kg"'
                  className="w-full resize-none rounded-lg border border-[#334155] bg-[#0B1120] px-3 py-2.5 text-sm text-slate-100 placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none focus:ring-1 focus:ring-emerald-500"
                />
                {validationError && (
                  <p className="mt-1 text-xs text-red-400">{validationError}</p>
                )}

                <div className="mt-2 flex flex-wrap gap-1.5">
                  {QUICK_EXAMPLES.map((example) => (
                    <button
                      key={example}
                      type="button"
                      onClick={() => {
                        setReportText(example);
                        setValidationError(null);
                      }}
                      className="rounded-full border border-[#334155] bg-[#0F172A] px-2.5 py-1 text-left text-[11px] text-slate-300 transition-colors hover:border-emerald-500/40 hover:text-emerald-200"
                    >
                      {example}
                    </button>
                  ))}
                </div>
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label
                    htmlFor="custom-fleet-select"
                    className="mb-1.5 block text-xs font-medium text-slate-300"
                  >
                    Armada Terdampak (Opsional)
                  </label>
                  <select
                    id="custom-fleet-select"
                    value={selectedFleetCode}
                    onChange={(e) => setSelectedFleetCode(e.target.value)}
                    className="w-full rounded-lg border border-[#334155] bg-[#0B1120] px-3 py-2 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none focus:ring-1 focus:ring-emerald-500"
                  >
                    <option value="">Deteksi otomatis dari laporan</option>
                    {fleets.map((fleet) => (
                      <option key={fleet.id} value={fleet.code}>
                        {fleet.code} — {fleet.driver_name} ({fleet.temp_zone})
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <span className="mb-1.5 block text-xs font-medium text-slate-300">
                    Koordinat Lokasi di Peta
                  </span>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={handleStartPickOnMap}
                      className={`flex flex-1 items-center justify-center gap-1.5 rounded-lg border px-2.5 py-2 text-xs font-medium transition-colors ${
                        customCoords
                          ? "border-amber-500/40 bg-amber-500/12 text-amber-200 hover:bg-amber-500/20"
                          : "border-[#334155] bg-[#0F172A] text-slate-200 hover:border-amber-500/40 hover:text-amber-200"
                      }`}
                    >
                      {customCoords ? (
                        <>
                          <MapPin className="h-3.5 w-3.5 shrink-0" />
                          <span className="font-mono text-[11px] tabular-nums">
                            {customCoords.lat.toFixed(4)}, {customCoords.lng.toFixed(4)}
                          </span>
                        </>
                      ) : (
                        <>
                          <Crosshair className="h-3.5 w-3.5 shrink-0" />
                          <span>Pilih Titik di Peta</span>
                        </>
                      )}
                    </button>
                    {customCoords && (
                      <button
                        type="button"
                        onClick={onClearCustomCoords}
                        className="rounded-lg border border-[#334155] bg-[#0F172A] p-2 text-slate-400 hover:text-red-300"
                        aria-label="Hapus titik koordinat custom"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                  <p className="mt-1 text-[10px] text-slate-500">
                    {customCoords
                      ? "Koordinat kustom akan dikirim ke agen."
                      : "Klik titik di peta untuk lokasi custom, atau biarkan otomatis dari teks."}
                  </p>
                </div>
              </div>

              <div className="flex items-center justify-end gap-2 border-t border-[#1F2937] pt-3.5">
                <button
                  type="button"
                  onClick={() => setModalOpen(false)}
                  className="rounded-lg border border-[#334155] bg-[#0F172A] px-3.5 py-2 text-xs font-medium text-slate-300 hover:bg-slate-800"
                >
                  Batal
                </button>
                <button
                  type="submit"
                  disabled={buttonsDisabled}
                  className="flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white transition-colors hover:bg-emerald-500 disabled:opacity-60"
                >
                  {isAnalyzing ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Play className="h-3.5 w-3.5 fill-current" />
                  )}
                  Analisis Insiden
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </>
  );
}
