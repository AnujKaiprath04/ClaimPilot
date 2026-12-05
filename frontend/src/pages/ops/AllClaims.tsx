import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import type { Schemas } from "../../api/client";
import { DecisionBadge, RouteChip, StatusBadge } from "../../components/Badges";
import { Empty, ErrorBox, Loading, PageHead } from "../../components/Common";
import { useApi } from "../../auth";
import { formatCost, formatDateTime, formatINR, routeLabel, statusLabel } from "../../lib/format";

const PAGE = 50;

export function AllClaims() {
  const api = useApi();
  const navigate = useNavigate();
  const [status, setStatus] = useState<Schemas["ClaimStatus"] | "">("");
  const [route, setRoute] = useState<Schemas["Route"] | "">("");
  const [offset, setOffset] = useState(0);
  const claims = useQuery({
    queryKey: ["claims", status, route, offset],
    queryFn: async () => {
      const { data } = await api.client.GET("/api/claims", {
        params: { query: { status: status || null, route: route || null, limit: PAGE, offset } },
      });
      if (!data) throw new Error("Could not load claims");
      return data;
    },
  });

  return (
    <>
      <PageHead title="All claims" sub="Newest first. Filter by where a claim stands or how it was routed." />
      <div className="row" style={{ marginBottom: 12 }}>
        <select aria-label="Status" value={status} style={{ width: 200 }}
                onChange={(e) => { setStatus(e.target.value as Schemas["ClaimStatus"] | ""); setOffset(0); }}>
          <option value="">Any status</option>
          {Object.entries(statusLabel).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select aria-label="Route" value={route} style={{ width: 180 }}
                onChange={(e) => { setRoute(e.target.value as Schemas["Route"] | ""); setOffset(0); }}>
          <option value="">Any route</option>
          {Object.entries(routeLabel).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </div>
      <div className="card">
        {claims.isPending ? <Loading /> : null}
        {claims.error ? <ErrorBox error={claims.error} /> : null}
        {claims.data?.length === 0 ? <Empty>No claims match.</Empty> : null}
        {claims.data && claims.data.length > 0 ? (
          <table>
            <thead>
              <tr>
                <th>Claim</th><th>Submitted</th><th>Status</th><th>Route</th><th>Final decision</th>
                <th className="num">Claimed</th><th className="num">Payable</th><th className="num">LLM cost</th>
              </tr>
            </thead>
            <tbody>
              {claims.data.map((c) => (
                <tr key={c.claim_number} className="clickable" onClick={() => navigate(`/claims/${c.claim_number}`)}>
                  <td><Link to={`/claims/${c.claim_number}`} className="mono">{c.claim_number}</Link></td>
                  <td>{formatDateTime(c.submitted_at)}</td>
                  <td><StatusBadge status={c.status} /></td>
                  <td><RouteChip route={c.route} /></td>
                  <td>{c.final_decision ? <DecisionBadge decision={c.final_decision} /> : <span className="muted">—</span>}</td>
                  <td className="num">{formatINR(c.claimed_amount)}</td>
                  <td className="num">{formatINR(c.final_payable_amount ?? c.ai_payable_amount)}</td>
                  <td className="num">{formatCost(c.cost_inr)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
        <div className="row" style={{ marginTop: 12, justifyContent: "flex-end" }}>
          <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>‹ Newer</button>
          <button disabled={(claims.data?.length ?? 0) < PAGE} onClick={() => setOffset(offset + PAGE)}>Older ›</button>
        </div>
      </div>
    </>
  );
}
