from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import append_audit_log
from app.models import (
    AgentRun,
    AuditLog,
    Fleet,
    HandoffPoint,
    Incident,
    Shipment,
    ToolExecutionTrace,
    Workspace,
)

ALL_ZONES = ["FROZEN", "CHILLED", "AMBIENT"]

_FLEET_SEEDS: tuple[dict[str, Any], ...] = (
    {
        "code": "TRK-01",
        "plate_number": "B-9101-KLA",
        "driver_name": "Budi Santoso",
        "temp_zone": "CHILLED",
        "frozen_temp_c": None,
        "chilled_temp_c": Decimal("2.10"),
        "capacity_kg": Decimal("500.00"),
        "used_load_kg": Decimal("240.00"),
        "lat": -6.2750,
        "lng": 106.7450,
        "status": "ACTIVE",
    },
    {
        "code": "TRK-02",
        "plate_number": "B-9202-KLA",
        "driver_name": "Agus Salim",
        "temp_zone": "FROZEN",
        "frozen_temp_c": Decimal("-16.50"),
        "chilled_temp_c": None,
        "capacity_kg": Decimal("600.00"),
        "used_load_kg": Decimal("250.00"),
        "lat": -6.3820,
        "lng": 106.8750,
        "status": "ACTIVE",
    },
    {
        "code": "TRK-03",
        "plate_number": "B-9303-KLA",
        "driver_name": "Dedi Kurniawan",
        "temp_zone": "CHILLED",
        "frozen_temp_c": None,
        "chilled_temp_c": Decimal("2.80"),
        "capacity_kg": Decimal("450.00"),
        "used_load_kg": Decimal("180.00"),
        "lat": -6.2650,
        "lng": 107.1250,
        "status": "ACTIVE",
    },
    {
        "code": "TRK-04",
        "plate_number": "B-9404-KLA",
        "driver_name": "Hendra Wijaya",
        "temp_zone": "DUAL_ZONE",
        "frozen_temp_c": Decimal("-13.50"),
        "chilled_temp_c": Decimal("2.40"),
        "capacity_kg": Decimal("600.00"),
        "used_load_kg": Decimal("280.00"),
        "lat": -6.3650,
        "lng": 106.8950,
        "status": "ACTIVE",
    },
    {
        "code": "TRK-05",
        "plate_number": "B-9505-KLA",
        "driver_name": "Riko Pratama",
        "temp_zone": "DUAL_ZONE",
        "frozen_temp_c": Decimal("-15.80"),
        "chilled_temp_c": Decimal("2.20"),
        "capacity_kg": Decimal("550.00"),
        "used_load_kg": Decimal("260.00"),
        "lat": -6.3730,
        "lng": 106.9120,
        "status": "ACTIVE",
    },
    {
        "code": "TRK-06",
        "plate_number": "B-9606-KLA",
        "driver_name": "Slamet Riyadi",
        "temp_zone": "CHILLED",
        "frozen_temp_c": None,
        "chilled_temp_c": Decimal("2.50"),
        "capacity_kg": Decimal("400.00"),
        "used_load_kg": Decimal("360.00"),
        "lat": -6.2350,
        "lng": 107.0100,
        "status": "ACTIVE",
    },
)

