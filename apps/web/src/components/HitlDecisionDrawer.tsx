"use client";

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Copy,
  FileDown,
  Fuel,
  Loader2,
  MessageSquareText,
  Play,
  RefreshCw,
  Route,
  ShieldAlert,
  ShieldCheck,
  Snowflake,
  Sparkles,
  Truck,
  XCircle,
} from "lucide-react";
import type {
  AgentRunResponse,
  FleetResponse,
  HandoffPointResponse,
  RescueOption,
  ShipmentResponse,
} from "@/lib/types";
import { getManifestPdfUrl } from "@/lib/api";
import {
  formatIdr,
  formatIdrCompact,
  formatKm,
  formatMinutes,
  strategyTypeLabel,
  toNumber,
} from "@/lib/workspace";

interface HitlDecisionDrawerProps {
  workspaceId: string;
  fleets: FleetResponse[];
  shipments: ShipmentResponse[];
  handoffPoints: HandoffPointResponse[];
  activeRun: AgentRunResponse | null;
  selectedOptionId: string | null;
  hoveredOptionId: string | null;
  isResolving: boolean;
  isAnalyzing?: boolean;
  lastIdempotentReplay: boolean;
  onSelectOption: (optionId: string) => void;
  onHoverOption: (optionId: string | null) => void;
  onResolve: (decision: "APPROVE" | "REJECT", notes: string) => Promise<void> | void;
  onRetryFailedRun: () => Promise<void> | void;
  onQuickStartScenario?: (
    scenarioKey: "breakdown_thermal" | "weather_flood" | "priority_surge"
  ) => Promise<void> | void;
  onOpenAuditModal: () => void;
  compact?: boolean;
}

function humanizeOptionTitle(opt: RescueOption): string {
  const place = opt.handoff_point_name || opt.handoff_point_code;
  const fleets = (opt.assigned_fleets ?? []).join(" + ");
  switch (opt.strategy_type.toUpperCase()) {
    case "SPLIT_LOAD_RESCUE":
      return fleets
        ? `Pindah Muatan ke ${fleets} di ${place}`
        : `Pindah Muatan di ${place}`;
    case "COLD_HUB_STAGING":
      return `Titip Sementara di ${place}`;
    case "PARTIAL_SALVAGE":
      return `Selamatkan Sebagian via ${place}`;
    case "IN_ROUTE_SURGE_ABSORPTION":
      return fleets
        ? `Sisipkan ke Rute ${fleets}`
        : `Sisipkan ke Truk Terdekat`;
    case "DEDICATED_HUB_RESERVE":
      return `Kirim Armada Cadangan dari ${place}`;
    default:
      return opt.title || strategyTypeLabel(opt.strategy_type);
  }
}

function optionShortLabel(optionId: string, idx: number): string {
  const upper = optionId.toUpperCase();
  if (upper === "PLAN_A") return "OPSI A";
  if (upper === "PLAN_B") return "OPSI B";
  return `OPSI ${String.fromCharCode(65 + idx)}`;
}

