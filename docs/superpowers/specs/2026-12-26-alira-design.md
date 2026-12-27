# Alira — Design Document

> **Date:** 2026-12-26
> **Target Competition:** Tech League 2026 (GDGoC IPB University) — Software Development
> **Theme:** *Agentic Era: Human-AI Collaboration in the Digital Economy*
> **Code Freeze Deadline:** 6 January 2027, 23:59 WIB (Internal Engineering Freeze: 3 January 2027)
> **Product Name:** `Alira` *(Approved by user — clean 1-word name reflecting unbroken cold-chain distribution flow)*

---

## 1. Intent & The Why

We are building **Alira**, a responsive web application designed to clear the Preliminary Elimination Round (Top 5) and compete for a Top 3 Podium finish at Tech League 2026.

### Target Single Primary Customer
**Fleet Operations Dispatcher** at a small-to-medium **cold-chain and same-day logistics distributor** operating in Jabodetabek (delivering frozen meat, fresh dairy, pharmaceuticals, and time-sensitive e-commerce cargo).

### Core Problem & Market Gap
Cold-chain logistics disruptions (refrigerated truck breakdowns, thermal box failures, sudden corridor flooding/extreme rain, or urgent high-priority medical/cold orders) cause rapid cargo spoilage (*food loss*) and steep SLA delay penalties. Dispatchers currently spend 30–60 minutes manually calling drivers, checking box capacities, and recalculating routes.

- **Existing Indonesian Competitors & Our Explicit Gap:**
  - **McEasy** excels at IoT hardware (GPS + temperature sensors), but acts as a **passive alarm**—alerting when temperature spikes while leaving multi-constraint rerouting and SLA triage manual.
  - **MileApp** excels at **pre-dispatch morning route planning** for enterprise fleets, not mid-route unstructured exception handling.
  - **Alira's Gap:** A lightweight, zero-hardware **mid-route disruption copilot** that ingests unstructured driver reports (or map triggers), pulls **real live weather** and **real road routing**, deterministically computes thermal-safe split-load vs. cold-hub rescue scenarios, and pauses at a **persistent Human-in-the-Loop (HITL) approval gate** before mutating fleet schedules or issuing driver dispatch manifests.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
1. **Satisfy all 4 mandatory Agentic AI pillars visibly in both Live App and 1-Take Video (90s–3m):**
   - *Beyond Text Generation:* Map-first command center executing live API calls, DB queries, deterministic route optimizations, atomic DB mutations, dispatch webhook payloads, and PDF manifest generation.
   - *Tool Calling / Action Execution:* Live **Open-Meteo** weather API, live **OSRM** road routing API (with deterministic fallback), PostgreSQL fleet/cargo queries, 3 distinct deterministic Python solvers, PDF generator, and SHA-256 audit logger.
   - *Reasoning & Task Decomposition:* Accepts free-text Indonesian driver reports or map clicks, dynamically plans multi-step investigation, and performs **true LLM-driven adaptive branching** across distinct solver tools depending on incident type and feasibility.
   - *Human-in-the-Loop (HITL):* Persistent database checkpoint (`PAUSED_AWAITING_HITL`) requiring explicit dispatcher sign-off with interactive map route preview before altering active fleet assignments.
