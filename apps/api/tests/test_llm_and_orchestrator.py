from __future__ import annotations

import asyncio
from decimal import Decimal
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.agent.llm_adapter import (
    AllProvidersExhaustedError,
    GoogleGenAIProvider,
    LLMResponse,
    MultiProviderLLMClient,
    OpenAICompatibleProvider,
    ToolCallRequest,
    build_default_llm_client,
)
from app.agent.orchestrator import (
    ALL_PROVIDERS_EXHAUSTED_MESSAGE,
    RunStreamBroker,
    _compact_for_llm,
    run_agent_for_incident,
)
from app.agent.prompts import SYSTEM_PROMPT, build_initial_user_prompt
from app.agent.rate_limit import ConcurrencyGuard, SlidingWindowRateLimiter
from app.audit import verify_audit_chain
from app.config import Settings
from app.external.gazetteer import BEKASI_FLOOD_POLYGON
from app.external.weather import clear_weather_cache
from app.models import AgentRun, Fleet, Incident, Shipment, ToolExecutionTrace
from app.seed import ensure_workspace_seeded, get_fleet_by_code


@pytest.fixture(autouse=True)
def _reset_weather_cache() -> Any:
    clear_weather_cache()
    yield
    clear_weather_cache()


def _make_session_factory(db_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )


def _mock_http_client(
    *,
    temp: float = 31.0,
    rain: float = 2.0,
    precipitation: float = 2.0,
    wind: float = 12.0,
    weather_code: int = 61,
    osrm_speed_kmh: float = 48.0,
) -> httpx.AsyncClient:
    """Mock Open-Meteo and OSRM deterministically with zero live network calls."""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.open-meteo.com" in url:
            return httpx.Response(
                200,
                json={
                    "current": {
                        "time": "2026-12-26T10:00",
                        "temperature_2m": temp,
                        "precipitation": precipitation,
                        "rain": rain,
                        "wind_speed_10m": wind,
                        "weather_code": weather_code,
                    }
                },
            )
        if "router.project-osrm.org" in url:
            raw_coords = url.split("/driving/")[1].split("?")[0]
            pairs = [
                [float(part.split(",")[0]), float(part.split(",")[1])]
                for part in raw_coords.split(";")
            ]
            from app.external.gazetteer import haversine_km

            dist_km = Decimal("0.000")
            for idx in range(len(pairs) - 1):
                dist_km += haversine_km(
                    pairs[idx][1], pairs[idx][0], pairs[idx + 1][1], pairs[idx + 1][0]
                )
            road_km = dist_km * Decimal("1.30")
            duration_s = float(road_km) / osrm_speed_kmh * 3600.0
            return httpx.Response(
                200,
                json={
                    "code": "Ok",
                    "routes": [
                        {
                            "distance": float(road_km * Decimal("1000")),
                            "duration": duration_s,
                            "geometry": {"type": "LineString", "coordinates": pairs},
                        }
                    ],
                },
            )
        return httpx.Response(404, text=f"unexpected url: {url}")

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class _FailingProvider:
    def __init__(self, label: str, exc: Exception, api_key: str = "") -> None:
        self.label = label
        self._exc = exc
        self._api_key = api_key
        self.calls = 0

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system_instruction: str,
    ) -> LLMResponse:
        self.calls += 1
        raise self._exc


class _ScriptedProvider:
    def __init__(self, label: str, script: list[LLMResponse]) -> None:
        self.label = label
        self._script = list(script)
        self.calls = 0
        self.seen_messages: list[list[dict[str, Any]]] = []
        self.seen_system: list[str] = []

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system_instruction: str,
    ) -> LLMResponse:
        self.seen_messages.append(json.loads(json.dumps(messages, default=str)))
        self.seen_system.append(system_instruction)
        if not self._script:
            raise AssertionError(f"Scripted provider {self.label} ran out of responses")
        self.calls += 1
        return self._script.pop(0)


# ---------------------------------------------------------------------------
# 1. LLM Adapter tests
# ---------------------------------------------------------------------------


def test_google_provider_defaults_to_ai_studio_for_aq_and_supports_opt_in_vertexai() -> None:
    aq_key = "AQ.fake-ai-studio-key-1234567890"
    aiza_key = "AIzaFakeStudioKey1234567890abcdef"

    with patch("app.agent.llm_adapter.genai.Client") as mock_client_cls:
        mock_client_cls.return_value = MagicMock()
        # Google AI Studio issues AQ. keys directly for the Developer API (vertexai=False).
        aq_provider = GoogleGenAIProvider(
            api_key=aq_key,
            model="gemini-3.5-flash-lite",
            label="gemini-1:gemini-3.5-flash-lite",
            timeout_seconds=15.0,
        )
        assert aq_provider.vertexai is False
        _, aq_kwargs = mock_client_cls.call_args
        assert aq_kwargs["vertexai"] is False
        assert aq_kwargs["api_key"] == aq_key
        assert aq_key not in repr(aq_provider)

        # Explicit opt-in enables Vertex AI Express Mode when desired.
        vertex_provider = GoogleGenAIProvider(
            api_key=aq_key,
            model="gemini-helium",
            label="gemini-1:gemini-helium",
            timeout_seconds=15.0,
            vertexai=True,
        )
        assert vertex_provider.vertexai is True
        _, vertex_kwargs = mock_client_cls.call_args
        assert vertex_kwargs["vertexai"] is True
        assert vertex_kwargs["api_key"] == aq_key
        assert aq_key not in repr(vertex_provider)

        aiza_provider = GoogleGenAIProvider(
            api_key=aiza_key,
            model="gemini-3.5-flash-lite",
            label="gemini-2:gemini-3.5-flash-lite",
            timeout_seconds=15.0,
        )
        assert aiza_provider.vertexai is False
        _, aiza_kwargs = mock_client_cls.call_args
        assert aiza_kwargs["vertexai"] is False
        assert aiza_kwargs["api_key"] == aiza_key
        assert aiza_key not in repr(aiza_provider)


def test_google_provider_rejects_deprecated_models() -> None:
    for bad_model in ("gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-pro"):
        with pytest.raises(ValueError, match="deprecated"):
            GoogleGenAIProvider(
                api_key="AIzaFakeKey1234567890",
                model=bad_model,
                label=f"gemini-1:{bad_model}",
                client=MagicMock(),
            )


def test_build_default_llm_client_orders_providers_and_skips_blank_keys() -> None:
    settings = Settings(
        gemini_api_keys="AQ.keyOneFake00001, AIzaKeyTwoFake00002",
        gemini_primary_model="gemini-helium",
        gemini_fallback_model="gemini-3.5-flash-lite",
        groq_api_key="gsk_fakeGroqKey1234567890",
        groq_primary_model="llama-3.3-70b-versatile",
        groq_fallback_model="llama-3.1-8b-instant",
        openrouter_api_key="sk-or-v1-fakeOpenRouterKey123456",
        openrouter_model="openrouter/free",
    )
    with (
        patch("app.agent.llm_adapter.genai.Client", return_value=MagicMock()),
        patch("app.agent.llm_adapter.openai.AsyncOpenAI", return_value=MagicMock()),
    ):
        client = build_default_llm_client(settings)

    assert client.configured_labels == [
        "gemini-1:gemini-helium",
        "gemini-1:gemini-3.5-flash-lite",
        "gemini-2:gemini-helium",
        "gemini-2:gemini-3.5-flash-lite",
        "groq:llama-3.3-70b-versatile",
        "groq:llama-3.1-8b-instant",
        "openrouter:openrouter/free",
    ]


