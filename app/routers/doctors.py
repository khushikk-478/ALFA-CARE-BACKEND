from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, joinedload
from app.core.database import get_db
from app.models.models import Doctor, Invoice, LabOrder, Patient
from app.schemas.schemas import DoctorCreate, DoctorUpdate
from app.services.billing_service import resolve_date_range
from app.services.delete_guard import (
    execute_bulk_soft_delete,
    execute_single_soft_delete,
    require_bulk_delete_enabled,
    require_delete_enabled,
)

router = APIRouter(prefix="/api/doctors", tags=["doctors"])


@router.get("")
def list_doctors(search: str = Query(""), period: str = Query("all_time"), db: Session = Depends(get_db)):
    doctors = db.query(Doctor).options(joinedload(Doctor.patients)).order_by(Doctor.id.asc()).all()
    start_dt, end_dt = resolve_date_range(period)

    items = []
    total_patients = 0
    total_billing = 0.0
    total_collected = 0.0
    total_outstanding = 0.0

    for d in doctors:
        inv_q = db.query(Invoice).filter(Invoice.doctor_id == d.id)
        if start_dt and end_dt:
            inv_q = inv_q.filter(Invoice.invoice_date >= start_dt, Invoice.invoice_date <= end_dt)
        invs = inv_q.all()

        bill_amt = round(sum(i.net_amount for i in invs), 2)
        coll_amt = round(sum(i.paid_amount for i in invs), 2)
        out_amt = round(sum(i.due_amount for i in invs), 2)
        ref_patients = len({i.patient_id for i in invs} | {p.id for p in d.patients})
        est_comm = round(coll_amt * (d.commission_rate / 100.0), 2)

        total_patients += ref_patients
        total_billing += bill_amt
        total_collected += coll_amt
        total_outstanding += out_amt

        items.append({
            "id": d.id,
            "name": d.name,
            "specialization": d.specialization,
            "reg_no": d.reg_no,
            "clinic_affiliation": d.clinic_affiliation,
            "phone": d.phone,
            "email": d.email,
            "referral_notes": d.referral_notes,
            "commission_rate": d.commission_rate,
            "patients_count": ref_patients,
            "bills_count": len(invs),
            "total_billing": bill_amt,
            "collected": coll_amt,
            "outstanding": out_amt,
            "estimated_commission": est_comm,
        })

    if search.strip():
        q = search.strip().lower()
        items = [
            x for x in items
            if q in x["name"].lower() or q in (x["clinic_affiliation"] or "").lower() or q in x["specialization"].lower()
        ]

    return {
        "kpis": {
            "total_doctors": len(doctors),
            "referred_patients": total_patients,
            "referral_billing": round(total_billing, 2),
            "realized_collections": round(total_collected, 2),
            "referral_outstanding": round(total_outstanding, 2),
            "estimated_commission_total": round(sum(x["estimated_commission"] for x in items), 2),
        },
        "items": items,
    }


@router.post("", status_code=201)
def create_doctor(payload: DoctorCreate, db: Session = Depends(get_db)):
    existing = db.query(Doctor).execution_options(include_deleted=True).all()
    max_num = 100
    for d in existing:
        try:
            max_num = max(max_num, int(d.id.split("-")[-1]))
        except Exception:
            pass
    doc_id = f"DOC-{max_num + 1}"

    doc = Doctor(
        id=doc_id,
        name=payload.name,
        specialization=payload.specialization,
        reg_no=payload.reg_no or "",
        clinic_affiliation=payload.clinic_affiliation or "",
        phone=payload.phone or "",
        email=payload.email or "",
        referral_notes=payload.referral_notes or "",
        commission_rate=payload.commission_rate,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return {
        "id": doc.id,
        "name": doc.name,
        "specialization": doc.specialization,
        "reg_no": doc.reg_no,
        "clinic_affiliation": doc.clinic_affiliation,
        "phone": doc.phone,
        "email": doc.email,
        "referral_notes": doc.referral_notes,
        "commission_rate": doc.commission_rate,
    }


@router.put("/{doctor_id}")
def update_doctor(doctor_id: str, payload: DoctorUpdate, db: Session = Depends(get_db)):
    doc = db.query(Doctor).filter(Doctor.id == doctor_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Doctor not found")

    doc.name = payload.name
    doc.specialization = payload.specialization
    doc.reg_no = payload.reg_no or ""
    doc.clinic_affiliation = payload.clinic_affiliation or ""
    doc.phone = payload.phone or ""
    doc.email = payload.email or ""
    doc.referral_notes = payload.referral_notes or ""
    doc.commission_rate = payload.commission_rate
    db.commit()
    db.refresh(doc)
    return {
        "id": doc.id,
        "name": doc.name,
        "specialization": doc.specialization,
        "reg_no": doc.reg_no,
        "clinic_affiliation": doc.clinic_affiliation,
        "phone": doc.phone,
        "email": doc.email,
        "referral_notes": doc.referral_notes,
    }


@router.delete("/{doctor_id}")
def delete_doctor(
    doctor_id: str,
    guard=Depends(require_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    doc = db.query(Doctor).filter(Doctor.id == doctor_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Doctor not found")

    return execute_single_soft_delete(
        db,
        row=doc,
        module_key="doctors",
        record_ref=f"{doc.name} ({doc.id})",
        display_message=f"{doc.name}",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("")
def delete_all_doctors(
    guard=Depends(require_bulk_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    rows = db.query(Doctor).order_by(Doctor.id.asc()).all()
    return execute_bulk_soft_delete(
        db,
        rows=rows,
        module_key="doctors",
        module_label="Doctors",
        op_name=op_name,
        op_role=op_role,
    )
