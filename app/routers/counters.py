from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.dependencies import require_role
from app.models.models import ClinicSetting, Counter, Invoice, Payment, User
from app.schemas.schemas import CounterPayload
from app.services.delete_guard import execute_single_soft_delete, require_delete_enabled

router = APIRouter(prefix="/api/counters", tags=["counters"])


def ensure_default_counter(db: Session) -> Counter:
    existing = db.query(Counter).order_by(Counter.id.asc()).first()
    if existing:
        return existing
    cs = db.query(ClinicSetting).order_by(ClinicSetting.id.asc()).first()
    name = (cs.operator_name if cs and cs.operator_name else "Counter 1").strip()
    initials = (cs.operator_initials if cs and cs.operator_initials else "C1").strip().upper()[:8]
    row = Counter(
        code="C1",
        name=name,
        initials=initials,
        description="Primary Reception Desk",
        printer_name="",
        is_default=True,
        is_active=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _serialize(c: Counter, inv_counts: dict[int, int] | None = None, user_counts: dict[int, int] | None = None) -> dict:
    return {
        "id": c.id,
        "code": c.code,
        "name": c.name,
        "initials": c.initials,
        "description": c.description or "",
        "printer_name": c.printer_name or "",
        "is_default": bool(c.is_default),
        "is_active": bool(c.is_active),
        "invoices_count": (inv_counts or {}).get(c.id, 0),
        "users_count": (user_counts or {}).get(c.id, 0),
    }


def _sync_clinic_default_counter(db: Session, c: Counter) -> None:
    cs = db.query(ClinicSetting).order_by(ClinicSetting.id.asc()).first()
    if cs and c:
        cs.operator_name = c.name
        cs.operator_initials = (c.initials or "C1")[:8]


@router.get("")
def list_counters(
    active_only: bool = Query(False),
    search: str = Query(""),
    db: Session = Depends(get_db),
):
    ensure_default_counter(db)
    q = db.query(Counter).order_by(Counter.is_default.desc(), Counter.id.asc())
    if active_only:
        q = q.filter(Counter.is_active.is_(True))
    rows = q.all()

    inv_counts = dict(
        db.query(Invoice.counter_id, func.count(Invoice.id))
        .filter(Invoice.counter_id.isnot(None))
        .group_by(Invoice.counter_id)
        .all()
    )
    user_counts = dict(
        db.query(User.assigned_counter_id, func.count(User.id))
        .filter(User.assigned_counter_id.isnot(None))
        .group_by(User.assigned_counter_id)
        .all()
    )

    if search.strip():
        needle = search.strip().lower()
        rows = [
            r
            for r in rows
            if needle in r.code.lower()
            or needle in r.name.lower()
            or needle in (r.description or "").lower()
        ]

    default_row = db.query(Counter).filter(Counter.is_default.is_(True), Counter.is_active.is_(True)).first()
    if not default_row:
        default_row = db.query(Counter).filter(Counter.is_active.is_(True)).order_by(Counter.id.asc()).first()

    return {
        "total_count": db.query(Counter).count(),
        "active_count": db.query(Counter).filter(Counter.is_active.is_(True)).count(),
        "default_counter_id": default_row.id if default_row else None,
        "items": [_serialize(r, inv_counts, user_counts) for r in rows],
    }


@router.post("", status_code=201)
def create_counter(
    payload: CounterPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("Admin", "Owner")),
):
    ensure_default_counter(db)
    if db.query(Counter).execution_options(include_deleted=True).filter(func.upper(Counter.code) == payload.code.upper()).first():
        raise HTTPException(status_code=400, detail=f"Counter code '{payload.code}' already exists.")
    if db.query(Counter).execution_options(include_deleted=True).filter(func.lower(Counter.name) == payload.name.lower()).first():
        raise HTTPException(status_code=400, detail=f"Counter name '{payload.name}' already exists.")

    is_def = bool(payload.is_default)
    is_act = True if is_def else bool(payload.is_active)
    if is_def:
        db.query(Counter).update({Counter.is_default: False})

    row = Counter(
        code=payload.code,
        name=payload.name,
        initials=payload.initials,
        description=(payload.description or "").strip(),
        printer_name=(payload.printer_name or "").strip(),
        is_default=is_def,
        is_active=is_act,
    )
    db.add(row)
    db.flush()
    if is_def:
        _sync_clinic_default_counter(db, row)
    db.commit()
    db.refresh(row)
    return _serialize(row)


