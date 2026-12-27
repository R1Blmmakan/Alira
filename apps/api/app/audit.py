from datetime import datetime, timezone
import hashlib
import json
from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, Workspace
from app.schemas import AuditVerifyResponse

GENESIS_PREV_HASH = "0" * 64
_MAX_APPEND_RETRIES = 5


def _normalize_payload(payload: dict[str, Any]) -> dict[str, Any]:
    # Round-trip via JSON so Decimal/UUID/datetime hash identically before and after DB reads.
    return json.loads(json.dumps(payload, default=str))


def canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def compute_entry_hash(
    prev_hash: str,
    payload: dict[str, Any],
    created_at_iso: str,
    *,
    workspace_id: str,
    actor: str,
    action: str,
    run_id: uuid.UUID | None = None,
) -> str:
    envelope = {
        "workspace_id": workspace_id,
        "run_id": str(run_id) if run_id is not None else None,
        "actor": actor,
        "action": action,
        "payload": payload,
        "prev_hash": prev_hash,
        "created_at": created_at_iso,
    }
    return hashlib.sha256(canonical_json(envelope).encode("utf-8")).hexdigest()


def _is_prev_hash_conflict(exc: IntegrityError) -> bool:
    detail = str(exc.orig if exc.orig is not None else exc).lower()
    return "uq_audit_logs_workspace_prev_hash" in detail or (
        "workspace_id" in detail and "prev_hash" in detail
    )


async def append_audit_log(
    session: AsyncSession,
    workspace_id: str,
    actor: str,
    action: str,
    payload: dict[str, Any],
    run_id: uuid.UUID | None = None,
) -> AuditLog:
    normalized_payload = _normalize_payload(payload)
    bind = session.get_bind()
    use_row_lock = bind is not None and bind.dialect.name != "sqlite"

    for attempt in range(_MAX_APPEND_RETRIES):
        try:
            async with session.begin_nested():
                if use_row_lock:
                    await session.execute(
                        select(Workspace.id)
                        .where(Workspace.id == workspace_id)
                        .with_for_update()
                    )

                latest = (
                    await session.execute(
                        select(AuditLog)
                        .where(AuditLog.workspace_id == workspace_id)
                        .order_by(AuditLog.id.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                prev_hash = latest.entry_hash if latest is not None else GENESIS_PREV_HASH
                created_at = datetime.now(timezone.utc)
                created_at_iso = created_at.isoformat()
                entry_hash = compute_entry_hash(
                    prev_hash,
                    normalized_payload,
                    created_at_iso,
                    workspace_id=workspace_id,
                    actor=actor,
                    action=action,
                    run_id=run_id,
                )

                entry = AuditLog(
                    workspace_id=workspace_id,
                    run_id=run_id,
                    actor=actor,
                    action=action,
                    payload_json=normalized_payload,
                    prev_hash=prev_hash,
                    entry_hash=entry_hash,
                    created_at=created_at,
                )
                session.add(entry)
                await session.flush()
            return entry
        except IntegrityError as exc:
            if not _is_prev_hash_conflict(exc) or attempt == _MAX_APPEND_RETRIES - 1:
                raise

    raise RuntimeError("Unreachable retry exhaustion in append_audit_log")


async def verify_audit_chain(session: AsyncSession, workspace_id: str) -> AuditVerifyResponse:
    entries = list(
        (
            await session.execute(
                select(AuditLog)
                .where(AuditLog.workspace_id == workspace_id)
                .order_by(AuditLog.id.asc())
            )
        ).scalars()
    )
    if not entries:
        return AuditVerifyResponse(
            valid=True,
            total_entries=0,
            latest_hash=None,
            message="No audit entries found for workspace.",
        )

    expected_prev_hash = GENESIS_PREV_HASH
    for entry in entries:
        created_at_iso = entry.created_at.astimezone(timezone.utc).isoformat()
        expected_hash = compute_entry_hash(
            entry.prev_hash,
            entry.payload_json,
            created_at_iso,
            workspace_id=entry.workspace_id,
            actor=entry.actor,
            action=entry.action,
            run_id=entry.run_id,
        )
        if entry.prev_hash != expected_prev_hash:
            return AuditVerifyResponse(
                valid=False,
                total_entries=len(entries),
                latest_hash=entries[-1].entry_hash,
                broken_at_id=entry.id,
                message=f"prev_hash mismatch at entry id={entry.id}",
            )
        if entry.entry_hash != expected_hash:
            return AuditVerifyResponse(
                valid=False,
                total_entries=len(entries),
                latest_hash=entries[-1].entry_hash,
                broken_at_id=entry.id,
                message=f"entry_hash mismatch at entry id={entry.id}",
            )
        expected_prev_hash = entry.entry_hash

    return AuditVerifyResponse(
        valid=True,
        total_entries=len(entries),
        latest_hash=entries[-1].entry_hash,
        message="SHA-256 hash chain verified.",
    )
