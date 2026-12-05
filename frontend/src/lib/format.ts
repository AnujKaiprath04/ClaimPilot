import type { Schemas } from "../api/client";

const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
const inrPaise = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** ₹1,23,456 (Indian digit grouping). Money arrives from the API as a decimal string. */
export function formatINR(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) ? inr.format(n) : "—";
}

/** Small amounts such as LLM cost per claim, with paise. */
export function formatCost(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) ? inrPaise.format(n) : "—";
}

export function formatPct(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

const dateTime = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short" });

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : dateTime.format(d);
}

export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

export const statusLabel: Record<Schemas["ClaimStatus"], string> = {
  submitted: "Submitted",
  processing: "Processing",
  in_review: "In review",
  info_requested: "Information requested",
  approved: "Approved",
  partially_approved: "Partially approved",
  rejected: "Rejected",
};

export const decisionLabel: Record<Schemas["Decision"], string> = {
  approve: "Approve",
  partial: "Partial",
  reject: "Reject",
};

export const routeLabel: Record<Schemas["Route"], string> = {
  auto_approve: "Auto-approve",
  auto_reject: "Auto-reject",
  human_review: "Human review",
};

export const reasonLabel: Record<Schemas["ReasonCode"], string> = {
  copay: "Co-payment",
  room_rent_limit: "Room rent limit",
  icu_limit: "ICU limit",
  non_payable_items: "Non-payable items",
  cataract_limit: "Cataract limit",
  sum_insured_limit: "Sum insured limit",
  initial_waiting_period: "Initial waiting period",
  specific_disease_waiting: "Specific disease waiting period",
  pre_existing_disease_waiting: "Pre-existing disease waiting period",
  policy_not_in_force: "Policy not in force",
  fraud_suspected: "Fraud suspected",
};

export const nodeLabel: Record<string, string> = {
  extract: "Read documents",
  policy: "Check policy",
  fraud: "Fraud screen",
  decide: "Decide",
  explain: "Write explanation",
  human_review: "Human review",
  finalize: "Finalize",
};

export const documentTypeLabel: Record<Schemas["DocumentType"], string> = {
  claim_form: "Claim form",
  hospital_bill: "Hospital bill",
  discharge_summary: "Discharge summary",
};

/** `bill.line_items[2].amount` → `Bill › line items 3 › amount` */
export function fieldLabel(path: string): string {
  return path
    .replace(/\[(\d+)\]/g, (_, i: string) => ` ${Number(i) + 1}`)
    .split(".")
    .map((part) => part.replace(/_/g, " "))
    .map((part, i) => (i === 0 ? part.charAt(0).toUpperCase() + part.slice(1) : part))
    .join(" › ");
}
