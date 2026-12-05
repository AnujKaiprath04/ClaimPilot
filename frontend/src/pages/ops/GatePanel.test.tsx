import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { GatePanel } from "./GatePanel";

describe("GatePanel", () => {
  it("shows a failed gate and which check regressed", () => {
    render(
      <GatePanel
        gates={[{
          profile: "offline", description: "No keys.", passed: false, finished_at: "2026-12-05T12:00:00Z",
          suites: [{
            name: "fraud", report: "fraud", passed: false, seconds: 12, exit_code: 0,
            checks: [
              { label: "PR-AUC", metric: "pr_auc", value: 0.96, threshold: 0.95, direction: "min", baseline: 0.99, tolerance: 0.02, status: "regressed", note: "0.03 worse than the baseline 0.99 (tolerance 0.02)" },
              { label: "False alarms", metric: "false_alarm_rate", value: 0.01, threshold: 0.03, direction: "max", baseline: null, tolerance: null, status: "pass", note: "" },
            ],
          }],
        }]}
      />,
    );
    expect(screen.getByText("Failed · 1 of 2 checks")).toBeTruthy();
    expect(screen.getByText("Regressed")).toBeTruthy();
    expect(screen.getByText(/worse than the baseline/)).toBeTruthy();
    expect(screen.getByText("≤ 0.03")).toBeTruthy();
  });
});
