from datetime import datetime, date, timedelta
from sqlalchemy.orm import Session
from app.models.models import (
    Doctor,
    Patient,
    PathologyTest,
    PathologyPackage,
    PathologyPackageItem,
    PhysioTherapy,
    PhysioPackage,
    Invoice,
    InvoiceItem,
    Payment,
    LabOrder,
    PhysioSession,
    PanchakarmaTreatment,
    PanchakarmaPackage,
    PanchakarmaSession,
    PaymentMode,
)


def ensure_default_payment_modes(db: Session) -> None:
    """Populate default Payment Modes master records idempotently if empty."""
    if db.query(PaymentMode).execution_options(include_deleted=True).count() > 0:
        return
    defaults = [
        ("UPI", "UPI", "GPay, PhonePe, Paytm QR", "#10b981", True, 1),
        ("Cash", "Cash", "Counter cash settlement", "#f59e0b", False, 2),
        ("Card", "Card", "Debit / Credit POS swipe", "#3b82f6", True, 3),
        ("Bank Transfer", "Bank", "NEFT / IMPS / RTGS wire", "#8b5cf6", True, 4),
        ("Other", "Other", "Cheque or miscellaneous", "#64748b", False, 5),
    ]
    for name, short, desc, color, req_ref, order in defaults:
        db.add(PaymentMode(
            name=name,
            short_label=short,
            description=desc,
            color_hex=color,
            requires_reference=req_ref,
            sort_order=order,
            is_active=True,
        ))
    db.commit()


def ensure_default_panchakarma(db: Session) -> None:
    """Populate default Panchakarma treatments, packages, and starter schedules idempotently if empty."""
    if db.query(PanchakarmaTreatment).execution_options(include_deleted=True).count() > 0:
        return

    treatments_seed = [
        ("PK-ABHYANGA", "Abhyanga (Synchronized Herbal Oil Massage)", "Full body rhythmic warm medicated oil massage to pacify Vata & improve circulation.", "Snehana", 60, 1200.0),
        ("PK-SHIRODHARA", "Shirodhara (Warm Medicated Oil Stream)", "Continuous rhythmic stream of warm herbal oil over the forehead for stress & sleep disorders.", "Murdhni Taila", 45, 1600.0),
        ("PK-SWEDANA", "Bashpa Swedana (Herbal Steam Sudation)", "Medicated herbal steam chamber therapy following Abhyanga to open channels and relieve stiffness.", "Swedana", 25, 650.0),
        ("PK-KATIVASTI", "Kati Basti (Lumbar Oil Pooling Therapy)", "Warm medicated oil retention over lower spine inside black-gram dough ring for sciatica & disc pain.", "Local Basti", 45, 1100.0),
        ("PK-JANUVASTI", "Janu Basti (Knee Joint Oil Retention)", "Targeted lukewarm medicated oil pooling on knee joints for osteoarthritis & ligament stiffness.", "Local Basti", 40, 1000.0),
        ("PK-NASYA", "Nasya Karma (Medicated Nasal Drops Therapy)", "Purification and nourishment of cranial sinuses, migraine relief, and cervical wellness.", "Pradhana Karma", 30, 850.0),
        ("PK-BASTI", "Matra & Anuvasana Basti (Medicated Enema)", "Classical Vata-balancing Ayurvedic detox therapy administering medicated decoction/oil per protocol.", "Pradhana Karma", 40, 1400.0),
        ("PK-UDVARTANA", "Udvartana (Herbal Powder Dry Massage)", "Upward lymphatic massage using coarse Ayurvedic choorna for metabolism & Kapha reduction.", "Detox Therapy", 50, 1300.0),
    ]
    for code, name, desc, cat, mins, rate in treatments_seed:
        db.add(PanchakarmaTreatment(
            code=code, name=name, description=desc, category=cat,
            duration_mins=mins, rate=rate, status="ACTIVE",
        ))
    db.flush()

    packages_seed = [
        ("PKG-PK-DETOX-7", "7-Day Complete Panchakarma Detox Protocol", "Includes 7 daily Abhyanga + Swedana, personalized Basti/Virechana schedule & Vaidya review.", 7, 1350.0, 9450.0, 21),
        ("PKG-PK-SHIRO-5", "5-Day Shirodhara Stress & Migraine Care", "5 calming sessions of Shirodhara paired with Nasya and head-neck relaxation massage.", 5, 1500.0, 7500.0, 15),
        ("PKG-PK-SPINE-7", "7-Session Kati Basti Spine & Sciatica Plan", "Abhyanga + Kati Basti warm oil pooling protocol for chronic lumbar & disc recovery.", 7, 1250.0, 8750.0, 30),
        ("PKG-PK-KNEE-7", "7-Session Janu Basti Joint Rejuvenation", "Targeted knee oil pooling with Swedana sudation for osteoarthritis mobility relief.", 7, 1150.0, 8050.0, 30),
    ]
    pkg_map = {}
    for code, name, desc, sc, psr, pp, vd in packages_seed:
        pkg = PanchakarmaPackage(
            code=code, name=name, description=desc, sessions_count=sc,
            per_session_rate=psr, package_price=pp, validity_days=vd, status="ACTIVE",
        )
        db.add(pkg)
        pkg_map[code] = pkg
    db.flush()

    patients = db.query(Patient).order_by(Patient.id.asc()).limit(6).all()
    if patients:
        now_dt = datetime.now()
        starter = [
            (0, "PKG-PK-DETOX-7", "7-Day Complete Panchakarma Detox Protocol", 1, 7, "Vaidya Ananya Joshi", 0, 10, 0, "Abhyanga + Dashamoola Swedana day 1 completed smoothly.", 1350.0, "COMPLETED"),
            (0, "PKG-PK-DETOX-7", "7-Day Complete Panchakarma Detox Protocol", 2, 7, "Vaidya Ananya Joshi", -1, 10, 0, "Day 2 Snehana & Basti follow-up.", 1350.0, "SCHEDULED"),
            (1 % len(patients), "PKG-PK-SHIRO-5", "5-Day Shirodhara Stress & Migraine Care", 1, 5, "Dr. Karthik Kulkarni (BAMS)", 0, 11, 30, "Brahmi Taila Shirodhara 45 mins; improved sleep quality noted.", 1500.0, "COMPLETED"),
            (2 % len(patients), "PKG-PK-SPINE-7", "7-Session Kati Basti Spine & Sciatica Plan", 2, 7, "Vaidya Ananya Joshi", 0, 14, 0, "Mahanarayana oil Kati Basti lumbar session.", 1250.0, "SCHEDULED"),
            (3 % len(patients), "PKG-PK-KNEE-7", "7-Session Janu Basti Joint Rejuvenation", 1, 7, "Dr. Karthik Kulkarni (BAMS)", 0, 16, 0, "Bilateral knee Janu Basti with mild herbal steam.", 1150.0, "SCHEDULED"),
        ]
        for p_idx, pcode, proto, s_num, tot_s, th, d_ago, hr, mn, notes, val, st in starter:
            sched_dt = now_dt - timedelta(days=d_ago) + timedelta(hours=hr, minutes=mn)
            db.add(PanchakarmaSession(
                patient_id=patients[p_idx].id,
                package_id=pkg_map[pcode].id,
                protocol_name=proto,
                session_number=s_num,
                total_sessions=tot_s,
                therapist_name=th,
                scheduled_at=sched_dt,
                case_notes=notes,
                session_value=val,
                status=st,
            ))
    db.commit()


