import type { Schemas } from "../api/client";
import { decisionLabel, routeLabel, statusLabel } from "../lib/format";

/** Status colours are reserved for state and always ship with an icon and a label. */
type Tone = "good" | "warning" | "serious" | "critical" | "neutral" | "info";

const toneColor: Record<Tone, string> = {
  good: "var(--good)",
  warning: "var(--warning)",
  serious: "var(--serious)",
  critical: "var(--critical)",
  neutral: "var(--neutral)",
  info: "var(--accent)",
};
const toneIcon: Record<Tone, string> = {
  good: "✓",
  warning: "!",
  serious: "!",
  critical: "✕",
  neutral: "•",
  info: "…",
};

export function Badge({ tone, label, title }: { tone: Tone; label: string; title?: string }) {
  return (
    <span className="badge" title={title}>
      <span className="badge-icon" aria-hidden style={{ background: toneColor[tone] }}>
        {toneIcon[tone]}
      </span>
      {label}
    </span>
  );
}

const statusTone: Record<Schemas["ClaimStatus"], Tone> = {
  submitted: "neutral",
  processing: "info",
  in_review: "warning",
  info_requested: "warning",
  approved: "good",
  partially_approved: "good",
  rejected: "critical",
};

export function StatusBadge({ status }: { status: Schemas["ClaimStatus"] }) {
  return <Badge tone={statusTone[status]} label={statusLabel[status]} />;
}

const decisionTone: Record<Schemas["Decision"], Tone> = { approve: "good", partial: "warning", reject: "critical" };

export function DecisionBadge({ decision }: { decision: Schemas["Decision"] | null | undefined }) {
  if (!decision) return <Badge tone="neutral" label="No recommendation" />;
  return <Badge tone={decisionTone[decision]} label={decisionLabel[decision]} />;
}

const bandTone: Record<string, Tone> = { low: "good", review: "serious", high: "critical" };
const bandLabel: Record<string, string> = { low: "Low risk", review: "Needs a look", high: "High risk" };

export function BandBadge({ band }: { band: string | null | undefined }) {
  if (!band) return <Badge tone="neutral" label="Not scored" />;
  return <Badge tone={bandTone[band] ?? "neutral"} label={bandLabel[band] ?? band} />;
}

export function RouteChip({ route }: { route: Schemas["Route"] | null | undefined }) {
  return <span className="chip">{route ? routeLabel[route] : "—"}</span>;
}

export function ConfidenceBadge({ value, threshold = 0.85 }: { value: number | null | undefined; threshold?: number }) {
  if (value === null || value === undefined) return <span className="muted">—</span>;
  const tone: Tone = value >= threshold ? "good" : value >= 0.6 ? "warning" : "serious";
  return <Badge tone={tone} label={`${Math.round(value * 100)}%`} title={`Automatic decisions need ${Math.round(threshold * 100)}%`} />;
}
