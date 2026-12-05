import type { Schemas } from "../api/client";
import { formatCost, formatMs, nodeLabel } from "../lib/format";

const stepColor: Record<Schemas["StepStatus"], [string, string]> = {
  succeeded: ["var(--good)", "✓"],
  escalated: ["var(--warning)", "!"],
  failed: ["var(--critical)", "✕"],
};

export function StepTimeline({ steps, running = false }: { steps: Schemas["StepOut"][]; running?: boolean }) {
  const ordered = [...steps].sort((a, b) => a.sequence - b.sequence);
  return (
    <ul className="timeline" aria-label="Processing steps">
      {ordered.map((s) => {
        const [color, icon] = stepColor[s.status];
        return (
          <li key={s.id}>
            <span className="dot" style={{ background: color }} aria-hidden>{icon}</span>
            <div>
              <div>
                <strong>{nodeLabel[s.node] ?? s.node}</strong>{" "}
                <span className="muted small">{s.status}</span>
              </div>
              {s.error ? <div className="small" style={{ color: "var(--critical)" }}>{s.error}</div> : null}
              {s.model ? (
                <div className="muted small wrap-anywhere">
                  {s.model}
                  {s.prompt_version ? ` · ${s.prompt_version}` : ""} · {s.input_tokens + s.output_tokens} tokens
                </div>
              ) : null}
            </div>
            <div className="muted small" style={{ textAlign: "right" }}>
              {formatMs(s.latency_ms)}
              {Number(s.cost_inr) > 0 ? <div>{formatCost(s.cost_inr)}</div> : null}
            </div>
          </li>
        );
      })}
      {running ? (
        <li>
          <span className="spinner" aria-hidden />
          <span className="muted">Working…</span>
          <span />
        </li>
      ) : null}
    </ul>
  );
}
