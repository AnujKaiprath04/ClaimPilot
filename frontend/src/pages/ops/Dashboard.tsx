import { useQuery } from "@tanstack/react-query";
import { BarList } from "../../components/Bars";
import { ErrorBox, Loading, PageHead, StatTile } from "../../components/Common";
import { useApi } from "../../auth";
import { formatCost, formatMs, formatPct, routeLabel, statusLabel } from "../../lib/format";

export function Dashboard() {
  const api = useApi();
  const summary = useQuery({
    queryKey: ["ops-summary"],
    queryFn: async () => {
      const { data } = await api.client.GET("/api/ops/summary");
      if (!data) throw new Error("Could not load the summary");
      return data;
    },
    refetchInterval: 30_000,
  });

  if (summary.isPending) return <Loading />;
  if (summary.error) return <ErrorBox error={summary.error} />;
  const s = summary.data;
  const label = (map: Record<string, string>) => (k: string) => map[k] ?? k;

  return (
    <>
      <PageHead title="Operations" sub={`${s.claims} claims processed so far. Refreshes every 30 seconds.`} />
      <div className="stack">
        <div className="tiles">
          <StatTile label="Straight-through rate" value={formatPct(s.straight_through_rate)} note="decided with no person involved" />
          <StatTile label="Waiting for review" value={s.awaiting_review} note={s.sla_breached ? `⚠ ${s.sla_breached} past SLA` : "none past SLA"} />
          <StatTile label="Reviewer override rate" value={formatPct(s.override_rate)} note="reviews that changed the AI's answer" />
          <StatTile label="LLM cost per claim" value={formatCost(s.avg_cost_inr)} note={s.avg_llm_calls === null ? undefined : `${s.avg_llm_calls.toFixed(1)} calls on average`} />
          <StatTile label="Processing time" value={formatMs(s.avg_processing_ms)} note="average, upload to decision" />
        </div>
        <div className="grid-2">
          <div className="card">
            <h2>Claims by status</h2>
            <BarList rows={Object.entries(s.by_status).map(([k, v]) => ({ label: label(statusLabel)(k), value: v }))} />
          </div>
          <div className="card">
            <h2>Claims by route</h2>
            <BarList rows={Object.entries(s.by_route).map(([k, v]) => ({ label: label(routeLabel)(k), value: v }))} />
          </div>
        </div>
      </div>
    </>
  );
}
