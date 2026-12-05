import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router";
import { ConfidenceBadge, DecisionBadge } from "../../components/Badges";
import { Empty, ErrorBox, Loading, PageHead } from "../../components/Common";
import { useApi } from "../../auth";
import { formatDateTime, formatINR } from "../../lib/format";

export function Queue() {
  const api = useApi();
  const navigate = useNavigate();
  const queue = useQuery({
    queryKey: ["review-queue"],
    queryFn: async () => {
      const { data } = await api.client.GET("/api/review-queue");
      if (!data) throw new Error("Could not load the review queue");
      return data;
    },
    refetchInterval: 15_000,
  });
  const breached = queue.data?.filter((q) => q.sla_breached).length ?? 0;

  return (
    <>
      <PageHead
        title="Review queue"
        sub={queue.data ? `${queue.data.length} claim${queue.data.length === 1 ? "" : "s"} waiting, oldest deadline first${breached ? ` · ${breached} past SLA` : ""}` : "Claims the AI sent to a person"}
      />
      <div className="card">
        {queue.isPending ? <Loading /> : null}
        {queue.error ? <ErrorBox error={queue.error} /> : null}
        {queue.data?.length === 0 ? <Empty>Nothing waiting. Every claim has been decided.</Empty> : null}
        {queue.data && queue.data.length > 0 ? (
          <table>
            <thead>
              <tr>
                <th>Claim</th><th>SLA due</th><th>AI recommends</th><th className="num">Claimed</th>
                <th className="num">AI payable</th><th>Confidence</th><th className="num">Fraud score</th><th>Why it needs a person</th>
              </tr>
            </thead>
            <tbody>
              {queue.data.map((q) => (
                <tr key={q.claim_number} className="clickable" onClick={() => navigate(`/claims/${q.claim_number}`)}>
                  <td><Link to={`/claims/${q.claim_number}`} className="mono">{q.claim_number}</Link></td>
                  <td>
                    {q.sla_breached ? <span title="Past SLA">⚠ </span> : null}
                    <span style={{ fontWeight: q.sla_breached ? 600 : undefined }}>{formatDateTime(q.sla_due_at)}</span>
                  </td>
                  <td><DecisionBadge decision={q.ai_decision} /></td>
                  <td className="num">{formatINR(q.claimed_amount)}</td>
                  <td className="num">{formatINR(q.ai_payable_amount)}</td>
                  <td><ConfidenceBadge value={q.ai_confidence} /></td>
                  <td className="num">{q.risk_score === null ? "—" : q.risk_score.toFixed(2)}</td>
                  <td className="small" style={{ maxWidth: 360 }}>{q.route_reasons.join("; ") || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
      </div>
    </>
  );
}
