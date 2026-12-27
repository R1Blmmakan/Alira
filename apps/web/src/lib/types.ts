export type NumericValue = number | string;

export type ScenarioKey =
  | "breakdown_thermal"
  | "weather_flood"
  | "priority_surge"
  | "custom";

export type FleetStatus = "ACTIVE" | "DISRUPTED" | "RESCUE_ASSIGNED" | string;
export type TempZone = "FROZEN" | "CHILLED" | "DUAL_ZONE" | "AMBIENT" | string;
export type HandoffPointType = "COLD_HUB" | "REST_AREA" | "TOLL_EXIT" | string;

export type RunStatus =
  | "RUNNING"
  | "PAUSED_AWAITING_HITL"
  | "APPROVED_DISPATCHED"
  | "REJECTED_ESCALATED"
  | "FAILED"
  | string;

export type TraceStepType =
  | "PLAN"
  | "TOOL_CALL"
  | "TOOL_RESULT"
  | "ADAPTIVE_BRANCH"
  | "HITL_PAUSE"
  | "DISPATCH_EXEC"
  | "ERROR"
  | string;

export interface GeoJsonLineString {
  type: "LineString";
  coordinates: [number, number][];
}

export interface GeoJsonPolygon {
  type: "Polygon";
  coordinates: [number, number][][];
}

export interface GeoJsonGeneric {
  type: string;
  coordinates?: unknown;
  geometry?: unknown;
  features?: unknown[];
  [key: string]: unknown;
}

export interface AuditVerifyResponse {
  valid: boolean;
  total_entries: number;
  latest_hash: string | null;
  broken_at_id: number | null;
  message: string | null;
}

export interface FleetResponse {
  id: string;
  code: string;
  plate_number: string;
  driver_name: string;
  temp_zone: TempZone;
  frozen_temp_c: NumericValue | null;
  chilled_temp_c: NumericValue | null;
  capacity_kg: NumericValue;
  used_load_kg: NumericValue;
  lat: number;
  lng: number;
  status: FleetStatus;
  active_route_geojson: GeoJsonLineString | GeoJsonGeneric | null;
  updated_at: string;
}

export interface HandoffPointResponse {
  id: string;
  code: string;
  name: string;
  point_type: HandoffPointType;
  lat: number;
  lng: number;
  supported_zones: string[];
  cold_storage_capacity_kg: NumericValue;
  handoff_duration_min: number;
}

export interface ShipmentResponse {
  id: string;
  tracking_code: string;
  fleet_id: string | null;
  pickup_handoff_id: string | null;
  stop_sequence: number;
  cargo_name: string;
  temp_zone: TempZone;
  weight_kg: NumericValue;
  max_safe_temp_c: NumericValue;
  sla_deadline_minutes_from_now: number;
  sla_deadline_at: string;
  sla_penalty_idr: NumericValue;
  cargo_value_idr: NumericValue;
  dest_name: string;
  dest_lat: number;
  dest_lng: number;
  status: string;
}

export interface IncidentResponse {
  id: string;
  scenario_key: ScenarioKey | string | null;
  raw_report_text: string;
  disrupted_fleet_id: string | null;
  surge_shipment_id: string | null;
  incident_type: string;
  hazard_polygon_geojson: GeoJsonPolygon | GeoJsonGeneric | null;
  hazard_speed_override: NumericValue | null;
  lat: number;
  lng: number;
  created_at: string;
}

export interface TraceResponse {
  id: string;
  run_id: string;
  step_index: number;
  step_type: TraceStepType;
  tool_name: string | null;
  summary: string;
  input_json: Record<string, unknown> | null;
  output_json: Record<string, unknown> | null;
  duration_ms: number;
  is_fallback: boolean;
  created_at: string;
}

export interface RescueAssignment {
  tracking_code: string;
  target_type: "FLEET" | "COLD_HUB" | "HUB_RESERVE" | string;
  target_code: string;
  new_stop_sequence: number;
  handoff_point_code: string;
  is_existing: boolean;
}

export interface RescueStopEta {
  tracking_code: string;
  fleet_code: string;
  stop_sequence: number;
  is_rescued_cargo: boolean;
  eta_min: NumericValue;
  sla_deadline_min: number;
  is_late: boolean;
  delay_min: NumericValue;
  spoiled: boolean;
}

export interface RescueRouteEntry {
  fleet_code: string;
  role: string;
  handoff_point_code: string;
  assigned_tracking_codes: string[];
  all_tracking_codes: string[];
  distance_km: NumericValue;
  extra_distance_km: NumericValue;
  duration_min: NumericValue;
  handoff_complete_min: NumericValue;
  geometry: GeoJsonLineString | GeoJsonGeneric | null;
  stop_etas: RescueStopEta[];
  is_fallback: boolean;
  avoided_hazard: boolean;
}