def test_settings_default_live_llm_models() -> None:
    defaults = Settings(_env_file=None)
    assert defaults.gemini_primary_model == "gemini-3.5-flash-lite"
    assert defaults.gemini_fallback_model == "gemini-helium"
    assert defaults.gemini_use_vertexai is False
    assert defaults.groq_primary_model == "qwen/qwen3.8-27b"
    assert defaults.groq_fallback_model == "openai/gpt-oss-120b"
    assert defaults.openrouter_model == "openrouter/free"


@pytest.mark.asyncio
async def test_google_provider_preserves_thought_signature_and_batches_tool_responses() -> None:
    fake_client = MagicMock()
    fc_part = SimpleNamespace(
        thought=False,
        text=None,
        function_call=SimpleNamespace(id="fc_1", name="resolve_incident_context", args={"incident_type": "BREAKDOWN_THERMAL"}),
        thought_signature=b"opaque-sig-bytes",
    )
    fake_response = SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=[fc_part]))]
    )
    fake_client.aio.models.generate_content = AsyncMock(return_value=fake_response)

    provider = GoogleGenAIProvider(
        api_key="AQ.fakeKeyForSigTest123",
        model="gemini-helium",
        label="gemini-1:gemini-helium",
        client=fake_client,
    )
    resp = await provider.chat_with_tools(
        messages=[
            {"role": "user", "content": "start"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "prev_1",
                        "name": "tool_a",
                        "arguments": {"x": 1},
                        "thought_signature": b"prev-sig",
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "prev_1", "name": "tool_a", "content": '{"ok": true}'},
            {"role": "tool", "tool_call_id": "prev_2", "name": "tool_b", "content": '{"ok": false}'},
        ],
        tools=[
            {
                "name": "resolve_incident_context",
                "description": "Resolve incident",
                "parameters": {"type": "object", "properties": {}},
            }
        ],
        system_instruction=SYSTEM_PROMPT,
    )
    assert resp.provider_label == "gemini-1:gemini-helium"
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].id == "fc_1"
    assert resp.tool_calls[0].thought_signature == b"opaque-sig-bytes"

    call_kwargs = fake_client.aio.models.generate_content.call_args.kwargs
    contents = call_kwargs["contents"]
    # user, model (with thought_signature), single batched user Content for both tool responses
    assert len(contents) == 3
    assert contents[1].role == "model"
    assert contents[1].parts[0].thought_signature == b"prev-sig"
    assert contents[2].role == "user"
    assert len(contents[2].parts) == 2


@pytest.mark.asyncio
async def test_openai_compatible_provider_parses_tool_calls_and_drops_thought_signature() -> None:
    fake_oai = MagicMock()
    tc_obj = SimpleNamespace(
        id="call_groq_1",
        function=SimpleNamespace(
            name="fetch_live_weather_risk",
            arguments=json.dumps({"lat": -6.37, "lng": 106.89}),
        ),
    )
    fake_completion = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="Checking weather.", tool_calls=[tc_obj])
            )
        ]
    )
    fake_oai.chat.completions.create = AsyncMock(return_value=fake_completion)

    provider = OpenAICompatibleProvider(
        api_key="gsk_secretFakeTestKey000",
        base_url="https://api.groq.com/openai/v1",
        model="llama-3.3-70b-versatile",
        label="groq:llama-3.3-70b-versatile",
        client=fake_oai,
    )
    resp = await provider.chat_with_tools(
        messages=[
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "prev_1",
                        "name": "tool_a",
                        "arguments": {"x": 1},
                        "thought_signature": b"must-not-be-sent",
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "prev_1", "name": "tool_a", "content": '{"ok": true}'},
        ],
        tools=[
            {
                "name": "fetch_live_weather_risk",
                "description": "Weather",
                "parameters": {"type": "object", "properties": {}},
            }
        ],
        system_instruction="sys",
    )
    assert resp.provider_label == "groq:llama-3.3-70b-versatile"
    assert resp.text == "Checking weather."
    assert resp.tool_calls == [
        ToolCallRequest(
            id="call_groq_1",
            name="fetch_live_weather_risk",
            arguments={"lat": -6.37, "lng": 106.89},
        )
    ]
    sent_messages = fake_oai.chat.completions.create.call_args.kwargs["messages"]
    assert "thought_signature" not in json.dumps(sent_messages)


@pytest.mark.asyncio
async def test_multi_provider_failover_google_429_to_groq_success() -> None:
    secret_gemini = "AQ.SUPERSECRETGEMINIKEY99999"
    google = _FailingProvider(
        "gemini-1:gemini-helium",
        RuntimeError(f"429 RESOURCE_EXHAUSTED for key={secret_gemini}"),
        api_key=secret_gemini,
    )
    groq = _ScriptedProvider(
        "groq:llama-3.3-70b-versatile",
        [
            LLMResponse(
                provider_label="groq:llama-3.3-70b-versatile",
                text="Routing via Groq",
                tool_calls=[],
            )
        ],
    )
    client = MultiProviderLLMClient([google, groq])
    resp = await client.chat_with_tools(
        messages=[{"role": "user", "content": "test"}],
        tools=[],
        system_instruction="sys",
    )
    assert google.calls == 1
    assert groq.calls == 1
    assert resp.provider_label == "groq:llama-3.3-70b-versatile"
    assert resp.text == "Routing via Groq"


@pytest.mark.asyncio
async def test_all_providers_exhausted_sanitizes_secrets() -> None:
    gemini_secret = "AQ.REAL_LOOKING_GEMINI_SECRET_987654321"
    aiza_secret = "AIzaSySecretStudioKeyABCDEF123456"
    groq_secret = "gsk_SuperSecretGroqToken987654321"
    openrouter_secret = "sk-or-v1-SuperSecretOpenRouterToken9876"

    client = MultiProviderLLMClient(
        [
            _FailingProvider(
                "gemini-1:gemini-helium",
                RuntimeError(f"429 quota exceeded x-goog-api-key: {gemini_secret}"),
                api_key=gemini_secret,
            ),
            _FailingProvider(
                "gemini-2:gemini-3.5-flash-lite",
                RuntimeError(f"403 invalid api_key={aiza_secret}"),
                api_key=aiza_secret,
            ),
            _FailingProvider(
                "groq:llama-3.3-70b-versatile",
                RuntimeError(f"401 Authorization: Bearer {groq_secret}"),
                api_key=groq_secret,
            ),
            _FailingProvider(
                "openrouter:openrouter/free",
                asyncio.TimeoutError(f"timeout with {openrouter_secret}"),
                api_key=openrouter_secret,
            ),
        ]
    )

    with pytest.raises(AllProvidersExhaustedError) as exc_info:
        await client.chat_with_tools(
            messages=[{"role": "user", "content": "test"}],
            tools=[],
            system_instruction="sys",
        )

    err_text = str(exc_info.value)
    for secret in (gemini_secret, aiza_secret, groq_secret, openrouter_secret):
        assert secret not in err_text
    assert "gemini-1:gemini-helium" in err_text
    assert "openrouter:openrouter/free" in err_text
    assert len(exc_info.value.failures) == 4


