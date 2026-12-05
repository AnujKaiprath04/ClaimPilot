import { useQuery } from "@tanstack/react-query";
import { Fragment, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { Badge } from "../../components/Badges";
import { Empty, ErrorBox, Loading, PageHead } from "../../components/Common";
import { errorMessage, useApi } from "../../auth";
import { formatDateTime } from "../../lib/format";

export function AuditExplorer() {
  const { claimNumber } = useParams();
  const navigate = useNavigate();
  const api = useApi();
  const [input, setInput] = useState(claimNumber ?? "");
  const [expanded, setExpanded] = useState<number | null>(null);

  const trail = useQuery({
    queryKey: ["audit", claimNumber],
    enabled: !!claimNumber,
    queryFn: async () => {
      const { data, error } = await api.client.GET("/api/claims/{claim_number}/audit", {
        params: { path: { claim_number: claimNumber! } },
      });
      if (!data) throw new Error(errorMessage(error, "No audit trail"));
      return data;
    },
  });

  const go = (e: FormEvent) => {
    e.preventDefault();
    if (input.trim()) navigate(`/audit/${encodeURIComponent(input.trim())}`);
  };

  return (
    <>
      <PageHead title="Audit explorer" sub="Every event on a claim, in order. Each row's hash covers the one before it, so an edited row breaks the chain." />
      <form className="row" onSubmit={go} style={{ marginBottom: 16, maxWidth: 520 }}>
        <input aria-label="Claim number" placeholder="CP-20261205-ABC123" value={input} onChange={(e) => setInput(e.target.value)} style={{ flex: 1 }} />
        <button className="primary" type="submit">Show trail</button>
      </form>
      {!claimNumber ? <Empty>Enter a claim number, or open one from <Link to="/claims">All claims</Link>.</Empty> : null}
      {trail.isFetching && !trail.data ? <Loading /> : null}
      {trail.error ? <ErrorBox error={trail.error} /> : null}
      {trail.data ? (
        <div className="card">
          <div className="row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
            <h2 style={{ margin: 0 }}>
              <Link to={`/claims/${trail.data.claim_number}`} className="mono">{trail.data.claim_number}</Link> · {trail.data.entries.length} events
            </h2>
            {trail.data.chain_intact ? (
              <Badge tone="good" label="Hash chain intact" title="The whole audit log was re-hashed and verified." />
            ) : (
              <Badge tone="critical" label="Hash chain broken" title="A row was changed or removed after it was written." />
            )}
          </div>
          <table>
            <thead><tr><th>#</th><th>When</th><th>Event</th><th>Actor</th><th>Row hash</th></tr></thead>
            <tbody>
              {trail.data.entries.map((e) => (
                <Fragment key={e.id}>
                  <tr className="clickable" onClick={() => setExpanded(expanded === e.id ? null : e.id)}>
                    <td className="muted">{e.id}</td>
                    <td>{formatDateTime(e.occurred_at)}</td>
                    <td><code>{e.event_type}</code></td>
                    <td>{e.actor_type}<span className="muted small"> · {e.actor_id.slice(0, 8)}</span></td>
                    <td className="mono muted" title={e.row_hash}>{e.row_hash.slice(0, 12)}…</td>
                  </tr>
                  {expanded === e.id ? (
                    <tr>
                      <td colSpan={5}><pre className="md">{JSON.stringify(e.payload, null, 2)}</pre></td>
                    </tr>
                  ) : null}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </>
  );
}
