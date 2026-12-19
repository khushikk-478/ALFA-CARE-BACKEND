from datetime import datetime, date, timezone
from sqlalchemy import (
    Column,
    Integer,
    String,
    Float,
    Boolean,
    DateTime,
    Date,
    ForeignKey,
    Text,
    Index,
)
from sqlalchemy.orm import relationship
from app.core.database import Base


class SoftDeleteMixin:
    is_deleted = Column(Boolean, nullable=False, default=False, index=True)
    deleted_at = Column(DateTime, nullable=True)
    purge_at = Column(DateTime, nullable=True, index=True)
    deleted_by = Column(String(120), nullable=True, default="")


class Doctor(SoftDeleteMixin, Base):
    __tablename__ = "doctors"

    id = Column(String(20), primary_key=True, index=True)  # e.g. DOC-101
    name = Column(String(150), nullable=False)
    specialization = Column(String(150), nullable=False)
    reg_no = Column(String(80), nullable=True, default="")
    clinic_affiliation = Column(String(200), nullable=True, default="")
    phone = Column(String(40), nullable=True, default="")
    email = Column(String(150), nullable=True, default="")
    referral_notes = Column(Text, nullable=True, default="")
    commission_rate = Column(Float, nullable=False, default=15.0)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    patients = relationship("Patient", back_populates="referred_doctor")
    invoices = relationship("Invoice", back_populates="doctor")
    lab_orders = relationship("LabOrder", back_populates="doctor")


class Patient(SoftDeleteMixin, Base):
    __tablename__ = "patients"

    id = Column(Integer, primary_key=True, autoincrement=True)
    patient_code = Column(String(30), unique=True, nullable=False, index=True)
    full_name = Column(String(150), nullable=False, index=True)
    mobile = Column(String(40), nullable=False, index=True)
    whatsapp = Column(String(40), nullable=True, default="")
    gender = Column(String(20), nullable=False, default="Male")
    age = Column(Integer, nullable=False, default=30)
    email = Column(String(150), nullable=True, default="")
    address = Column(String(300), nullable=True, default="")
    referral_source = Column(String(50), nullable=False, default="Doctor")
    referred_by_doctor_id = Column(String(20), ForeignKey("doctors.id"), nullable=True)
    medical_notes = Column(Text, nullable=True, default="")
    last_visit = Column(Date, nullable=False, default=date.today)
    department = Column(String(30), nullable=False, default="Common", index=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    referred_doctor = relationship("Doctor", back_populates="patients")
    invoices = relationship("Invoice", back_populates="patient")
    payments = relationship("Payment", back_populates="patient")
    lab_orders = relationship("LabOrder", back_populates="patient")
    physio_sessions = relationship("PhysioSession", back_populates="patient")
    panchakarma_sessions = relationship("PanchakarmaSession", back_populates="patient")


class PathologyTest(SoftDeleteMixin, Base):
    __tablename__ = "pathology_tests"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(30), unique=True, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    parameters_desc = Column(Text, nullable=True, default="")
    category = Column(String(80), nullable=False, index=True)
    sample_type = Column(String(50), nullable=False)
    tat_hours = Column(Integer, nullable=False, default=6)
    price = Column(Float, nullable=False)
    gst_rate = Column(Float, nullable=False, default=0.0)
    status = Column(String(20), nullable=False, default="ACTIVE")


class PathologyPackage(SoftDeleteMixin, Base):
    __tablename__ = "pathology_packages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(40), unique=True, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True, default="")
    individual_total = Column(Float, nullable=False)
    offer_price = Column(Float, nullable=False)
    gst_rate = Column(Float, nullable=False, default=0.0)
    status = Column(String(20), nullable=False, default="ACTIVE")

    package_items = relationship("PathologyPackageItem", back_populates="package", cascade="all, delete-orphan")


class PathologyPackageItem(Base):
    __tablename__ = "pathology_package_items"

    id = Column(Integer, primary_key=True, autoincrement=True)
    package_id = Column(Integer, ForeignKey("pathology_packages.id", ondelete="CASCADE"), nullable=False)
    test_id = Column(Integer, ForeignKey("pathology_tests.id", ondelete="CASCADE"), nullable=False)

    package = relationship("PathologyPackage", back_populates="package_items")
    test = relationship("PathologyTest")


class PhysioTherapy(SoftDeleteMixin, Base):
    __tablename__ = "physio_therapies"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(30), unique=True, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True, default="")
    category = Column(String(80), nullable=False)
    duration_mins = Column(Integer, nullable=False, default=20)
    rate = Column(Float, nullable=False)
    gst_rate = Column(Float, nullable=False, default=0.0)
    status = Column(String(20), nullable=False, default="ACTIVE")


