import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import type { Schemas } from "../../api/client";
import { BandBadge, ConfidenceBadge, DecisionBadge, RouteChip, StatusBadge } from "../../components/Badges";
import { FactorBars, ScoreMeter } from "../../components/Bars";
import { ErrorBox, Loading, PageHead } from "../../components/Common";
import { DocumentViewer } from "../../components/DocumentViewer";
import { StepTimeline } from "../../components/StepTimeline";
import { errorMessage, useApi } from "../../auth";
import { useClaimEvents } from "../../hooks/useClaimEvents";
import { formatCost, formatDateTime, formatINR, formatPct, reasonLabel, statusLabel } from "../../lib/format";
import { ReviewForm } from "./ReviewForm";

export function Workbench() {
  const { claimNumber = "" } = useParams();
  const api = useApi();
  const claim = useQuery({
    queryKey: ["claim", claimNumber, "detail"],
    queryFn: async () => {
      const { data, error } = await api.client.GET("/api/claims/{claim_number}", {
        params: { path: { claim_number: claimNumber } },
      });
      if (!data) throw new Error(errorMessage(error, "Claim not found"));
      return data;
    },
  });
  const working = claim.data?.status === "submitted" || claim.data?.status === "processing";
  const live = useClaimEvents(claimNumber, working);
  const [saved, setSaved] = useState<Schemas["ClaimDetail"] | null>(null);

  if (claim.isPending) return <Loading />;
  if (claim.error) return <ErrorBox error={claim.error} />;
  const c = claim.data;

  return (
    <>
      <PageHead
        title={`Claim ${c.claim_number}`}
        sub={
          <span className="row">
            <StatusBadge status={c.status} />
            <RouteChip route={c.route} />
            <span>Policy <span className="mono">{c.policy_number}</span> · member <span className="mono">{c.member_id}</span></span>
            <span>Submitted {formatDateTime(c.submitted_at)}</span>
            {c.sla_due_at && c.awaiting_review ? <span>SLA {formatDateTime(c.sla_due_at)}</span> : null}
          </span>
        }
        actions={<Link to={`/audit/${c.claim_number}`}>Audit trail →</Link>}
      />
      <div className="grid-workbench">
        <div className="stack">
          <div className="card">
            <h2>Documents</h2>
            <DocumentViewer claimNumber={c.claim_number} documents={c.documents} fields={c.fields} />
          </div>
          <div className="card">
            <h2>Processing steps</h2>
            <StepTimeline steps={working ? live.steps : c.steps} running={working && !live.done} />
            <p className="muted small" style={{ marginTop: 8 }}>
              {c.llm_calls} LLM call{c.llm_calls === 1 ? "" : "s"} · {formatCost(c.cost_inr)} total
            </p>
          </div>
        </div>
        <div className="stack">
          {saved ? (
            <div className="alert ok" role="status">
              Review saved. The claim is now {statusLabel[saved.status].toLowerCase()}
              {saved.final_payable_amount !== null ? <>, paying {formatINR(saved.final_payable_amount)}</> : null}.
            </div>
          ) : null}
          {c.awaiting_review && !saved ? (
            <div className="card" style={{ borderColor: "var(--accent)" }}>
              <h2>Your review</h2>
              <ReviewForm claim={c} onSaved={setSaved} />
            </div>
          ) : null}
          <DecisionCard claim={c} />
          {c.fraud ? <FraudCard fraud={c.fraud} /> : null}
          {c.reviews.length > 0 ? <ReviewsCard reviews={c.reviews} /> : null}
        </div>
      </div>
    </>
  );
}

