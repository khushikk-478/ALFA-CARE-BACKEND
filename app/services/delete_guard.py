import time
from datetime import datetime, timedelta
from fastapi import Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.dependencies import require_active_user
from app.models.models import (
    ClinicSetting,
    Counter,
    DeletionAuditLog,
    Doctor,
    Invoice,
    LabOrder,
    PanchakarmaPackage,
    PanchakarmaSession,
    PanchakarmaTreatment,
    PathologyPackage,
    PathologyTest,
    Patient,
    Payment,
    PaymentMode,
    PhysioPackage,
    PhysioSession,
    PhysioTherapy,
    PrinterMaster,
    User,
)

PRIVILEGED_ROLES = {"ADMIN", "OWNER"}
RETENTION_DAYS = 7
_LAST_PURGE_TS = 0.0

# Ordered child-first so expired FK children purge before parents cleanly
TRASH_MODULE_SPECS = [
    {
        "key": "payments",
        "label": "Payment Receipts",
        "model": Payment,
        "name_fn": lambda r: r.receipt_no,
        "detail_fn": lambda r: f"₹{r.amount:,.2f} • {r.mode}",
    },
    {
        "key": "pathology_orders",
        "label": "Lab Orders Queue",
        "model": LabOrder,
        "name_fn": lambda r: r.order_no,
        "detail_fn": lambda r: f"{r.status} • ₹{r.amount:,.2f}",
    },
    {
        "key": "physio_sessions",
        "label": "Physiotherapy Sessions",
        "model": PhysioSession,
        "name_fn": lambda r: r.protocol_name,
        "detail_fn": lambda r: f"Session {r.session_number}/{r.total_sessions} • {r.therapist_name}",
    },
    {
        "key": "panchakarma_sessions",
        "label": "Panchakarma Sessions",
        "model": PanchakarmaSession,
        "name_fn": lambda r: r.protocol_name,
        "detail_fn": lambda r: f"Session {r.session_number}/{r.total_sessions} • {r.therapist_name}",
    },
    {
        "key": "invoices",
        "label": "Billing Invoices",
        "model": Invoice,
        "name_fn": lambda r: r.invoice_no,
        "detail_fn": lambda r: f"Net ₹{r.net_amount:,.2f} • {r.status}",
    },
    {
        "key": "pathology_packages",
        "label": "Pathology Packages",
        "model": PathologyPackage,
        "name_fn": lambda r: r.name,
        "detail_fn": lambda r: f"{r.code} • ₹{r.offer_price:,.2f}",
    },
    {
        "key": "pathology_tests",
        "label": "Pathology Tests Master",
        "model": PathologyTest,
        "name_fn": lambda r: r.name,
        "detail_fn": lambda r: f"{r.code} • {r.category} • ₹{r.price:,.2f}",
    },
    {
        "key": "physio_packages",
        "label": "Physiotherapy Packages",
        "model": PhysioPackage,
        "name_fn": lambda r: r.name,
        "detail_fn": lambda r: f"{r.code} • {r.sessions_count} sessions • ₹{r.package_price:,.2f}",
    },
    {
        "key": "physio_therapies",
        "label": "Physiotherapy Therapies",
        "model": PhysioTherapy,
        "name_fn": lambda r: r.name,
        "detail_fn": lambda r: f"{r.code} • {r.category} • ₹{r.rate:,.2f}",
    },
    {
        "key": "panchakarma_packages",
        "label": "Panchakarma Packages",
        "model": PanchakarmaPackage,
        "name_fn": lambda r: r.name,
        "detail_fn": lambda r: f"{r.code} • {r.sessions_count} sessions • ₹{r.package_price:,.2f}",
    },
    {
        "key": "panchakarma_treatments",
        "label": "Panchakarma Treatments",
        "model": PanchakarmaTreatment,
        "name_fn": lambda r: r.name,
        "detail_fn": lambda r: f"{r.code} • {r.category} • ₹{r.rate:,.2f}",
    },
    {
        "key": "patients",
        "label": "Patients Registry",
        "model": Patient,
        "name_fn": lambda r: r.full_name,
        "detail_fn": lambda r: f"{r.patient_code} • {r.mobile}",
    },
    {
        "key": "doctors",
        "label": "Doctors / Referrals",
        "model": Doctor,
        "name_fn": lambda r: r.name,
        "detail_fn": lambda r: f"{r.specialization} • {r.id}",
    },
    {
        "key": "payment_modes",
        "label": "Payment Modes Master",
        "model": PaymentMode,
        "name_fn": lambda r: r.name,
        "detail_fn": lambda r: f"Label: {r.short_label} • Order {r.sort_order}",
    },
    {
        "key": "printer_masters",
        "label": "Printer Configurations",
        "model": PrinterMaster,
        "name_fn": lambda r: r.title,
        "detail_fn": lambda r: f"{r.device_name} • {r.printer_role}",
    },
    {
        "key": "counters",
        "label": "Billing Counters",
        "model": Counter,
        "name_fn": lambda r: r.name,
        "detail_fn": lambda r: f"Code: {r.code} • Initials: {r.initials}",
    },
]

