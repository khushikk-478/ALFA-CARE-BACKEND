import io
import math
import re
from datetime import datetime
from typing import Any, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session, joinedload
from app.core.database import get_db
from app.models.models import (
    ClinicSetting,
    Counter,
    Doctor,
    Patient,
    Invoice,
    InvoiceItem,
    Payment,
    PathologyTest,
    PathologyPackage,
    PhysioSession,
    PanchakarmaSession,
    PaymentMode,
)
from app.services.billing_service import resolve_date_range

router = APIRouter(prefix="/api/reports", tags=["reports"])


def _paginate(items: list, page: int, page_size: int = 12):
    total = len(items)
    pages = max(1, (total + page_size - 1) // page_size)
    p = max(1, min(page, pages))
    start = (p - 1) * page_size
    return {
        "items": items[start : start + page_size],
        "all_items": items,
        "total": total,
        "page": p,
        "pages": pages,
        "showing_from": start + 1 if total > 0 else 0,
        "showing_to": min(start + page_size, total),
    }


def _compute_report(
    tab: str,
    period: str,
    from_date: Optional[str],
    to_date: Optional[str],
    search: str,
    doctor_id: str,
    status: str,
    service_type: str,
    mode: str,
    specialization: str,
    category: str,
    therapist: str,
    page: int,
    db: Session,
    counter_id: str = "all",
):
    start_dt, end_dt = resolve_date_range(period, from_date, to_date)
    q = (search or "").strip().lower()

    if tab == "sales":
        invs = (
            db.query(Invoice)
            .options(joinedload(Invoice.patient), joinedload(Invoice.doctor), joinedload(Invoice.items))
            .order_by(Invoice.invoice_date.desc())
            .all()
        )
        if start_dt and end_dt:
            invs = [i for i in invs if start_dt <= i.invoice_date <= end_dt]
        if doctor_id != "all":
            invs = [i for i in invs if i.doctor_id == doctor_id]
        if status != "all":
            invs = [i for i in invs if i.status == status]
        if service_type != "all":
            invs = [i for i in invs if any(it.item_type == service_type for it in i.items)]
        if counter_id and counter_id != "all" and counter_id.isdigit():
            cid = int(counter_id)
            invs = [i for i in invs if getattr(i, "counter_id", None) == cid]
        if q:
            invs = [
                i for i in invs
                if q in i.invoice_no.lower()
                or (i.patient and (q in i.patient.full_name.lower() or q in i.patient.mobile.lower()))
            ]
        rows = [
            {
                "invoice_id": i.id,
                "invoice_no": i.invoice_no,
                "date": i.invoice_date.strftime("%d %b %Y"),
                "time": i.invoice_date.strftime("%I:%M %p"),
                "patient_name": i.patient.full_name if i.patient else "",
                "patient_mobile": i.patient.mobile if i.patient else "",
                "doctor_name": i.doctor.name if i.doctor else "Direct Walk-in",
                "department": i.department or "Common",
                "counter_id": getattr(i, "counter_id", None),
                "counter_name": i.created_by,
                "services_summary": ", ".join(it.item_name for it in i.items),
                "subtotal": i.subtotal,
                "discount": i.discount_amount,
                "net_amount": i.net_amount,
                "paid": i.paid_amount,
                "due": i.due_amount,
                "status": i.status,
            }
            for i in invs
        ]
        pg = _paginate(rows, page)
        return {
            "kpis": {
                "total_bills": len(rows),
                "gross_sales": round(sum(r["subtotal"] for r in rows), 2),
                "discount": round(sum(r["discount"] for r in rows), 2),
                "net_sales": round(sum(r["net_amount"] for r in rows), 2),
                "collected": round(sum(r["paid"] for r in rows), 2),
                "outstanding": round(sum(r["due"] for r in rows), 2),
            },
            **pg,
        }

    if tab in ("collection", "payment-modes"):
        pays = (
            db.query(Payment)
            .options(joinedload(Payment.patient), joinedload(Payment.invoice))
            .order_by(Payment.paid_at.desc())
            .all()
        )
        if start_dt and end_dt:
            pays = [p for p in pays if start_dt <= p.paid_at <= end_dt]
        if mode != "all":
            pays = [p for p in pays if p.mode == mode]
        if doctor_id != "all":
            pays = [p for p in pays if p.invoice and p.invoice.doctor_id == doctor_id]
        if counter_id and counter_id != "all" and counter_id.isdigit():
            cid = int(counter_id)
            pays = [p for p in pays if getattr(p, "counter_id", None) == cid]
        if q:
            pays = [
                p for p in pays
                if q in p.receipt_no.lower()
                or q in (p.reference_id or "").lower()
                or (p.invoice and q in p.invoice.invoice_no.lower())
                or (p.patient and q in p.patient.full_name.lower())
            ]
        total_coll = sum(p.amount for p in pays)
        master_modes = db.query(PaymentMode).order_by(PaymentMode.sort_order.asc(), PaymentMode.id.asc()).all()
        mode_names = [m.name for m in master_modes]
        color_map = {m.name: m.color_hex for m in master_modes}
        for p in pays:
            if p.mode not in color_map:
                mode_names.append(p.mode)
                color_map[p.mode] = "#64748b"

        mode_sums = {m_name: sum(p.amount for p in pays if p.mode == m_name) for m_name in mode_names}
        denom = total_coll or 1.0
        mode_list = [
            {
                "mode": m_name,
                "amount": round(mode_sums[m_name], 2),
                "pct": round((mode_sums[m_name] / denom) * 100),
                "color_hex": color_map[m_name],
            }
            for m_name in mode_names
        ]
        rows = [
            {
                "id": p.id,
                "receipt_no": p.receipt_no,
                "date": p.paid_at.strftime("%d %b %Y"),
                "time": p.paid_at.strftime("%I:%M %p"),
                "patient_name": p.patient.full_name if p.patient else "",
                "patient_mobile": p.patient.mobile if p.patient else "",
                "invoice_id": p.invoice_id,
                "invoice_no": p.invoice.invoice_no if p.invoice else "",
                "mode": p.mode,
                "amount": p.amount,
                "reference_id": p.reference_id or ("Counter" if tab == "payment-modes" and p.mode == "Cash" else "—"),
                "received_by": p.received_by,
            }
            for p in pays
        ]
        pg = _paginate(rows, page)
        return {
            "kpis": {
                "total_collection": round(total_coll, 2),
                "txns_count": len(rows),
                "mode_list": mode_list,
                "modes": {
                    m["mode"]: {"amount": m["amount"], "pct": m["pct"]}
                    for m in mode_list
                },
            },
            **pg,
        }

    if tab == "outstanding":
        invs = (
            db.query(Invoice)
            .options(joinedload(Invoice.patient), joinedload(Invoice.doctor), joinedload(Invoice.payments))
            .filter(Invoice.due_amount > 0)
            .order_by(Invoice.invoice_date.desc())
            .all()
        )
        if start_dt and end_dt:
            invs = [i for i in invs if start_dt <= i.invoice_date <= end_dt]
        if doctor_id != "all":
            invs = [i for i in invs if i.doctor_id == doctor_id]
        if status != "all":
            invs = [i for i in invs if i.status == status]
        if q:
            invs = [
                i for i in invs
                if q in i.invoice_no.lower()
                or (i.patient and (q in i.patient.full_name.lower() or q in i.patient.mobile.lower()))
            ]
        rows = []
        for i in invs:
            last_p = sorted(i.payments, key=lambda x: x.paid_at)[-1] if i.payments else None
            rows.append({
                "invoice_id": i.id,
                "invoice_no": i.invoice_no,
                "patient_id": i.patient_id,
                "patient_name": i.patient.full_name if i.patient else "",
                "patient_code": i.patient.patient_code if i.patient else "",
                "patient_mobile": i.patient.mobile if i.patient else "",
                "invoice_date": i.invoice_date.strftime("%d %b %Y"),
                "doctor_name": i.doctor.name if i.doctor else "Direct Walk-in",
                "total": i.net_amount,
                "paid": i.paid_amount,
                "due": i.due_amount,
                "status": i.status,
                "last_payment": f"{last_p.paid_at.strftime('%d %b %Y')} ({last_p.mode})" if last_p else "None",
            })
        pg = _paginate(rows, page)
        return {
            "kpis": {
                "total_outstanding": round(sum(r["due"] for r in rows), 2),
                "due_invoices": len(rows),
                "partial_count": sum(1 for r in rows if r["status"] == "PARTIAL"),
                "unpaid_count": sum(1 for r in rows if r["status"] == "UNPAID"),
                "already_collected": round(sum(r["paid"] for r in rows), 2),
                "pending_volume": round(sum(r["total"] for r in rows), 2),
            },
            **pg,
        }

    if tab == "doctors":
        docs = db.query(Doctor).order_by(Doctor.id.asc()).all()
        if specialization != "all":
            docs = [d for d in docs if d.specialization == specialization]
        if q:
            docs = [
                d for d in docs
                if q in d.name.lower() or q in d.specialization.lower() or q in (d.clinic_affiliation or "").lower()
            ]
        rows = []
        for d in docs:
            invs = db.query(Invoice).filter(Invoice.doctor_id == d.id).all()
            if start_dt and end_dt:
                invs = [i for i in invs if start_dt <= i.invoice_date <= end_dt]
            rows.append({
                "id": d.id,
                "name": d.name,
                "clinic": d.clinic_affiliation,
                "specialization": d.specialization,
                "patients": len({i.patient_id for i in invs}),
                "bills": len(invs),
                "gross": round(sum(i.subtotal for i in invs), 2),
                "discount": round(sum(i.discount_amount for i in invs), 2),
                "net": round(sum(i.net_amount for i in invs), 2),
                "collected": round(sum(i.paid_amount for i in invs), 2),
                "outstanding": round(sum(i.due_amount for i in invs), 2),
            })
        rows.sort(key=lambda r: r["net"], reverse=True)
        pg = _paginate(rows, page)
        return {
            "kpis": {
                "total_referrals": sum(r["patients"] for r in rows),
                "active_doctors": sum(1 for r in rows if r["bills"] > 0),
                "total_doctors": len(rows),
                "referral_billing": round(sum(r["net"] for r in rows), 2),
                "gross_billing": round(sum(r["gross"] for r in rows), 2),
                "collected_revenue": round(sum(r["collected"] for r in rows), 2),
                "pending_due": round(sum(r["outstanding"] for r in rows), 2),
            },
            **pg,
        }

    if tab == "patients":
        patients = (
            db.query(Patient)
            .options(
                joinedload(Patient.referred_doctor),
                joinedload(Patient.invoices),
                joinedload(Patient.lab_orders),
                joinedload(Patient.physio_sessions),
                joinedload(Patient.panchakarma_sessions),
            )
            .all()
        )
        rows = []
        for p in patients:
            if doctor_id != "all" and p.referred_by_doctor_id != doctor_id:
                continue
            if service_type == "pathology" and len(p.lab_orders) == 0:
                continue
            if service_type == "physio" and len(p.physio_sessions) == 0:
                continue
            if service_type == "panchakarma" and len(p.panchakarma_sessions) == 0:
                continue
            if q and not (q in p.full_name.lower() or q in p.mobile.lower() or q in p.patient_code.lower()):
                continue
            invs = p.invoices
            if start_dt and end_dt:
                invs = [i for i in invs if start_dt <= i.invoice_date <= end_dt]
            rows.append({
                "id": p.id,
                "patient_code": p.patient_code,
                "name": p.full_name,
                "age": p.age,
                "gender": p.gender,
                "mobile": p.mobile,
                "doctor": p.referred_doctor.name if p.referred_doctor else "Direct Walk-in",
                "visits": len(invs),
                "pathology": len(p.lab_orders),
                "physio": len(p.physio_sessions),
                "panchakarma": len(p.panchakarma_sessions),
                "total_billed": round(sum(i.net_amount for i in invs), 2),
                "paid": round(sum(i.paid_amount for i in invs), 2),
                "due": round(sum(i.due_amount for i in invs), 2),
                "last_visit": p.last_visit.strftime("%d %b %Y") if p.last_visit else "",
            })
        rows.sort(key=lambda r: r["total_billed"], reverse=True)
        pg = _paginate(rows, page)
        return {
            "kpis": {
                "total_patients": len(rows),
                "new_registrations": sum(1 for r in rows if r["visits"] <= 1),
                "returning_patients": sum(1 for r in rows if r["visits"] > 1),
                "total_billing": round(sum(r["total_billed"] for r in rows), 2),
                "total_collection": round(sum(r["paid"] for r in rows), 2),
                "outstanding_dues": round(sum(r["due"] for r in rows), 2),
            },
            **pg,
        }

    if tab == "pathology":
        invs = (
            db.query(Invoice)
            .options(joinedload(Invoice.items))
            .all()
        )
        if start_dt and end_dt:
            invs = [i for i in invs if start_dt <= i.invoice_date <= end_dt]
        if doctor_id != "all":
            invs = [i for i in invs if i.doctor_id == doctor_id]

        agg = {}
        tests_sold = 0
        pkgs_sold = 0
        for inv in invs:
            ratio_paid = (inv.paid_amount / inv.net_amount) if inv.net_amount > 0 else 0.0
            disc_ratio = (inv.discount_amount / inv.subtotal) if inv.subtotal > 0 else 0.0
            for it in inv.items:
                if it.item_type not in ("pathology_test", "pathology_package"):
                    continue
                t_label = "Test" if it.item_type == "pathology_test" else "Package"
                if service_type != "all" and t_label != service_type:
                    continue
                if category != "all" and it.category != category:
                    continue
                if q and not (q in it.item_code.lower() or q in it.item_name.lower() or q in (it.category or "").lower()):
                    continue

                if t_label == "Test":
                    tests_sold += it.quantity
                else:
                    pkgs_sold += it.quantity

                item_disc = round(it.line_total * disc_ratio, 2)
                item_net = round(it.line_total - item_disc, 2)
                item_coll = round(item_net * ratio_paid, 2)
                item_due = round(max(0.0, item_net - item_coll), 2)

                if it.item_code not in agg:
                    agg[it.item_code] = {
                        "code": it.item_code,
                        "name": it.item_name,
                        "category": it.category or t_label,
                        "type": t_label,
                        "qty": 0,
                        "gross": 0.0,
                        "discount": 0.0,
                        "net": 0.0,
                        "collected": 0.0,
                        "due": 0.0,
                    }
                row = agg[it.item_code]
                row["qty"] += it.quantity
                row["gross"] = round(row["gross"] + it.line_total, 2)
                row["discount"] = round(row["discount"] + item_disc, 2)
                row["net"] = round(row["net"] + item_net, 2)
                row["collected"] = round(row["collected"] + item_coll, 2)
                row["due"] = round(row["due"] + item_due, 2)

        rows = sorted(agg.values(), key=lambda r: r["net"], reverse=True)
        pg = _paginate(rows, page)
        total_rev = sum(r["net"] for r in rows)
        total_units = max(1, tests_sold + pkgs_sold)
        return {
            "kpis": {
                "tests_sold": tests_sold,
                "packages_sold": pkgs_sold,
                "pathology_revenue": round(total_rev, 2),
                "avg_value": round(total_rev / total_units, 2),
                "collected": round(sum(r["collected"] for r in rows), 2),
                "outstanding": round(sum(r["due"] for r in rows), 2),
            },
            **pg,
        }

    if tab == "physiotherapy":
        sessions = db.query(PhysioSession).options(joinedload(PhysioSession.patient)).order_by(PhysioSession.id.asc()).all()
        if start_dt and end_dt:
            sessions = [s for s in sessions if start_dt <= s.scheduled_at <= end_dt]
        if therapist != "all":
            sessions = [s for s in sessions if s.therapist_name == therapist]
        if status != "all":
            sessions = [s for s in sessions if s.status.lower() == status.lower()]
        if q:
            sessions = [
                s for s in sessions
                if q in s.therapist_name.lower()
                or q in s.protocol_name.lower()
                or (s.patient and q in s.patient.full_name.lower())
            ]
        rows = [
            {
                "id": s.id,
                "patient_name": s.patient.full_name if s.patient else "",
                "patient_mobile": s.patient.mobile if s.patient else "",
                "protocol": s.protocol_name,
                "session_info": f"Session {s.session_number} of {s.total_sessions}",
                "session_short": f"#{s.session_number} / {s.total_sessions}",
                "therapist": s.therapist_name,
                "date": s.scheduled_at.strftime("%d %b %Y"),
                "time": s.scheduled_at.strftime("%I:%M %p"),
                "status": s.status,
                "value": s.session_value,
            }
            for s in sessions
        ]
        completed_cnt = sum(1 for r in rows if r["status"] == "COMPLETED")
        sched_cnt = sum(1 for r in rows if r["status"] == "SCHEDULED")
        canc_cnt = sum(1 for r in rows if r["status"] == "CANCELLED")
        noshow_cnt = sum(1 for r in rows if r["status"] == "NO SHOW")
        val_delivered = sum(r["value"] for r in rows if r["status"] == "COMPLETED")
        physio_invs = db.query(Invoice).options(joinedload(Invoice.items)).all()
        physio_vol = sum(
            it.line_total
            for inv in physio_invs
            for it in inv.items
            if it.item_type in ("physio_therapy", "physio_package")
        )
        pg = _paginate(rows, page)
        return {
            "kpis": {
                "total_sessions": len(rows),
                "completed": completed_cnt,
                "attendance_pct": round((completed_cnt / max(1, len(rows))) * 100),
                "scheduled": sched_cnt,
                "cancelled": canc_cnt,
                "no_show": noshow_cnt,
                "session_value_delivered": round(val_delivered, 2),
                "physio_billing_volume": round(physio_vol, 2),
            },
            **pg,
        }

    if tab == "panchakarma":
        sessions = db.query(PanchakarmaSession).options(joinedload(PanchakarmaSession.patient)).order_by(PanchakarmaSession.id.asc()).all()
        if start_dt and end_dt:
            sessions = [s for s in sessions if start_dt <= s.scheduled_at <= end_dt]
        if therapist != "all":
            sessions = [s for s in sessions if s.therapist_name == therapist]
        if status != "all":
            sessions = [s for s in sessions if s.status.lower() == status.lower()]
        if q:
            sessions = [
                s for s in sessions
                if q in s.therapist_name.lower()
                or q in s.protocol_name.lower()
                or (s.patient and q in s.patient.full_name.lower())
            ]
        rows = [
            {
                "id": s.id,
                "patient_name": s.patient.full_name if s.patient else "",
                "patient_mobile": s.patient.mobile if s.patient else "",
                "protocol": s.protocol_name,
                "session_info": f"Session {s.session_number} of {s.total_sessions}",
                "session_short": f"#{s.session_number} / {s.total_sessions}",
                "therapist": s.therapist_name,
                "date": s.scheduled_at.strftime("%d %b %Y"),
                "time": s.scheduled_at.strftime("%I:%M %p"),
                "status": s.status,
                "value": s.session_value,
            }
            for s in sessions
        ]
        completed_cnt = sum(1 for r in rows if r["status"] == "COMPLETED")
        sched_cnt = sum(1 for r in rows if r["status"] == "SCHEDULED")
        canc_cnt = sum(1 for r in rows if r["status"] == "CANCELLED")
        noshow_cnt = sum(1 for r in rows if r["status"] == "NO SHOW")
        val_delivered = sum(r["value"] for r in rows if r["status"] == "COMPLETED")
        pk_invs = db.query(Invoice).options(joinedload(Invoice.items)).all()
        pk_vol = sum(
            it.line_total
            for inv in pk_invs
            for it in inv.items
            if it.item_type in ("panchakarma_treatment", "panchakarma_package")
        )
        pg = _paginate(rows, page)
        return {
            "kpis": {
                "total_sessions": len(rows),
                "completed": completed_cnt,
                "attendance_pct": round((completed_cnt / max(1, len(rows))) * 100),
                "scheduled": sched_cnt,
                "cancelled": canc_cnt,
                "no_show": noshow_cnt,
                "session_value_delivered": round(val_delivered, 2),
                "panchakarma_billing_volume": round(pk_vol, 2),
            },
            **pg,
        }

    # tab == "discounts"
    invs = (
        db.query(Invoice)
        .options(joinedload(Invoice.patient), joinedload(Invoice.doctor))
        .filter(Invoice.discount_amount > 0)
        .order_by(Invoice.discount_amount.desc())
        .all()
    )
    if start_dt and end_dt:
        invs = [i for i in invs if start_dt <= i.invoice_date <= end_dt]
    if doctor_id != "all":
        invs = [i for i in invs if i.doctor_id == doctor_id]
    if q:
        invs = [
            i for i in invs
            if q in i.invoice_no.lower() or (i.patient and q in i.patient.full_name.lower())
        ]
    rows = [
        {
            "invoice_id": i.id,
            "invoice_no": i.invoice_no,
            "date": i.invoice_date.strftime("%d %b %Y"),
            "patient_name": i.patient.full_name if i.patient else "",
            "doctor_name": i.doctor.name if i.doctor else "Direct Walk-in",
            "subtotal": i.subtotal,
            "discount": i.discount_amount,
            "effective_pct": round((i.discount_amount / max(1.0, i.subtotal)) * 100),
            "net_payable": i.net_amount,
        }
        for i in invs
    ]
    pg = _paginate(rows, page)
    gross_disc = sum(r["subtotal"] for r in rows)
    tot_conc = sum(r["discount"] for r in rows)
    return {
        "kpis": {
            "total_concessions": round(tot_conc, 2),
            "discounted_bills": len(rows),
            "avg_discount": round(tot_conc / max(1, len(rows)), 2),
            "discount_rate_pct": round((tot_conc / max(1.0, gross_disc)) * 100),
            "gross_before_disc": round(gross_disc, 2),
            "net_realized": round(sum(r["net_payable"] for r in rows), 2),
        },
        **pg,
    }


@router.get("/filter-options")
def get_report_filter_options(db: Session = Depends(get_db)):
    doctors = db.query(Doctor).order_by(Doctor.name.asc()).all()
    specializations = sorted({d.specialization.strip() for d in doctors if d.specialization and d.specialization.strip()})

    test_cats = {
        r[0].strip()
        for r in db.query(PathologyTest.category).distinct().all()
        if r[0] and r[0].strip()
    }
    item_cats = {
        r[0].strip()
        for r in db.query(InvoiceItem.category)
        .filter(InvoiceItem.item_type.in_(["pathology_test", "pathology_package"]))
        .distinct()
        .all()
        if r[0] and r[0].strip()
    }
    if db.query(PathologyPackage).count() > 0:
        item_cats.add("Health Package")
    pathology_categories = sorted(test_cats | item_cats)

    therapists = sorted({
        r[0].strip()
        for r in db.query(PhysioSession.therapist_name).distinct().all()
        if r[0] and r[0].strip()
    })
    panchakarma_therapists = sorted({
        r[0].strip()
        for r in db.query(PanchakarmaSession.therapist_name).distinct().all()
        if r[0] and r[0].strip()
    })
    session_statuses = sorted({
        r[0].strip().title()
        for r in db.query(PhysioSession.status).distinct().all()
        if r[0] and r[0].strip()
    })
    payment_modes = [
        m.name
        for m in db.query(PaymentMode).order_by(PaymentMode.sort_order.asc(), PaymentMode.id.asc()).all()
    ]
    invoice_statuses = sorted({
        r[0].strip()
        for r in db.query(Invoice.status).distinct().all()
        if r[0] and r[0].strip()
    })

    return {
        "doctors": [{"id": d.id, "name": d.name, "specialization": d.specialization} for d in doctors],
        "specializations": specializations,
        "pathology_categories": pathology_categories,
        "therapists": therapists,
        "panchakarma_therapists": panchakarma_therapists,
        "session_statuses": session_statuses or ["Completed", "Scheduled", "Cancelled", "No Show"],
        "payment_modes": payment_modes,
        "invoice_statuses": invoice_statuses or ["PAID", "PARTIAL", "UNPAID"],
        "counters": [
            {"id": c.id, "code": c.code, "name": c.name, "initials": c.initials}
            for c in db.query(Counter).order_by(Counter.is_default.desc(), Counter.id.asc()).all()
        ],
    }


@router.get("/{tab}")
def get_report(
    tab: str,
    period: str = Query("this_month"),
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    search: str = Query(""),
    doctor_id: str = Query("all"),
    status: str = Query("all"),
    service_type: str = Query("all"),
    mode: str = Query("all"),
    specialization: str = Query("all"),
    category: str = Query("all"),
    therapist: str = Query("all"),
    counter_id: str = Query("all"),
    page: int = Query(1),
    db: Session = Depends(get_db),
):
    res = _compute_report(
        tab, period, from_date, to_date, search, doctor_id, status,
        service_type, mode, specialization, category, therapist, page, db, counter_id=counter_id
    )
    res.pop("all_items", None)
    return res


_EXCEL_TAB_TITLES = {
    "sales": "Sales & Billing Report",
    "collection": "Payment Collection Report",
    "payment-modes": "Payment Mode & Channel Distribution Report",
    "outstanding": "Outstanding Receivables Report",
    "doctors": "Doctor Referral Performance Report",
    "patients": "Patient Activity & Demographics Report",
    "pathology": "Pathology Service & Package Sales Report",
    "physiotherapy": "Physiotherapy & Rehabilitation Report",
    "panchakarma": "Panchakarma & Ayurvedic Care Report",
    "discounts": "Discounts & Concessions Audit Report",
}

_EXCEL_SCHEMAS = {
    "sales": [
        {"key": "invoice_no", "header": "Invoice #", "kind": "text", "align": "left"},
        {"key": "date", "header": "Date", "kind": "date", "align": "center"},
        {"key": "time", "header": "Time", "kind": "time", "align": "center"},
        {"key": "patient_name", "header": "Patient Name", "kind": "text", "align": "left"},
        {"key": "patient_mobile", "header": "Mobile", "kind": "text", "align": "center"},
        {"key": "department", "header": "Department", "kind": "text", "align": "center"},
        {"key": "doctor_name", "header": "Referring Doctor", "kind": "text", "align": "left"},
        {"key": "services_summary", "header": "Services Summary", "kind": "wrap", "align": "left", "max_w": 40},
        {"key": "subtotal", "header": "Subtotal (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "discount", "header": "Discount (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "net_amount", "header": "Net Amount (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "paid", "header": "Paid (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "due", "header": "Due (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "status", "header": "Status", "kind": "status", "align": "center"},
    ],
    "collection": [
        {"key": "receipt_no", "header": "Receipt #", "kind": "text", "align": "left"},
        {"key": "date", "header": "Date", "kind": "date", "align": "center"},
        {"key": "time", "header": "Time", "kind": "time", "align": "center"},
        {"key": "patient_name", "header": "Patient Name", "kind": "text", "align": "left"},
        {"key": "patient_mobile", "header": "Mobile", "kind": "text", "align": "center"},
        {"key": "invoice_no", "header": "Invoice #", "kind": "text", "align": "left"},
        {"key": "mode", "header": "Payment Mode", "kind": "text", "align": "center"},
        {"key": "amount", "header": "Amount Collected (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "reference_id", "header": "Txn Reference", "kind": "text", "align": "left"},
        {"key": "received_by", "header": "Received By", "kind": "text", "align": "left"},
    ],
    "payment-modes": [
        {"key": "receipt_no", "header": "Receipt #", "kind": "text", "align": "left"},
        {"key": "date", "header": "Date", "kind": "date", "align": "center"},
        {"key": "time", "header": "Time", "kind": "time", "align": "center"},
        {"key": "patient_name", "header": "Patient Name", "kind": "text", "align": "left"},
        {"key": "patient_mobile", "header": "Mobile", "kind": "text", "align": "center"},
        {"key": "invoice_no", "header": "Invoice #", "kind": "text", "align": "left"},
        {"key": "mode", "header": "Payment Mode", "kind": "text", "align": "center"},
        {"key": "amount", "header": "Amount Collected (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "reference_id", "header": "Reference / Auth Code", "kind": "text", "align": "left"},
    ],
    "outstanding": [
        {"key": "patient_code", "header": "Patient ID", "kind": "text", "align": "center"},
        {"key": "patient_name", "header": "Patient Name", "kind": "text", "align": "left"},
        {"key": "patient_mobile", "header": "Mobile", "kind": "text", "align": "center"},
        {"key": "invoice_no", "header": "Invoice #", "kind": "text", "align": "left"},
        {"key": "invoice_date", "header": "Invoice Date", "kind": "date", "align": "center"},
        {"key": "doctor_name", "header": "Referring Doctor", "kind": "text", "align": "left"},
        {"key": "total", "header": "Total (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "paid", "header": "Paid (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "due", "header": "Outstanding Due (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "status", "header": "Status", "kind": "status", "align": "center"},
        {"key": "last_payment", "header": "Last Payment", "kind": "text", "align": "left"},
    ],
    "doctors": [
        {"key": "name", "header": "Doctor Name", "kind": "text", "align": "left"},
        {"key": "clinic", "header": "Clinic / Hospital", "kind": "wrap", "align": "left", "max_w": 30},
        {"key": "specialization", "header": "Specialization", "kind": "text", "align": "left"},
        {"key": "patients", "header": "Patients", "kind": "int", "align": "center", "sum": True},
        {"key": "bills", "header": "Bills", "kind": "int", "align": "center", "sum": True},
        {"key": "gross", "header": "Gross Billing (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "discount", "header": "Discount (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "net", "header": "Net Billing (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "collected", "header": "Collected (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "outstanding", "header": "Outstanding (₹)", "kind": "currency", "align": "right", "sum": True},
    ],
    "patients": [
        {"key": "patient_code", "header": "Patient ID", "kind": "text", "align": "center"},
        {"key": "name", "header": "Patient Name", "kind": "text", "align": "left"},
        {"key": "age", "header": "Age", "kind": "int", "align": "center"},
        {"key": "gender", "header": "Gender", "kind": "text", "align": "center"},
        {"key": "mobile", "header": "Mobile", "kind": "text", "align": "center"},
        {"key": "doctor", "header": "Referral Doctor", "kind": "text", "align": "left"},
        {"key": "visits", "header": "Visits", "kind": "int", "align": "center", "sum": True},
        {"key": "pathology", "header": "Pathology", "kind": "int", "align": "center", "sum": True},
        {"key": "physio", "header": "Physio", "kind": "int", "align": "center", "sum": True},
        {"key": "panchakarma", "header": "Panchakarma", "kind": "int", "align": "center", "sum": True},
        {"key": "total_billed", "header": "Total Billed (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "paid", "header": "Paid (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "due", "header": "Due (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "last_visit", "header": "Last Visit", "kind": "date", "align": "center"},
    ],
    "pathology": [
        {"key": "code", "header": "Code", "kind": "text", "align": "center"},
        {"key": "name", "header": "Test / Package Name", "kind": "wrap", "align": "left", "max_w": 36},
        {"key": "category", "header": "Category", "kind": "text", "align": "left"},
        {"key": "type", "header": "Type", "kind": "text", "align": "center"},
        {"key": "qty", "header": "Qty Sold", "kind": "int", "align": "center", "sum": True},
        {"key": "gross", "header": "Gross Amount (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "discount", "header": "Discount (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "net", "header": "Net Revenue (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "collected", "header": "Collected (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "due", "header": "Due (₹)", "kind": "currency", "align": "right", "sum": True},
    ],
    "physiotherapy": [
        {"key": "patient_name", "header": "Patient Name", "kind": "text", "align": "left"},
        {"key": "patient_mobile", "header": "Mobile", "kind": "text", "align": "center"},
        {"key": "protocol", "header": "Therapy / Package Protocol", "kind": "wrap", "align": "left", "max_w": 34},
        {"key": "session_info", "header": "Session Info", "kind": "text", "align": "left"},
        {"key": "session_short", "header": "Session #", "kind": "text", "align": "center"},
        {"key": "therapist", "header": "Therapist", "kind": "text", "align": "left"},
        {"key": "date", "header": "Date", "kind": "date", "align": "center"},
        {"key": "time", "header": "Time", "kind": "time", "align": "center"},
        {"key": "status", "header": "Status", "kind": "status", "align": "center"},
        {"key": "value", "header": "Session Value (₹)", "kind": "currency", "align": "right", "sum": True},
    ],
    "panchakarma": [
        {"key": "patient_name", "header": "Patient Name", "kind": "text", "align": "left"},
        {"key": "patient_mobile", "header": "Mobile", "kind": "text", "align": "center"},
        {"key": "protocol", "header": "Therapy / Package Protocol", "kind": "wrap", "align": "left", "max_w": 34},
        {"key": "session_info", "header": "Session Info", "kind": "text", "align": "left"},
        {"key": "session_short", "header": "Session #", "kind": "text", "align": "center"},
        {"key": "therapist", "header": "Vaidya / Therapist", "kind": "text", "align": "left"},
        {"key": "date", "header": "Date", "kind": "date", "align": "center"},
        {"key": "time", "header": "Time", "kind": "time", "align": "center"},
        {"key": "status", "header": "Status", "kind": "status", "align": "center"},
        {"key": "value", "header": "Session Value (₹)", "kind": "currency", "align": "right", "sum": True},
    ],
    "discounts": [
        {"key": "invoice_no", "header": "Invoice #", "kind": "text", "align": "left"},
        {"key": "date", "header": "Date", "kind": "date", "align": "center"},
        {"key": "patient_name", "header": "Patient Name", "kind": "text", "align": "left"},
        {"key": "doctor_name", "header": "Doctor Referral", "kind": "text", "align": "left"},
        {"key": "subtotal", "header": "Subtotal Gross (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "discount", "header": "Discount Given (₹)", "kind": "currency", "align": "right", "sum": True},
        {"key": "effective_pct", "header": "Effective %", "kind": "pct", "align": "center"},
        {"key": "net_payable", "header": "Net Payable (₹)", "kind": "currency", "align": "right", "sum": True},
    ],
}


def _safe_excel_cell(val, kind: str):
    if val is None:
        return 0.0 if kind in ("currency", "pct") else (0 if kind == "int" else "")
    if kind == "currency":
        try:
            f = float(val)
            return 0.0 if math.isnan(f) or math.isinf(f) else round(f, 2)
        except (TypeError, ValueError):
            return 0.0
    if kind == "int":
        try:
            return int(round(float(val)))
        except (TypeError, ValueError):
            return 0
    if kind == "pct":
        try:
            f = float(val)
            return 0.0 if math.isnan(f) or math.isinf(f) else round(f, 1)
        except (TypeError, ValueError):
            return 0.0
    return str(val).strip() if str(val).strip() not in ("None", "nan", "NaN", "undefined") else ""


def _format_period_label(period: str, from_date: Optional[str], to_date: Optional[str]) -> str:
    if period == "custom" and from_date and to_date:
        return f"Custom ({from_date} to {to_date})"
    return (period or "this_month").replace("_", " ").title()


class TableColumnSpec(BaseModel):
    key: str
    header: str
    kind: str = "text"
    align: str = "left"
    sum: bool = False
    wide: bool = False


class ExportExcelTablePayload(BaseModel):
    title: str
    filter_summary: str = ""
    filename: str = "alfacare_export.xlsx"
    columns: list[TableColumnSpec]
    rows: list[dict[str, Any]] = []


def _require_export_enabled(db: Session) -> ClinicSetting | None:
    clinic = db.query(ClinicSetting).order_by(ClinicSetting.id.asc()).first()
    if clinic is not None and not bool(getattr(clinic, "enable_export_options", True)):
        raise HTTPException(
            status_code=403,
            detail="Excel & Export actions are currently disabled in Settings.",
        )
    return clinic


def _build_styled_excel_bytes(
    *,
    company_name: str,
    report_title: str,
    filter_parts: list[str],
    schema: list[dict],
    rows: list[dict],
    sheet_title: str,
) -> io.BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = (sheet_title or "Report")[:31].replace("/", "-").replace(":", "-")
    ws.views.sheetView[0].showGridLines = True

    num_cols = max(1, len(schema))
    last_col_letter = get_column_letter(num_cols)

    brand_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    sub_fill = PatternFill(start_color="F0FDFA", end_color="F0FDFA", fill_type="solid")
    head_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    white_fill = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")
    total_fill = PatternFill(start_color="CCFBF1", end_color="CCFBF1", fill_type="solid")

    thin_side = Side(border_style="thin", color="CBD5E1")
    head_side = Side(border_style="thin", color="334155")
    top_total_side = Side(border_style="thin", color="0F766E")
    double_bottom_side = Side(border_style="double", color="0F766E")

    data_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
    head_border = Border(left=head_side, right=head_side, top=head_side, bottom=head_side)
    total_border = Border(left=thin_side, right=thin_side, top=top_total_side, bottom=double_bottom_side)

    company_font = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
    sub_font = Font(name="Calibri", size=10, bold=True, color="134E4A")
    head_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    data_font = Font(name="Calibri", size=10, bold=False, color="0F172A")
    bold_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    total_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    empty_font = Font(name="Calibri", size=10, italic=True, color="64748B")

    status_fonts = {
        "PAID": Font(name="Calibri", size=10, bold=True, color="047857"),
        "COMPLETED": Font(name="Calibri", size=10, bold=True, color="047857"),
        "ACTIVE": Font(name="Calibri", size=10, bold=True, color="047857"),
        "READY": Font(name="Calibri", size=10, bold=True, color="047857"),
        "PARTIAL": Font(name="Calibri", size=10, bold=True, color="B45309"),
        "PROCESSING": Font(name="Calibri", size=10, bold=True, color="B45309"),
        "SCHEDULED": Font(name="Calibri", size=10, bold=True, color="1D4ED8"),
        "SAMPLE COLLECTED": Font(name="Calibri", size=10, bold=True, color="1D4ED8"),
        "UNPAID": Font(name="Calibri", size=10, bold=True, color="BE123C"),
        "CANCELLED": Font(name="Calibri", size=10, bold=True, color="BE123C"),
        "NO SHOW": Font(name="Calibri", size=10, bold=True, color="BE123C"),
        "DISABLED": Font(name="Calibri", size=10, bold=True, color="BE123C"),
    }

    ws.merge_cells(f"A1:{last_col_letter}1")
    ws["A1"] = f"{company_name}  —  {report_title}"
    ws["A1"].font = company_font
    ws["A1"].fill = brand_fill
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 30

    ws.merge_cells(f"A2:{last_col_letter}2")
    ws["A2"] = "   |   ".join(filter_parts)
    ws["A2"].font = sub_font
    ws["A2"].fill = sub_fill
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1, wrap_text=True)
    ws.row_dimensions[2].height = 22

    col_widths = []
    for c_idx, col in enumerate(schema, start=1):
        cell = ws.cell(row=3, column=c_idx, value=col["header"])
        cell.font = head_font
        cell.fill = head_fill
        cell.border = head_border
        cell.alignment = Alignment(
            horizontal=col.get("align", "left"),
            vertical="center",
            wrap_text=True,
        )
        col_widths.append(max(len(col["header"]) + 4, 11))
    ws.row_dimensions[3].height = 26

    parsed_rows = []
    for r in rows:
        parsed_row = []
        for c_idx, col in enumerate(schema):
            val = _safe_excel_cell(r.get(col["key"]), col.get("kind", "text"))
            parsed_row.append(val)
            kind = col.get("kind", "text")
            if kind == "currency":
                disp_len = len(f"₹{val:,.2f}") + 3
            elif kind == "int":
                disp_len = len(f"{val:,}") + 3
            elif kind == "pct":
                disp_len = len(f"{val}%") + 3
            else:
                disp_len = min(len(str(val)), col.get("max_w", 36)) + 3
            max_cap = col.get("max_w", 38)
            col_widths[c_idx] = min(max_cap, max(col_widths[c_idx], disp_len))
        parsed_rows.append(parsed_row)

    if parsed_rows:
        for idx, parsed_row in enumerate(parsed_rows):
            r_num = 4 + idx
            row_fill = zebra_fill if idx % 2 == 1 else white_fill
            max_lines = 1
            for c_idx, (col, val) in enumerate(zip(schema, parsed_row), start=1):
                cell = ws.cell(row=r_num, column=c_idx, value=val)
                cell.fill = row_fill
                cell.border = data_border
                kind = col.get("kind", "text")
                is_wrap = kind == "wrap" or bool(col.get("wide"))
                cell.alignment = Alignment(
                    horizontal=col.get("align", "left"),
                    vertical="center",
                    wrap_text=is_wrap,
                )
                if kind == "currency":
                    cell.number_format = '"₹"#,##0.00'
                    cell.font = bold_font if col["key"] in ("net_amount", "net", "due", "outstanding", "amount", "paid", "collected", "total_billed", "net_payable", "due_amount", "paid_amount", "total_billing") else data_font
                elif kind == "int":
                    cell.number_format = "#,##0"
                    cell.font = data_font
                elif kind == "pct":
                    cell.number_format = '0"%"'
                    cell.font = data_font
                elif kind == "status":
                    st_upper = str(val).upper()
                    cell.font = status_fonts.get(st_upper, bold_font)
                else:
                    cell.font = bold_font if c_idx == 1 else data_font

                if is_wrap and isinstance(val, str) and val:
                    eff_w = max(12, col_widths[c_idx - 1] - 2)
                    line_count = sum(max(1, math.ceil(len(part) / eff_w)) for part in val.splitlines())
                    max_lines = max(max_lines, line_count)

            ws.row_dimensions[r_num].height = max(21, min(96, max_lines * 14 + 7))

        last_data_row = 3 + len(parsed_rows)
        has_sums = any(col.get("sum") for col in schema)
        if has_sums:
            tot_row = last_data_row + 1
            for c_idx, col in enumerate(schema, start=1):
                cell = ws.cell(row=tot_row, column=c_idx)
                cell.fill = total_fill
                cell.border = total_border
                cell.font = total_font
                cell.alignment = Alignment(horizontal=col.get("align", "left"), vertical="center")
                if c_idx == 1:
                    cell.value = f"TOTAL ({len(parsed_rows)} Records)"
                    cell.alignment = Alignment(horizontal="left", vertical="center")
                elif col.get("sum"):
                    kind = col.get("kind", "text")
                    if kind == "currency":
                        total_val = round(sum(float(pr[c_idx - 1] or 0) for pr in parsed_rows), 2)
                        cell.value = total_val
                        cell.number_format = '"₹"#,##0.00'
                        col_widths[c_idx - 1] = min(38, max(col_widths[c_idx - 1], len(f"₹{total_val:,.2f}") + 4))
                    elif kind == "int":
                        total_val = int(sum(int(pr[c_idx - 1] or 0) for pr in parsed_rows))
                        cell.value = total_val
                        cell.number_format = "#,##0"
                        col_widths[c_idx - 1] = min(38, max(col_widths[c_idx - 1], len(f"{total_val:,}") + 4))
                else:
                    cell.value = ""
            col_widths[0] = max(col_widths[0], len(f"TOTAL ({len(parsed_rows)} Records)") + 3)
            ws.row_dimensions[tot_row].height = 24

        ws.auto_filter.ref = f"A3:{last_col_letter}{last_data_row}"
    else:
        ws.merge_cells(f"A4:{last_col_letter}4")
        empty_cell = ws["A4"]
        empty_cell.value = "No records found matching the selected period or filters."
        empty_cell.font = empty_font
        empty_cell.fill = white_fill
        empty_cell.alignment = Alignment(horizontal="center", vertical="center")
        for c_idx in range(1, num_cols + 1):
            ws.cell(row=4, column=c_idx).border = data_border
        ws.row_dimensions[4].height = 28

    for c_idx, width in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(c_idx)].width = width

    ws.freeze_panes = "A4"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE if num_cols >= 7 else ws.ORIENTATION_PORTRAIT
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


@router.post("/export-excel-table")
def export_generic_table_excel(
    payload: ExportExcelTablePayload,
    db: Session = Depends(get_db),
):
    clinic = _require_export_enabled(db)
    company_name = (clinic.clinic_name if clinic and clinic.clinic_name else "Alfa Care Pathology & Physiotherapy").strip()
    schema = [c.model_dump() for c in payload.columns] or [{"key": "info", "header": "Record", "kind": "text", "align": "left"}]
    filter_parts = [payload.filter_summary] if payload.filter_summary else []
    filter_parts.append(f"Records: {len(payload.rows)}")
    filter_parts.append(f"Generated: {datetime.now().strftime('%d %b %Y, %I:%M %p')}")

    buf = _build_styled_excel_bytes(
        company_name=company_name,
        report_title=payload.title or "Table Export",
        filter_parts=filter_parts,
        schema=schema,
        rows=payload.rows,
        sheet_title=payload.title or "Export",
    )
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", payload.filename or "alfacare_export.xlsx")
    if not safe_name.endswith(".xlsx"):
        safe_name += ".xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )


@router.get("/{tab}/export-excel")
def export_report_excel(
    tab: str,
    period: str = Query("this_month"),
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    search: str = Query(""),
    doctor_id: str = Query("all"),
    status: str = Query("all"),
    service_type: str = Query("all"),
    mode: str = Query("all"),
    specialization: str = Query("all"),
    category: str = Query("all"),
    therapist: str = Query("all"),
    counter_id: str = Query("all"),
    db: Session = Depends(get_db),
):
    clinic = _require_export_enabled(db)
    res = _compute_report(
        tab, period, from_date, to_date, search, doctor_id, status,
        service_type, mode, specialization, category, therapist, 1, db, counter_id=counter_id
    )
    rows = res.get("all_items", [])
    schema = _EXCEL_SCHEMAS.get(tab)
    if not schema and rows:
        schema = [
            {"key": k, "header": k.replace("_", " ").title(), "kind": "text", "align": "left"}
            for k in rows[0].keys()
        ]
    elif not schema:
        schema = [{"key": "info", "header": "Report Status", "kind": "text", "align": "left"}]

    company_name = (clinic.clinic_name if clinic and clinic.clinic_name else "Alfa Care Pathology & Physiotherapy").strip()
    report_title = _EXCEL_TAB_TITLES.get(tab, f"{tab.replace('-', ' ').title()} Report")

    filter_parts = [f"Period: {_format_period_label(period, from_date, to_date)}"]
    if doctor_id != "all":
        doc_obj = db.query(Doctor).filter(Doctor.id == doctor_id).first()
        filter_parts.append(f"Doctor: {doc_obj.name if doc_obj else doctor_id}")
    if status != "all":
        filter_parts.append(f"Status: {status}")
    if service_type != "all":
        filter_parts.append(f"Service: {service_type.replace('_', ' ').title()}")
    if mode != "all":
        filter_parts.append(f"Mode: {mode}")
    if specialization != "all":
        filter_parts.append(f"Specialty: {specialization}")
    if category != "all":
        filter_parts.append(f"Category: {category}")
    if therapist != "all":
        filter_parts.append(f"Therapist: {therapist}")
    if (search or "").strip():
        filter_parts.append(f'Search: "{search.strip()}"')
    filter_parts.append(f"Records: {len(rows)}")
    filter_parts.append(f"Generated: {datetime.now().strftime('%d %b %Y, %I:%M %p')}")

    buf = _build_styled_excel_bytes(
        company_name=company_name,
        report_title=report_title,
        filter_parts=filter_parts,
        schema=schema,
        rows=rows,
        sheet_title=report_title,
    )
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="alfacare_{tab}_report.xlsx"'},
    )