_HANDOFF_SEEDS: tuple[dict[str, Any], ...] = (
    {
        "code": "CH-CBR",
        "name": "Cibubur Cold-Hub",
        "point_type": "COLD_HUB",
        "lat": -6.3755,
        "lng": 106.9060,
        "supported_zones": ALL_ZONES,
        "cold_storage_capacity_kg": Decimal("2000.00"),
        "handoff_duration_min": 15,
    },
    {
        "code": "CH-BKS",
        "name": "Bekasi Cold-Hub",
        "point_type": "COLD_HUB",
        "lat": -6.2415,
        "lng": 106.9924,
        "supported_zones": ALL_ZONES,
        "cold_storage_capacity_kg": Decimal("2500.00"),
        "handoff_duration_min": 15,
    },
    {
        "code": "CH-DPK",
        "name": "Depok Medical Cold-Hub",
        "point_type": "COLD_HUB",
        "lat": -6.3920,
        "lng": 106.8240,
        "supported_zones": ALL_ZONES,
        "cold_storage_capacity_kg": Decimal("1500.00"),
        "handoff_duration_min": 15,
    },
    {
        "code": "RA-KM21",
        "name": "Rest Area KM 21 Tol Jagorawi",
        "point_type": "REST_AREA",
        "lat": -6.3945,
        "lng": 106.8915,
        "supported_zones": ALL_ZONES,
        "cold_storage_capacity_kg": Decimal("0.00"),
        "handoff_duration_min": 15,
    },
    {
        "code": "RA-KM19",
        "name": "Rest Area KM 19 Tol Jakarta–Cikampek",
        "point_type": "REST_AREA",
        "lat": -6.2690,
        "lng": 107.0420,
        "supported_zones": ALL_ZONES,
        "cold_storage_capacity_kg": Decimal("0.00"),
        "handoff_duration_min": 15,
    },
    {
        "code": "RA-KM14",
        "name": "Rest Area KM 14 Tol Jakarta–Tangerang",
        "point_type": "REST_AREA",
        "lat": -6.2180,
        "lng": 106.6890,
        "supported_zones": ALL_ZONES,
        "cold_storage_capacity_kg": Decimal("0.00"),
        "handoff_duration_min": 15,
    },
    {
        "code": "EX-PLT",
        "name": "Exit Tol Pluit / Cold-Point Jakarta Utara",
        "point_type": "TOLL_EXIT",
        "lat": -6.1270,
        "lng": 106.7910,
        "supported_zones": ALL_ZONES,
        "cold_storage_capacity_kg": Decimal("0.00"),
        "handoff_duration_min": 15,
    },
)

