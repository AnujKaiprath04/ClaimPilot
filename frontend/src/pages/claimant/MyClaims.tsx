import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router";
import { StatusBadge } from "../../components/Badges";
import { Empty, ErrorBox, Loading, PageHead } from "../../components/Common";
import { useApi } from "../../auth";
import { formatDateTime, formatINR } from "../../lib/format";

export function MyClaims() {
  const api = useApi();
  const navigate = useNavigate();
  const claims = useQuery({
    queryKey: ["my-claims"],
    queryFn: async () => {
      const { data, error } = await api.client.GET("/api/my/claims");
      if (!data) throw new Error(error ? JSON.stringify(error) : "Could not load claims");
      return data;
    },
  });

  return (
    <>
      <PageHead
        title="My claims"
        sub="Every claim you have filed and where it stands."
        actions={<Link className="button primary" to="/my/claims/new">New claim</Link>}
      />
      <div className="card">
        {claims.isPending ? <Loading /> : null}
        {claims.error ? <ErrorBox error={claims.error} /> : null}
        {claims.data && claims.data.length === 0 ? (
          <Empty>No claims yet. <Link to="/my/claims/new">File your first claim</Link>.</Empty>
        ) : null}
        {claims.data && claims.data.length > 0 ? (
          <table>
            <thead>
              <tr>
                <th>Claim</th><th>Submitted</th><th>Status</th>
                <th className="num">Claimed</th><th className="num">Payable</th>
              </tr>
            </thead>
            <tbody>
              {claims.data.map((c) => (
                <tr key={c.claim_number} className="clickable" onClick={() => navigate(`/my/claims/${c.claim_number}`)}>
                  <td><Link to={`/my/claims/${c.claim_number}`} className="mono">{c.claim_number}</Link></td>
                  <td>{formatDateTime(c.submitted_at)}</td>
                  <td><StatusBadge status={c.status} /></td>
                  <td className="num">{Number(c.claimed_amount) === 0 ? "—" : formatINR(c.claimed_amount)}</td>
                  <td className="num">{formatINR(c.payable_amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
      </div>
    </>
  );
}
