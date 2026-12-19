from datetime import date
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, joinedload
from app.core.database import get_db
from app.models.models import Patient, Doctor, Invoice, Payment, LabOrder, PhysioSession, PanchakarmaSession
from app.schemas.schemas import PatientCreate, PatientUpdate
from app.services.billing_service import get_next_patient_code
from app.services.delete_guard import (
    execute_bulk_soft_delete,
    execute_single_soft_delete,
    require_bulk_delete_enabled,
    require_delete_enabled,
)

router = APIRouter(prefix="/api/patients", tags=["patients"])


def _patient_departments(p: Patient) -> list[str]:
    depts = set()
    if p.department and p.department in ("Pathology", "Physiotherapy", "Panchakarma"):
        depts.add(p.department)
    if p.lab_orders:
        depts.add("Pathology")
    if p.physio_sessions:
        depts.add("Physiotherapy")
    if p.panchakarma_sessions:
        depts.add("Panchakarma")
    for inv in p.invoices or []:
        if inv.department in ("Pathology", "Physiotherapy", "Panchakarma"):
            depts.add(inv.department)
        for it in inv.items or []:
            if it.department in ("Pathology", "Physiotherapy", "Panchakarma"):
                depts.add(it.department)
    return sorted(depts)


def _serialize_patient(p: Patient) -> dict:
    total_billed = sum(i.net_amount for i in p.invoices)
    total_paid = sum(i.paid_amount for i in p.invoices)
    outstanding = sum(i.due_amount for i in p.invoices)
    depts = _patient_departments(p)
    return {
        "id": p.id,
        "patient_code": p.patient_code,
        "full_name": p.full_name,
        "mobile": p.mobile,
        "whatsapp": p.whatsapp,
        "gender": p.gender,
        "age": p.age,
        "email": p.email,
        "address": p.address,
        "department": p.department or "Common",
        "departments": depts,
        "referral_source": p.referral_source,
        "referred_by_doctor_id": p.referred_by_doctor_id,
        "referred_by_doctor_name": p.referred_doctor.name if p.referred_doctor else None,
        "referred_by_doctor_spec": p.referred_doctor.specialization if p.referred_doctor else None,
        "referred_by_doctor_clinic": p.referred_doctor.clinic_affiliation if p.referred_doctor else None,
        "medical_notes": p.medical_notes,
        "last_visit": p.last_visit.strftime("%d %b %Y") if p.last_visit else "",
        "last_visit_iso": p.last_visit.isoformat() if p.last_visit else "",
        "total_visits": len(p.invoices),
        "total_billed": round(total_billed, 2),
        "total_paid": round(total_paid, 2),
        "outstanding": round(outstanding, 2),
    }


@router.get("")
def list_patients(
    search: str = Query(""),
    status: str = Query("all"),
    gender: str = Query("all"),
    department: str = Query("all"),
    db: Session = Depends(get_db),
):
    patients = (
        db.query(Patient)
        .options(
            joinedload(Patient.referred_doctor),
            joinedload(Patient.invoices).joinedload(Invoice.items),
            joinedload(Patient.lab_orders),
            joinedload(Patient.physio_sessions),
            joinedload(Patient.panchakarma_sessions),
        )
        .order_by(Patient.id.asc())
        .all()
    )
    serialized = [_serialize_patient(p) for p in patients]
    genders = sorted({p.gender.strip() for p in patients if p.gender and p.gender.strip()})

    dept_norm = (department or "all").strip().lower()
    dept_map = {
        "pathology": "Pathology",
        "physiotherapy": "Physiotherapy",
        "panchakarma": "Panchakarma",
    }
    if dept_norm in dept_map:
        target_dept = dept_map[dept_norm]
        serialized = [
            p for p in serialized
            if p["department"] == target_dept or target_dept in p["departments"]
        ]

    total_count = len(serialized)
    dues_count = sum(1 for p in serialized if p["outstanding"] > 0)
    total_receivable = sum(p["outstanding"] for p in serialized)

    filtered = serialized
    if search.strip():
        q = search.strip().lower()
        filtered = [
            p for p in filtered
            if q in p["full_name"].lower() or q in p["mobile"].lower() or q in p["patient_code"].lower()
        ]
    if status == "dues":
        filtered = [p for p in filtered if p["outstanding"] > 0]
    elif status == "settled":
        filtered = [p for p in filtered if p["outstanding"] == 0]

    if gender != "all":
        filtered = [p for p in filtered if p["gender"] == gender]

    return {
        "kpis": {
            "total_patients": total_count,
            "patients_with_dues": dues_count,
            "total_receivable": round(total_receivable, 2),
        },
        "genders": genders,
        "items": filtered,
    }