_SHIPMENT_SEEDS: tuple[dict[str, Any], ...] = (
    # TRK-04 (280 kg total; exact exposure = 14,200,000.00 IDR)
    {
        "tracking_code": "SHP-JGR-401",
        "fleet_code": "TRK-04",
        "pickup_handoff_code": None,
        "stop_sequence": 1,
        "cargo_name": "Daging Sapi Beku Premium (220 kg)",
        "temp_zone": "FROZEN",
        "weight_kg": Decimal("220.00"),
        "max_safe_temp_c": Decimal("-10.00"),
        "sla_deadline_minutes_from_now": 55,
        "cargo_value_idr": Decimal("6800000.00"),
        "sla_penalty_idr": Decimal("2600000.00"),
        "dest_name": "Cibubur Junction",
        "dest_lat": -6.3715,
        "dest_lng": 106.9010,
        "status": "IN_TRANSIT",
    },
    {
        "tracking_code": "SHP-JGR-402",
        "fleet_code": "TRK-04",
        "pickup_handoff_code": None,
        "stop_sequence": 2,
        "cargo_name": "Susu Segar & Biologis Dingin (60 kg)",
        "temp_zone": "CHILLED",
        "weight_kg": Decimal("60.00"),
        "max_safe_temp_c": Decimal("5.00"),
        "sla_deadline_minutes_from_now": 50,
        "cargo_value_idr": Decimal("3200000.00"),
        "sla_penalty_idr": Decimal("1600000.00"),
        "dest_name": "Margonda Depok",
        "dest_lat": -6.3720,
        "dest_lng": 106.8320,
        "status": "IN_TRANSIT",
    },
    # TRK-03 (180 kg total; Scenario 2 Bekasi flood)
    {
        "tracking_code": "SHP-BKS-301",
        "fleet_code": "TRK-03",
        "pickup_handoff_code": None,
        "stop_sequence": 1,
        "cargo_name": "Produk Susu Pasteurisasi (110 kg)",
        "temp_zone": "CHILLED",
        "weight_kg": Decimal("110.00"),
        "max_safe_temp_c": Decimal("5.00"),
        "sla_deadline_minutes_from_now": 65,
        "cargo_value_idr": Decimal("4100000.00"),
        "sla_penalty_idr": Decimal("2400000.00"),
        "dest_name": "Cikarang Industri",
        "dest_lat": -6.2980,
        "dest_lng": 107.1450,
        "status": "IN_TRANSIT",
    },
    {
        "tracking_code": "SHP-BKS-302",
        "fleet_code": "TRK-03",
        "pickup_handoff_code": None,
        "stop_sequence": 2,
        "cargo_name": "Yogurt & Keju Dingin (70 kg)",
        "temp_zone": "CHILLED",
        "weight_kg": Decimal("70.00"),
        "max_safe_temp_c": Decimal("5.00"),
        "sla_deadline_minutes_from_now": 70,
        "cargo_value_idr": Decimal("2900000.00"),
        "sla_penalty_idr": Decimal("1800000.00"),
        "dest_name": "Summarecon Bekasi",
        "dest_lat": -6.2260,
        "dest_lng": 107.0010,
        "status": "IN_TRANSIT",
    },
    # Unassigned surge order (Scenario 3 Depok hospital vaccine)
    {
        "tracking_code": "SHP-VAC-099",
        "fleet_code": None,
        "pickup_handoff_code": "CH-DPK",
        "stop_sequence": 1,
        "cargo_name": "Vaksin Cold-Chain RS Depok (45 kg)",
        "temp_zone": "CHILLED",
        "weight_kg": Decimal("45.00"),
        "max_safe_temp_c": Decimal("8.00"),
        "sla_deadline_minutes_from_now": 45,
        "cargo_value_idr": Decimal("5500000.00"),
        "sla_penalty_idr": Decimal("9500000.00"),
        "dest_name": "RS UI Depok",
        "dest_lat": -6.3725,
        "dest_lng": 106.8295,
        "status": "UNASSIGNED",
    },
    # TRK-01 (240 kg total)
    {
        "tracking_code": "SHP-BNT-101",
        "fleet_code": "TRK-01",
        "pickup_handoff_code": None,
        "stop_sequence": 1,
        "cargo_name": "Buah Potong & Salad Segar (140 kg)",
        "temp_zone": "CHILLED",
        "weight_kg": Decimal("140.00"),
        "max_safe_temp_c": Decimal("5.00"),
        "sla_deadline_minutes_from_now": 75,
        "cargo_value_idr": Decimal("2800000.00"),
        "sla_penalty_idr": Decimal("1200000.00"),
        "dest_name": "Bintaro Xchange",
        "dest_lat": -6.2852,
        "dest_lng": 106.7279,
        "status": "IN_TRANSIT",
    },
    {
        "tracking_code": "SHP-BNT-102",
        "fleet_code": "TRK-01",
        "pickup_handoff_code": None,
        "stop_sequence": 2,
        "cargo_name": "Minuman Cold-Pressed (100 kg)",
        "temp_zone": "CHILLED",
        "weight_kg": Decimal("100.00"),
        "max_safe_temp_c": Decimal("5.00"),
        "sla_deadline_minutes_from_now": 90,
        "cargo_value_idr": Decimal("2100000.00"),
        "sla_penalty_idr": Decimal("900000.00"),
        "dest_name": "Pondok Indah",
        "dest_lat": -6.2654,
        "dest_lng": 106.7844,
        "status": "IN_TRANSIT",
    },
    # TRK-02 (250 kg total; generous SLAs for zero-ripple rescues)
    {
        "tracking_code": "SHP-DPK-201",
        "fleet_code": "TRK-02",
        "pickup_handoff_code": None,
        "stop_sequence": 1,
        "cargo_name": "Ikan Fillet Beku Ekspor (150 kg)",
        "temp_zone": "FROZEN",
        "weight_kg": Decimal("150.00"),
        "max_safe_temp_c": Decimal("-10.00"),
        "sla_deadline_minutes_from_now": 95,
        "cargo_value_idr": Decimal("4600000.00"),
        "sla_penalty_idr": Decimal("1500000.00"),
        "dest_name": "Depok Town Square",
        "dest_lat": -6.3724,
        "dest_lng": 106.8325,
        "status": "IN_TRANSIT",
    },
    {
        "tracking_code": "SHP-DPK-202",
        "fleet_code": "TRK-02",
        "pickup_handoff_code": None,
        "stop_sequence": 2,
        "cargo_name": "Kentang & Nugget Beku (100 kg)",
        "temp_zone": "FROZEN",
        "weight_kg": Decimal("100.00"),
        "max_safe_temp_c": Decimal("-10.00"),
        "sla_deadline_minutes_from_now": 115,
        "cargo_value_idr": Decimal("2400000.00"),
        "sla_penalty_idr": Decimal("1000000.00"),
        "dest_name": "Cimanggis Square",
        "dest_lat": -6.3770,
        "dest_lng": 106.8670,
        "status": "IN_TRANSIT",
    },
    # TRK-05 (260 kg total; generous SLAs for zero-ripple rescues & Depok surge)
    {
        "tracking_code": "SHP-CBR-501",
        "fleet_code": "TRK-05",
        "pickup_handoff_code": None,
        "stop_sequence": 1,
        "cargo_name": "Daging Ayam Beku (160 kg)",
        "temp_zone": "FROZEN",
        "weight_kg": Decimal("160.00"),
        "max_safe_temp_c": Decimal("-10.00"),
        "sla_deadline_minutes_from_now": 100,
        "cargo_value_idr": Decimal("3900000.00"),
        "sla_penalty_idr": Decimal("1400000.00"),
        "dest_name": "Trans Studio Cibubur",
        "dest_lat": -6.3773,
        "dest_lng": 106.9022,
        "status": "IN_TRANSIT",
    },
    {
        "tracking_code": "SHP-CBR-502",
        "fleet_code": "TRK-05",
        "pickup_handoff_code": None,
        "stop_sequence": 2,
        "cargo_name": "Keju Segar & Mentega Dingin (100 kg)",
        "temp_zone": "CHILLED",
        "weight_kg": Decimal("100.00"),
        "max_safe_temp_c": Decimal("5.00"),
        "sla_deadline_minutes_from_now": 110,
        "cargo_value_idr": Decimal("2600000.00"),
        "sla_penalty_idr": Decimal("1100000.00"),
        "dest_name": "Cinere Mall",
        "dest_lat": -6.3227,
        "dest_lng": 106.7841,
        "status": "IN_TRANSIT",
    },
    # TRK-06 (360 kg total; only 40 kg free so Scenario 2 cannot split-load TRK-03)
    {
        "tracking_code": "SHP-BKT-601",
        "fleet_code": "TRK-06",
        "pickup_handoff_code": None,
        "stop_sequence": 1,
        "cargo_name": "Susu UHT Dingin & Krim (360 kg)",
        "temp_zone": "CHILLED",
        "weight_kg": Decimal("360.00"),
        "max_safe_temp_c": Decimal("5.00"),
        "sla_deadline_minutes_from_now": 85,
        "cargo_value_idr": Decimal("5400000.00"),
        "sla_penalty_idr": Decimal("2100000.00"),
        "dest_name": "Grand Galaxy Bekasi",
        "dest_lat": -6.2634,
        "dest_lng": 106.9708,
        "status": "IN_TRANSIT",
    },
)