# ---------------------------------------------------------------------------
# 2. Orchestrator tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_orchestrator_total_outage_fails_closed_without_fake_plans_or_secrets(
    db_engine: AsyncEngine,
) -> None:
    session_factory = _make_session_factory(db_engine)
    workspace_id = "ws-outage-test"
    leaked_secret = "AQ.NEVER_LEAK_THIS_KEY_1234567890"

    async with session_factory() as session:
        await ensure_workspace_seeded(session, workspace_id)
        trk04 = await get_fleet_by_code(session, workspace_id, "TRK-04")
        assert trk04 is not None
        incident = Incident(
            workspace_id=workspace_id,
            scenario_key="breakdown_thermal",
            raw_report_text="TRK-04 mogok dan chiller mati di Tol Jagorawi KM 18",
            disrupted_fleet_id=trk04.id,
            incident_type="BREAKDOWN_THERMAL",
            lat=-6.3700,
            lng=106.8900,
        )
        session.add(incident)
        await session.flush()
        run = AgentRun(
            workspace_id=workspace_id,
            incident_id=incident.id,
            status="RUNNING",
        )
        session.add(run)
        await session.commit()
        run_id = run.id

    broker = RunStreamBroker()
    collected_events: list[dict[str, Any]] = []

    async def consume() -> None:
        async for ev in broker.subscribe(run_id):
            collected_events.append(ev)

    consumer = asyncio.create_task(consume())
    await asyncio.sleep(0)

    llm_client = MultiProviderLLMClient(
        [
            _FailingProvider(
                "gemini-1:gemini-helium",
                RuntimeError(f"503 unavailable key={leaked_secret}"),
                api_key=leaked_secret,
            )
        ]
    )

    async with _mock_http_client() as http_client:
        await run_agent_for_incident(
            run_id=run_id,
            workspace_id=workspace_id,
            session_factory=session_factory,
            llm_client=llm_client,
            broker=broker,
            http_client=http_client,
        )
    await asyncio.wait_for(consumer, timeout=3.0)

    async with session_factory() as session:
        refreshed_run = await session.get(AgentRun, run_id)
        assert refreshed_run is not None
        assert refreshed_run.status == "FAILED"
        assert refreshed_run.error_message == ALL_PROVIDERS_EXHAUSTED_MESSAGE
        assert refreshed_run.rescue_options_json is None
        assert refreshed_run.recommended_option_id is None
        assert leaked_secret not in (refreshed_run.error_message or "")

        traces = list(
            (
                await session.execute(
                    select(ToolExecutionTrace)
                    .where(ToolExecutionTrace.run_id == run_id)
                    .order_by(ToolExecutionTrace.step_index.asc())
                )
            ).scalars()
        )
        assert [t.step_index for t in traces] == list(range(1, len(traces) + 1))
        assert traces[0].step_type == "PLAN"
        assert traces[-1].step_type == "ERROR"
        assert leaked_secret not in json.dumps([t.summary for t in traces])
        assert leaked_secret not in json.dumps([t.output_json for t in traces])

        audit_check = await verify_audit_chain(session, workspace_id)
        assert audit_check.valid is True

    assert any(ev.get("event") == "status" and ev.get("status") == "FAILED" for ev in collected_events)


