{{common}}

This page is the hospital's final in-patient bill.

Field notes:
- hospital_code: the short code in the hospital logo (e.g. "MCH"), or null.
- hospital_city and hospital_state: from the address line ("Chennai, Tamil Nadu").
- hospital_registration_number: after "Regn. No.".
- hospital_phone: after "Tel:" (usually a token).
- line_items: one entry per billed row, in printed order. Do not include
  category heading rows (e.g. "ROOM RENT", "PHARMACY") as items, and do not
  include the Gross / Discount / Net rows.
  - description: the item text exactly as printed.
  - category: pick the closest of room_rent, icu, nursing, consultation,
    investigations, pharmacy, consumables, procedure, ot_charges, implants,
    misc. If the bill prints category headings, use the heading the row sits
    under.
  - quantity: the units or quantity column. unit_price: the rate column.
    amount: the row total. Columns can appear in different orders; use the
    column headers.
- gross_amount, discount (0.00 if not printed) and net_amount: from the totals block.
