from datetime import date, datetime, timedelta
from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import func
from app.core.database import get_db
from app.models.models import (
    Patient,
    Doctor,
    Invoice,
    InvoiceItem,
    Payment,
    LabOrder,
    PathologyPackage,
    PathologyTest,
    PhysioSession,
    PhysioPackage,
    PhysioTherapy,
    PanchakarmaSession,
    PanchakarmaPackage,
    PanchakarmaTreatment,
    PaymentMode,
)
from app.services.billing_service import resolve_date_range

router = APIRouter(prefix="/api", tags=["dashboard"])


@router.get("/dashboard")
def get_dashboard(
    date_range: str = Query("today", alias="range"),
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    chart_range: str = Query("7d"),
    db: Session = Depends(get_db),
):
    start_dt, end_dt = resolve_date_range(date_range, from_date, to_date)
    today = date.today()

    inv_q = db.query(Invoice).options(joinedload(Invoice.items), joinedload(Invoice.patient))
    pay_q = db.query(Payment).options(joinedload(Payment.patient))
    ord_q = db.query(LabOrder)
    sess_q = db.query(PhysioSession)
    pk_sess_q = db.query(PanchakarmaSession)

    if start_dt and end_dt:
        inv_q = inv_q.filter(Invoice.invoice_date >= start_dt, Invoice.invoice_date <= end_dt)
        pay_q = pay_q.filter(Payment.paid_at >= start_dt, Payment.paid_at <= end_dt)
        ord_q = ord_q.filter(LabOrder.order_date >= start_dt, LabOrder.order_date <= end_dt)
        sess_q = sess_q.filter(PhysioSession.scheduled_at >= start_dt, PhysioSession.scheduled_at <= end_dt)
        pk_sess_q = pk_sess_q.filter(PanchakarmaSession.scheduled_at >= start_dt, PanchakarmaSession.scheduled_at <= end_dt)

    invoices = inv_q.all()
    payments = pay_q.all()
    orders_count = ord_q.count()
    sessions_count = sess_q.count()
    pk_sessions_count = pk_sess_q.count()

    bills_count = len(invoices)
    bills_total = sum(i.net_amount for i in invoices)
    collection_total = sum(p.amount for p in payments)

    # Global pending invoices/outstanding across counter
    all_pending_invs = (
        db.query(Invoice)
        .options(joinedload(Invoice.patient))
        .filter(Invoice.due_amount > 0)
        .order_by(Invoice.invoice_date.desc())
        .all()
    )
    outstanding_total = sum(i.due_amount for i in all_pending_invs)
    outstanding_count = len(all_pending_invs)

    # Distinct patients in period or total active if today
    patient_ids_in_period = {i.patient_id for i in invoices}
    patients_kpi = len(patient_ids_in_period) if invoices else db.query(Patient).count()

    # Revenue by service breakdown (for filtered invoices)
    svc_map = {
        "pathology_test": 0.0,
        "pathology_package": 0.0,
        "physio_therapy": 0.0,
        "physio_package": 0.0,
        "panchakarma_treatment": 0.0,
        "panchakarma_package": 0.0,
    }
    for inv in invoices:
        for item in inv.items:
            if item.item_type in svc_map:
                svc_map[item.item_type] += item.line_total
    svc_gross_sum = sum(svc_map.values()) or 1.0
    revenue_by_service = [
        {"key": "pathology_test", "label": "Pathology Tests", "amount": svc_map["pathology_test"], "pct": round((svc_map["pathology_test"] / svc_gross_sum) * 100), "color": "#10b981"},
        {"key": "pathology_package", "label": "Pathology Packages", "amount": svc_map["pathology_package"], "pct": round((svc_map["pathology_package"] / svc_gross_sum) * 100), "color": "#22c55e"},
        {"key": "physio_therapy", "label": "Physiotherapy Modalities", "amount": svc_map["physio_therapy"], "pct": round((svc_map["physio_therapy"] / svc_gross_sum) * 100), "color": "#6366f1"},
        {"key": "physio_package", "label": "Physiotherapy Packages", "amount": svc_map["physio_package"], "pct": round((svc_map["physio_package"] / svc_gross_sum) * 100), "color": "#06b6d4"},
        {"key": "panchakarma_treatment", "label": "Panchakarma Treatments", "amount": svc_map["panchakarma_treatment"], "pct": round((svc_map["panchakarma_treatment"] / svc_gross_sum) * 100), "color": "#f59e0b"},
        {"key": "panchakarma_package", "label": "Panchakarma Packages", "amount": svc_map["panchakarma_package"], "pct": round((svc_map["panchakarma_package"] / svc_gross_sum) * 100), "color": "#ec4899"},
    ]

    # Dynamic Payment mode breakdown from PaymentMode master
    master_modes = db.query(PaymentMode).order_by(PaymentMode.sort_order.asc(), PaymentMode.id.asc()).all()
    mode_totals = {m.name: 0.0 for m in master_modes}
    mode_colors = {m.name: m.color_hex for m in master_modes}
    for p in payments:
        mode_totals[p.mode] = mode_totals.get(p.mode, 0.0) + p.amount
        if p.mode not in mode_colors:
            mode_colors[p.mode] = "#64748b"
    pay_sum = sum(mode_totals.values()) or 1.0
    payment_modes = [
        {
            "mode": name,
            "amount": amt,
            "pct": round((amt / pay_sum) * 100),
            "dot": mode_colors.get(name, "#64748b"),
        }
        for name, amt in mode_totals.items()
    ]

    # Collection Overview Chart (7d / 30d / 3m)
    all_payments = db.query(Payment).all()
    chart_bars = []
    if chart_range == "30d":
        for w in range(4, 0, -1):
            w_end = today - timedelta(days=(w - 1) * 7)
            w_start = w_end - timedelta(days=6)
            amt = sum(p.amount for p in all_payments if w_start <= p.paid_at.date() <= w_end)
            chart_bars.append({"label": f"Week {5 - w}", "fullLabel": f"Week {5 - w} ({w_start.strftime('%d %b')}-{w_end.strftime('%d %b')})", "amount": amt})
        chart_total = sum(b["amount"] for b in chart_bars)
        chart_avg = round(chart_total / 30, 2)
    elif chart_range == "3m":
        for m_offset in range(2, -1, -1):
            ref_m = (today.month - 1 - m_offset) % 12 + 1
            ref_y = today.year + ((today.month - 1 - m_offset) // 12)
            amt = sum(p.amount for p in all_payments if p.paid_at.year == ref_y and p.paid_at.month == ref_m)
            lbl = date(ref_y, ref_m, 1).strftime("%B")
            chart_bars.append({"label": lbl, "fullLabel": date(ref_y, ref_m, 1).strftime("%B %Y"), "amount": amt})
        chart_total = sum(b["amount"] for b in chart_bars)
        chart_avg = round(chart_total / 3, 2)
    else:
        for d_off in range(6, -1, -1):
            d = today - timedelta(days=d_off)
            amt = sum(p.amount for p in all_payments if p.paid_at.date() == d)
            chart_bars.append({"label": str(d.day), "fullLabel": d.strftime("%d %b"), "amount": amt})
        chart_total = sum(b["amount"] for b in chart_bars)
        chart_avg = round(chart_total / 7, 2)

    highest_bar = max(chart_bars, key=lambda b: b["amount"]) if chart_bars else {"fullLabel": "-", "amount": 0}

    # Recent transactions (top 5)
    recent_txns = (
        db.query(Payment)
        .options(joinedload(Payment.patient))
        .order_by(Payment.paid_at.desc(), Payment.id.desc())
        .limit(5)
        .all()
    )

    # Today's Physio Sessions (top 5)
    today_sessions = (
        db.query(PhysioSession)
        .options(joinedload(PhysioSession.patient))
        .order_by(PhysioSession.scheduled_at.asc())
        .limit(5)
        .all()
    )
    scheduled_badge = db.query(PhysioSession).filter(PhysioSession.status == "SCHEDULED").count()
    total_sessions_count = db.query(PhysioSession).count()
    physio_packages_count = db.query(PhysioPackage).count()
    physio_therapies_count = db.query(PhysioTherapy).count()
    panchakarma_sessions_count = db.query(PanchakarmaSession).count()
    panchakarma_packages_count = db.query(PanchakarmaPackage).count()
    panchakarma_treatments_count = db.query(PanchakarmaTreatment).count()
    panchakarma_scheduled_badge = db.query(PanchakarmaSession).filter(PanchakarmaSession.status == "SCHEDULED").count()
    lab_orders_count = db.query(LabOrder).count()
    pathology_packages_count = db.query(PathologyPackage).count()
    pathology_tests_count = db.query(PathologyTest).count()

    # Top Referring Doctors (top 4)
    doctors = db.query(Doctor).all()
    top_doctors = []
    for doc in doctors:
        d_invs = db.query(Invoice).filter(Invoice.doctor_id == doc.id).all()
        d_patients = db.query(Patient).filter(Patient.referred_by_doctor_id == doc.id).count()
        billing = sum(i.net_amount for i in d_invs)
        collected = sum(i.paid_amount for i in d_invs)
        top_doctors.append({
            "id": doc.id,
            "name": doc.name,
            "specialization": doc.specialization,
            "patients": d_patients + len({i.patient_id for i in d_invs}),
            "billing": billing,
            "collected": collected,
        })
    top_doctors.sort(key=lambda x: x["billing"], reverse=True)

    return {
        "today_label": today.strftime("%d %b"),
        "yesterday_label": (today - timedelta(days=1)).strftime("%d %b"),
        "kpis": {
            "patients": patients_kpi,
            "bills_count": bills_count,
            "bills_total": bills_total,
            "collection_total": collection_total,
            "outstanding_total": outstanding_total,
            "outstanding_count": outstanding_count,
            "pathology_orders": orders_count,
            "physio_sessions": sessions_count,
            "scheduled_badge": scheduled_badge,
            "total_sessions_count": total_sessions_count,
            "physio_packages_count": physio_packages_count,
            "physio_therapies_count": physio_therapies_count,
            "lab_orders_count": lab_orders_count,
            "pathology_packages_count": pathology_packages_count,
            "pathology_tests_count": pathology_tests_count,
            "panchakarma_sessions": pk_sessions_count,
            "panchakarma_scheduled_badge": panchakarma_scheduled_badge,
            "panchakarma_sessions_count": panchakarma_sessions_count,
            "panchakarma_packages_count": panchakarma_packages_count,
            "panchakarma_treatments_count": panchakarma_treatments_count,
        },
        "chart": {
            "range": chart_range,
            "total": chart_total,
            "average": chart_avg,
            "highest_day": highest_bar["fullLabel"],
            "bars": chart_bars,
        },
        "revenue_by_service": {
            "total": bills_total,
            "items": revenue_by_service,
        },
        "payment_modes": {
            "total": collection_total,
            "items": payment_modes,
        },
        "recent_transactions": [
            {
                "id": t.id,
                "receipt_no": t.receipt_no,
                "invoice_id": t.invoice_id,
                "patient_name": t.patient.full_name if t.patient else "",
                "amount": t.amount,
                "mode": t.mode,
                "time": t.paid_at.strftime("%I:%M %p"),
            }
            for t in recent_txns
        ],
        "outstanding_payments": [
            {
                "invoice_id": inv.id,
                "invoice_no": inv.invoice_no,
                "patient_id": inv.patient_id,
                "patient_name": inv.patient.full_name if inv.patient else "",
                "patient_code": inv.patient.patient_code if inv.patient else "",
                "patient_mobile": inv.patient.mobile if inv.patient else "",
                "total": inv.net_amount,
                "paid": inv.paid_amount,
                "due": inv.due_amount,
            }
            for inv in all_pending_invs[:5]
        ],
        "todays_sessions": [
            {
                "id": s.id,
                "patient_name": s.patient.full_name if s.patient else "",
                "therapist": s.therapist_name,
                "time": s.scheduled_at.strftime("%I:%M %p"),
                "status": s.status,
            }
            for s in today_sessions
        ],
        "top_doctors": top_doctors[:4],
    }


@router.get("/search")
def global_search(q: str = Query(""), db: Session = Depends(get_db)):
    term = (q or "").strip().lower()
    patients = db.query(Patient).order_by(Patient.id.asc()).all()
    doctors = db.query(Doctor).order_by(Doctor.id.asc()).all()

    if term:
        patients = [
            p for p in patients
            if term in p.full_name.lower() or term in p.mobile.lower() or term in p.patient_code.lower()
        ]
        doctors = [
            d for d in doctors
            if term in d.name.lower() or term in d.specialization.lower() or term in (d.clinic_affiliation or "").lower()
        ]

    return {
        "patients": [
            {
                "id": p.id,
                "patient_code": p.patient_code,
                "full_name": p.full_name,
                "mobile": p.mobile,
                "age": p.age,
                "gender": p.gender,
            }
            for p in patients[:8]
        ],
        "doctors": [
            {
                "id": d.id,
                "name": d.name,
                "specialization": d.specialization,
                "clinic_affiliation": d.clinic_affiliation,
            }
            for d in doctors[:6]
        ],
    }