@pytest.mark.asyncio
async def test_orchestrator_scenario2_adaptive_branch_batch_and_hitl_pause(
    db_engine: AsyncEngine,
) -> None:
    session_factory = _make_session_factory(db_engine)
    workspace_id = "ws-scen2-orch"

    async with session_factory() as session:
        await ensure_workspace_seeded(session, workspace_id)
        trk03 = await get_fleet_by_code(session, workspace_id, "TRK-03")
        assert trk03 is not None
        before_fleets = {
            f.code: (f.status, f.used_load_kg, f.active_route_geojson)
            for f in (
                await session.execute(select(Fleet).where(Fleet.workspace_id == workspace_id))
            ).scalars()
        }
        before_shipments = {
            s.tracking_code: (s.fleet_id, s.status)
            for s in (
                await session.execute(select(Shipment).where(Shipment.workspace_id == workspace_id))
            ).scalars()
        }

        incident = Incident(
            workspace_id=workspace_id,
            scenario_key="weather_flood",
            raw_report_text="Banjir Bekasi Barat KM 14, TRK-03 terhambat cuaca ekstrem",
            disrupted_fleet_id=trk03.id,
            incident_type="WEATHER_FLOOD",
            hazard_polygon_geojson=BEKASI_FLOOD_POLYGON,
            hazard_speed_override=Decimal("0.45"),
            lat=-6.2450,
            lng=106.9850,
        )
        session.add(incident)
        await session.flush()
        run = AgentRun(
            workspace_id=workspace_id,
            incident_id=incident.id,
            status="RUNNING",
        )
        session.add(run)
        await session.commit()
        run_id = run.id

    # Script a realistic 4-turn adaptive batching LLM loop (matching Scenario 2).
    provider = _ScriptedProvider(
        "groq:llama-3.3-70b-versatile",
        [
            # Turn 1: parallel resolve_incident_context + fetch_live_weather_risk
            LLMResponse(
                provider_label="groq:llama-3.3-70b-versatile",
                text="Resolving incident and fetching weather.",
                tool_calls=[
                    ToolCallRequest(
                        id="c1",
                        name="resolve_incident_context",
                        arguments={"incident_type": "WEATHER_FLOOD", "fleet_code": "TRK-03"},
                    ),
                    ToolCallRequest(
                        id="c2",
                        name="fetch_live_weather_risk",
                        arguments={"lat": -6.2450, "lng": 106.9850, "hazard_speed_override": 0.45},
                    ),
                ],
            ),
            # Turn 2: parallel cargo exposure + narrow radius discovery (triggers WIDEN suggestion)
            LLMResponse(
                provider_label="groq:llama-3.3-70b-versatile",
                text="Inspecting cargo and scanning nearby handoffs.",
                tool_calls=[
                    ToolCallRequest(
                        id="c3",
                        name="inspect_cargo_and_thermal_exposure",
                        arguments={
                            "fleet_code": "TRK-03",
                            "ambient_temp_c": 31.0,
                            "is_thermal_failure": False,
                        },
                    ),
                    ToolCallRequest(
                        id="c4",
                        name="find_rescue_candidates_and_safe_handoffs",
                        arguments={
                            "lat": -6.2450,
                            "lng": 106.9850,
                            "required_temp_zones": ["FROZEN", "CHILLED"],
                            "total_weight_kg": 180.0,
                            "search_radius_km": 18.0,
                        },
                    ),
                ],
            ),
            # Turn 3: adaptive Cold-Hub emergency staging branch (produces PLAN_A and PLAN_B)
            LLMResponse(
                provider_label="groq:llama-3.3-70b-versatile",
                text="Branching to Cold-Hub emergency staging at CH-BKS.",
                tool_calls=[
                    ToolCallRequest(
                        id="c5",
                        name="solve_cold_hub_emergency_staging",
                        arguments={
                            "disrupted_fleet_code": "TRK-03",
                            "cold_hub_code": "CH-BKS",
                            "effective_speed_multiplier": 0.45,
                        },
                    ),
                ],
            ),
            # Turn 4: request HITL dispatch gate
            LLMResponse(
                provider_label="groq:llama-3.3-70b-versatile",
                text="Submitting options for dispatcher approval.",
                tool_calls=[
                    ToolCallRequest(
                        id="c6",
                        name="request_hitl_dispatch_gate",
                        arguments={
                            "recommended_option_id": "PLAN_A",
                            "reasoning_summary": "Pengalihan darurat ke CH-BKS menghindari zona banjir Bekasi dengan spoilage Rp 0.",
                            "driver_instructions_by_plan": {
                                "PLAN_A": "Arahkan TRK-03 ke Cold-Hub CH-BKS.",
                                "PLAN_B": "Kirim sebagian muatan prioritas ke CH-BKS.",
                            },
                            "client_notice_draft": "Pengiriman dialihkan melalui Cold-Hub Bekasi akibat banjir.",
                        },
                    ),
                ],
            ),
        ],
    )

    broker = RunStreamBroker()
    streamed: list[dict[str, Any]] = []

    async def consume() -> None:
        async for ev in broker.subscribe(run_id):
            streamed.append(ev)

    consumer = asyncio.create_task(consume())
    await asyncio.sleep(0)

    async with _mock_http_client() as http_client:
        await run_agent_for_incident(
            run_id=run_id,
            workspace_id=workspace_id,
            session_factory=session_factory,
            llm_client=MultiProviderLLMClient([provider]),
            broker=broker,
            http_client=http_client,
        )
    await asyncio.wait_for(consumer, timeout=5.0)

    async with session_factory() as session:
        refreshed_run = await session.get(AgentRun, run_id)
        assert refreshed_run is not None
        assert refreshed_run.status == "PAUSED_AWAITING_HITL"
        assert refreshed_run.llm_provider_used == "groq:llama-3.3-70b-versatile"
        assert refreshed_run.recommended_option_id == "PLAN_A"
        assert refreshed_run.rescue_options_json is not None
        assert {o["option_id"] for o in refreshed_run.rescue_options_json} == {"PLAN_A", "PLAN_B"}
        assert refreshed_run.weather_snapshot_json is not None

        traces = list(
            (
                await session.execute(
                    select(ToolExecutionTrace)
                    .where(ToolExecutionTrace.run_id == run_id)
                    .order_by(ToolExecutionTrace.step_index.asc())
                )
            ).scalars()
        )
        assert [t.step_index for t in traces] == list(range(1, len(traces) + 1))
        assert traces[0].step_type == "PLAN"
        assert traces[-1].step_type == "HITL_PAUSE"
        assert any(
            t.step_type == "ADAPTIVE_BRANCH" and t.tool_name == "solve_cold_hub_emergency_staging"
            for t in traces
        )

        # Rescue fleets, loads, route geometries, and shipment assignments remain unmutated before HITL.
        after_fleets = {
            f.code: (f.status, f.used_load_kg, f.active_route_geojson)
            for f in (
                await session.execute(select(Fleet).where(Fleet.workspace_id == workspace_id))
            ).scalars()
        }
        after_shipments = {
            s.tracking_code: (s.fleet_id, s.status)
            for s in (
                await session.execute(select(Shipment).where(Shipment.workspace_id == workspace_id))
            ).scalars()
        }
        for code, (before_status, before_load, before_route) in before_fleets.items():
            after_status, after_load, after_route = after_fleets[code]
            assert after_load == before_load
            assert after_route == before_route
            if code == "TRK-03":
                # resolve_incident_context marks the disrupted fleet DISRUPTED during intake.
                assert after_status == "DISRUPTED"
            else:
                assert after_status == before_status

        for tracking_code, (before_fleet_id, before_shp_status) in before_shipments.items():
            after_fleet_id, after_shp_status = after_shipments[tracking_code]
            assert after_fleet_id == before_fleet_id
            if tracking_code in {"SHP-BKS-301", "SHP-BKS-302"}:
                assert after_shp_status == "AT_RISK"
            else:
                assert after_shp_status == before_shp_status

        audit_check = await verify_audit_chain(session, workspace_id)
        assert audit_check.valid is True

    # Prompt contains initial context & prohibits manual math.
    assert "TRK-03" in provider.seen_messages[0][0]["content"] or "Banjir Bekasi" in provider.seen_messages[0][0]["content"]
    assert "request_hitl_dispatch_gate" in provider.seen_system[0]
    assert streamed[-1]["event"] == "status"
    assert streamed[-1]["status"] == "PAUSED_AWAITING_HITL"
    trace_events = [ev for ev in streamed if ev.get("event") == "trace"]
    assert len(trace_events) == len(traces)


@pytest.mark.asyncio
async def test_orchestrator_max_iterations_fails_closed(db_engine: AsyncEngine) -> None:
    session_factory = _make_session_factory(db_engine)
    workspace_id = "ws-maxiter"

    async with session_factory() as session:
        await ensure_workspace_seeded(session, workspace_id)
        trk04 = await get_fleet_by_code(session, workspace_id, "TRK-04")
        assert trk04 is not None
        incident = Incident(
            workspace_id=workspace_id,
            scenario_key="breakdown_thermal",
            raw_report_text="TRK-04 mogok",
            disrupted_fleet_id=trk04.id,
            incident_type="BREAKDOWN_THERMAL",
            lat=-6.3700,
            lng=106.8900,
        )
        session.add(incident)
        await session.flush()
        run = AgentRun(workspace_id=workspace_id, incident_id=incident.id, status="RUNNING")
        session.add(run)
        await session.flush()
        run_id = run.id
        await session.commit()

    looping_response = LLMResponse(
        provider_label="groq:llama-3.3-70b-versatile",
        text="Still thinking",
        tool_calls=[
            ToolCallRequest(
                id="loop_1",
                name="resolve_incident_context",
                arguments={"incident_type": "BREAKDOWN_THERMAL", "fleet_code": "TRK-04"},
            )
        ],
    )
    provider = _ScriptedProvider("groq:llama-3.3-70b-versatile", [looping_response, looping_response])

    async with _mock_http_client() as http_client:
        await run_agent_for_incident(
            run_id=run_id,
            workspace_id=workspace_id,
            session_factory=session_factory,
            llm_client=MultiProviderLLMClient([provider]),
            http_client=http_client,
            max_iterations=2,
        )

    async with session_factory() as session:
        run_row = await session.get(AgentRun, run_id)
        assert run_row is not None
        assert run_row.status == "FAILED"
        assert run_row.error_message is not None
        assert run_row.rescue_options_json is None


@pytest.mark.asyncio
async def test_orchestrator_llm_stops_without_hitl_gate_fails_closed(db_engine: AsyncEngine) -> None:
    session_factory = _make_session_factory(db_engine)
    workspace_id = "ws-no-hitl"

    async with session_factory() as session:
        await ensure_workspace_seeded(session, workspace_id)
        trk04 = await get_fleet_by_code(session, workspace_id, "TRK-04")
        assert trk04 is not None
        incident = Incident(
            workspace_id=workspace_id,
            scenario_key="breakdown_thermal",
            raw_report_text="TRK-04 mogok",
            disrupted_fleet_id=trk04.id,
            incident_type="BREAKDOWN_THERMAL",
            lat=-6.3700,
            lng=106.8900,
        )
        session.add(incident)
        await session.flush()
        run = AgentRun(workspace_id=workspace_id, incident_id=incident.id, status="RUNNING")
        session.add(run)
        await session.flush()
        run_id = run.id
        await session.commit()

    provider = _ScriptedProvider(
        "groq:llama-3.3-70b-versatile",
        [
            LLMResponse(
                provider_label="groq:llama-3.3-70b-versatile",
                text="Done without calling HITL gate.",
                tool_calls=[],
            )
        ],
    )

    async with _mock_http_client() as http_client:
        await run_agent_for_incident(
            run_id=run_id,
            workspace_id=workspace_id,
            session_factory=session_factory,
            llm_client=MultiProviderLLMClient([provider]),
            http_client=http_client,
        )

    async with session_factory() as session:
        run_row = await session.get(AgentRun, run_id)
        assert run_row is not None
        assert run_row.status == "FAILED"
        assert run_row.error_message is not None


