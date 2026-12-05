import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import type { Schemas } from "../../api/client";
import { Badge } from "../../components/Badges";
import { BarList } from "../../components/Bars";
import { Empty, ErrorBox, Loading, PageHead, StatTile } from "../../components/Common";
import { useApi } from "../../auth";
import { formatCost, formatDateTime, formatMs, formatPct } from "../../lib/format";
import { GatePanel } from "./GatePanel";

type Fmt = "pct" | "cost" | "ms" | "count" | "num";
interface Headline { key: string; label: string; fmt: Fmt; path?: string[] }

/** The few numbers that matter for each kind of report; the full report is below them. */
const HEADLINES: Record<Schemas["EvalReport"]["kind"], Headline[]> = {
  pipeline: [
    { key: "straight_through_rate", label: "Straight-through", fmt: "pct" },
    { key: "auto_decision_accuracy", label: "Automatic decisions correct", fmt: "pct" },
    { key: "fraud_sent_to_human", label: "Fraud sent to a person", fmt: "pct" },
    { key: "fraud_paid_automatically", label: "Fraud paid automatically", fmt: "count" },
    { key: "cost_inr_mean", label: "Cost per claim", fmt: "cost" },
    { key: "latency_ms_p95", label: "Latency p95", fmt: "ms" },
  ],
  policy: [
    { key: "decision_accuracy", label: "Decision accuracy", fmt: "pct" },
    { key: "payable_exact", label: "Payable amount exact", fmt: "pct" },
    { key: "citation_accuracy", label: "Citation accuracy", fmt: "pct" },
    { key: "retrieval_context_recall", label: "Retrieval recall", fmt: "pct" },
    { key: "cost_inr_per_claim", label: "Cost per claim", fmt: "cost" },
  ],
  extraction: [
    { key: "field_accuracy", label: "Field accuracy", fmt: "pct", path: ["field_accuracy", "rate"] },
    { key: "classification", label: "Document type correct", fmt: "pct", path: ["classification", "rate"] },
    { key: "bbox_mean_iou", label: "Box overlap (mean IoU)", fmt: "num" },
    { key: "cost_inr_per_claim_mean", label: "Cost per claim", fmt: "cost" },
    { key: "latency_ms_p95", label: "Latency p95", fmt: "ms" },
  ],
  fraud: [
    { key: "pr_auc", label: "PR-AUC", fmt: "num" },
    { key: "recall_at_review", label: "Recall (review band)", fmt: "pct" },
    { key: "precision_at_review", label: "Precision (review band)", fmt: "pct" },
    { key: "false_alarm_rate", label: "False alarm rate", fmt: "pct" },
  ],
  other: [],
};

function pick(metrics: Record<string, unknown>, h: Headline): unknown {
  let v: unknown = metrics;
  for (const k of h.path ?? [h.key]) v = v && typeof v === "object" ? (v as Record<string, unknown>)[k] : undefined;
  return v;
}

function show(v: unknown, fmt: Fmt): string {
  if (v === undefined || v === null) return "—";
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v);
  switch (fmt) {
    case "pct": return formatPct(n, 1);
    case "cost": return formatCost(n);
    case "ms": return formatMs(n);
    case "count": return String(n);
    default: return n.toFixed(3);
  }
}

export function EvalCenter() {
  const api = useApi();
  const [open, setOpen] = useState<string | null>(null);
  const reports = useQuery({
    queryKey: ["evals"],
    queryFn: async () => {
      const { data } = await api.client.GET("/api/evals");
      if (!data) throw new Error("Could not load eval reports");
      return data;
    },
  });

  const gates = useQuery({
    queryKey: ["eval-gates"],
    queryFn: async () => {
      const { data } = await api.client.GET("/api/evals/gates");
      if (!data) throw new Error("Could not load the eval gate");
      return data;
    },
  });

  return (
    <>
      <PageHead title="Eval center" sub="The latest offline evaluation of each part of the pipeline (eval/reports)." />
      {gates.data && gates.data.length > 0 ? (
        <div style={{ marginBottom: 16 }}><GatePanel gates={gates.data} /></div>
      ) : null}
      {gates.data?.length === 0 ? <Empty>The eval gate has not run yet. Run <code>make eval-gate</code>.</Empty> : null}
      {reports.isPending ? <Loading /> : null}
      {reports.error ? <ErrorBox error={reports.error} /> : null}
      {reports.data?.length === 0 ? <Empty>No reports yet. Run <code>make eval-pipeline-offline</code>.</Empty> : null}
      <div className="stack">
        {reports.data?.map((r) => {
          const heads = HEADLINES[r.kind];
          const reasons = r.kind === "pipeline" ? (r.metrics["top_route_reasons"] as Record<string, number> | undefined) : undefined;
          return (
            <div className="card" key={r.name}>
              <div className="row" style={{ justifyContent: "space-between", marginBottom: 12 }}>
                <div>
                  <h2 style={{ margin: 0 }}>{r.name}</h2>
                  <span className="muted small">{r.kind} · updated {formatDateTime(r.updated_at)}</span>
                </div>
                <ModeBadge mode={r.mode} />
              </div>
              {heads.length > 0 ? (
                <div className="tiles">
                  {heads.map((h) => <StatTile key={h.label} label={h.label} value={show(pick(r.metrics, h), h.fmt)} />)}
                </div>
              ) : null}
              {reasons ? (
                <div style={{ marginTop: 14 }}>
                  <h3>Why claims went to a person</h3>
                  <BarList rows={Object.entries(reasons).map(([label, value]) => ({ label, value }))} />
                </div>
              ) : null}
              {r.markdown ? (
                <div style={{ marginTop: 12 }}>
                  <button onClick={() => setOpen(open === r.name ? null : r.name)} aria-expanded={open === r.name}>
                    {open === r.name ? "Hide full report" : "Show full report"}
                  </button>
                  {open === r.name ? <pre className="md" style={{ marginTop: 10 }}>{r.markdown}</pre> : null}
                </div>
              ) : null}
            </div>
          );
        })}
      </div>
    </>
  );
}

function ModeBadge({ mode }: { mode: string }) {
  if (mode === "oracle")
    return <Badge tone="neutral" label="Oracle mode (no LLM)" title="LLM answers come from the answer key; this measures everything around the model. Run the live eval for model quality." />;
  if (mode === "test-set") return <Badge tone="neutral" label="Held-out test set" />;
  return <Badge tone="info" label={`${mode} run`} />;
}