async def get_fleet_by_code(
    session: AsyncSession, workspace_id: str, code: str
) -> Fleet | None:
    return (
        await session.execute(
            select(Fleet).where(Fleet.workspace_id == workspace_id, Fleet.code == code)
        )
    ).scalar_one_or_none()


async def _populate_workspace(session: AsyncSession, workspace_id: str) -> Workspace:
    now = datetime.now(timezone.utc)
    workspace = Workspace(id=workspace_id, created_at=now, last_active_at=now)
    session.add(workspace)
    await session.flush()

    fleets_by_code: dict[str, Fleet] = {}
    for spec in _FLEET_SEEDS:
        fleet = Fleet(
            workspace_id=workspace_id,
            code=spec["code"],
            plate_number=spec["plate_number"],
            driver_name=spec["driver_name"],
            temp_zone=spec["temp_zone"],
            frozen_temp_c=spec["frozen_temp_c"],
            chilled_temp_c=spec["chilled_temp_c"],
            capacity_kg=spec["capacity_kg"],
            used_load_kg=spec["used_load_kg"],
            lat=spec["lat"],
            lng=spec["lng"],
            status=spec["status"],
            active_route_geojson=None,
            updated_at=now,
        )
        session.add(fleet)
        fleets_by_code[fleet.code] = fleet

    handoffs_by_code: dict[str, HandoffPoint] = {}
    for spec in _HANDOFF_SEEDS:
        hp = HandoffPoint(
            workspace_id=workspace_id,
            code=spec["code"],
            name=spec["name"],
            point_type=spec["point_type"],
            lat=spec["lat"],
            lng=spec["lng"],
            supported_zones=list(spec["supported_zones"]),
            cold_storage_capacity_kg=spec["cold_storage_capacity_kg"],
            handoff_duration_min=spec["handoff_duration_min"],
        )
        session.add(hp)
        handoffs_by_code[hp.code] = hp

    await session.flush()

    for spec in _SHIPMENT_SEEDS:
        fleet_code = spec["fleet_code"]
        pickup_code = spec["pickup_handoff_code"]
        shipment = Shipment(
            workspace_id=workspace_id,
            tracking_code=spec["tracking_code"],
            fleet_id=fleets_by_code[fleet_code].id if fleet_code else None,
            pickup_handoff_id=handoffs_by_code[pickup_code].id if pickup_code else None,
            stop_sequence=spec["stop_sequence"],
            cargo_name=spec["cargo_name"],
            temp_zone=spec["temp_zone"],
            weight_kg=spec["weight_kg"],
            max_safe_temp_c=spec["max_safe_temp_c"],
            sla_deadline_minutes_from_now=spec["sla_deadline_minutes_from_now"],
            sla_deadline_at=now + timedelta(minutes=spec["sla_deadline_minutes_from_now"]),
            sla_penalty_idr=spec["sla_penalty_idr"],
            cargo_value_idr=spec["cargo_value_idr"],
            dest_name=spec["dest_name"],
            dest_lat=spec["dest_lat"],
            dest_lng=spec["dest_lng"],
            status=spec["status"],
        )
        session.add(shipment)

    await session.flush()

    await append_audit_log(
        session=session,
        workspace_id=workspace_id,
        actor="SYSTEM_GENESIS",
        action="WORKSPACE_SEEDED",
        payload={
            "workspace_id": workspace_id,
            "corridor": "Jabodetabek",
            "fleets": len(_FLEET_SEEDS),
            "handoff_points": len(_HANDOFF_SEEDS),
            "shipments": len(_SHIPMENT_SEEDS),
        },
    )
    return workspace


