"use client";

import { BrainCircuit, Scale, Truck } from "lucide-react";

export type MobileTab = "hitl" | "trace" | "fleet";

interface MobileBottomSheetProps {
  activeTab: MobileTab;
  onChangeTab: (tab: MobileTab) => void;
  awaitingHitl: boolean;
  traceCount: number;
  fleetCount: number;
  hitlContent: React.ReactNode;
  traceContent: React.ReactNode;
  fleetContent: React.ReactNode;
}

export function MobileBottomSheet({
  activeTab,
  onChangeTab,
  awaitingHitl,
  traceCount,
  fleetCount,
  hitlContent,
  traceContent,
  fleetContent,
}: MobileBottomSheetProps) {
  const tabs: Array<{
    key: MobileTab;
    label: string;
    icon: React.ReactNode;
    badge?: React.ReactNode;
  }> = [
    {
      key: "hitl",
      label: "Persetujuan",
      icon: <Scale className="h-3.5 w-3.5" />,
      badge: awaitingHitl ? (
        <span className="relative flex h-2 w-2">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-amber-400 opacity-75" />
          <span className="relative inline-flex h-2 w-2 rounded-full bg-amber-400" />
        </span>
      ) : null,
    },
    {
      key: "trace",
      label: "Langkah AI",
      icon: <BrainCircuit className="h-3.5 w-3.5" />,
      badge:
        traceCount > 0 ? (
          <span className="rounded-full bg-slate-800 px-1.5 py-0.5 font-mono text-[9px] text-slate-300 tabular-nums">
            {traceCount}
          </span>
        ) : null,
    },
    {
      key: "fleet",
      label: "Daftar Truk",
      icon: <Truck className="h-3.5 w-3.5" />,
      badge: (
        <span className="rounded-full bg-slate-800 px-1.5 py-0.5 font-mono text-[9px] text-slate-300 tabular-nums">
          {fleetCount}
        </span>
      ),
    },
  ];

  return (
    <section
      aria-label="Panel bawah interaktif mobile"
      className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-t-2xl border-t border-[#334155] bg-[#111827] shadow-[0_-10px_30px_rgba(0,0,0,0.45)] lg:hidden"
    >
      {/* Drag Handle Visual Anchor */}
      <div className="flex shrink-0 justify-center pt-2 pb-1">
        <span className="h-1 w-10 rounded-full bg-slate-700" />
      </div>

      {/* 3-Tab Switcher */}
      <div
        role="tablist"
        aria-label="Tab panel bawah"
        className="grid shrink-0 grid-cols-3 border-b border-[#1F2937] px-2"
      >
        {tabs.map((tab) => {
          const isActive = activeTab === tab.key;
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={isActive}
              onClick={() => onChangeTab(tab.key)}
              className={`relative flex items-center justify-center gap-1.5 px-2 py-2.5 text-[11px] font-semibold transition-colors ${
                isActive
                  ? "text-emerald-300"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              {tab.icon}
              <span className="truncate">{tab.label}</span>
              {tab.badge}
              {isActive && (
                <span className="absolute right-2 bottom-0 left-2 h-0.5 rounded-full bg-emerald-400" />
              )}
            </button>
          );
        })}
      </div>

      {/* Active Tab Body */}
      <div className="min-h-0 flex-1 overflow-hidden">
        {activeTab === "hitl"
          ? hitlContent
          : activeTab === "trace"
            ? traceContent
            : fleetContent}
      </div>
    </section>
  );
}
