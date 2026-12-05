import type { Schemas } from "../../api/client";
import { Badge } from "../../components/Badges";
import { formatDateTime } from "../../lib/format";

type Gate = Schemas["GateReport"];
type Check = Schemas["GateCheck"];

const checkBadge: Record<Check["status"], { tone: "good" | "critical" | "serious" | "neutral"; label: string }> = {
  pass: { tone: "good", label: "Pass" },
  fail: { tone: "critical", label: "Fail" },
  regressed: { tone: "serious", label: "Regressed" },
  missing: { tone: "neutral", label: "Missing" },
};

function num(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return Number.isInteger(v) ? String(v) : v.toFixed(4).replace(/0+$/, "");
}

/** The last gate run per profile: every check with its value, limit and baseline. */
export function GatePanel({ gates }: { gates: Gate[] }) {
  return (
    <div className="stack">
      {gates.map((g) => {
        const checks = g.suites.flatMap((s) => s.checks);
        const failing = checks.filter((c) => c.status !== "pass").length;
        return (
          <div className="card" key={g.profile}>
            <div className="row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
              <div>
                <h2 style={{ margin: 0 }}>Eval gate: {g.profile}</h2>
                <span className="muted small">{g.description} Last run {formatDateTime(g.finished_at)}.</span>
              </div>
              {g.passed ? (
                <Badge tone="good" label={`Passed · ${checks.length} checks`} />
              ) : (
                <Badge tone="critical" label={`Failed · ${failing} of ${checks.length} checks`} />
              )}
            </div>
            <table>
              <thead>
                <tr>
                  <th>Suite</th><th>Check</th><th className="num">Value</th><th className="num">Limit</th>
                  <th className="num">Baseline</th><th>Result</th>
                </tr>
              </thead>
              <tbody>
                {g.suites.map((s) =>
                  s.checks.map((c, i) => (
                    <tr key={`${s.name}-${c.metric}`}>
                      <td>{i === 0 ? <strong>{s.name}</strong> : null}</td>
                      <td>{c.label}{c.note ? <div className="muted small">{c.note}</div> : null}</td>
                      <td className="num">{num(c.value)}</td>
                      <td className="num">{c.direction === "min" ? "≥" : "≤"} {num(c.threshold)}</td>
                      <td className="num">{num(c.baseline)}</td>
                      <td><Badge {...checkBadge[c.status]} /></td>
                    </tr>
                  )),
                )}
              </tbody>
            </table>
          </div>
        );
      })}
    </div>
  );
}
