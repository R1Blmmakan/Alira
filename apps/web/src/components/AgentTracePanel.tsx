"use client";

import { useEffect, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BrainCircuit,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Cpu,
  GitBranch,
  Hand,
  Radio,
  Send,
  Wrench,
} from "lucide-react";
import type { TraceResponse } from "@/lib/types";

interface AgentTracePanelProps {
  traces: TraceResponse[];
  providerLabel: string | null;
  runStatus: string | null;
  streamState: "idle" | "connecting" | "live" | "closed" | "error";
  compact?: boolean;
}

function humanToolName(toolName: string): string {
  switch (toolName) {
    case "resolve_incident_context":
      return "Identifikasi Truk & Lokasi";
    case "fetch_live_weather_risk":
      return "Cek Cuaca Langsung (Open-Meteo)";
    case "inspect_cargo_and_thermal_exposure":
      return "Hitung Waktu Basi & Risiko Rugi";
    case "find_rescue_candidates_and_safe_handoffs":
      return "Cari Truk & Titik Pindah Aman";
    case "solve_split_load_rescue":
      return "Susun Rute Pindah Muatan";
    case "solve_cold_hub_emergency_staging":
      return "Susun Rute Gudang Dingin";
    case "solve_surge_order_absorption":
      return "Sisipkan Order Vaksin Darurat";
    case "request_hitl_dispatch_gate":
      return "Minta Persetujuan Operator";
    default:
      return toolName;
  }
}

function stepMeta(stepType: string): {
  label: string;
  badgeClass: string;
  dotClass: string;
  icon: React.ReactNode;
} {
  switch (stepType.toUpperCase()) {
    case "PLAN":
      return {
        label: "Rencana",
        badgeClass: "border-sky-500/35 bg-sky-500/12 text-sky-300",
        dotClass: "bg-sky-400",
        icon: <BrainCircuit className="h-3 w-3" />,
      };
    case "TOOL_CALL":
      return {
        label: "Cek Data",
        badgeClass: "border-indigo-500/35 bg-indigo-500/12 text-indigo-300",
        dotClass: "bg-indigo-400",
        icon: <Wrench className="h-3 w-3" />,
      };
    case "TOOL_RESULT":
      return {
        label: "Hasil",
        badgeClass: "border-emerald-500/35 bg-emerald-500/12 text-emerald-300",
        dotClass: "bg-emerald-400",
        icon: <CheckCircle2 className="h-3 w-3" />,
      };
    case "ADAPTIVE_BRANCH":
      return {
        label: "Ganti Strategi",
        badgeClass: "border-amber-500/45 bg-amber-500/15 text-amber-200",
        dotClass: "bg-amber-400",
        icon: <GitBranch className="h-3 w-3" />,
      };
    case "HITL_PAUSE":
      return {
        label: "Tunggu Izin",
        badgeClass: "border-amber-400/50 bg-amber-500/20 text-amber-100",
        dotClass: "bg-amber-400",
        icon: <Hand className="h-3 w-3" />,
      };
    case "DISPATCH_EXEC":
      return {
        label: "Terkirim",
        badgeClass: "border-emerald-400/50 bg-emerald-500/20 text-emerald-100",
        dotClass: "bg-emerald-400",
        icon: <Send className="h-3 w-3" />,
      };
    case "ERROR":
      return {
        label: "Kendala",
        badgeClass: "border-red-500/45 bg-red-500/15 text-red-200",
        dotClass: "bg-red-500",
        icon: <AlertTriangle className="h-3 w-3" />,
      };
    default:
      return {
        label: stepType,
        badgeClass: "border-slate-600 bg-slate-800 text-slate-300",
        dotClass: "bg-slate-400",
        icon: <Activity className="h-3 w-3" />,
      };
  }
}

