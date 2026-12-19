from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, joinedload
from app.core.database import get_db
from app.models.models import PathologyTest, PathologyPackage, PathologyPackageItem, LabOrder, InvoiceItem
from app.schemas.schemas import PathologyTestPayload, PathologyPackagePayload
from app.services.delete_guard import (
    execute_bulk_soft_delete,
    execute_single_soft_delete,
    require_bulk_delete_enabled,
    require_delete_enabled,
)

router = APIRouter(prefix="/api/pathology", tags=["pathology"])


@router.get("/tests")
def list_tests(
    category: str = Query("all"),
    search: str = Query(""),
    db: Session = Depends(get_db),
):
    all_tests = db.query(PathologyTest).order_by(PathologyTest.id.asc()).all()
    categories = sorted({t.category.strip() for t in all_tests if t.category and t.category.strip()})
    tests = all_tests
    if category != "all":
        tests = [t for t in tests if t.category == category]
    if search.strip():
        q = search.strip().lower()
        tests = [
            t for t in tests
            if q in t.code.lower() or q in t.name.lower() or q in (t.parameters_desc or "").lower()
        ]
    return {
        "total_catalog_count": len(all_tests),
        "categories": categories,
        "items": [
            {
                "id": t.id,
                "code": t.code,
                "name": t.name,
                "parameters_desc": t.parameters_desc,
                "category": t.category,
                "sample_type": t.sample_type,
                "tat_hours": t.tat_hours,
                "price": t.price,
                "gst_rate": float(getattr(t, "gst_rate", 0.0) or 0.0),
                "status": t.status,
            }
            for t in tests
        ],
    }


@router.get("/packages")
def list_packages(search: str = Query(""), db: Session = Depends(get_db)):
    pkgs = (
        db.query(PathologyPackage)
        .options(joinedload(PathologyPackage.package_items).joinedload(PathologyPackageItem.test))
        .order_by(PathologyPackage.id.asc())
        .all()
    )
    if search.strip():
        q = search.strip().lower()
        pkgs = [p for p in pkgs if q in p.code.lower() or q in p.name.lower() or q in (p.description or "").lower()]

    items = []
    for p in pkgs:
        savings = round(p.individual_total - p.offer_price, 2)
        pct = round((savings / p.individual_total) * 100) if p.individual_total > 0 else 0
        included = [
            {"code": pi.test.code, "short_name": pi.test.name.split(" ")[0]}
            for pi in p.package_items if pi.test
        ]
        items.append({
            "id": p.id,
            "code": p.code,
            "name": p.name,
            "description": p.description,
            "individual_total": p.individual_total,
            "offer_price": p.offer_price,
            "savings": savings,
            "discount_pct": pct,
            "included_tests": included,
            "test_ids": [pi.test_id for pi in p.package_items if pi.test],
            "gst_rate": float(getattr(p, "gst_rate", 0.0) or 0.0),
            "status": p.status,
        })
    return {
        "total_catalog_count": db.query(PathologyPackage).count(),
        "items": items,
    }


@router.get("/orders")
def list_lab_orders(search: str = Query(""), db: Session = Depends(get_db)):
    orders = (
        db.query(LabOrder)
        .options(joinedload(LabOrder.patient), joinedload(LabOrder.doctor), joinedload(LabOrder.invoice))
        .order_by(LabOrder.id.asc())
        .all()
    )
    if search.strip():
        q = search.strip().lower()
        orders = [
            o for o in orders
            if q in o.order_no.lower()
            or (o.patient and (q in o.patient.full_name.lower() or q in o.patient.patient_code.lower()))
            or (o.doctor and q in o.doctor.name.lower())
        ]
    return {
        "total_count": db.query(LabOrder).count(),
        "items": [
            {
                "id": o.id,
                "order_no": o.order_no,
                "invoice_id": o.invoice_id,
                "invoice_no": o.invoice.invoice_no if o.invoice else "",
                "patient_name": o.patient.full_name if o.patient else "",
                "patient_code": o.patient.patient_code if o.patient else "",
                "patient_mobile": o.patient.mobile if o.patient else "",
                "order_date": o.order_date.strftime("%d %b %Y"),
                "doctor_name": o.doctor.name if o.doctor else "Direct Walk-in",
                "amount": o.amount,
                "status": o.status,
            }
            for o in orders
        ],
    }