export function HitlDecisionDrawer({
  workspaceId,
  fleets,
  shipments,
  handoffPoints,
  activeRun,
  selectedOptionId,
  hoveredOptionId,
  isResolving,
  isAnalyzing = false,
  lastIdempotentReplay,
  onSelectOption,
  onHoverOption,
  onResolve,
  onRetryFailedRun,
  onQuickStartScenario,
  onOpenAuditModal,
  compact = false,
}: HitlDecisionDrawerProps) {
  const [notes, setNotes] = useState("");
  const [webhookOpen, setWebhookOpen] = useState(false);
  const [copiedWebhook, setCopiedWebhook] = useState(false);
  const [detailsOpenId, setDetailsOpenId] = useState<string | null>(null);

  const activeRunId = activeRun?.id ?? null;
  useEffect(() => {
    setNotes("");
    setWebhookOpen(false);
    setDetailsOpenId(null);
  }, [activeRunId]);

  const handleCopyWebhook = async () => {
    if (!activeRun?.dispatch_webhook_json) return;
    try {
      await navigator.clipboard.writeText(
        JSON.stringify(activeRun.dispatch_webhook_json, null, 2)
      );
      setCopiedWebhook(true);
      window.setTimeout(() => setCopiedWebhook(false), 1800);
    } catch {
      // Ignore clipboard denial gracefully.
    }
  };

  // IDLE STATE: Clean operational readiness banner
  if (!activeRun) {
    const activeFleetsCount = fleets.filter((f) => f.status !== "DISRUPTED").length;
    const coldHubCount = handoffPoints.filter((hp) => hp.point_type === "COLD_HUB").length;
    const totalExposure = shipments.reduce(
      (acc, shp) => acc + toNumber(shp.cargo_value_idr) + toNumber(shp.sla_penalty_idr),
      0
    );

    return (
      <section
        aria-label="Panduan cepat dan kesiapan operasi"
        className={`flex flex-col bg-[#111827] ${
          compact ? "h-full overflow-y-auto p-3.5" : "border-t border-[#1F2937] px-4 py-3"
        }`}
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-xs font-semibold tracking-wide text-slate-100 uppercase">
                Cara Kerja Alira (3 Langkah)
              </h2>
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                {activeFleetsCount}/{fleets.length} Armada • {coldHubCount} Cold-Hub • Eksposur{" "}
                {formatIdrCompact(totalExposure)}
              </span>
            </div>

            <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-300">
              <span className="rounded border border-slate-700/80 bg-[#0B1120] px-2 py-0.5">
                <strong className="text-emerald-400">1.</strong> Pilih skenario gangguan
              </span>
              <span className="text-slate-600">→</span>
              <span className="rounded border border-slate-700/80 bg-[#0B1120] px-2 py-0.5">
                <strong className="text-sky-400">2.</strong> AI cek cuaca, suhu & rute OSRM (~8 dtk)
              </span>
              <span className="text-slate-600">→</span>
              <span className="rounded border border-slate-700/80 bg-[#0B1120] px-2 py-0.5">
                <strong className="text-amber-300">3.</strong> Bandingkan Plan A/B, Setujui & Unduh PDF
              </span>
            </div>
          </div>

          {onQuickStartScenario && (
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={isAnalyzing}
                onClick={() => void onQuickStartScenario("breakdown_thermal")}
                className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white shadow-[0_0_20px_rgba(16,185,129,0.28)] transition-colors hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {isAnalyzing ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Play className="h-3.5 w-3.5 fill-current" />
                )}
                <span>Mulai Simulasi: Truk #04 Mogok</span>
              </button>
              <button
                type="button"
                disabled={isAnalyzing}
                onClick={() => void onQuickStartScenario("weather_flood")}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#334155] bg-[#0B1120] px-2.5 py-2 text-[11px] font-medium text-slate-200 transition-colors hover:border-amber-500/40 hover:text-amber-200 disabled:opacity-60"
              >
                Banjir Bekasi
              </button>
              <button
                type="button"
                disabled={isAnalyzing}
                onClick={() => void onQuickStartScenario("priority_surge")}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#334155] bg-[#0B1120] px-2.5 py-2 text-[11px] font-medium text-slate-200 transition-colors hover:border-sky-500/40 hover:text-sky-200 disabled:opacity-60"
              >
                Vaksin Depok
              </button>
            </div>
          )}
        </div>
      </section>
    );
  }

  // RUNNING STATE: Clean live streaming indicator
  if (activeRun.status === "RUNNING") {
    const latestTrace = activeRun.traces[activeRun.traces.length - 1];
    return (
      <section
        aria-label="Agen sedang menganalisis"
        className={`flex flex-col justify-center bg-[#111827] ${
          compact ? "h-full p-4" : "border-t border-[#1F2937] px-4 py-4"
        }`}
      >
        <div className="flex items-start gap-3 rounded-xl border border-sky-500/30 bg-sky-500/8 p-4">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-sky-500/35 bg-sky-500/15">
            <Loader2 className="h-5 w-5 animate-spin text-sky-400" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-semibold text-slate-50">
                Menganalisis Rute & Risiko Termal…
              </h2>
              <span className="rounded border border-sky-500/35 bg-sky-500/15 px-2 py-0.5 font-mono text-[10px] font-medium text-sky-200 tabular-nums">
                Langkah {activeRun.traces.length}
              </span>
              {activeRun.llm_provider_used && (
                <span className="rounded border border-[#334155] bg-[#0B1120] px-2 py-0.5 font-mono text-[10px] text-slate-300">
                  {activeRun.llm_provider_used}
                </span>
              )}
            </div>
            <p className="mt-1 text-xs leading-relaxed text-slate-300">
              {latestTrace?.summary ??
                "Mengambil data cuaca Open-Meteo, memeriksa kompatibilitas zona suhu, dan menyusun opsi penyelamatan deterministik."}
            </p>
            <p className="mt-1.5 text-[11px] text-slate-500">
              Tidak ada perubahan jadwal armada sebelum Anda menekan tombol persetujuan di gerbang HITL.
            </p>
          </div>
        </div>
      </section>
    );
  }

  // FAILED STATE: Honest fail-closed alert (ZERO fake plans!)
  if (activeRun.status === "FAILED") {
    return (
      <section
        aria-label="Analisis agen gagal"
        className={`flex flex-col justify-center bg-[#111827] ${
          compact ? "h-full p-4" : "border-t border-[#1F2937] px-4 py-4"
        }`}
      >
        <div className="rounded-xl border border-red-500/40 bg-red-500/10 p-4">
          <div className="flex items-start gap-3">
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-red-400" />
            <div className="min-w-0 flex-1">
              <h2 className="text-sm font-semibold text-red-200">
                Analisis Tidak Dapat Diselesaikan (Fail-Closed)
              </h2>
              <p className="mt-1 text-xs leading-relaxed text-red-100/85">
                {activeRun.error_message ||
                  "Antrean layanan penalaran sedang penuh atau mengalami kendala. Tidak ada rencana palsu yang ditampilkan."}
              </p>
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => void onRetryFailedRun()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-red-600 px-3.5 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-red-500"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                  Coba Lagi
                </button>
                <span className="text-[11px] text-slate-400">
                  Jadwal armada tetap aman & tidak berubah.
                </span>
              </div>
            </div>
          </div>
        </div>
      </section>
    );
  }

  // REJECTED_ESCALATED STATE
  if (activeRun.status === "REJECTED_ESCALATED") {
    return (
      <section
        aria-label="Rencana ditolak dan dieskalasi"
        className={`flex flex-col justify-center bg-[#111827] ${
          compact ? "h-full p-4" : "border-t border-[#1F2937] px-4 py-4"
        }`}
      >
        <div className="rounded-xl border border-amber-500/35 bg-amber-500/10 p-4">
          <div className="flex items-start gap-3">
            <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-amber-400" />
            <div className="min-w-0 flex-1">
              <h2 className="text-sm font-semibold text-amber-200">
                Rencana Ditolak & Dieskalasi Manual
              </h2>
              <p className="mt-1 text-xs text-slate-200">
                Dispatcher menolak rekomendasi auto-rerouting AI. Penugasan rute eksisting tidak diubah, sementara insiden yang dilaporkan tetap ditandai untuk eskalasi manual.
              </p>
              {activeRun.hitl_notes && (
                <p className="mt-1.5 rounded-md border border-amber-500/25 bg-[#0B1120] px-2.5 py-1.5 text-[11px] text-slate-300">
                  Catatan: {activeRun.hitl_notes}
                </p>
              )}
              <button
                type="button"
                onClick={onOpenAuditModal}
                className="mt-3 inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/35 bg-emerald-500/10 px-3 py-1.5 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20"
              >
                <ShieldCheck className="h-3.5 w-3.5" />
                Lihat Rantai Audit SHA-256
              </button>
            </div>
          </div>
        </div>
      </section>
    );
  }

  // APPROVED_DISPATCHED STATE
  if (activeRun.status === "APPROVED_DISPATCHED") {
    const approvedOption =
      activeRun.rescue_options_json?.find(
        (opt) => opt.option_id === activeRun.selected_option_id
      ) ?? null;
    const manifestUrl = getManifestPdfUrl(activeRun.id, workspaceId);

    return (
      <section
        aria-label="Rute telah disetujui"
        className={`flex flex-col bg-[#111827] ${
          compact
            ? "h-full overflow-y-auto p-3.5"
            : "max-h-[42vh] overflow-y-auto border-t border-[#1F2937] px-4 py-3.5"
        }`}
      >
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-3.5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-start gap-2.5">
              <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-400" />
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-sm font-semibold text-emerald-100">
                    Rute Disetujui & Dikirim ({activeRun.selected_option_id === "PLAN_B" ? "Opsi B" : "Opsi A"})
                  </h2>
                  {lastIdempotentReplay && (
                    <span className="rounded border border-sky-500/35 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-200">
                      Sudah Tersimpan
                    </span>
                  )}
                </div>
                <p className="mt-0.5 text-xs text-emerald-200/85">
                  {approvedOption
                    ? `${humanizeOptionTitle(approvedOption)}. Estimasi uang diselamatkan ${formatIdr(approvedOption.net_rupiah_saved_idr)}.`
                    : "Jadwal truk sudah diperbarui dan dicatat di log bukti anti-ubah."}
                </p>
                {activeRun.hitl_notes && (
                  <p className="mt-1.5 text-[11px] text-slate-300">
                    Catatan untuk sopir: <span className="italic">{activeRun.hitl_notes}</span>
                  </p>
                )}
              </div>
            </div>

            {approvedOption && (
              <div className="rounded-lg border border-emerald-500/30 bg-[#0B1120]/80 px-3 py-1.5 text-right">
                <div className="text-[10px] text-slate-400">Uang Diselamatkan</div>
                <div className="font-mono text-base font-bold text-emerald-300 tabular-nums">
                  {formatIdr(approvedOption.net_rupiah_saved_idr)}
                </div>
              </div>
            )}
          </div>

          <div className="mt-3 flex flex-wrap items-center gap-2">
            <a
              href={manifestUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white transition-colors hover:bg-emerald-500"
            >
              <FileDown className="h-3.5 w-3.5" />
              Unduh Surat Jalan (PDF)
            </a>

            <button
              type="button"
              onClick={() => setWebhookOpen((prev) => !prev)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#334155] bg-[#0B1120] px-3 py-2 text-xs font-medium text-slate-200 transition-colors hover:bg-slate-800"
              aria-expanded={webhookOpen}
            >
              <span>Data Sistem (JSON)</span>
              {webhookOpen ? (
                <ChevronUp className="h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" />
              )}
            </button>

            <button
              type="button"
              onClick={onOpenAuditModal}
              className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/35 bg-emerald-500/10 px-3 py-2 text-xs font-medium text-emerald-300 transition-colors hover:bg-emerald-500/20"
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              Bukti Log Aman (SHA-256)
            </button>
          </div>

          {webhookOpen && activeRun.dispatch_webhook_json && (
            <div className="mt-3 overflow-hidden rounded-lg border border-[#334155] bg-[#0B1120]">
              <div className="flex items-center justify-between border-b border-[#1F2937] px-3 py-1.5">
                <span className="font-mono text-[10px] font-semibold tracking-wider text-slate-400 uppercase">
                  alira.dispatch.approved
                </span>
                <button
                  type="button"
                  onClick={() => void handleCopyWebhook()}
                  className="inline-flex items-center gap-1 rounded border border-[#334155] bg-[#111827] px-2 py-0.5 text-[10px] text-slate-300 hover:bg-slate-800"
                >
                  {copiedWebhook ? (
                    <>
                      <Check className="h-3 w-3 text-emerald-400" />
                      Tersalin
                    </>
                  ) : (
                    <>
                      <Copy className="h-3 w-3" />
                      Salin JSON
                    </>
                  )}
                </button>
              </div>
              <pre className="max-h-48 overflow-auto p-3 font-mono text-[11px] leading-relaxed text-emerald-200">
                {JSON.stringify(activeRun.dispatch_webhook_json, null, 2)}
              </pre>
            </div>
          )}
        </div>
      </section>
    );
  }

  // PAUSED_AWAITING_HITL STATE: Side-by-Side Plan Comparison & HITL Approval Gate
  const options: RescueOption[] = activeRun.rescue_options_json ?? [];
  const effectiveSelectedId =
    selectedOptionId ?? activeRun.recommended_option_id ?? options[0]?.option_id ?? null;

  return (
    <section
      aria-label="Persetujuan rute penyelamatan"
      className={`flex flex-col bg-[#111827] ${
        compact
          ? "h-full overflow-hidden p-3"
          : "max-h-[44vh] overflow-hidden border-t border-[#1F2937] px-4 py-2.5"
      }`}
    >
      {/* Fixed Header Row (never clips on scroll) */}
      <div className="shrink-0 pb-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-bold tracking-wide text-amber-300 uppercase">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber-400" />
              Perlu Persetujuan Kamu
            </span>
            <h2 className="text-xs font-semibold text-slate-100">
              Pilih Rencana Penyelamatan
            </h2>
          </div>
          <span className="text-[10px] text-slate-400">
            Arahkan mouse ke kartu untuk lihat rute di peta
          </span>
        </div>
        {activeRun.agent_reasoning_summary && (
          <p className="mt-1 text-[11px] leading-snug text-slate-300">
            {activeRun.agent_reasoning_summary}
          </p>
        )}
      </div>

      {/* Scrollable Plan Cards Grid */}
      <div
        className={`min-h-0 flex-1 overflow-y-auto pr-0.5 grid gap-2.5 ${
          options.length <= 1 ? "grid-cols-1" : "grid-cols-1 md:grid-cols-2"
        }`}
      >
        {options.map((opt, idx) => {
          const isPlanA = opt.option_id.toUpperCase() === "PLAN_A" || idx === 0;
          const isRecommended = activeRun.recommended_option_id === opt.option_id;
          const isSelected = effectiveSelectedId === opt.option_id;
          const isHovered = hoveredOptionId === opt.option_id;
          const detailsExpanded = detailsOpenId === opt.option_id;

          const activeBorder = isPlanA
            ? "border-emerald-500/70 bg-emerald-500/8 shadow-[0_0_20px_rgba(16,185,129,0.12)]"
            : "border-sky-400/70 bg-sky-500/8 shadow-[0_0_20px_rgba(56,189,248,0.12)]";
          const idleBorder = isPlanA
            ? "border-[#1F2937] bg-[#0B1120] hover:border-emerald-500/45"
            : "border-[#1F2937] bg-[#0B1120] hover:border-sky-400/45";

          const accentText = isPlanA ? "text-emerald-300" : "text-sky-300";

          return (
            <div
              key={opt.option_id}
              role="button"
              tabIndex={0}
              aria-pressed={isSelected}
              onClick={() => onSelectOption(opt.option_id)}
              onMouseEnter={() => onHoverOption(opt.option_id)}
              onMouseLeave={() => onHoverOption(null)}
              onFocus={() => onHoverOption(opt.option_id)}
              onBlur={() => onHoverOption(null)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onSelectOption(opt.option_id);
                }
              }}
              className={`group flex cursor-pointer flex-col rounded-xl border p-3 text-left transition-all focus-visible:outline-none focus-visible:ring-2 ${
                isPlanA
                  ? "focus-visible:ring-emerald-500"
                  : "focus-visible:ring-sky-400"
              } ${isSelected || isHovered ? activeBorder : idleBorder}`}
            >
              {/* Option Header Badges */}
              <div className="flex flex-wrap items-center justify-between gap-1.5">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span
                    className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-bold ${
                      isPlanA
                        ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                        : "border-sky-400/40 bg-sky-500/15 text-sky-300"
                    }`}
                  >
                    {optionShortLabel(opt.option_id, idx)}
                  </span>
                  {isRecommended && (
                    <span className="inline-flex items-center gap-1 rounded border border-emerald-400/40 bg-emerald-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-200">
                      <Sparkles className="h-2.5 w-2.5" />
                      Pilihan Terbaik
                    </span>
                  )}
                  {opt.avoided_hazard && (
                    <span className="rounded border border-amber-500/35 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-200">
                      Memutar Hindari Banjir
                    </span>
                  )}
                  {opt.is_fallback && (
                    <span className="rounded border border-amber-500/35 bg-amber-500/12 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                      Rute Perkiraan
                    </span>
                  )}
                </div>

                <span
                  className={`flex h-4.5 w-4.5 shrink-0 items-center justify-center rounded-full border ${
                    isSelected
                      ? isPlanA
                        ? "border-emerald-400 bg-emerald-500 text-[#0B1120]"
                        : "border-sky-300 bg-sky-400 text-[#0B1120]"
                      : "border-slate-600 bg-transparent"
                  }`}
                >
                  {isSelected && <Check className="h-3 w-3 stroke-[3]" />}
                </span>
              </div>

              {/* Plain-Language Title */}
              <div className="mt-1.5">
                <h3 className="text-xs font-semibold text-slate-50">
                  {humanizeOptionTitle(opt)}
                </h3>
                <p className="mt-0.5 text-[11px] leading-snug text-slate-400">
                  {opt.summary}
                </p>
              </div>

              {/* Hero Metric: Uang Diselamatkan */}
              <div className="mt-2 flex items-baseline justify-between rounded-lg border border-[#1F2937] bg-[#111827]/90 px-2.5 py-1.5">
                <span className="text-[10px] font-medium tracking-wide text-slate-400 uppercase">
                  Uang Diselamatkan
                </span>
                <span
                  className={`font-mono text-base font-bold tabular-nums ${
                    toNumber(opt.net_rupiah_saved_idr) < 0
                      ? "text-red-300"
                      : accentText
                  }`}
                >
                  {formatIdr(opt.net_rupiah_saved_idr)}
                </span>
              </div>

              {/* Human-Readable Key Metrics Grid */}
              <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-[11px] text-slate-300 tabular-nums">
                <div className="flex items-center gap-1.5" title="Lokasi titik pindah aman">
                  <Snowflake className="h-3 w-3 shrink-0 text-cyan-400" />
                  <span className="truncate text-[11px]">
                    {opt.handoff_point_name || opt.handoff_point_code}
                  </span>
                </div>
                <div className="flex items-center gap-1.5" title="Biaya bensin tambahan">
                  <Fuel className="h-3 w-3 shrink-0 text-slate-400" />
                  <span className="truncate font-mono text-[11px]">
                    Bensin +{formatIdrCompact(opt.extra_fuel_cost_idr)}
                  </span>
                </div>
                <div className="flex items-center gap-1.5" title="Truk penyelamat yang dipakai">
                  <Truck className="h-3 w-3 shrink-0 text-slate-400" />
                  <span className="truncate text-[11px]">
                    Truk: <strong className="font-mono text-slate-100">{(opt.assigned_fleets ?? []).join(", ") || "—"}</strong>
                  </span>
                </div>
                <div className="flex items-center gap-1.5" title="Perkiraan waktu selesai">
                  <Clock className="h-3 w-3 shrink-0 text-slate-400" />
                  <span className="truncate font-mono text-[11px]">
                    Selesai ~{formatMinutes(opt.estimated_total_min)}
                  </span>
                </div>
                <div className="flex items-center gap-1.5">
                  <Route className="h-3 w-3 shrink-0 text-emerald-400" />
                  <span
                    className={`text-[11px] ${
                      opt.late_shipments_count > 0 ? "text-amber-300" : "text-emerald-300"
                    }`}
                  >
                    {opt.late_shipments_count === 0
                      ? "Semua tepat waktu"
                      : `${opt.late_shipments_count} kiriman terlambat`}
                  </span>
                </div>
                <div className="flex items-center gap-1.5">
                  <span
                    className={`text-[11px] ${
                      opt.existing_shipments_delayed > 0
                        ? "text-amber-300"
                        : "text-slate-400"
                    }`}
                  >
                    {opt.existing_shipments_delayed === 0
                      ? "0 kiriman lain terganggu"
                      : `${opt.existing_shipments_delayed} kiriman lain ikut telat`}
                  </span>
                </div>
              </div>

              {/* Extra Thermal / Compatibility Pill Row */}
              <div className="mt-2 flex flex-wrap items-center justify-between gap-1.5 border-t border-[#1F2937] pt-1.5 text-[10px]">
                <span className="inline-flex items-center gap-1 text-emerald-300">
                  <ShieldCheck className="h-3 w-3" />
                  {toNumber(opt.spoilage_loss_idr) === 0
                    ? "Muatan aman (0% basi)"
                    : `Risiko basi ${formatIdrCompact(opt.spoilage_loss_idr)}`}
                  <span className="text-slate-400">• +{formatKm(opt.extra_distance_km)}</span>
                </span>

                {(opt.driver_instructions || opt.client_notice_draft) && (
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setDetailsOpenId((prev) =>
                        prev === opt.option_id ? null : opt.option_id
                      );
                    }}
                    className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-slate-300 hover:bg-slate-800 hover:text-slate-100"
                  >
                    <MessageSquareText className="h-3 w-3" />
                    Pesan Sopir
                    {detailsExpanded ? (
                      <ChevronUp className="h-3 w-3" />
                    ) : (
                      <ChevronDown className="h-3 w-3" />
                    )}
                  </button>
                )}
              </div>

              {detailsExpanded && (opt.driver_instructions || opt.client_notice_draft) && (
                <div
                  className="mt-2 space-y-1.5 rounded-lg border border-[#1F2937] bg-[#0B1120] p-2.5 text-[11px]"
                  onClick={(e) => e.stopPropagation()}
                >
                  {opt.driver_instructions && (
                    <div>
                      <div className="text-[10px] font-semibold text-slate-400 uppercase">
                        Instruksi untuk Sopir
                      </div>
                      <p className="mt-0.5 leading-relaxed text-slate-200">
                        {opt.driver_instructions}
                      </p>
                    </div>
                  )}
                  {opt.client_notice_draft && (
                    <div className="border-t border-[#1F2937] pt-1.5">
                      <div className="text-[10px] font-semibold text-slate-400 uppercase">
                        Pesan untuk Pelanggan
                      </div>
                      <p className="mt-0.5 leading-relaxed text-slate-300">
                        {opt.client_notice_draft}
                      </p>
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Fixed Bottom Action Bar (always visible) */}
      <div className="mt-2.5 flex shrink-0 flex-col gap-2 border-t border-[#1F2937] pt-2.5 sm:flex-row sm:items-center">
        <input
          type="text"
          maxLength={1000}
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          placeholder="Catatan untuk sopir (opsional), mis. 'Hubungi gudang Cibubur dulu'…"
          aria-label="Catatan untuk sopir"
          className="min-w-0 flex-1 rounded-lg border border-[#334155] bg-[#0B1120] px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none focus:ring-1 focus:ring-emerald-500"
        />

        <div className="flex shrink-0 items-center gap-2">
          <button
            type="button"
            disabled={isResolving}
            onClick={() => void onResolve("REJECT", notes.trim())}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs font-semibold text-red-200 transition-colors hover:bg-red-500/20 disabled:cursor-not-allowed disabled:opacity-55 sm:flex-initial"
          >
            <XCircle className="h-3.5 w-3.5" />
            <span>Tolak & Tangani Manual</span>
          </button>

          <button
            type="button"
            disabled={isResolving || !effectiveSelectedId}
            onClick={() => void onResolve("APPROVE", notes.trim())}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white shadow-[0_0_16px_rgba(16,185,129,0.22)] transition-colors hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-55 sm:flex-initial"
          >
            {isResolving ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <CheckCircle2 className="h-3.5 w-3.5" />
            )}
            <span>Setujui & Kirim Rute</span>
          </button>
        </div>
      </div>
    </section>
  );
}
