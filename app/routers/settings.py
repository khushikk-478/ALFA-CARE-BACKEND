from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.dependencies import require_active_user
from app.models.models import ClinicSetting, DeletionAuditLog, User
from app.schemas.schemas import ClinicLogoUpload, ClinicSettingsUpdate, TrashItemAction, TrashRestoreAllAction
from app.services.delete_guard import (
    list_trash_items,
    permanent_delete_trash_item,
    require_admin_or_owner,
    restore_all_trash_items,
    restore_trash_item,
)

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _get_or_create_settings(db: Session) -> ClinicSetting:
    row = db.query(ClinicSetting).order_by(ClinicSetting.id.asc()).first()
    if not row:
        row = ClinicSetting()
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def _serialize(row: ClinicSetting) -> dict:
    return {
        "id": row.id,
        "clinic_name": row.clinic_name,
        "branch_label": row.branch_label,
        "phone": row.phone,
        "email": row.email,
        "address": row.address,
        "gstin": row.gstin,
        "reg_no": row.reg_no,
        "invoice_prefix": row.invoice_prefix,
        "receipt_prefix": row.receipt_prefix,
        "default_payment_mode": row.default_payment_mode,
        "default_print_format": row.default_print_format,
        "default_printer_name": row.default_printer_name or "",
        "receipt_footer": row.receipt_footer,
        "show_doctor_on_receipt": row.show_doctor_on_receipt,
        "operator_name": row.operator_name,
        "operator_initials": row.operator_initials,
        "operator_role": row.operator_role or "Admin",
        "enable_delete_option": bool(row.enable_delete_option),
        "enable_delete_all_records": bool(row.enable_delete_option and row.enable_delete_all_records),
        "enable_export_options": bool(getattr(row, "enable_export_options", True)),
        "default_dark_mode": row.default_dark_mode,
        "logo_data_url": getattr(row, "logo_data_url", "") or "",
        "updated_at": row.updated_at.strftime("%d %b %Y, %I:%M %p") if row.updated_at else "",
    }


@router.get("")
def get_settings(db: Session = Depends(get_db)):
    return _serialize(_get_or_create_settings(db))


@router.put("")
def update_settings(
    payload: ClinicSettingsUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_active_user),
):
    row = _get_or_create_settings(db)
    data = payload.model_dump()
    if not data.get("enable_delete_option"):
        data["enable_delete_all_records"] = False

    changing_delete_flags = (
        bool(data.get("enable_delete_option")) != bool(row.enable_delete_option)
        or bool(data.get("enable_delete_all_records")) != bool(row.enable_delete_all_records)
    )
    if changing_delete_flags and (current_user.role or "").upper() not in ("ADMIN", "OWNER"):
        raise HTTPException(
            status_code=403,
            detail="Only Admin or Owner users can modify global Delete settings.",
        )

    if data.get("logo_data_url") is None:
        data.pop("logo_data_url", None)

    for field, value in data.items():
        setattr(row, field, value)
    row.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(row)
    return _serialize(row)


@router.post("/logo")
def upload_clinic_logo(
    payload: ClinicLogoUpload,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_active_user),
):
    row = _get_or_create_settings(db)
    row.logo_data_url = payload.logo_data_url
    row.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(row)
    return _serialize(row)


@router.delete("/logo")
def remove_clinic_logo(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_active_user),
):
    row = _get_or_create_settings(db)
    row.logo_data_url = ""
    row.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(row)
    return _serialize(row)


@router.get("/audit-logs")
def get_deletion_audit_logs(limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    logs = (
        db.query(DeletionAuditLog)
        .order_by(DeletionAuditLog.id.desc())
        .limit(limit)
        .all()
    )
    return {
        "items": [
            {
                "id": row.id,
                "action_type": row.action_type,
                "module": row.module,
                "record_ref": row.record_ref,
                "affected_count": row.affected_count,
                "skipped_count": row.skipped_count,
                "performed_by": row.performed_by,
                "operator_role": row.operator_role,
                "notes": row.notes or "",
                "created_at": row.created_at.strftime("%d %b %Y, %I:%M:%S %p") if row.created_at else "",
            }
            for row in logs
        ]
    }


@router.get("/trash")
def get_trash_bin(
    module: str = Query("all"),
    search: str = Query(""),
    db: Session = Depends(get_db),
):
    return list_trash_items(db, module_filter=module, search=search)


@router.post("/trash/restore")
def restore_from_trash(
    payload: TrashItemAction,
    db: Session = Depends(get_db),
    guard=Depends(require_admin_or_owner),
):
    _, op_name, op_role = guard
    return restore_trash_item(
        db,
        module_key=payload.module,
        record_id=payload.record_id,
        op_name=op_name,
        op_role=op_role,
    )


@router.post("/trash/restore-all")
def restore_all_from_trash(
    payload: TrashRestoreAllAction,
    db: Session = Depends(get_db),
    guard=Depends(require_admin_or_owner),
):
    _, op_name, op_role = guard
    return restore_all_trash_items(
        db,
        module_key=payload.module,
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("/trash/{module_key}/{record_id}")
def delete_trash_permanently(
    module_key: str,
    record_id: str,
    db: Session = Depends(get_db),
    guard=Depends(require_admin_or_owner),
):
    _, op_name, op_role = guard
    return permanent_delete_trash_item(
        db,
        module_key=module_key,
        record_id=record_id,
        op_name=op_name,
        op_role=op_role,
    )
