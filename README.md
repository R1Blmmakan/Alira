# 1. Alira — Cold-Chain Logistics Disruption Re-Routing Copilot

> Zero-login, map-first **Agentic AI** command center for mid-route cold-chain & same-day logistics disruption recovery across the **Jabodetabek corridor**.  
> Built for **Tech League 2026 (GDGoC IPB University)** — *Agentic Era: Human-AI Collaboration in the Digital Economy*.

[![License: MIT](https://img.shields.io/badge/License-MIT-10b981.svg)](./LICENSE)
[![FastAPI](https://img.shields.io/badge/Backend-FastAPI%20%7C%20Python%203.12%2B-009688.svg)](./apps/api)
[![Next.js](https://img.shields.io/badge/Frontend-Next.js%2015%20%7C%20React%2019-0f172a.svg)](./apps/web)
[![MapLibre](https://img.shields.io/badge/Map-MapLibre%20GL%20JS-38bdf8.svg)](https://maplibre.org/)

Alira helps SME cold-chain dispatchers recover from mid-route truck breakdowns, refrigeration failures, corridor flooding, and emergency vaccine surge orders in seconds—replacing 30–60 minutes of manual calls and spreadsheet triage. Every route calculation and Rupiah impact runs in deterministic Python `Decimal` tools, while the LLM genuinely branches across solver strategies and pauses at a **persistent Human-in-the-Loop (HITL) approval gate** before mutating active fleet schedules.

---

## 2. Key Features

- **Map-First Dark Command Center (Desktop & Mobile):** Interactive Jabodetabek corridor map built with MapLibre GL JS (Carto Dark Matter tiles, zero map API key needed) showing 6 active fleets, 3 Cold-Hubs, 4 safe Rest Area/Toll Exit handoff points, 12 shipments, flood hazard overlays, and hoverable Plan A vs. Plan B route previews. Responsive mobile bottom sheet (`Keputusan HITL` | `Otak Agen` | `Armada`) for instant QR-scan demos.
- **True Adaptive Agentic Tool Loop (8 Canonical Tools):** Powered by real native function calling—not a hardcoded linear script. The agent inspects live weather and thermal spoilage exposure, widens handoff search radius adaptively when out of range, and genuinely branches between:
  - `solve_split_load_rescue` — Safe Rest Area/Toll Exit split-load handoff with SLA ripple evaluation on rescue fleets.
  - `solve_cold_hub_emergency_staging` — Flood-bypass Cold-Hub staging (skipping split-load when corridors are flooded or rescue trucks are unreachable).
  - `solve_surge_order_absorption` — Multi-stop insertion for unassigned emergency hospital vaccine orders (`SHP-VAC-099`), skipping breakdown tools entirely.
- **Zero-Hallucination Deterministic Math:** Pure Python `Decimal` engines enforce strict temperature-zone compatibility (`FROZEN` → `FROZEN`/`DUAL_ZONE`, `CHILLED` → `CHILLED`/`DUAL_ZONE`, `AMBIENT` → any), 15-minute safe handoff transfer windows, thermal spoilage countdowns, extra fuel cost (`Rp 4.500/km`), and SLA ripple penalties.
- **Live Open-Meteo Weather & OSRM Routing with Transparent Fallbacks:** Strict `3.0s` timeout per external API call. When OSRM or Open-Meteo times out or fails, Alira deterministically falls back to Road-Factor Haversine (`× 1.35`) or cached Jabodetabek weather snapshots and transparently marks `is_fallback: true` in the live SSE trace.
- **Multi-Provider Free-Tier LLM Failover & Fail-Closed Integrity:** Ordered automatic failover across **Google Gemini** (`google-genai`, Google AI Studio `AQ.`/`AIza` keys with `gemini-3.5-flash-lite` → `gemini-helium`, plus optional `GEMINI_USE_VERTEXAI=true`), **Groq** (`qwen/qwen3.8-27b` → `openai/gpt-oss-120b`), and **OpenRouter** (`openrouter/free`). On total outage, runs cleanly transition to `FAILED` with zero fabricated output.
- **Persistent, Idempotent HITL Dispatch Gate:** Agent runs pause in PostgreSQL/SQLite (`PAUSED_AWAITING_HITL`). Approval requires explicit dispatcher action with server-enforced `idempotency_key` (`200 OK` replay on duplicates, `409 Conflict` on conflicting decisions) and atomic route/fleet/shipment updates.
- **Downloadable PDF Manifest & SHA-256 Audit Chain:** Approved dispatches generate a ReportLab **Revised Route & Safe Handoff Manifest** (`GET /api/runs/{run_id}/manifest.pdf`), persisted alongside structured dispatch webhook JSON and a tamper-evident SHA-256 hash-chained `audit_logs` ledger (`GET /api/audit/verify`).
- **Per-Visitor Workspace Isolation:** Zero login walls with automatic anonymous `X-Workspace-Id` isolation (`localStorage`), lazy Jabodetabek seeding, scoped `Reset Demo DB`, and 24-hour idle workspace cleanup.
- **Glass-Box Real-Time SSE Trace:** Streams ordered `PLAN`, `TOOL_CALL`, `TOOL_RESULT`, `ADAPTIVE_BRANCH`, `HITL_PAUSE`, and `ERROR` events over `text/event-stream` with millisecond latencies, active LLM provider pill, expandable JSON payloads, and reconnect replay.

---

## 3. Tech Stack

| Layer | Technologies |
|---|---|
| **Frontend (`apps/web`)** | Next.js 15 (App Router), React 19, TypeScript, Tailwind CSS v4, MapLibre GL JS, Lucide React |
| **Backend (`apps/api`)** | Python 3.12+ / 3.13, FastAPI, Pydantic v2, pydantic-settings, SQLAlchemy 2.0 (async), `asyncpg`, `aiosqlite`, `httpx`, ReportLab |
| **LLM Orchestration** | `google-genai` (Gemini Express/AI Studio), `openai` async SDK (Groq & OpenRouter OpenAI-compatible endpoints) |
| **Database** | PostgreSQL (**Neon** serverless in production), SQLite (`aiosqlite`) for local dev & `pytest` |
| **External Open Data** | Open-Meteo Forecast API (live weather), OSRM Public Routing API (road geometry & alternatives), Esri Dark Gray Canvas / OpenStreetMap tiles |
| **Streaming & Security** | Native FastAPI SSE (`text/event-stream`), SHA-256 chained audit log, sliding-window per-IP rate limiter, concurrency guard, fail-closed CORS & proxy-header trust gate |
| **Hosting Configs** | Vercel (`apps/web/vercel.json`), Railway / Cloud Run (`apps/api/Dockerfile`, `apps/api/railway.json`) |

---

## 4. System Prerequisites

- **Python** `>= 3.12` (tested on Python `3.13`)
- **Node.js** `>= 20` (with `npm`)
- **Git**
- **Optional:** Docker (for containerized API verification) and a PostgreSQL instance (e.g., Neon free tier) for production parity
- **LLM API Key (at least one, free-tier without credit card):**
  - Google AI Studio (`AQ....` or `AIza...`, optional `GEMINI_USE_VERTEXAI=true` for Vertex AI Express), **and/or**
  - Groq Cloud (`GROQ_API_KEY`), **and/or**
  - OpenRouter (`OPENROUTER_API_KEY`)

---

## 5. Environment Variables

> **Security:** Never commit real `.env` files or API keys. Only `.env.example` templates with placeholder values are tracked in Git.

### Backend (`apps/api/.env`)

Copy `apps/api/.env.example` to `apps/api/.env`:

| Variable | Default / Example | Required | Description |
|---|---|---|---|
| `APP_ENV` | `development` | No | Environment label reported by `/api/health` |
| `DATABASE_URL` | `sqlite+aiosqlite:///./alira_local.db` | No | SQLAlchemy async DB URL (`postgresql+asyncpg://...` for Neon/Postgres) |
| `ALLOWED_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | No | Comma-separated CORS origins allowed by FastAPI |
| `GEMINI_API_KEYS` | *(blank by default)* | One LLM provider* | Comma-separated Google AI Studio (`AQ....` / `AIza...`) keys |
| `GEMINI_PRIMARY_MODEL` | `gemini-3.5-flash-lite` | No | Primary Gemini model identifier (low-latency free-tier default) |
| `GEMINI_FALLBACK_MODEL` | `gemini-helium` | No | Fallback Gemini model identifier |
| `GEMINI_USE_VERTEXAI` | `false` | No | Set `true` only if routing `GEMINI_API_KEYS` to Vertex AI Express Mode (`aiplatform.googleapis.com`) |
| `GROQ_API_KEY` | `your-groq-api-key` | One LLM provider* | Groq Cloud API key for OpenAI-compatible failover |
| `GROQ_PRIMARY_MODEL` | `qwen/qwen3.8-27b` | No | Primary Groq tool-calling model |
| `GROQ_FALLBACK_MODEL` | `openai/gpt-oss-120b` | No | Secondary Groq fallback model |
| `OPENROUTER_API_KEY` | `your-openrouter-api-key` | One LLM provider* | OpenRouter API key for tertiary free-tier failover |
| `OPENROUTER_MODEL` | `openrouter/free` | No | OpenRouter tool-capable model/router |
| `EXTERNAL_API_TIMEOUT_SECONDS` | `3.0` | No | Strict timeout for Open-Meteo & OSRM calls before fallback |
| `LLM_TIMEOUT_SECONDS` | `15.0` | No | Per-attempt timeout before failing over to the next LLM provider |
| `RATE_LIMIT_MAX_REQUESTS` | `4` | No | Max `POST /api/incidents/analyze` calls per IP per window |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | No | Sliding window duration in seconds for per-IP rate limiting |
| `MAX_CONCURRENT_RUNS` | `3` | No | Global cap on simultaneous active agent runs |
| `WORKSPACE_IDLE_TTL_HOURS` | `24` | No | Retention period before idle anonymous workspaces are pruned |
| `DEFAULT_WORKSPACE_ID` | `public-sandbox` | No | Fallback workspace when `X-Workspace-Id` header is omitted |
| `TRUST_PROXY_HEADERS` | `false` | No | Set `true` **only** behind a trusted reverse proxy (e.g., Railway/Cloud Run) to read `X-Forwarded-For` |

\*At least one of `GEMINI_API_KEYS`, `GROQ_API_KEY`, or `OPENROUTER_API_KEY` must be configured for live LLM runs.

### Frontend (`apps/web/.env.local`)

Copy `apps/web/.env.example` to `apps/web/.env.local`:

| Variable | Default / Example | Required | Description |
|---|---|---|---|
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000` | Yes | Public base URL of the running FastAPI backend (browser-visible, no secrets) |

---

## 6. Getting Started

### Local Development

#### 1. Clone the repository

```bash
git clone https://github.com/R1Blmmakan/Alira.git
cd Alira
```

#### 2. Backend Setup (`apps/api`)

**Windows (PowerShell):**

```powershell
Set-Location apps\api
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
# Edit apps\api\.env with your free-tier LLM key(s)
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

**macOS / Linux (Bash):**

```bash
cd apps/api
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev]"
cp .env.example .env
# Edit apps/api/.env with your free-tier LLM key(s)
uvicorn app.main:app --reload --port 8000
```

#### 3. Frontend Setup (`apps/web`)

In a second terminal from the repo root:

```bash
cd apps/web
npm install
cp .env.example .env.local   # On Windows PowerShell: Copy-Item .env.example .env.local
npm run dev
```

Open `http://localhost:3000` in your browser.

#### 4. Run Automated Verification

```bash
# Backend tests (zero warnings enforced via pyproject.toml)
apps/api/.venv/bin/pytest apps/api/tests -v        # Windows: apps\api\.venv\Scripts\pytest.exe apps\api\tests -v

# Frontend typecheck & production build
npm --prefix apps/web run typecheck
npm --prefix apps/web run build
```

### Production Deployment Guide

- **Database (Neon PostgreSQL):** Create a free Neon database and supply `DATABASE_URL=postgresql+asyncpg://<user>:<pass>@<host>/<db>?ssl=require`. Tables initialize automatically on FastAPI startup (`init_db`).
- **Backend (Railway / Cloud Run):** Create a service pointing at Root Directory **`apps/api`**. Railway automatically uses [`apps/api/railway.json`](./apps/api/railway.json) and [`apps/api/Dockerfile`](./apps/api/Dockerfile) with healthcheck `/api/health`. Set `ALLOWED_ORIGINS` to your deployed Vercel domain and `TRUST_PROXY_HEADERS=true`.
- **Frontend (Vercel):** Import the repo with Root Directory **`apps/web`** (configured via [`apps/web/vercel.json`](./apps/web/vercel.json)) and set `NEXT_PUBLIC_API_URL` to your deployed backend URL.

---

## 7. Usage Example

### Option A — Interactive Web UI

1. **Scenario 1 (`Truk #04 Mogok + Suhu Kritis`):** Dual-zone `TRK-04` compressor fails at KM 19 Jagorawi (`220 kg` frozen beef at `-13.5°C` + `60 kg` chilled cargo at `+2.4°C`, `Rp 14.200.000` exposure). Agent compares Plan A (safe split-load handoff at `Rest Area KM 21 Jagorawi` to `TRK-02` + `TRK-05`) vs. Plan B (`Cibubur Cold-Hub` staging).
2. **Scenario 2 (`Banjir Koridor Bekasi`):** Flood polygon blocks Bekasi–Cikarang around `TRK-03`. Agent logs `ADAPTIVE_BRANCH`, skips infeasible split-load, and evaluates flood-bypass `Bekasi Cold-Hub` staging vs. partial salvage.
3. **Scenario 3 (`Order Vaksin Darurat Depok`):** Unassigned urgent hospital vaccine batch (`SHP-VAC-099`, `45 kg`, 45-min SLA) staged at `Depok Medical Cold-Hub`. Agent invokes `solve_surge_order_absorption` to evaluate zero-ripple in-route absorption vs. dedicated reserve dispatch.
4. **Custom Mode (`Lapor Insiden Bebas`):** Click any point on the Jabodetabek map and/or enter an Indonesian driver report such as `"TRK-01 bocor ban dekat BSD, bawa susu segar 120kg"`.

Inspect live tool calls in the right pane, hover Plan A/B cards to preview routes on the map, click **Setujui & Dispatch** to execute the atomic HITL update, then download the **Revised Route & Safe Handoff Manifest PDF**.

### Option B — Direct API Flow (`curl`)

```bash
# 1. Check backend & configured LLM provider labels (no secrets exposed)
curl -s http://localhost:8000/api/health

# 2. Fetch workspace state (lazily seeds 6 fleets, 7 handoff points, 12 shipments)
curl -s -H "X-Workspace-Id: demo-cli-01" http://localhost:8000/api/state

# 3. Trigger Scenario 1 analysis
curl -s -X POST http://localhost:8000/api/incidents/analyze \
  -H "Content-Type: application/json" \
  -H "X-Workspace-Id: demo-cli-01" \
  -d '{"scenario_key":"breakdown_thermal"}'
# -> 202 {"run_id":"<RUN_ID>","incident_id":"<INCIDENT_ID>","status":"RUNNING","workspace_id":"demo-cli-01"}

# 4. Stream real-time agent traces over SSE until PAUSED_AWAITING_HITL
curl -N "http://localhost:8000/api/runs/<RUN_ID>/stream?workspace_id=demo-cli-01"

# 5. Approve recommended plan (idempotent!)
curl -s -X POST "http://localhost:8000/api/runs/<RUN_ID>/resolve" \
  -H "Content-Type: application/json" \
  -H "X-Workspace-Id: demo-cli-01" \
  -d '{"decision":"APPROVE","selected_option_id":"PLAN_A","idempotency_key":"cli-approve-001","notes":"Approved by dispatcher"}'

# 6. Download PDF Manifest & verify SHA-256 audit chain
curl -sL "http://localhost:8000/api/runs/<RUN_ID>/manifest.pdf?workspace_id=demo-cli-01" -o manifest.pdf
curl -s -H "X-Workspace-Id: demo-cli-01" http://localhost:8000/api/audit/verify

# 7. Reset only this workspace back to genesis state
curl -s -X POST -H "X-Workspace-Id: demo-cli-01" http://localhost:8000/api/demo/reset
```

---

## 8. Demo Credentials / Zero-Login Access

Alira intentionally uses **no login wall, no passwords, and no user registration** so Tech League 2026 judges and public voters can evaluate the live product immediately:

- **Default Access:** Open the web app directly (`http://localhost:3000` locally or the public deployment URL).
- **Session Isolation:** Each browser automatically generates a persistent anonymous `workspace_id` saved in `localStorage` and sent via `X-Workspace-Id`. Public visitors never collide with or overwrite each other's fleet state, runs, or audit logs.
- **API Fallback Workspace:** Requests omitting `X-Workspace-Id` use `DEFAULT_WORKSPACE_ID` (`public-sandbox`).
- **One-Click Reset:** Click **`Reset Demo DB`** in the top header (or `POST /api/demo/reset`) to restore only your workspace to the initial Jabodetabek seed with a fresh genesis SHA-256 audit entry (`total_entries: 1`, `valid: true`).
- **Data Privacy:** 100% synthetic fleet, driver, cargo, and shipment data—zero real personal data (PII).

---

## 9. License & Acknowledgments

### License

Distributed under the **MIT License**. See [`LICENSE`](./LICENSE) for full terms.

### Transparent AI Usage Disclosure

In accordance with Tech League 2026 academic integrity & originality guidelines:

- **Runtime Agentic LLM APIs:** Alira orchestrates live tool calling via free-tier APIs from **Google Gemini** (`google-genai`), **Groq Cloud** (`qwen/qwen3.8-27b` / `openai/gpt-oss-120b`), and **OpenRouter** (`openrouter/free`). All numerical route, cost, SLA, and spoilage calculations are performed deterministically in Python (`Decimal`), not by LLMs.
- **Development Assistance:** AI coding assistants were used to accelerate scaffolding, test generation, and documentation review, with human engineering oversight and full architectural verification.

### Open-Data & Open-Source Attribution

- **Weather Data:** [Open-Meteo](https://open-meteo.com/) Free Weather Forecast API (CC BY 4.0)
- **Road Routing Geometry:** [OSRM](https://project-osrm.org/) (Open Source Routing Machine) public routing service
- **Map Tiles & Data:** © [Esri](https://www.esri.com/) (World Dark Gray Canvas), HERE, Garmin, © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, rendered with [MapLibre GL JS](https://maplibre.org/)
- **Key Libraries:** FastAPI, SQLAlchemy, Pydantic, ReportLab, Next.js, React, Tailwind CSS, Lucide Icons