export interface RescueOption {
  option_id: string;
  strategy_type: string;
  title: string;
  summary: string;
  handoff_point_code: string;
  handoff_point_name: string;
  handoff_duration_min: number;
  assigned_fleets: string[];
  assignments: RescueAssignment[];
  routes: RescueRouteEntry[];
  stop_schedule: RescueStopEta[];
  estimated_handoff_complete_min: NumericValue;
  estimated_total_min: NumericValue;
  distance_km: NumericValue;
  extra_distance_km: NumericValue;
  extra_fuel_cost_idr: NumericValue;
  spoilage_loss_idr: NumericValue;
  sla_penalty_incurred_idr: NumericValue;
  total_exposure_idr: NumericValue;
  net_rupiah_saved_idr: NumericValue;
  late_shipments_count: number;
  existing_shipments_delayed: number;
  is_fallback: boolean;
  avoided_hazard: boolean;
  driver_instructions?: string;
  client_notice_draft?: string;
}

export interface WeatherSnapshot {
  lat: number;
  lng: number;
  ambient_temp_c: NumericValue;
  precipitation_mm: NumericValue;
  rain_mm: NumericValue;
  wind_speed_kmh: NumericValue;
  weather_code: number;
  condition_label: string;
  risk_level: "LOW" | "MODERATE" | "SEVERE" | string;
  speed_multiplier: NumericValue;
  live_speed_multiplier?: NumericValue;
  effective_speed_multiplier?: NumericValue;
  hazard_speed_override?: NumericValue | null;
  hazard_overlay_active?: boolean;
  is_fallback: boolean;
  observed_at: string;
}

export interface DispatchWebhookPayload {
  event: string;
  run_id: string;
  workspace_id: string;
  incident_id: string;
  approved_at: string;
  option_id: string;
  strategy_type: string | null;
  title: string | null;
  handoff_point: {
    code: string | null;
    name: string | null;
    duration_min: number | null;
  };
  assigned_fleets: string[];
  assignments: RescueAssignment[];
  driver_instructions: string;
  client_notification: string;
  net_rupiah_saved_idr: string;
  extra_fuel_cost_idr: string;
  spoilage_loss_idr: string;
  sla_penalty_incurred_idr: string;
  late_shipments_count: number;
  dispatcher_notes: string | null;
}

export interface AgentRunResponse {
  id: string;
  incident_id: string;
  status: RunStatus;
  llm_provider_used: string | null;
  agent_reasoning_summary: string;
  weather_snapshot_json: WeatherSnapshot | Record<string, unknown> | null;
  rescue_options_json: RescueOption[] | null;
  recommended_option_id: string | null;
  selected_option_id: string | null;
  hitl_notes: string | null;
  idempotency_key: string | null;
  dispatch_webhook_json: DispatchWebhookPayload | Record<string, unknown> | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  traces: TraceResponse[];
  incident: IncidentResponse | null;
}

export interface StateResponse {
  workspace_id: string;
  fleets: FleetResponse[];
  handoff_points: HandoffPointResponse[];
  shipments: ShipmentResponse[];
  latest_run: AgentRunResponse | null;
  weather: WeatherSnapshot | Record<string, unknown> | null;
  audit: AuditVerifyResponse | null;
}

export interface AnalyzeIncidentRequest {
  scenario_key?: ScenarioKey | null;
  raw_report_text?: string | null;
  lat?: number | null;
  lng?: number | null;
  fleet_code?: string | null;
}

export interface AnalyzeIncidentResponse {
  run_id: string;
  incident_id: string;
  status: RunStatus;
  workspace_id: string;
}

export interface ResolveHitlRequest {
  decision: "APPROVE" | "REJECT";
  selected_option_id?: string | null;
  idempotency_key: string;
  notes?: string | null;
}

export interface ResolveHitlResponse {
  run_id: string;
  status: RunStatus;
  selected_option_id: string | null;
  hitl_notes: string | null;
  dispatch_webhook_json: DispatchWebhookPayload | Record<string, unknown> | null;
  audit_hash: string | null;
  idempotent_replay: boolean;
}

export interface HealthResponse {
  status: string;
  database: string;
  database_ok: boolean;
  llm_providers_configured: string[];
  app_env: string;
}

export interface RunStateEventPayload {
  run_id: string;
  status: RunStatus;
  llm_provider_used: string | null;
  recommended_option_id: string | null;
  selected_option_id: string | null;
  error_message: string | null;
}

export const TERMINAL_OR_PAUSED_STATUSES = new Set<string>([
  "PAUSED_AWAITING_HITL",
  "APPROVED_DISPATCHED",
  "REJECTED_ESCALATED",
  "FAILED",
]);

export interface CustomCoordinates {
  lat: number;
  lng: number;
}