async def ensure_workspace_seeded(session: AsyncSession, workspace_id: str) -> Workspace:
    existing = await session.get(Workspace, workspace_id)
    if existing is not None:
        existing.last_active_at = datetime.now(timezone.utc)
        await session.commit()
        return existing

    try:
        workspace = await _populate_workspace(session, workspace_id)
        await session.commit()
        return workspace
    except IntegrityError:
        await session.rollback()
        existing = await session.get(Workspace, workspace_id)
        if existing is None:
            raise
        existing.last_active_at = datetime.now(timezone.utc)
        await session.commit()
        return existing


async def reset_workspace(session: AsyncSession, workspace_id: str) -> Workspace:
    # Lock workspace row FIRST on PostgreSQL so lock ordering matches resolve_hitl_run
    # and append_audit_log (prevents 40P01 deadlocks under concurrent reset + resolve/audit).
    bind = session.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        await session.execute(
            select(Workspace.id)
            .where(Workspace.id == workspace_id)
            .with_for_update()
        )

    # Delete child tables in FK-safe order so reset works even without DB cascade enforcement.
    for model in (
        AuditLog,
        ToolExecutionTrace,
        AgentRun,
        Incident,
        Shipment,
        Fleet,
        HandoffPoint,
    ):
        await session.execute(delete(model).where(model.workspace_id == workspace_id))
    await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
    await session.flush()

    workspace = await _populate_workspace(session, workspace_id)
    await session.commit()
    return workspace


async def prune_idle_workspaces(session: AsyncSession, max_age_hours: int = 24) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_hours)
    result = await session.execute(
        delete(Workspace).where(Workspace.last_active_at < cutoff)
    )
    await session.commit()
    return int(result.rowcount or 0)
