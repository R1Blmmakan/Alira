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
        aria-label="Dispatch telah disetujui"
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
                    Dispatch Disetujui & Dieksekusi ({activeRun.selected_option_id ?? "PLAN"})
                  </h2>
                  {lastIdempotentReplay && (
                    <span className="rounded border border-sky-500/35 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-200">
                      Idempotent Replay
                    </span>
                  )}
                </div>
                <p className="mt-0.5 text-xs text-emerald-200/85">
                  {approvedOption
                    ? `${strategyTypeLabel(approvedOption.strategy_type)} melalui ${approvedOption.handoff_point_name}. Estimasi penghematan bersih ${formatIdr(approvedOption.net_rupiah_saved_idr)}.`
                    : "Jadwal armada telah diperbarui secara atomik dan tercatat permanen di log audit SHA-256."}
                </p>
                {activeRun.hitl_notes && (
                  <p className="mt-1.5 text-[11px] text-slate-300">
                    Catatan dispatcher: <span className="italic">{activeRun.hitl_notes}</span>
                  </p>
                )}
              </div>
            </div>

            {approvedOption && (
              <div className="rounded-lg border border-emerald-500/30 bg-[#0B1120]/80 px-3 py-1.5 text-right">
                <div className="text-[10px] text-slate-400">Net Rupiah Diselamatkan</div>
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
              Download Manifest PDF
            </a>

            <button
              type="button"
              onClick={() => setWebhookOpen((prev) => !prev)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#334155] bg-[#0B1120] px-3 py-2 text-xs font-medium text-slate-200 transition-colors hover:bg-slate-800"
              aria-expanded={webhookOpen}
            >
              <span>Lihat Dispatch Webhook JSON</span>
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
              Rantai Audit SHA-256 Terverifikasi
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
      aria-label="Keputusan persetujuan manusia HITL"
      className={`flex flex-col bg-[#111827] ${
        compact
          ? "h-full overflow-y-auto p-3"
          : "max-h-[46vh] overflow-y-auto border-t border-[#1F2937] px-4 py-3"
      }`}
    >
      {/* Header Row */}
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-bold tracking-wide text-amber-300 uppercase">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber-400" />
              Menunggu Persetujuan HITL
            </span>
            <h2 className="text-xs font-semibold text-slate-100">
              Pilih Rencana Penyelamatan (Hover/Klik untuk Pratinjau Rute)
            </h2>
          </div>
          {activeRun.agent_reasoning_summary && (
            <p className="mt-1 line-clamp-2 text-[11px] leading-relaxed text-slate-400">
              {activeRun.agent_reasoning_summary}
            </p>
          )}
        </div>
      </div>

      {/* Plan Cards Grid */}
      <div className="grid gap-2.5 md:grid-cols-2">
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
                    {opt.option_id.replace("_", " ")}
                  </span>
                  {isRecommended && (
                    <span className="inline-flex items-center gap-1 rounded border border-emerald-400/40 bg-emerald-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-200">
                      <Sparkles className="h-2.5 w-2.5" />
                      Rekomendasi Agen
                    </span>
                  )}
                  {opt.avoided_hazard && (
                    <span className="rounded border border-amber-500/35 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-200">
                      Bypass Banjir
                    </span>
                  )}
                  {opt.is_fallback && (
                    <span className="rounded border border-amber-500/35 bg-amber-500/12 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                      Estimasi Fallback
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

              {/* Title */}
              <div className="mt-2">
                <h3 className="text-xs font-semibold text-slate-50">
                  {opt.title || strategyTypeLabel(opt.strategy_type)}
                </h3>
                <p className="mt-0.5 text-[11px] leading-snug text-slate-400">
                  {opt.summary}
                </p>
              </div>

              {/* Hero Metric: Net Rupiah Diselamatkan */}
              <div className="mt-2.5 flex items-baseline justify-between rounded-lg border border-[#1F2937] bg-[#111827]/90 px-2.5 py-2">
                <span className="text-[10px] font-medium tracking-wide text-slate-400 uppercase">
                  Net Rupiah Diselamatkan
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

              {/* Compact Key Metrics Grid */}
              <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-[11px] text-slate-300 tabular-nums sm:grid-cols-3">
                <div className="flex items-center gap-1" title="Titik handoff / Cold-Hub aman">
                  <Snowflake className="h-3 w-3 shrink-0 text-cyan-400" />
                  <span className="truncate font-mono text-[10px]">
                    {opt.handoff_point_code}
                  </span>
                </div>
                <div className="flex items-center gap-1" title="Biaya BBM / surcharge tambahan">
                  <Fuel className="h-3 w-3 shrink-0 text-slate-400" />
                  <span className="truncate font-mono text-[10px]">
                    {formatIdrCompact(opt.extra_fuel_cost_idr)}
                  </span>
                </div>
                <div className="flex items-center gap-1" title="Estimasi selesai total">
                  <Clock className="h-3 w-3 shrink-0 text-slate-400" />
                  <span className="truncate font-mono text-[10px]">
                    {formatMinutes(opt.estimated_total_min)}
                  </span>
                </div>
                <div className="flex items-center gap-1" title="Armada penyelamat / hub">
                  <Truck className="h-3 w-3 shrink-0 text-slate-400" />
                  <span className="truncate font-mono text-[10px]">
                    {(opt.assigned_fleets ?? []).join(", ") || "—"}
                  </span>
                </div>
                <div className="flex items-center gap-1" title="Muatan terlambat SLA">
                  <Route className="h-3 w-3 shrink-0 text-amber-400" />
                  <span
                    className={`font-mono text-[10px] ${
                      opt.late_shipments_count > 0 ? "text-amber-300" : "text-emerald-300"
                    }`}
                  >
                    {opt.late_shipments_count} terlambat
                  </span>
                </div>
                <div className="flex items-center gap-1" title="Dampak keterlambatan ke muatan eksisting">
                  <span
                    className={`font-mono text-[10px] ${
                      opt.existing_shipments_delayed > 0
                        ? "text-amber-300"
                        : "text-slate-400"
                    }`}
                  >
                    Ripple: {opt.existing_shipments_delayed}
                  </span>
                </div>
              </div>

              {/* Extra Thermal / Compatibility Pill Row */}
              <div className="mt-2 flex flex-wrap items-center justify-between gap-1.5 border-t border-[#1F2937] pt-2 text-[10px]">
                <span className="inline-flex items-center gap-1 text-emerald-300">
                  <ShieldCheck className="h-3 w-3" />
                  {toNumber(opt.spoilage_loss_idr) === 0
                    ? "0% Kerusakan Suhu"
                    : `Risiko Suhu ${formatIdrCompact(opt.spoilage_loss_idr)}`}
                  <span className="text-slate-500">• {formatKm(opt.extra_distance_km)} ekstra</span>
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
                    Instruksi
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
                        Instruksi Pengemudi
                      </div>
                      <p className="mt-0.5 leading-relaxed text-slate-200">
                        {opt.driver_instructions}
                      </p>
                    </div>
                  )}
                  {opt.client_notice_draft && (
                    <div className="border-t border-[#1F2937] pt-1.5">
                      <div className="text-[10px] font-semibold text-slate-400 uppercase">
                        Draf Notifikasi Klien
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

      {/* Dispatcher Notes + Action Buttons */}
      <div className="mt-3 flex flex-col gap-2 border-t border-[#1F2937] pt-3 sm:flex-row sm:items-center">
        <input
          type="text"
          maxLength={1000}
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          placeholder="Catatan dispatcher opsional (mis. 'Konfirmasi driver via radio')…"
          aria-label="Catatan dispatcher"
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
            <span>Tolak & Eskalasi Manual</span>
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
            <span>Setujui & Dispatch</span>
          </button>
        </div>
      </div>
    </section>
  );
}