2. **Zero-Friction, Conflict-Free Dual Audience UX:**
   - **No login wall**—judges and Instagram voters scanning the 4:5 Poster QR code land directly in an active, responsive workspace with 3 one-click demo scenarios AND a free-text/map-click custom mode.
   - **Per-Visitor Session Isolation *(Architect's call)*:** Each browser automatically receives an isolated anonymous `workspace_id` (stored in `localStorage` + `X-Workspace-Id` header, lazily seeded on first call with 24-hour TTL cleanup) so public IG voters never overwrite or reset a judge's or live presenter's session mid-demo.
   - Mobile-responsive bottom-sheet layout so voters on phones understand the product in <5 seconds.
3. **Zero-Cost, Credit-Card-Free Production Operation:**
   - Operates cleanly on **official free-tier LLM APIs requiring zero credit card** (**Google Gemini `gemini-helium` / `gemini-3.5-flash-lite`** + **Groq `qwen/qwen3.8-27b` / `openai/gpt-oss-120b`** + **OpenRouter `openrouter/free`** automatic failover chain) protected by compact parallel tool-calling turns (~4 LLM calls/run), per-IP rate limiting, and global concurrency throttling.
4. **Realistic Operational Grounding:**
   - Cargo handoffs NEVER occur on toll road shoulders—only at designated safe **Rest Areas**, **Toll Exits**, or **Cold-Hub Transit Facilities**, accounting for a deterministic **15-minute handoff transfer window**.
   - **Authoritative Temperature-Zone Compatibility Matrix *(Architect's call — unified across spec)*:**
     - `FROZEN` cargo (`-18°C` to `-10°C`) → transferable ONLY to `FROZEN` or `DUAL_ZONE` (which carries an isolated frozen bulkhead compartment) fleets/hubs.
     - `CHILLED` cargo (`0°C` to `+4°C`, safe threshold `+5.0°C`) → transferable ONLY to `CHILLED` or `DUAL_ZONE` fleets/hubs.
     - `AMBIENT` cargo → transferable to any fleet/hub.
5. **Live-Demo & Smoke-Test Bulletproofing:**
   - 3-second timeout + deterministic local fallback on external geospatial APIs (OSRM → Local Road-Factor Haversine; Open-Meteo → Cached DB Weather Snapshot) transparently marked `is_fallback: true` in the UI trace.
   - One-click **`Reset Demo DB`** button scoped only to the caller's `workspace_id`.
   - Full code ownership & clean modularity so the lead developer can explain every line in the 10-minute Final Q&A (no mentor allowed).

### Non-Goals (Strict Scope Lock for 11-Day Timeline)
- No user accounts, OAuth, or RBAC login screens (conflicts with zero-login preview requirement).
- No physical IoT sensor hardware integration or Meta WhatsApp Business API dependency.
- No C++/native OR-Tools solver binary compilation (use clean, well-tested Pure Python deterministic optimizers instead).
- No nationwide multi-island routing data (strictly scoped to the **Jabodetabek logistics corridor**: 6 fleets, 12 seeded shipments, 3 Cold-Hubs, and 4 safe Rest Area / Toll Exit handoff points covering North, South, East, West, and Central Jabodetabek).
- No live outbound SMS/WhatsApp message blasting (dispatch notifications are persisted and inspectable as structured Dispatch Webhook JSON payloads + downloadable PDF Revised Route Manifests).

### Anti-Goals (Failure Conditions Even If Code Runs)
- **Fake "Workflow" Disguised as Agent:** Hardcoded sequential `step1(); step2(); step3();` without real LLM tool-calling decisions and genuine branching across distinct solver tools.
- **LLM Math Hallucination:** Allowing the LLM to calculate Rupiah costs, SLA penalties, travel durations, thermal spoilage windows, or remaining truck weights. All arithmetic MUST execute in pure Python `Decimal` tools.
- **Fake Frontend-Only HITL:** Using a client-side `confirm()` modal without persisting pause state in PostgreSQL or enforcing server-side `idempotency_key`.
- **Hosting Cold-Start Sleep:** Deploying backend on a sleeping free tier (e.g., Render Free Tier 50s wake-up) that causes timeouts during judge smoke tests or 2-minute live demo recovery windows.

---

## 3. Competition Constraints

- **Code Freeze:** 6 January 2027, 23:59 WIB (no architecture, code, or core feature changes afterward through Final on 17 January 2027).
- **Live Availability:** Public URL, GitHub repo, Video, and Poster QR target must stay online and accessible without login until at least **19 January 2027, 23:59 WIB** (recommended through Awarding on **30 January 2027**).
- **Data Compliance:** 100% synthetic fleet/shipment data + public open APIs (`Open-Meteo`, `OSRM`, `Carto/OSM` map tiles). No real personal data (also satisfies Google AI Studio free-tier privacy guidelines).
- **Repository Standard:** Public GitHub repository containing a 9-section `README.md` (Project header, Key features, Tech stack, System prerequisites, Environment variables, Getting started, Usage example, Demo credentials/access, License & acknowledgments).
- **AI Declaration:** All LLM APIs and AI coding assistants used must be declared honestly in *Surat Pernyataan Orisinalitas* and Final Pitch Deck.

---

## 4. Approaches Considered

| Approach | Summary | Trade-Offs | Verdict |
|---|---|---|---|
| **1. Alira — Cold-Chain & Logistics Disruption Re-Routing (Picked)** | Map-first command center using live Open-Meteo weather + OSRM routing + deterministic thermal-safe rescue optimizers + persistent HITL dispatch gate. | Fleet/cargo telemetry is synthetic (permitted by guidebook); requires resilient 3s fallback for public OSRM/Open-Meteo APIs. Strong visual pop for Preliminary 2-min video & IG poster, zero obscure legal/tax jargon for Q&A, resonates naturally with IPB food-loss context. | **Selected** |
| **2. B2B AP Gatekeeper (3-Way Match + Coretax DPP 11/12 + BEC)** | Pre-payment PDF/XML invoice auditor with 4-column diff & prompt-injection guard. | Very stable technically, but relies on corporate accounting/tax rules (`PMK 11/2025`, `SP2DK`) unfamiliar to the lead dev (high Q&A risk) and harder for IG voters to grasp in 5 seconds. | Rejected |
| **3. Live Commerce Compliance + BPOM + CHR/AHR Appeal** | Short-video/audio host compliance checker against PerBPOM & TikTok AHR rules. | High visual relatability, but multimodal audio/video processing brings high latency/transcription risk within an 11-day timeline and overlaps directly with existing local tool `ByeRisk`. | Rejected |
| **4. WA Order-to-Cash & Fake-Transfer Forensic Guard** | Chat order parser + ELA receipt forgery detector + bank mutation matcher. | Eliminated after web audit: structurally superseded by QRIS Dinamis + free Android Soundbox + Moota, and ELA fails scientifically on WhatsApp-compressed screenshots. | Rejected |

---

## 5. System Architecture & Technical Design

### 5.1 Tech Stack *(Architect's Call — User Delegated Stack Choice)*
- **Frontend (`apps/web`):** Next.js 15 (App Router), TypeScript, Tailwind CSS, shadcn/ui, **MapLibre GL JS** (`maplibre-gl` with free Carto Dark Matter style—zero API key needed), Lucide Icons. Hosted on **Vercel** (free hobby tier).
- **Backend (`apps/api`):** Python 3.12+/3.13, FastAPI, Pydantic v2, SQLAlchemy 2.0 (async) + `asyncpg`, **Multi-Provider LLM Adapter** (`google-genai >= 3.8.0` targeting Google AI Studio Developer API for `AQ.` / `AIza` keys by default with optional `GEMINI_USE_VERTEXAI=true` + `openai` async SDK pointing at Groq / OpenRouter), `httpx` (async external API calls with strict 3s timeout), **ReportLab** (PDF Revised Route Manifest generation). Hosted on **Railway** or **Google Cloud Run** (always-warm / fast cold-start).
- **Database:** **PostgreSQL (Neon.tech free tier)** in production; SQLite async (`aiosqlite`) with SQLAlchemy `JSON().with_variant(JSONB, "postgresql")` for instant local `pytest` execution.
- **Real-Time Streaming:** Native FastAPI **Server-Sent Events (`text/event-stream`)** streaming agent plans, tool calls, deterministic results, latencies, and HITL state transitions.

### 5.2 Free-Tier Multi-Provider LLM Failover & Quota Protection *(Architect's Call for Zero-Credit-Card Survival)*
Because the deployment uses **official free-tier API keys without a credit card** and serves public traffic from Instagram QR scans:
- **Ordered Automatic Failover Chain (all supporting native Tool/Function Calling):**
  1. **Primary:** Google Gemini (`gemini-3.5-flash-lite`, falling back to `gemini-helium`; env: `GEMINI_API_KEYS` comma-separated; uses Google AI Studio Developer API `genai.Client(vertexai=False, api_key=...)` by default for both `AQ.` and `AIza...` keys, with optional `GEMINI_USE_VERTEXAI=true` for Vertex AI Express Mode)
  2. **Secondary (Ultra-Fast Free Backup):** **Groq Cloud Free Tier** — `qwen/qwen3.8-27b`, falling back to `openai/gpt-oss-120b` (env: `GROQ_API_KEY`, OpenAI-compatible endpoint `https://api.groq.com/openai/v1`)
  3. **Tertiary (Safety Net):** **OpenRouter Free Tier** — `openrouter/free` tool-capable smart router (env: `OPENROUTER_API_KEY`, endpoint `https://openrouter.ai/api/v1`)
  - On HTTP `401`, `404`, `429`, `500`, `503`, or timeout (`>15s`), the adapter automatically fails over to the next configured provider/model and logs the active provider in `tool_execution_traces` (transparent resilience!).
- **Compact Turn Budget (~4 LLM Calls per Run):** System prompt instructs parallel tool calling where independent (e.g., Turn 1: `resolve_incident_context` + `fetch_live_weather_risk`; Turn 2: `inspect_cargo_and_thermal_exposure` + `find_rescue_candidates_and_safe_handoffs`; Turn 3: selected branch solver(s); Turn 4: `request_hitl_dispatch_gate`), keeping each run to ~4 API requests (`max_iterations = 8` hard cap).
- **Rate Limiting & Concurrency Protection:** In-memory sliding-window rate limiter on `POST /api/incidents/analyze`: max **4 runs/minute per client IP** and max **3 concurrent active LLM runs** globally (`429 Too Many Requests` with clear Indonesian retry countdown).
- **Total-Outage Fail-Closed Policy *(Architect's Call — Preserves Anti-Goal #1 Integrity)*:** If every configured LLM provider fails or is exhausted simultaneously, the run cleanly transitions to `FAILED` with a friendly Indonesian retry banner and zero fake/hardcoded agent output—guaranteeing 100% genuine Agentic AI authenticity for judges.

### 5.3 Multi-Visitor Session Isolation & Reset Semantics *(Architect's Call)*
- Every API request carries `X-Workspace-Id: <uuid>` (generated once in browser `localStorage`; if omitted, backend falls back to `"public-sandbox"` for quick curl/API smoke tests).
- On first request for a new `workspace_id`, backend lazily seeds the Jabodetabek corridor data inside a transaction and writes a genesis `audit_logs` entry (`prev_hash = "0" * 64`).
- `POST /api/demo/reset` deletes and re-seeds ONLY the caller's `workspace_id` rows cleanly back to genesis—guaranteeing `GET /api/audit/verify` always returns `{ valid: true, total_entries: 1 }` immediately post-reset and no FK orphans exist.
- A lightweight cleanup hook prunes anonymous workspaces idle for >24 hours to keep Neon free-tier storage lean throughout the 3–4 week public window.

### 5.4 Core Data Model (PostgreSQL — 8 Tables, Workspace-Scoped)

1. **`workspaces`**
   - `id` (VARCHAR(64) PK), `created_at` (`TIMESTAMPTZ`), `last_active_at` (`TIMESTAMPTZ`).
2. **`fleets`**
   - `id` (UUID PK), `workspace_id` (VARCHAR(64) FK -> `workspaces.id` ON DELETE CASCADE), `code` (VARCHAR, e.g., `TRK-04`), `plate_number` (VARCHAR), `driver_name` (VARCHAR), `temp_zone` (`FROZEN` | `CHILLED` | `DUAL_ZONE` | `AMBIENT`), `frozen_temp_c` (`NUMERIC(5,2)` nullable), `chilled_temp_c` (`NUMERIC(5,2)` nullable), `capacity_kg` (`NUMERIC(8,2)`), `used_load_kg` (`NUMERIC(8,2)`), `lat` (`DOUBLE PRECISION`), `lng` (`DOUBLE PRECISION`), `status` (`ACTIVE` | `DISRUPTED` | `RESCUE_ASSIGNED`), `active_route_geojson` (`JSONB`), `updated_at` (`TIMESTAMPTZ`).
   - Composite `UNIQUE (workspace_id, code)`.
3. **`handoff_points`** *(7 Jabodetabek Safe Nodes covering N/S/E/W/Central)*
   - `id` (UUID PK), `workspace_id` (VARCHAR(64) FK ON DELETE CASCADE), `code` (VARCHAR), `name` (VARCHAR), `point_type` (`REST_AREA` | `TOLL_EXIT` | `COLD_HUB`), `lat` (`DOUBLE PRECISION`), `lng` (`DOUBLE PRECISION`), `supported_zones` (`JSONB` array), `cold_storage_capacity_kg` (`NUMERIC(8,2)`), `handoff_duration_min` (`INTEGER`, default `15`).
   - Composite `UNIQUE (workspace_id, code)`.
   - Seeded 7 nodes: **3 Cold-Hubs** (`CH-CBR` Cibubur Cold-Hub, `CH-BKS` Bekasi Cold-Hub, `CH-DPK` Depok Medical Cold-Hub) + **4 Safe Rest Areas / Toll Exits** (`RA-KM21` Rest Area KM 21 Jagorawi, `RA-KM19` Rest Area KM 19 Cikampek, `RA-KM14` Rest Area KM 14 Tol Jakarta–Tangerang/BSD, `EX-PLT` Exit Tol Pluit / Cold-Point Jakarta Utara).
4. **`shipments`**
   - `id` (UUID PK), `workspace_id` (VARCHAR(64) FK ON DELETE CASCADE), `tracking_code` (VARCHAR), `fleet_id` (UUID FK -> `fleets.id` **nullable** — `NULL` for unassigned priority surge orders staged at a hub!), `pickup_handoff_id` (UUID FK -> `handoff_points.id` **nullable**), `stop_sequence` (`INTEGER`, default `1`), `cargo_name` (VARCHAR), `temp_zone` (`FROZEN` | `CHILLED` | `AMBIENT`), `weight_kg` (`NUMERIC(8,2)`), `max_safe_temp_c` (`NUMERIC(5,2)`), `sla_deadline_minutes_from_now` (`INTEGER`), `sla_deadline_at` (`TIMESTAMPTZ` computed at seed/reset time), `sla_penalty_idr` (`NUMERIC(14,2)`), `cargo_value_idr` (`NUMERIC(14,2)`), `dest_name` (VARCHAR), `dest_lat` (`DOUBLE PRECISION`), `dest_lng` (`DOUBLE PRECISION`), `status` (`UNASSIGNED` | `IN_TRANSIT` | `AT_RISK` | `REROUTED` | `STAGED_AT_HUB` | `DELIVERED`).
   - Composite `UNIQUE (workspace_id, tracking_code)`.
5. **`incidents`**
   - `id` (UUID PK), `workspace_id` (VARCHAR(64) FK ON DELETE CASCADE), `scenario_key` (VARCHAR nullable: `breakdown_thermal` | `weather_flood` | `priority_surge` | `custom`), `raw_report_text` (`TEXT`), `disrupted_fleet_id` (UUID FK nullable), `surge_shipment_id` (UUID FK nullable), `incident_type` (`BREAKDOWN_THERMAL` | `WEATHER_FLOOD` | `PRIORITY_SURGE` | `CUSTOM_DISRUPTION`), `hazard_polygon_geojson` (`JSONB` nullable), `hazard_speed_override` (`NUMERIC(4,2)` nullable), `lat` (`DOUBLE PRECISION`), `lng` (`DOUBLE PRECISION`), `created_at` (`TIMESTAMPTZ`).
6. **`agent_runs`**
   - `id` (UUID PK), `workspace_id` (VARCHAR(64) FK ON DELETE CASCADE), `incident_id` (UUID FK -> `incidents.id`), `status` (`RUNNING` | `PAUSED_AWAITING_HITL` | `APPROVED_DISPATCHED` | `REJECTED_ESCALATED` | `FAILED`), `llm_provider_used` (VARCHAR nullable), `agent_reasoning_summary` (`TEXT`), `weather_snapshot_json` (`JSONB`), `rescue_options_json` (`JSONB`), `recommended_option_id` (VARCHAR), `selected_option_id` (VARCHAR nullable), `hitl_notes` (`TEXT` nullable), `idempotency_key` (VARCHAR nullable), `dispatch_webhook_json` (`JSONB` nullable), `error_message` (`TEXT` nullable), `created_at` (`TIMESTAMPTZ`), `updated_at` (`TIMESTAMPTZ`).
   - Composite `UNIQUE (workspace_id, idempotency_key)` where `idempotency_key IS NOT NULL`.
7. **`tool_execution_traces`**
   - `id` (UUID PK), `workspace_id` (VARCHAR(64) FK ON DELETE CASCADE), `run_id` (UUID FK -> `agent_runs.id`), `step_index` (`INTEGER`), `step_type` (`PLAN` | `TOOL_CALL` | `TOOL_RESULT` | `ADAPTIVE_BRANCH` | `HITL_PAUSE` | `DISPATCH_EXEC` | `ERROR`), `tool_name` (VARCHAR nullable), `summary` (`TEXT`), `input_json` (`JSONB`), `output_json` (`JSONB`), `duration_ms` (`INTEGER`), `is_fallback` (`BOOLEAN`, default `false`), `created_at` (`TIMESTAMPTZ`).
8. **`audit_logs`**
   - `id` (BIGSERIAL PK), `workspace_id` (VARCHAR(64) FK ON DELETE CASCADE), `run_id` (UUID FK nullable -> `agent_runs.id`), `actor` (VARCHAR: `SYSTEM_GENESIS` | `AGENT_SYSTEM` | `DISPATCHER_HUMAN`), `action` (VARCHAR), `payload_json` (`JSONB`), `prev_hash` (CHAR(64)), `entry_hash` (CHAR(64) — `SHA-256(prev_hash + canonical_json(payload) + created_at_iso)`), `created_at` (`TIMESTAMPTZ`).

### 5.5 True Adaptive Agent Loop & 8 Distinct Deterministic Tools *(Architect's Call — Non-Linear Tool Selection!)*

The FastAPI orchestrator runs a real **Function-Calling loop** (`max_iterations = 8`, never using legacy `gemini-2.5-*` or deprecated `google-generativeai`). Rather than forcing every incident down one fixed sequential pipeline, the LLM inspects early tool outputs and **chooses which solver branch(es) to invoke**:

#### Discovery & Inspection Tools
1. **`resolve_incident_context(incident_type, fleet_code?, raw_location_hint?, lat?, lng?, custom_cargo_spec?)`**
   - Resolves target fleet or unassigned surge shipment in the current `workspace_id`.
   - **Custom Mode Resolution Policy *(Architect's call)*:**
     - Built-in deterministic **Jabodetabek Gazetteer** (~25 landmarks: BSD, Jagorawi, Bekasi, Cikarang, Depok, Bogor, Pluit, Sunter, Cibubur, Karawaci, Bintaro, etc.) + explicit clicked `lat`/`lng` (clicked coords take precedence).
     - If free text names an existing fleet (`TRK-01`) with a new location, updates that fleet's workspace coordinates to the reported location.
     - If free text explicitly describes custom cargo (e.g., *"susu segar 120kg"*), injects an ad-hoc shipment into the workspace using explicit deterministic defaults (`CHILLED` max `+5.0°C`, 60-min SLA, `Rp 50.000/kg` cargo value, `Rp 3.000.000` SLA penalty, nearest Jakarta hub destination) with `is_synthesized_cargo: true`; otherwise inspects the fleet's existing seeded shipments.
2. **`fetch_live_weather_risk(lat, lng, hazard_speed_override?)`**
   - Calls `https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lng}&current=temperature_2m,precipitation,rain,wind_speed_10m,weather_code` (3.0s timeout; fallback to last cached Jabodetabek snapshot with `is_fallback = true`).
   - Computes live `weather_risk_level` (`LOW`/`MODERATE`/`SEVERE`), `live_speed_multiplier` (`1.0`/`0.78`/`0.58`), and `ambient_temp_c`.
   - **Simulated Corridor Overlay Transparency *(Architect's call)*:** If `hazard_speed_override` is present on the incident (Scenario 2 flood corridor on a dry day), returns BOTH `live_weather_reading` AND `effective_speed_multiplier = min(live_speed_multiplier, hazard_speed_override)` with `hazard_overlay_active: true` displayed transparently in the UI.
3. **`inspect_cargo_and_thermal_exposure(fleet_id?, surge_shipment_id?, ambient_temp_c, is_thermal_failure)`**
   - Queries affected `shipments` and deterministically computes (`Decimal`):
     - `minutes_to_spoilage` per shipment: when `is_thermal_failure = true`, computes remaining margin `(max_safe_temp_c - compartment_current_temp_c) / heat_ingress_rate_c_per_min` (yielding ~`32–35 min` for Scenario 1 so fast rescue truly achieves zero spoilage!).
     - Total `cargo_value_idr`, `sla_penalty_idr`, and `total_exposure_idr`.
4. **`find_rescue_candidates_and_safe_handoffs(lat, lng, required_temp_zones, total_weight_kg, search_radius_km=18)`**
   - Queries non-disrupted fleets and `handoff_points` within `search_radius_km`.
   - Applies strict **Thermal Compatibility Matrix** + remaining `capacity_kg - used_load_kg` + flags whether any candidate route intersects `incident.hazard_polygon_geojson`.
   - **Out-of-Range Adaptive Recovery *(Architect's call)*:** If zero safe handoff points exist within 18 km, returns `{ found_handoffs: 0, suggested_action: "WIDEN_RADIUS_TO_35KM" }`, letting the LLM adaptively re-invoke with `search_radius_km=35` (logged as `ADAPTIVE_BRANCH`) or escalate to manual HITL.

#### LLM-Selectable Branching Solver Tools *(Pure Python `Decimal` + OSRM 3s Timeout w/ Haversine `× 1.35` Fallback)*
5. **`solve_split_load_rescue(disrupted_fleet_id, candidate_fleet_ids, handoff_point_id, effective_speed_multiplier)`**
   - Invoked when compatible rescue fleets can reach a safe Rest Area / Toll Exit within the thermal spoilage & SLA window (Scenario 1 Plan A).
   - Evaluates **SLA ripple effects** on every candidate rescue fleet's *existing* shipments too (detour + 15-min handoff added to existing stops!).
   - Fetches real OSRM road polylines (`alternatives=true`, avoiding `hazard_polygon_geojson` via deterministic bypass waypoint if needed). Returns structured plan with `extra_fuel_cost_idr` (`Rp 4.500/km`), `handoff_duration_min`, `late_shipments_count`, `spoilage_loss_idr`, and `net_rupiah_saved_idr`.
6. **`solve_cold_hub_emergency_staging(disrupted_fleet_id, cold_hub_id, effective_speed_multiplier, partial_salvage_fleet_id?)`**
   - Invoked either as **Plan B (Fuel-Saving Alternative)** OR as the **Primary Adaptive Branch (`ADAPTIVE_BRANCH`)** when no rescue truck can reach the breakdown in time or corridor flooding blocks nearby compatible fleets (Scenario 2!).
   - Stages cargo inside a temperature-controlled `COLD_HUB` (eliminating spoilage loss immediately!) and optionally pairs with partial high-priority salvage.
7. **`solve_surge_order_absorption(surge_shipment_id, candidate_fleet_ids, effective_speed_multiplier)`**
   - Invoked by the LLM **exclusively for unassigned priority surge orders** (Scenario 3 — skipping breakdown/handoff tools!).
   - Runs a deterministic **multi-stop insertion evaluator**: inserts pickup at `pickup_handoff_id` (`Depok Medical Cold-Hub`) + delivery to `dest_lat/dest_lng` into active thermal-compatible fleets, computes OSRM detour + **ripple-effect SLA impact on existing shipments**, and ranks **Plan A (Direct In-Route Absorption)** vs. **Plan B (Dedicated Hub Reserve Dispatch)**.

#### Mandatory Human-in-the-Loop Gate Tool
8. **`request_hitl_dispatch_gate(recommended_option_id, reasoning_summary, driver_instructions_by_plan, client_notice_draft)`**
   - Persists `rescue_options_json`, `recommended_option_id`, `agent_reasoning_summary`, and sets `agent_runs.status = PAUSED_AWAITING_HITL`.
   - Emits `HITL_PAUSE` SSE trace and **immediately terminates the agent loop**.

### 5.6 Persistent & Idempotent HITL Execution (`POST /api/runs/{run_id}/resolve`)

- Requires `{ decision: "APPROVE" | "REJECT", selected_option_id?, idempotency_key, notes? }`.
- **Idempotency:** Duplicate submission with matching `(workspace_id, idempotency_key)` returns `200 OK` with the already-committed payload (zero duplicate DB mutations or audit entries). Conflicting decision on an already-resolved run returns `409 Conflict`.
- **Atomic PostgreSQL Transaction on `APPROVE`:**
  1. Updates assigned `fleets` (`used_load_kg`, `status = RESCUE_ASSIGNED`, `active_route_geojson`), disrupted fleet (`used_load_kg = 0` or reduced), and `shipments` (`fleet_id`, `status = REROUTED` or `STAGED_AT_HUB`, updated `stop_sequence`).
  2. Persists structured `dispatch_webhook_json` (driver route instructions + client notification payload) for live inspection.
  3. Appends tamper-evident SHA-256 hash-chained row to `audit_logs`.
  4. Enables instant PDF download via `GET /api/runs/{run_id}/manifest.pdf` (ReportLab **Revised Route & Safe Handoff Manifest**).

### 5.7 Three Calibrated Preset Scenarios + Custom Mode

1. **Scenario 1 — `breakdown_thermal` (Flagship Showstopper — Dual-Zone Thermal Rescue):**
   - `TRK-04` (`DUAL_ZONE`) breaks down near KM 19 Tol Jagorawi; compressor fails. Compartment A carries **220 kg Frozen Beef** at **`-13.5°C`** (max safe `-10.0°C`, **35 min** to breach); Compartment B carries **60 kg Chilled Dairy/Biologics** at **`+2.4°C`** (max safe `+5.0°C`, **32.5 min** to breach). Combined SLA + cargo exposure: **`Rp 14.200.000`**.
   - Plan A: Safe Handoff at **Rest Area KM 21 Jagorawi** splitting load to `TRK-02` (`FROZEN`) + `TRK-05` (`DUAL_ZONE`), total 26 min → **0 spoilage, 0 late SLA**, net saved ~`Rp 13.790.000`. Plan B: Stage at **Cibubur Cold-Hub** (lower fuel cost, 1 chilled shipment delayed 20 min).
2. **Scenario 2 — `weather_flood` (Explicit `ADAPTIVE_BRANCH` Calibration!):**
   - Severe corridor flood polygon overlays Bekasi–Cikarang (rendered visibly on MapLibre alongside live Open-Meteo baseline) impacting `TRK-03` (`CHILLED`, 180 kg fresh dairy). Nearby compatible chilled trucks are seeded near capacity or blocked behind the flood corridor—forcing the LLM to log `ADAPTIVE_BRANCH`, **skip `solve_split_load_rescue`**, and call `solve_cold_hub_emergency_staging` (**Plan A: Emergency Cold-Hub Bekasi Staging + OSRM Flood-Bypass** vs. **Plan B: Partial High-Value Salvage + Client Delay Notice**).
3. **Scenario 3 — `priority_surge` (Distinct Non-Linear Tool Graph — Multi-Stop Insertion!):**
   - Unassigned urgent hospital vaccine batch (`CHILLED`, 45 kg, 45-min SLA, `Rp 9.500.000` penalty) staged at **`Depok Medical Cold-Hub` (`CH-DPK`)**. LLM skips breakdown tools and invokes **`solve_surge_order_absorption`** checking SLA ripple effects on active trucks (**Plan A: In-Route Insertion into `TRK-05` with 0 existing SLA violations** vs. **Plan B: Dedicated Reserve Van Dispatch**).
4. **Custom Mode:**
   - Judge clicks any coordinate on the Jabodetabek map and/or types a free-text Indonesian driver report (e.g., *"TRK-01 bocor ban dekat BSD, bawa susu segar 120kg"*). Resolves via Jabodetabek gazetteer + 7 safe handoff nodes (widening radius to 35 km adaptively if needed) + live Open-Meteo weather at exact clicked coordinates.

### 5.8 API Endpoints Contract

| Method & Path | Purpose |
|---|---|
| `GET /api/health` | Health check + DB & active free-tier LLM provider readiness |
| `GET /api/state` | Workspace-scoped `fleets`, `handoff_points`, `shipments`, latest `agent_run`, cached weather |
| `POST /api/demo/reset` | Resets ONLY caller's `workspace_id` to clean Jabodetabek seed + fresh genesis SHA-256 audit entry |
| `POST /api/incidents/analyze` | Starts async agent run from `{ scenario_key }` OR `{ raw_report_text, lat?, lng?, fleet_code? }` |
| `GET /api/runs/{run_id}/stream` | SSE stream emitting ordered `tool_execution_traces` (replays past traces on reconnect) |
| `GET /api/runs/{run_id}` | Full persistent run state for refresh recovery |
| `POST /api/runs/{run_id}/resolve` | HITL resolution (`{ decision, selected_option_id?, idempotency_key, notes? }`) |
| `GET /api/runs/{run_id}/manifest.pdf` | Streams ReportLab PDF Revised Route & Safe Handoff Manifest |
| `GET /api/audit/verify` | Recomputes caller workspace's SHA-256 `audit_logs` chain (`{ valid, total_entries, latest_hash }`) |

### 5.9 UI/UX Architecture (Desktop & Mobile)

- **Visual Direction:** Institutional Dark Command Center (`#0B1120` canvas, `#111827` panels, crisp `1px` borders, `tabular-nums` for Rupiah/ETA/temperature).
- **Semantic Map Layers:** Disrupted route (`#EF4444` dashed), Flood hazard polygon (`#F59E0B` translucent hatched overlay), Plan A rescue preview & committed active route (`#10B981` emerald), Plan B hub staging preview (`#38BDF8` sky blue), distinct Cold-Hub & Safe Rest Area shield markers.
- **Desktop (`>= 1024px`):** Top status header (Brand `Alira`, Live Open-Meteo badge, Audit Chain Verified pill, `Reset Demo DB`), 1-Click Scenario Strip + `Lapor Insiden Bebas`, 3-pane body (Left 22% Fleet/Cargo Health; Center 52% MapLibre + Bottom HITL Decision Drawer with live route hover-preview; Right 26% Glass-Box Live SSE Trace with expandable JSON, ms latencies, active LLM provider pill, & `Fallback` badges).
- **Mobile (`< 768px` — IG Voter QR View):** Compact top bar + single 1-click CTA button, interactive map in top `45vh`, swipeable/tabbed bottom sheet (`Keputusan HITL` | `Otak Agen` | `Armada`).

---

## 6. What Is Left to the Builder

- Exact component file breakdown inside `apps/web/src` and `apps/api/app`.
- Exact Jabodetabek lat/lng coordinate table for the 6 seeded fleets, 12 shipments, 3 cold-hubs, and 4 safe handoff points (verified on Jabodetabek roads/rest areas).
- Exact LLM system prompt wording and Pydantic tool-schema definitions for both `google-genai` and OpenAI-compatible (`groq`/`openrouter`) tool formats.
- ReportLab PDF layout styling for the Revised Route Manifest.
- Automated `pytest` suite covering deterministic optimizer math, thermal compatibility rejection cases, multi-stop SLA ripple calculation, OSRM/Open-Meteo fallback paths, multi-provider LLM failover + fail-closed behavior, HITL idempotency (`200` replay & `409` conflict), workspace isolation, and SHA-256 audit chain integrity.
