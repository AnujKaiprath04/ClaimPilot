import type { Schemas } from "../api/client";

/** Ranked horizontal bars in one hue (magnitude, not identity). */
export function BarList({
  rows,
  format = (v) => String(v),
}: {
  rows: { label: string; value: number }[];
  format?: (v: number) => string;
}) {
  const sorted = [...rows].sort((a, b) => b.value - a.value);
  const max = Math.max(1, ...sorted.map((r) => r.value));
  return (
    <div className="barlist">
      {sorted.map((r) => (
        <div className="barlist-row" key={r.label}>
          <span>{r.label}</span>
          <div className="bar-track" data-tip={`${r.label}: ${format(r.value)}`}>
            <div className="bar-fill" style={{ width: `${(r.value / max) * 100}%` }} />
          </div>
          <span className="num" style={{ textAlign: "right" }}>{format(r.value)}</span>
        </div>
      ))}
    </div>
  );
}

/**
 * SHAP contributions as a diverging bar chart around zero: red pushes the
 * fraud score up, blue pulls it down. One shared scale so bars compare.
 */
export function FactorBars({ factors, mitigating }: { factors: Schemas["Factor"][]; mitigating: Schemas["Factor"][] }) {
  const all = [...factors, ...mitigating].sort((a, b) => Math.abs(b.shap) - Math.abs(a.shap));
  if (all.length === 0) return <p className="muted">No model factors recorded.</p>;
  const max = Math.max(...all.map((f) => Math.abs(f.shap)), 1e-6);
  return (
    <div>
      {all.map((f) => {
        const width = `${(Math.abs(f.shap) / max) * 50}%`;
        const up = f.shap >= 0;
        return (
          <div className="factor-row" key={`${f.feature}-${f.shap}`}>
            <span title={f.feature}>{f.text}</span>
            <div className="factor-track" data-tip={`${f.feature} = ${round(f.value)} · ${up ? "+" : ""}${f.shap.toFixed(2)}`}>
              <div className="factor-axis" />
              <div className={`factor-bar ${up ? "up" : "down"}`} style={{ width }} />
            </div>
            <span className="mono" style={{ textAlign: "right" }}>{up ? "+" : ""}{f.shap.toFixed(2)}</span>
          </div>
        );
      })}
      <div className="legend">
        <span><span className="swatch" style={{ background: "var(--div-up)" }} />Raises risk</span>
        <span><span className="swatch" style={{ background: "var(--div-down)" }} />Lowers risk</span>
      </div>
    </div>
  );
}

function round(v: number): string {
  return Number.isInteger(v) ? String(v) : v.toFixed(2);
}

/** A score on a 0–1 meter with the decision threshold marked. */
export function ScoreMeter({ score, threshold, color }: { score: number; threshold?: number; color: string }) {
  return (
    <div className="meter" role="meter" aria-valuemin={0} aria-valuemax={1} aria-valuenow={score}
         data-tip={`Score ${score.toFixed(2)}${threshold !== undefined ? ` · threshold ${threshold.toFixed(2)}` : ""}`}>
      <div className="meter-fill" style={{ width: `${Math.min(1, Math.max(0, score)) * 100}%`, background: color }} />
      {threshold !== undefined ? <div className="meter-mark" style={{ left: `calc(${threshold * 100}% - 1px)` }} /> : null}
    </div>
  );
}
