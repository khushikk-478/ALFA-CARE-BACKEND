import base64
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Literal, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session, joinedload
from app.core.database import get_db
from app.models.models import ClinicSetting, Counter, Invoice, PrinterMaster
from app.schemas.schemas import ConfigureDualPrintersPayload, PrinterMasterPayload
from app.services.billing_service import build_invoice_tax_summary
from app.services.delete_guard import (
    execute_bulk_soft_delete,
    execute_single_soft_delete,
    require_bulk_delete_enabled,
    require_delete_enabled,
)

router = APIRouter(prefix="/api/printers", tags=["printers"])

THERMAL_KEYWORDS = (
    "tvs", "rp3200", "thermal", "pos", "receipt", "80mm", "58mm", "epson tm", "bixolon", "xprinter"
)
BLOCKED_PRINTER_KEYWORDS = ("onenote",)
_PRINTER_CACHE = {"ts": 0.0, "printers": [], "default": ""}


class PrintReceiptRequest(BaseModel):
    invoice_id: int
    payment_id: Optional[int] = None
    counter_id: Optional[int] = None
    printer_name: Optional[str] = None
    format_mode: Literal["thermal", "a4"] = "thermal"
    paper_width_mm: Optional[Literal[58, 80, 210]] = None
    copies: int = 1
    html: Optional[str] = None
    save_pdf: bool = False


class PdfGenerateRequest(BaseModel):
    invoice_id: int
    payment_id: Optional[int] = None
    format_mode: Literal["thermal", "a4"] = "a4"
    paper_width_mm: Optional[Literal[58, 80, 210]] = None
    html: Optional[str] = None


class TestPrintRequest(BaseModel):
    printer_name: Optional[str] = None
    paper_width_mm: Literal[58, 80, 210] = 80


class TablePrintColumnSpec(BaseModel):
    key: str
    header: str
    kind: str = "text"
    align: str = "left"
    sum: bool = False
    wide: bool = False
    empty: str = ""


class PrintTableRequest(BaseModel):
    title: str
    filter_summary: str = ""
    columns: list[TablePrintColumnSpec]
    rows: list[dict] = []
    counter_id: Optional[int] = None
    counter_name: Optional[str] = None
    printer_name: Optional[str] = None
    orientation: Optional[Literal["portrait", "landscape"]] = None
    empty_text: str = "No records found matching the selected filters."
    copies: int = 1


def _find_headless_browser() -> Optional[str]:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    for binary in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
        found = shutil.which(binary)
        if found:
            return found
    return None


def _get_logo_data_uri(settings: Optional[ClinicSetting] = None) -> str:
    custom_logo = (getattr(settings, "logo_data_url", "") or "").strip() if settings else ""
    if custom_logo:
        return custom_logo
    logo_path = Path(__file__).resolve().parents[3] / "frontend" / "public" / "logo.png"
    if logo_path.exists():
        try:
            raw = base64.b64encode(logo_path.read_bytes()).decode("ascii")
            return f"data:image/png;base64,{raw}"
        except OSError:
            pass
    return ""


def _query_windows_printers(force_refresh: bool = False) -> tuple[list[dict], str]:
    """Discover local Windows printers via Get-Printer + .NET InstalledPrinters + Registry backup."""
    if os.name != "nt":
        return [], ""
    now = time.time()
    if not force_refresh and _PRINTER_CACHE["printers"] and (now - _PRINTER_CACHE["ts"] < 60.0):
        return _PRINTER_CACHE["printers"], _PRINTER_CACHE["default"]

    ps_script = r"""
Add-Type -AssemblyName System.Drawing
$defaultName = (New-Object System.Drawing.Printing.PrinterSettings).PrinterName
$metaMap = @{}
try {
  Get-Printer | Select-Object Name, PrinterStatus, WorkOffline, DriverName, PortName | ForEach-Object {
    $metaMap[$_.Name] = @{
      driver = [string]$_.DriverName
      port = [string]$_.PortName
      status = [int]$_.PrinterStatus
      offline = [bool]$_.WorkOffline
    }
  }
} catch {}

$names = New-Object System.Collections.Generic.HashSet[string]
foreach ($n in [System.Drawing.Printing.PrinterSettings]::InstalledPrinters) {
  if ($n) { [void]$names.Add([string]$n) }
}
foreach ($k in $metaMap.Keys) {
  [void]$names.Add([string]$k)
}
try {
  Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Print\Printers' -ErrorAction SilentlyContinue | ForEach-Object {
    [void]$names.Add([string]$_.PSChildName)
  }
} catch {}

$list = @()
foreach ($name in $names) {
  $m = $metaMap[$name]
  $statusCode = if ($m) { [int]$m.status } else { 0 }
  $workOffline = if ($m) { [bool]$m.offline } else { $false }
  $offlineMask = ($statusCode -band (0x08 -bor 0x10 -bor 0x80 -bor 0x400)) -ne 0
  $isOffline = $workOffline -or $offlineMask
  $list += [PSCustomObject]@{
    name = $name
    driver = if ($m) { $m.driver } else { '' }
    port = if ($m) { $m.port } else { '' }
    status_code = $statusCode
    work_offline = $workOffline
    availability = if ($isOffline) { 'Offline' } else { 'Available' }
    is_default = ($name -eq $defaultName)
  }
}
[PSCustomObject]@{
  default_printer = $defaultName
  printers = $list
} | ConvertTo-Json -Depth 4 -Compress
"""
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return [], ""
        parsed = json.loads(res.stdout.strip())
        raw_printers = parsed.get("printers") or []
        if isinstance(raw_printers, dict):
            raw_printers = [raw_printers]
        printers = []
        for p in raw_printers:
            name = (p.get("name") or "").strip()
            if not name:
                continue
            lower = name.lower()
            printers.append({
                "name": name,
                "driver": p.get("driver", ""),
                "port": p.get("port", ""),
                "status_code": p.get("status_code", 0),
                "work_offline": bool(p.get("work_offline", False)),
                "availability": p.get("availability", "Available"),
                "is_default": bool(p.get("is_default", False)),
                "is_thermal": any(k in lower for k in THERMAL_KEYWORDS),
            })
        printers.sort(key=lambda x: (not x["is_default"], not x["is_thermal"], x["name"].lower()))
        default_name = parsed.get("default_printer", "")
        _PRINTER_CACHE["ts"] = time.time()
        _PRINTER_CACHE["printers"] = printers
        _PRINTER_CACHE["default"] = default_name
        return printers, default_name
    except Exception:
        return [], ""


