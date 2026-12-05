import { describe, expect, it } from "vitest";
import { validateReview, type ReviewDraft } from "./ReviewForm";

const base: ReviewDraft = { action: "override", decision: "partial", amount: "1000", reasonCode: "copay", note: "Bill shows co-pay" };
const ctx = { claimed: 5000, hasRecommendation: true };

describe("validateReview", () => {
  it("builds an override request", () => {
    expect(validateReview(base, ctx).request).toEqual({
      action: "override", decision: "partial", payable_amount: "1000", reason_code: "copay", note: "Bill shows co-pay",
    });
  });
  it("needs a note, a reason and a decision for an override", () => {
    const { errors, request } = validateReview({ ...base, note: " ", reasonCode: "", decision: "" }, ctx);
    expect(request).toBeUndefined();
    expect(Object.keys(errors).sort()).toEqual(["decision", "note", "reasonCode"]);
  });
  it("refuses a paying rejection and paying more than claimed", () => {
    expect(validateReview({ ...base, decision: "reject" }, ctx).errors.amount).toMatch(/pays nothing/);
    expect(validateReview({ ...base, amount: "6000" }, ctx).errors.amount).toMatch(/more than/);
    expect(validateReview({ ...base, amount: "-1" }, ctx).errors.amount).toBeDefined();
  });
  it("cannot accept when the AI made no recommendation", () => {
    expect(validateReview({ ...base, action: "accept" }, { ...ctx, hasRecommendation: false }).request).toBeUndefined();
    expect(validateReview({ ...base, action: "accept" }, ctx).request).toEqual({ action: "accept", note: "Bill shows co-pay" });
  });
  it("needs to say what information is missing", () => {
    expect(validateReview({ ...base, action: "request_info", note: "" }, ctx).errors.note).toBeDefined();
  });
});
