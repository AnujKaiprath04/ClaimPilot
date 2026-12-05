{{common}}

This page is the hospital's discharge summary.

Field notes:
- patient_age: whole years, as a number.
- patient_gender: from "Sex"; male, female or other.
- primary_diagnosis: the final diagnosis text. icd10_code: the ICD-10 code
  printed with it (e.g. "N20.1"), without the "ICD-10:" prefix.
- procedures: each procedure performed, as printed. An empty list if the page
  says none were done (e.g. "Nil (medical management)").
- treating_doctor: the signing doctor including the "Dr." prefix, e.g.
  "Dr. [PERSON_2]".
- clinical_summary: the clinical summary paragraph, joined into one line.
- condition_at_discharge: as printed.
