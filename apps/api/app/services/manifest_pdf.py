from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.models import AgentRun, Fleet, HandoffPoint, Incident, Shipment

_OBSIDIAN = colors.HexColor("#0B1120")
_SLATE_DARK = colors.HexColor("#1E293B")
_SLATE_MID = colors.HexColor("#475569")
_SLATE_MUTED = colors.HexColor("#64748B")
_BORDER = colors.HexColor("#CBD5E1")
_SURFACE = colors.HexColor("#F8FAFC")
_EMERALD = colors.HexColor("#059669")
_EMERALD_BG = colors.HexColor("#ECFDF5")
_EMERALD_BORDER = colors.HexColor("#6EE7B7")
_INK = colors.HexColor("#0F172A")


def _esc(value: Any) -> str:
    if value is None:
        return "-"
    return escape(str(value)).replace("\n", "<br/>")


def _fmt_idr(value: Any) -> str:
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return "Rp 0"
    rounded = int(dec.quantize(Decimal("1")))
    sign = "-" if rounded < 0 else ""
    formatted = f"{abs(rounded):,}".replace(",", ".")
    return f"{sign}Rp {formatted}"


def _fmt_num(value: Any, decimals: int = 1) -> str:
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return "-"
    return f"{dec:.{decimals}f}"


def _find_selected_option(run: AgentRun) -> dict[str, Any]:
    for opt in run.rescue_options_json or []:
        if opt.get("option_id") == run.selected_option_id:
            return opt
    return (run.rescue_options_json or [{}])[0] if run.rescue_options_json else {}


