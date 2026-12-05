import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import type { ReviewRequest, Schemas } from "../../api/client";
import { errorMessage, useApi } from "../../auth";
import { decisionLabel, formatINR, reasonLabel } from "../../lib/format";

type Action = Schemas["ReviewAction"];

export interface ReviewDraft {
  action: Action;
  decision: Schemas["Decision"] | "";
  amount: string;
  reasonCode: Schemas["ReasonCode"] | "";
  note: string;
}

/**
 * Mirrors the server's rules so the reviewer sees problems before sending.
 * This matters more than usual: the workflow keeps the first answer it gets,
 * so a bad answer must never reach it (the API rejects it with 422 too).
 */
export function validateReview(
  d: ReviewDraft,
  ctx: { claimed: number; hasRecommendation: boolean },
): { errors: Partial<Record<keyof ReviewDraft, string>>; request?: ReviewRequest } {
  const errors: Partial<Record<keyof ReviewDraft, string>> = {};
  const note = d.note.trim();
  if (d.action === "accept") {
    if (!ctx.hasRecommendation) errors.action = "The AI made no recommendation here, so override or request information.";
    return Object.keys(errors).length ? { errors } : { errors, request: { action: "accept", note } };
  }
  if (d.action === "request_info") {
    if (!note) errors.note = "Say which information or document is needed.";
    return Object.keys(errors).length ? { errors } : { errors, request: { action: "request_info", note } };
  }
  if (!d.decision) errors.decision = "Choose a decision.";
  if (!d.reasonCode) errors.reasonCode = "Choose the reason for the override.";
  if (!note) errors.note = "Explain the override; it goes into the audit log.";
  const amount = d.amount.trim() === "" ? NaN : Number(d.amount);
  if (!Number.isFinite(amount) || amount < 0) errors.amount = "Enter the payable amount in rupees.";
  else if (d.decision === "reject" && amount !== 0) errors.amount = "A rejection pays nothing; set the amount to 0.";
  else if (ctx.claimed > 0 && amount > ctx.claimed) errors.amount = `Cannot pay more than the ${formatINR(ctx.claimed)} claimed.`;
  if (Object.keys(errors).length) return { errors };
  return {
    errors,
    request: {
      action: "override",
      decision: d.decision as Schemas["Decision"],
      payable_amount: d.amount.trim(),
      reason_code: d.reasonCode as Schemas["ReasonCode"],
      note,
    },
  };
}

const actionLabel: Record<Action, string> = {
  accept: "Accept AI decision",
  override: "Override",
  request_info: "Request information",
};

export function ReviewForm({
  claim,
  onSaved,
}: {
  claim: Schemas["ClaimDetail"];
  onSaved: (result: Schemas["ClaimDetail"]) => void;
}) {
  const api = useApi();
  const queryClient = useQueryClient();
  const hasRecommendation = claim.ai_decision !== null;
  const [draft, setDraft] = useState<ReviewDraft>({
    action: hasRecommendation ? "accept" : "override",
    decision: claim.ai_decision ?? "",
    amount: claim.ai_payable_amount ?? "",
    reasonCode: "",
    note: "",
  });
  const [errors, setErrors] = useState<Partial<Record<keyof ReviewDraft, string>>>({});
  // Editing a field clears its message; the rest wait for the next submit.
  const update = (patch: Partial<ReviewDraft>) => {
    setDraft((d) => ({ ...d, ...patch }));
    setErrors((e) => Object.fromEntries(Object.entries(e).filter(([k]) => !(k in patch))));
  };

  const mutation = useMutation({
    mutationFn: async (body: ReviewRequest) => {
      const { data, error } = await api.client.POST("/api/claims/{claim_number}/review", {
        params: { path: { claim_number: claim.claim_number } },
        body,
      });
      if (!data) throw new Error(errorMessage(error, "The review was not saved."));
      return data;
    },
    onSuccess: (result) => {
      onSaved(result);
      void queryClient.invalidateQueries({ queryKey: ["claim", claim.claim_number] });
      void queryClient.invalidateQueries({ queryKey: ["review-queue"] });
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const { errors: found, request } = validateReview(draft, { claimed: Number(claim.claimed_amount), hasRecommendation });
    setErrors(found);
    if (request) mutation.mutate(request);
  };

  return (
    <form onSubmit={submit} noValidate>
      <div className="segmented" role="radiogroup" aria-label="Review action" style={{ marginBottom: 12 }}>
        {(Object.keys(actionLabel) as Action[]).map((a) => (
          <button key={a} type="button" role="radio" aria-checked={draft.action === a}
                  className={draft.action === a ? "on" : ""} onClick={() => { setDraft({ ...draft, action: a }); setErrors({}); }}>
            {actionLabel[a]}
          </button>
        ))}
      </div>
      {errors.action ? <div className="field-error" style={{ marginBottom: 8 }}>{errors.action}</div> : null}
      {draft.action === "accept" && hasRecommendation ? (
        <p className="muted">
          Pays {formatINR(claim.ai_payable_amount)} as the AI recommends ({decisionLabel[claim.ai_decision!]}).
        </p>
      ) : null}
      {draft.action === "override" ? (
        <div className="grid-2">
          <div className="field">
            <label htmlFor="decision">Decision</label>
            <select id="decision" value={draft.decision} onChange={(e) => {
              const decision = e.target.value as ReviewDraft["decision"];
              update(decision === "reject" ? { decision, amount: "0" } : { decision });
            }}>
              <option value="">Choose…</option>
              {Object.entries(decisionLabel).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            {errors.decision ? <div className="field-error">{errors.decision}</div> : null}
          </div>
          <div className="field">
            <label htmlFor="amount">Payable amount (₹)</label>
            <input id="amount" inputMode="decimal" value={draft.amount} onChange={(e) => update({ amount: e.target.value })} />
            {errors.amount ? <div className="field-error">{errors.amount}</div> : null}
          </div>
          <div className="field" style={{ gridColumn: "1 / -1" }}>
            <label htmlFor="reason">Reason</label>
            <select id="reason" value={draft.reasonCode} onChange={(e) => update({ reasonCode: e.target.value as ReviewDraft["reasonCode"] })}>
              <option value="">Choose…</option>
              {Object.entries(reasonLabel).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            {errors.reasonCode ? <div className="field-error">{errors.reasonCode}</div> : null}
          </div>
        </div>
      ) : null}
      <div className="field">
        <label htmlFor="note">{draft.action === "request_info" ? "What is needed" : "Note"}{draft.action === "accept" ? " (optional)" : ""}</label>
        <textarea id="note" rows={3} value={draft.note} onChange={(e) => update({ note: e.target.value })} />
        {errors.note ? <div className="field-error">{errors.note}</div> : null}
      </div>
      {mutation.error ? <div className="alert error" role="alert" style={{ marginBottom: 10 }}>{mutation.error.message}</div> : null}
      <button className="primary" type="submit" disabled={mutation.isPending}>
        {mutation.isPending ? "Saving…" : actionLabel[draft.action]}
      </button>
    </form>
  );
}