@router.post("", status_code=201)
def create_patient(payload: PatientCreate, db: Session = Depends(get_db)):
    code = get_next_patient_code(db)
    while db.query(Patient).execution_options(include_deleted=True).filter(Patient.patient_code == code).first():
        num = int(code.split("-")[-1]) + 1
        code = f"PAT-{date.today().year}-{num:03d}"

    doc_id = payload.referred_by_doctor_id if payload.referral_source == "Doctor" and payload.referred_by_doctor_id else None
    p = Patient(
        patient_code=code,
        full_name=payload.full_name,
        mobile=payload.mobile,
        whatsapp=payload.whatsapp or payload.mobile,
        gender=payload.gender,
        age=payload.age,
        email=payload.email or "",
        address=payload.address or "",
        referral_source=payload.referral_source,
        referred_by_doctor_id=doc_id,
        medical_notes=payload.medical_notes or "",
        department=payload.department or "Common",
        last_visit=date.today(),
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    p_loaded = (
        db.query(Patient)
        .options(joinedload(Patient.referred_doctor), joinedload(Patient.invoices))
        .filter(Patient.id == p.id)
        .first()
    )
    return _serialize_patient(p_loaded)


@router.put("/{patient_id}")
def update_patient(patient_id: int, payload: PatientUpdate, db: Session = Depends(get_db)):
    p = db.query(Patient).filter(Patient.id == patient_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Patient not found")

    p.full_name = payload.full_name
    p.mobile = payload.mobile
    p.whatsapp = payload.whatsapp or payload.mobile
    p.gender = payload.gender
    p.age = payload.age
    p.email = payload.email or ""
    p.address = payload.address or ""
    p.referral_source = payload.referral_source
    p.referred_by_doctor_id = payload.referred_by_doctor_id if payload.referral_source == "Doctor" and payload.referred_by_doctor_id else None
    p.medical_notes = payload.medical_notes or ""
    p.department = payload.department or p.department or "Common"

    db.commit()
    p_loaded = (
        db.query(Patient)
        .options(joinedload(Patient.referred_doctor), joinedload(Patient.invoices))
        .filter(Patient.id == p.id)
        .first()
    )
    return _serialize_patient(p_loaded)


@router.get("/{patient_id}")
def get_patient_profile(patient_id: int, db: Session = Depends(get_db)):
    p = (
        db.query(Patient)
        .options(
            joinedload(Patient.referred_doctor),
            joinedload(Patient.invoices),
            joinedload(Patient.payments).joinedload(Payment.invoice),
            joinedload(Patient.lab_orders).joinedload(LabOrder.invoice),
            joinedload(Patient.physio_sessions).joinedload(PhysioSession.package),
            joinedload(Patient.panchakarma_sessions).joinedload(PanchakarmaSession.package),
        )
        .filter(Patient.id == patient_id)
        .first()
    )
    if not p:
        raise HTTPException(status_code=404, detail="Patient not found")

    base = _serialize_patient(p)
    pending_invs = sorted([i for i in p.invoices if i.due_amount > 0], key=lambda x: x.invoice_date, reverse=True)

    # Group physio packages entitlement progress
    pkg_progress = {}
    for s in p.physio_sessions:
        key = s.protocol_name
        if key not in pkg_progress:
            pkg_progress[key] = {"name": key, "completed": 0, "total": s.total_sessions}
        if s.status == "COMPLETED":
            pkg_progress[key]["completed"] += 1

    physio_packages_summary = []
    for val in pkg_progress.values():
        rem = max(0, val["total"] - val["completed"])
        pct = min(100, round((val["completed"] / max(1, val["total"])) * 100))
        physio_packages_summary.append({
            "name": val["name"],
            "completed": val["completed"],
            "remaining": rem,
            "total": val["total"],
            "pct": pct,
        })

    pk_progress = {}
    for s in p.panchakarma_sessions:
        key = s.protocol_name
        if key not in pk_progress:
            pk_progress[key] = {"name": key, "completed": 0, "total": s.total_sessions}
        if s.status == "COMPLETED":
            pk_progress[key]["completed"] += 1

    panchakarma_packages_summary = []
    for val in pk_progress.values():
        rem = max(0, val["total"] - val["completed"])
        pct = min(100, round((val["completed"] / max(1, val["total"])) * 100))
        panchakarma_packages_summary.append({
            "name": val["name"],
            "completed": val["completed"],
            "remaining": rem,
            "total": val["total"],
            "pct": pct,
        })

    return {
        "patient": base,
        "pending_banner": (
            {
                "invoice_id": pending_invs[0].id,
                "invoice_no": pending_invs[0].invoice_no,
                "due_amount": pending_invs[0].due_amount,
            }
            if pending_invs
            else None
        ),
        "physio_packages_progress": physio_packages_summary,
        "panchakarma_packages_progress": panchakarma_packages_summary,
        "lab_orders": [
            {
                "id": o.id,
                "order_no": o.order_no,
                "order_date": o.order_date.strftime("%d %b %Y"),
                "amount": o.amount,
                "status": o.status,
                "invoice_id": o.invoice_id,
                "invoice_no": o.invoice.invoice_no if o.invoice else "",
            }
            for o in sorted(p.lab_orders, key=lambda x: x.order_date, reverse=True)
        ],
        "physio_sessions": [
            {
                "id": s.id,
                "session_label": f"Session {s.session_number} of {s.total_sessions}",
                "date_time": s.scheduled_at.strftime("%d %b %Y • %I:%M %p"),
                "therapist": s.therapist_name,
                "notes": s.case_notes or "—",
                "status": s.status,
            }
            for s in sorted(p.physio_sessions, key=lambda x: x.scheduled_at, reverse=True)
        ],
        "panchakarma_sessions": [
            {
                "id": s.id,
                "session_label": f"Session {s.session_number} of {s.total_sessions}",
                "date_time": s.scheduled_at.strftime("%d %b %Y • %I:%M %p"),
                "therapist": s.therapist_name,
                "notes": s.case_notes or "—",
                "status": s.status,
            }
            for s in sorted(p.panchakarma_sessions, key=lambda x: x.scheduled_at, reverse=True)
        ],
        "invoices": [
            {
                "id": i.id,
                "invoice_no": i.invoice_no,
                "department": i.department or "Common",
                "date": i.invoice_date.strftime("%d %b %Y"),
                "net_amount": i.net_amount,
                "paid_amount": i.paid_amount,
                "due_amount": i.due_amount,
                "status": i.status,
            }
            for i in sorted(p.invoices, key=lambda x: x.invoice_date, reverse=True)
        ],
        "payments": [
            {
                "id": pay.id,
                "receipt_no": pay.receipt_no,
                "date_time": pay.paid_at.strftime("%d %b %Y %I:%M %p"),
                "invoice_id": pay.invoice_id,
                "invoice_no": pay.invoice.invoice_no if pay.invoice else "",
                "amount": pay.amount,
                "mode": pay.mode,
                "reference_id": pay.reference_id or "—",
                "balance_after": pay.balance_after,
            }
            for pay in sorted(p.payments, key=lambda x: x.paid_at, reverse=True)
        ],
    }


@router.delete("/{patient_id}")
def delete_patient(
    patient_id: int,
    guard=Depends(require_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    p = db.query(Patient).filter(Patient.id == patient_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Patient not found")

    return execute_single_soft_delete(
        db,
        row=p,
        module_key="patients",
        record_ref=f"{p.full_name} ({p.patient_code})",
        display_message=f"{p.full_name}",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("")
def delete_all_patients(
    guard=Depends(require_bulk_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    rows = db.query(Patient).order_by(Patient.id.asc()).all()
    return execute_bulk_soft_delete(
        db,
        rows=rows,
        module_key="patients",
        module_label="Patients",
        op_name=op_name,
        op_role=op_role,
    )
