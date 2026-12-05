import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router";
import { StatusBadge } from "../../components/Badges";
import { ErrorBox, Loading, PageHead } from "../../components/Common";
import { errorMessage, useApi } from "../../auth";
import { useClaimEvents } from "../../hooks/useClaimEvents";
import { formatDateTime, formatINR, nodeLabel } from "../../lib/format";

const STAGES = ["extract", "policy", "fraud", "decide", "explain"];
/** What each stage waits for: the policy and fraud checks run side by side. */
const NEEDS: Record<string, string[]> = { extract: [], policy: ["extract"], fraud: ["extract"], decide: ["policy", "fraud"], explain: ["decide"] };

export function ClaimStatusPage() {
  const { claimNumber = "" } = useParams();
  const api = useApi();
  const claim = useQuery({
    queryKey: ["claim", claimNumber, "mine"],
    queryFn: async () => {
      const { data, error } = await api.client.GET("/api/my/claims/{claim_number}", {
        params: { path: { claim_number: claimNumber } },
      });
      if (!data) throw new Error(errorMessage(error, "Claim not found"));
      return data;
    },
  });
  const working = claim.data?.status === "submitted" || claim.data?.status === "processing";
  const live = useClaimEvents(claimNumber, working);
  const seen = new Set(live.steps.map((s) => s.node));

  return (
    <>
      <PageHead title={`Claim ${claimNumber}`} sub={<Link to="/my/claims">← All my claims</Link>} />
      {claim.isPending ? <Loading /> : null}
      {claim.error ? <ErrorBox error={claim.error} /> : null}
      {claim.data ? (
        <div className="stack" style={{ maxWidth: 760 }}>
          <div className="card">
            <div className="row" style={{ justifyContent: "space-between" }}>
              <StatusBadge status={live.status ?? claim.data.status} />
              <span className="muted small">Submitted {formatDateTime(claim.data.submitted_at)}</span>
            </div>
            <div className="tiles" style={{ marginTop: 14 }}>
              <div><div className="tile-label">Claimed</div><div className="tile-value">{working && Number(claim.data.claimed_amount) === 0 ? "—" : formatINR(claim.data.claimed_amount)}</div></div>
              <div><div className="tile-label">Payable</div><div className="tile-value">{formatINR(claim.data.payable_amount)}</div></div>
            </div>
            <p style={{ marginTop: 14 }}>{claim.data.message}</p>
          </div>
          {working ? (
            <div className="card" aria-live="polite">
              <h2>We are checking your claim</h2>
              <ol className="timeline">
                {STAGES.map((node) => {
                  const step = live.steps.find((s) => s.node === node);
                  const current = !step && !live.done && (NEEDS[node] ?? []).every((n) => seen.has(n));
                  return (
                    <li key={node}>
                      {step ? (
                        <span className="dot" style={{ background: step.status === "failed" ? "var(--critical)" : "var(--good)" }} aria-hidden>
                          {step.status === "failed" ? "✕" : "✓"}
                        </span>
                      ) : current ? <span className="spinner" aria-hidden /> : <span className="dot" style={{ background: "var(--grid)" }} aria-hidden />}
                      <span style={{ color: step || current ? undefined : "var(--ink-2)" }}>{nodeLabel[node]}</span>
                      <span className="muted small">{step ? "done" : current ? "in progress" : "next"}</span>
                    </li>
                  );
                })}
              </ol>
              {live.error ? <div className="alert error" style={{ marginTop: 10 }}>Something went wrong while checking this claim. Our team will look at it.</div> : null}
            </div>
          ) : null}
          <div className="card">
            <h2>Documents</h2>
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {claim.data.documents.map((d) => (
                <li key={d.id}>{d.file_name} <span className="muted small">· {d.page_count} page{d.page_count === 1 ? "" : "s"}</span></li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}
    </>
  );
}