class PhysioPackage(SoftDeleteMixin, Base):
    __tablename__ = "physio_packages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(40), unique=True, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True, default="")
    sessions_count = Column(Integer, nullable=False)
    per_session_rate = Column(Float, nullable=False)
    package_price = Column(Float, nullable=False)
    validity_days = Column(Integer, nullable=False, default=30)
    gst_rate = Column(Float, nullable=False, default=0.0)
    status = Column(String(20), nullable=False, default="ACTIVE")


class Invoice(SoftDeleteMixin, Base):
    __tablename__ = "invoices"

    id = Column(Integer, primary_key=True, autoincrement=True)
    invoice_no = Column(String(40), unique=True, nullable=False, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    doctor_id = Column(String(20), ForeignKey("doctors.id"), nullable=True, index=True)
    invoice_date = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    subtotal = Column(Float, nullable=False, default=0.0)
    discount_type = Column(String(20), nullable=False, default="FLAT")  # PERCENT | FLAT
    discount_value = Column(Float, nullable=False, default=0.0)
    discount_amount = Column(Float, nullable=False, default=0.0)
    taxable_amount = Column(Float, nullable=False, default=0.0)
    cgst_amount = Column(Float, nullable=False, default=0.0)
    sgst_amount = Column(Float, nullable=False, default=0.0)
    gst_amount = Column(Float, nullable=False, default=0.0)
    net_amount = Column(Float, nullable=False, default=0.0)
    paid_amount = Column(Float, nullable=False, default=0.0)
    due_amount = Column(Float, nullable=False, default=0.0)
    status = Column(String(20), nullable=False, default="UNPAID", index=True)  # PAID | PARTIAL | UNPAID
    department = Column(String(30), nullable=False, default="Common", index=True)
    counter_id = Column(Integer, ForeignKey("counters.id", ondelete="SET NULL"), nullable=True, index=True)
    created_by = Column(String(80), nullable=False, default="Counter 1")

    patient = relationship("Patient", back_populates="invoices")
    doctor = relationship("Doctor", back_populates="invoices")
    items = relationship("InvoiceItem", back_populates="invoice", cascade="all, delete-orphan")
    payments = relationship("Payment", back_populates="invoice", cascade="all, delete-orphan")
    lab_orders = relationship("LabOrder", back_populates="invoice")
    physio_sessions = relationship("PhysioSession", back_populates="invoice")
    panchakarma_sessions = relationship("PanchakarmaSession", back_populates="invoice")


class InvoiceItem(Base):
    __tablename__ = "invoice_items"

    id = Column(Integer, primary_key=True, autoincrement=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    item_type = Column(String(30), nullable=False)  # pathology_test | pathology_package | physio_therapy | physio_package | panchakarma_treatment | panchakarma_package
    department = Column(String(30), nullable=False, default="Common", index=True)
    item_code = Column(String(40), nullable=False)
    item_name = Column(String(200), nullable=False)
    category = Column(String(80), nullable=True, default="")
    unit_price = Column(Float, nullable=False)
    quantity = Column(Integer, nullable=False, default=1)
    line_total = Column(Float, nullable=False)
    taxable_amount = Column(Float, nullable=False, default=0.0)
    gst_rate = Column(Float, nullable=False, default=0.0)
    cgst_rate = Column(Float, nullable=False, default=0.0)
    sgst_rate = Column(Float, nullable=False, default=0.0)
    cgst_amount = Column(Float, nullable=False, default=0.0)
    sgst_amount = Column(Float, nullable=False, default=0.0)
    gst_amount = Column(Float, nullable=False, default=0.0)
    total_amount = Column(Float, nullable=False, default=0.0)

    invoice = relationship("Invoice", back_populates="items")


class Payment(SoftDeleteMixin, Base):
    __tablename__ = "payments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    receipt_no = Column(String(40), unique=True, nullable=False, index=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    amount = Column(Float, nullable=False)
    mode = Column(String(30), nullable=False, default="UPI", index=True)  # UPI | Cash | Card | Bank Transfer | Other
    reference_id = Column(String(100), nullable=True, default="")
    notes = Column(Text, nullable=True, default="")
    balance_after = Column(Float, nullable=False, default=0.0)
    counter_id = Column(Integer, ForeignKey("counters.id", ondelete="SET NULL"), nullable=True, index=True)
    received_by = Column(String(100), nullable=False, default="Counter 1")
    paid_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)

    invoice = relationship("Invoice", back_populates="payments")
    patient = relationship("Patient", back_populates="payments")


class LabOrder(SoftDeleteMixin, Base):
    __tablename__ = "lab_orders"

    id = Column(Integer, primary_key=True, autoincrement=True)
    order_no = Column(String(40), unique=True, nullable=False, index=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    doctor_id = Column(String(20), ForeignKey("doctors.id"), nullable=True)
    order_date = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    amount = Column(Float, nullable=False, default=0.0)
    status = Column(String(30), nullable=False, default="SAMPLE COLLECTED", index=True)  # SAMPLE COLLECTED | PROCESSING | READY

    invoice = relationship("Invoice", back_populates="lab_orders")
    patient = relationship("Patient", back_populates="lab_orders")
    doctor = relationship("Doctor", back_populates="lab_orders")


class PhysioSession(SoftDeleteMixin, Base):
    __tablename__ = "physio_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    package_id = Column(Integer, ForeignKey("physio_packages.id"), nullable=True)
    protocol_name = Column(String(200), nullable=False)
    session_number = Column(Integer, nullable=False, default=1)
    total_sessions = Column(Integer, nullable=False, default=1)
    therapist_name = Column(String(120), nullable=False, default="Dr. Rohit Mathur (PT)")
    scheduled_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    case_notes = Column(Text, nullable=True, default="")
    session_value = Column(Float, nullable=False, default=450.0)
    status = Column(String(20), nullable=False, default="SCHEDULED", index=True)  # SCHEDULED | COMPLETED | CANCELLED | NO SHOW

    invoice = relationship("Invoice", back_populates="physio_sessions")
    patient = relationship("Patient", back_populates="physio_sessions")
    package = relationship("PhysioPackage")


class PanchakarmaTreatment(SoftDeleteMixin, Base):
    __tablename__ = "panchakarma_treatments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(30), unique=True, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True, default="")
    category = Column(String(80), nullable=False, index=True)
    duration_mins = Column(Integer, nullable=False, default=45)
    rate = Column(Float, nullable=False)
    gst_rate = Column(Float, nullable=False, default=0.0)
    status = Column(String(20), nullable=False, default="ACTIVE")


class PanchakarmaPackage(SoftDeleteMixin, Base):
    __tablename__ = "panchakarma_packages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(40), unique=True, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True, default="")
    sessions_count = Column(Integer, nullable=False)
    per_session_rate = Column(Float, nullable=False)
    package_price = Column(Float, nullable=False)
    validity_days = Column(Integer, nullable=False, default=30)
    gst_rate = Column(Float, nullable=False, default=0.0)
    status = Column(String(20), nullable=False, default="ACTIVE")


class PanchakarmaSession(SoftDeleteMixin, Base):
    __tablename__ = "panchakarma_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    package_id = Column(Integer, ForeignKey("panchakarma_packages.id"), nullable=True)
    protocol_name = Column(String(200), nullable=False)
    session_number = Column(Integer, nullable=False, default=1)
    total_sessions = Column(Integer, nullable=False, default=1)
    therapist_name = Column(String(120), nullable=False, default="Vaidya Ananya Joshi")
    scheduled_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    case_notes = Column(Text, nullable=True, default="")
    session_value = Column(Float, nullable=False, default=800.0)
    status = Column(String(20), nullable=False, default="SCHEDULED", index=True)  # SCHEDULED | COMPLETED | CANCELLED | NO SHOW

    invoice = relationship("Invoice", back_populates="panchakarma_sessions")
    patient = relationship("Patient", back_populates="panchakarma_sessions")
    package = relationship("PanchakarmaPackage")


class ClinicSetting(Base):
    __tablename__ = "clinic_settings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    clinic_name = Column(String(160), nullable=False, default="Alfa Care Pathology & Physiotherapy")
    branch_label = Column(String(160), nullable=False, default="Main Pathology & Rehab Clinic")
    phone = Column(String(60), nullable=False, default="+91 98201 55440")
    email = Column(String(120), nullable=False, default="care@alfaclinic.in")
    address = Column(Text, nullable=False, default="102, Health Plaza, MG Road, Near City Hospital, Mumbai - 400001")
    gstin = Column(String(40), nullable=False, default="27AABCA9012K1Z5")
    reg_no = Column(String(60), nullable=False, default="MH/MUM/LAB/2026-0412")
    invoice_prefix = Column(String(20), nullable=False, default="INV-2026-")
    receipt_prefix = Column(String(20), nullable=False, default="RC-2026-")
    default_payment_mode = Column(String(30), nullable=False, default="UPI")
    default_print_format = Column(String(20), nullable=False, default="A4")
    default_printer_name = Column(String(160), nullable=False, default="")
    receipt_footer = Column(Text, nullable=False, default="Thank you for choosing Alfa Care. Reports can be collected within 24 hours.")
    show_doctor_on_receipt = Column(Boolean, nullable=False, default=True)
    operator_name = Column(String(80), nullable=False, default="Counter 1")
    operator_initials = Column(String(8), nullable=False, default="RC")
    operator_role = Column(String(20), nullable=False, default="Admin")  # Admin | Owner | Staff
    enable_delete_option = Column(Boolean, nullable=False, default=False)
    enable_delete_all_records = Column(Boolean, nullable=False, default=False)
    enable_export_options = Column(Boolean, nullable=False, default=True)
    default_dark_mode = Column(Boolean, nullable=False, default=False)
    logo_data_url = Column(Text, nullable=False, default="")
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class DeletionAuditLog(Base):
    __tablename__ = "deletion_audit_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    action_type = Column(String(20), nullable=False, index=True)  # SINGLE | BULK
    module = Column(String(80), nullable=False, index=True)
    record_ref = Column(String(200), nullable=False)
    affected_count = Column(Integer, nullable=False, default=0)
    skipped_count = Column(Integer, nullable=False, default=0)
    performed_by = Column(String(120), nullable=False, default="Counter 1")
    operator_role = Column(String(30), nullable=False, default="Admin")
    notes = Column(Text, nullable=True, default="")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)


class PrinterMaster(SoftDeleteMixin, Base):
    __tablename__ = "printer_masters"

    id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(String(120), nullable=False)
    device_name = Column(String(160), nullable=False)
    driver_name = Column(String(160), nullable=True, default="")
    port_name = Column(String(80), nullable=True, default="")
    printer_role = Column(String(30), nullable=False, default="RECEIPT")  # RECEIPT | A4_REPORT | BOTH
    paper_width_mm = Column(Integer, nullable=False, default=80)  # 80 | 58 | 210
    copies = Column(Integer, nullable=False, default=1)
    is_default = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class PaymentMode(SoftDeleteMixin, Base):
    __tablename__ = "payment_modes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(50), unique=True, nullable=False, index=True)
    short_label = Column(String(20), nullable=False)
    description = Column(String(200), nullable=True, default="")
    color_hex = Column(String(20), nullable=False, default="#10b981")
    requires_reference = Column(Boolean, nullable=False, default=False)
    sort_order = Column(Integer, nullable=False, default=1)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class Counter(SoftDeleteMixin, Base):
    __tablename__ = "counters"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(20), unique=True, nullable=False, index=True)
    name = Column(String(80), unique=True, nullable=False, index=True)
    initials = Column(String(8), nullable=False, default="C1")
    description = Column(String(200), nullable=True, default="")
    printer_name = Column(String(160), nullable=True, default="")
    is_default = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(80), unique=True, nullable=False, index=True)
    full_name = Column(String(120), nullable=False)
    role = Column(String(20), nullable=False, default="Staff", index=True)  # Admin | Owner | Staff
    assigned_counter_id = Column(Integer, ForeignKey("counters.id", ondelete="SET NULL"), nullable=True, index=True)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    can_login = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    assigned_counter = relationship("Counter")
    otp_challenges = relationship("AuthOtpChallenge", back_populates="user")
    sessions = relationship("AuthSession", back_populates="user")
    audit_logs = relationship("AuthAuditLog", back_populates="user")


