"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, Loader2, X } from "lucide-react";
import { TopHeader } from "@/components/TopHeader";
import { ScenarioBar } from "@/components/ScenarioBar";
import { FleetSidebar } from "@/components/FleetSidebar";
import { CorridorMap } from "@/components/CorridorMap";
import { HitlDecisionDrawer } from "@/components/HitlDecisionDrawer";
import { AgentTracePanel } from "@/components/AgentTracePanel";
import {
  MobileBottomSheet,
  type MobileTab,
} from "@/components/MobileBottomSheet";
import {
  ApiError,
  analyzeIncident,
  getRun,
  getState,
  resetDemo,
  resolveRun,
  subscribeToRunStream,
  verifyAudit,
} from "@/lib/api";
import {
  TERMINAL_OR_PAUSED_STATUSES,
  type AgentRunResponse,
  type AnalyzeIncidentRequest,
  type AuditVerifyResponse,
  type CustomCoordinates,
  type FleetResponse,
  type HandoffPointResponse,
  type RunStateEventPayload,
  type ShipmentResponse,
  type TraceResponse,
  type WeatherSnapshot,
} from "@/lib/types";
import {
  createIdempotencyKey,
  getOrCreateWorkspaceId,
  getSavedActiveRunId,
  saveActiveRunId,
} from "@/lib/workspace";

function mergeTraces(
  existing: TraceResponse[],
  incoming: TraceResponse
): TraceResponse[] {
  const byStep = new Map<number, TraceResponse>();
  for (const t of existing) byStep.set(t.step_index, t);
  byStep.set(incoming.step_index, incoming);
  return Array.from(byStep.values()).sort(
    (a, b) => a.step_index - b.step_index
  );
}