def _resolve_receipt_snapshot(inv: Invoice, payment_id: Optional[int]) -> dict:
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
        rc_no = target_pay.receipt_no
        mode_short = target_pay.mode.upper()
        dt = target_pay.paid_at
    else:
        prev_paid = 0.0
        this_paid = 0.0
        total_paid = inv.paid_amount
        balance_due = inv.due_amount
        rc_no = inv.invoice_no
        mode_short = "DUE"
        dt = inv.invoice_date

    return {
        "rc_no": rc_no,
        "date_slash": dt.strftime("%d/%m/%Y"),
        "date_str": dt.strftime("%d %b %Y"),
        "time_str": dt.strftime("%I:%M %p"),
        "prev_paid": prev_paid,
        "this_paid": this_paid,
        "total_paid": total_paid,
        "balance_due": balance_due,
        "mode_short": mode_short,
        "operator": (
            target_pay.received_by
            if target_pay and getattr(target_pay, "received_by", None)
            else inv.created_by
        ),
    }


def _build_receipt_html(
    inv: Invoice,
    settings: Optional[ClinicSetting],
    payment_id: Optional[int],
    format_mode: str,
    width_mm: int,
) -> str:
    """Build crisp ALFA-style HTML + @page CSS for 80mm, 58mm, or A4 output."""
    snap = _resolve_receipt_snapshot(inv, payment_id)
    e = html_lib.escape

    clinic_name = settings.clinic_name if settings and settings.clinic_name else "Alfa Care Clinic"
    branch = settings.branch_label if settings and settings.branch_label else ""
    address = settings.address if settings and settings.address else ""
    phone = settings.phone if settings and settings.phone else ""
    gstin = settings.gstin if settings and settings.gstin else ""
    show_doc = settings.show_doctor_on_receipt if settings is not None else True
    footer = (settings.receipt_footer if settings and settings.receipt_footer else "Thank you for visiting!").strip()
    operator = (
        (snap.get("operator") or inv.created_by or "").strip()
        or (settings.operator_name if settings and settings.operator_name else "Counter 1")
    )
    logo_uri = _get_logo_data_uri(settings)

    p_name = inv.patient.full_name if inv.patient else ""
    p_code = inv.patient.patient_code if inv.patient else ""
    p_age = inv.patient.age if inv.patient else ""
    p_gender = inv.patient.gender if inv.patient else ""
    p_mobile = inv.patient.mobile if inv.patient else ""
    doc_name = inv.doctor.name if inv.doctor else "Direct Walk-in"
    inv_dept = inv.department or "Common"
    is_common_dept = inv_dept == "Common"

    rows_html = []
    for idx, it in enumerate(inv.items, start=1):
        dept_tag = f" [{e(it.department)}]" if (is_common_dept and getattr(it, "department", None)) else ""
        it_gst = float(getattr(it, "gst_rate", 0.0) or 0.0)
        gst_tag = f" • GST {it_gst:g}%" if it_gst > 0 else ""
        if format_mode == "thermal":
            rows_html.append(
                f"""
                <tr>
                  <td class="item-col">
                    <div class="item-name">{e(it.item_name)}</div>
                    <div class="item-sub">{e(it.item_code)}{dept_tag} • {it.quantity} x ₹{it.unit_price:,.2f}{gst_tag}</div>
                  </td>
                  <td class="amt-col">₹{it.line_total:,.2f}</td>
                </tr>
                """
            )
        else:
            rows_html.append(
                f"""
                <tr>
                  <td>{idx}</td>
                  <td>
                    <div class="item-name">{e(it.item_name)}</div>
                    <div class="item-sub">{e(it.item_code)}{dept_tag}{gst_tag}</div>
                  </td>
                  <td class="ctr">{it.quantity}</td>
                  <td class="amt">₹{it.unit_price:,.2f}</td>
                  <td class="amt bold">₹{it.line_total:,.2f}</td>
                </tr>
                """
            )

    tax_info = build_invoice_tax_summary(inv)
    taxable_amt = tax_info["taxable_amount"]
    tax_breakdown = tax_info["tax_breakdown"]

    if format_mode == "thermal":
        page_w_mm = 50 if width_mm == 58 else 72
        base_font = "10.5px" if width_mm == 58 else "11.5px"
        branch_line = (
            f'<div class="center sub">{e(branch)}</div>'
            if branch and branch.lower() != clinic_name.lower()
            else ""
        )
        doc_line = f'<div><strong>Doctor:</strong> {e(doc_name)}</div>' if show_doc else ""
        disc_row = (
            f'<div class="sum-row"><span>Discount</span><span>-₹{inv.discount_amount:,.2f}</span></div>'
            if inv.discount_amount > 0
            else ""
        )
        prev_row = (
            f'<div class="sum-row"><span>Prev Paid</span><span>₹{snap["prev_paid"]:,.2f}</span></div>'
            if snap["prev_paid"] > 0
            else ""
        )
        custom_thermal_logo = (
            f'<div class="center" style="margin-bottom:3px;"><img src="{logo_uri}" alt="Logo" style="height:28px;width:28px;object-fit:contain;margin:0 auto;" /></div>'
            if (settings and getattr(settings, "logo_data_url", ""))
            else ""
        )
        thermal_tax_rows = "".join(
            f'<div class="sum-row"><span>CGST ({g["cgst_rate"]:g}%)</span><span>₹{g["cgst_amount"]:,.2f}</span></div>'
            f'<div class="sum-row"><span>SGST ({g["sgst_rate"]:g}%)</span><span>₹{g["sgst_amount"]:,.2f}</span></div>'
            for g in tax_breakdown
        )
        return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<style>
  @page {{ margin: 0mm; size: {page_w_mm}mm auto; }}
  * {{ box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
  html, body {{
    margin: 0; padding: 0;
    width: {page_w_mm}mm; max-width: {page_w_mm}mm;
    background: #ffffff; color: #000000;
    font-family: 'Segoe UI', Arial, sans-serif;
    font-size: {base_font}; line-height: 1.32;
  }}
  .wrap {{ padding: 2.5mm 2mm 4mm 2mm; width: 100%; }}
  .center {{ text-align: center; }}
  .title {{ font-size: 13.5px; font-weight: 800; text-transform: uppercase; letter-spacing: 0.2px; }}
  .sub {{ font-size: 10px; color: #111; margin-top: 1px; }}
  .rule {{ border-top: 1px dashed #000; margin: 5px 0; }}
  .badge {{
    background: #000; color: #fff; text-align: center; font-weight: 800;
    font-size: 10.5px; padding: 2.5px 0; letter-spacing: 0.8px; margin: 4px 0;
  }}
  .meta-row {{ display: flex; justify-content: space-between; font-size: 10.5px; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 2px; }}
  th {{
    background: #000; color: #fff; font-size: 9.5px; padding: 3px 4px;
    text-align: left; text-transform: uppercase;
  }}
  th.r {{ text-align: right; }}
  td {{ padding: 4px 2px; border-bottom: 1px dotted #888; vertical-align: top; }}
  .item-name {{ font-weight: 700; font-size: 11px; }}
  .item-sub {{ font-size: 9.5px; color: #222; }}
  .amt-col {{ text-align: right; font-weight: 700; white-space: nowrap; font-size: 11px; }}
  .sum-row {{ display: flex; justify-content: space-between; font-size: 11px; margin: 2px 0; }}
  .sum-total {{
    display: flex; justify-content: space-between; font-size: 13px; font-weight: 900;
    border-top: 1.5px solid #000; border-bottom: 1.5px solid #000; padding: 3px 0; margin: 4px 0;
  }}
  .footer {{ text-align: center; font-size: 10px; margin-top: 6px; font-weight: 600; }}
</style>
</head>
<body>
  <div class="wrap">
    {custom_thermal_logo}
    <div class="center title">{e(clinic_name)}</div>
    {branch_line}
    {f'<div class="center sub">{e(address)}</div>' if address else ''}
    {f'<div class="center sub">Ph: {e(phone)}</div>' if phone else ''}
    {f'<div class="center sub">GSTIN: {e(gstin)}</div>' if gstin else ''}
    <div class="badge">PAYMENT RECEIPT • {e(inv_dept.upper())}</div>
    <div class="meta-row"><span><strong>RC:</strong> {e(snap["rc_no"])}</span><span>{e(snap["date_slash"])}</span></div>
    <div class="meta-row"><span><strong>INV:</strong> {e(inv.invoice_no)}</span><span>{e(snap["time_str"])}</span></div>
    <div class="rule"></div>
    <div><strong>Patient:</strong> {e(p_name)} ({e(p_code)})</div>
    <div class="sub">{p_age}Y / {e(p_gender)} • Ph: {e(p_mobile)}</div>
    {doc_line}
    <div class="rule"></div>
    <table>
      <thead><tr><th>ITEM</th><th class="r">AMT</th></tr></thead>
      <tbody>{"".join(rows_html)}</tbody>
    </table>
    <div class="rule"></div>
    <div class="sum-row"><span>Service Amount</span><span>₹{inv.subtotal:,.2f}</span></div>
    {disc_row}
    <div class="sum-row"><span>Taxable Amount</span><span>₹{taxable_amt:,.2f}</span></div>
    {thermal_tax_rows}
    <div class="sum-total"><span>GRAND TOTAL</span><span>₹{inv.net_amount:,.2f}</span></div>
    {prev_row}
    <div class="sum-row"><strong>Paid ({e(snap["mode_short"])})</strong><strong>₹{snap["this_paid"]:,.2f}</strong></div>
    <div class="sum-row"><strong>Balance Due</strong><strong>₹{snap["balance_due"]:,.2f}</strong></div>
    <div class="rule"></div>
    <div class="footer">{e(footer)}<br/>Counter: {e(operator)}</div>
  </div>
</body>
</html>"""

    # A4 Layout
    status_cls = "paid" if snap["balance_due"] <= 0 else "due"
    status_lbl = "PAID RECEIPT" if snap["balance_due"] <= 0 else "PARTIAL / DUE"
    logo_html = f'<img src="{logo_uri}" alt="Logo" style="height:42px;width:42px;object-fit:contain;" />' if logo_uri else ""
    doc_block = f'<div><strong>Doctor:</strong> {e(doc_name)}</div>' if show_doc else ""
    disc_a4 = (
        f'<div class="tot-row"><span>Discount</span><span>-₹{inv.discount_amount:,.2f}</span></div>'
        if inv.discount_amount > 0
        else ""
    )

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<style>
  @page {{ size: A4 portrait; margin: 10mm; }}
  * {{ box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
  body {{
    margin: 0; padding: 14px; background: #ffffff; color: #0f172a;
    font-family: 'Segoe UI', Arial, sans-serif; font-size: 12px; line-height: 1.4;
  }}
  .hdr {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #0d9488; padding-bottom: 12px; }}
  .cname {{ font-size: 20px; font-weight: 800; margin: 0; }}
  .csub {{ font-size: 11px; color: #475569; margin-top: 2px; }}
  .pill {{ display: inline-block; padding: 3px 9px; border-radius: 99px; font-size: 10px; font-weight: 800; margin-top: 6px; }}
  .pill.paid {{ background: #dcfce7; color: #166534; }}
  .pill.due {{ background: #fef3c7; color: #92400e; }}
  .meta {{
    display: flex; justify-content: space-between; gap: 16px; margin: 14px 0;
    padding: 10px 12px; border: 1px solid #cbd5e1; border-radius: 6px; background: #f8fafc;
  }}
  .lbl {{ font-size: 10px; font-weight: 800; color: #64748b; text-transform: uppercase; margin-bottom: 3px; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 8px; }}
  th {{ background: #0f172a; color: #fff; font-size: 10.5px; text-transform: uppercase; padding: 7px 8px; text-align: left; }}
  th.ctr, td.ctr {{ text-align: center; }}
  th.amt, td.amt {{ text-align: right; }}
  td {{ padding: 7px 8px; border-bottom: 1px solid #e2e8f0; }}
  .item-name {{ font-weight: 700; }}
  .item-sub {{ font-size: 10px; color: #64748b; }}
  .bold {{ font-weight: 700; }}
  .tot-wrap {{ display: flex; justify-content: flex-end; margin-top: 12px; }}
  .tot-box {{ width: 240px; border: 1px solid #cbd5e1; border-radius: 6px; padding: 10px 12px; background: #f8fafc; }}
  .tot-row {{ display: flex; justify-content: space-between; margin: 3px 0; }}
  .tot-main {{ border-top: 1px solid #94a3b8; padding-top: 5px; margin-top: 5px; font-weight: 800; font-size: 13px; }}
  .ftr {{ display: flex; justify-content: space-between; margin-top: 20px; padding-top: 10px; border-top: 1px solid #cbd5e1; font-size: 11px; color: #475569; }}
</style>
</head>
<body>
  <div class="hdr">
    <div>
      <h1 class="cname">{e(clinic_name)}</h1>
      {f'<div class="csub">{e(address)}</div>' if address else ''}
      <div class="csub">{f"Ph: {e(phone)}" if phone else ""} {f"• GSTIN: {e(gstin)}" if gstin else ""}</div>
    </div>
    <div style="text-align:right;">
      {logo_html}
      <div><span class="pill {status_cls}">{status_lbl}</span></div>
    </div>
  </div>
  <div class="meta">
    <div>
      <div class="lbl">Patient</div>
      <div style="font-size:14px;font-weight:800;">{e(p_name)}</div>
      <div>{e(p_code)} • {p_age}Y / {e(p_gender)} • Ph: {e(p_mobile)}</div>
      {doc_block}
    </div>
    <div style="text-align:right;">
      <div class="lbl">Receipt Details</div>
      <div><strong>Receipt:</strong> {e(snap["rc_no"])}</div>
      <div><strong>Invoice:</strong> {e(inv.invoice_no)}</div>
      <div>{e(snap["date_str"])} • {e(snap["time_str"])}</div>
      <div><strong>Dept:</strong> {e(inv_dept)}</div>
      <div><strong>Mode:</strong> {e(snap["mode_short"])}</div>
    </div>
  </div>
  <table>
    <thead>
      <tr><th>#</th><th>Item</th><th class="ctr">Qty</th><th class="amt">Rate</th><th class="amt">Amount</th></tr>
    </thead>
    <tbody>{"".join(rows_html)}</tbody>
  </table>
  <div class="tot-wrap">
    <div class="tot-box">
      <div class="tot-row"><span>Service Amount</span><span>₹{inv.subtotal:,.2f}</span></div>
      {disc_a4}
      <div class="tot-row"><span>Taxable Amount</span><span>₹{taxable_amt:,.2f}</span></div>
      {"".join(f'<div class="tot-row"><span>CGST ({g["cgst_rate"]:g}%)</span><span>₹{g["cgst_amount"]:,.2f}</span></div><div class="tot-row"><span>SGST ({g["sgst_rate"]:g}%)</span><span>₹{g["sgst_amount"]:,.2f}</span></div>' for g in tax_breakdown)}
      <div class="tot-row tot-main"><span>Grand Total</span><span>₹{inv.net_amount:,.2f}</span></div>
      <div class="tot-row" style="color:#15803d;font-weight:700;"><span>Paid ({e(snap["mode_short"])})</span><span>₹{snap["total_paid"]:,.2f}</span></div>
      <div class="tot-row tot-main"><span>Balance Due</span><span>₹{snap["balance_due"]:,.2f}</span></div>
    </div>
  </div>
  <div class="ftr">
    <span>{e(footer)}</span>
    <strong>Counter: {e(operator)}</strong>
  </div>
</body>
</html>"""


def _render_html_to_png(html_content: str, width_px: int, height_px: int = 1600) -> str:
    browser = _find_headless_browser()
    if not browser:
        raise RuntimeError("Neither Microsoft Edge nor Google Chrome found for HTML receipt rendering.")

    with tempfile.NamedTemporaryFile(mode="w", suffix=".html", encoding="utf-8", delete=False) as tf:
        tf.write(html_content)
        html_path = tf.name

    png_path = html_path.replace(".html", ".png")
    try:
        file_url = Path(html_path).as_uri()
        subprocess.run(
            [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--hide-scrollbars",
                "--virtual-time-budget=1000",
                f"--window-size={width_px},{max(1200, min(14000, int(height_px)))}",
                f"--screenshot={png_path}",
                file_url,
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if not os.path.exists(png_path):
            raise RuntimeError("Headless browser did not generate receipt image.")
        return png_path
    finally:
        if os.path.exists(html_path):
            try:
                os.unlink(html_path)
            except OSError:
                pass


def _render_html_to_pdf_bytes(html_content: str) -> bytes:
    browser = _find_headless_browser()
    if not browser:
        raise RuntimeError("Neither Microsoft Edge nor Google Chrome found for PDF generation.")

    with tempfile.NamedTemporaryFile(mode="w", suffix=".html", encoding="utf-8", delete=False) as tf:
        tf.write(html_content)
        html_path = tf.name

    pdf_path = html_path.replace(".html", ".pdf")
    try:
        file_url = Path(html_path).as_uri()
        subprocess.run(
            [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--print-to-pdf-no-header",
                f"--print-to-pdf={pdf_path}",
                file_url,
            ],
            capture_output=True,
            text=True,
            timeout=25,
        )
        if not os.path.exists(pdf_path):
            raise RuntimeError("Headless browser did not produce PDF.")
        return Path(pdf_path).read_bytes()
    finally:
        for p in (html_path, pdf_path):
            if os.path.exists(p):
                try:
                    os.unlink(p)
                except OSError:
                    pass


def _spool_png_to_windows_printer(
    png_path: str,
    printer_name: str,
    paper_width_mm: int,
    copies: int = 1,
    landscape: bool = False,
) -> None:
    """ALFA-style .NET PrintDocument PNG image slicing with zero-margin thermal paper sizing."""
    safe_printer = (printer_name or "").replace("'", "''")
    safe_png = png_path.replace("'", "''")
    # Convert mm to hundredths of an inch (approx printable roll width)
    paper_width_h = 283 if paper_width_mm == 80 else (197 if paper_width_mm == 58 else 827)
    is_thermal = "$true" if paper_width_mm <= 80 else "$false"
    is_landscape = "$true" if (landscape and paper_width_mm > 80) else "$false"

    ps_print = f"""
Add-Type -AssemblyName System.Drawing
$origBmp = [System.Drawing.Bitmap]::new('{safe_png}')
try {{
  # Trim trailing blank white rows so thermal roll cuts right after footer
  $trimY = $origBmp.Height - 1
  while ($trimY -gt 40) {{
    $hasInk = $false
    for ($x = 0; $x -lt $origBmp.Width; $x += 6) {{
      $px = $origBmp.GetPixel($x, $trimY)
      if ($px.R -lt 245 -or $px.G -lt 245 -or $px.B -lt 245) {{
        $hasInk = $true
        break
      }}
    }}
    if ($hasInk) {{ break }}
    $trimY -= 4
  }}
  $cropH = [Math]::Min($origBmp.Height, [Math]::Max(80, $trimY + 18))
  $cropRect = [System.Drawing.Rectangle]::new(0, 0, $origBmp.Width, $cropH)
  $bmp = $origBmp.Clone($cropRect, $origBmp.PixelFormat)
}} finally {{
  $origBmp.Dispose()
}}

try {{
  $doc = New-Object System.Drawing.Printing.PrintDocument
  $doc.PrinterSettings.PrinterName = '{safe_printer}'
  $doc.PrinterSettings.Copies = [Math]::Max(1, [Math]::Min(5, {int(copies)}))
  $doc.PrintController = New-Object System.Drawing.Printing.StandardPrintController

  $isThermal = {is_thermal}
  $paperW = {paper_width_h}
  $scaledTotalH = [int][Math]::Ceiling(($bmp.Height * $paperW) / [double]$bmp.Width)
  if ($isThermal) {{
    $doc.DefaultPageSettings.Margins = New-Object System.Drawing.Printing.Margins(0, 0, 0, 0)
    $doc.DefaultPageSettings.PaperSize = New-Object System.Drawing.Printing.PaperSize('Receipt', $paperW, ([Math]::Max(200, $scaledTotalH + 20)))
  }} else {{
    $doc.DefaultPageSettings.Landscape = {is_landscape}
    $doc.DefaultPageSettings.Margins = New-Object System.Drawing.Printing.Margins(25, 25, 25, 25)
  }}

  $script:srcY = 0
  $doc.add_PrintPage({{
    param($sender, $e)
    $dstW = if ($isThermal) {{ $e.PageBounds.Width }} else {{ $e.MarginBounds.Width }}
    $dstH = if ($isThermal) {{ $e.PageBounds.Height }} else {{ $e.MarginBounds.Height }}
    $dstX = if ($isThermal) {{ 0 }} else {{ $e.MarginBounds.Left }}
    $dstY = if ($isThermal) {{ 0 }} else {{ $e.MarginBounds.Top }}

    $sliceSrcH = [int][Math]::Floor(($dstH * $bmp.Width) / [double]$dstW)
    if ($sliceSrcH -lt 50) {{ $sliceSrcH = 50 }}
    $remSrcH = $bmp.Height - $script:srcY
    $takeSrcH = [Math]::Min($sliceSrcH, $remSrcH)
    $drawH = [int][Math]::Ceiling(($takeSrcH * $dstW) / [double]$bmp.Width)

    $e.Graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $srcRect = [System.Drawing.Rectangle]::new(0, $script:srcY, $bmp.Width, $takeSrcH)
    $dstRect = [System.Drawing.Rectangle]::new($dstX, $dstY, $dstW, $drawH)
    $e.Graphics.DrawImage($bmp, $dstRect, $srcRect, [System.Drawing.GraphicsUnit]::Pixel)

    $script:srcY += $takeSrcH
    $e.HasMorePages = ($script:srcY -lt $bmp.Height)
  }})
  $doc.Print()
}} finally {{
  $bmp.Dispose()
}}
"""
    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_print],
        capture_output=True,
        text=True,
        timeout=25,
    )
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "Windows printer spooler error").strip()
        raise RuntimeError(err)


def _serialize_master(m: PrinterMaster) -> dict:
    return {
        "id": m.id,
        "title": m.title,
        "device_name": m.device_name,
        "driver_name": m.driver_name or "",
        "port_name": m.port_name or "",
        "printer_role": m.printer_role,
        "paper_width_mm": m.paper_width_mm,
        "copies": m.copies,
        "is_default": m.is_default,
    }


def _resolve_target_printer(
    db: Session,
    requested_name: Optional[str],
    format_mode: str,
) -> tuple[str, int]:
    """Resolve target local printer and paper width with strict ALFA validation (no blind wrong-printer fallback)."""
    printers, system_default = _query_windows_printers()
    installed_names = {p["name"] for p in printers}

    settings = db.query(ClinicSetting).order_by(ClinicSetting.id.asc()).first()
    masters = db.query(PrinterMaster).filter(PrinterMaster.is_active.is_(True)).all()

    role_want = "RECEIPT" if format_mode == "thermal" else "A4_REPORT"
    role_match = next(
        (m for m in masters if m.printer_role in (role_want, "BOTH")),
        None,
    )

    target = (requested_name or "").strip()
    if not target and role_match:
        target = role_match.device_name.strip()
    if not target and settings and settings.default_printer_name:
        target = settings.default_printer_name.strip()
    if not target:
        target = system_default

    if not target:
        raise HTTPException(status_code=400, detail="No local printer found on this Windows system.")

    if installed_names and target not in installed_names:
        raise HTTPException(
            status_code=404,
            detail=f"PRINTER_NOT_FOUND: '{target}' is not installed in Windows Printers.",
        )

    width_mm = (
        role_match.paper_width_mm
        if role_match and role_match.device_name == target
        else (80 if format_mode == "thermal" else 210)
    )
    return target, width_mm


@router.get("")
@router.get("/system-printers")
def list_printers(refresh: bool = Query(False), db: Session = Depends(get_db)):
    printers, system_default = _query_windows_printers(force_refresh=refresh)
    settings = db.query(ClinicSetting).order_by(ClinicSetting.id.asc()).first()
    masters = (
        db.query(PrinterMaster)
        .filter(PrinterMaster.is_active.is_(True))
        .order_by(PrinterMaster.id.asc())
        .all()
    )
    configured_default = settings.default_printer_name if settings and settings.default_printer_name else ""
    receipt_master = next((m for m in masters if m.printer_role in ("RECEIPT", "BOTH")), None)
    a4_master = next((m for m in masters if m.printer_role in ("A4_REPORT", "BOTH")), None)
    return {
        "system_default": system_default,
        "configured_default": configured_default,
        "receipt_printer": receipt_master.device_name if receipt_master else configured_default,
        "receipt_width_mm": receipt_master.paper_width_mm if receipt_master else 80,
        "a4_printer": a4_master.device_name if a4_master else "",
        "printers": printers,
        "masters": [_serialize_master(m) for m in masters],
    }


@router.get("/masters")
def list_printer_masters(db: Session = Depends(get_db)):
    masters = (
        db.query(PrinterMaster)
        .filter(PrinterMaster.is_active.is_(True))
        .order_by(PrinterMaster.id.asc())
        .all()
    )
    return {"items": [_serialize_master(m) for m in masters]}


@router.post("/masters")
def save_printer_master(payload: PrinterMasterPayload, db: Session = Depends(get_db)):
    printers, _ = _query_windows_printers()
    meta = next((p for p in printers if p["name"] == payload.device_name), None)

    if payload.id:
        row = db.query(PrinterMaster).filter(PrinterMaster.id == payload.id, PrinterMaster.is_active.is_(True)).first()
        if not row:
            raise HTTPException(status_code=404, detail="Printer configuration not found")
    else:
        row = PrinterMaster()
        db.add(row)

    row.title = payload.title
    row.device_name = payload.device_name
    row.driver_name = payload.driver_name or (meta["driver"] if meta else "")
    row.port_name = payload.port_name or (meta["port"] if meta else "")
    row.printer_role = payload.printer_role
    row.paper_width_mm = payload.paper_width_mm
    row.copies = payload.copies
    row.is_default = payload.is_default
    row.is_active = True

    if payload.is_default:
        settings = db.query(ClinicSetting).order_by(ClinicSetting.id.asc()).first()
        if settings:
            settings.default_printer_name = payload.device_name

    db.commit()
    db.refresh(row)
    return _serialize_master(row)


@router.post("/configure-dual")
def configure_dual_printers(payload: ConfigureDualPrintersPayload, db: Session = Depends(get_db)):
    """ALFA-style dual role assignment: Receipt Thermal Printer + A4 Invoice/Report Printer."""
    printers, _ = _query_windows_printers()
    meta_map = {p["name"]: p for p in printers}

    # Deactivate existing dual configs for clean routing
    db.query(PrinterMaster).filter(PrinterMaster.is_active.is_(True)).update({"is_active": False})

    created = []
    if payload.receipt_printer:
        meta = meta_map.get(payload.receipt_printer, {})
        rec = PrinterMaster(
            title=f"Counter Receipt ({payload.receipt_width_mm}mm)",
            device_name=payload.receipt_printer,
            driver_name=meta.get("driver", ""),
            port_name=meta.get("port", ""),
            printer_role="RECEIPT",
            paper_width_mm=payload.receipt_width_mm,
            copies=1,
            is_default=True,
            is_active=True,
        )
        db.add(rec)
        created.append(rec)

    if payload.a4_printer:
        meta = meta_map.get(payload.a4_printer, {})
        a4 = PrinterMaster(
            title="A4 Invoice & Lab Report",
            device_name=payload.a4_printer,
            driver_name=meta.get("driver", ""),
            port_name=meta.get("port", ""),
            printer_role="A4_REPORT",
            paper_width_mm=210,
            copies=1,
            is_default=not bool(payload.receipt_printer),
            is_active=True,
        )
        db.add(a4)
        created.append(a4)

    settings = db.query(ClinicSetting).order_by(ClinicSetting.id.asc()).first()
    if settings:
        settings.default_printer_name = payload.receipt_printer or payload.a4_printer or ""

    db.commit()
    return {"status": "configured", "masters": [_serialize_master(m) for m in created]}


@router.delete("/masters/{printer_id}")
def delete_printer_master(
    printer_id: int,
    guard=Depends(require_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    row = db.query(PrinterMaster).filter(PrinterMaster.id == printer_id, PrinterMaster.is_active.is_(True)).first()
    if not row:
        raise HTTPException(status_code=404, detail="Printer configuration not found")

    def _deactivate(r):
        r.is_active = False

    return execute_single_soft_delete(
        db,
        row=row,
        module_key="printer_masters",
        record_ref=f"{row.title} ({row.device_name})",
        display_message=f"Printer '{row.title}'",
        op_name=op_name,
        op_role=op_role,
        after_delete_fn=_deactivate,
    )


@router.delete("/masters")
def delete_all_printer_masters(
    guard=Depends(require_bulk_delete_enabled),
    db: Session = Depends(get_db),
):
    _, op_name, op_role = guard
    rows = db.query(PrinterMaster).filter(PrinterMaster.is_active.is_(True)).all()

    def _deactivate_all(items):
        for r in items:
            r.is_active = False

    return execute_bulk_soft_delete(
        db,
        rows=rows,
        module_key="printer_masters",
        module_label="Printer Masters",
        op_name=op_name,
        op_role=op_role,
        after_delete_fn=_deactivate_all,
    )


@router.post("/print-receipt")
def print_receipt_to_local_printer(payload: PrintReceiptRequest, db: Session = Depends(get_db)):
    inv = (
        db.query(Invoice)
        .options(
            joinedload(Invoice.patient),
            joinedload(Invoice.doctor),
            joinedload(Invoice.items),
            joinedload(Invoice.payments),
        )
        .filter(Invoice.id == payload.invoice_id)
        .first()
    )
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")

    settings = db.query(ClinicSetting).order_by(ClinicSetting.id.asc()).first()
    requested_printer = payload.printer_name
    if not requested_printer:
        cid = payload.counter_id or getattr(inv, "counter_id", None)
        if cid:
            counter_row = db.query(Counter).filter(Counter.id == cid, Counter.is_active.is_(True)).first()
            if counter_row and counter_row.printer_name:
                requested_printer = counter_row.printer_name
    target, resolved_width = _resolve_target_printer(db, requested_printer, payload.format_mode)
    width_mm = payload.paper_width_mm or resolved_width
    if payload.format_mode == "a4":
        width_mm = 210

    if any(k in target.lower() for k in BLOCKED_PRINTER_KEYWORDS):
        raise HTTPException(
            status_code=400,
            detail=f"'{target}' is a virtual OneNote driver. Please select a physical or PDF printer.",
        )

    html_doc = payload.html or _build_receipt_html(inv, settings, payload.payment_id, payload.format_mode, width_mm)

    # Save PDF directly to ~/Downloads/AlfaCare_Prints when save_pdf or Microsoft Print to PDF is requested
    if payload.save_pdf or "microsoft print to pdf" in target.lower():
        try:
            pdf_bytes = _render_html_to_pdf_bytes(html_doc)
            out_dir = Path.home() / "Downloads" / "AlfaCare_Prints"
            out_dir.mkdir(parents=True, exist_ok=True)
            pdf_file = out_dir / f"{inv.invoice_no}.pdf"
            pdf_file.write_bytes(pdf_bytes)
            return {
                "status": "saved_pdf",
                "printer": target,
                "pdf_path": str(pdf_file),
                "invoice_no": inv.invoice_no,
            }
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc))

    # Render HTML -> High-Res PNG -> Silent .NET Windows Spooler Print
    width_px = 290 if width_mm == 80 else (215 if width_mm == 58 else 794)
    png_path = None
    try:
        png_path = _render_html_to_png(html_doc, width_px)
        _spool_png_to_windows_printer(png_path, target, width_mm, payload.copies)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        if png_path and os.path.exists(png_path):
            try:
                os.unlink(png_path)
            except OSError:
                pass

    return {
        "status": "sent",
        "printer": target,
        "format_mode": payload.format_mode,
        "paper_width_mm": width_mm,
        "invoice_no": inv.invoice_no,
    }


@router.post("/pdf")
def generate_receipt_pdf(payload: PdfGenerateRequest, db: Session = Depends(get_db)):
    """ALFA-style HTML -> PDF binary export endpoint for browser download / A4 printing."""
    inv = (
        db.query(Invoice)
        .options(
            joinedload(Invoice.patient),
            joinedload(Invoice.doctor),
            joinedload(Invoice.items),
            joinedload(Invoice.payments),
        )
        .filter(Invoice.id == payload.invoice_id)
        .first()
    )
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")

    settings = db.query(ClinicSetting).order_by(ClinicSetting.id.asc()).first()
    width_mm = payload.paper_width_mm or (210 if payload.format_mode == "a4" else 80)
    html_doc = payload.html or _build_receipt_html(inv, settings, payload.payment_id, payload.format_mode, width_mm)
    try:
        pdf_bytes = _render_html_to_pdf_bytes(html_doc)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{inv.invoice_no}.pdf"'},
    )


@router.post("/test")
def print_test_slip(payload: TestPrintRequest, db: Session = Depends(get_db)):
    target, width_mm = _resolve_target_printer(
        db,
        payload.printer_name,
        "a4" if payload.paper_width_mm == 210 else "thermal",
    )
    if any(k in target.lower() for k in BLOCKED_PRINTER_KEYWORDS):
        raise HTTPException(status_code=400, detail=f"'{target}' is not a valid counter printer.")

    settings = db.query(ClinicSetting).order_by(ClinicSetting.id.asc()).first()
    clinic = html_lib.escape(settings.clinic_name if settings and settings.clinic_name else "Alfa Care Clinic")
    safe_target = html_lib.escape(target)
    w_mm = 72 if payload.paper_width_mm != 58 else 50
    html_doc = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8" />
<style>
  @page {{ margin: 0mm; size: {w_mm}mm auto; }}
  body {{ margin:0; padding:6px; width:{w_mm}mm; font-family:'Segoe UI',Arial,sans-serif; font-size:11px; text-align:center; background:#fff; color:#000; }}
  .box {{ border:1.5px solid #000; padding:8px; }}
  .hdr {{ font-weight:800; font-size:13px; text-transform:uppercase; }}
</style></head>
<body><div class="box">
  <div class="hdr">{clinic}</div>
  <div style="margin:4px 0;font-weight:700;">LOCAL PRINTER TEST — OK</div>
  <div>Device: {safe_target}</div>
  <div>Width: {payload.paper_width_mm}mm Ready</div>
</div></body></html>"""

    png_path = None
    try:
        png_path = _render_html_to_png(html_doc, 290 if payload.paper_width_mm != 58 else 215)
        _spool_png_to_windows_printer(png_path, target, payload.paper_width_mm, 1)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        if png_path and os.path.exists(png_path):
            try:
                os.unlink(png_path)
            except OSError:
                pass
    return {"status": "sent", "printer": target}


def _format_table_print_val(row: dict, col: TablePrintColumnSpec) -> str:
    raw = row.get(col.key)
    if col.kind == "currency":
        try:
            num = float(raw or 0)
        except (TypeError, ValueError):
            num = 0.0
        return f"{num:.2f}"
    if col.kind == "int":
        try:
            return f"{int(round(float(raw or 0))):,}"
        except (TypeError, ValueError):
            return "0"
    if col.kind == "pct":
        try:
            val = round(float(raw or 0), 1)
            return f"{int(val) if val.is_integer() else val}%"
        except (TypeError, ValueError):
            return "0%"
    if raw is None:
        return col.empty or ""
    s = str(raw).strip()
    if not s or s in ("None", "null", "undefined", "NaN"):
        return col.empty or ""
    return s


def _build_table_print_html(
    company_name: str,
    title: str,
    filter_summary: str,
    columns: list[TablePrintColumnSpec],
    rows: list[dict],
    empty_text: str,
    landscape: bool,
    operator_name: str = "Counter 1",
) -> str:
    e = html_lib.escape
    orient_css = "A4 landscape" if landscape else "A4 portrait"
    body_w = "277mm" if landscape else "190mm"
    font_sz = "10px" if len(columns) >= 10 else "11px"
    printed_at = time.strftime("%d/%b/%Y %I:%M:%S %p")
    last_idx = max(0, len(columns) - 1)

    ths = "".join(
        f'<th style="text-align:{e(c.align)};">{e(c.header)}</th>'
        for c in columns
    )

    body_trs = []
    if rows:
        for row in rows:
            tds = []
            for c_idx, col in enumerate(columns):
                val = _format_table_print_val(row, col)
                mono = "font-variant-numeric:tabular-nums;" if col.kind in ("currency", "int") else ""
                bold_last = "font-weight:700;" if c_idx == last_idx and (col.kind in ("currency", "int") or col.sum) else ""
                tds.append(f'<td style="text-align:{e(col.align)};{mono}{bold_last}">{e(val)}</td>')
            body_trs.append(f'<tr>{"".join(tds)}</tr>')
    else:
        body_trs.append(
            f'<tr><td colspan="{max(1, len(columns))}" style="text-align:center;font-style:italic;color:#64748b;padding:16px;">{e(empty_text)}</td></tr>'
        )

    tfoot_html = ""
    if rows and any(c.sum for c in columns):
        foot_tds = []
        for idx, col in enumerate(columns):
            if idx == 0:
                foot_tds.append('<td style="text-align:left;">Grand total :</td>')
            elif col.sum:
                total = 0.0
                for r in rows:
                    try:
                        total += float(r.get(col.key) or 0)
                    except (TypeError, ValueError):
                        pass
                disp = f"{total:.2f}" if col.kind == "currency" else (f"{int(round(total))}" if col.kind == "int" else str(round(total, 2)))
                foot_tds.append(f'<td style="text-align:{e(col.align)};font-variant-numeric:tabular-nums;">{e(disp)}</td>')
            else:
                foot_tds.append("<td></td>")
        tfoot_html = f'<tfoot><tr>{"".join(foot_tds)}</tr></tfoot>'

    filter_html = f'<div class="meta">{e(filter_summary)}</div>' if filter_summary else ""
    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<style>
  @page {{ size: {orient_css}; margin: 10mm; }}
  * {{ box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
  body {{ margin: 0; padding: 8px; width: {body_w}; background: #ffffff; color: #000000; font-family: Arial, 'Segoe UI', sans-serif; }}
  .hdr {{ margin-bottom: 6px; }}
  .hdr-center {{ text-align: center; }}
  .company {{ font-size: 16px; font-weight: 700; text-transform: uppercase; color: #000000; }}
  .title {{ font-size: 13px; font-weight: 700; margin: 4px 0 6px 0; color: #000000; }}
  .meta {{ font-size: 10.5px; font-family: Consolas, monospace; color: #000000; text-align: left; margin-top: 2px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: {font_sz}; }}
  thead {{ display: table-header-group; }}
  th {{ background: #cccccc; color: #000000; border: none; padding: 5px 6px; font-weight: 700; }}
  td {{ border: none; padding: 4px 6px; color: #000000; vertical-align: middle; word-break: break-word; background: #ffffff; }}
  tr {{ break-inside: avoid; page-break-inside: avoid; }}
  tfoot td {{ background: #ffffff; border-top: 1.5px solid #000000; border-bottom: 1.5px solid #000000; font-weight: 700; color: #000000; padding: 5px 6px; }}
  .ftr {{ border-top: 1px solid #000000; margin-top: 12px; padding-top: 5px; display: flex; justify-content: space-between; font-size: 10.5px; color: #000000; }}
  .pg {{ font-family: Consolas, monospace; }}
</style>
</head>
<body>
  <div class="hdr">
    <div class="hdr-center">
      <div class="company">{e(company_name)}</div>
      <div class="title">{e(title)}</div>
    </div>
    {filter_html}
  </div>
  <table>
    <thead><tr>{ths}</tr></thead>
    <tbody>{"".join(body_trs)}</tbody>
    {tfoot_html}
  </table>
  <div class="ftr">
    <span>Printed By : {e(operator_name)} on {e(printed_at)}</span>
    <span class="pg">Page 1 of 1</span>
  </div>
</body>
</html>"""


@router.post("/print-table")
def print_table_to_local_printer(payload: PrintTableRequest, db: Session = Depends(get_db)):
    """Silently print any formatted report/module table directly to the connected Windows local printer."""
    settings = db.query(ClinicSetting).order_by(ClinicSetting.id.asc()).first()
    if settings is not None and not bool(getattr(settings, "enable_export_options", True)):
        raise HTTPException(status_code=403, detail="Export & Print actions are currently disabled in Settings.")

    target, _ = _resolve_target_printer(db, payload.printer_name, "a4")
    if any(k in target.lower() for k in BLOCKED_PRINTER_KEYWORDS):
        raise HTTPException(status_code=400, detail=f"'{target}' is not a valid report printer.")

    landscape = (
        payload.orientation == "landscape"
        if payload.orientation
        else len(payload.columns) >= 7
    )
    company_name = (settings.clinic_name if settings and settings.clinic_name else "Alfa Care Pathology & Physiotherapy").strip()
    resolved_op = (payload.counter_name or "").strip()
    if not resolved_op and payload.counter_id:
        crow = db.query(Counter).filter(Counter.id == payload.counter_id, Counter.is_active.is_(True)).first()
        if crow:
            resolved_op = crow.name
    operator_name = (resolved_op or (settings.operator_name if settings and settings.operator_name else "Counter 1")).strip()
    html_doc = _build_table_print_html(
        company_name=company_name,
        title=payload.title or "Report Table",
        filter_summary=payload.filter_summary or "",
        columns=payload.columns,
        rows=payload.rows,
        empty_text=payload.empty_text,
        landscape=landscape,
        operator_name=operator_name,
    )

    if "microsoft print to pdf" in target.lower():
        try:
            pdf_bytes = _render_html_to_pdf_bytes(html_doc)
            out_dir = Path.home() / "Downloads" / "AlfaCare_Prints"
            out_dir.mkdir(parents=True, exist_ok=True)
            safe_title = re.sub(r"[^A-Za-z0-9_.-]+", "_", payload.title or "report").strip("_") or "report"
            pdf_file = out_dir / f"{safe_title}.pdf"
            pdf_file.write_bytes(pdf_bytes)
            return {
                "status": "saved_pdf",
                "printer": target,
                "pdf_path": str(pdf_file),
                "orientation": "landscape" if landscape else "portrait",
            }
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc))

    width_px = 1122 if landscape else 794
    est_height_px = max(1600, min(14000, 320 + len(payload.rows) * 44))
    png_path = None
    try:
        png_path = _render_html_to_png(html_doc, width_px, height_px=est_height_px)
        _spool_png_to_windows_printer(
            png_path,
            target,
            210,
            max(1, min(5, int(payload.copies or 1))),
            landscape=landscape,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        if png_path and os.path.exists(png_path):
            try:
                os.unlink(png_path)
            except OSError:
                pass

    return {
        "status": "sent",
        "printer": target,
        "orientation": "landscape" if landscape else "portrait",
        "rows": len(payload.rows),
    }