TRASH_SPEC_MAP = {spec["key"]: spec for spec in TRASH_MODULE_SPECS}


def get_clinic_settings_row(db: Session) -> ClinicSetting:
    """Return the singleton clinic_settings row, creating it if absent."""
    row = db.query(ClinicSetting).order_by(ClinicSetting.id.asc()).first()
    if not row:
        row = ClinicSetting()
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def resolve_operator_context(current_user: User) -> tuple[str, str, bool]:
    """
    Resolve authenticated acting user identity and privileged status strictly from User record.
    ClinicSetting.operator_name and operator_role are never treated as authenticated identity.
    """
    op_name = (current_user.full_name or current_user.username or "User").strip()
    op_role = (current_user.role or "Staff").strip()
    is_privileged = op_role.upper() in PRIVILEGED_ROLES
    return op_name, op_role, is_privileged


def require_delete_enabled(
    current_user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> tuple[ClinicSetting, str, str]:
    """FastAPI dependency enforcing authenticated active user + global Enable Delete Option."""
    settings = get_clinic_settings_row(db)
    if not settings.enable_delete_option:
        raise HTTPException(
            status_code=403,
            detail="Delete Option is turned OFF in Settings. Record deletion is blocked.",
        )
    operator_name, operator_role, _ = resolve_operator_context(current_user)
    purge_expired_trash(db)
    return settings, operator_name, operator_role


def require_bulk_delete_enabled(
    current_user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> tuple[ClinicSetting, str, str]:
    """FastAPI dependency enforcing Enable Delete Option + Enable Delete All Records + Admin/Owner role."""
    settings = get_clinic_settings_row(db)
    if not settings.enable_delete_option:
        raise HTTPException(
            status_code=403,
            detail="Delete Option is turned OFF in Settings. Enable Delete Option before bulk deletion.",
        )
    if not settings.enable_delete_all_records:
        raise HTTPException(
            status_code=403,
            detail="Delete All Records is turned OFF in Settings. Bulk deletion is blocked.",
        )
    operator_name, operator_role, is_authorized = resolve_operator_context(current_user)
    if not is_authorized:
        raise HTTPException(
            status_code=403,
            detail=f"Unauthorized role '{operator_role}': only Admin or Owner users can perform Delete All Records.",
        )
    purge_expired_trash(db)
    return settings, operator_name, operator_role


def require_admin_or_owner(
    current_user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> tuple[ClinicSetting, str, str]:
    """FastAPI dependency requiring authenticated Admin/Owner role for Trash restore/purge operations."""
    settings = get_clinic_settings_row(db)
    operator_name, operator_role, is_authorized = resolve_operator_context(current_user)
    if not is_authorized:
        raise HTTPException(
            status_code=403,
            detail=f"Unauthorized role '{operator_role}': only Admin or Owner users can manage deleted records.",
        )
    return settings, operator_name, operator_role


def log_deletion_audit(
    db: Session,
    *,
    action_type: str,
    module: str,
    record_ref: str,
    affected_count: int,
    skipped_count: int,
    performed_by: str,
    operator_role: str,
    notes: str = "",
) -> None:
    """Append an immutable audit log record inside the caller's transaction."""
    db.add(
        DeletionAuditLog(
            action_type=action_type,
            module=module,
            record_ref=record_ref[:200],
            affected_count=affected_count,
            skipped_count=skipped_count,
            performed_by=performed_by[:120],
            operator_role=operator_role[:30],
            notes=notes,
            created_at=datetime.utcnow(),
        )
    )


def recalculate_invoice_balance(db: Session, invoice_id: int) -> None:
    """Recompute paid_amount, due_amount, status, and payment running balance from non-deleted payments."""
    inv = db.query(Invoice).execution_options(include_deleted=True).filter(Invoice.id == invoice_id).first()
    if not inv:
        return
    active_payments = (
        db.query(Payment)
        .filter(Payment.invoice_id == invoice_id, Payment.is_deleted.is_(False))
        .order_by(Payment.paid_at.asc(), Payment.id.asc())
        .all()
    )
    running_paid = 0.0
    for pay in active_payments:
        running_paid = round(running_paid + pay.amount, 2)
        pay.balance_after = round(max(0.0, inv.net_amount - running_paid), 2)
    inv.paid_amount = round(min(running_paid, inv.net_amount), 2)
    inv.due_amount = round(max(0.0, inv.net_amount - inv.paid_amount), 2)
    if inv.due_amount == 0 and inv.net_amount > 0:
        inv.status = "PAID"
    elif inv.paid_amount > 0:
        inv.status = "PARTIAL"
    else:
        inv.status = "UNPAID"


def mark_soft_deleted(row, op_name: str, now_dt: datetime) -> None:
    """Mark a single SQLAlchemy model instance as soft-deleted with a 7-day purge deadline."""
    row.is_deleted = True
    row.deleted_at = now_dt
    row.purge_at = now_dt + timedelta(days=RETENTION_DAYS)
    row.deleted_by = op_name


def execute_single_soft_delete(
    db: Session,
    *,
    row,
    module_key: str,
    record_ref: str,
    display_message: str,
    op_name: str,
    op_role: str,
    after_delete_fn=None,
) -> dict:
    """Move a single record to the 7-day recovery bin and record audit log."""
    now_dt = datetime.utcnow()
    mark_soft_deleted(row, op_name, now_dt)
    if after_delete_fn:
        after_delete_fn(row)
    log_deletion_audit(
        db,
        action_type="SINGLE",
        module=module_key,
        record_ref=record_ref,
        affected_count=1,
        skipped_count=0,
        performed_by=op_name,
        operator_role=op_role,
        notes=f"Moved to 7-day Trash Bin (auto-deletes {row.purge_at.strftime('%d %b %Y')}).",
    )
    db.commit()
    return {
        "status": "deleted",
        "message": f"{display_message} Moved to 7-Day Recovery Bin.",
        "purge_at": row.purge_at.strftime("%d %b %Y, %I:%M %p"),
    }


def execute_bulk_soft_delete(
    db: Session,
    *,
    rows: list,
    module_key: str,
    module_label: str,
    op_name: str,
    op_role: str,
    after_delete_fn=None,
) -> dict:
    """
    Transactionally move all active rows in a module list to the 7-day Trash Bin.
    Preserves DB relationships cleanly during the 7-day revert window.
    """
    now_dt = datetime.utcnow()
    total_count = len(rows)
    if total_count == 0:
        return {
            "status": "completed",
            "deleted_count": 0,
            "skipped_count": 0,
            "total_count": 0,
            "message": f"No active {module_label} records present to delete.",
        }

    for row in rows:
        mark_soft_deleted(row, op_name, now_dt)

    if after_delete_fn:
        after_delete_fn(rows)

    log_deletion_audit(
        db,
        action_type="BULK",
        module=module_key,
        record_ref="ALL",
        affected_count=total_count,
        skipped_count=0,
        performed_by=op_name,
        operator_role=op_role,
        notes=f"Bulk soft-deleted {total_count} {module_label} record(s); recoverable for {RETENTION_DAYS} days.",
    )
    db.commit()
    return {
        "status": "completed",
        "deleted_count": total_count,
        "skipped_count": 0,
        "total_count": total_count,
        "message": (
            f"Moved {total_count} {module_label} record(s) to 7-Day Recovery Bin. "
            f"Revert within {RETENTION_DAYS} days or they will auto-delete permanently."
        ),
    }


def purge_expired_trash(db: Session, force: bool = False) -> int:
    """Permanently delete any soft-deleted records whose 7-day purge_at deadline has passed."""
    global _LAST_PURGE_TS
    now_ts = time.time()
    if not force and (now_ts - _LAST_PURGE_TS) < 60.0:
        return 0
    _LAST_PURGE_TS = now_ts

    now_dt = datetime.utcnow()
    total_purged = 0

    for spec in TRASH_MODULE_SPECS:
        model = spec["model"]
        expired = (
            db.query(model)
            .execution_options(include_deleted=True)
            .filter(model.is_deleted.is_(True), model.purge_at.isnot(None), model.purge_at <= now_dt)
            .all()
        )
        if not expired:
            continue

        purged_here = 0
        for row in expired:
            nested = db.begin_nested()
            try:
                db.delete(row)
                db.flush()
                nested.commit()
                purged_here += 1
                total_purged += 1
            except IntegrityError:
                nested.rollback()

        if purged_here > 0:
            log_deletion_audit(
                db,
                action_type="AUTO_PURGE",
                module=spec["key"],
                record_ref="EXPIRED_7D",
                affected_count=purged_here,
                skipped_count=len(expired) - purged_here,
                performed_by="System Auto-Purge",
                operator_role="System",
                notes=f"Auto-purged {purged_here} {spec['label']} record(s) past {RETENTION_DAYS}-day retention.",
            )

    if total_purged > 0:
        db.commit()
    return total_purged


def _format_remaining(purge_at: datetime | None, now_dt: datetime) -> tuple[int, int, str]:
    if not purge_at:
        return RETENTION_DAYS, 0, f"{RETENTION_DAYS}d left"
    delta = purge_at - now_dt
    secs = max(0, int(delta.total_seconds()))
    days = secs // 86400
    hours = (secs % 86400) // 3600
    if days > 0:
        label = f"{days}d {hours}h left"
    elif hours > 0:
        label = f"{hours}h left"
    else:
        mins = max(1, (secs % 3600) // 60)
        label = f"{mins}m left"
    return days, hours, label


def list_trash_items(db: Session, module_filter: str = "all", search: str = "") -> dict:
    """Purge expired items first, then return all active Trash Bin records across modules."""
    purge_expired_trash(db, force=True)
    now_dt = datetime.utcnow()
    needle = (search or "").strip().lower()
    items = []
    module_counts = {}

    for spec in TRASH_MODULE_SPECS:
        model = spec["model"]
        rows = (
            db.query(model)
            .execution_options(include_deleted=True)
            .filter(model.is_deleted.is_(True))
            .all()
        )
        if rows:
            module_counts[spec["key"]] = len(rows)
        if module_filter != "all" and module_filter != spec["key"]:
            continue
        for r in rows:
            name_val = str(spec["name_fn"](r) or "")
            detail_val = str(spec["detail_fn"](r) or "")
            if needle and needle not in name_val.lower() and needle not in detail_val.lower() and needle not in spec["label"].lower():
                continue
            days_rem, hrs_rem, exp_lbl = _format_remaining(r.purge_at, now_dt)
            items.append({
                "module": spec["key"],
                "module_label": spec["label"],
                "record_id": r.id,
                "record_name": name_val,
                "record_details": detail_val,
                "deleted_by": r.deleted_by or "Counter 1",
                "deleted_at": r.deleted_at.strftime("%d %b %Y, %I:%M %p") if r.deleted_at else "",
                "deleted_at_ts": r.deleted_at.timestamp() if r.deleted_at else 0,
                "purge_at": r.purge_at.strftime("%d %b %Y, %I:%M %p") if r.purge_at else "",
                "days_remaining": days_rem,
                "hours_remaining": hrs_rem,
                "expires_label": exp_lbl,
            })

    items.sort(key=lambda x: x["deleted_at_ts"], reverse=True)
    for it in items:
        it.pop("deleted_at_ts", None)

    return {
        "total_count": sum(module_counts.values()),
        "filtered_count": len(items),
        "retention_days": RETENTION_DAYS,
        "modules": [{"key": s["key"], "label": s["label"], "count": module_counts.get(s["key"], 0)} for s in TRASH_MODULE_SPECS if module_counts.get(s["key"], 0) > 0],
        "items": items,
    }


def restore_trash_item(
    db: Session,
    *,
    module_key: str,
    record_id: str | int,
    op_name: str,
    op_role: str,
) -> dict:
    """Restore a soft-deleted record within the 7-day retention window."""
    spec = TRASH_SPEC_MAP.get(module_key)
    if not spec:
        raise HTTPException(status_code=404, detail=f"Unknown trash module '{module_key}'")

    model = spec["model"]
    target_id = record_id if model is Doctor else int(record_id)
    row = (
        db.query(model)
        .execution_options(include_deleted=True)
        .filter(model.id == target_id, model.is_deleted.is_(True))
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Deleted record not found or already purged.")

    row.is_deleted = False
    row.deleted_at = None
    row.purge_at = None
    row.deleted_by = ""
    if model is PrinterMaster:
        row.is_active = True
    if model is Payment:
        db.flush()
        recalculate_invoice_balance(db, row.invoice_id)

    rec_name = str(spec["name_fn"](row) or target_id)
    log_deletion_audit(
        db,
        action_type="RESTORE",
        module=module_key,
        record_ref=rec_name,
        affected_count=1,
        skipped_count=0,
        performed_by=op_name,
        operator_role=op_role,
        notes=f"Restored {spec['label']} record '{rec_name}' within 7-day recovery window.",
    )
    db.commit()
    return {"status": "restored", "message": f"Restored '{rec_name}' back to {spec['label']}."}


def restore_all_trash_items(
    db: Session,
    *,
    module_key: str,
    op_name: str,
    op_role: str,
) -> dict:
    """Bulk restore all deleted records (for a specific module or all modules) within 7 days."""
    specs = TRASH_MODULE_SPECS if module_key == "all" else ([TRASH_SPEC_MAP[module_key]] if module_key in TRASH_SPEC_MAP else [])
    if not specs:
        raise HTTPException(status_code=404, detail=f"Unknown trash module '{module_key}'")

    restored_count = 0
    payment_invoice_ids = set()

    for spec in specs:
        model = spec["model"]
        rows = (
            db.query(model)
            .execution_options(include_deleted=True)
            .filter(model.is_deleted.is_(True))
            .all()
        )
        for row in rows:
            row.is_deleted = False
            row.deleted_at = None
            row.purge_at = None
            row.deleted_by = ""
            if model is PrinterMaster:
                row.is_active = True
            if model is Payment:
                payment_invoice_ids.add(row.invoice_id)
            restored_count += 1

    if payment_invoice_ids:
        db.flush()
        for inv_id in payment_invoice_ids:
            recalculate_invoice_balance(db, inv_id)

    if restored_count > 0:
        log_deletion_audit(
            db,
            action_type="RESTORE_ALL",
            module=module_key,
            record_ref="ALL",
            affected_count=restored_count,
            skipped_count=0,
            performed_by=op_name,
            operator_role=op_role,
            notes=f"Restored {restored_count} record(s) from 7-Day Recovery Bin.",
        )
        db.commit()

    return {
        "status": "restored",
        "restored_count": restored_count,
        "message": f"Restored {restored_count} record(s) back to active software lists." if restored_count else "Trash bin is empty.",
    }


def permanent_delete_trash_item(
    db: Session,
    *,
    module_key: str,
    record_id: str | int,
    op_name: str,
    op_role: str,
) -> dict:
    """Admin-only permanent delete of a single item already in Trash."""
    spec = TRASH_SPEC_MAP.get(module_key)
    if not spec:
        raise HTTPException(status_code=404, detail=f"Unknown trash module '{module_key}'")

    model = spec["model"]
    target_id = record_id if model is Doctor else int(record_id)
    row = (
        db.query(model)
        .execution_options(include_deleted=True)
        .filter(model.id == target_id, model.is_deleted.is_(True))
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Trash record not found.")

    rec_name = str(spec["name_fn"](row) or target_id)
    try:
        db.delete(row)
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"Cannot permanently delete '{rec_name}' yet: it is referenced by another active or in-trash record. Wait for dependent records to purge first.",
        )

    log_deletion_audit(
        db,
        action_type="PERMANENT",
        module=module_key,
        record_ref=rec_name,
        affected_count=1,
        skipped_count=0,
        performed_by=op_name,
        operator_role=op_role,
        notes=f"Permanently deleted '{rec_name}' from 7-Day Recovery Bin.",
    )
    db.commit()
    return {"status": "purged", "message": f"Permanently deleted '{rec_name}'."}