def build_manifest_pdf_bytes(
    run: AgentRun,
    incident: Incident,
    fleets: list[Fleet],
    shipments: list[Shipment],
    handoff_points: list[HandoffPoint],
    latest_audit_hash: str,
    audit_valid: bool = False,
) -> bytes:
    """Build an institutional A4 ReportLab PDF Revised Route & Safe Handoff Manifest."""
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=12 * mm,
        bottomMargin=14 * mm,
        title=f"Alira Dispatch Manifest {str(run.id)[:8]}",
        author="Alira Cold-Chain Dispatch System",
    )

    base_styles = getSampleStyleSheet()
    s_brand = ParagraphStyle(
        "AliraBrand",
        parent=base_styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=19,
        leading=22,
        textColor=colors.white,
        spaceAfter=2,
    )
    s_brand_sub = ParagraphStyle(
        "AliraBrandSub",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#94A3B8"),
    )
    s_meta_right = ParagraphStyle(
        "AliraMetaRight",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=11,
        alignment=TA_RIGHT,
        textColor=colors.HexColor("#E2E8F0"),
    )
    s_section = ParagraphStyle(
        "AliraSection",
        parent=base_styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=10,
        leading=13,
        textColor=_OBSIDIAN,
        spaceBefore=8,
        spaceAfter=4,
    )
    s_label = ParagraphStyle(
        "AliraLabel",
        parent=base_styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=7.2,
        leading=9.5,
        textColor=_SLATE_MUTED,
    )
    s_body = ParagraphStyle(
        "AliraBody",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=8.2,
        leading=11.5,
        textColor=_INK,
        alignment=TA_LEFT,
    )
    s_kpi_val = ParagraphStyle(
        "AliraKpiVal",
        parent=base_styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=11.5,
        leading=14,
        textColor=_INK,
    )
    s_kpi_green = ParagraphStyle(
        "AliraKpiGreen",
        parent=s_kpi_val,
        textColor=_EMERALD,
    )
    s_table_hdr = ParagraphStyle(
        "AliraTableHdr",
        parent=base_styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=7.2,
        leading=9.5,
        textColor=colors.white,
    )
    s_table_cell = ParagraphStyle(
        "AliraTableCell",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=7.4,
        leading=9.8,
        textColor=_INK,
    )
    s_mono = ParagraphStyle(
        "AliraMono",
        parent=base_styles["Normal"],
        fontName="Courier",
        fontSize=7.3,
        leading=10,
        textColor=_SLATE_DARK,
    )

    selected = _find_selected_option(run)
    webhook = run.dispatch_webhook_json or {}
    approved_at = webhook.get("approved_at") or datetime.now(timezone.utc).isoformat()
    short_id = str(run.id)[:8].upper()
    handoff_code = selected.get("handoff_point_code") or "-"
    handoff_obj = next((h for h in handoff_points if h.code == handoff_code), None)
    handoff_label = (
        f"{handoff_obj.code} — {handoff_obj.name} ({handoff_obj.lat:.4f}, {handoff_obj.lng:.4f})"
        if handoff_obj is not None
        else f"{handoff_code} — {selected.get('handoff_point_name') or '-'}"
    )

    content_w = doc.width
    story: list[Any] = []

    # 1. Obsidian header band
    header_table = Table(
        [
            [
                Paragraph("ALIRA", s_brand),
                Paragraph(
                    f"<b>MANIFEST #{_esc(short_id)}</b><br/>"
                    f"Status: {_esc(run.status)}<br/>"
                    f"Disetujui: {_esc(approved_at[:19].replace('T', ' '))} UTC<br/>"
                    f"Workspace: {_esc(run.workspace_id)}",
                    s_meta_right,
                ),
            ],
            [
                Paragraph(
                    "Revised Route &amp; Safe Handoff Manifest — Koridor Cold-Chain Jabodetabek",
                    s_brand_sub,
                ),
                Paragraph(
                    f"Opsi: <b>{_esc(run.selected_option_id or selected.get('option_id'))}</b>",
                    s_meta_right,
                ),
            ],
        ],
        colWidths=[content_w * 0.62, content_w * 0.38],
    )
    header_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _OBSIDIAN),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 11),
                ("RIGHTPADDING", (0, 0), (-1, -1), 11),
                ("TOPPADDING", (0, 0), (-1, 0), 10),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 2),
                ("TOPPADDING", (0, 1), (-1, 1), 0),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 10),
                ("LINEBELOW", (0, 1), (-1, 1), 2.5, _EMERALD),
            ]
        )
    )
    story.append(header_table)
    story.append(Spacer(1, 5 * mm))

    # 2. Executive KPI strip
    total_extra = (
        Decimal(str(selected.get("extra_fuel_cost_idr", "0") or "0"))
        + Decimal(str(selected.get("spoilage_loss_idr", "0") or "0"))
        + Decimal(str(selected.get("sla_penalty_incurred_idr", "0") or "0"))
    )
    kpi_table = Table(
        [
            [
                Paragraph("NET RUPIAH DISELAMATKAN", s_label),
                Paragraph("TOTAL EKSPOSUR AWAL", s_label),
                Paragraph("BIAYA + SPOILAGE + PENALTI", s_label),
                Paragraph("EST. SELESAI / HANDOFF", s_label),
            ],
            [
                Paragraph(_esc(_fmt_idr(selected.get("net_rupiah_saved_idr", "0"))), s_kpi_green),
                Paragraph(_esc(_fmt_idr(selected.get("total_exposure_idr", "0"))), s_kpi_val),
                Paragraph(_esc(_fmt_idr(total_extra)), s_kpi_val),
                Paragraph(
                    f"{_esc(_fmt_num(selected.get('estimated_total_min', '0'), 0))} mnt "
                    f"<font size='7' color='#64748B'>(HO {_esc(_fmt_num(selected.get('estimated_handoff_complete_min', '0'), 0))} mnt)</font>",
                    s_kpi_val,
                ),
            ],
        ],
        colWidths=[content_w * 0.27, content_w * 0.24, content_w * 0.25, content_w * 0.24],
    )
    kpi_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), _EMERALD_BG),
                ("BACKGROUND", (1, 0), (-1, -1), _SURFACE),
                ("BOX", (0, 0), (0, -1), 0.9, _EMERALD_BORDER),
                ("BOX", (1, 0), (1, -1), 0.6, _BORDER),
                ("BOX", (2, 0), (2, -1), 0.6, _BORDER),
                ("BOX", (3, 0), (3, -1), 0.6, _BORDER),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, 0), 6),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 1),
                ("TOPPADDING", (0, 1), (-1, 1), 1),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 7),
            ]
        )
    )
    story.append(kpi_table)
    story.append(Spacer(1, 3 * mm))

    # 3. Incident & Selected Rescue Summary
    story.append(Paragraph("1. Ringkasan Insiden &amp; Rencana Penyelamatan", s_section))
    assigned_fleets_text = ", ".join(selected.get("assigned_fleets") or []) or "-"
    meta_rows = [
        [Paragraph("<b>Tipe Insiden</b>", s_body), Paragraph(_esc(incident.incident_type), s_body),
         Paragraph("<b>Strategi Terpilih</b>", s_body), Paragraph(_esc(selected.get("strategy_type")), s_body)],
        [Paragraph("<b>Skenario / Koordinat</b>", s_body),
         Paragraph(f"{_esc(incident.scenario_key or 'custom')} ({incident.lat:.4f}, {incident.lng:.4f})", s_body),
         Paragraph("<b>Armada / Hub Ditugaskan</b>", s_body), Paragraph(_esc(assigned_fleets_text), s_body)],
        [Paragraph("<b>Titik Handoff Aman</b>", s_body), Paragraph(_esc(handoff_label), s_body),
         Paragraph("<b>Provider LLM Aktif</b>", s_body), Paragraph(_esc(run.llm_provider_used or "-"), s_body)],
        [Paragraph("<b>Laporan Insiden</b>", s_body), Paragraph(_esc(incident.raw_report_text), s_body),
         Paragraph("<b>Muatan Terlambat</b>", s_body),
         Paragraph(
             f"{_esc(selected.get('late_shipments_count', 0))} terlambat "
             f"(ripple eksisting: {_esc(selected.get('existing_shipments_delayed', 0))})",
             s_body,
         )],
    ]
    meta_table = Table(
        meta_rows,
        colWidths=[content_w * 0.19, content_w * 0.35, content_w * 0.20, content_w * 0.26],
    )
    meta_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.5, _BORDER),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("BACKGROUND", (0, 0), (0, -1), _SURFACE),
                ("BACKGROUND", (2, 0), (2, -1), _SURFACE),
            ]
        )
    )
    story.append(meta_table)

    # 4. Stop Schedule & Affected Shipments Table
    story.append(Paragraph("2. Jadwal Muatan &amp; Pengiriman Direvisi", s_section))
    shipments_by_code = {s.tracking_code: s for s in shipments}
    schedule_entries = list(selected.get("stop_schedule") or [])
    shp_header = [
        Paragraph("Kode Resi", s_table_hdr),
        Paragraph("Muatan / Tujuan", s_table_hdr),
        Paragraph("Zona", s_table_hdr),
        Paragraph("Berat", s_table_hdr),
        Paragraph("Target", s_table_hdr),
        Paragraph("ETA / SLA", s_table_hdr),
        Paragraph("Status", s_table_hdr),
        Paragraph("Eksposur", s_table_hdr),
    ]
    shp_rows: list[list[Any]] = [shp_header]
    if schedule_entries:
        for rec in schedule_entries:
            code = str(rec.get("tracking_code") or "")
            shp = shipments_by_code.get(code)
            cargo_label = (
                f"<b>{_esc(shp.cargo_name)}</b><br/>{_esc(shp.dest_name)}"
                if shp is not None
                else _esc(code)
            )
            zone_text = _esc(shp.temp_zone) if shp is not None else "-"
            weight_text = f"{_fmt_num(shp.weight_kg, 0)} kg" if shp is not None else "-"
            exposure_text = (
                _fmt_idr(shp.cargo_value_idr + shp.sla_penalty_idr) if shp is not None else "-"
            )
            status_raw = shp.status if shp is not None else ("LATE" if rec.get("is_late") else "OK")
            eta_sla = (
                f"{_fmt_num(rec.get('eta_min'), 0)} / {_esc(rec.get('sla_deadline_min'))} mnt"
            )
            sla_flag = "LATE" if rec.get("is_late") else "ON-TIME"
            sla_color = "#B45309" if rec.get("is_late") else "#059669"
            shp_rows.append(
                [
                    Paragraph(f"<b>{_esc(code)}</b>", s_table_cell),
                    Paragraph(cargo_label, s_table_cell),
                    Paragraph(zone_text, s_table_cell),
                    Paragraph(weight_text, s_table_cell),
                    Paragraph(
                        f"{_esc(rec.get('fleet_code'))}<br/>Stop #{_esc(rec.get('stop_sequence'))}",
                        s_table_cell,
                    ),
                    Paragraph(eta_sla, s_table_cell),
                    Paragraph(
                        f"<b>{_esc(status_raw)}</b><br/>"
                        f"<font color='{sla_color}'>{sla_flag}</font>",
                        s_table_cell,
                    ),
                    Paragraph(_esc(exposure_text), s_table_cell),
                ]
            )
    else:
        shp_rows.append(
            [Paragraph("Tidak ada jadwal stop tercatat.", s_table_cell)] + [Paragraph("", s_table_cell)] * 7
        )

    shp_table = Table(
        shp_rows,
        colWidths=[
            content_w * 0.13,
            content_w * 0.24,
            content_w * 0.08,
            content_w * 0.08,
            content_w * 0.12,
            content_w * 0.11,
            content_w * 0.12,
            content_w * 0.12,
        ],
        repeatRows=1,
    )
    shp_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), _SLATE_DARK),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, _SURFACE]),
                ("GRID", (0, 0), (-1, -1), 0.45, _BORDER),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(shp_table)

    # 5. Fleet Status Reference Table
    story.append(Paragraph("3. Status Armada Terkini", s_section))
    fleet_header = [
        Paragraph("Armada", s_table_hdr),
        Paragraph("Plat / Pengemudi", s_table_hdr),
        Paragraph("Zona", s_table_hdr),
        Paragraph("Suhu (F / C)", s_table_hdr),
        Paragraph("Muatan / Kap.", s_table_hdr),
        Paragraph("Status", s_table_hdr),
    ]
    fleet_rows: list[list[Any]] = [fleet_header]
    for flt in sorted(fleets, key=lambda f: f.code):
        temps = []
        if flt.frozen_temp_c is not None:
            temps.append(f"F:{flt.frozen_temp_c:.1f}°C")
        if flt.chilled_temp_c is not None:
            temps.append(f"C:{flt.chilled_temp_c:.1f}°C")
        temp_str = " / ".join(temps) or "-"
        status_color = (
            "#059669"
            if flt.status == "RESCUE_ASSIGNED"
            else ("#B45309" if flt.status == "DISRUPTED" else "#0369A1")
        )
        fleet_rows.append(
            [
                Paragraph(f"<b>{_esc(flt.code)}</b>", s_table_cell),
                Paragraph(f"{_esc(flt.plate_number)} — {_esc(flt.driver_name)}", s_table_cell),
                Paragraph(_esc(flt.temp_zone), s_table_cell),
                Paragraph(_esc(temp_str), s_table_cell),
                Paragraph(f"{flt.used_load_kg:.0f} / {flt.capacity_kg:.0f} kg", s_table_cell),
                Paragraph(f"<font color='{status_color}'><b>{_esc(flt.status)}</b></font>", s_table_cell),
            ]
        )
    fleet_table = Table(
        fleet_rows,
        colWidths=[
            content_w * 0.11,
            content_w * 0.30,
            content_w * 0.12,
            content_w * 0.16,
            content_w * 0.14,
            content_w * 0.17,
        ],
        repeatRows=1,
    )
    fleet_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), _SLATE_DARK),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, _SURFACE]),
                ("GRID", (0, 0), (-1, -1), 0.45, _BORDER),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
            ]
        )
    )
    story.append(fleet_table)

    # 6. Driver Instructions, Client Notice & Dispatcher Notes
    story.append(Paragraph("4. Instruksi Pengemudi &amp; Draf Komunikasi Pelanggan", s_section))
    driver_instr = selected.get("driver_instructions") or webhook.get("driver_instructions") or "-"
    client_notice = selected.get("client_notice_draft") or webhook.get("client_notification") or "-"
    comms_rows = [
        [
            Paragraph("<b>INSTRUKSI PENGEMUDI</b>", s_label),
            Paragraph("<b>PEMBERITAHUAN PELANGGAN</b>", s_label),
        ],
        [
            Paragraph(_esc(driver_instr), s_body),
            Paragraph(_esc(client_notice), s_body),
        ],
    ]
    comms_table = Table(comms_rows, colWidths=[content_w * 0.50, content_w * 0.50])
    comms_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _SURFACE),
                ("BOX", (0, 0), (0, -1), 0.6, _BORDER),
                ("BOX", (1, 0), (1, -1), 0.6, _BORDER),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, 0), 6),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 2),
                ("TOPPADDING", (0, 1), (-1, 1), 1),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 7),
            ]
        )
    )
    story.append(comms_table)

    if run.hitl_notes or run.agent_reasoning_summary:
        story.append(Spacer(1, 3 * mm))
        notes_rows: list[list[Any]] = []
        if run.agent_reasoning_summary:
            notes_rows.append(
                [Paragraph(f"<b>Ringkasan Agen:</b> {_esc(run.agent_reasoning_summary)}", s_body)]
            )
        if run.hitl_notes:
            notes_rows.append(
                [Paragraph(f"<b>Catatan Dispatcher:</b> {_esc(run.hitl_notes)}", s_body)]
            )
        notes_table = Table(notes_rows, colWidths=[content_w])
        notes_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), colors.white),
                    ("BOX", (0, 0), (-1, -1), 0.5, _BORDER),
                    ("LINEBEFORE", (0, 0), (0, -1), 2.5, _EMERALD),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        story.append(notes_table)

    # 7. Cryptographic SHA-256 Audit Footer
    story.append(Spacer(1, 5 * mm))
    audit_hash_display = latest_audit_hash or "(none)"
    is_chain_ok = bool(audit_valid and latest_audit_hash)
    if is_chain_ok:
        audit_heading = "JEJAK AUDIT KRIPTOGRAFI SHA-256 (HASH CHAIN VERIFIED)"
        audit_bg = _SURFACE
        audit_border = _SLATE_MID
        audit_label_style = s_label
    else:
        audit_heading = (
            "JEJAK AUDIT KRIPTOGRAFI SHA-256 "
            "(HASH CHAIN WARNING — INTEGRITY CHECK FAILED)"
        )
        audit_bg = colors.HexColor("#FEF2F2")
        audit_border = colors.HexColor("#DC2626")
        audit_label_style = ParagraphStyle(
            "AliraAuditWarnLabel",
            parent=s_label,
            textColor=colors.HexColor("#B91C1C"),
        )
    footer_table = Table(
        [
            [
                Paragraph(f"<b>{_esc(audit_heading)}</b>", audit_label_style),
            ],
            [
                Paragraph(
                    f"Latest Hash: {_esc(audit_hash_display)}<br/>"
                    f"Generated: {_esc(datetime.now(timezone.utc).isoformat())} | "
                    f"Verifikasi: GET /api/audit/verify",
                    s_mono,
                ),
            ],
        ],
        colWidths=[content_w],
    )
    footer_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), audit_bg),
                ("BOX", (0, 0), (-1, -1), 0.7, audit_border),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, 0), 5),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 1),
                ("TOPPADDING", (0, 1), (-1, 1), 1),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 6),
            ]
        )
    )
    story.append(footer_table)

    doc.build(story)
    return buffer.getvalue()