class AuthOtpChallenge(Base):
    __tablename__ = "auth_otp_challenges"

    id = Column(String(36), primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    otp_hash = Column(String(128), nullable=False)
    status = Column(String(30), nullable=False, default="PENDING", index=True)
    attempts = Column(Integer, nullable=False, default=0)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), index=True)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    delivery_status = Column(String(120), nullable=False, default="PENDING")
    invalidated_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="otp_challenges")


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id = Column(String(36), primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True, index=True)
    last_activity_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    user_agent = Column(String(300), nullable=True, default="")
    ip_address = Column(String(64), nullable=True, default="")

    user = relationship("User", back_populates="sessions")
    refresh_tokens = relationship("AuthRefreshToken", back_populates="session", cascade="all, delete-orphan")


class AuthRefreshToken(Base):
    __tablename__ = "auth_refresh_tokens"

    id = Column(String(36), primary_key=True, index=True)
    session_id = Column(String(36), ForeignKey("auth_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(128), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    revoked_at = Column(DateTime(timezone=True), nullable=True, index=True)
    replaced_by_token_id = Column(String(36), nullable=True)

    session = relationship("AuthSession", back_populates="refresh_tokens")


class AuthAuditLog(Base):
    __tablename__ = "auth_audit_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    event_type = Column(String(50), nullable=False, index=True)
    event_status = Column(String(40), nullable=False, index=True)
    timestamp = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), index=True)
    ip_address = Column(String(64), nullable=True, default="")
    user_agent = Column(String(300), nullable=True, default="")
    safe_metadata = Column(Text, nullable=True, default="")

    user = relationship("User", back_populates="audit_logs")


class AuthRateLimitEvent(Base):
    __tablename__ = "auth_rate_limits"

    id = Column(Integer, primary_key=True, autoincrement=True)
    bucket_key = Column(String(160), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), index=True)


Index("ix_invoices_date_status", Invoice.invoice_date, Invoice.status)
Index("ix_payments_date_mode", Payment.paid_at, Payment.mode)
Index("ix_auth_otp_user_status", AuthOtpChallenge.user_id, AuthOtpChallenge.status)
Index("ix_auth_rate_bucket_time", AuthRateLimitEvent.bucket_key, AuthRateLimitEvent.created_at)