export function AgentTracePanel({
  traces,
  providerLabel,
  runStatus,
  streamState,
  compact = false,
}: AgentTracePanelProps) {
  const [expandedSteps, setExpandedSteps] = useState<Record<number, boolean>>({});
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const autoScrollRef = useRef(true);

  const toggleStep = (stepIndex: number) => {
    setExpandedSteps((prev) => ({ ...prev, [stepIndex]: !prev[stepIndex] }));
  };

  useEffect(() => {
    if (traces.length === 0) {
      setExpandedSteps({});
    }
  }, [traces.length]);

  useEffect(() => {
    if (!autoScrollRef.current || !scrollRef.current) return;
    scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [traces.length]);

  const handleScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const distanceToBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    autoScrollRef.current = distanceToBottom < 64;
  };

  const statusPill = (() => {
    if (streamState === "live" || runStatus === "RUNNING") {
      return (
        <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/35 bg-emerald-500/12 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
          <Radio className="h-2.5 w-2.5 animate-pulse" />
          Live SSE
        </span>
      );
    }
    if (streamState === "connecting") {
      return (
        <span className="inline-flex items-center gap-1 rounded-full border border-sky-500/35 bg-sky-500/12 px-2 py-0.5 text-[10px] font-medium text-sky-300">
          Koneksi…
        </span>
      );
    }
    if (streamState === "error") {
      return (
        <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/35 bg-amber-500/12 px-2 py-0.5 text-[10px] font-medium text-amber-300">
          Re-sync
        </span>
      );
    }
    return (
      <span className="rounded-full border border-[#334155] bg-[#0B1120] px-2 py-0.5 font-mono text-[10px] text-slate-400 tabular-nums">
        {traces.length} langkah
      </span>
    );
  })();

  return (
    <aside
      aria-label="Jejak penalaran agen live SSE"
      className={`flex flex-col bg-[#111827] ${
        compact ? "h-full" : "h-full border-l border-[#1F2937]"
      }`}
    >
      {/* Header */}
      <div className="shrink-0 space-y-1.5 border-b border-[#1F2937] px-3.5 py-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <BrainCircuit className="h-4 w-4 text-sky-400" />
            <h2 className="text-xs font-semibold tracking-wide text-slate-100 uppercase">
              Langkah Kerja AI
            </h2>
          </div>
          {statusPill}
        </div>

        {/* Active LLM Provider Pill */}
        {providerLabel && (
          <div className="flex items-center gap-1.5 rounded-md border border-[#1F2937] bg-[#0B1120] px-2 py-1 text-[10px]">
            <Cpu className="h-3 w-3 shrink-0 text-sky-400" />
            <span className="text-slate-400">Model AI:</span>
            <span className="truncate font-mono font-medium text-sky-300">
              {providerLabel}
            </span>
          </div>
        )}
      </div>

      {/* Trace Timeline */}
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="min-h-0 flex-1 overflow-y-auto p-3"
      >
        {traces.length === 0 ? (
          <div className="flex h-full min-h-[180px] flex-col items-center justify-center rounded-xl border border-dashed border-[#334155] bg-[#0B1120]/50 p-5 text-center">
            <BrainCircuit className="h-7 w-7 text-slate-600" />
            <p className="mt-2.5 text-xs font-medium text-slate-200">
              AI siap menganalisis gangguan
            </p>
            <p className="mt-1 max-w-[230px] text-[11px] leading-relaxed text-slate-400">
              Klik tombol simulasi di bawah peta. Semua langkah AI — mulai dari cek cuaca, hitung waktu basi, sampai rute jalan raya — akan tampil transparan di sini.
            </p>
          </div>
        ) : (
          <ol className="relative space-y-2.5 border-l border-[#1F2937] pl-4">
            {traces.map((trace) => {
              const meta = stepMeta(trace.step_type);
              const isExpanded = Boolean(expandedSteps[trace.step_index]);
              const hasJson =
                trace.input_json !== null || trace.output_json !== null;

              return (
                <li key={`${trace.run_id}-${trace.step_index}`} className="relative">
                  <span
                    className={`absolute top-3 -left-[20.5px] h-2.5 w-2.5 rounded-full border-2 border-[#111827] ${meta.dotClass}`}
                  />

                  <div
                    className={`rounded-lg border p-2.5 transition-colors ${
                      trace.step_type === "ADAPTIVE_BRANCH"
                        ? "border-amber-500/35 bg-amber-500/7"
                        : trace.step_type === "HITL_PAUSE"
                          ? "border-amber-400/40 bg-amber-500/10"
                          : trace.step_type === "ERROR"
                            ? "border-red-500/35 bg-red-500/8"
                            : "border-[#1F2937] bg-[#0B1120]/90"
                    }`}
                  >
                    {/* Meta Header */}
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <div className="flex flex-wrap items-center gap-1">
                        <span className="font-mono text-[10px] font-semibold text-slate-500 tabular-nums">
                          #{trace.step_index}
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[9px] font-bold tracking-wide uppercase ${meta.badgeClass}`}
                        >
                          {meta.icon}
                          {meta.label}
                        </span>
                        {trace.is_fallback && (
                          <span className="rounded border border-amber-500/45 bg-amber-500/18 px-1.5 py-0.5 text-[9px] font-semibold text-amber-300">
                            Mode Cadangan
                          </span>
                        )}
                      </div>

                      {trace.duration_ms > 0 && (
                        <span className="font-mono text-[10px] text-slate-400 tabular-nums">
                          {trace.duration_ms} ms
                        </span>
                      )}
                    </div>

                    {/* Human Tool Name */}
                    {trace.tool_name && (
                      <div className="mt-1.5 text-[11px] font-semibold text-cyan-300">
                        {humanToolName(trace.tool_name)}
                      </div>
                    )}

                    {/* Summary */}
                    <p className="mt-1 text-[11px] leading-relaxed text-slate-200">
                      {trace.summary}
                    </p>

                    {/* Expandable Technical JSON Payload */}
                    {hasJson && (
                      <div className="mt-2">
                        <button
                          type="button"
                          onClick={() => toggleStep(trace.step_index)}
                          aria-expanded={isExpanded}
                          className="inline-flex items-center gap-1 rounded border border-[#334155] bg-[#111827] px-2 py-0.5 text-[10px] font-medium text-slate-300 transition-colors hover:bg-slate-800 hover:text-slate-100"
                        >
                          {isExpanded ? (
                            <ChevronDown className="h-3 w-3" />
                          ) : (
                            <ChevronRight className="h-3 w-3" />
                          )}
                          <span>
                            {isExpanded
                              ? "Tutup Detail Teknis"
                              : "Detail Teknis (JSON)"}
                          </span>
                        </button>

                        {isExpanded && (
                          <div className="mt-2 space-y-2 rounded-md border border-[#1F2937] bg-[#070B14] p-2">
                            {trace.tool_name && (
                              <div className="font-mono text-[10px] text-slate-400">
                                Tool: <span className="text-cyan-300">{trace.tool_name}</span>
                              </div>
                            )}
                            {trace.input_json !== null && (
                              <div>
                                <div className="mb-1 font-mono text-[9px] font-semibold tracking-wider text-slate-500 uppercase">
                                  Input
                                </div>
                                <pre className="max-h-40 overflow-auto font-mono text-[10px] leading-relaxed text-sky-200">
                                  {JSON.stringify(trace.input_json, null, 2)}
                                </pre>
                              </div>
                            )}
                            {trace.output_json !== null && (
                              <div
                                className={
                                  trace.input_json !== null
                                    ? "border-t border-[#1F2937] pt-2"
                                    : ""
                                }
                              >
                                <div className="mb-1 font-mono text-[9px] font-semibold tracking-wider text-slate-500 uppercase">
                                  Output
                                </div>
                                <pre className="max-h-48 overflow-auto font-mono text-[10px] leading-relaxed text-emerald-200">
                                  {JSON.stringify(trace.output_json, null, 2)}
                                </pre>
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </li>
              );
            })}
          </ol>
        )}
      </div>
    </aside>
  );
}
