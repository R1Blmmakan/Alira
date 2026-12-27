"use client";

import { useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  Clock,
  Package,
  Snowflake,
  ThermometerSnowflake,
  Truck,
  User,
} from "lucide-react";
import type {
  AgentRunResponse,
  FleetResponse,
  ShipmentResponse,
} from "@/lib/types";
import {
  formatIdrCompact,
  formatMinutes,
  formatTempC,
  formatWeightKg,
  toNumber,
} from "@/lib/workspace";

interface FleetSidebarProps {
  fleets: FleetResponse[];
  shipments: ShipmentResponse[];
  activeRun: AgentRunResponse | null;
  highlightedFleetCodes: string[];
  focusedFleetCode: string | null;
  onSelectFleet: (fleetCode: string) => void;
  compact?: boolean;
}

function zoneLabel(zone: string): string {
  switch (zone.toUpperCase()) {
    case "DUAL_ZONE":
      return "Beku + Dingin";
    case "FROZEN":
      return "Beku";
    case "CHILLED":
      return "Dingin";
    default:
      return "Biasa";
  }
}

function zoneBadgeStyle(zone: string): string {
  switch (zone.toUpperCase()) {
    case "DUAL_ZONE":
      return "border-violet-500/35 bg-violet-500/12 text-violet-300";
    case "FROZEN":
      return "border-sky-500/35 bg-sky-500/12 text-sky-300";
    case "CHILLED":
      return "border-cyan-500/35 bg-cyan-500/12 text-cyan-300";
    default:
      return "border-slate-600/40 bg-slate-800 text-slate-300";
  }
}

function statusPillMeta(status: string): { label: string; className: string } {
  switch (status.toUpperCase()) {
    case "DISRUPTED":
      return {
        label: "GANGGUAN",
        className:
          "border-red-500/45 bg-red-500/15 text-red-300 shadow-[0_0_8px_rgba(239,68,68,0.2)]",
      };
    case "RESCUE_ASSIGNED":
      return {
        label: "PENYELAMATAN",
        className: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
      };
    default:
      return {
        label: "AKTIF",
        className: "border-slate-700 bg-slate-800/80 text-slate-300",
      };
  }
}

function shipmentStatusLabel(status: string): string {
  switch (status.toUpperCase()) {
    case "IN_TRANSIT":
      return "Jalan";
    case "AT_RISK":
      return "Berisiko";
    case "REROUTED":
      return "Dialihkan";
    case "STAGED_AT_HUB":
      return "Di Cold-Hub";
    case "UNASSIGNED":
      return "Belum Ada Truk";
    case "DELIVERED":
      return "Selesai";
    default:
      return status;
  }
}