# ---------------------------------------------------------------------------
# 3. Rate limiter, ConcurrencyGuard, and RunStreamBroker tests
# ---------------------------------------------------------------------------


def test_sliding_window_rate_limiter_per_ip_and_window_expiry() -> None:
    now = [100.0]
    limiter = SlidingWindowRateLimiter(max_requests=4, window_seconds=60, clock=lambda: now[0])

    assert [limiter.allow("10.0.0.1") for _ in range(4)] == [True, True, True, True]
    assert limiter.allow("10.0.0.1") is False
    assert limiter.retry_after_seconds("10.0.0.1") == 60

    # Independent IP has its own bucket.
    assert limiter.allow("10.0.0.2") is True

    # Halfway through window still blocked.
    now[0] = 130.0
    assert limiter.allow("10.0.0.1") is False
    assert limiter.retry_after_seconds("10.0.0.1") == 30

    # After full 60s window, slots expire cleanly.
    now[0] = 160.1
    assert limiter.retry_after_seconds("10.0.0.1") == 0
    assert limiter.allow("10.0.0.1") is True


@pytest.mark.asyncio
async def test_concurrency_guard_rejects_fourth_and_releases_on_exit() -> None:
    guard = ConcurrencyGuard(max_concurrent=3)

    assert guard.try_acquire() is True
    assert guard.try_acquire() is True
    assert guard.try_acquire() is True
    # 4th rejected immediately without hanging.
    assert guard.try_acquire() is False
    assert guard.active_count == 3

    async with guard as acquired:
        assert acquired is False

    guard.release()
    assert guard.active_count == 2

    async with guard as acquired:
        assert acquired is True
        assert guard.active_count == 3
    assert guard.active_count == 2

    guard.release()
    guard.release()
    assert guard.active_count == 0
    with pytest.raises(RuntimeError):
        guard.release()


@pytest.mark.asyncio
async def test_run_stream_broker_fanout_and_clean_close() -> None:
    broker = RunStreamBroker()
    run_id = uuid.uuid4()
    got_a: list[dict[str, Any]] = []
    got_b: list[dict[str, Any]] = []

    async def reader(target: list[dict[str, Any]]) -> None:
        async for event in broker.subscribe(run_id):
            target.append(event)

    t_a = asyncio.create_task(reader(got_a))
    t_b = asyncio.create_task(reader(got_b))
    await asyncio.sleep(0)

    await broker.publish(run_id, {"event": "trace", "step_index": 1})
    await broker.publish(str(run_id), {"event": "trace", "step_index": 2})
    await broker.close(run_id)

    await asyncio.wait_for(asyncio.gather(t_a, t_b), timeout=2.0)
    assert got_a == got_b == [
        {"event": "trace", "step_index": 1},
        {"event": "trace", "step_index": 2},
    ]


def test_build_initial_user_prompt_includes_incident_fields() -> None:
    incident = Incident(
        id=uuid.uuid4(),
        workspace_id="ws-prompt",
        scenario_key="priority_surge",
        raw_report_text="Pesanan vaksin RS Depok mendesak 20 kg",
        incident_type="PRIORITY_SURGE",
        lat=-6.4025,
        lng=106.7942,
    )
    prompt = build_initial_user_prompt(incident)
    assert "PRIORITY_SURGE" in prompt
    assert "Pesanan vaksin RS Depok mendesak 20 kg" in prompt
    assert "-6.4025" in prompt
    assert "106.7942" in prompt


def test_compact_for_llm_strips_geojson_coordinates_preserving_metrics() -> None:
    payload = {
        "option_id": "PLAN_A",
        "net_rupiah_saved_idr": "13790000.00",
        "handoff_points": [{"code": "CH-CBR", "point_type": "COLD_HUB"}],
        "cold_hubs": [{"code": "CH-CBR", "point_type": "COLD_HUB"}],
        "excluded_fleets": [
            {
                "code": "TRK-01",
                "plate_number": "B-9101-KLA",
                "driver_name": "Budi",
                "temp_zone": "CHILLED",
                "free_capacity_kg": "260.00",
                "distance_km": "22.100",
                "reason": "out_of_radius",
            }
        ],
        "routes": [
            {
                "fleet_code": "TRK-02",
                "distance_km": "12.345",
                "stop_etas": [{"tracking_code": "SHP-1", "eta_min": "20.00"}],
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[106.89, -6.36], [106.90, -6.37], [106.91, -6.38]],
                },
            }
        ],
    }
    compacted = _compact_for_llm(payload)
    assert compacted["option_id"] == "PLAN_A"
    assert compacted["net_rupiah_saved_idr"] == "13790000.00"
    assert "cold_hubs" not in compacted
    assert compacted["handoff_points"] == [{"code": "CH-CBR", "point_type": "COLD_HUB"}]
    assert compacted["excluded_fleets"] == [
        {
            "code": "TRK-01",
            "temp_zone": "CHILLED",
            "free_capacity_kg": "260.00",
            "distance_km": "22.100",
            "reason": "out_of_radius",
        }
    ]
    assert "stop_etas" not in compacted["routes"][0]
    assert compacted["routes"][0]["distance_km"] == "12.345"
    assert compacted["routes"][0]["geometry"] == {
        "type": "LineString",
        "point_count": 3,
        "omitted_for_llm_context": True,
    }
    # Original payload remains intact for DB trace and MapLibre UI rendering.
    assert len(payload["routes"][0]["geometry"]["coordinates"]) == 3
    assert "cold_hubs" in payload
    assert "stop_etas" in payload["routes"][0]


