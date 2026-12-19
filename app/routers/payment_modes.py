from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.models.models import ClinicSetting, Payment, PaymentMode
from app.schemas.schemas import PaymentModePayload
from app.seed import ensure_default_payment_modes
from app.services.delete_guard import (
    execute_bulk_soft_delete,
    execute_single_soft_delete,
    require_bulk_delete_enabled,
    require_delete_enabled,
)

router = APIRouter(prefix="/api/payment-modes", tags=["payment_modes"])


def _serialize(m: PaymentMode) -> dict:
    return {
        "id": m.id,
        "name": m.name,
        "short_label": m.short_label,
        "description": m.description or "",
        "color_hex": m.color_hex or "#10b981",
        "requires_reference": bool(m.requires_reference),
        "sort_order": m.sort_order,
        "is_active": bool(m.is_active),
    }


@router.get("")
def list_payment_modes(
    active_only: bool = Query(False),
    search: str = Query(""),
    db: Session = Depends(get_db),
):
    ensure_default_payment_modes(db)
    q = db.query(PaymentMode).order_by(PaymentMode.sort_order.asc(), PaymentMode.id.asc())
    if active_only:
        q = q.filter(PaymentMode.is_active.is_(True))
    items = q.all()
    if search.strip():
        needle = search.strip().lower()
        items = [
            m
            for m in items
            if needle in m.name.lower()
            or needle in m.short_label.lower()
            or needle in (m.description or "").lower()
        ]
    return {
        "total_count": db.query(PaymentMode).count(),
        "active_count": db.query(PaymentMode).filter(PaymentMode.is_active.is_(True)).count(),
        "items": [_serialize(m) for m in items],
    }


@router.post("", status_code=201)
def create_payment_mode(payload: PaymentModePayload, db: Session = Depends(get_db)):
    ensure_default_payment_modes(db)
    existing = (
        db.query(PaymentMode)
        .execution_options(include_deleted=True)
        .filter(PaymentMode.name.ilike(payload.name))
        .first()
    )
    if existing:
        if existing.is_deleted:
            raise HTTPException(
                status_code=400,
                detail=f"Payment Mode '{payload.name}' is in the 7-Day Trash Bin. Restore or purge it from Settings first.",
            )
        raise HTTPException(status_code=400, detail=f"Payment Mode '{payload.name}' already exists")

    row = PaymentMode(
        name=payload.name,
        short_label=(payload.short_label or payload.name)[:20].strip(),
        description=(payload.description or "").strip(),
        color_hex=payload.color_hex or "#10b981",
        requires_reference=payload.requires_reference,
        sort_order=payload.sort_order,
        is_active=payload.is_active,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _serialize(row)


@router.put("/{mode_id}")
def update_payment_mode(mode_id: int, payload: PaymentModePayload, db: Session = Depends(get_db)):
    row = db.query(PaymentMode).filter(PaymentMode.id == mode_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Payment Mode not found")

    dup = (
        db.query(PaymentMode)
        .filter(PaymentMode.name.ilike(payload.name), PaymentMode.id != mode_id)
        .first()
    )
    if dup:
        raise HTTPException(status_code=400, detail=f"Payment Mode '{payload.name}' already exists")

    old_name = row.name
    row.name = payload.name
    row.short_label = (payload.short_label or payload.name)[:20].strip()
    row.description = (payload.description or "").strip()
    row.color_hex = payload.color_hex or "#10b981"
    row.requires_reference = payload.requires_reference
    row.sort_order = payload.sort_order
    row.is_active = payload.is_active

    # Propagate renamed payment mode across recorded payments and clinic defaults
    if old_name != payload.name:
        db.query(Payment).filter(Payment.mode == old_name).update({"mode": payload.name})
        db.query(ClinicSetting).filter(ClinicSetting.default_payment_mode == old_name).update(
            {"default_payment_mode": payload.name}
        )

    db.commit()
    db.refresh(row)
    return _serialize(row)


@router.delete("/{mode_id}")
def delete_payment_mode(
    mode_id: int,
    guard=Depends(require_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    row = db.query(PaymentMode).filter(PaymentMode.id == mode_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Payment Mode not found")

    return execute_single_soft_delete(
        db,
        row=row,
        module_key="payment_modes",
        record_ref=f"{row.name} (#{row.id})",
        display_message=f"Payment Mode '{row.name}'",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("")
def delete_all_payment_modes(
    guard=Depends(require_bulk_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    rows = db.query(PaymentMode).order_by(PaymentMode.id.asc()).all()
    return execute_bulk_soft_delete(
        db,
        rows=rows,
        module_key="payment_modes",
        module_label="Payment Modes",
        op_name=op_name,
        op_role=op_role,
    )
