import re
from datetime import datetime, date, timedelta
from typing import Optional, Tuple
from sqlalchemy.orm import Session
from sqlalchemy import func
from app.models.models import (
    Invoice,
    InvoiceItem,
    Payment,
    LabOrder,
    PathologyTest,
    PathologyPackage,
    PhysioTherapy,
    PhysioSession,
    PhysioPackage,
    PanchakarmaTreatment,
    PanchakarmaSession,
    PanchakarmaPackage,
    Patient,
    ClinicSetting,
    PaymentMode,
    Counter,
    User,
)
from app.schemas.schemas import InvoiceCreate, PaymentCreate


def resolve_billing_counter(
    db: Session,
    requested_counter_id: Optional[int] = None,
    current_user: Optional[User] = None,
) -> tuple[Optional[int], str, Optional[Counter]]:
    """Resolve active billing counter: Staff with fixed counter -> requested -> user assigned -> clinic default."""
    role_upper = (current_user.role or "").upper() if current_user else ""
    assigned_id = getattr(current_user, "assigned_counter_id", None) if current_user else None

    if current_user and assigned_id and role_upper not in ("ADMIN", "OWNER"):
        c = db.query(Counter).filter(Counter.id == assigned_id, Counter.is_active.is_(True)).first()
        if c:
            return c.id, c.name, c

    if requested_counter_id is not None:
        c = db.query(Counter).filter(Counter.id == requested_counter_id, Counter.is_active.is_(True)).first()
        if not c:
            raise ValueError("Selected billing counter is invalid or inactive")
        return c.id, c.name, c

    if assigned_id:
        c = db.query(Counter).filter(Counter.id == assigned_id, Counter.is_active.is_(True)).first()
        if c:
            return c.id, c.name, c

    default_c = (
        db.query(Counter)
        .filter(Counter.is_default.is_(True), Counter.is_active.is_(True))
        .order_by(Counter.id.asc())
        .first()
    )
    if not default_c:
        default_c = db.query(Counter).filter(Counter.is_active.is_(True)).order_by(Counter.id.asc()).first()
    if default_c:
        return default_c.id, default_c.name, default_c

    s = _get_clinic_settings(db)
    fallback_name = s.operator_name if s and s.operator_name else "Counter 1"
    return None, fallback_name, None

ITEM_TYPE_TO_DEPT = {
    "pathology_test": "Pathology",
    "pathology_package": "Pathology",
    "physio_therapy": "Physiotherapy",
    "physio_package": "Physiotherapy",
    "panchakarma_treatment": "Panchakarma",
    "panchakarma_package": "Panchakarma",
}


def _verify_catalog_item_department(db: Session, item_type: str, item_code: str, item_name: str) -> tuple[str, float]:
    canonical_dept = ITEM_TYPE_TO_DEPT.get(item_type)
    if not canonical_dept:
        raise ValueError(f"Unsupported item type '{item_type}'")

    model_map = {
        "pathology_test": PathologyTest,
        "pathology_package": PathologyPackage,
        "physio_therapy": PhysioTherapy,
        "physio_package": PhysioPackage,
        "panchakarma_treatment": PanchakarmaTreatment,
        "panchakarma_package": PanchakarmaPackage,
    }
    model_cls = model_map[item_type]
    rec = (
        db.query(model_cls)
        .filter(model_cls.code == item_code, model_cls.status == "ACTIVE")
        .first()
    )
    if not rec:
        raise ValueError(
            f"Service '{item_name}' ({item_code}) was not found as an active {canonical_dept} service"
        )
    return canonical_dept, float(getattr(rec, "gst_rate", 0.0) or 0.0)