@pytest.mark.asyncio
async def test_orchestrator_recovers_after_tool_error_without_missing_greenlet(
    db_engine: AsyncEngine,
) -> None:
    session_factory = _make_session_factory(db_engine)
    workspace_id = "ws-tool-recovery"

    async with session_factory() as session:
        await ensure_workspace_seeded(session, workspace_id)
        trk03 = await get_fleet_by_code(session, workspace_id, "TRK-03")
        assert trk03 is not None
        incident = Incident(
            workspace_id=workspace_id,
            scenario_key="weather_flood",
            raw_report_text="Banjir Bekasi Barat",
            disrupted_fleet_id=trk03.id,
            incident_type="WEATHER_FLOOD",
            hazard_polygon_geojson=BEKASI_FLOOD_POLYGON,
            hazard_speed_override=Decimal("0.45"),
            lat=-6.2450,
            lng=106.9850,
        )
        session.add(incident)
        await session.flush()
        run = AgentRun(workspace_id=workspace_id, incident_id=incident.id, status="RUNNING")
        session.add(run)
        await session.flush()
        run_id = run.id
        await session.commit()

    provider = _ScriptedProvider(
        "groq:llama-3.3-70b-versatile",
        [
            # Turn 1: bad tool call triggers rollback + refresh; must NOT break Turn 2.
            LLMResponse(
                provider_label="groq:llama-3.3-70b-versatile",
                text="Trying invalid tool.",
                tool_calls=[
                    ToolCallRequest(
                        id="bad_1",
                        name="request_hitl_dispatch_gate",
                        arguments={
                            "recommended_option_id": "PLAN_A",
                            "reasoning_summary": "Premature",
                            "driver_instructions_by_plan": {},
                            "client_notice_draft": "Draft",
                        },
                    )
                ],
            ),
            # Turn 2: solve Cold-Hub staging validly, then open HITL gate.
            LLMResponse(
                provider_label="groq:llama-3.3-70b-versatile",
                text="Recovering with Cold-Hub staging.",
                tool_calls=[
                    ToolCallRequest(
                        id="ok_1",
                        name="solve_cold_hub_emergency_staging",
                        arguments={
                            "disrupted_fleet_code": "TRK-03",
                            "cold_hub_code": "CH-BKS",
                            "effective_speed_multiplier": 0.45,
                        },
                    ),
                    ToolCallRequest(
                        id="ok_2",
                        name="request_hitl_dispatch_gate",
                        arguments={
                            "recommended_option_id": "PLAN_A",
                            "reasoning_summary": "Pulih dan mengajukan CH-BKS.",
                            "driver_instructions_by_plan": {"PLAN_A": "Ke CH-BKS.", "PLAN_B": "Parsial."},
                            "client_notice_draft": "Dialihkan ke CH-BKS.",
                        },
                    ),
                ],
            ),
        ],
    )

    async with _mock_http_client() as http_client:
        await run_agent_for_incident(
            run_id=run_id,
            workspace_id=workspace_id,
            session_factory=session_factory,
            llm_client=MultiProviderLLMClient([provider]),
            http_client=http_client,
        )

    async with session_factory() as session:
        refreshed_run = await session.get(AgentRun, run_id)
        assert refreshed_run is not None
        assert refreshed_run.status == "PAUSED_AWAITING_HITL"
        traces = list(
            (
                await session.execute(
                    select(ToolExecutionTrace)
                    .where(ToolExecutionTrace.run_id == run_id)
                    .order_by(ToolExecutionTrace.step_index.asc())
                )
            ).scalars()
        )
        assert any(t.step_type == "ERROR" for t in traces)
        assert traces[-1].step_type == "HITL_PAUSE"
        assert [t.step_index for t in traces] == list(range(1, len(traces) + 1))


@pytest.mark.asyncio
async def test_concurrency_guard_interleaved_tasks_isolate_acquired_flags() -> None:
    guard = ConcurrencyGuard(max_concurrent=1)
    a_entered = asyncio.Event()
    b_entered = asyncio.Event()
    release_a = asyncio.Event()
    release_b = asyncio.Event()
    results: dict[str, bool] = {}

    async def task_a() -> None:
        async with guard as acquired:
            results["a"] = acquired
            a_entered.set()
            await release_a.wait()

    async def task_b() -> None:
        await a_entered.wait()
        async with guard as acquired:
            results["b"] = acquired
            b_entered.set()
            await release_b.wait()

    t_a = asyncio.create_task(task_a())
    t_b = asyncio.create_task(task_b())

    await b_entered.wait()
    assert results == {"a": True, "b": False}
    assert guard.active_count == 1

    # Task A exits BEFORE Task B: Task A must release its slot while Task B releases nothing.
    release_a.set()
    await t_a
    assert guard.active_count == 0

    release_b.set()
    await t_b
    assert guard.active_count == 0


@pytest.mark.asyncio
async def test_orchestrator_works_with_expire_on_commit_true(db_engine: AsyncEngine) -> None:
    expiring_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=True,
    )
    workspace_id = "ws-expire-true"

    async with expiring_factory() as session:
        await ensure_workspace_seeded(session, workspace_id)
        trk03 = await get_fleet_by_code(session, workspace_id, "TRK-03")
        assert trk03 is not None
        incident = Incident(
            workspace_id=workspace_id,
            scenario_key="weather_flood",
            raw_report_text="Banjir Bekasi Barat",
            disrupted_fleet_id=trk03.id,
            incident_type="WEATHER_FLOOD",
            hazard_polygon_geojson=BEKASI_FLOOD_POLYGON,
            hazard_speed_override=Decimal("0.45"),
            lat=-6.2450,
            lng=106.9850,
        )
        session.add(incident)
        await session.flush()
        run = AgentRun(workspace_id=workspace_id, incident_id=incident.id, status="RUNNING")
        session.add(run)
        await session.flush()
        run_id = run.id
        await session.commit()

    provider = _ScriptedProvider(
        "groq:llama-3.3-70b-versatile",
        [
            LLMResponse(
                provider_label="groq:llama-3.3-70b-versatile",
                text="Resolve incident.",
                tool_calls=[
                    ToolCallRequest(
                        id="e1",
                        name="resolve_incident_context",
                        arguments={"incident_type": "WEATHER_FLOOD", "fleet_code": "TRK-03"},
                    )
                ],
            ),
            LLMResponse(
                provider_label="groq:llama-3.3-70b-versatile",
                text="Stage at Cold-Hub and open HITL gate.",
                tool_calls=[
                    ToolCallRequest(
                        id="e2",
                        name="solve_cold_hub_emergency_staging",
                        arguments={
                            "disrupted_fleet_code": "TRK-03",
                            "cold_hub_code": "CH-BKS",
                            "effective_speed_multiplier": 0.45,
                        },
                    ),
                    ToolCallRequest(
                        id="e3",
                        name="request_hitl_dispatch_gate",
                        arguments={
                            "recommended_option_id": "PLAN_A",
                            "reasoning_summary": "Menggunakan CH-BKS.",
                            "driver_instructions_by_plan": {
                                "PLAN_A": "Ke CH-BKS.",
                                "PLAN_B": "Parsial ke CH-BKS.",
                            },
                            "client_notice_draft": "Dialihkan ke CH-BKS.",
                        },
                    ),
                ],
            ),
        ],
    )

    broker = RunStreamBroker()
    streamed: list[dict[str, Any]] = []

    async def reader() -> None:
        async for ev in broker.subscribe(run_id):
            streamed.append(ev)

    consumer = asyncio.create_task(reader())
    await asyncio.sleep(0)

    async with _mock_http_client() as http_client:
        await run_agent_for_incident(
            run_id=run_id,
            workspace_id=workspace_id,
            session_factory=expiring_factory,
            llm_client=MultiProviderLLMClient([provider]),
            broker=broker,
            http_client=http_client,
        )
    await asyncio.wait_for(consumer, timeout=3.0)

    async with expiring_factory() as session:
        refreshed = await session.get(AgentRun, run_id)
        assert refreshed is not None
        assert refreshed.status == "PAUSED_AWAITING_HITL"

    assert streamed[-1]["event"] == "status"
    assert streamed[-1]["status"] == "PAUSED_AWAITING_HITL"
    assert streamed[-1]["data"]["recommended_option_id"] == "PLAN_A"


