from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, joinedload
from app.core.database import get_db
from app.models.models import PhysioTherapy, PhysioPackage, PhysioSession, InvoiceItem
from app.schemas.schemas import (
    PhysioSessionStatusUpdate,
    PhysioTherapyPayload,
    PhysioPackagePayload,
)
from app.services.delete_guard import (
    execute_bulk_soft_delete,
    execute_single_soft_delete,
    require_bulk_delete_enabled,
    require_delete_enabled,
)

router = APIRouter(prefix="/api/physiotherapy", tags=["physiotherapy"])


@router.get("/therapies")
def list_therapies(search: str = Query(""), db: Session = Depends(get_db)):
    all_items = db.query(PhysioTherapy).order_by(PhysioTherapy.id.asc()).all()
    categories = sorted({t.category.strip() for t in all_items if t.category and t.category.strip()})
    items = all_items
    if search.strip():
        q = search.strip().lower()
        items = [t for t in items if q in t.code.lower() or q in t.name.lower() or q in t.category.lower()]
    return {
        "total_catalog_count": len(all_items),
        "categories": categories,
        "items": [
            {
                "id": t.id,
                "code": t.code,
                "name": t.name,
                "description": t.description,
                "category": t.category,
                "duration_mins": t.duration_mins,
                "rate": t.rate,
                "gst_rate": float(getattr(t, "gst_rate", 0.0) or 0.0),
                "status": t.status,
            }
            for t in items
        ],
    }


@router.get("/packages")
def list_packages(search: str = Query(""), db: Session = Depends(get_db)):
    items = db.query(PhysioPackage).order_by(PhysioPackage.id.asc()).all()
    if search.strip():
        q = search.strip().lower()
        items = [p for p in items if q in p.code.lower() or q in p.name.lower() or q in (p.description or "").lower()]
    return {
        "total_catalog_count": db.query(PhysioPackage).count(),
        "items": [
            {
                "id": p.id,
                "code": p.code,
                "name": p.name,
                "description": p.description,
                "sessions_count": p.sessions_count,
                "per_session_rate": p.per_session_rate,
                "package_price": p.package_price,
                "validity_days": p.validity_days,
                "gst_rate": float(getattr(p, "gst_rate", 0.0) or 0.0),
                "status": p.status,
            }
            for p in items
        ],
    }


@router.get("/sessions")
def list_sessions(
    status: str = Query("all"),
    search: str = Query(""),
    db: Session = Depends(get_db),
):
    sessions = (
        db.query(PhysioSession)
        .options(joinedload(PhysioSession.patient))
        .order_by(PhysioSession.id.asc())
        .all()
    )
    total_count = len(sessions)
    scheduled_count = sum(1 for s in sessions if s.status == "SCHEDULED")

    if status != "all":
        sessions = [s for s in sessions if s.status == status]
    if search.strip():
        q = search.strip().lower()
        sessions = [
            s for s in sessions
            if q in s.therapist_name.lower()
            or q in s.protocol_name.lower()
            or q in (s.case_notes or "").lower()
            or (s.patient and (q in s.patient.full_name.lower() or q in s.patient.patient_code.lower()))
        ]

    return {
        "total_count": total_count,
        "scheduled_count": scheduled_count,
        "items": [
            {
                "id": s.id,
                "patient_id": s.patient_id,
                "patient_name": s.patient.full_name if s.patient else "",
                "patient_code": s.patient.patient_code if s.patient else "",
                "patient_mobile": s.patient.mobile if s.patient else "",
                "date_str": s.scheduled_at.strftime("%d %b %Y"),
                "time_str": s.scheduled_at.strftime("%I:%M %p"),
                "session_number": s.session_number,
                "total_sessions": s.total_sessions,
                "protocol_name": s.protocol_name,
                "therapist_name": s.therapist_name,
                "case_notes": s.case_notes or "—",
                "session_value": s.session_value,
                "status": s.status,
            }
            for s in sessions
        ],
    }


@router.patch("/sessions/{session_id}/status")
def update_session_status(
    session_id: int,
    payload: PhysioSessionStatusUpdate,
    db: Session = Depends(get_db),
):
    s = db.query(PhysioSession).filter(PhysioSession.id == session_id).first()
    if not s:
        raise HTTPException(status_code=404, detail="Session not found")

    s.status = payload.status
    if payload.case_notes is not None:
        s.case_notes = payload.case_notes
    db.commit()
    db.refresh(s)
    return {"id": s.id, "status": s.status}


@router.post("/therapies", status_code=201)
def create_therapy(payload: PhysioTherapyPayload, db: Session = Depends(get_db)):
    code = payload.code.upper()
    existing_t = (
        db.query(PhysioTherapy)
        .execution_options(include_deleted=True)
        .filter(PhysioTherapy.code == code)
        .first()
    )
    if existing_t:
        if existing_t.is_deleted:
            raise HTTPException(
                status_code=400,
                detail=f"Therapy code '{code}' is in the 7-Day Trash Bin. Restore or purge it from Settings first.",
            )
        raise HTTPException(status_code=400, detail=f"Therapy code '{code}' already exists")
    t = PhysioTherapy(
        code=code,
        name=payload.name,
        description=payload.description or "",
        category=payload.category,
        duration_mins=payload.duration_mins,
        rate=payload.rate,
        gst_rate=payload.gst_rate,
        status=payload.status,
    )
    db.add(t)
    db.commit()
    db.refresh(t)
    return {"id": t.id, "code": t.code, "name": t.name, "gst_rate": float(t.gst_rate or 0.0)}