def build_invoice_tax_summary(inv: Invoice) -> dict:
    """Group taxable GST (> 0%) items on an invoice by rate, splitting each rate equally into CGST and SGST."""
    taxable_total = float(getattr(inv, "taxable_amount", 0.0) or 0.0)
    if taxable_total == 0.0 and inv.subtotal > 0:
        taxable_total = round(max(0.0, inv.subtotal - inv.discount_amount), 2)

    groups = {}
    for it in inv.items or []:
        rate = float(getattr(it, "gst_rate", 0.0) or 0.0)
        if rate <= 0:
            continue
        if rate not in groups:
            groups[rate] = {
                "gst_rate": rate,
                "cgst_rate": round(rate / 2.0, 2),
                "sgst_rate": round(rate / 2.0, 2),
                "taxable_amount": 0.0,
                "cgst_amount": 0.0,
                "sgst_amount": 0.0,
                "gst_amount": 0.0,
            }
        g = groups[rate]
        item_taxable = float(getattr(it, "taxable_amount", None) or it.line_total or 0.0)
        g["taxable_amount"] = round(g["taxable_amount"] + item_taxable, 2)
        g["cgst_amount"] = round(g["cgst_amount"] + float(getattr(it, "cgst_amount", 0.0) or 0.0), 2)
        g["sgst_amount"] = round(g["sgst_amount"] + float(getattr(it, "sgst_amount", 0.0) or 0.0), 2)
        g["gst_amount"] = round(g["gst_amount"] + float(getattr(it, "gst_amount", 0.0) or 0.0), 2)

    breakdown = [groups[r] for r in sorted(groups.keys())]
    return {
        "taxable_amount": round(taxable_total, 2),
        "cgst_amount": round(float(getattr(inv, "cgst_amount", 0.0) or 0.0), 2),
        "sgst_amount": round(float(getattr(inv, "sgst_amount", 0.0) or 0.0), 2),
        "gst_amount": round(float(getattr(inv, "gst_amount", 0.0) or 0.0), 2),
        "tax_breakdown": breakdown,
    }


def _get_clinic_settings(db: Session) -> Optional[ClinicSetting]:
    return db.query(ClinicSetting).order_by(ClinicSetting.id.asc()).first()


