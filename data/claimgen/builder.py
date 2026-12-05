"""Builds the *content* of synthetic claims (no rendering).

`ClaimBuilder.build(scenario)` returns a `ClaimDraft`: a policy, an insured
patient and the three documents, constructed so that the scenario holds
(e.g. a room rate above the policy limit for ROOM_RENT_EXCESS).
"""

from __future__ import annotations

import random
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from faker import Faker

from claimgen.catalog import (
    CONDITIONS,
    CONDITIONS_BY_KEY,
    HOSPITALS,
    INSURERS,
    INVESTIGATION_PRICES,
    NON_PAYABLE_ITEMS,
    PAYABLE_CONSUMABLES,
    PER_DAY_NON_PAYABLES,
    PHARMACY_PRICES,
    ROOM_TYPES,
    SUM_INSURED_CHOICES,
    SURGICAL_CONSUMABLES,
    Condition,
    HospitalProfile,
)
from claimgen.scenarios import FRAUD_SCENARIOS, Scenario
from claimpilot.domain import (
    BillCategory,
    BillLineItem,
    ClaimDocuments,
    ClaimForm,
    DischargeSummary,
    FraudPattern,
    Gender,
    Hospital,
    HospitalBill,
    InsuredMember,
    Patient,
    Policy,
    PolicyTerms,
    to_inr,
)

ZERO = Decimal("0")
TERMS = PolicyTerms()
DECLARABLE_PEDS = ("E11.9", "I10", "J45.909", "E03.9")
INFLATION_CATEGORIES = frozenset(
    {
        BillCategory.PHARMACY,
        BillCategory.INVESTIGATIONS,
        BillCategory.PROCEDURE,
        BillCategory.OT_CHARGES,
        BillCategory.IMPLANTS,
    }
)


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return date(year, month, min(d.day, monthrange(year, month)[1]))


def _round_to(value: float, step: int) -> Decimal:
    return Decimal(max(step, round(value / step) * step))


@dataclass(slots=True)
class ClaimDraft:
    scenario: Scenario
    condition: Condition
    hospital: HospitalProfile
    policy: Policy
    member_id: str
    documents: ClaimDocuments
    fraud_patterns: tuple[FraudPattern, ...] = ()
    duplicate_source: ClaimDraft | None = field(default=None, repr=False)

    @property
    def is_fraud(self) -> bool:
        return bool(self.fraud_patterns)