export default function AliraCommandCenterPage() {
  const [workspaceId, setWorkspaceId] = useState<string>("");
  const [isLoadingInitial, setIsLoadingInitial] = useState(true);

  const [fleets, setFleets] = useState<FleetResponse[]>([]);
  const [handoffPoints, setHandoffPoints] = useState<HandoffPointResponse[]>([]);
  const [shipments, setShipments] = useState<ShipmentResponse[]>([]);
  const [weather, setWeather] = useState<WeatherSnapshot | Record<string, unknown> | null>(null);
  const [audit, setAudit] = useState<AuditVerifyResponse | null>(null);
  const [activeRun, setActiveRun] = useState<AgentRunResponse | null>(null);
  const [traces, setTraces] = useState<TraceResponse[]>([]);

  const [streamState, setStreamState] = useState<
    "idle" | "connecting" | "live" | "closed" | "error"
  >("idle");
  const [selectedOptionId, setSelectedOptionId] = useState<string | null>(null);
  const [hoveredOptionId, setHoveredOptionId] = useState<string | null>(null);
  const [focusedFleetCode, setFocusedFleetCode] = useState<string | null>(null);
  const [customCoords, setCustomCoords] = useState<CustomCoordinates | null>(null);
  const [isPickingMapPoint, setIsPickingMapPoint] = useState(false);

  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [isResolving, setIsResolving] = useState(false);
  const [isResetting, setIsResetting] = useState(false);
  const [isVerifyingAudit, setIsVerifyingAudit] = useState(false);
  const [lastIdempotentReplay, setLastIdempotentReplay] = useState(false);
  const [mobileTab, setMobileTab] = useState<MobileTab>("hitl");
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [openAuditSignal, setOpenAuditSignal] = useState(0);

  const streamRef = useRef<{ close: () => void } | null>(null);
  const epochRef = useRef(0);
  const initialLoadSeqRef = useRef(0);
  const verifyAuditSeqRef = useRef(0);
  const resolveSeqRef = useRef(0);
  const resetSeqRef = useRef(0);
  const lastSubmittedRequestRef = useRef<AnalyzeIncidentRequest | null>(null);
  const prevRunStatusRef = useRef<string | null>(null);
  const idempotencyKeysRef = useRef<Map<string, string>>(new Map());
  const mountedRef = useRef(true);

  const closeActiveStream = useCallback(() => {
    if (streamRef.current) {
      streamRef.current.close();
      streamRef.current = null;
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      closeActiveStream();
    };
  }, [closeActiveStream]);

  // Auto-switch mobile bottom sheet tab to HITL when a run pauses for approval.
  useEffect(() => {
    const status = activeRun?.status ?? null;
    if (
      status === "PAUSED_AWAITING_HITL" &&
      prevRunStatusRef.current !== "PAUSED_AWAITING_HITL"
    ) {
      setMobileTab("hitl");
    }
    prevRunStatusRef.current = status;
  }, [activeRun?.status]);

  const applyRunData = useCallback((run: AgentRunResponse | null) => {
    setActiveRun(run);
    if (!run) {
      setTraces([]);
      setSelectedOptionId(null);
      setHoveredOptionId(null);
      setLastIdempotentReplay(false);
      return;
    }
    setTraces(
      [...(run.traces ?? [])].sort((a, b) => a.step_index - b.step_index)
    );
    if (run.status === "APPROVED_DISPATCHED") {
      setSelectedOptionId(run.selected_option_id ?? run.recommended_option_id);
    } else if (run.status === "PAUSED_AWAITING_HITL") {
      setSelectedOptionId((prev) => {
        const validIds = new Set(
          (run.rescue_options_json ?? []).map((o) => o.option_id)
        );
        if (prev && validIds.has(prev)) return prev;
        return (
          run.recommended_option_id ??
          run.rescue_options_json?.[0]?.option_id ??
          null
        );
      });
    }
  }, []);

  const refreshState = useCallback(
    async (
      wsId: string,
      preferredRunId?: string | null,
      expectedEpoch?: number
    ) => {
      const state = await getState(wsId);
      if (
        !mountedRef.current ||
        (expectedEpoch !== undefined && expectedEpoch !== epochRef.current)
      ) {
        return state;
      }

      setFleets(state.fleets);
      setHandoffPoints(state.handoff_points);
      setShipments(state.shipments);
      setWeather(state.weather);
      setAudit(state.audit);

      if (preferredRunId) {
        try {
          const recovered = await getRun(wsId, preferredRunId);
          if (
            !mountedRef.current ||
            (expectedEpoch !== undefined && expectedEpoch !== epochRef.current)
          ) {
            return state;
          }
          applyRunData(recovered);
          return state;
        } catch {
          if (
            !mountedRef.current ||
            (expectedEpoch !== undefined && expectedEpoch !== epochRef.current)
          ) {
            return state;
          }
          // If saved run was cleared (e.g. after reset), clear stale storage entry.
          saveActiveRunId(null);
        }
      }

      if (state.latest_run) {
        applyRunData(state.latest_run);
        saveActiveRunId(state.latest_run.id);
      } else {
        applyRunData(null);
        saveActiveRunId(null);
      }
      return state;
    },
    [applyRunData]
  );

  const connectRunStream = useCallback(
    (wsId: string, runId: string, streamEpoch: number) => {
      closeActiveStream();
      setStreamState("connecting");

      const handle = subscribeToRunStream(runId, wsId, {
        onOpen: () => {
          if (!mountedRef.current || streamEpoch !== epochRef.current) return;
          setStreamState("live");
        },
        onTrace: (trace) => {
          if (!mountedRef.current || streamEpoch !== epochRef.current) return;
          setTraces((prev) => mergeTraces(prev, trace));
          setActiveRun((prev) => {
            if (!prev || prev.id !== trace.run_id) return prev;
            return {
              ...prev,
              traces: mergeTraces(prev.traces ?? [], trace),
            };
          });
        },
        onRunState: (stateEvent: RunStateEventPayload) => {
          if (!mountedRef.current || streamEpoch !== epochRef.current) return;
          setActiveRun((prev) => {
            if (!prev || prev.id !== stateEvent.run_id) return prev;
            if (
              TERMINAL_OR_PAUSED_STATUSES.has(prev.status) &&
              !TERMINAL_OR_PAUSED_STATUSES.has(stateEvent.status)
            ) {
              return prev;
            }
            return {
              ...prev,
              status: stateEvent.status,
              llm_provider_used:
                stateEvent.llm_provider_used ?? prev.llm_provider_used,
              recommended_option_id:
                stateEvent.recommended_option_id ?? prev.recommended_option_id,
              selected_option_id:
                stateEvent.selected_option_id ?? prev.selected_option_id,
              error_message: stateEvent.error_message ?? prev.error_message,
            };
          });

          if (TERMINAL_OR_PAUSED_STATUSES.has(stateEvent.status)) {
            closeActiveStream();
            setStreamState("closed");
            setIsAnalyzing(false);
            // Fetch full persisted run (options, reasoning, incident) + refreshed state/audit.
            void (async () => {
              try {
                const [fullRun, freshState] = await Promise.all([
                  getRun(wsId, runId),
                  getState(wsId),
                ]);
                if (!mountedRef.current || streamEpoch !== epochRef.current) {
                  return;
                }
                applyRunData(fullRun);
                setFleets(freshState.fleets);
                setHandoffPoints(freshState.handoff_points);
                setShipments(freshState.shipments);
                setWeather(freshState.weather);
                setAudit(freshState.audit);
              } catch (err) {
                if (
                  mountedRef.current &&
                  streamEpoch === epochRef.current &&
                  err instanceof Error
                ) {
                  setErrorBanner(err.message);
                }
              }
            })();
          }
        },
        onError: () => {
          if (!mountedRef.current || streamEpoch !== epochRef.current) return;
          setStreamState("error");
          // Single graceful sync check in case the run already finished server-side.
          void (async () => {
            try {
              const latest = await getRun(wsId, runId);
              if (!mountedRef.current || streamEpoch !== epochRef.current) {
                return;
              }
              if (TERMINAL_OR_PAUSED_STATUSES.has(latest.status)) {
                closeActiveStream();
                setStreamState("closed");
                setIsAnalyzing(false);
                applyRunData(latest);
              }
            } catch {
              // Keep stream open to allow browser native SSE backoff retry.
            }
          })();
        },
      });

      streamRef.current = handle;
    },
    [applyRunData, closeActiveStream]
  );

  // Initial mount: bootstrap anonymous workspace_id and restore active run state.
  useEffect(() => {
    const wsId = getOrCreateWorkspaceId();
    const savedRunId = getSavedActiveRunId();
    const mountEpoch = epochRef.current;
    const loadSeq = ++initialLoadSeqRef.current;
    setWorkspaceId(wsId);

    void (async () => {
      try {
        const state = await getState(wsId);
        if (!mountedRef.current || mountEpoch !== epochRef.current) return;

        setFleets(state.fleets);
        setHandoffPoints(state.handoff_points);
        setShipments(state.shipments);
        setWeather(state.weather);
        setAudit(state.audit);

        let restoredRun: AgentRunResponse | null = null;
        if (savedRunId) {
          try {
            restoredRun = await getRun(wsId, savedRunId);
          } catch {
            if (!mountedRef.current || mountEpoch !== epochRef.current) return;
            saveActiveRunId(null);
          }
        }
        if (!restoredRun && state.latest_run) {
          restoredRun = state.latest_run;
        }

        if (!mountedRef.current || mountEpoch !== epochRef.current) return;
        if (restoredRun) {
          applyRunData(restoredRun);
          saveActiveRunId(restoredRun.id);
          if (restoredRun.status === "RUNNING") {
            setIsAnalyzing(true);
            connectRunStream(wsId, restoredRun.id, mountEpoch);
          } else {
            setStreamState("closed");
          }
        }
      } catch (err) {
        if (mountedRef.current && mountEpoch === epochRef.current) {
          setErrorBanner(
            err instanceof Error
              ? err.message
              : "Gagal memuat status koridor Alira."
          );
        }
      } finally {
        if (mountedRef.current && loadSeq === initialLoadSeqRef.current) {
          setIsLoadingInitial(false);
        }
      }
    })();
  }, [applyRunData, connectRunStream]);

  const handleVerifyAudit = useCallback(async (): Promise<AuditVerifyResponse | null> => {
    if (!workspaceId) return null;
    const requestEpoch = epochRef.current;
    const actionSeq = ++verifyAuditSeqRef.current;
    setIsVerifyingAudit(true);
    try {
      const result = await verifyAudit(workspaceId);
      if (!mountedRef.current || requestEpoch !== epochRef.current) return null;
      setAudit(result);
      return result;
    } catch (err) {
      if (
        mountedRef.current &&
        requestEpoch === epochRef.current &&
        err instanceof Error
      ) {
        setErrorBanner(err.message);
      }
      return null;
    } finally {
      if (mountedRef.current && actionSeq === verifyAuditSeqRef.current) {
        setIsVerifyingAudit(false);
      }
    }
  }, [workspaceId]);

  const handleTriggerScenario = useCallback(
    async (req: AnalyzeIncidentRequest) => {
      if (!workspaceId) return;
      const requestEpoch = ++epochRef.current;
      setErrorBanner(null);
      setIsAnalyzing(true);
      setLastIdempotentReplay(false);
      setHoveredOptionId(null);
      setSelectedOptionId(null);
      setMobileTab("trace");
      lastSubmittedRequestRef.current = req;
      closeActiveStream();

      try {
        const res = await analyzeIncident(workspaceId, req);
        if (!mountedRef.current || requestEpoch !== epochRef.current) return;

        saveActiveRunId(res.run_id);
        setTraces([]);
        // Optimistic RUNNING shell while SSE replays initial PLAN + live tools.
        setActiveRun({
          id: res.run_id,
          incident_id: res.incident_id,
          status: res.status || "RUNNING",
          llm_provider_used: null,
          agent_reasoning_summary: "",
          weather_snapshot_json: weather,
          rescue_options_json: null,
          recommended_option_id: null,
          selected_option_id: null,
          hitl_notes: null,
          idempotency_key: null,
          dispatch_webhook_json: null,
          error_message: null,
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
          traces: [],
          incident: {
            id: res.incident_id,
            scenario_key: req.scenario_key ?? "custom",
            raw_report_text: req.raw_report_text ?? "",
            disrupted_fleet_id: null,
            surge_shipment_id: null,
            incident_type: "PENDING",
            hazard_polygon_geojson: null,
            hazard_speed_override: null,
            lat: req.lat ?? -6.26,
            lng: req.lng ?? 106.85,
            created_at: new Date().toISOString(),
          },
        });

        connectRunStream(workspaceId, res.run_id, requestEpoch);

        // Fetch authoritative incident metadata once quickly so map highlights disrupted fleet/flood immediately.
        void getRun(workspaceId, res.run_id)
          .then((fresh) => {
            if (!mountedRef.current || requestEpoch !== epochRef.current) return;
            setActiveRun((prev) => {
              if (!prev || prev.id !== fresh.id) return prev;
              if (
                TERMINAL_OR_PAUSED_STATUSES.has(prev.status) &&
                !TERMINAL_OR_PAUSED_STATUSES.has(fresh.status)
              ) {
                return prev;
              }
              return {
                ...fresh,
                traces:
                  prev.traces.length >= fresh.traces.length
                    ? prev.traces
                    : fresh.traces,
              };
            });
          })
          .catch(() => {
            // Non-blocking enrichment.
          });
      } catch (err) {
        if (!mountedRef.current || requestEpoch !== epochRef.current) return;
        setIsAnalyzing(false);
        setStreamState("idle");
        setErrorBanner(
          err instanceof ApiError || err instanceof Error
            ? err.message
            : "Gagal memulai analisis insiden."
        );
      }
    },
    [closeActiveStream, connectRunStream, weather, workspaceId]
  );

  const handleResolveHitl = useCallback(
    async (decision: "APPROVE" | "REJECT", notes: string) => {
      if (!workspaceId || !activeRun) return;
      const requestEpoch = epochRef.current;
      const actionSeq = ++resolveSeqRef.current;
      const optionId =
        decision === "APPROVE"
          ? selectedOptionId ??
            activeRun.recommended_option_id ??
            activeRun.rescue_options_json?.[0]?.option_id ??
            undefined
          : undefined;

      const cacheKey = `${activeRun.id}:${decision}:${optionId ?? "none"}`;
      let idemKey = idempotencyKeysRef.current.get(cacheKey);
      if (!idemKey) {
        idemKey = createIdempotencyKey(activeRun.id, decision, optionId);
        idempotencyKeysRef.current.set(cacheKey, idemKey);
      }

      setErrorBanner(null);
      setIsResolving(true);
      try {
        const result = await resolveRun(workspaceId, activeRun.id, {
          decision,
          selected_option_id: optionId ?? null,
          idempotency_key: idemKey,
          notes: notes || null,
        });
        if (!mountedRef.current || requestEpoch !== epochRef.current) return;
        setLastIdempotentReplay(result.idempotent_replay);
        await refreshState(workspaceId, activeRun.id, requestEpoch);
      } catch (err) {
        if (!mountedRef.current || requestEpoch !== epochRef.current) return;
        setErrorBanner(
          err instanceof ApiError || err instanceof Error
            ? err.message
            : "Gagal menyimpan keputusan HITL."
        );
      } finally {
        if (mountedRef.current && actionSeq === resolveSeqRef.current) {
          setIsResolving(false);
        }
      }
    },
    [activeRun, refreshState, selectedOptionId, workspaceId]
  );

  const handleResetDemo = useCallback(async () => {
    if (!workspaceId) return;
    const resetEpoch = ++epochRef.current;
    const actionSeq = ++resetSeqRef.current;
    setErrorBanner(null);
    setIsResetting(true);
    closeActiveStream();
    setStreamState("idle");
    setIsAnalyzing(false);
    setIsResolving(false);
    setCustomCoords(null);
    setIsPickingMapPoint(false);
    setFocusedFleetCode(null);
    setHoveredOptionId(null);
    setSelectedOptionId(null);
    setLastIdempotentReplay(false);
    lastSubmittedRequestRef.current = null;
    idempotencyKeysRef.current.clear();
    saveActiveRunId(null);

    try {
      const freshState = await resetDemo(workspaceId);
      if (!mountedRef.current || resetEpoch !== epochRef.current) return;
      setFleets(freshState.fleets);
      setHandoffPoints(freshState.handoff_points);
      setShipments(freshState.shipments);
      setWeather(freshState.weather);
      setAudit(freshState.audit);
      applyRunData(null);
      setMobileTab("hitl");
    } catch (err) {
      if (mountedRef.current && resetEpoch === epochRef.current) {
        setErrorBanner(
          err instanceof Error ? err.message : "Gagal mereset database demo."
        );
      }
    } finally {
      if (mountedRef.current && actionSeq === resetSeqRef.current) {
        setIsResetting(false);
      }
    }
  }, [applyRunData, closeActiveStream, workspaceId]);

  const handleRetryFailedRun = useCallback(async () => {
    const req: AnalyzeIncidentRequest = lastSubmittedRequestRef.current ?? {
      scenario_key:
        activeRun?.incident?.scenario_key === "weather_flood" ||
        activeRun?.incident?.scenario_key === "priority_surge" ||
        activeRun?.incident?.scenario_key === "breakdown_thermal"
          ? activeRun.incident.scenario_key
          : "custom",
      raw_report_text: activeRun?.incident?.raw_report_text ?? null,
      lat: activeRun?.incident?.lat ?? null,
      lng: activeRun?.incident?.lng ?? null,
    };
    await handleTriggerScenario(req);
  }, [activeRun, handleTriggerScenario]);

  const handleMapClick = useCallback((coords: CustomCoordinates) => {
    if (!isPickingMapPoint) return;
    setCustomCoords(coords);
  }, [isPickingMapPoint]);

  const previewOptionId = hoveredOptionId ?? selectedOptionId;

  const highlightedFleetCodes = useMemo(() => {
    if (!activeRun || !activeRun.rescue_options_json?.length) return [];
    const targetId =
      activeRun.status === "APPROVED_DISPATCHED"
        ? activeRun.selected_option_id
        : activeRun.status === "PAUSED_AWAITING_HITL"
          ? previewOptionId ?? activeRun.recommended_option_id
          : null;
    if (!targetId) return [];
    const option = activeRun.rescue_options_json.find(
      (opt) => opt.option_id === targetId
    );
    return option?.assigned_fleets ?? [];
  }, [activeRun, previewOptionId]);

  const activeScenarioKey = activeRun?.incident?.scenario_key ?? null;

  const fleetSidebarNode = (
    <FleetSidebar
      fleets={fleets}
      shipments={shipments}
      activeRun={activeRun}
      highlightedFleetCodes={highlightedFleetCodes}
      focusedFleetCode={focusedFleetCode}
      onSelectFleet={(code) =>
        setFocusedFleetCode((prev) => (prev === code ? null : code))
      }
    />
  );

  const hitlDrawerNode = (
    <HitlDecisionDrawer
      workspaceId={workspaceId || "public-sandbox"}
      fleets={fleets}
      shipments={shipments}
      handoffPoints={handoffPoints}
      activeRun={activeRun}
      selectedOptionId={selectedOptionId}
      hoveredOptionId={hoveredOptionId}
      isResolving={isResolving}
      isAnalyzing={isAnalyzing || isResetting || isLoadingInitial}
      lastIdempotentReplay={lastIdempotentReplay}
      onSelectOption={setSelectedOptionId}
      onHoverOption={setHoveredOptionId}
      onResolve={handleResolveHitl}
      onRetryFailedRun={handleRetryFailedRun}
      onQuickStartScenario={(scenarioKey) =>
        void handleTriggerScenario({ scenario_key: scenarioKey })
      }
      onOpenAuditModal={() => setOpenAuditSignal((n) => n + 1)}
    />
  );

  const tracePanelNode = (
    <AgentTracePanel
      traces={traces}
      providerLabel={activeRun?.llm_provider_used ?? null}
      runStatus={activeRun?.status ?? null}
      streamState={streamState}
    />
  );

  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-[#0B1120] text-slate-100">
      <TopHeader
        workspaceId={workspaceId || "public-sandbox"}
        weather={weather}
        audit={audit}
        activeProvider={activeRun?.llm_provider_used ?? null}
        isResetting={isResetting}
        isVerifyingAudit={isVerifyingAudit}
        openAuditSignal={openAuditSignal}
        onResetDemo={handleResetDemo}
        onVerifyAudit={handleVerifyAudit}
      />

      <ScenarioBar
        fleets={fleets}
        activeScenarioKey={activeScenarioKey}
        isAnalyzing={isAnalyzing}
        disabled={isLoadingInitial || isResetting}
        customCoords={customCoords}
        isPickingMapPoint={isPickingMapPoint}
        onTogglePickMapPoint={setIsPickingMapPoint}
        onClearCustomCoords={() => setCustomCoords(null)}
        onTriggerScenario={handleTriggerScenario}
      />

      {/* Global API Error Banner (429 / 409 / 503 / Network) */}
      {errorBanner && (
        <div
          role="alert"
          className="flex shrink-0 items-center justify-between gap-3 border-b border-red-500/35 bg-red-500/12 px-4 py-2 text-xs text-red-200"
        >
          <div className="flex min-w-0 items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0 text-red-400" />
            <span className="truncate sm:whitespace-normal">{errorBanner}</span>
          </div>
          <button
            type="button"
            onClick={() => setErrorBanner(null)}
            className="shrink-0 rounded p-0.5 text-red-300 hover:bg-red-500/20"
            aria-label="Tutup pesan kesalahan"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {isLoadingInitial ? (
        <main className="flex flex-1 flex-col items-center justify-center gap-3 bg-[#0B1120] p-6 text-center">
          <Loader2 className="h-7 w-7 animate-spin text-emerald-400" />
          <div>
            <p className="text-sm font-medium text-slate-200">
              Memuat Command Center Alira…
            </p>
            <p className="mt-0.5 text-xs text-slate-500">
              Menyiapkan workspace terisolasi & telemetri koridor Jabodetabek.
            </p>
          </div>
        </main>
      ) : (
        <main className="flex min-h-0 flex-1 flex-col overflow-hidden lg:flex-row">
          {/* Desktop Left 22% Fleet & Cargo Health */}
          <div className="hidden lg:block lg:w-[22%] lg:max-w-[320px] lg:min-w-[260px] lg:shrink-0 lg:overflow-hidden">
            {fleetSidebarNode}
          </div>

          {/* Center 52% (Desktop) / Full (Mobile): Single CorridorMap + HITL Drawer / Mobile Bottom Sheet */}
          <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
            <div className="h-[45vh] min-h-[260px] shrink-0 overflow-hidden lg:h-auto lg:min-h-[260px] lg:flex-1 lg:shrink">
              <CorridorMap
                fleets={fleets}
                handoffPoints={handoffPoints}
                shipments={shipments}
                activeRun={activeRun}
                previewOptionId={previewOptionId}
                focusedFleetCode={focusedFleetCode}
                customCoords={customCoords}
                isPickingMapPoint={isPickingMapPoint}
                onMapClick={handleMapClick}
                onCancelPickMapPoint={() => setIsPickingMapPoint(false)}
              />
            </div>

            {/* Desktop HITL Decision Drawer */}
            <div className="hidden lg:block lg:shrink-0">{hitlDrawerNode}</div>

            {/* Mobile / Tablet (< 1024px) 3-Tab Bottom Sheet */}
            <MobileBottomSheet
              activeTab={mobileTab}
              onChangeTab={setMobileTab}
              awaitingHitl={activeRun?.status === "PAUSED_AWAITING_HITL"}
              traceCount={traces.length}
              fleetCount={fleets.length}
              hitlContent={
                <HitlDecisionDrawer
                  workspaceId={workspaceId || "public-sandbox"}
                  fleets={fleets}
                  shipments={shipments}
                  handoffPoints={handoffPoints}
                  activeRun={activeRun}
                  selectedOptionId={selectedOptionId}
                  hoveredOptionId={hoveredOptionId}
                  isResolving={isResolving}
                  isAnalyzing={isAnalyzing || isResetting || isLoadingInitial}
                  lastIdempotentReplay={lastIdempotentReplay}
                  onSelectOption={setSelectedOptionId}
                  onHoverOption={setHoveredOptionId}
                  onResolve={handleResolveHitl}
                  onRetryFailedRun={handleRetryFailedRun}
                  onQuickStartScenario={(scenarioKey) =>
                    void handleTriggerScenario({ scenario_key: scenarioKey })
                  }
                  onOpenAuditModal={() => setOpenAuditSignal((n) => n + 1)}
                  compact
                />
              }
              traceContent={
                <AgentTracePanel
                  traces={traces}
                  providerLabel={activeRun?.llm_provider_used ?? null}
                  runStatus={activeRun?.status ?? null}
                  streamState={streamState}
                  compact
                />
              }
              fleetContent={
                <FleetSidebar
                  fleets={fleets}
                  shipments={shipments}
                  activeRun={activeRun}
                  highlightedFleetCodes={highlightedFleetCodes}
                  focusedFleetCode={focusedFleetCode}
                  onSelectFleet={(code) =>
                    setFocusedFleetCode((prev) => (prev === code ? null : code))
                  }
                  compact
                />
              }
            />
          </div>

          {/* Desktop Right 26% Glass-Box Live SSE Trace */}
          <div className="hidden lg:block lg:w-[26%] lg:max-w-[370px] lg:min-w-[290px] lg:shrink-0 lg:overflow-hidden">
            {tracePanelNode}
          </div>
        </main>
      )}
    </div>
  );
}