@router.put("/{counter_id}")
def update_counter(
    counter_id: int,
    payload: CounterPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("Admin", "Owner")),
):
    row = db.query(Counter).filter(Counter.id == counter_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Counter not found.")

    dup_code = (
        db.query(Counter)
        .execution_options(include_deleted=True)
        .filter(func.upper(Counter.code) == payload.code.upper(), Counter.id != counter_id)
        .first()
    )
    if dup_code:
        raise HTTPException(status_code=400, detail=f"Counter code '{payload.code}' already exists.")

    dup_name = (
        db.query(Counter)
        .execution_options(include_deleted=True)
        .filter(func.lower(Counter.name) == payload.name.lower(), Counter.id != counter_id)
        .first()
    )
    if dup_name:
        raise HTTPException(status_code=400, detail=f"Counter name '{payload.name}' already exists.")

    if not payload.is_active:
        other_active = db.query(Counter).filter(Counter.id != counter_id, Counter.is_active.is_(True)).count()
        if other_active == 0:
            raise HTTPException(status_code=400, detail="At least one active counter must remain enabled.")

    next_default = bool(payload.is_default) and bool(payload.is_active)
    if next_default:
        db.query(Counter).filter(Counter.id != counter_id).update({Counter.is_default: False})
    elif row.is_default and not next_default:
        fallback = (
            db.query(Counter)
            .filter(Counter.id != counter_id, Counter.is_active.is_(True))
            .order_by(Counter.id.asc())
            .first()
        )
        if not fallback:
            next_default = True
        else:
            fallback.is_default = True
            _sync_clinic_default_counter(db, fallback)

    row.code = payload.code
    row.name = payload.name
    row.initials = payload.initials
    row.description = (payload.description or "").strip()
    row.printer_name = (payload.printer_name or "").strip()
    row.is_default = next_default
    row.is_active = bool(payload.is_active)

    if row.is_default:
        _sync_clinic_default_counter(db, row)

    db.commit()
    db.refresh(row)
    return _serialize(row)


@router.delete("/{counter_id}")
def delete_counter(
    counter_id: int,
    guard=Depends(require_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    row = db.query(Counter).filter(Counter.id == counter_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Counter not found.")
    if row.is_default:
        raise HTTPException(status_code=409, detail="Default counter cannot be deleted. Set another counter as default first.")
    active_others = db.query(Counter).filter(Counter.id != counter_id, Counter.is_active.is_(True)).count()
    if active_others == 0:
        raise HTTPException(status_code=409, detail="Cannot delete the last remaining active counter.")

    inv_ref = db.query(Invoice).filter(Invoice.counter_id == counter_id).count()
    pay_ref = db.query(Payment).filter(Payment.counter_id == counter_id).count()
    user_ref = db.query(User).filter(User.assigned_counter_id == counter_id).count()
    if inv_ref or pay_ref or user_ref:
        raise HTTPException(
            status_code=409,
            detail=f"Counter '{row.name}' is referenced by {inv_ref} invoices, {pay_ref} payments, and {user_ref} users. Set it Inactive instead.",
        )

    return execute_single_soft_delete(
        db,
        row=row,
        module_key="counters",
        record_ref=f"{row.name} ({row.code})",
        display_message=f"Counter '{row.name}'",
        op_name=op_name,
        op_role=op_role,
    )
