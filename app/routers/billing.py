from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, joinedload
from app.core.database import get_db
from app.core.dependencies import require_active_user
from app.models.models import (
    Invoice,
    Payment,
    LabOrder,
    PhysioSession,
    PanchakarmaSession,
    PathologyTest,
    PathologyPackage,
    PhysioTherapy,
    PhysioPackage,
    PanchakarmaTreatment,
    PanchakarmaPackage,
    PaymentMode,
    User,
)
from app.schemas.schemas import InvoiceCreate, PaymentCreate
from app.services.billing_service import (
    build_invoice_tax_summary,
    get_next_invoice_no,
    create_invoice_transaction,
    record_payment_transaction,
)
from app.services.delete_guard import (
    execute_bulk_soft_delete,
    execute_single_soft_delete,
    recalculate_invoice_balance,
    require_bulk_delete_enabled,
    require_delete_enabled,
)

router = APIRouter(prefix="/api", tags=["billing"])


def _num_to_words_indian(num: float) -> str:
    n = int(round(num))
    if n == 0:
        return "Zero Rupees Only"
    ones = [
        "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
        "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
        "Seventeen", "Eighteen", "Nineteen",
    ]
    tens = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]

    def two_digits(val: int) -> str:
        if val < 20:
            return ones[val]
        return (tens[val // 10] + (" " + ones[val % 10] if val % 10 else "")).strip()

    def three_digits(val: int) -> str:
        if val < 100:
            return two_digits(val)
        return (ones[val // 100] + " Hundred" + (" " + two_digits(val % 100) if val % 100 else "")).strip()

    parts = []
    crore = n // 10000000
    n %= 10000000
    lakh = n // 100000
    n %= 100000
    thousand = n // 1000
    n %= 1000
    if crore:
        parts.append(two_digits(crore) + " Crore")
    if lakh:
        parts.append(two_digits(lakh) + " Lakh")
    if thousand:
        parts.append(two_digits(thousand) + " Thousand")
    if n:
        parts.append(three_digits(n))
    return " ".join(parts) + " Rupees Only"


@router.get("/billing/next-invoice-no")
def next_invoice_no(db: Session = Depends(get_db)):
    return {"invoice_no": get_next_invoice_no(db)}


@router.get("/billing/catalog")
def search_billable_catalog(
    q: str = Query(""),
    department: str = Query("common"),
    db: Session = Depends(get_db),
):
    term = (q or "").strip().lower()
    dept_norm = (department or "common").strip().lower()
    dept_filter_map = {
        "pathology": "Pathology",
        "physiotherapy": "Physiotherapy",
        "panchakarma": "Panchakarma",
    }
    target_dept = dept_filter_map.get(dept_norm)
    catalog = []

    if target_dept in (None, "Pathology"):
        for t in (
            db.query(PathologyTest)
            .filter(PathologyTest.status == "ACTIVE")
            .order_by(PathologyTest.id.asc())
            .all()
        ):
            catalog.append({
                "item_type": "pathology_test",
                "department": "Pathology",
                "badge": "PATHOLOGY TEST",
                "code": t.code,
                "name": t.name,
                "category": t.category,
                "price": t.price,
                "gst_rate": float(getattr(t, "gst_rate", 0.0) or 0.0),
            })
        for p in (
            db.query(PathologyPackage)
            .filter(PathologyPackage.status == "ACTIVE")
            .order_by(PathologyPackage.id.asc())
            .all()
        ):
            catalog.append({
                "item_type": "pathology_package",
                "department": "Pathology",
                "badge": "PATHOLOGY PACKAGE",
                "code": p.code,
                "name": p.name,
                "category": "Health Package",
                "price": p.offer_price,
                "gst_rate": float(getattr(p, "gst_rate", 0.0) or 0.0),
            })

    if target_dept in (None, "Physiotherapy"):
        for th in (
            db.query(PhysioTherapy)
            .filter(PhysioTherapy.status == "ACTIVE")
            .order_by(PhysioTherapy.id.asc())
            .all()
        ):
            catalog.append({
                "item_type": "physio_therapy",
                "department": "Physiotherapy",
                "badge": "PHYSIO MODALITY",
                "code": th.code,
                "name": th.name,
                "category": th.category,
                "price": th.rate,
                "gst_rate": float(getattr(th, "gst_rate", 0.0) or 0.0),
            })
        for pp in (
            db.query(PhysioPackage)
            .filter(PhysioPackage.status == "ACTIVE")
            .order_by(PhysioPackage.id.asc())
            .all()
        ):
            catalog.append({
                "item_type": "physio_package",
                "department": "Physiotherapy",
                "badge": "PHYSIO PACKAGE",
                "code": pp.code,
                "name": pp.name,
                "category": "Physio Package",
                "price": pp.package_price,
                "gst_rate": float(getattr(pp, "gst_rate", 0.0) or 0.0),
            })

    if target_dept in (None, "Panchakarma"):
        for pt in (
            db.query(PanchakarmaTreatment)
            .filter(PanchakarmaTreatment.status == "ACTIVE")
            .order_by(PanchakarmaTreatment.id.asc())
            .all()
        ):
            catalog.append({
                "item_type": "panchakarma_treatment",
                "department": "Panchakarma",
                "badge": "PANCHAKARMA",
                "code": pt.code,
                "name": pt.name,
                "category": pt.category,
                "price": pt.rate,
                "gst_rate": float(getattr(pt, "gst_rate", 0.0) or 0.0),
            })
        for pk in (
            db.query(PanchakarmaPackage)
            .filter(PanchakarmaPackage.status == "ACTIVE")
            .order_by(PanchakarmaPackage.id.asc())
            .all()
        ):
            catalog.append({
                "item_type": "panchakarma_package",
                "department": "Panchakarma",
                "badge": "PANCHAKARMA PKG",
                "code": pk.code,
                "name": pk.name,
                "category": "Panchakarma Package",
                "price": pk.package_price,
                "gst_rate": float(getattr(pk, "gst_rate", 0.0) or 0.0),
            })

    if term:
        catalog = [
            c for c in catalog
            if term in c["code"].lower()
            or term in c["name"].lower()
            or term in c["category"].lower()
            or term in c["department"].lower()
        ]
    return {"items": catalog[:200]}


@router.get("/invoices")
def list_invoices(
    search: str = Query(""),
    status: str = Query("all"),
    department: str = Query("all"),
    counter_id: str = Query("all"),
    outstanding_only: bool = Query(False),
    db: Session = Depends(get_db),
):
    invs = (
        db.query(Invoice)
        .options(joinedload(Invoice.patient), joinedload(Invoice.doctor), joinedload(Invoice.items))
        .order_by(Invoice.id.asc())
        .all()
    )

    total_invoiced = sum(i.net_amount for i in invs)
    total_collected = sum(i.paid_amount for i in invs)
    total_receivables = sum(i.due_amount for i in invs)
    pending_invs = [i for i in invs if i.due_amount > 0]
    partial_count = sum(1 for i in pending_invs if i.status == "PARTIAL")
    unpaid_count = sum(1 for i in pending_invs if i.status == "UNPAID")
    partial_collected_sum = sum(i.paid_amount for i in pending_invs if i.status == "PARTIAL")

    filtered = pending_invs if outstanding_only else invs
    if status != "all":
        filtered = [i for i in filtered if i.status == status]
    if department and department.lower() != "all":
        dept_target = department.strip().lower()
        filtered = [i for i in filtered if (i.department or "Common").lower() == dept_target]
    if counter_id and counter_id.lower() != "all" and counter_id.isdigit():
        cid = int(counter_id)
        filtered = [i for i in filtered if getattr(i, "counter_id", None) == cid]
    if search.strip():
        q = search.strip().lower()
        filtered = [
            i for i in filtered
            if q in i.invoice_no.lower()
            or (i.patient and (q in i.patient.full_name.lower() or q in i.patient.mobile.lower() or q in i.patient.patient_code.lower()))
        ]

    return {
        "kpis": {
            "total_count": len(invs),
            "total_invoiced": round(total_invoiced, 2),
            "total_collected": round(total_collected, 2),
            "total_receivables": round(total_receivables, 2),
            "pending_count": len(pending_invs),
            "partial_count": partial_count,
            "unpaid_count": unpaid_count,
            "partial_collected_sum": round(partial_collected_sum, 2),
        },
        "items": [
            {
                "id": i.id,
                "invoice_no": i.invoice_no,
                "date_str": i.invoice_date.strftime("%d %b %Y"),
                "time_str": i.invoice_date.strftime("%I:%M %p"),
                "patient_id": i.patient_id,
                "patient_name": i.patient.full_name if i.patient else "",
                "patient_code": i.patient.patient_code if i.patient else "",
                "patient_mobile": i.patient.mobile if i.patient else "",
                "doctor_name": i.doctor.name if i.doctor else "Direct Walk-in",
                "department": i.department or "Common",
                "counter_id": getattr(i, "counter_id", None),
                "counter_name": i.created_by,
                "item_departments": sorted({it.department for it in i.items if it.department}),
                "items_count": len(i.items),
                "subtotal": i.subtotal,
                "discount_amount": i.discount_amount,
                "taxable_amount": float(getattr(i, "taxable_amount", None) or max(0.0, i.subtotal - i.discount_amount)),
                "cgst_amount": float(getattr(i, "cgst_amount", 0.0) or 0.0),
                "sgst_amount": float(getattr(i, "sgst_amount", 0.0) or 0.0),
                "gst_amount": float(getattr(i, "gst_amount", 0.0) or 0.0),
                "net_amount": i.net_amount,
                "paid_amount": i.paid_amount,
                "due_amount": i.due_amount,
                "status": i.status,
            }
            for i in filtered
        ],
    }


@router.post("/invoices", status_code=201)
def create_invoice(
    payload: InvoiceCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_active_user),
):
    try:
        return create_invoice_transaction(db, payload, current_user=current_user)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/invoices/{invoice_id}/receipt-preview")
def get_receipt_preview(
    invoice_id: int,
    payment_id: int | None = Query(None),
    db: Session = Depends(get_db),
):
    inv = (
        db.query(Invoice)
        .options(
            joinedload(Invoice.patient),
            joinedload(Invoice.doctor),
            joinedload(Invoice.items),
            joinedload(Invoice.payments),
        )
        .filter(Invoice.id == invoice_id)
        .first()
    )
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")

    sorted_pays = sorted(inv.payments, key=lambda p: (p.paid_at, p.id))
    target_pay = None
    if payment_id is not None:
        target_pay = next((p for p in sorted_pays if p.id == payment_id), None)
    elif sorted_pays:
        target_pay = sorted_pays[-1]

    if target_pay:
        idx = sorted_pays.index(target_pay)
        prev_paid = round(sum(p.amount for p in sorted_pays[:idx]), 2)
        this_paid = target_pay.amount
        total_paid = round(prev_paid + this_paid, 2)
        balance_due = round(max(0.0, inv.net_amount - total_paid), 2)
        receipt_no = target_pay.receipt_no
        mode_str = target_pay.mode.upper() + (f" (Ref: {target_pay.reference_id})" if target_pay.reference_id else "")
        pay_mode = target_pay.mode
        pay_date = target_pay.paid_at
    else:
        prev_paid = 0.0
        this_paid = 0.0
        total_paid = 0.0
        balance_due = inv.due_amount
        receipt_no = f"RC-2026-{inv.invoice_no.replace('-', '')}"
        mode_str = "UNPAID"
        pay_mode = "DUE"
        pay_date = inv.invoice_date

    tax_summary = build_invoice_tax_summary(inv)
    return {
        "receipt_no": receipt_no,
        "invoice_no": inv.invoice_no,
        "department": inv.department or "Common",
        "date_str": pay_date.strftime("%d %b %Y"),
        "date_slash": pay_date.strftime("%d/%m/%Y"),
        "time_str": pay_date.strftime("%I:%M %p"),
        "patient": {
            "name": inv.patient.full_name if inv.patient else "",
            "code": inv.patient.patient_code if inv.patient else "",
            "age": inv.patient.age if inv.patient else 0,
            "gender": inv.patient.gender if inv.patient else "",
            "mobile": inv.patient.mobile if inv.patient else "",
            "source": inv.patient.referral_source if inv.patient else "",
            "address": inv.patient.address if inv.patient else "",
        },
        "doctor": {
            "name": inv.doctor.name if inv.doctor else "Direct Walk-in / Self",
            "specialization": inv.doctor.specialization if inv.doctor else "",
            "clinic": inv.doctor.clinic_affiliation if inv.doctor else "",
            "reg_no": inv.doctor.reg_no if inv.doctor else "",
        },
        "items": [
            {
                "code": it.item_code,
                "name": it.item_name,
                "department": it.department or "Common",
                "unit_price": it.unit_price,
                "quantity": it.quantity,
                "line_total": it.line_total,
                "taxable_amount": float(getattr(it, "taxable_amount", None) or it.line_total or 0.0),
                "gst_rate": float(getattr(it, "gst_rate", 0.0) or 0.0),
                "cgst_rate": float(getattr(it, "cgst_rate", 0.0) or 0.0),
                "sgst_rate": float(getattr(it, "sgst_rate", 0.0) or 0.0),
                "cgst_amount": float(getattr(it, "cgst_amount", 0.0) or 0.0),
                "sgst_amount": float(getattr(it, "sgst_amount", 0.0) or 0.0),
                "gst_amount": float(getattr(it, "gst_amount", 0.0) or 0.0),
                "total_amount": float(getattr(it, "total_amount", None) or it.line_total or 0.0),
            }
            for it in inv.items
        ],
        "subtotal": inv.subtotal,
        "discount_amount": inv.discount_amount,
        "taxable_amount": tax_summary["taxable_amount"],
        "cgst_amount": tax_summary["cgst_amount"],
        "sgst_amount": tax_summary["sgst_amount"],
        "gst_amount": tax_summary["gst_amount"],
        "tax_breakdown": tax_summary["tax_breakdown"],
        "net_amount": inv.net_amount,
        "previously_paid": prev_paid,
        "this_payment": this_paid,
        "total_paid": total_paid,
        "balance_due": balance_due,
        "mode_display": mode_str,
        "mode_short": pay_mode,
        "amount_in_words": _num_to_words_indian(this_paid if this_paid > 0 else total_paid),
        "operator": target_pay.received_by if target_pay and getattr(target_pay, "received_by", None) else inv.created_by,
        "counter_id": getattr(target_pay, "counter_id", None) or getattr(inv, "counter_id", None),
    }


@router.get("/payments")
def list_payments(
    search: str = Query(""),
    mode: str = Query("all"),
    counter_id: str = Query("all"),
    db: Session = Depends(get_db),
):
    payments = (
        db.query(Payment)
        .options(joinedload(Payment.patient), joinedload(Payment.invoice))
        .order_by(Payment.id.asc())
        .all()
    )

    total_realized = sum(p.amount for p in payments)
    master_modes = db.query(PaymentMode).order_by(PaymentMode.sort_order.asc(), PaymentMode.id.asc()).all()
    mode_summaries = []
    seen_names = set()
    for m in master_modes:
        seen_names.add(m.name)
        m_list = [p for p in payments if p.mode == m.name]
        mode_summaries.append({
            "mode": m.name,
            "short_label": m.short_label,
            "color_hex": m.color_hex,
            "total": round(sum(p.amount for p in m_list), 2),
            "count": len(m_list),
        })
    for p in payments:
        if p.mode not in seen_names:
            seen_names.add(p.mode)
            m_list = [x for x in payments if x.mode == p.mode]
            mode_summaries.append({
                "mode": p.mode,
                "short_label": p.mode,
                "color_hex": "#64748b",
                "total": round(sum(x.amount for x in m_list), 2),
                "count": len(m_list),
            })

    filtered = payments
    if mode != "all":
        filtered = [p for p in filtered if p.mode == mode]
    if counter_id and counter_id.lower() != "all" and counter_id.isdigit():
        cid = int(counter_id)
        filtered = [p for p in filtered if getattr(p, "counter_id", None) == cid]
    if search.strip():
        q = search.strip().lower()
        filtered = [
            p for p in filtered
            if q in p.receipt_no.lower()
            or q in (p.reference_id or "").lower()
            or (p.invoice and q in p.invoice.invoice_no.lower())
            or (p.patient and q in p.patient.full_name.lower())
        ]

    return {
        "kpis": {
            "total_count": len(payments),
            "total_realized": round(total_realized, 2),
            "mode_summaries": mode_summaries,
        },
        "items": [
            {
                "id": p.id,
                "receipt_no": p.receipt_no,
                "date_str": p.paid_at.strftime("%d %b %Y"),
                "time_str": p.paid_at.strftime("%I:%M %p"),
                "patient_name": p.patient.full_name if p.patient else "",
                "patient_mobile": p.patient.mobile if p.patient else "",
                "invoice_id": p.invoice_id,
                "invoice_no": p.invoice.invoice_no if p.invoice else "",
                "amount": p.amount,
                "mode": p.mode,
                "reference_id": p.reference_id or "—",
                "balance_after": p.balance_after,
                "counter_id": getattr(p, "counter_id", None),
                "received_by": p.received_by or "Counter 1",
            }
            for p in filtered
        ],
    }


@router.post("/payments", status_code=201)
def create_payment(
    payload: PaymentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_active_user),
):
    try:
        return record_payment_transaction(db, payload, current_user=current_user)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/invoices/{invoice_id}")
def delete_invoice(
    invoice_id: int,
    guard=Depends(require_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    inv = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")

    return execute_single_soft_delete(
        db,
        row=inv,
        module_key="invoices",
        record_ref=f"{inv.invoice_no}",
        display_message=f"Invoice '{inv.invoice_no}'",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("/invoices")
def delete_all_invoices(
    guard=Depends(require_bulk_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    rows = db.query(Invoice).order_by(Invoice.id.asc()).all()
    return execute_bulk_soft_delete(
        db,
        rows=rows,
        module_key="invoices",
        module_label="Invoices",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("/payments/{payment_id}")
def delete_payment(
    payment_id: int,
    guard=Depends(require_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    pay = db.query(Payment).filter(Payment.id == payment_id).first()
    if not pay:
        raise HTTPException(status_code=404, detail="Payment receipt not found")

    def _recalc(row):
        db.flush()
        recalculate_invoice_balance(db, row.invoice_id)

    return execute_single_soft_delete(
        db,
        row=pay,
        module_key="payments",
        record_ref=f"{pay.receipt_no}",
        display_message=f"Payment receipt '{pay.receipt_no}'",
        op_name=op_name,
        op_role=op_role,
        after_delete_fn=_recalc,
    )


@router.delete("/payments")
def delete_all_payments(
    guard=Depends(require_bulk_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    rows = db.query(Payment).order_by(Payment.id.asc()).all()

    def _recalc_many(items):
        db.flush()
        for inv_id in {p.invoice_id for p in items}:
            recalculate_invoice_balance(db, inv_id)

    return execute_bulk_soft_delete(
        db,
        rows=rows,
        module_key="payments",
        module_label="Payment Receipts",
        op_name=op_name,
        op_role=op_role,
        after_delete_fn=_recalc_many,
    )
