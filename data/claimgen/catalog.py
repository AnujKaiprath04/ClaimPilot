"""Reference data for the synthetic generator.

Every hospital, insurer and person is fictional. Prices are rough, plausible
2025-26 figures for private hospitals in Indian tier-1/2 cities, good enough to
make the fraud patterns (inflated bills, odd lengths of stay) measurable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class PricedItem:
    name: str
    price: Decimal


def _items(*pairs: tuple[str, int]) -> tuple[PricedItem, ...]:
    return tuple(PricedItem(n, Decimal(p)) for n, p in pairs)


@dataclass(frozen=True, slots=True)
class Condition:
    key: str
    diagnosis: str
    icd10: str
    los: tuple[int, int]
    """Typical length of stay in nights (min, max). 0 = day care."""
    investigations: tuple[str, ...]
    pharmacy: tuple[str, ...]
    procedure: str | None = None
    surgeon_fee: tuple[int, int] = (0, 0)
    ot_charges: tuple[int, int] = (0, 0)
    implant: tuple[str, int, int] | None = None
    icu_days: tuple[int, int] = (0, 0)
    age: tuple[int, int] = (5, 80)
    is_accident: bool = False
    waiting_months: int = 0
    """Specific-disease waiting period under Excl02 (0, 24 or 36)."""
    ped_candidate: bool = False
    """Commonly declared as a pre-existing disease (Excl01)."""
    is_cataract: bool = False
    summary: str = ""

    @property
    def is_surgical(self) -> bool:
        return self.procedure is not None

    @property
    def icd_category(self) -> str:
        return self.icd10[:3]


CONDITIONS: tuple[Condition, ...] = (
    Condition(
        "dengue",
        "Dengue fever with thrombocytopenia",
        "A90",
        (3, 5),
        ("Complete Blood Count", "Dengue NS1 Antigen", "Dengue IgM/IgG", "Liver Function Test"),
        ("IV Normal Saline 500 ml", "Inj. Paracetamol 1 g infusion", "Inj. Pantoprazole 40 mg"),
        summary="Admitted with high-grade fever, myalgia and falling platelet count. Managed "
        "with IV fluids and supportive care with daily platelet monitoring. Platelets recovered.",
    ),
    Condition(
        "typhoid",
        "Enteric fever (typhoid)",
        "A01.0",
        (4, 7),
        ("Complete Blood Count", "Widal Test", "Blood Culture", "Liver Function Test"),
        ("Inj. Ceftriaxone 1 g", "IV Normal Saline 500 ml", "Inj. Pantoprazole 40 mg"),
        summary="Presented with step-ladder fever and abdominal discomfort. Blood culture "
        "positive for S. typhi. Treated with IV ceftriaxone; afebrile for 48 hours at discharge.",
    ),
    Condition(
        "malaria",
        "Plasmodium vivax malaria",
        "B51.9",
        (3, 5),
        (
            "Complete Blood Count",
            "Malaria Antigen (Card)",
            "Peripheral Smear",
            "Kidney Function Test",
        ),
        ("Inj. Artesunate 60 mg", "IV Normal Saline 500 ml", "Inj. Paracetamol 1 g infusion"),
        summary="Fever with chills and rigors; smear positive for P. vivax. Treated with IV "
        "artesunate followed by oral therapy. Clinically improved.",
    ),
    Condition(
        "gastroenteritis",
        "Acute gastroenteritis with dehydration",
        "A09",
        (2, 3),
        ("Complete Blood Count", "Serum Electrolytes", "Kidney Function Test", "Stool Routine"),
        ("IV Ringer Lactate 500 ml", "Inj. Ondansetron 4 mg", "Inj. Pantoprazole 40 mg"),
        summary="Multiple episodes of loose stools and vomiting with moderate dehydration. "
        "Rehydrated with IV fluids and antiemetics. Tolerating oral diet at discharge.",
    ),
    Condition(
        "pneumonia",
        "Community-acquired pneumonia",
        "J18.9",
        (4, 7),
        ("Complete Blood Count", "Chest X-Ray", "Blood Culture", "C-Reactive Protein"),
        ("Inj. Ceftriaxone 1 g", "Inj. Azithromycin 500 mg", "Nebulisation Budesonide"),
        summary="Fever, productive cough and breathlessness with right lower zone consolidation "
        "on chest X-ray. Treated with IV antibiotics and nebulisation. Saturation normal on air.",
    ),
    Condition(
        "appendicitis",
        "Acute appendicitis",
        "K35.80",
        (2, 4),
        ("Complete Blood Count", "USG Abdomen", "Urine Routine", "Coagulation Profile"),
        ("Inj. Ceftriaxone 1 g", "Inj. Metronidazole 500 mg", "Inj. Tramadol 50 mg"),
        procedure="Laparoscopic appendicectomy",
        surgeon_fee=(25000, 45000),
        ot_charges=(12000, 22000),
        summary="Right iliac fossa pain with tenderness; USG suggestive of acute appendicitis. "
        "Underwent laparoscopic appendicectomy. Uneventful post-operative recovery.",
    ),
    Condition(
        "fracture_forearm",
        "Fracture of shaft of radius and ulna (road traffic accident)",
        "S52.20",
        (2, 4),
        ("X-Ray Forearm AP/Lateral", "Complete Blood Count", "Coagulation Profile", "ECG"),
        ("Inj. Ceftriaxone 1 g", "Inj. Diclofenac 75 mg", "Inj. Tetanus Toxoid"),
        procedure="Open reduction and internal fixation with plating",
        surgeon_fee=(30000, 50000),
        ot_charges=(15000, 25000),
        implant=("LC-DCP plate with screws", 18000, 32000),
        age=(18, 65),
        is_accident=True,
        summary="Sustained injury to the left forearm in a two-wheeler accident. X-ray showed "
        "displaced fractures of radius and ulna. ORIF with plating done under regional block.",
    ),
    Condition(
        "head_injury",
        "Concussion following road traffic accident",
        "S06.0",
        (2, 4),
        ("CT Brain (Plain)", "Complete Blood Count", "Serum Electrolytes", "ECG"),
        ("Inj. Levetiracetam 500 mg", "IV Normal Saline 500 ml", "Inj. Ondansetron 4 mg"),
        age=(16, 70),
        is_accident=True,
        summary="Brief loss of consciousness after a road traffic accident. CT brain normal. "
        "Observed with neuro-charting; no deficits. Discharged with head-injury advice.",
    ),
    Condition(
        "mi",
        "Acute anterior wall myocardial infarction",
        "I21.0",
        (4, 7),
        ("ECG", "Troponin I", "2D Echocardiography", "Lipid Profile", "Coronary Angiography"),
        ("Inj. Enoxaparin 40 mg", "Tab. Ticagrelor 90 mg", "Tab. Atorvastatin 80 mg"),
        procedure="Primary PTCA with drug-eluting stent to LAD",
        surgeon_fee=(40000, 60000),
        ot_charges=(25000, 40000),
        implant=("Drug-eluting coronary stent", 29600, 38000),
        icu_days=(2, 3),
        age=(40, 80),
        summary="Retrosternal chest pain with ST elevation in V1-V4. Taken up for primary PTCA "
        "with one drug-eluting stent to LAD. Monitored in CCU. Haemodynamically stable.",
    ),
    Condition(
        "cataract",
        "Senile cataract, right eye",
        "H25.9",
        (0, 0),
        ("Biometry (A-Scan)", "Complete Blood Count", "Blood Sugar (Random)"),
        ("Moxifloxacin Eye Drops", "Prednisolone Acetate Eye Drops"),
        procedure="Phacoemulsification with foldable IOL, right eye",
        surgeon_fee=(18000, 30000),
        ot_charges=(8000, 14000),
        implant=("Foldable hydrophobic IOL", 15000, 32000),
        age=(52, 80),
        waiting_months=24,
        is_cataract=True,
        summary="Progressive diminution of vision in the right eye. Underwent uneventful "
        "phacoemulsification with foldable IOL implantation as a day-care procedure.",
    ),
    Condition(
        "hernia",
        "Unilateral inguinal hernia",
        "K40.90",
        (1, 3),
        ("Complete Blood Count", "USG Inguinal Region", "Coagulation Profile", "ECG"),
        ("Inj. Ceftriaxone 1 g", "Inj. Tramadol 50 mg", "Inj. Pantoprazole 40 mg"),
        procedure="Laparoscopic hernioplasty (TEP) with mesh",
        surgeon_fee=(30000, 45000),
        ot_charges=(12000, 20000),
        implant=("Polypropylene mesh 15x15 cm", 6000, 12000),
        age=(25, 75),
        waiting_months=24,
        summary="Reducible right inguinal swelling for 8 months. Underwent laparoscopic TEP "
        "repair with mesh. Post-operative period uneventful.",
    ),
    Condition(
        "gallstones",
        "Symptomatic cholelithiasis",
        "K80.20",
        (2, 3),
        ("USG Abdomen", "Liver Function Test", "Complete Blood Count", "Coagulation Profile"),
        ("Inj. Ceftriaxone 1 g", "Inj. Pantoprazole 40 mg", "Inj. Tramadol 50 mg"),
        procedure="Laparoscopic cholecystectomy",
        surgeon_fee=(35000, 50000),
        ot_charges=(15000, 25000),
        age=(25, 75),
        waiting_months=24,
        summary="Recurrent right upper quadrant pain; USG showed multiple gallbladder calculi. "
        "Underwent laparoscopic cholecystectomy. Recovered well.",
    ),
    Condition(
        "kidney_stone",
        "Right ureteric calculus",
        "N20.1",
        (1, 3),
        ("CT KUB", "Urine Routine", "Kidney Function Test", "Complete Blood Count"),
        ("Inj. Diclofenac 75 mg", "Inj. Ceftriaxone 1 g", "Tab. Tamsulosin 0.4 mg"),
        procedure="Ureteroscopic lithotripsy with DJ stenting",
        surgeon_fee=(30000, 45000),
        ot_charges=(12000, 20000),
        implant=("Double-J ureteric stent", 2500, 5000),
        age=(20, 70),
        waiting_months=24,
        summary="Right colicky flank pain; CT KUB showed 9 mm right upper ureteric calculus. "
        "URSL with DJ stenting done. Pain free at discharge.",
    ),
    Condition(
        "knee_replacement",
        "Primary osteoarthritis, right knee",
        "M17.11",
        (4, 6),
        (
            "X-Ray Knee AP/Lateral",
            "Complete Blood Count",
            "2D Echocardiography",
            "Coagulation Profile",
        ),
        ("Inj. Cefuroxime 1.5 g", "Inj. Enoxaparin 40 mg", "Inj. Tramadol 50 mg"),
        procedure="Total knee replacement, right",
        surgeon_fee=(60000, 90000),
        ot_charges=(30000, 45000),
        implant=("Cemented knee implant system", 55000, 90000),
        age=(55, 80),
        waiting_months=36,
        summary="Chronic right knee pain limiting mobility, grade IV osteoarthritis on X-ray. "
        "Underwent cemented TKR. Mobilised with walker on post-operative day 1.",
    ),
    Condition(
        "diabetes",
        "Uncontrolled type 2 diabetes mellitus with hyperglycaemia",
        "E11.65",
        (3, 5),
        (
            "HbA1c",
            "Blood Sugar Profile",
            "Kidney Function Test",
            "Serum Electrolytes",
            "Urine Ketones",
        ),
        ("Inj. Human Insulin (Regular)", "IV Normal Saline 500 ml", "Inj. Pantoprazole 40 mg"),
        age=(35, 80),
        ped_candidate=True,
        summary="Admitted with polyuria, lethargy and random blood sugar of 486 mg/dl. "
        "Controlled with insulin infusion, switched to basal-bolus regimen.",
    ),
    Condition(
        "hypertension",
        "Hypertensive urgency",
        "I16.0",
        (2, 3),
        ("ECG", "2D Echocardiography", "Kidney Function Test", "Serum Electrolytes"),
        ("Inj. Labetalol 20 mg", "Tab. Amlodipine 5 mg", "Tab. Telmisartan 40 mg"),
        age=(35, 80),
        ped_candidate=True,
        summary="Severe headache with BP 210/120 mmHg without end-organ damage. BP gradually "
        "controlled with oral and IV antihypertensives.",
    ),
    Condition(
        "asthma",
        "Acute exacerbation of bronchial asthma",
        "J45.901",
        (2, 4),
        ("Complete Blood Count", "Chest X-Ray", "Arterial Blood Gas", "Serum Electrolytes"),
        ("Nebulisation Budesonide", "Nebulisation Salbutamol", "Inj. Hydrocortisone 100 mg"),
        age=(10, 70),
        ped_candidate=True,
        summary="Acute breathlessness with wheeze; known asthmatic. Managed with nebulised "
        "bronchodilators and IV steroids. Peak flow improved.",
    ),
)

CONDITIONS_BY_KEY = {c.key: c for c in CONDITIONS}

INVESTIGATION_PRICES: dict[str, Decimal] = {
    name: Decimal(price)
    for name, price in (
        ("Complete Blood Count", 450),
        ("Dengue NS1 Antigen", 1200),
        ("Dengue IgM/IgG", 1100),
        ("Liver Function Test", 900),
        ("Widal Test", 400),
        ("Blood Culture", 1600),
        ("Malaria Antigen (Card)", 700),
        ("Peripheral Smear", 300),
        ("Kidney Function Test", 900),
        ("Serum Electrolytes", 800),
        ("Stool Routine", 300),
        ("Chest X-Ray", 650),
        ("C-Reactive Protein", 700),
        ("USG Abdomen", 1800),
        ("Urine Routine", 250),
        ("Coagulation Profile", 950),
        ("X-Ray Forearm AP/Lateral", 900),
        ("ECG", 350),
        ("CT Brain (Plain)", 4200),
        ("Troponin I", 1400),
        ("2D Echocardiography", 2500),
        ("Lipid Profile", 700),
        ("Coronary Angiography", 15000),
        ("Biometry (A-Scan)", 1500),
        ("Blood Sugar (Random)", 120),
        ("USG Inguinal Region", 1500),
        ("CT KUB", 4800),
        ("X-Ray Knee AP/Lateral", 900),
        ("HbA1c", 600),
        ("Blood Sugar Profile", 400),
        ("Urine Ketones", 250),
        ("Arterial Blood Gas", 1500),
    )
}

PHARMACY_PRICES: dict[str, Decimal] = {
    name: Decimal(price)
    for name, price in (
        ("IV Normal Saline 500 ml", 45),
        ("IV Ringer Lactate 500 ml", 55),
        ("Inj. Paracetamol 1 g infusion", 180),
        ("Inj. Pantoprazole 40 mg", 65),
        ("Inj. Ceftriaxone 1 g", 95),
        ("Inj. Artesunate 60 mg", 320),
        ("Inj. Ondansetron 4 mg", 30),
        ("Inj. Azithromycin 500 mg", 380),
        ("Nebulisation Budesonide", 45),
        ("Nebulisation Salbutamol", 25),
        ("Inj. Metronidazole 500 mg", 40),
        ("Inj. Tramadol 50 mg", 25),
        ("Inj. Diclofenac 75 mg", 20),
        ("Inj. Tetanus Toxoid", 35),
        ("Inj. Levetiracetam 500 mg", 260),
        ("Inj. Enoxaparin 40 mg", 450),
        ("Tab. Ticagrelor 90 mg", 45),
        ("Tab. Atorvastatin 80 mg", 25),
        ("Moxifloxacin Eye Drops", 180),
        ("Prednisolone Acetate Eye Drops", 120),
        ("Tab. Tamsulosin 0.4 mg", 15),
        ("Inj. Cefuroxime 1.5 g", 260),
        ("Inj. Human Insulin (Regular)", 180),
        ("Inj. Labetalol 20 mg", 210),
        ("Tab. Amlodipine 5 mg", 5),
        ("Tab. Telmisartan 40 mg", 9),
        ("Inj. Hydrocortisone 100 mg", 55),
    )
}

PAYABLE_CONSUMABLES = _items(("IV Cannula 20G", 120), ("Syringes and needles pack", 150))
SURGICAL_CONSUMABLES = _items(("Surgical drape set", 900), ("Sutures and staples", 1400))

# IRDAI "List I" style items that are not payable under the standard product.
NON_PAYABLE_ITEMS = _items(
    ("Admission kit", 750),
    ("Gloves (pairs)", 25),
    ("Adult diapers", 40),
    ("Digital thermometer", 180),
    ("Toiletries kit", 350),
    ("Registration charges", 200),
    ("Documentation charges", 500),
    ("Attendant food charges", 300),
)
NON_PAYABLE_NAMES = frozenset(i.name for i in NON_PAYABLE_ITEMS)
PER_DAY_NON_PAYABLES = frozenset({"Gloves (pairs)", "Adult diapers", "Attendant food charges"})

ROOM_TYPES: tuple[tuple[str, int, int], ...] = (
    ("General ward", 1200, 2500),
    ("Twin sharing room", 2500, 4000),
    ("Single private room", 4500, 8000),
    ("Deluxe room", 8000, 12000),
)


@dataclass(frozen=True, slots=True)
class HospitalProfile:
    code: str
    name: str
    city: str
    state: str
    state_code: str
    price_tier: Decimal
    layout: int
    phone: str = field(default="")


_HOSPITALS: tuple[tuple[str, str, str, str, str, str, int], ...] = (
    ("SMH", "Sunmarg Multispeciality Hospital", "Pune", "Maharashtra", "MH", "1.15", 0),
    ("NJH", "Navjeevan Hospital & Research Centre", "Nagpur", "Maharashtra", "MH", "0.95", 1),
    ("LCH", "Lotusbay Care Hospital", "Bengaluru", "Karnataka", "KA", "1.25", 2),
    ("SSM", "Shree Saikripa Medicare", "Indore", "Madhya Pradesh", "MP", "0.85", 0),
    ("AVH", "Aravali Valley Hospital", "Jaipur", "Rajasthan", "RJ", "1.00", 1),
    ("KMC", "Kaveripatnam Medical Centre", "Coimbatore", "Tamil Nadu", "TN", "0.95", 2),
    ("GMH", "Gomti Mission Hospital", "Lucknow", "Uttar Pradesh", "UP", "0.90", 0),
    ("PHS", "Periyar Health Sciences Hospital", "Kochi", "Kerala", "KL", "1.05", 1),
    (
        "UDH",
        "Udayagiri District Hospital Pvt Ltd",
        "Visakhapatnam",
        "Andhra Pradesh",
        "AP",
        "0.85",
        2,
    ),
    ("SKH", "Sukhmani Kirpa Hospital", "Chandigarh", "Chandigarh", "CH", "1.10", 0),
    ("BPH", "Bhojtal Prime Hospital", "Bhopal", "Madhya Pradesh", "MP", "0.90", 1),
    ("GHC", "Gangatat Heart & Critical Care", "Patna", "Bihar", "BR", "0.85", 2),
    ("SAH", "Sahyadri Arogya Hospital", "Nashik", "Maharashtra", "MH", "1.00", 0),
    ("MCH", "Marina Crest Hospital", "Chennai", "Tamil Nadu", "TN", "1.30", 1),
    ("HCH", "Hussainabad Citizens Hospital", "Hyderabad", "Telangana", "TG", "1.20", 2),
    ("NSH", "Narmada Sevashram Hospital", "Vadodara", "Gujarat", "GJ", "0.95", 0),
)

HOSPITALS: tuple[HospitalProfile, ...] = tuple(
    HospitalProfile(code, name, city, state, sc, Decimal(tier), layout)
    for code, name, city, state, sc, tier, layout in _HOSPITALS
)

INSURERS: tuple[tuple[str, str], ...] = (
    ("ARN", "Arunodaya General Insurance Ltd."),
    ("NVH", "Navya Health Insurance Ltd."),
    ("SSI", "Sahyadri Shield Insurance Co. Ltd."),
)

SUM_INSURED_CHOICES: tuple[tuple[int, int], ...] = (
    # (amount in INR, relative weight)
    (200000, 3),
    (300000, 4),
    (500000, 5),
    (750000, 2),
    (1000000, 2),
)

CLAUSES = {
    "room_rent": "C1.i",
    "icu": "C1.ii",
    "cataract": "C3",
    "copay": "G4",
    "non_payable": "Annexure-I",
    "sum_insured": "C1",
    "ped": "Excl01",
    "specific_waiting": "Excl02",
    "initial_waiting": "Excl03",
    "not_in_force": "SCH.1",
    "fraud": "G2",
}
"""Clause ids cited by the ground-truth adjudicator. They are the ids used in
`data/policy/arogya_sanjeevani_v1.md` (Excl01-03 are the IRDAI standard exclusion
codes); a test checks every id here exists in the wording."""