def seed_database(db: Session) -> None:
    """Populate initial catalog masters and synthetic clinical/billing records if empty."""
    ensure_default_payment_modes(db)
    ensure_default_panchakarma(db)
    if db.query(PathologyTest).execution_options(include_deleted=True).count() > 0:
        return

    today = date.today()
    now_dt = datetime.combine(today, datetime.min.time())

    # 1. Doctors (10 Referring Masters)
    doctors_data = [
        ("DOC-101", "Dr. Rajesh Sharma", "General Physician & Diabetologist", "DMC/R/14290", "Sharma Care Clinic, Green Park", "90011 10101", "dr.sharma@demo-clinic.local"),
        ("DOC-102", "Dr. Ananya Gupta", "Consultant Pathologist & Hematologist", "DMC/R/22819", "City Diagnostics, Kailash Colony", "90011 10102", "dr.gupta@demo-clinic.local"),
        ("DOC-103", "Dr. Vikram Malhotra", "Senior Orthopedic & Spine Surgeon", "MCI/1998/0874", "Ortho Bone & Joint Institute", "90011 10103", "dr.malhotra@demo-clinic.local"),
        ("DOC-104", "Dr. Neha Deshmukh", "Neurologist & Neuro-Rehabilitationist", "DMC/R/31045", "NeuroLife Clinics, Saket", "90011 10104", "dr.deshmukh@demo-clinic.local"),
        ("DOC-105", "Dr. Sunil Kulkarni", "Cardiologist", "DMC/R/09844", "Heart Care Centre, Hauz Khas", "90011 10105", "dr.kulkarni@demo-clinic.local"),
        ("DOC-106", "Dr. Ritu Aggarwal", "Gynecologist & Obstetrician", "DMC/R/18442", "Maternity Wellness, Lajpat Nagar", "90011 10106", "dr.aggarwal@demo-clinic.local"),
        ("DOC-107", "Dr. Alok Verma", "Pulmonologist & Chest Specialist", "DMC/R/26771", "Breathe Well Clinic, South Ext.", "90011 10107", "dr.verma@demo-clinic.local"),
        ("DOC-108", "Dr. Meenakshi Sundaram", "Endocrinologist", "DMC/R/20993", "ThyroCare Speciality Center", "90011 10108", "dr.sundaram@demo-clinic.local"),
        ("DOC-109", "Dr. Harish Chandra", "Pediatrician", "DMC/R/15502", "Children Clinic, Malviya Nagar", "90011 10109", "dr.chandra@demo-clinic.local"),
        ("DOC-110", "Dr. Priyanka Bose", "Rheumatologist", "DMC/R/33219", "Arthritis & Joint Centre, Vasant Kunj", "90011 10110", "dr.bose@demo-clinic.local"),
    ]
    for did, name, spec, reg, clinic, phone, email in doctors_data:
        db.add(Doctor(
            id=did,
            name=name,
            specialization=spec,
            reg_no=reg,
            clinic_affiliation=clinic,
            phone=phone,
            email=email,
            commission_rate=15.0,
        ))
    db.flush()

    # 2. Pathology Tests (16 exact catalog items)
    tests_data = [
        ("CBC", "Complete Blood Count with ESR", "Hemoglobin, TLC, DLC, RBC, Platelet count, MCV, MCH, MCHC, ESR", "Hematology", "Blood", 6, 350.0),
        ("LFT", "Liver Function Test (Comprehensive)", "Bilirubin (Total, Direct, Indirect), SGOT, SGPT, Alkaline Phosphatase, Total Protein, Albumin, Globulin", "Biochemistry", "Serum", 8, 650.0),
        ("KFT", "Kidney Function Test (RFT)", "Blood Urea, Serum Creatinine, Uric Acid, BUN, Electrolytes (Na+, K+, Cl-)", "Biochemistry", "Serum", 8, 600.0),
        ("LIPID", "Lipid Profile (Full Heart Health)", "Total Cholesterol, Triglycerides, HDL, LDL, VLDL, Total/HDL Ratio", "Biochemistry", "Serum", 8, 700.0),
        ("THYROID", "Thyroid Profile Total (T3, T4, TSH)", "Triiodothyronine (T3), Thyroxine (T4), Thyroid Stimulating Hormone (TSH)", "Endocrinology", "Serum", 12, 550.0),
        ("HBA1C", "Glycated Hemoglobin (HbA1c)", "Average blood sugar marker for past 3 months with Estimated Average Glucose (eAG)", "Biochemistry", "Blood", 6, 500.0),
        ("VIT-D3", "Vitamin D3 (25-Hydroxy)", "Quantification of 25-OH Vitamin D for bone health & immune function", "Endocrinology", "Serum", 24, 1200.0),
        ("VIT-B12", "Vitamin B12 (Cyanocobalamin)", "Essential neurological vitamin marker", "Endocrinology", "Serum", 24, 900.0),
        ("URINE-R", "Urine Routine & Microscopic Examination", "Physical, Chemical (Sugar, Protein, Ketones) and Microscopic examination (Pus, RBC, Casts, Crystals)", "Clinical Pathology", "Urine", 4, 200.0),
        ("BSF", "Blood Sugar Fasting (Fasting Glucose)", "Glucose oxidase method, 8-10 hrs fasting sample", "Biochemistry", "Plasma", 4, 100.0),
        ("BSPP", "Blood Sugar Post-Prandial (PP)", "Sample collected 2 hours after full meal", "Biochemistry", "Plasma", 4, 100.0),
        ("DENGUE", "Dengue Duo (NS1 Antigen + IgG/IgM Antibodies)", "Early antigen and antibodies combo for acute fever", "Serology", "Serum", 4, 950.0),
        ("WIDAL", "Widal Test (Typhoid Agglutination)", "Slide & tube titration for Salmonella enterica", "Serology", "Serum", 6, 250.0),
        ("ELECTRO", "Serum Electrolytes (Na, K, Cl)", "ISE direct method for hydration & kidney electrolyte balance", "Biochemistry", "Serum", 4, 450.0),
        ("CRP", "C-Reactive Protein (Quantitative)", "High-sensitivity marker for acute systemic inflammation", "Serology", "Serum", 6, 450.0),
        ("CALCIUM", "Serum Calcium Total", "Bone and neuromuscular metabolic marker", "Biochemistry", "Serum", 6, 200.0),
    ]
    test_map = {}
    for code, name, desc, cat, sample, tat, price in tests_data:
        t = PathologyTest(
            code=code, name=name, parameters_desc=desc,
            category=cat, sample_type=sample, tat_hours=tat, price=price, status="ACTIVE"
        )
        db.add(t)
        db.flush()
        test_map[code] = t

    # 3. Pathology Packages (5 packages)
    path_pkgs_data = [
        ("PKG-FULLBODY", "Alfa Comprehensive Full Body Package", "Includes CBC, LFT, KFT, Lipid, Thyroid, Urine Routine & Fasting Blood Sugar (75 parameters)", 3150.0, 2199.0, ["CBC", "LFT", "KFT", "LIPID", "THYROID", "URINE-R", "BSF"]),
        ("PKG-DIABETIC", "Executive Diabetic Wellness Care", "HbA1c, Fasting & PP Sugar, Lipid Profile, Kidney Function & Urine Routine", 2700.0, 1899.0, ["KFT", "LIPID", "HBA1C", "URINE-R", "BSF", "BSPP"]),
        ("PKG-VITAMIN", "Advanced Vitamin & Bone Vitality Panel", "Vitamin D3, Vitamin B12, Serum Calcium and Complete Blood Count", 2650.0, 1999.0, ["CBC", "VIT-D3", "VIT-B12", "CALCIUM"]),
        ("PKG-FEVER", "Acute Monsoon Fever Screen", "CBC with platelets, Dengue NS1/IgG/IgM, Widal, Urine Routine, and CRP", 2200.0, 1650.0, ["CBC", "URINE-R", "DENGUE", "WIDAL", "CRP"]),
        ("PKG-SENIOR", "Senior Citizen Master Wellness 360", "Full Body Profile + HbA1c + Vitamin D3 + Vitamin B12 for complete geriatric monitoring", 5750.0, 3899.0, ["CBC", "LFT", "KFT", "LIPID", "THYROID", "HBA1C", "VIT-D3", "VIT-B12", "URINE-R"]),
    ]
    pkg_map = {}
    for code, name, desc, ind_total, offer_price, test_codes in path_pkgs_data:
        pkg = PathologyPackage(
            code=code, name=name, description=desc,
            individual_total=ind_total, offer_price=offer_price, status="ACTIVE"
        )
        db.add(pkg)
        db.flush()
        pkg_map[code] = pkg
        for tc in test_codes:
            db.add(PathologyPackageItem(package_id=pkg.id, test_id=test_map[tc].id))

    # 4. Physiotherapy Modalities (10 modalities)
    therapies_data = [
        ("TH-UST", "Therapeutic Ultrasound (UST)", "Deep tissue acoustic thermal therapy for tendonitis, muscle spasms, and ligament sprains", "Electrotherapy", 20, 450.0),
        ("TH-IFT", "Interferential Therapy (IFT)", "Medium frequency quadripolar electro-stimulation for chronic back & knee pain relief", "Electrotherapy", 25, 500.0),
        ("TH-TENS", "Transcutaneous Electrical Nerve Stimulation (TENS)", "Pain gate mechanism activation for neuropathic & musculoskeletal pain", "Electrotherapy", 20, 350.0),
        ("TH-EX", "Therapeutic Exercise & Strengthening Therapy", "Targeted kinesiology drills, resistance bands, core stabilization, and posture retraining", "Exercise Therapy", 40, 650.0),
        ("TH-MANUAL", "Manual Joint & Soft Tissue Mobilization", "Maitland and Mulligan passive mobilization techniques to restore restricted joint range", "Manual Therapy", 30, 700.0),
        ("TH-TRACTION", "Computerized Lumbar & Cervical Traction", "Controlled spinal decompression for slip disc, cervical radiculopathy, and sciatica", "Traction", 25, 550.0),
        ("TH-NEEDLING", "Clinical Dry Needling", "Myofascial trigger point release using fine monofilament needles", "Advanced Modalities", 30, 900.0),
        ("TH-LASER", "High-Intensity Class IV Laser Therapy", "Photobiomodulation for rapid cellular healing and acute inflammation reduction", "Advanced Modalities", 15, 850.0),
        ("TH-HOTCOLD", "Hydrocollator Moist Heat & Cryotherapy", "Pre/post treatment temperature conditioning for stiffness and edema", "Electrotherapy", 15, 250.0),
        ("TH-REHAB-STROKE", "Neuro-Developmental Therapy (NDT / Bobath)", "Specialized neuro motor re-learning for hemiplegia, Parkinsonism, and stroke patients", "Exercise Therapy", 50, 1000.0),
    ]
    therapy_map = {}
    for code, name, desc, cat, dur, rate in therapies_data:
        th = PhysioTherapy(
            code=code, name=name, description=desc,
            category=cat, duration_mins=dur, rate=rate, status="ACTIVE"
        )
        db.add(th)
        db.flush()
        therapy_map[code] = th

    # 5. Physiotherapy Packages (5 packages)
    physio_pkgs_data = [
        ("PKG-PHY-10", "Comprehensive 10-Session Pain Relief Package", "Includes combination of IFT/UST, Moist Heat, and Guided Strengthening drills (Regular ₹6,000 value)", 10, 450.0, 4500.0, 45),
        ("PKG-PHY-05", "Spine & Sciatica 5-Session Relief Protocol", "Includes Computerized Traction, IFT, and Core Lumbar Stabilization", 5, 500.0, 2500.0, 20),
        ("PKG-PHY-15", "Neuro & Stroke Intensive Rehabilitation (15 Sessions)", "One-on-one 50-minute senior neuro-therapist sessions with gait and balance retraining", 15, 766.0, 11500.0, 60),
        ("PKG-PHY-KNEE", "Osteoarthritis Knee & Post-TKR Recovery (10 Sessions)", "Quadriceps strengthening, patellar mobilization, laser/IFT, and functional restoration", 10, 480.0, 4800.0, 45),
        ("PKG-PHY-SHOULDER", "Frozen Shoulder Mobilization Package (8 Sessions)", "Maitland end-range mobilizations, ultrasound, pendulum, and pulley drills", 8, 525.0, 4200.0, 35),
    ]
    physio_pkg_map = {}
    for code, name, desc, sess_cnt, per_sess, pkg_price, val_days in physio_pkgs_data:
        pp = PhysioPackage(
            code=code, name=name, description=desc, sessions_count=sess_cnt,
            per_session_rate=per_sess, package_price=pkg_price, validity_days=val_days, status="ACTIVE"
        )
        db.add(pp)
        db.flush()
        physio_pkg_map[code] = pp

    # 6. Synthetic Patients (20 clearly synthetic demo profiles)
    patients_seed = [
        ("PAT-2026-001", "Aarav Mehta", "90001 10001", "Male", 35, "aarav.m@demo.local", "Sector 14, Sample Nagar", "Doctor", "DOC-101", "Chronic lower back stiffness and routine yearly health checkup", 0),
        ("PAT-2026-002", "Diya Kapoor", "90001 10002", "Female", 29, "diya.k@demo.local", "Block C, Demo Enclave", "Doctor", "DOC-102", "Fatigue and vitamin deficiency screening", 1),
        ("PAT-2026-003", "Rohan Khanna", "90001 10003", "Male", 48, "rohan.k@demo.local", "Lane 4, Green Park Demo", "Doctor", "DOC-103", "Cervical radiculopathy and shoulder pain", 0),
        ("PAT-2026-004", "Kavya Iyer", "90001 10004", "Female", 60, "kavya.i@demo.local", "House 18, South Demo Block", "Existing Patient", None, "Bilateral knee osteoarthritis rehabilitation", 2),
        ("PAT-2026-005", "Arjun Malhotra", "90001 10005", "Male", 38, "arjun.m@demo.local", "Tower 3, Demo Phase 2", "Doctor", "DOC-103", "Sports hamstring recovery & wellness labs", 0),
        ("PAT-2026-006", "Nandini Rao", "90001 10006", "Female", 43, "nandini.r@demo.local", "A-54, Park View Demo", "Doctor", "DOC-108", "Thyroid monitoring and vitamin profile", 3),
        ("PAT-2026-007", "Siddharth Joshi", "90001 10007", "Male", 53, "siddharth.j@demo.local", "74, Link Road Demo", "Walk-in", None, "Lumbar spine decompression sessions", 2),
        ("PAT-2026-008", "Ishita Bansal", "90001 10008", "Female", 32, "ishita.b@demo.local", "M-102, Kailash Demo", "Doctor", "DOC-106", "Routine antenatal blood panel", 0),
        ("PAT-2026-009", "Kabir Arora", "90001 10009", "Male", 41, "kabir.a@demo.local", "B-12, Model Town Demo", "Doctor", "DOC-108", "Frozen shoulder rehab & diabetes check", 1),
        ("PAT-2026-010", "Tanvi Deshpande", "90001 10010", "Female", 36, "tanvi.d@demo.local", "Plot 9, Vasant Demo", "Doctor", "DOC-110", "Joint inflammation follow-up", 0),
        ("PAT-2026-011", "Devendra Trivedi", "90001 10011", "Male", 71, "devendra.t@demo.local", "Flat 8, Senior Colony Demo", "Doctor", "DOC-104", "Post-stroke neuro-rehabilitation & senior panel", 0),
        ("PAT-2026-012", "Ananya Menon", "90001 10012", "Female", 45, "ananya.m@demo.local", "C-22, Lake View Demo", "Doctor", "DOC-101", "Shoulder mobilization therapy", 1),
        ("PAT-2026-013", "Farhan Siddiqui", "90001 10013", "Male", 39, "farhan.s@demo.local", "D-7, Central Avenue Demo", "Doctor", "DOC-101", "Lipid & liver profile check", 0),
        ("PAT-2026-014", "Shruti Chawla", "90001 10014", "Female", 34, "shruti.c@demo.local", "E-19, Civil Lines Demo", "Doctor", "DOC-107", "Respiratory screen & spine posture therapy", 2),
        ("PAT-2026-015", "Pranav Kulkarni", "90001 10015", "Male", 55, "pranav.k@demo.local", "F-44, Metro Road Demo", "Doctor", "DOC-101", "Diabetic executive panel & shoulder care", 0),
        ("PAT-2026-016", "Simran Gill", "90001 10016", "Female", 33, "simran.g@demo.local", "G-8, Rose Garden Demo", "Walk-in", None, "Fever panel & pain relief physio", 1),
        ("PAT-2026-017", "Yashvardhan Sethi", "90001 10017", "Male", 30, "yash.s@demo.local", "H-31, Sunrise Demo", "Doctor", "DOC-103", "Sciatica 5-session relief protocol", 0),
        ("PAT-2026-018", "Meera Krishnan", "90001 10018", "Female", 47, "meera.k@demo.local", "J-11, Palm Grove Demo", "Doctor", "DOC-108", "Endocrine panel & shoulder physio", 0),
        ("PAT-2026-019", "Karanveer Bedi", "90001 10019", "Male", 44, "karan.b@demo.local", "K-65, Heritage Demo", "Walk-in", None, "Full body checkup & traction", 0),
        ("PAT-2026-020", "Lakshmi Narayan", "90001 10020", "Female", 63, "lakshmi.n@demo.local", "L-10, Lotus Park Demo", "Doctor", "DOC-103", "Senior geriatric wellness & pain relief", 0),
    ]
    patients = []
    for code, name, mob, gen, age, email, addr, src, doc_id, notes, days_ago in patients_seed:
        p = Patient(
            patient_code=code,
            full_name=name,
            mobile=mob,
            whatsapp=mob,
            gender=gen,
            age=age,
            email=email,
            address=addr,
            referral_source=src,
            referred_by_doctor_id=doc_id,
            medical_notes=notes,
            last_visit=today - timedelta(days=days_ago),
            created_at=now_dt - timedelta(days=days_ago + 5),
        )
        db.add(p)
        patients.append(p)
    db.flush()

    # 7. Invoices, Items, Payments, Lab Orders & Physio Sessions
    # Build 28 rich invoices spread over today, yesterday, this week, and earlier this month/last month
    invoice_specs = [
        # (inv_no, patient_idx, doc_id, days_ago, hour, minute, items, disc_val, paid_amt, mode, ref, counter)
        ("INV-2026-00101", 0, "DOC-101", 35, 9, 30, [("pathology_package", "PKG-FULLBODY", 1), ("physio_package", "PKG-PHY-10", 1)], 699.0, 6000.0, "UPI", "UPI/260810/889102", "Reception Counter 1"),
        ("INV-2026-00102", 0, "DOC-101", 0, 10, 15, [("pathology_package", "PKG-VITAMIN", 1), ("physio_package", "PKG-PHY-10", 1)], 0.0, 4000.0, "UPI", "UPI/260922/551299", "Reception Counter 1"),
        ("INV-2026-00103", 1, "DOC-102", 1, 8, 45, [("pathology_package", "PKG-FULLBODY", 1), ("pathology_package", "PKG-VITAMIN", 1)], 0.0, 4198.0, "Card", "HDFC/POS/992144", "Cashier (Sanjay)"),
        ("INV-2026-00104", 2, "DOC-103", 2, 11, 20, [("physio_package", "PKG-PHY-05", 1), ("pathology_package", "PKG-VITAMIN", 1), ("physio_therapy", "TH-NEEDLING", 1)], 399.0, 3300.0, "UPI", "UPI/260922/771822", "Reception Counter 1"),
        ("INV-2026-00105", 3, "DOC-101", 4, 14, 10, [("pathology_package", "PKG-DIABETIC", 1), ("physio_package", "PKG-PHY-KNEE", 1)], 200.0, 6499.0, "Bank Transfer", "NEFT/260918/441122", "Admin Office"),
        ("INV-2026-00106", 4, "DOC-103", 0, 11, 45, [("physio_package", "PKG-PHY-10", 1), ("physio_therapy", "TH-LASER", 1)], 350.0, 2000.0, "UPI", "UPI/260922/194488", "Reception Counter 1"),
        ("INV-2026-00107", 7, "DOC-106", 0, 8, 15, [("pathology_test", "CBC", 1), ("pathology_test", "THYROID", 1), ("pathology_test", "HBA1C", 1), ("pathology_test", "URINE-R", 1)], 0.0, 1000.0, "Cash", "", "Reception Counter 2"),
        ("INV-2026-00108", 9, "DOC-110", 0, 9, 50, [("physio_package", "PKG-PHY-SHOULDER", 1), ("pathology_test", "THYROID", 1), ("pathology_test", "CALCIUM", 1)], 250.0, 3500.0, "Card", "ICICI/POS/441299", "Reception Counter 1"),
        ("INV-2026-00109", 10, "DOC-104", 6, 10, 30, [("physio_package", "PKG-PHY-15", 1)], 0.0, 9000.0, "Bank Transfer", "NEFT/20260915/661882", "Admin Office"),
        ("INV-2026-00110", 14, "DOC-101", 0, 11, 0, [("pathology_package", "PKG-DIABETIC", 1), ("pathology_test", "VIT-D3", 1)], 399.0, 1300.0, "Cash", "", "Reception Counter 1"),
        ("INV-2026-00111", 16, "DOC-103", 1, 16, 30, [("physio_package", "PKG-PHY-05", 1), ("physio_therapy", "TH-LASER", 1)], 150.0, 2200.0, "UPI", "UPI/260921/448821", "Reception Counter 2"),
        ("INV-2026-00112", 18, "DOC-101", 0, 12, 5, [("pathology_package", "PKG-FULLBODY", 1), ("physio_package", "PKG-PHY-05", 1)], 0.0, 2799.0, "UPI", "UPI/260922/990011", "Reception Counter 1"),
        ("INV-2026-00113", 3, "DOC-103", 2, 12, 30, [("physio_package", "PKG-PHY-KNEE", 1)], 0.0, 2800.0, "UPI", "UPI/260922/338811", "Reception Counter 1"),
        ("INV-2026-00114", 5, "DOC-102", 3, 13, 15, [("pathology_test", "VIT-D3", 1), ("pathology_test", "THYROID", 1), ("pathology_test", "URINE-R", 1)], 0.0, 1950.0, "UPI", "UPI/260922/551900", "Reception Counter 1"),
        ("INV-2026-00115", 6, "DOC-105", 2, 13, 45, [("pathology_test", "VIT-D3", 1)], 0.0, 1200.0, "Cash", "", "Reception Counter 1"),
        ("INV-2026-00116", 8, "DOC-108", 1, 14, 20, [("pathology_test", "VIT-B12", 1)], 0.0, 900.0, "Cash", "", "Reception Counter 1"),
        ("INV-2026-00117", 10, "DOC-104", 0, 14, 40, [("physio_package", "PKG-PHY-15", 1)], 0.0, 7500.0, "Bank Transfer", "IMPS/260922/771120", "Admin Office"),
        ("INV-2026-00118", 11, "DOC-101", 1, 15, 10, [("physio_package", "PKG-PHY-SHOULDER", 1)], 0.0, 2500.0, "UPI", "UPI/260921/123401", "Reception Counter 1"),
        ("INV-2026-00119", 12, "DOC-101", 0, 15, 25, [("pathology_test", "LIPID", 1), ("pathology_test", "BSF", 1)], 0.0, 500.0, "Cash", "", "Reception Counter 1"),
        ("INV-2026-00120", 13, "DOC-107", 2, 16, 0, [("pathology_test", "CRP", 1), ("pathology_test", "CBC", 1)], 0.0, 0.0, "UPI", "", "Reception Counter 1"),
        ("INV-2026-00121", 15, "DOC-106", 1, 16, 20, [("pathology_package", "PKG-FEVER", 1), ("physio_therapy", "TH-UST", 1)], 0.0, 1200.0, "Card", "HDFC/POS/552100", "Reception Counter 1"),
        ("INV-2026-00122", 17, "DOC-108", 0, 16, 45, [("pathology_package", "PKG-VITAMIN", 1), ("physio_therapy", "TH-TRACTION", 1)], 49.0, 2500.0, "UPI", "UPI/260922/661144", "Reception Counter 1"),
        ("INV-2026-00123", 19, "DOC-103", 0, 17, 20, [("physio_package", "PKG-PHY-10", 1), ("pathology_test", "ELECTRO", 1)], 0.0, 1800.0, "Cash", "", "Reception Counter 1"),
        ("INV-2026-00124", 1, "DOC-102", 3, 11, 15, [("pathology_package", "PKG-DIABETIC", 1), ("pathology_test", "VIT-B12", 1)], 0.0, 1799.0, "UPI", "UPI/260919/223344", "Reception Counter 1"),
        ("INV-2026-00125", 1, "DOC-106", 0, 10, 15, [("pathology_package", "PKG-VITAMIN", 1)], 0.0, 1799.0, "Card", "HDFC/POS/778899", "Reception Counter 1"),
        ("INV-2026-00126", 7, "DOC-106", 0, 11, 45, [("pathology_package", "PKG-VITAMIN", 1)], 0.0, 1799.0, "Cash", "", "Reception Counter 1"),
        ("INV-2026-00127", 9, "DOC-110", 0, 14, 30, [("physio_package", "PKG-PHY-SHOULDER", 1), ("physio_therapy", "TH-HOTCOLD", 1)], 299.0, 2200.0, "UPI", "UPI/260922/889900", "Reception Counter 1"),
        ("INV-2026-00128", 16, "DOC-103", 0, 15, 55, [("physio_therapy", "TH-IFT", 1)], 0.0, 0.0, "Cash", "", "Reception Counter 1"),
    ]

    rc_counter = 101
    ord_counter = 1

    for inv_no, p_idx, doc_id, days_ago, hr, mn, item_specs, disc_val, paid_amt, mode, ref, counter in invoice_specs:
        patient = patients[p_idx]
        inv_dt = now_dt - timedelta(days=days_ago) + timedelta(hours=hr, minutes=mn)
        subtotal = 0.0
        built_items = []
        has_pathology = False
        path_amount = 0.0

        for itype, icode, qty in item_specs:
            if itype == "pathology_test":
                obj = test_map[icode]
                name, cat, price = obj.name, obj.category, obj.price
                has_pathology = True
                path_amount += price * qty
            elif itype == "pathology_package":
                obj = pkg_map[icode]
                name, cat, price = obj.name, "Health Package", obj.offer_price
                has_pathology = True
                path_amount += price * qty
            elif itype == "physio_therapy":
                obj = therapy_map[icode]
                name, cat, price = obj.name, obj.category, obj.rate
            else:
                obj = physio_pkg_map[icode]
                name, cat, price = obj.name, "Physio Package", obj.package_price

            line_total = price * qty
            subtotal += line_total
            built_items.append((itype, icode, name, cat, price, qty, line_total))

        net_amount = max(0.0, subtotal - disc_val)
        due_amount = max(0.0, net_amount - paid_amt)
        status = "PAID" if due_amount == 0 else ("PARTIAL" if paid_amt > 0 else "UNPAID")

        inv = Invoice(
            invoice_no=inv_no,
            patient_id=patient.id,
            doctor_id=doc_id,
            invoice_date=inv_dt,
            subtotal=subtotal,
            discount_type="FLAT",
            discount_value=disc_val,
            discount_amount=disc_val,
            net_amount=net_amount,
            paid_amount=paid_amt,
            due_amount=due_amount,
            status=status,
            created_by=counter,
        )
        db.add(inv)
        db.flush()

        for itype, icode, name, cat, price, qty, line_total in built_items:
            db.add(InvoiceItem(
                invoice_id=inv.id,
                item_type=itype,
                item_code=icode,
                item_name=name,
                category=cat,
                unit_price=price,
                quantity=qty,
                line_total=line_total,
            ))

        if paid_amt > 0:
            db.add(Payment(
                receipt_no=f"RC-2026-{rc_counter:05d}",
                invoice_id=inv.id,
                patient_id=patient.id,
                amount=paid_amt,
                mode=mode,
                reference_id=ref,
                notes="Counter settlement",
                balance_after=due_amount,
                received_by=counter,
                paid_at=inv_dt + timedelta(minutes=5),
            ))
            rc_counter += 1

        if has_pathology and ord_counter <= 17:
            order_status = ["PROCESSING", "READY", "SAMPLE COLLECTED"][(ord_counter - 1) % 3]
            db.add(LabOrder(
                order_no=f"ORD-2026-{ord_counter:03d}",
                invoice_id=inv.id,
                patient_id=patient.id,
                doctor_id=doc_id,
                order_date=inv_dt,
                amount=path_amount,
                status=order_status,
            ))
            ord_counter += 1

    # 8. Physio Sessions (24 sessions matching exact mix: 14 COMPLETED, 10 SCHEDULED)
    sessions_seed = [
        (0, "PKG-PHY-10", "Comprehensive 10-Session Pain Relief Package", 6, 10, "Dr. Rohit Mathur (PT)", 0, 10, 0, "Core stabilization drills and Maitland thoracic mobilization. Significant pain drop.", 450.0, "COMPLETED"),
        (0, "PKG-PHY-10", "Comprehensive 10-Session Pain Relief Package", 7, 10, "Dr. Rohit Mathur (PT)", -2, 10, 0, "Comprehensive 10-Session Pain Relief Package", 450.0, "SCHEDULED"),
        (2, "PKG-PHY-05", "Spine & Sciatica 5-Session Relief Protocol", 3, 5, "Dr. Sneha Roy (PT)", 0, 11, 30, "Cervical traction 7kg followed by dry needling to levator scapulae.", 500.0, "COMPLETED"),
        (4, "PKG-PHY-10", "Comprehensive 10-Session Pain Relief Package", 1, 10, "Dr. Rohit Mathur (PT)", 0, 12, 15, "Hamstring assessment, class IV laser therapy 8W, eccentric isometrics.", 450.0, "COMPLETED"),
        (9, "PKG-PHY-10", "Comprehensive 10-Session Pain Relief Package", 2, 10, "Dr. Sneha Roy (PT)", 0, 14, 0, "Comprehensive 10-Session Pain Relief Package", 450.0, "SCHEDULED"),
        (10, "PKG-PHY-15", "Neuro & Stroke Intensive Rehabilitation (15 Sessions)", 8, 15, "Dr. Rohit Mathur (PT)", 0, 15, 30, "Neuro & Stroke Intensive Rehabilitation (15 Sessions)", 766.0, "SCHEDULED"),
        (11, "PKG-PHY-SHOULDER", "Single Rehab Modality", 4, 8, "Dr. Sneha Roy (PT)", 0, 16, 30, "", 450.0, "SCHEDULED"),
        (16, "PKG-PHY-05", "Spine & Sciatica 5-Session Relief Protocol", 2, 5, "Dr. Rohit Mathur (PT)", 0, 17, 15, "Spine & Sciatica 5-Session Relief Protocol", 500.0, "SCHEDULED"),
        (3, "PKG-PHY-KNEE", "Osteoarthritis Knee & Post-TKR Recovery (10 Sessions)", 10, 10, "Dr. Sneha Roy (PT)", 2, 11, 0, "All 10 sessions completed. Full pain-free knee extension achieved.", 480.0, "COMPLETED"),
        (5, "PKG-PHY-10", "Comprehensive 10-Session Pain Relief Package", 5, 10, "Dr. Rohit Mathur (PT)", 0, 9, 0, "Comprehensive 10-Session Pain Relief Package", 450.0, "COMPLETED"),
        (6, "PKG-PHY-05", "Spine & Sciatica 5-Session Relief Protocol", 4, 5, "Dr. Sneha Roy (PT)", 0, 9, 30, "Spine & Sciatica 5-Session Relief Protocol", 500.0, "COMPLETED"),
        (8, "PKG-PHY-SHOULDER", "Frozen Shoulder Mobilization Package (8 Sessions)", 2, 8, "Dr. Rohit Mathur (PT)", 0, 10, 30, "Frozen Shoulder Mobilization Package (8 Sessions)", 525.0, "COMPLETED"),
        (12, "PKG-PHY-10", "Comprehensive 10-Session Pain Relief Package", 3, 10, "Dr. Sneha Roy (PT)", 0, 11, 0, "Comprehensive 10-Session Pain Relief Package", 450.0, "COMPLETED"),
        (13, "PKG-PHY-05", "Spine & Sciatica 5-Session Relief Protocol", 1, 5, "Dr. Rohit Mathur (PT)", 0, 11, 45, "Spine & Sciatica 5-Session Relief Protocol", 500.0, "COMPLETED"),
        (15, "PKG-PHY-10", "Comprehensive 10-Session Pain Relief Package", 7, 10, "Dr. Sneha Roy (PT)", 0, 12, 45, "Comprehensive 10-Session Pain Relief Package", 450.0, "COMPLETED"),
        (17, "PKG-PHY-SHOULDER", "Frozen Shoulder Mobilization Package (8 Sessions)", 3, 8, "Dr. Rohit Mathur (PT)", 0, 13, 30, "Frozen Shoulder Mobilization Package (8 Sessions)", 525.0, "COMPLETED"),
        (19, "PKG-PHY-10", "Comprehensive 10-Session Pain Relief Package", 4, 10, "Dr. Sneha Roy (PT)", 0, 14, 30, "", 450.0, "COMPLETED"),
        (1, "PKG-PHY-10", "Comprehensive 10-Session Pain Relief Package", 8, 10, "Dr. Rohit Mathur (PT)", 0, 15, 0, "Comprehensive 10-Session Pain Relief Package", 450.0, "COMPLETED"),
        (7, "PKG-PHY-05", "Spine & Sciatica 5-Session Relief Protocol", 2, 5, "Dr. Sneha Roy (PT)", 0, 16, 0, "Spine & Sciatica 5-Session Relief Protocol", 500.0, "SCHEDULED"),
        (4, "PKG-PHY-10", "Comprehensive 10-Session Pain Relief Package", 6, 10, "Dr. Rohit Mathur (PT)", 0, 17, 0, "Comprehensive 10-Session Pain Relief Package", 450.0, "SCHEDULED"),
        (14, "PKG-PHY-SHOULDER", "Frozen Shoulder Mobilization Package (8 Sessions)", 5, 8, "Dr. Sneha Roy (PT)", 0, 17, 45, "Frozen Shoulder Mobilization Package (8 Sessions)", 525.0, "SCHEDULED"),
        (18, "PKG-PHY-05", "Spine & Sciatica 5-Session Relief Protocol", 3, 5, "Dr. Rohit Mathur (PT)", 0, 18, 15, "Spine & Sciatica 5-Session Relief Protocol", 500.0, "SCHEDULED"),
        (2, "PKG-PHY-10", "Comprehensive 10-Session Pain Relief Package", 9, 10, "Dr. Sneha Roy (PT)", 0, 18, 45, "Comprehensive 10-Session Pain Relief Package", 450.0, "SCHEDULED"),
        (9, "PKG-PHY-SHOULDER", "Frozen Shoulder Mobilization Package (8 Sessions)", 4, 8, "Dr. Rohit Mathur (PT)", 0, 19, 15, "Frozen Shoulder Mobilization Package (8 Sessions)", 525.0, "SCHEDULED"),
    ]
    for p_idx, pkg_code, proto, s_num, tot_s, therapist, days_ago, hr, mn, notes, val, st in sessions_seed:
        sched_dt = now_dt - timedelta(days=days_ago) + timedelta(hours=hr, minutes=mn)
        db.add(PhysioSession(
            patient_id=patients[p_idx].id,
            package_id=physio_pkg_map[pkg_code].id,
            protocol_name=proto,
            session_number=s_num,
            total_sessions=tot_s,
            therapist_name=therapist,
            scheduled_at=sched_dt,
            case_notes=notes,
            session_value=val,
            status=st,
        ))

    db.commit()