@router.put("/therapies/{therapy_id}")
def update_therapy(therapy_id: int, payload: PhysioTherapyPayload, db: Session = Depends(get_db)):
    t = db.query(PhysioTherapy).filter(PhysioTherapy.id == therapy_id).first()
    if not t:
        raise HTTPException(status_code=404, detail="Physiotherapy modality not found")
    code = payload.code.upper()
    dup = db.query(PhysioTherapy).filter(PhysioTherapy.code == code, PhysioTherapy.id != therapy_id).first()
    if dup:
        raise HTTPException(status_code=400, detail=f"Therapy code '{code}' already exists")
    t.code = code
    t.name = payload.name
    t.description = payload.description or ""
    t.category = payload.category
    t.duration_mins = payload.duration_mins
    t.rate = payload.rate
    t.gst_rate = payload.gst_rate
    t.status = payload.status
    db.commit()
    db.refresh(t)
    return {"id": t.id, "code": t.code, "name": t.name, "gst_rate": float(t.gst_rate or 0.0)}


@router.post("/packages", status_code=201)
def create_physio_package(payload: PhysioPackagePayload, db: Session = Depends(get_db)):
    code = payload.code.upper()
    existing_p = (
        db.query(PhysioPackage)
        .execution_options(include_deleted=True)
        .filter(PhysioPackage.code == code)
        .first()
    )
    if existing_p:
        if existing_p.is_deleted:
            raise HTTPException(
                status_code=400,
                detail=f"Package code '{code}' is in the 7-Day Trash Bin. Restore or purge it from Settings first.",
            )
        raise HTTPException(status_code=400, detail=f"Package code '{code}' already exists")
    p = PhysioPackage(
        code=code,
        name=payload.name,
        description=payload.description or "",
        sessions_count=payload.sessions_count,
        per_session_rate=payload.per_session_rate,
        package_price=payload.package_price,
        validity_days=payload.validity_days,
        gst_rate=payload.gst_rate,
        status=payload.status,
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return {"id": p.id, "code": p.code, "name": p.name, "gst_rate": float(p.gst_rate or 0.0)}


@router.put("/packages/{pkg_id}")
def update_physio_package(pkg_id: int, payload: PhysioPackagePayload, db: Session = Depends(get_db)):
    p = db.query(PhysioPackage).filter(PhysioPackage.id == pkg_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Physiotherapy package not found")
    code = payload.code.upper()
    dup = db.query(PhysioPackage).filter(PhysioPackage.code == code, PhysioPackage.id != pkg_id).first()
    if dup:
        raise HTTPException(status_code=400, detail=f"Package code '{code}' already exists")
    p.code = code
    p.name = payload.name
    p.description = payload.description or ""
    p.sessions_count = payload.sessions_count
    p.per_session_rate = payload.per_session_rate
    p.package_price = payload.package_price
    p.validity_days = payload.validity_days
    p.gst_rate = payload.gst_rate
    p.status = payload.status
    db.commit()
    db.refresh(p)
    return {"id": p.id, "code": p.code, "name": p.name, "gst_rate": float(p.gst_rate or 0.0)}


@router.delete("/therapies/{therapy_id}")
def delete_therapy(
    therapy_id: int,
    guard=Depends(require_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    t = db.query(PhysioTherapy).filter(PhysioTherapy.id == therapy_id).first()
    if not t:
        raise HTTPException(status_code=404, detail="Physiotherapy modality not found")

    return execute_single_soft_delete(
        db,
        row=t,
        module_key="physio_therapies",
        record_ref=f"{t.name} ({t.code})",
        display_message=f"Therapy '{t.name}'",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("/therapies")
def delete_all_therapies(
    guard=Depends(require_bulk_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    rows = db.query(PhysioTherapy).order_by(PhysioTherapy.id.asc()).all()
    return execute_bulk_soft_delete(
        db,
        rows=rows,
        module_key="physio_therapies",
        module_label="Physiotherapy Therapies",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("/packages/{pkg_id}")
def delete_physio_package(
    pkg_id: int,
    guard=Depends(require_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    p = db.query(PhysioPackage).filter(PhysioPackage.id == pkg_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Physiotherapy package not found")

    return execute_single_soft_delete(
        db,
        row=p,
        module_key="physio_packages",
        record_ref=f"{p.name} ({p.code})",
        display_message=f"Package '{p.name}'",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("/packages")
def delete_all_physio_packages(
    guard=Depends(require_bulk_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    rows = db.query(PhysioPackage).order_by(PhysioPackage.id.asc()).all()
    return execute_bulk_soft_delete(
        db,
        rows=rows,
        module_key="physio_packages",
        module_label="Physiotherapy Packages",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("/sessions/{session_id}")
def delete_physio_session(
    session_id: int,
    guard=Depends(require_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    s = db.query(PhysioSession).filter(PhysioSession.id == session_id).first()
    if not s:
        raise HTTPException(status_code=404, detail="Session not found")

    return execute_single_soft_delete(
        db,
        row=s,
        module_key="physio_sessions",
        record_ref=f"{s.protocol_name} (#{s.id})",
        display_message="Physiotherapy session",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("/sessions")
def delete_all_physio_sessions(
    guard=Depends(require_bulk_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    rows = db.query(PhysioSession).order_by(PhysioSession.id.asc()).all()
    return execute_bulk_soft_delete(
        db,
        rows=rows,
        module_key="physio_sessions",
        module_label="Physiotherapy Sessions",
        op_name=op_name,
        op_role=op_role,
    )