function DecisionCard({ claim: c }: { claim: Schemas["ClaimDetail"] }) {
  const d = c.decision;
  const findings = new Map((c.policy?.findings ?? []).map((f) => [f.clause_id, f]));
  return (
    <div className="card">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2 style={{ margin: 0 }}>AI recommendation</h2>
        <DecisionBadge decision={c.ai_decision} />
      </div>
      <div className="tiles" style={{ margin: "12px 0" }}>
        <div><div className="tile-label">Claimed</div><div className="tile-value">{formatINR(c.claimed_amount)}</div></div>
        <div><div className="tile-label">AI payable</div><div className="tile-value">{formatINR(c.ai_payable_amount)}</div></div>
        <div>
          <div className="tile-label">Confidence</div>
          <div style={{ marginTop: 6 }}><ConfidenceBadge value={c.ai_confidence} /></div>
          {d?.confidence ? (
            <div className="tile-note">
              extraction {formatPct(d.confidence.extraction)} × policy {formatPct(d.confidence.policy)}
              {d.confidence.weakest_field ? <> · weakest: {d.confidence.weakest_field}</> : null}
            </div>
          ) : null}
        </div>
      </div>
      {d && d.route_reasons.length > 0 ? (
        <div className="alert warn" style={{ marginBottom: 10 }}>
          <span aria-hidden>!</span>
          <div><strong>Sent to a person because</strong><ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>{d.route_reasons.map((r) => <li key={r}>{r}</li>)}</ul></div>
        </div>
      ) : null}
      {d && d.alerts.length > 0 ? (
        <div className="alert error" style={{ marginBottom: 10 }}>
          <span aria-hidden>✕</span>
          <ul style={{ margin: 0, paddingLeft: 18 }}>{d.alerts.map((a) => <li key={a}>{a}</li>)}</ul>
        </div>
      ) : null}
      <h3>Deductions and reasons</h3>
      {d && d.reasons.length > 0 ? (
        <table>
          <tbody>
            {d.reasons.map((r) => {
              const f = findings.get(r.clause_ref);
              return (
                <tr key={`${r.code}-${r.clause_ref}`}>
                  <td style={{ width: "62%" }}>
                    <strong>{reasonLabel[r.code]}</strong> <span className="chip mono">{r.clause_ref}</span>
                    <div className="small">{r.detail}</div>
                    {f ? (
                      <div className="clause">
                        <strong>{f.clause_title}</strong> {f.source === "llm" ? <span className="chip">LLM finding</span> : null}
                        <div>{f.clause_excerpt}</div>
                      </div>
                    ) : null}
                  </td>
                  <td className="num">{r.amount_deducted ? `−${formatINR(r.amount_deducted)}` : "—"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : (
        <p className="muted">{d ? "No deductions: the claim is payable in full under the cited clauses." : "No decision was produced."}</p>
      )}
      {d && d.cited_clauses.length > 0 ? (
        <p className="small muted" style={{ marginTop: 8 }}>Cited clauses: {d.cited_clauses.map((cl) => <span key={cl} className="chip mono" style={{ marginRight: 4 }}>{cl}</span>)}</p>
      ) : null}
      {d?.escalation_reasons.length ? (
        <p className="small" style={{ marginTop: 8 }}>Escalated: {d.escalation_reasons.join("; ")}</p>
      ) : null}
      {d?.explanation ? (
        <div style={{ marginTop: 12 }}>
          <h3>Explanation <span className="chip">{d.explanation.source === "llm" ? "written by LLM, checked" : "template"}</span></h3>
          <p>{d.explanation.reviewer_summary}</p>
          <p className="muted small"><strong>Claimant sees:</strong> {d.explanation.claimant_message}</p>
        </div>
      ) : null}
    </div>
  );
}

function FraudCard({ fraud }: { fraud: Schemas["FraudAssessment"] }) {
  const color = fraud.band === "high" ? "var(--critical)" : fraud.band === "review" ? "var(--serious)" : "var(--good)";
  return (
    <div className="card">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2 style={{ margin: 0 }}>Fraud screen</h2>
        <BandBadge band={fraud.band} />
      </div>
      <div style={{ margin: "14px 0 4px" }} className="row small">
        <span>Score <strong>{fraud.score.toFixed(2)}</strong></span>
        <span className="muted">review threshold {fraud.threshold.toFixed(2)} · model {fraud.model_version}</span>
      </div>
      <ScoreMeter score={fraud.score} threshold={fraud.threshold} color={color} />
      <p className="muted small" style={{ marginTop: 6 }}>The fraud screen never rejects on its own; it only sends claims to a person.</p>
      {fraud.flags.length > 0 ? (
        <>
          <h3 style={{ marginTop: 12 }}>Rule flags</h3>
          <ul style={{ margin: 0, paddingLeft: 18 }}>
            {fraud.flags.map((f) => (
              <li key={f.pattern}><strong>{f.pattern.replace(/_/g, " ")}</strong> <span className="chip mono">{f.clause_id}</span> {f.detail}</li>
            ))}
          </ul>
        </>
      ) : null}
      <h3 style={{ marginTop: 12 }}>What moved the score</h3>
      <FactorBars factors={fraud.factors} mitigating={fraud.mitigating} />
      {fraud.similar_claims.length > 0 ? (
        <>
          <h3 style={{ marginTop: 12 }}>Similar earlier bills</h3>
          <ul style={{ margin: 0, paddingLeft: 18 }} className="small">
            {fraud.similar_claims.map((s) => (
              <li key={s.claim_id}><span className="mono">{s.claim_id}</span> · {formatPct(s.similarity)} similar · {s.summary}</li>
            ))}
          </ul>
        </>
      ) : null}
    </div>
  );
}

function ReviewsCard({ reviews }: { reviews: Schemas["ReviewOut"][] }) {
  return (
    <div className="card">
      <h2>Review history</h2>
      <ul className="timeline">
        {reviews.map((r) => (
          <li key={r.created_at}>
            <span className="dot" style={{ background: r.is_override ? "var(--warning)" : "var(--good)" }} aria-hidden>{r.is_override ? "!" : "✓"}</span>
            <div>
              <strong>{r.action.replace("_", " ")}</strong>{r.is_override ? " (override)" : ""}
              {r.payable_amount ? <> · pays {formatINR(r.payable_amount)}</> : null}
              {r.override_reason_code ? <> · {reasonLabel[r.override_reason_code as Schemas["ReasonCode"]] ?? r.override_reason_code}</> : null}
              {r.note ? <div className="small muted">{r.note}</div> : null}
            </div>
            <span className="muted small">{formatDateTime(r.created_at)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