export function FleetSidebar({
  fleets,
  shipments,
  activeRun,
  highlightedFleetCodes,
  focusedFleetCode,
  onSelectFleet,
  compact = false,
}: FleetSidebarProps) {
  const [expandedFleetIds, setExpandedFleetIds] = useState<Record<string, boolean>>({});

  const toggleExpand = (fleetId: string) => {
    setExpandedFleetIds((prev) => ({ ...prev, [fleetId]: !prev[fleetId] }));
  };

  const shipmentsByFleet = new Map<string, ShipmentResponse[]>();
  const unassignedShipments: ShipmentResponse[] = [];

  for (const shp of shipments) {
    if (!shp.fleet_id) {
      unassignedShipments.push(shp);
      continue;
    }
    const existing = shipmentsByFleet.get(shp.fleet_id) ?? [];
    existing.push(shp);
    shipmentsByFleet.set(shp.fleet_id, existing);
  }

  const disruptedId =
    activeRun &&
    activeRun.status !== "FAILED" &&
    activeRun.status !== "REJECTED_ESCALATED"
      ? activeRun.incident?.disrupted_fleet_id ?? null
      : null;

  const surgeId =
    activeRun &&
    activeRun.status !== "FAILED" &&
    activeRun.status !== "REJECTED_ESCALATED"
      ? activeRun.incident?.surge_shipment_id ?? null
      : null;

  const totalCargoExposure = shipments.reduce(
    (sum, s) => sum + toNumber(s.cargo_value_idr) + toNumber(s.sla_penalty_idr),
    0
  );

  return (
    <aside
      aria-label="Kesehatan armada dan muatan"
      className={`flex flex-col bg-[#111827] ${
        compact ? "h-full" : "h-full border-r border-[#1F2937]"
      }`}
    >
      <div className="flex shrink-0 items-center justify-between border-b border-[#1F2937] px-3.5 py-2.5">
        <div className="flex items-center gap-2">
          <Truck className="h-4 w-4 text-emerald-400" />
          <h2 className="text-xs font-semibold tracking-wide text-slate-100 uppercase">
            Armada & Muatan
          </h2>
        </div>
        <span className="rounded border border-[#334155] bg-[#0B1120] px-1.5 py-0.5 font-mono text-[10px] text-slate-300 tabular-nums">
          {fleets.length} Unit
        </span>
      </div>

      {/* Compact Corridor Exposure Strip */}
      <div className="flex shrink-0 items-center justify-between border-b border-[#1F2937] bg-[#0F172A]/70 px-3.5 py-2 text-[11px]">
        <span className="text-slate-400">Total Nilai Muatan</span>
        <span className="font-mono font-semibold text-slate-100 tabular-nums">
          {formatIdrCompact(totalCargoExposure)}
        </span>
      </div>

      <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-2.5">
        {/* Unassigned Surge Orders */}
        {unassignedShipments.length > 0 && (
          <div className="space-y-1.5 pb-1">
            {unassignedShipments.map((shp) => {
              const isActiveSurge = surgeId === shp.id;
              return (
                <div
                  key={shp.id}
                  className={`rounded-lg border p-2.5 transition-colors ${
                    isActiveSurge
                      ? "border-sky-500/50 bg-sky-500/12 shadow-[0_0_14px_rgba(56,189,248,0.12)]"
                      : "border-amber-500/35 bg-amber-500/8"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="font-mono text-[11px] font-semibold text-sky-300">
                      {shp.tracking_code}
                    </span>
                    <span
                      className={`rounded border px-1.5 py-0.5 text-[9px] font-semibold uppercase ${
                        isActiveSurge
                          ? "border-sky-400/40 bg-sky-500/20 text-sky-200"
                          : "border-amber-500/40 bg-amber-500/15 text-amber-300"
                      }`}
                    >
                      {isActiveSurge ? "ORDER DARURAT" : shipmentStatusLabel(shp.status)}
                    </span>
                  </div>
                  <p className="mt-1 truncate text-xs font-medium text-slate-100">
                    {shp.cargo_name}
                  </p>
                  <div className="mt-1.5 flex items-center justify-between text-[10px] text-slate-300">
                    <span className="flex items-center gap-1 tabular-nums">
                      <Clock className="h-3 w-3 text-amber-400" />
                      Batas {formatMinutes(shp.sla_deadline_minutes_from_now)}
                    </span>
                    <span className="font-mono text-amber-300 tabular-nums">
                      Denda {formatIdrCompact(shp.sla_penalty_idr)}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {/* Fleet Cards */}
        {fleets.map((fleet) => {
          const fleetShipments = (shipmentsByFleet.get(fleet.id) ?? []).sort(
            (a, b) => a.stop_sequence - b.stop_sequence
          );
          const usedKg = toNumber(fleet.used_load_kg);
          const capKg = Math.max(1, toNumber(fleet.capacity_kg));
          const loadPct = Math.min(100, Math.round((usedKg / capKg) * 100));
          const freeKg = Math.max(0, capKg - usedKg);

          const isVisuallyDisrupted =
            fleet.status === "DISRUPTED" || disruptedId === fleet.id;
          const isPreviewRescue =
            !isVisuallyDisrupted && highlightedFleetCodes.includes(fleet.code);
          const effectiveStatus = isVisuallyDisrupted
            ? "DISRUPTED"
            : isPreviewRescue || fleet.status === "RESCUE_ASSIGNED"
              ? "RESCUE_ASSIGNED"
              : fleet.status;

          const pill = statusPillMeta(effectiveStatus);
          const isExpanded = Boolean(expandedFleetIds[fleet.id]);
          const isFocused = focusedFleetCode === fleet.code;

          const frozenWarn =
            fleet.frozen_temp_c !== null &&
            toNumber(fleet.frozen_temp_c) > -14.5;
          const chilledWarn =
            fleet.chilled_temp_c !== null &&
            toNumber(fleet.chilled_temp_c) > 3.5;

          const capacityBarColor =
            loadPct >= 85
              ? "bg-amber-500"
              : isVisuallyDisrupted
                ? "bg-red-500"
                : effectiveStatus === "RESCUE_ASSIGNED"
                  ? "bg-emerald-500"
                  : "bg-sky-500";

          return (
            <div
              key={fleet.id}
              className={`rounded-lg border transition-all ${
                isVisuallyDisrupted
                  ? "border-red-500/45 bg-red-500/7"
                  : isPreviewRescue
                    ? "border-emerald-500/45 bg-emerald-500/8"
                    : isFocused
                      ? "border-slate-500 bg-slate-800/60"
                      : "border-[#1F2937] bg-[#0F172A]/85 hover:border-[#334155]"
              }`}
            >
              {/* Card Header */}
              <div
                className="cursor-pointer p-2.5"
                onClick={() => onSelectFleet(fleet.code)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onSelectFleet(fleet.code);
                  }
                }}
              >
                <div className="flex items-center justify-between gap-1.5">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <span
                      className={`h-2 w-2 shrink-0 rounded-full ${
                        isVisuallyDisrupted
                          ? "animate-pulse bg-red-500"
                          : effectiveStatus === "RESCUE_ASSIGNED"
                            ? "bg-emerald-400"
                            : "bg-slate-400"
                      }`}
                    />
                    <span className="font-mono text-xs font-bold text-slate-50">
                      {fleet.code}
                    </span>
                    <span
                      className={`rounded border px-1.5 py-0.5 text-[9px] font-semibold ${zoneBadgeStyle(fleet.temp_zone)}`}
                    >
                      {zoneLabel(fleet.temp_zone)}
                    </span>
                  </div>
                  <span
                    className={`shrink-0 rounded border px-1.5 py-0.5 text-[9px] font-semibold ${pill.className}`}
                  >
                    {pill.label}
                  </span>
                </div>

                <div className="mt-1 flex items-center justify-between gap-2 text-[11px] text-slate-400">
                  <span className="flex min-w-0 items-center gap-1 truncate">
                    <User className="h-3 w-3 shrink-0" />
                    <span className="truncate">{fleet.driver_name}</span>
                  </span>
                  <span className="shrink-0 font-mono text-[10px] text-slate-500">
                    {fleet.plate_number}
                  </span>
                </div>

                {/* Live Compartment Temps */}
                <div className="mt-2 flex flex-wrap items-center gap-1.5">
                  {fleet.frozen_temp_c !== null && (
                    <span
                      className={`flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[10px] font-medium tabular-nums ${
                        frozenWarn || isVisuallyDisrupted
                          ? "border-red-500/40 bg-red-500/15 text-red-300"
                          : "border-sky-500/25 bg-sky-500/10 text-sky-300"
                      }`}
                    >
                      <Snowflake className="h-2.5 w-2.5" />
                      Beku {formatTempC(fleet.frozen_temp_c)}
                    </span>
                  )}
                  {fleet.chilled_temp_c !== null && (
                    <span
                      className={`flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[10px] font-medium tabular-nums ${
                        chilledWarn
                          ? "border-amber-500/40 bg-amber-500/15 text-amber-300"
                          : "border-cyan-500/25 bg-cyan-500/10 text-cyan-200"
                      }`}
                    >
                      <ThermometerSnowflake className="h-2.5 w-2.5" />
                      Dingin {formatTempC(fleet.chilled_temp_c)}
                    </span>
                  )}
                </div>

                {/* Capacity Bar */}
                <div className="mt-2.5">
                  <div className="mb-1 flex items-center justify-between text-[10px]">
                    <span className="text-slate-400">
                      Beban{" "}
                      <span className="font-mono font-medium text-slate-200 tabular-nums">
                        {formatWeightKg(usedKg)}/{formatWeightKg(capKg)}
                      </span>
                    </span>
                    <span
                      className={`font-mono font-medium tabular-nums ${
                        freeKg < 60 ? "text-amber-300" : "text-slate-400"
                      }`}
                    >
                      Sisa {formatWeightKg(freeKg)}
                    </span>
                  </div>
                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                    <div
                      className={`h-full rounded-full transition-all duration-300 ${capacityBarColor}`}
                      style={{ width: `${loadPct}%` }}
                    />
                  </div>
                </div>
              </div>

              {/* Expandable Shipments Toggle */}
              <button
                type="button"
                onClick={() => toggleExpand(fleet.id)}
                className="flex w-full items-center justify-between border-t border-[#1F2937]/80 px-2.5 py-1.5 text-[11px] text-slate-400 transition-colors hover:bg-slate-800/50 hover:text-slate-200"
                aria-expanded={isExpanded}
              >
                <span className="flex items-center gap-1">
                  <Package className="h-3 w-3" />
                  <span className="tabular-nums">
                    {fleetShipments.length} Muatan Aktif
                  </span>
                </span>
                {isExpanded ? (
                  <ChevronDown className="h-3.5 w-3.5" />
                ) : (
                  <ChevronRight className="h-3.5 w-3.5" />
                )}
              </button>

              {isExpanded && (
                <div className="space-y-1.5 border-t border-[#1F2937]/80 bg-[#0B1120]/60 p-2">
                  {fleetShipments.length === 0 ? (
                    <p className="px-1 py-1 text-[11px] text-slate-500">
                      Tidak ada muatan aktif pada armada ini.
                    </p>
                  ) : (
                    fleetShipments.map((shp) => (
                      <div
                        key={shp.id}
                        className="rounded-md border border-[#1F2937] bg-[#111827] p-2 text-[11px]"
                      >
                        <div className="flex items-center justify-between gap-1">
                          <span className="font-mono font-semibold text-slate-200">
                            #{shp.stop_sequence} {shp.tracking_code}
                          </span>
                          <span className="font-mono text-[10px] text-slate-400 tabular-nums">
                            {formatWeightKg(shp.weight_kg)}
                          </span>
                        </div>
                        <p className="mt-0.5 truncate text-slate-300">
                          {shp.cargo_name}
                        </p>
                        <p className="mt-0.5 truncate text-[10px] text-slate-500">
                          Tujuan: {shp.dest_name} • SLA {formatMinutes(shp.sla_deadline_minutes_from_now)}
                        </p>
                        <div className="mt-1 flex items-center justify-between text-[10px] tabular-nums">
                          <span className="text-slate-400">
                            Nilai{" "}
                            <span className="font-mono text-slate-200">
                              {formatIdrCompact(shp.cargo_value_idr)}
                            </span>
                          </span>
                          <span className="text-amber-300">
                            Penalti{" "}
                            <span className="font-mono">
                              {formatIdrCompact(shp.sla_penalty_idr)}
                            </span>
                          </span>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </aside>
  );
}
