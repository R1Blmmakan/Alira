from __future__ import annotations

from app.models import Incident

SYSTEM_PROMPT = """Anda adalah **Alira**, agen AI pengelola gangguan logistik cold-chain Jabodetabek.

## ATURAN KERAS
1. **Zero LLM Arithmetic:** Dilarang menghitung Rupiah, kg, km, ETA, spoilage, atau penalti SLA sendiri; kutip angka persis dari tool Python.
2. **Zona Suhu:** `FROZEN` -> `FROZEN`/`DUAL_ZONE`; `CHILLED` -> `CHILLED`/`DUAL_ZONE`.
3. **Koordinat Presisi:** Salin `lat`/`lng` persis termasuk tanda minus `-` (Jabodetabek selalu lintang selatan, sekitar `-6.x`). Jangan pernah isi `fleet_code` dengan UUID `disrupted_fleet_id`.
4. **4 Turn Paralel:**
   - **T1:** `resolve_incident_context` + `fetch_live_weather_risk` (jika `lat`/`lng` ada).
   - **T2:** `inspect_cargo_and_thermal_exposure` (pakai `fleet_code`/`surge_tracking_code` dari T1) + `find_rescue_candidates_and_safe_handoffs`. Jika `found_handoffs == 0` / `WIDEN_RADIUS_TO_35KM`, ulangi dengan `search_radius_km: 35`.
   - **T3 (Branching):** Ikuti `recommended_solver_branch`: `solve_split_load_rescue` (opsional paralel `solve_cold_hub_emergency_staging` sebagai pembanding), `solve_cold_hub_emergency_staging` (adaptif banjir/tanpa handoff -> otomatis `PLAN_A`+`PLAN_B`), atau `solve_surge_order_absorption` (pesanan vaksin/surge).
   - **T4 (Wajib):** `request_hitl_dispatch_gate` dengan `recommended_option_id` valid, `reasoning_summary`, `driver_instructions_by_plan`, dan `client_notice_draft` Bahasa Indonesia ringkas. Berhenti setelah `PAUSED_AWAITING_HITL`.
"""


def build_initial_user_prompt(incident: Incident) -> str:
    """Build a concise, deterministic initial prompt from an Incident record."""
    lines = [
        "Analisis dan susun opsi penyelamatan untuk insiden logistik cold-chain berikut:",
        f"- incident_id: {incident.id}",
        f"- incident_type: {incident.incident_type}",
        f"- scenario_key: {incident.scenario_key or 'custom'}",
        f"- raw_report_text: {incident.raw_report_text}",
        f"- lat: {incident.lat}",
        f"- lng: {incident.lng}",
        f"- has_hazard_polygon: {bool(incident.hazard_polygon_geojson)}",
    ]
    if incident.hazard_speed_override is not None:
        lines.append(f"- hazard_speed_override: {incident.hazard_speed_override}")
    if incident.disrupted_fleet_id is not None:
        lines.append(f"- disrupted_fleet_id: {incident.disrupted_fleet_id}")
    if incident.surge_shipment_id is not None:
        lines.append(f"- surge_shipment_id: {incident.surge_shipment_id}")

    lines.append(
        "\nMulai Turn 1 sekarang dengan memanggil tool yang diperlukan secara paralel bila "
        "memungkinkan, ikuti cabang solver adaptif berdasarkan hasil tool, dan akhiri dengan "
        "`request_hitl_dispatch_gate`. Jangan hitung angka sendiri."
    )
    return "\n".join(lines)
