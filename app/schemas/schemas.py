
import base64
import re
import base64
import re
from datetime import datetime, date
from typing import List, Optional, Literal
from pydantic import BaseModel, Field, field_validator


class DoctorBase(BaseModel):
    name: str
    specialization: str
    reg_no: Optional[str] = ""
    clinic_affiliation: Optional[str] = ""
    phone: Optional[str] = ""
    email: Optional[str] = ""
    referral_notes: Optional[str] = ""
    commission_rate: float = 15.0

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Doctor Name is required")
        return v.strip()

    @field_validator("specialization")
    @classmethod
    def validate_spec(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Specialization is required")
        return v.strip()


class DoctorCreate(DoctorBase):
    pass


class DoctorUpdate(DoctorBase):
    pass


class PatientBase(BaseModel):
    full_name: str
    mobile: str
    whatsapp: Optional[str] = ""
    gender: Literal["Male", "Female", "Other"] = "Male"
    age: int = Field(default=30, ge=1, le=120)
    email: Optional[str] = ""
    address: Optional[str] = ""
    referral_source: str = "Doctor"
    referred_by_doctor_id: Optional[str] = None
    medical_notes: Optional[str] = ""
    department: Literal["Common", "Physiotherapy", "Panchakarma", "Pathology"] = "Common"

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Patient Name is required")
        return v.strip()

    @field_validator("mobile")
    @classmethod
    def validate_mobile(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Mobile Number is required")
        return v.strip()


class PatientCreate(PatientBase):
    pass


class PatientUpdate(PatientBase):
    pass


ALLOWED_GST_RATES = (0.0, 5.0, 12.0, 18.0, 28.0)


def validate_gst_rate_value(v: float) -> float:
    try:
        num = float(0.0 if v is None else v)
    except (TypeError, ValueError):
        raise ValueError("GST rate must be one of 0%, 5%, 12%, 18%, or 28%")
    if num not in ALLOWED_GST_RATES:
        raise ValueError("GST rate must be one of 0%, 5%, 12%, 18%, or 28%")
    return num


class InvoiceItemCreate(BaseModel):
    item_type: Literal[
        "pathology_test",
        "pathology_package",
        "physio_therapy",
        "physio_package",
        "panchakarma_treatment",
        "panchakarma_package",
    ]
    item_code: str
    item_name: str
    category: Optional[str] = ""
    department: Optional[Literal["Physiotherapy", "Panchakarma", "Pathology"]] = None
    unit_price: float = Field(ge=0)
    quantity: int = Field(ge=1)
    gst_rate: Optional[float] = None

    @field_validator("gst_rate")
    @classmethod
    def check_item_gst_rate(cls, v: Optional[float]) -> Optional[float]:
        if v is None:
            return None
        return validate_gst_rate_value(v)


class InvoiceCreate(BaseModel):
    patient_id: int
    doctor_id: Optional[str] = None
    department: Literal["Common", "Physiotherapy", "Panchakarma", "Pathology"] = "Common"
    counter_id: Optional[int] = None
    items: List[InvoiceItemCreate] = Field(min_length=1)
    discount_type: Literal["PERCENT", "FLAT"] = "FLAT"
    discount_value: float = Field(default=0.0, ge=0)
    paid_amount: float = Field(default=0.0, ge=0)
    payment_mode: str = "UPI"
    reference_id: Optional[str] = ""
    notes: Optional[str] = ""


class PaymentCreate(BaseModel):
    invoice_id: int
    counter_id: Optional[int] = None
    amount: float = Field(gt=0)
    mode: str = "UPI"
    reference_id: Optional[str] = ""
    notes: Optional[str] = ""


class PhysioSessionStatusUpdate(BaseModel):
    status: Literal["SCHEDULED", "COMPLETED", "CANCELLED", "NO SHOW"]
    case_notes: Optional[str] = None


class ClinicSettingsUpdate(BaseModel):
    clinic_name: str
    branch_label: str
    phone: str = ""
    email: str = ""
    address: str = ""
    gstin: str = ""
    reg_no: str = ""
    invoice_prefix: str = "INV-2026-"
    receipt_prefix: str = "RC-2026-"
    default_payment_mode: str = "UPI"
    default_print_format: Literal["A4", "Thermal"] = "A4"
    default_printer_name: str = ""
    receipt_footer: str = ""
    show_doctor_on_receipt: bool = True
    operator_name: str = "Counter 1"
    operator_initials: str = "RC"
    operator_role: Literal["Admin", "Owner", "Staff"] = "Admin"
    enable_delete_option: bool = False
    enable_delete_all_records: bool = False
    enable_export_options: bool = True
    default_dark_mode: bool = False
    logo_data_url: Optional[str] = None

    @field_validator("logo_data_url")
    @classmethod
    def check_logo_data_url(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return normalize_logo_data_url(v)

    @field_validator("clinic_name")
    @classmethod
    def validate_clinic_name(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Clinic Name is required")
        return v.strip()

    @field_validator("branch_label")
    @classmethod
    def validate_branch_label(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Branch Label is required")
        return v.strip()


def normalize_logo_data_url(v: str) -> str:
    cleaned = (v or "").strip()
    if not cleaned:
        return ""
    m = re.match(r"^data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=\s]+)$", cleaned)
    if not m:
        raise ValueError("Logo must be a valid PNG, JPG, or WEBP image.")
    mime, b64_part = m.group(1), re.sub(r"\s+", "", m.group(2))
    try:
        raw = base64.b64decode(b64_part, validate=True)
    except Exception:
        raise ValueError("Invalid base64 image payload.")
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("Logo file size must be 2 MB or smaller.")
    if mime == "image/png" and not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Invalid PNG image header.")
    if mime == "image/jpeg" and not raw.startswith(b"\xff\xd8\xff"):
        raise ValueError("Invalid JPEG image header.")
    if mime == "image/webp" and not (len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"):
        raise ValueError("Invalid WEBP image header.")
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


class ClinicLogoUpload(BaseModel):
    logo_data_url: str

    @field_validator("logo_data_url")
    @classmethod
    def validate_logo(cls, v: str) -> str:
        norm = normalize_logo_data_url(v)
        if not norm:
            raise ValueError("Please select an image file to upload.")
        return norm


class PathologyTestPayload(BaseModel):
    code: str
    name: str
    parameters_desc: Optional[str] = ""
    category: str = "Hematology"
    sample_type: str = "Whole Blood (EDTA)"
    tat_hours: int = Field(default=6, ge=1, le=720)
    price: float = Field(ge=0)
    gst_rate: float = 0.0
    status: Literal["ACTIVE", "INACTIVE"] = "ACTIVE"

    @field_validator("gst_rate")
    @classmethod
    def check_test_gst(cls, v: float) -> float:
        return validate_gst_rate_value(v)

    @field_validator("code", "name")
    @classmethod
    def validate_required_str(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Code and Name are required")
        return v.strip()


class PathologyPackagePayload(BaseModel):
    code: str
    name: str
    description: Optional[str] = ""
    individual_total: float = Field(ge=0)
    offer_price: float = Field(ge=0)
    test_ids: List[int] = Field(default_factory=list)
    gst_rate: float = 0.0
    status: Literal["ACTIVE", "INACTIVE"] = "ACTIVE"

    @field_validator("gst_rate")
    @classmethod
    def check_path_pkg_gst(cls, v: float) -> float:
        return validate_gst_rate_value(v)

    @field_validator("code", "name")
    @classmethod
    def validate_pkg_str(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Code and Name are required")
        return v.strip()


class PhysioTherapyPayload(BaseModel):
    code: str
    name: str
    description: Optional[str] = ""
    category: str = "Electrotherapy"
    duration_mins: int = Field(default=20, ge=5, le=240)
    rate: float = Field(ge=0)
    gst_rate: float = 0.0
    status: Literal["ACTIVE", "INACTIVE"] = "ACTIVE"

    @field_validator("gst_rate")
    @classmethod
    def check_physio_gst(cls, v: float) -> float:
        return validate_gst_rate_value(v)

    @field_validator("code", "name")
    @classmethod
    def validate_therapy_str(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Code and Name are required")
        return v.strip()


class PhysioPackagePayload(BaseModel):
    code: str
    name: str
    description: Optional[str] = ""
    sessions_count: int = Field(default=10, ge=1, le=100)
    per_session_rate: float = Field(ge=0)
    package_price: float = Field(ge=0)
    validity_days: int = Field(default=30, ge=1, le=365)
    gst_rate: float = 0.0
    status: Literal["ACTIVE", "INACTIVE"] = "ACTIVE"

    @field_validator("gst_rate")
    @classmethod
    def check_physio_pkg_gst(cls, v: float) -> float:
        return validate_gst_rate_value(v)

    @field_validator("code", "name")
    @classmethod
    def validate_physio_pkg_str(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Code and Name are required")
        return v.strip()


class PrinterMasterPayload(BaseModel):
    id: Optional[int] = None
    title: str
    device_name: str
    driver_name: Optional[str] = ""
    port_name: Optional[str] = ""
    printer_role: Literal["RECEIPT", "A4_REPORT", "BOTH"] = "RECEIPT"
    paper_width_mm: Literal[58, 80, 210] = 80
    copies: int = Field(default=1, ge=1, le=5)
    is_default: bool = False

    @field_validator("title", "device_name")
    @classmethod
    def validate_printer_fields(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Title and Printer Device Name are required")
        return v.strip()


class ConfigureDualPrintersPayload(BaseModel):
    receipt_printer: Optional[str] = ""
    receipt_width_mm: Literal[58, 80] = 80
    a4_printer: Optional[str] = ""


class PaymentModePayload(BaseModel):
    name: str
    short_label: Optional[str] = ""
    description: Optional[str] = ""
    color_hex: str = "#10b981"
    requires_reference: bool = False
    sort_order: int = Field(default=1, ge=1, le=999)
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def validate_mode_name(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Payment Mode Name is required")
        return v.strip()


class PanchakarmaTreatmentPayload(BaseModel):
    code: str
    name: str
    description: Optional[str] = ""
    category: str = "Snehana"
    duration_mins: int = Field(default=45, ge=5, le=240)
    rate: float = Field(ge=0)
    gst_rate: float = 0.0
    status: Literal["ACTIVE", "INACTIVE"] = "ACTIVE"

    @field_validator("gst_rate")
    @classmethod
    def check_pk_treat_gst(cls, v: float) -> float:
        return validate_gst_rate_value(v)

    @field_validator("code", "name", "category")
    @classmethod
    def validate_pk_treatment_str(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Code, Name, and Category are required")
        return v.strip()


class PanchakarmaPackagePayload(BaseModel):
    code: str
    name: str
    description: Optional[str] = ""
    sessions_count: int = Field(default=7, ge=1, le=100)
    per_session_rate: float = Field(ge=0)
    package_price: float = Field(ge=0)
    validity_days: int = Field(default=30, ge=1, le=365)
    gst_rate: float = 0.0
    status: Literal["ACTIVE", "INACTIVE"] = "ACTIVE"

    @field_validator("gst_rate")
    @classmethod
    def check_pk_pkg_gst(cls, v: float) -> float:
        return validate_gst_rate_value(v)

    @field_validator("code", "name")
    @classmethod
    def validate_pk_pkg_str(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Code and Name are required")
        return v.strip()


class PanchakarmaSessionStatusUpdate(BaseModel):
    status: Literal["SCHEDULED", "COMPLETED", "CANCELLED", "NO SHOW"]
    case_notes: Optional[str] = None


class PanchakarmaSessionCreate(BaseModel):
    patient_id: int
    protocol_name: str
    package_id: Optional[int] = None
    session_number: int = Field(default=1, ge=1, le=100)
    total_sessions: int = Field(default=1, ge=1, le=100)
    therapist_name: str
    scheduled_at: Optional[str] = None
    case_notes: Optional[str] = ""
    session_value: float = Field(default=0.0, ge=0)
    status: Literal["SCHEDULED", "COMPLETED", "CANCELLED", "NO SHOW"] = "SCHEDULED"

    @field_validator("protocol_name", "therapist_name")
    @classmethod
    def validate_pk_sess_str(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Treatment/Protocol and Therapist/Vaidya name are required")
        return v.strip()


class TrashItemAction(BaseModel):
    module: str
    record_id: str | int


class TrashRestoreAllAction(BaseModel):
    module: str = "all"


class AuthRequestOtpPayload(BaseModel):
    username: str

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        cleaned = (v or "").strip().lower()
        if not cleaned or len(cleaned) < 2 or len(cleaned) > 80:
            raise ValueError("Valid username is required")
        return cleaned


class AuthVerifyOtpPayload(BaseModel):
    challenge_id: str
    username: str
    otp: str

    @field_validator("challenge_id")
    @classmethod
    def validate_challenge(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned:
            raise ValueError("Challenge ID is required")
        return cleaned

    @field_validator("username")
    @classmethod
    def validate_verify_username(cls, v: str) -> str:
        cleaned = (v or "").strip().lower()
        if not cleaned:
            raise ValueError("Username is required")
        return cleaned

    @field_validator("otp")
    @classmethod
    def validate_otp(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if len(cleaned) != 6 or not cleaned.isdigit():
            raise ValueError("OTP must be a 6-digit number")
        return cleaned


class AuthBootstrapAdminPayload(BaseModel):
    username: str
    full_name: str
    bootstrap_secret: str

    @field_validator("username")
    @classmethod
    def validate_boot_username(cls, v: str) -> str:
        cleaned = (v or "").strip().lower()
        if not cleaned or len(cleaned) < 3 or len(cleaned) > 80:
            raise ValueError("Username must be 3-80 characters")
        return cleaned

    @field_validator("full_name")
    @classmethod
    def validate_boot_name(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned:
            raise ValueError("Full Name is required")
        return cleaned


class UserCreatePayload(BaseModel):
    username: str
    full_name: str
    role: Literal["Admin", "Owner", "Staff"] = "Staff"
    assigned_counter_id: Optional[int] = None
    is_active: bool = True
    can_login: bool = True

    @field_validator("username")
    @classmethod
    def validate_u_name(cls, v: str) -> str:
        cleaned = (v or "").strip().lower()
        if not cleaned or len(cleaned) < 3 or len(cleaned) > 80:
            raise ValueError("Username must be 3-80 characters")
        return cleaned

    @field_validator("full_name")
    @classmethod
    def validate_u_full(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned:
            raise ValueError("Full Name is required")
        return cleaned


class UserUpdatePayload(BaseModel):
    full_name: Optional[str] = None
    role: Optional[Literal["Admin", "Owner", "Staff"]] = None
    assigned_counter_id: Optional[int] = None
    clear_assigned_counter: bool = False
    is_active: Optional[bool] = None
    can_login: Optional[bool] = None


class CounterPayload(BaseModel):
    code: str
    name: str
    initials: str = "C1"
    description: str = ""
    printer_name: str = ""
    is_default: bool = False
    is_active: bool = True

    @field_validator("code")
    @classmethod
    def validate_counter_code(cls, v: str) -> str:
        cleaned = (v or "").strip().upper()
        if not cleaned or len(cleaned) < 1 or len(cleaned) > 20:
            raise ValueError("Counter code must be 1-20 characters")
        return cleaned

    @field_validator("name")
    @classmethod
    def validate_counter_name(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned or len(cleaned) > 80:
            raise ValueError("Counter name is required (max 80 chars)")
        return cleaned

    @field_validator("initials")
    @classmethod
    def validate_counter_initials(cls, v: str) -> str:
        cleaned = (v or "").strip().upper()
        return (cleaned[:8] if cleaned else "C1")