@pytest.mark.asyncio
async def test_llm_providers_aclose_and_orchestrator_closes_owned_default_client(
    db_engine: AsyncEngine,
) -> None:
    fake_genai_client = MagicMock()
    fake_genai_client.aio.aclose = AsyncMock()
    fake_genai_client.close = MagicMock()
    gemini = GoogleGenAIProvider(
        api_key="AQ.fakeKeyCloseTest000",
        model="gemini-helium",
        label="gemini-1:gemini-helium",
        client=fake_genai_client,
    )

    fake_oai_client = MagicMock()
    fake_oai_client.close = AsyncMock()
    groq = OpenAICompatibleProvider(
        api_key="gsk_fakeKeyCloseTest000",
        base_url="https://api.groq.com/openai/v1",
        model="llama-3.3-70b-versatile",
        label="groq:llama-3.3-70b-versatile",
        client=fake_oai_client,
    )

    multi = MultiProviderLLMClient([gemini, groq])
    await multi.aclose()
    fake_genai_client.aio.aclose.assert_awaited_once()
    fake_genai_client.close.assert_called_once()
    fake_oai_client.close.assert_awaited_once()

    # Verify orchestrator closes an owned default LLM client created when llm_client=None.
    session_factory = _make_session_factory(db_engine)
    workspace_id = "ws-owned-llm-close"
    async with session_factory() as session:
        await ensure_workspace_seeded(session, workspace_id)
        trk04 = await get_fleet_by_code(session, workspace_id, "TRK-04")
        assert trk04 is not None
        incident = Incident(
            workspace_id=workspace_id,
            scenario_key="breakdown_thermal",
            raw_report_text="TRK-04 mogok",
            disrupted_fleet_id=trk04.id,
            incident_type="BREAKDOWN_THERMAL",
            lat=-6.3700,
            lng=106.8900,
        )
        session.add(incident)
        await session.flush()
        run = AgentRun(workspace_id=workspace_id, incident_id=incident.id, status="RUNNING")
        session.add(run)
        await session.flush()
        run_id = run.id
        await session.commit()

    owned_mock = MagicMock()
    owned_mock._collect_secrets.return_value = []
    owned_mock.chat_with_tools = AsyncMock(side_effect=AllProvidersExhaustedError([("test", "down")]))
    owned_mock.aclose = AsyncMock()

    with patch("app.agent.orchestrator.build_default_llm_client", return_value=owned_mock):
        async with _mock_http_client() as http_client:
            await run_agent_for_incident(
                run_id=run_id,
                workspace_id=workspace_id,
                session_factory=session_factory,
                llm_client=None,
                http_client=http_client,
            )

    owned_mock.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_orchestrator_unexpected_error_redacts_secret_and_omits_traceback(
    db_engine: AsyncEngine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    session_factory = _make_session_factory(db_engine)
    workspace_id = "ws-secret-log"
    fake_secret = "gsk_FakeSecret123456789012345"

    async with session_factory() as session:
        await ensure_workspace_seeded(session, workspace_id)
        trk04 = await get_fleet_by_code(session, workspace_id, "TRK-04")
        assert trk04 is not None
        incident = Incident(
            workspace_id=workspace_id,
            scenario_key="breakdown_thermal",
            raw_report_text="TRK-04 mogok",
            disrupted_fleet_id=trk04.id,
            incident_type="BREAKDOWN_THERMAL",
            lat=-6.3650,
            lng=106.8950,
        )
        session.add(incident)
        await session.flush()
        run = AgentRun(workspace_id=workspace_id, incident_id=incident.id, status="RUNNING")
        session.add(run)
        await session.flush()
        run_id = run.id
        await session.commit()

    boom_client = MagicMock()
    boom_client._collect_secrets.return_value = [fake_secret]
    boom_client.chat_with_tools = AsyncMock(
        side_effect=RuntimeError(f"upstream crash token={fake_secret}")
    )

    with caplog.at_level(logging.ERROR, logger="app.agent.orchestrator"):
        async with _mock_http_client() as http_client:
            await run_agent_for_incident(
                run_id=run_id,
                workspace_id=workspace_id,
                session_factory=session_factory,
                llm_client=boom_client,
                http_client=http_client,
            )

    error_records = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert error_records, "Expected sanitized error log record"
    for record in error_records:
        assert fake_secret not in record.getMessage()
        assert record.exc_info is None
    assert any("[REDACTED]" in r.getMessage() for r in error_records)

    async with session_factory() as session:
        refreshed = await session.get(AgentRun, run_id)
        assert refreshed is not None
        assert refreshed.status == "FAILED"


@pytest.mark.asyncio
async def test_fail_run_commits_atomically_and_rolls_back_pre_hitl_mutations(
    db_engine: AsyncEngine,
) -> None:
    raw_factory = _make_session_factory(db_engine)
    workspace_id = "ws-atomic-fail-rollback"
    commit_counts: list[int] = [0]

    class _CountingSessionFactory:
        def __call__(self):
            ctx_mgr = raw_factory()

            class _WrappedContext:
                async def __aenter__(self_inner):
                    real_session = await ctx_mgr.__aenter__()
                    orig_commit = real_session.commit

                    async def _counting_commit():
                        commit_counts[0] += 1
                        return await orig_commit()

                    real_session.commit = _counting_commit  # type: ignore[method-assign]
                    return real_session

                async def __aexit__(self_inner, exc_type, exc, tb):
                    return await ctx_mgr.__aexit__(exc_type, exc, tb)

            return _WrappedContext()

    counting_factory = _CountingSessionFactory()

    # Case 1: ACTIVE truck relocated with synthesized cargo -> Turn 2 failure restores everything atomically.
    async with raw_factory() as session:
        await ensure_workspace_seeded(session, workspace_id)
        trk01 = await get_fleet_by_code(session, workspace_id, "TRK-01")
        assert trk01 is not None
        orig_lat, orig_lng, orig_load = trk01.lat, trk01.lng, trk01.used_load_kg
        incident = Incident(
            workspace_id=workspace_id,
            scenario_key="custom",
            raw_report_text="TRK-01 mogok di BSD bawa susu segar 120 kg",
            incident_type="CUSTOM_DISRUPTION",
            lat=-6.2750,
            lng=106.7450,
        )
        session.add(incident)
        await session.flush()
        run = AgentRun(workspace_id=workspace_id, incident_id=incident.id, status="RUNNING")
        session.add(run)
        await session.flush()
        run_id = run.id
        await session.commit()

    turn_counter = {"n": 0}
    commits_before_fail: list[int] = []

    class _Turn1ThenOutageProvider:
        label = "groq:llama-3.3-70b-versatile"

        async def chat_with_tools(self, *, messages, tools, system_instruction):
            turn_counter["n"] += 1
            if turn_counter["n"] == 1:
                return LLMResponse(
                    provider_label=self.label,
                    text="Resolving custom incident.",
                    tool_calls=[
                        ToolCallRequest(
                            id="t1_custom",
                            name="resolve_incident_context",
                            arguments={
                                "incident_type": "CUSTOM_DISRUPTION",
                                "fleet_code": "TRK-01",
                                "raw_location_hint": "BSD",
                                "custom_cargo_spec": {
                                    "cargo_name": "Susu Segar Darurat",
                                    "weight_kg": 120,
                                    "temp_zone": "CHILLED",
                                },
                            },
                        )
                    ],
                )
            commits_before_fail.append(commit_counts[0])
            raise AllProvidersExhaustedError([(self.label, "rate_limit")])

    broker = RunStreamBroker()
    queue = broker.register(run_id)
    streamed: list[dict[str, Any]] = []

    async def _consume() -> None:
        while True:
            item = await queue.get()
            if item is None:
                break
            streamed.append(item)

    consumer = asyncio.create_task(_consume())
    await asyncio.sleep(0)

    async with _mock_http_client() as http_client:
        await run_agent_for_incident(
            run_id=run_id,
            workspace_id=workspace_id,
            session_factory=counting_factory,  # type: ignore[arg-type]
            llm_client=MultiProviderLLMClient([_Turn1ThenOutageProvider()]),  # type: ignore[list-item]
            broker=broker,
            http_client=http_client,
        )
    await asyncio.wait_for(consumer, timeout=3.0)

    assert len(commits_before_fail) == 1
    assert commit_counts[0] - commits_before_fail[0] == 1

    async with raw_factory() as session:
        refreshed = await session.get(AgentRun, run_id)
        assert refreshed is not None
        assert refreshed.status == "FAILED"

        traces = list(
            (
                await session.execute(
                    select(ToolExecutionTrace)
                    .where(ToolExecutionTrace.run_id == run_id)
                    .order_by(ToolExecutionTrace.step_index.asc())
                )
            ).scalars()
        )
        assert traces[-1].step_type == "ERROR"

        from app.models import AuditLog

        failed_audit = (
            await session.execute(
                select(AuditLog).where(
                    AuditLog.workspace_id == workspace_id,
                    AuditLog.run_id == run_id,
                    AuditLog.action == "AGENT_RUN_FAILED",
                )
            )
        ).scalar_one_or_none()
        assert failed_audit is not None

        audit_check = await verify_audit_chain(session, workspace_id)
        assert audit_check.valid is True

        trk01_after = await get_fleet_by_code(session, workspace_id, "TRK-01")
        assert trk01_after is not None
        assert trk01_after.status == "ACTIVE"
        assert trk01_after.used_load_kg == orig_load
        assert trk01_after.lat == pytest.approx(orig_lat)
        assert trk01_after.lng == pytest.approx(orig_lng)

        shps = list(
            (
                await session.execute(
                    select(Shipment).where(
                        Shipment.workspace_id == workspace_id,
                        Shipment.fleet_id == trk01_after.id,
                    )
                )
            ).scalars()
        )
        assert {s.tracking_code for s in shps} == {"SHP-BNT-101", "SHP-BNT-102"}
        assert all(s.status == "IN_TRANSIT" for s in shps)

    assert streamed[-2]["event"] == "trace"
    assert streamed[-2]["step_type"] == "ERROR"
    assert streamed[-1]["event"] == "status"
    assert streamed[-1]["status"] == "FAILED"

    # Case 2: Fleet ALREADY DISRUPTED before run start keeps DISRUPTED status on failure.
    ws_pre = "ws-pre-disrupted-fail"
    async with raw_factory() as session:
        await ensure_workspace_seeded(session, ws_pre)
        trk04 = await get_fleet_by_code(session, ws_pre, "TRK-04")
        assert trk04 is not None
        trk04.status = "DISRUPTED"
        inc2 = Incident(
            workspace_id=ws_pre,
            scenario_key="breakdown_thermal",
            raw_report_text="TRK-04 laporan ulang",
            disrupted_fleet_id=trk04.id,
            incident_type="BREAKDOWN_THERMAL",
            lat=trk04.lat,
            lng=trk04.lng,
        )
        session.add(inc2)
        await session.flush()
        run2 = AgentRun(workspace_id=ws_pre, incident_id=inc2.id, status="RUNNING")
        session.add(run2)
        await session.flush()
        run2_id = run2.id
        await session.commit()

    turn_counter2 = {"n": 0}

    class _Turn1PreDisruptedThenFail:
        label = "groq:llama-3.3-70b-versatile"

        async def chat_with_tools(self, *, messages, tools, system_instruction):
            turn_counter2["n"] += 1
            if turn_counter2["n"] == 1:
                return LLMResponse(
                    provider_label=self.label,
                    text="Resolving.",
                    tool_calls=[
                        ToolCallRequest(
                            id="t1_pre",
                            name="resolve_incident_context",
                            arguments={"incident_type": "BREAKDOWN_THERMAL", "fleet_code": "TRK-04"},
                        )
                    ],
                )
            raise AllProvidersExhaustedError([(self.label, "rate_limit")])

    async with _mock_http_client() as http_client:
        await run_agent_for_incident(
            run_id=run2_id,
            workspace_id=ws_pre,
            session_factory=raw_factory,
            llm_client=MultiProviderLLMClient([_Turn1PreDisruptedThenFail()]),  # type: ignore[list-item]
            http_client=http_client,
        )

    async with raw_factory() as session:
        trk04_after = await get_fleet_by_code(session, ws_pre, "TRK-04")
        assert trk04_after is not None
        assert trk04_after.status == "DISRUPTED"


@pytest.mark.asyncio
async def test_fail_run_skips_when_run_already_paused_or_approved(db_engine: AsyncEngine) -> None:
    from app.agent.orchestrator import _fail_run
    from app.tools.registry import ToolContext

    raw_factory = async_sessionmaker(bind=db_engine, class_=AsyncSession, expire_on_commit=False)
    ws_id = "ws-fail-guard"

    async with raw_factory() as session:
        await ensure_workspace_seeded(session, ws_id)
        trk04 = await get_fleet_by_code(session, ws_id, "TRK-04")
        assert trk04 is not None
        inc = Incident(
            workspace_id=ws_id,
            scenario_key="breakdown_thermal",
            raw_report_text="TRK-04 mogok",
            disrupted_fleet_id=trk04.id,
            incident_type="BREAKDOWN_THERMAL",
            lat=trk04.lat,
            lng=trk04.lng,
        )
        session.add(inc)
        await session.flush()
        run = AgentRun(
            workspace_id=ws_id,
            incident_id=inc.id,
            status="APPROVED_DISPATCHED",
            selected_option_id="PLAN_A",
        )
        session.add(run)
        trk04.status = "DISRUPTED"
        await session.commit()
        run_id = run.id
        trk04_id = trk04.id

        ctx = ToolContext(
            session=session,
            workspace_id=ws_id,
            run_id=run_id,
            incident=inc,
            http_client=None,
        )
        ctx.rollback_journal.fleets[trk04_id] = (
            "IN_TRANSIT",
            trk04.used_load_kg,
            trk04.lat,
            trk04.lng,
        )

        await _fail_run(
            session,
            None,
            workspace_id=ws_id,
            run_id=run_id,
            step_index=9,
            user_error_message="Should not overwrite",
            trace_summary="Should not persist",
            trace_output={"reason": "late_error"},
            audit_payload={"reason": "late_error"},
            ctx=ctx,
        )

    async with raw_factory() as session:
        run_after = await session.get(AgentRun, run_id)
        trk04_after = await session.get(Fleet, trk04_id)
        assert run_after is not None
        assert run_after.status == "APPROVED_DISPATCHED"
        assert run_after.error_message is None
        assert trk04_after is not None
        assert trk04_after.status == "DISRUPTED"