def resolve_date_range(
    period: str,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
) -> Tuple[Optional[datetime], Optional[datetime]]:
    """Resolve named period presets or custom YYYY-MM-DD bounds to datetime range."""
    today = date.today()
    p = (period or "this_month").lower()

    if p == "today":
        start = datetime.combine(today, datetime.min.time())
        end = datetime.combine(today, datetime.max.time())
        return start, end
    if p == "yesterday":
        y = today - timedelta(days=1)
        return datetime.combine(y, datetime.min.time()), datetime.combine(y, datetime.max.time())
    if p == "this_week":
        start_d = today - timedelta(days=today.weekday())
        return datetime.combine(start_d, datetime.min.time()), datetime.combine(today, datetime.max.time())
    if p == "this_month":
        start_d = today.replace(day=1)
        return datetime.combine(start_d, datetime.min.time()), datetime.combine(today, datetime.max.time())
    if p == "last_month":
        first_this = today.replace(day=1)
        last_prev = first_this - timedelta(days=1)
        first_prev = last_prev.replace(day=1)
        return datetime.combine(first_prev, datetime.min.time()), datetime.combine(last_prev, datetime.max.time())
    if p == "this_quarter":
        q_month = ((today.month - 1) // 3) * 3 + 1
        start_d = today.replace(month=q_month, day=1)
        return datetime.combine(start_d, datetime.min.time()), datetime.combine(today, datetime.max.time())
    if p == "this_year":
        start_d = today.replace(month=1, day=1)
        return datetime.combine(start_d, datetime.min.time()), datetime.combine(today, datetime.max.time())
    if p == "custom" and from_date and to_date:
        try:
            fd = datetime.strptime(from_date, "%Y-%m-%d")
            td = datetime.strptime(to_date, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
            return fd, td
        except ValueError:
            pass
    return None, None


def get_next_invoice_no(db: Session) -> str:
    year = date.today().year
    s = _get_clinic_settings(db)
    prefix = (s.invoice_prefix if s and s.invoice_prefix else f"INV-{year}-")
    count = db.query(func.count(Invoice.id)).execution_options(include_deleted=True).scalar() or 0
    return f"{prefix}{count + 101:05d}"


def get_next_receipt_no(db: Session) -> str:
    year = date.today().year
    s = _get_clinic_settings(db)
    prefix = (s.receipt_prefix if s and s.receipt_prefix else f"RC-{year}-")
    count = db.query(func.count(Payment.id)).execution_options(include_deleted=True).scalar() or 0
    return f"{prefix}{count + 101:05d}"


def get_next_order_no(db: Session) -> str:
    year = date.today().year
    count = db.query(func.count(LabOrder.id)).execution_options(include_deleted=True).scalar() or 0
    return f"ORD-{year}-{count + 1:03d}"


def get_next_patient_code(db: Session) -> str:
    year = date.today().year
    count = db.query(func.count(Patient.id)).execution_options(include_deleted=True).scalar() or 0
    return f"PAT-{year}-{count + 1:03d}"


def create_invoice_transaction(
    db: Session,
    payload: InvoiceCreate,
    current_user: Optional[User] = None,
) -> dict:
    """Create invoice, line items, optional payment receipt, lab order, and therapy sessions atomically."""
    patient = db.query(Patient).filter(Patient.id == payload.patient_id).first()
    if not patient:
        raise ValueError("Selected patient does not exist")

    invoice_dept = payload.department or "Common"
    resolved_items = []
    for item in payload.items:
        canonical_dept, canonical_gst_rate = _verify_catalog_item_department(
            db, item.item_type, item.item_code, item.item_name
        )
        if item.department and item.department != canonical_dept:
            raise ValueError(
                f"Service '{item.item_name}' belongs to {canonical_dept}, not {item.department}"
            )
        if invoice_dept != "Common" and canonical_dept != invoice_dept:
            raise ValueError(
                f"Cross-department billing blocked: '{item.item_name}' belongs to {canonical_dept} "
                f"and cannot be billed under {invoice_dept}"
            )
        resolved_items.append((item, canonical_dept, canonical_gst_rate))

    subtotal = round(sum(round(item.unit_price * item.quantity, 2) for item, _, _ in resolved_items), 2)
    if payload.discount_type == "PERCENT":
        pct = min(max(payload.discount_value, 0.0), 100.0)
        discount_amount = round(subtotal * (pct / 100.0), 2)
    else:
        discount_amount = round(min(max(payload.discount_value, 0.0), subtotal), 2)

    taxable_amount = round(max(0.0, subtotal - discount_amount), 2)

    # Allocate discount proportionally across line items so GST is computed on net taxable value
    computed_lines = []
    allocated_taxable_sum = 0.0
    for idx, (item, item_dept, gst_rate) in enumerate(resolved_items):
        line_total = round(item.unit_price * item.quantity, 2)
        if subtotal <= 0 or discount_amount <= 0:
            item_taxable = line_total
        elif idx == len(resolved_items) - 1:
            item_taxable = round(max(0.0, taxable_amount - allocated_taxable_sum), 2)
        else:
            item_disc = round(discount_amount * (line_total / subtotal), 2)
            item_taxable = round(max(0.0, line_total - item_disc), 2)
        allocated_taxable_sum = round(allocated_taxable_sum + item_taxable, 2)

        half_rate = round(gst_rate / 2.0, 2) if gst_rate > 0 else 0.0
        item_cgst = round(item_taxable * (half_rate / 100.0), 2) if gst_rate > 0 else 0.0
        item_sgst = item_cgst
        item_gst = round(item_cgst + item_sgst, 2)
        computed_lines.append({
            "item": item,
            "dept": item_dept,
            "line_total": line_total,
            "taxable": item_taxable,
            "gst_rate": gst_rate,
            "cgst_rate": half_rate,
            "sgst_rate": half_rate,
            "cgst_amount": item_cgst,
            "sgst_amount": item_sgst,
            "gst_amount": item_gst,
            "total_amount": round(item_taxable + item_gst, 2),
        })

    # Compute rate-grouped CGST/SGST totals and ensure equal CGST/SGST split
    cgst_amount = round(sum(ln["cgst_amount"] for ln in computed_lines), 2)
    sgst_amount = cgst_amount
    gst_amount = round(cgst_amount + sgst_amount, 2)
    net_amount = round(taxable_amount + gst_amount, 2)
    paid_amount = round(min(max(payload.paid_amount, 0.0), net_amount), 2)
    due_amount = round(max(0.0, net_amount - paid_amount), 2)

    if due_amount == 0:
        status = "PAID"
    elif paid_amount > 0:
        status = "PARTIAL"
    else:
        status = "UNPAID"

    now_dt = datetime.now()
    s = _get_clinic_settings(db)
    inv_prefix = s.invoice_prefix if s and s.invoice_prefix else f"INV-{date.today().year}-"
    rc_prefix = s.receipt_prefix if s and s.receipt_prefix else f"RC-{date.today().year}-"
    resolved_counter_id, operator_label, _ = resolve_billing_counter(
        db, getattr(payload, "counter_id", None), current_user
    )

    inv_no = get_next_invoice_no(db)
    # Ensure uniqueness if rows were deleted or prefix changed
    while db.query(Invoice).execution_options(include_deleted=True).filter(Invoice.invoice_no == inv_no).first():
        m = re.search(r"(\d+)$", inv_no)
        suffix = (
            (int(m.group(1)) + 1)
            if m
            else (db.query(func.count(Invoice.id)).execution_options(include_deleted=True).scalar() or 0) + 102
        )
        inv_no = f"{inv_prefix}{suffix:05d}"

    invoice = Invoice(
        invoice_no=inv_no,
        patient_id=patient.id,
        doctor_id=payload.doctor_id if payload.doctor_id else None,
        invoice_date=now_dt,
        subtotal=subtotal,
        discount_type=payload.discount_type,
        discount_value=payload.discount_value,
        discount_amount=discount_amount,
        taxable_amount=taxable_amount,
        cgst_amount=cgst_amount,
        sgst_amount=sgst_amount,
        gst_amount=gst_amount,
        net_amount=net_amount,
        paid_amount=paid_amount,
        due_amount=due_amount,
        status=status,
        department=invoice_dept,
        counter_id=resolved_counter_id,
        created_by=operator_label,
    )
    db.add(invoice)
    db.flush()

    pathology_total = 0.0
    has_pathology = False

    for ln in computed_lines:
        item = ln["item"]
        line_total = ln["line_total"]
        db.add(InvoiceItem(
            invoice_id=invoice.id,
            item_type=item.item_type,
            department=ln["dept"],
            item_code=item.item_code,
            item_name=item.item_name,
            category=item.category or "",
            unit_price=item.unit_price,
            quantity=item.quantity,
            line_total=line_total,
            taxable_amount=ln["taxable"],
            gst_rate=ln["gst_rate"],
            cgst_rate=ln["cgst_rate"],
            sgst_rate=ln["sgst_rate"],
            cgst_amount=ln["cgst_amount"],
            sgst_amount=ln["sgst_amount"],
            gst_amount=ln["gst_amount"],
            total_amount=ln["total_amount"],
        ))
        if item.item_type in ("pathology_test", "pathology_package"):
            has_pathology = True
            pathology_total += line_total
        elif item.item_type == "physio_package":
            pkg = db.query(PhysioPackage).filter(PhysioPackage.code == item.item_code).first()
            total_s = pkg.sessions_count if pkg else 1
            val = pkg.per_session_rate if pkg else item.unit_price
            db.add(PhysioSession(
                invoice_id=invoice.id,
                patient_id=patient.id,
                package_id=pkg.id if pkg else None,
                protocol_name=item.item_name,
                session_number=1,
                total_sessions=total_s,
                therapist_name="Dr. Rohit Mathur (PT)",
                scheduled_at=now_dt + timedelta(hours=1),
                case_notes=item.item_name,
                session_value=val,
                status="SCHEDULED",
            ))
        elif item.item_type == "physio_therapy":
            db.add(PhysioSession(
                invoice_id=invoice.id,
                patient_id=patient.id,
                package_id=None,
                protocol_name=item.item_name,
                session_number=1,
                total_sessions=item.quantity,
                therapist_name="Dr. Sneha Roy (PT)",
                scheduled_at=now_dt + timedelta(hours=1),
                case_notes=item.item_name,
                session_value=item.unit_price,
                status="SCHEDULED",
            ))
        elif item.item_type == "panchakarma_package":
            pkg = db.query(PanchakarmaPackage).filter(PanchakarmaPackage.code == item.item_code).first()
            total_s = pkg.sessions_count if pkg else 1
            val = pkg.per_session_rate if pkg else item.unit_price
            db.add(PanchakarmaSession(
                invoice_id=invoice.id,
                patient_id=patient.id,
                package_id=pkg.id if pkg else None,
                protocol_name=item.item_name,
                session_number=1,
                total_sessions=total_s,
                therapist_name="Vaidya Ananya Joshi",
                scheduled_at=now_dt + timedelta(hours=1),
                case_notes=item.item_name,
                session_value=val,
                status="SCHEDULED",
            ))
        elif item.item_type == "panchakarma_treatment":
            db.add(PanchakarmaSession(
                invoice_id=invoice.id,
                patient_id=patient.id,
                package_id=None,
                protocol_name=item.item_name,
                session_number=1,
                total_sessions=item.quantity,
                therapist_name="Vaidya Ananya Joshi",
                scheduled_at=now_dt + timedelta(hours=1),
                case_notes=item.item_name,
                session_value=item.unit_price,
                status="SCHEDULED",
            ))

    receipt = None
    if paid_amount > 0:
        valid_mode = db.query(PaymentMode).filter(PaymentMode.name == payload.payment_mode, PaymentMode.is_active.is_(True)).first()
        if not valid_mode and db.query(PaymentMode).count() > 0:
            raise ValueError(f"Invalid or inactive payment mode '{payload.payment_mode}'")
        rc_no = get_next_receipt_no(db)
        while db.query(Payment).execution_options(include_deleted=True).filter(Payment.receipt_no == rc_no).first():
            m = re.search(r"(\d+)$", rc_no)
            suffix = (
                (int(m.group(1)) + 1)
                if m
                else (db.query(func.count(Payment.id)).execution_options(include_deleted=True).scalar() or 0) + 102
            )
            rc_no = f"{rc_prefix}{suffix:05d}"

        receipt = Payment(
            receipt_no=rc_no,
            invoice_id=invoice.id,
            patient_id=patient.id,
            amount=paid_amount,
            mode=payload.payment_mode,
            reference_id=payload.reference_id or "",
            notes=payload.notes or "Counter billing payment",
            balance_after=due_amount,
            counter_id=resolved_counter_id,
            received_by=operator_label,
            paid_at=now_dt,
        )
        db.add(receipt)

    if has_pathology:
        ord_no = get_next_order_no(db)
        while db.query(LabOrder).execution_options(include_deleted=True).filter(LabOrder.order_no == ord_no).first():
            suffix = int(ord_no.split("-")[-1]) + 1
            ord_no = f"ORD-{date.today().year}-{suffix:03d}"

        db.add(LabOrder(
            order_no=ord_no,
            invoice_id=invoice.id,
            patient_id=patient.id,
            doctor_id=invoice.doctor_id,
            order_date=now_dt,
            amount=pathology_total,
            status="SAMPLE COLLECTED",
        ))

    patient.last_visit = date.today()
    db.commit()
    db.refresh(invoice)
    return {
        "invoice_id": invoice.id,
        "invoice_no": invoice.invoice_no,
        "department": invoice.department,
        "taxable_amount": invoice.taxable_amount,
        "cgst_amount": invoice.cgst_amount,
        "sgst_amount": invoice.sgst_amount,
        "gst_amount": invoice.gst_amount,
        "net_amount": invoice.net_amount,
        "counter_id": invoice.counter_id,
        "counter_name": invoice.created_by,
        "receipt_no": receipt.receipt_no if receipt else None,
        "status": invoice.status,
    }


def record_payment_transaction(
    db: Session,
    payload: PaymentCreate,
    current_user: Optional[User] = None,
) -> dict:
    """Settle partial or full outstanding balance on an existing invoice."""
    invoice = db.query(Invoice).filter(Invoice.id == payload.invoice_id).first()
    if not invoice:
        raise ValueError("Invoice not found")
    if invoice.due_amount <= 0:
        raise ValueError("Invoice is already fully settled")
    if payload.amount > invoice.due_amount:
        raise ValueError(f"Payment amount cannot exceed outstanding due (₹{invoice.due_amount:,.2f})")

    valid_mode = db.query(PaymentMode).filter(PaymentMode.name == payload.mode, PaymentMode.is_active.is_(True)).first()
    if not valid_mode and db.query(PaymentMode).count() > 0:
        raise ValueError(f"Invalid or inactive payment mode '{payload.mode}'")

    now_dt = datetime.now()
    s = _get_clinic_settings(db)
    rc_prefix = s.receipt_prefix if s and s.receipt_prefix else f"RC-{date.today().year}-"
    resolved_counter_id, operator_label, _ = resolve_billing_counter(
        db, getattr(payload, "counter_id", None), current_user
    )

    rc_no = get_next_receipt_no(db)
    while db.query(Payment).execution_options(include_deleted=True).filter(Payment.receipt_no == rc_no).first():
        m = re.search(r"(\d+)$", rc_no)
        suffix = (
            (int(m.group(1)) + 1)
            if m
            else (db.query(func.count(Payment.id)).execution_options(include_deleted=True).scalar() or 0) + 102
        )
        rc_no = f"{rc_prefix}{suffix:05d}"

    new_paid = round(invoice.paid_amount + payload.amount, 2)
    new_due = round(max(0.0, invoice.net_amount - new_paid), 2)
    invoice.paid_amount = new_paid
    invoice.due_amount = new_due
    invoice.status = "PAID" if new_due == 0 else "PARTIAL"

    payment = Payment(
        receipt_no=rc_no,
        invoice_id=invoice.id,
        patient_id=invoice.patient_id,
        amount=payload.amount,
        mode=payload.mode,
        reference_id=payload.reference_id or "",
        notes=payload.notes or "",
        balance_after=new_due,
        counter_id=resolved_counter_id,
        received_by=operator_label,
        paid_at=now_dt,
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)
    return {
        "payment_id": payment.id,
        "receipt_no": payment.receipt_no,
        "invoice_id": invoice.id,
        "invoice_no": invoice.invoice_no,
        "balance_after": new_due,
        "status": invoice.status,
    }