@router.patch("/orders/{order_id}/advance")
def advance_lab_order(order_id: int, db: Session = Depends(get_db)):
    order = db.query(LabOrder).filter(LabOrder.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Lab order not found")

    transitions = {
        "SAMPLE COLLECTED": "PROCESSING",
        "PROCESSING": "READY",
        "READY": "READY",
    }
    order.status = transitions.get(order.status, "PROCESSING")
    db.commit()
    db.refresh(order)
    return {"id": order.id, "order_no": order.order_no, "status": order.status}


@router.post("/tests", status_code=201)
def create_test(payload: PathologyTestPayload, db: Session = Depends(get_db)):
    code = payload.code.upper()
    existing_t = (
        db.query(PathologyTest)
        .execution_options(include_deleted=True)
        .filter(PathologyTest.code == code)
        .first()
    )
    if existing_t:
        if existing_t.is_deleted:
            raise HTTPException(
                status_code=400,
                detail=f"Test code '{code}' is in the 7-Day Trash Bin. Restore or purge it from Settings first.",
            )
        raise HTTPException(status_code=400, detail=f"Test code '{code}' already exists")
    t = PathologyTest(
        code=code,
        name=payload.name,
        parameters_desc=payload.parameters_desc or "",
        category=payload.category,
        sample_type=payload.sample_type,
        tat_hours=payload.tat_hours,
        price=payload.price,
        gst_rate=payload.gst_rate,
        status=payload.status,
    )
    db.add(t)
    db.commit()
    db.refresh(t)
    return {"id": t.id, "code": t.code, "name": t.name, "gst_rate": float(t.gst_rate or 0.0)}


@router.put("/tests/{test_id}")
def update_test(test_id: int, payload: PathologyTestPayload, db: Session = Depends(get_db)):
    t = db.query(PathologyTest).filter(PathologyTest.id == test_id).first()
    if not t:
        raise HTTPException(status_code=404, detail="Pathology test not found")
    code = payload.code.upper()
    dup = db.query(PathologyTest).filter(PathologyTest.code == code, PathologyTest.id != test_id).first()
    if dup:
        raise HTTPException(status_code=400, detail=f"Test code '{code}' already exists")
    t.code = code
    t.name = payload.name
    t.parameters_desc = payload.parameters_desc or ""
    t.category = payload.category
    t.sample_type = payload.sample_type
    t.tat_hours = payload.tat_hours
    t.price = payload.price
    t.gst_rate = payload.gst_rate
    t.status = payload.status
    db.commit()
    db.refresh(t)
    return {"id": t.id, "code": t.code, "name": t.name, "gst_rate": float(t.gst_rate or 0.0)}


@router.post("/packages", status_code=201)
def create_package(payload: PathologyPackagePayload, db: Session = Depends(get_db)):
    code = payload.code.upper()
    existing_p = (
        db.query(PathologyPackage)
        .execution_options(include_deleted=True)
        .filter(PathologyPackage.code == code)
        .first()
    )
    if existing_p:
        if existing_p.is_deleted:
            raise HTTPException(
                status_code=400,
                detail=f"Package code '{code}' is in the 7-Day Trash Bin. Restore or purge it from Settings first.",
            )
        raise HTTPException(status_code=400, detail=f"Package code '{code}' already exists")
    pkg = PathologyPackage(
        code=code,
        name=payload.name,
        description=payload.description or "",
        individual_total=payload.individual_total,
        offer_price=payload.offer_price,
        gst_rate=payload.gst_rate,
        status=payload.status,
    )
    db.add(pkg)
    db.flush()
    for tid in payload.test_ids:
        db.add(PathologyPackageItem(package_id=pkg.id, test_id=tid))
    db.commit()
    db.refresh(pkg)
    return {"id": pkg.id, "code": pkg.code, "name": pkg.name, "gst_rate": float(pkg.gst_rate or 0.0)}


@router.put("/packages/{pkg_id}")
def update_package(pkg_id: int, payload: PathologyPackagePayload, db: Session = Depends(get_db)):
    pkg = db.query(PathologyPackage).filter(PathologyPackage.id == pkg_id).first()
    if not pkg:
        raise HTTPException(status_code=404, detail="Pathology package not found")
    code = payload.code.upper()
    dup = db.query(PathologyPackage).filter(PathologyPackage.code == code, PathologyPackage.id != pkg_id).first()
    if dup:
        raise HTTPException(status_code=400, detail=f"Package code '{code}' already exists")
    pkg.code = code
    pkg.name = payload.name
    pkg.description = payload.description or ""
    pkg.individual_total = payload.individual_total
    pkg.offer_price = payload.offer_price
    pkg.gst_rate = payload.gst_rate
    pkg.status = payload.status
    db.query(PathologyPackageItem).filter(PathologyPackageItem.package_id == pkg.id).delete()
    for tid in payload.test_ids:
        db.add(PathologyPackageItem(package_id=pkg.id, test_id=tid))
    db.commit()
    db.refresh(pkg)
    return {"id": pkg.id, "code": pkg.code, "name": pkg.name, "gst_rate": float(pkg.gst_rate or 0.0)}


@router.delete("/tests/{test_id}")
def delete_test(
    test_id: int,
    guard=Depends(require_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    t = db.query(PathologyTest).filter(PathologyTest.id == test_id).first()
    if not t:
        raise HTTPException(status_code=404, detail="Pathology test not found")

    return execute_single_soft_delete(
        db,
        row=t,
        module_key="pathology_tests",
        record_ref=f"{t.name} ({t.code})",
        display_message=f"Test '{t.name}'",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("/tests")
def delete_all_tests(
    guard=Depends(require_bulk_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    rows = db.query(PathologyTest).order_by(PathologyTest.id.asc()).all()
    return execute_bulk_soft_delete(
        db,
        rows=rows,
        module_key="pathology_tests",
        module_label="Pathology Tests",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("/packages/{pkg_id}")
def delete_package(
    pkg_id: int,
    guard=Depends(require_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    pkg = db.query(PathologyPackage).filter(PathologyPackage.id == pkg_id).first()
    if not pkg:
        raise HTTPException(status_code=404, detail="Pathology package not found")

    return execute_single_soft_delete(
        db,
        row=pkg,
        module_key="pathology_packages",
        record_ref=f"{pkg.name} ({pkg.code})",
        display_message=f"Package '{pkg.name}'",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("/packages")
def delete_all_packages(
    guard=Depends(require_bulk_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    rows = db.query(PathologyPackage).order_by(PathologyPackage.id.asc()).all()
    return execute_bulk_soft_delete(
        db,
        rows=rows,
        module_key="pathology_packages",
        module_label="Pathology Packages",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("/orders/{order_id}")
def delete_lab_order(
    order_id: int,
    guard=Depends(require_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    order = db.query(LabOrder).filter(LabOrder.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Lab order not found")

    return execute_single_soft_delete(
        db,
        row=order,
        module_key="pathology_orders",
        record_ref=f"{order.order_no}",
        display_message=f"Lab Order '{order.order_no}'",
        op_name=op_name,
        op_role=op_role,
    )


@router.delete("/orders")
def delete_all_lab_orders(
    guard=Depends(require_bulk_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    rows = db.query(LabOrder).order_by(LabOrder.id.asc()).all()
    return execute_bulk_soft_delete(
        db,
        rows=rows,
        module_key="pathology_orders",
        module_label="Lab Orders",
        op_name=op_name,
        op_role=op_role,
    )