class ClaimBuilder:
    def __init__(self, seed: int, as_of: date) -> None:
        self.rng = random.Random(seed)
        self.fake = Faker("en_IN")
        self.fake.seed_instance(seed)
        self.as_of = as_of
        self._serial = 0

    # ------------------------------------------------------------ helpers
    def _next_serial(self) -> int:
        self._serial += 1
        return self._serial

    def _uniform_int(self, lo: int, hi: int) -> int:
        return self.rng.randint(lo, hi) if hi > lo else lo

    def _person_name(self, gender: Gender) -> str:
        first = (
            self.fake.first_name_male() if gender == Gender.MALE else self.fake.first_name_female()
        )
        return f"{first} {self.fake.last_name()}"

    def _phone(self) -> str:
        return f"+91 {self.rng.choice('6789')}{self.rng.randint(0, 999_999_999):09d}"

    def _dob(self, age: int, on: date) -> date:
        return on - timedelta(days=age * 365 + self.rng.randint(0, 364))

    # ------------------------------------------------------------ choices
    def _pick_condition(self, scenario: Scenario) -> Condition:
        pool: list[Condition]
        if scenario == Scenario.CATARACT_SUBLIMIT:
            return CONDITIONS_BY_KEY["cataract"]
        if scenario == Scenario.ICU_EXCESS:
            return CONDITIONS_BY_KEY["mi"]
        if scenario == Scenario.SPECIFIC_WAITING:
            pool = [c for c in CONDITIONS if c.waiting_months]
        elif scenario == Scenario.PED_WAITING:
            pool = [c for c in CONDITIONS if c.ped_candidate]
        elif scenario in (Scenario.INITIAL_WAITING, Scenario.FRAUD_EARLY_POLICY):
            pool = [c for c in CONDITIONS if not c.is_accident and not c.waiting_months]
        elif scenario == Scenario.FRAUD_UNUSUAL_LOS:
            pool = [c for c in CONDITIONS if c.los[1] > 0 and not c.icu_days[1]]
        else:
            pool = [c for c in CONDITIONS if not c.is_cataract]
        return self.rng.choice(pool)

    def _cover_age(self, scenario: Scenario, condition: Condition) -> tuple[int, int]:
        """(days, months) of continuous cover at admission, chosen for the scenario."""
        if scenario == Scenario.INITIAL_WAITING:
            return self._uniform_int(3, 27), 0
        if scenario == Scenario.FRAUD_EARLY_POLICY:
            return self._uniform_int(31, 75), 0
        if scenario == Scenario.SPECIFIC_WAITING:
            return 0, self._uniform_int(2, condition.waiting_months - 1)
        if scenario == Scenario.PED_WAITING:
            return 0, self._uniform_int(2, 35)
        return 0, self._uniform_int(max(condition.waiting_months, 1) + 1, 84)

    def _sum_insured(self, minimum: Decimal = ZERO) -> Decimal:
        choices = [(Decimal(a), w) for a, w in SUM_INSURED_CHOICES if Decimal(a) >= minimum]
        if not choices:
            return Decimal(SUM_INSURED_CHOICES[-1][0])
        amounts = [a for a, _ in choices]
        weights = [w for _, w in choices]
        picked: Decimal = self.rng.choices(amounts, weights=weights)[0]
        return picked

    # ------------------------------------------------------------ people & policy
    def _patient_member(
        self, condition: Condition, admission: date, serial: int, ped: tuple[str, ...]
    ) -> InsuredMember:
        age = self._uniform_int(*condition.age)
        gender = self.rng.choice([Gender.MALE, Gender.FEMALE])
        if age < 21:
            relationship = "son" if gender == Gender.MALE else "daughter"
        elif age >= 58 and self.rng.random() < 0.5:
            relationship = "father" if gender == Gender.MALE else "mother"
        else:
            relationship = self.rng.choice(["self", "self", "spouse"])
        return InsuredMember(
            member_id=f"M{serial:06d}-01",
            name=self._person_name(gender),
            gender=gender,
            date_of_birth=self._dob(age, admission),
            relationship=relationship,
            pre_existing_conditions=ped,
        )

    def _holder(self, patient: InsuredMember, admission: date, serial: int) -> InsuredMember:
        if patient.relationship == "self":
            return patient
        gender = self.rng.choice([Gender.MALE, Gender.FEMALE])
        return InsuredMember(
            member_id=f"M{serial:06d}-00",
            name=self._person_name(gender),
            gender=gender,
            date_of_birth=self._dob(self._uniform_int(30, 60), admission),
            relationship="self",
        )

    def _peds(self, scenario: Scenario, condition: Condition, age: int) -> tuple[str, ...]:
        if scenario == Scenario.PED_WAITING:
            return (condition.icd10,)
        if age >= 45 and self.rng.random() < 0.3:
            options = [c for c in DECLARABLE_PEDS if c[:3] != condition.icd_category]
            return (self.rng.choice(options),)
        return ()

    def _policy(
        self,
        admission: date,
        cover: tuple[int, int],
        members: tuple[InsuredMember, ...],
        sum_insured: Decimal,
        serial: int,
    ) -> Policy:
        days, months = cover
        # add_months keeps the day of month, so months_since_inception == months exactly
        inception = admission - timedelta(days=days) if days else add_months(admission, -months)
        years = (admission - inception).days // 365
        period_start = add_months(inception, 12 * years)
        if period_start > admission:
            period_start = add_months(inception, 12 * (years - 1))
        code, insurer = self.rng.choice(INSURERS)
        holder = next(m for m in members if m.relationship == "self")
        return Policy(
            policy_number=f"AS/{code}/{inception.year}/{serial:08d}",
            insurer_name=insurer,
            holder_name=holder.name,
            phone=self._phone(),
            sum_insured=sum_insured,
            inception_date=inception,
            period_start=period_start,
            period_end=add_months(period_start, 12) - timedelta(days=1),
            members=members,
        )

    # ------------------------------------------------------------ bill
    def _room_rate(self, scenario: Scenario, limit: Decimal) -> tuple[str, Decimal]:
        if scenario == Scenario.ROOM_RENT_EXCESS:
            rate = _round_to(float(limit) * self.rng.uniform(1.25, 2.2), 100)
        else:
            eligible = [r for r in ROOM_TYPES if r[1] <= limit]
            _, lo, hi = self.rng.choice(eligible)
            rate = _round_to(self.rng.uniform(lo, min(hi, float(limit))), 100)
            rate = min(rate, limit)
        name = next((n for n, lo, hi in reversed(ROOM_TYPES) if rate >= lo), ROOM_TYPES[0][0])
        return name, rate

    def _line(
        self, description: str, category: BillCategory, qty: int, unit: Decimal
    ) -> BillLineItem:
        unit = to_inr(unit)
        return BillLineItem(
            description=description,
            category=category,
            quantity=qty,
            unit_price=unit,
            amount=unit * qty,
        )

    def _priced(self, base: Decimal, tier: Decimal) -> Decimal:
        return _round_to(float(base * tier) * self.rng.uniform(0.9, 1.1), 5)

    def _stay_lines(
        self, scenario: Scenario, condition: Condition, los: int, sum_insured: Decimal
    ) -> list[BillLineItem]:
        """Room (or day-care bed) and ICU lines; this is where SI-based limits bite."""
        room_limit, icu_limit = TERMS.room_rent_limit(sum_insured), TERMS.icu_limit(sum_insured)
        if los == 0:
            rate = _round_to(min(float(room_limit), 2500.0), 100)
            return [self._line("Day care bed charges", BillCategory.ROOM_RENT, 1, rate)]
        icu_days = min(self._uniform_int(*condition.icu_days), los - 1)
        room_name, rate = self._room_rate(scenario, room_limit)
        lines = [self._line(f"{room_name} charges", BillCategory.ROOM_RENT, los - icu_days, rate)]
        if icu_days:
            if scenario == Scenario.ICU_EXCESS:
                icu_rate = _round_to(float(icu_limit) * self.rng.uniform(1.2, 1.6), 100)
            else:
                icu_rate = min(_round_to(self.rng.uniform(6000, 12000), 100), icu_limit)
            lines.append(self._line("ICU / CCU charges", BillCategory.ICU, icu_days, icu_rate))
        return lines

    def _care_lines(self, condition: Condition, stay: int, tier: Decimal) -> list[BillLineItem]:
        """Nursing, doctor visits, investigations, drugs and routine consumables."""
        lines = [
            self._line(
                "Nursing charges", BillCategory.NURSING, stay, self._priced(Decimal(700), tier)
            ),
            self._line(
                "Consultant visit charges",
                BillCategory.CONSULTATION,
                stay * self.rng.choice([1, 2]),
                self._priced(Decimal(1000), tier),
            ),
        ]
        lines += [
            self._line(
                t, BillCategory.INVESTIGATIONS, 1, self._priced(INVESTIGATION_PRICES[t], tier)
            )
            for t in condition.investigations
        ]
        lines += [
            self._line(
                d,
                BillCategory.PHARMACY,
                stay * self.rng.randint(1, 3),
                self._priced(PHARMACY_PRICES[d], Decimal(1)),
            )
            for d in condition.pharmacy
        ]
        lines += [
            self._line(i.name, BillCategory.CONSUMABLES, self.rng.randint(1, 3), i.price)
            for i in PAYABLE_CONSUMABLES
        ]
        return lines

    def _surgical_lines(self, condition: Condition, tier: Decimal) -> list[BillLineItem]:
        lines: list[BillLineItem] = []
        if condition.procedure is not None:
            lines += [
                self._line(i.name, BillCategory.CONSUMABLES, 1, i.price)
                for i in SURGICAL_CONSUMABLES
            ]
            surgeon = Decimal(self._uniform_int(*condition.surgeon_fee))
            ot = Decimal(self._uniform_int(*condition.ot_charges))
            lines.append(
                self._line(
                    f"Surgeon fee - {condition.procedure}",
                    BillCategory.PROCEDURE,
                    1,
                    self._priced(surgeon, tier),
                )
            )
            lines.append(
                self._line(
                    "Operation theatre charges", BillCategory.OT_CHARGES, 1, self._priced(ot, tier)
                )
            )
        if condition.implant:
            name, lo, hi = condition.implant
            lines.append(
                self._line(name, BillCategory.IMPLANTS, 1, _round_to(self.rng.uniform(lo, hi), 100))
            )
        return lines

    def _non_payable_lines(self, stay: int) -> list[BillLineItem]:
        lines = []
        for item in self.rng.sample(NON_PAYABLE_ITEMS, self.rng.randint(2, 4)):
            qty = stay * self.rng.randint(2, 6) if item.name in PER_DAY_NON_PAYABLES else 1
            category = (
                BillCategory.MISC if "charges" in item.name.lower() else BillCategory.CONSUMABLES
            )
            lines.append(self._line(item.name, category, qty, item.price))
        return lines

    def _inflate(self, lines: list[BillLineItem]) -> list[BillLineItem]:
        """Fraud pattern: clinical unit prices pumped up 2.2-3.5x."""
        return [
            self._line(
                li.description,
                li.category,
                li.quantity,
                _round_to(float(li.unit_price) * self.rng.uniform(2.2, 3.5), 5),
            )
            if li.category in INFLATION_CATEGORIES
            else li
            for li in lines
        ]

    def _bill_lines(
        self,
        scenario: Scenario,
        condition: Condition,
        hospital: HospitalProfile,
        los: int,
        sum_insured: Decimal,
    ) -> list[BillLineItem]:
        stay = max(los, 1)
        lines = self._stay_lines(scenario, condition, los, sum_insured)
        lines += self._care_lines(condition, stay, hospital.price_tier)
        lines += self._surgical_lines(condition, hospital.price_tier)
        if scenario == Scenario.NON_PAYABLES:
            lines += self._non_payable_lines(stay)
        if scenario == Scenario.FRAUD_INFLATED:
            lines = self._inflate(lines)
        return lines

    # ------------------------------------------------------------ documents
    def _hospital(self, profile: HospitalProfile) -> Hospital:
        return Hospital(
            hospital_id=profile.code,
            name=profile.name,
            city=profile.city,
            state=profile.state,
            registration_number=f"{profile.state_code}/CEA/{2015 + len(profile.name) % 8}/"
            f"{sum(map(ord, profile.code)) * 37 % 100000:05d}",
            phone=f"0{sum(map(ord, profile.name)) % 900 + 100}-"
            f"{sum(map(ord, profile.city)) * 7919 % 10_000_000:07d}",
        )

    def _documents(
        self,
        *,
        condition: Condition,
        hospital: Hospital,
        patient: InsuredMember,
        policy: Policy,
        admission: date,
        los: int,
        lines: list[BillLineItem],
        bill_number: str,
        submitted_on: date | None = None,
    ) -> ClaimDocuments:
        discharge = admission + timedelta(days=los)
        submitted = submitted_on or min(
            discharge + timedelta(days=self.rng.randint(2, 25)), self.as_of
        )
        gross = sum((li.amount for li in lines), ZERO)
        age = (admission - patient.date_of_birth).days // 365
        form = ClaimForm(
            claim_number="PENDING",
            policy_number=policy.policy_number,
            patient=Patient(
                name=patient.name,
                gender=patient.gender,
                date_of_birth=patient.date_of_birth,
                phone=policy.phone,
                member_id=patient.member_id,
            ),
            hospital_name=hospital.name,
            admission_date=admission,
            discharge_date=discharge,
            diagnosis=condition.diagnosis,
            claimed_amount=gross,
            is_accident=condition.is_accident,
            submitted_on=submitted,
        )
        bill = HospitalBill(
            bill_number=bill_number,
            hospital=hospital,
            patient_name=patient.name,
            bill_date=discharge,
            admission_date=admission,
            discharge_date=discharge,
            line_items=tuple(lines),
            gross_amount=gross,
            net_amount=gross,
        )
        doctor_gender = self.rng.choice([Gender.MALE, Gender.FEMALE])
        summary = DischargeSummary(
            hospital_name=hospital.name,
            patient_name=patient.name,
            patient_age=age,
            patient_gender=patient.gender,
            admission_date=admission,
            discharge_date=discharge,
            primary_diagnosis=condition.diagnosis,
            icd10_code=condition.icd10,
            procedures=(condition.procedure,) if condition.procedure else (),
            treating_doctor=f"Dr. {self._person_name(doctor_gender)}",
            clinical_summary=condition.summary,
            condition_at_discharge=self.rng.choice(
                ["Stable", "Stable, afebrile", "Hemodynamically stable", "Improved"]
            ),
        )
        return ClaimDocuments(claim_form=form, hospital_bill=bill, discharge_summary=summary)

    def _los(self, scenario: Scenario, condition: Condition) -> int:
        lo, hi = condition.los
        if scenario == Scenario.FRAUD_UNUSUAL_LOS:
            return max(hi + 5, round(hi * self.rng.uniform(2.5, 4.0)))
        return self._uniform_int(lo, hi)

    # ------------------------------------------------------------ public
    def build(self, scenario: Scenario) -> ClaimDraft:
        if scenario == Scenario.FRAUD_DUPLICATE:
            raise ValueError("use build_duplicate() for duplicate-bill claims")
        serial = self._next_serial()
        condition = self._pick_condition(scenario)
        admission = self.as_of - timedelta(days=self.rng.randint(60, 540))
        los = self._los(scenario, condition)
        profile = self.rng.choice(HOSPITALS)

        patient = self._patient_member(condition, admission, serial, ())
        age = (admission - patient.date_of_birth).days // 365
        patient = patient.model_copy(
            update={"pre_existing_conditions": self._peds(scenario, condition, age)}
        )
        holder = self._holder(patient, admission, serial)
        members = (patient,) if holder is patient else (holder, patient)

        sum_insured = self._sum_insured()
        lines = self._bill_lines(scenario, condition, profile, los, sum_insured)
        total = sum((li.amount for li in lines), ZERO)
        if total > sum_insured * Decimal("0.9"):
            # Keep claims inside the cover so the scenario, not the SI cap, drives the outcome.
            # Room-rent limits depend on SI, so the bill is rebuilt for the new SI.
            sum_insured = self._sum_insured(minimum=total / Decimal("0.9"))
            lines = self._bill_lines(scenario, condition, profile, los, sum_insured)

        policy = self._policy(
            admission, self._cover_age(scenario, condition), members, sum_insured, serial
        )
        hospital = self._hospital(profile)
        bill_number = f"{profile.code}/IP/{admission:%y}/{self.rng.randint(10000, 99999)}"
        docs = self._documents(
            condition=condition,
            hospital=hospital,
            patient=patient,
            policy=policy,
            admission=admission,
            los=los,
            lines=lines,
            bill_number=bill_number,
        )
        fraud = (FRAUD_SCENARIOS[scenario],) if scenario in FRAUD_SCENARIOS else ()
        return ClaimDraft(scenario, condition, profile, policy, patient.member_id, docs, fraud)

    def build_duplicate(self, source: ClaimDraft) -> ClaimDraft:
        """Re-submit `source`'s hospital bill under a different insured person."""
        serial = self._next_serial()
        condition = source.condition
        src_bill = source.documents.hospital_bill
        admission = src_bill.admission_date
        los = (src_bill.discharge_date - admission).days

        patient = self._patient_member(condition, admission, serial, ())
        holder = self._holder(patient, admission, serial)
        members = (patient,) if holder is patient else (holder, patient)
        total = src_bill.gross_amount
        policy = self._policy(
            admission,
            self._cover_age(Scenario.CLEAN, condition),
            members,
            self._sum_insured(minimum=total / Decimal("0.9")),
            serial,
        )

        bill_number = src_bill.bill_number
        if self.rng.random() < 0.4:  # lightly altered bill number
            head, tail = bill_number.rsplit("/", 1)
            bill_number = f"{head}/{(int(tail) + self.rng.randint(1, 9)) % 100000:05d}"
        src_submitted = source.documents.claim_form.submitted_on
        submitted = min(src_submitted + timedelta(days=self.rng.randint(10, 60)), self.as_of)
        docs = self._documents(
            condition=condition,
            hospital=src_bill.hospital,
            patient=patient,
            policy=policy,
            admission=admission,
            los=los,
            lines=list(src_bill.line_items),
            bill_number=bill_number,
            submitted_on=submitted,
        )
        return ClaimDraft(
            Scenario.FRAUD_DUPLICATE,
            condition,
            source.hospital,
            policy,
            patient.member_id,
            docs,
            (FraudPattern.DUPLICATE_BILL,),
            duplicate_source=source,
        )
