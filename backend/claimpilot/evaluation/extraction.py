"""Field-level evaluation of the extraction agent on labelled synthetic claims.

    uv run python -m claimpilot.evaluation.extraction --n 20            # live LLMs
    uv run python -m claimpilot.evaluation.extraction --n 20 --oracle   # no API keys

`--oracle` replaces the LLM with one that always returns the true answer. Field
accuracy is then ~100% by construction, but everything around the LLM is real:
OCR, PII masking and its fail-closed gate, routing, parsing, locating fields
(bounding boxes), confidence and escalation. It is the baseline the live run is
compared against, and it runs in CI with no keys.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from claimpilot.agents.extract.agent import ExtractionAgent
from claimpilot.agents.extract.models import ClaimExtraction, ExtractionStatus
from claimpilot.agents.extract.schemas import to_output
from claimpilot.config import Settings
from claimpilot.domain import DocumentType, SyntheticClaim
from claimpilot.guardrails.pii import PIIKind
from claimpilot.llm import FakeProvider, LLMClient, LLMRequest
from claimpilot.llm.factory import build_client
from claimpilot.observability import configure_tracing

IOU_HIT = 0.5


def _err(message: str) -> None:
    sys.stderr.write(message + "\n")


def values_equal(expected: str, actual: str | None) -> bool:
    if actual is None:
        return False
    try:
        return Decimal(expected) == Decimal(actual)
    except InvalidOperation:
        pass
    return " ".join(expected.split()).casefold() == " ".join(actual.split()).casefold()


def load_claims(data_dir: Path) -> list[SyntheticClaim]:
    lines = (data_dir / "claims.jsonl").read_text(encoding="utf-8").splitlines()
    return [SyntheticClaim.model_validate_json(line) for line in lines if line.strip()]


def sample(claims: list[SyntheticClaim], n: int, seed: int) -> list[SyntheticClaim]:
    picked = random.Random(seed).sample(claims, min(n, len(claims)))
    return sorted(picked, key=lambda c: c.claim_id)


def known_pii(claim: SyntheticClaim) -> list[tuple[PIIKind, str]]:
    """What the insurer already holds for the policy: member names and IDs."""
    out: list[tuple[PIIKind, str]] = [(PIIKind.POLICY, claim.policy.policy_number)]
    for m in claim.policy.members:
        out += [(PIIKind.PERSON, m.name), (PIIKind.MEMBER, m.member_id)]
    return out


class Oracle:
    """A fake LLM that answers with the ground truth of the claim being processed."""

    def __init__(self) -> None:
        self.claim: SyntheticClaim | None = None

    def __call__(self, request: LLMRequest, model: str) -> str:
        if self.claim is None:
            raise RuntimeError("Oracle used before a claim was set")
        if request.schema_name == "document_type":
            return '{"document_type": null}'
        doc = getattr(self.claim.documents, DocumentType(request.schema_name).value)
        return to_output(doc).model_dump_json()


@dataclass
class Tally:
    total: int = 0
    correct: int = 0

    def add(self, ok: bool) -> None:
        self.total += 1
        self.correct += int(ok)

    @property
    def rate(self) -> float | None:
        return round(self.correct / self.total, 4) if self.total else None

    def as_dict(self) -> dict[str, Any]:
        return {"total": self.total, "correct": self.correct, "rate": self.rate}


@dataclass
class Report:
    mode: str
    claims: int = 0
    fields: Tally = field(default_factory=Tally)
    fields_extracted_docs: Tally = field(default_factory=Tally)
    by_document: dict[str, Tally] = field(default_factory=lambda: defaultdict(Tally))
    by_quality: dict[str, Tally] = field(default_factory=lambda: defaultdict(Tally))
    by_band: dict[str, Tally] = field(default_factory=lambda: defaultdict(Tally))
    bbox: Tally = field(default_factory=Tally)
    ious: list[float] = field(default_factory=list)
    classification: Tally = field(default_factory=Tally)
    docs: int = 0
    docs_escalated: int = 0
    claims_escalated: int = 0
    routes: Counter[str] = field(default_factory=Counter)
    escalation_reasons: Counter[str] = field(default_factory=Counter)
    costs_inr: list[Decimal] = field(default_factory=list)
    calls: list[int] = field(default_factory=list)
    latencies_ms: list[int] = field(default_factory=list)
    issues: Counter[str] = field(default_factory=Counter)
    failures: list[dict[str, str]] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        lat = sorted(self.latencies_ms)

        def pct(p: float) -> int | None:
            return lat[min(len(lat) - 1, int(p * len(lat)))] if lat else None

        return {
            "mode": self.mode,
            "claims": self.claims,
            "field_accuracy": self.fields.as_dict(),
            "field_accuracy_extracted_docs": self.fields_extracted_docs.as_dict(),
            "by_document": {k: v.as_dict() for k, v in sorted(self.by_document.items())},
            "by_quality": {k: v.as_dict() for k, v in sorted(self.by_quality.items())},
            "accuracy_by_confidence_band": {
                k: v.as_dict() for k, v in sorted(self.by_band.items())
            },
            "bbox_iou_at_0_5": self.bbox.as_dict(),
            "bbox_mean_iou": round(statistics.fmean(self.ious), 4) if self.ious else None,
            "classification": self.classification.as_dict(),
            "documents": self.docs,
            "documents_escalated": self.docs_escalated,
            "claims_escalated": self.claims_escalated,
            "routes": dict(self.routes),
            "escalation_reasons": dict(self.escalation_reasons.most_common(10)),
            "consistency_issues": dict(self.issues),
            "cost_inr_per_claim_mean": str(
                (sum(self.costs_inr, Decimal(0)) / len(self.costs_inr)).quantize(Decimal("0.0001"))
                if self.costs_inr
                else Decimal(0)
            ),
            "llm_calls_per_claim_mean": round(statistics.fmean(self.calls), 2) if self.calls else 0,
            "latency_ms_p50": pct(0.5),
            "latency_ms_p95": pct(0.95),
            "sample_failures": self.failures[:25],
        }


def _quality(claim: SyntheticClaim, doc_type: DocumentType) -> str:
    r = next(r for r in claim.rendered if r.document_type == doc_type)
    if "low_quality" in r.degradations:
        return "scan_low_quality"
    return "scan" if r.is_scanned else "digital_pdf"


def score_claim(
    report: Report, claim: SyntheticClaim, result: ClaimExtraction, wall_ms: int
) -> None:
    report.claims += 1
    report.costs_inr.append(result.cost_inr)
    report.calls.append(result.llm_calls)
    report.latencies_ms.append(wall_ms)
    report.claims_escalated += int(result.status is ExtractionStatus.ESCALATED)
    report.issues.update(i.code for i in result.issues)
    docs_by_file = {d.file_name: d for d in result.documents}
    for r in claim.rendered:
        d = docs_by_file[Path(r.file_path).name]
        report.docs += 1
        report.classification.add(d.document_type == r.document_type)
        report.routes[d.route.value] += 1
        if d.status is ExtractionStatus.ESCALATED:
            report.docs_escalated += 1
            report.escalation_reasons[d.escalation_reason.split(":")[0]] += 1
        fields = d.field_map()
        quality = _quality(claim, r.document_type)
        for label in (lb for lb in claim.fields if lb.document == r.document_type):
            got = fields.get(label.path)
            ok = values_equal(label.value, got.value if got else None)
            report.fields.add(ok)
            report.by_document[r.document_type.value].add(ok)
            report.by_quality[quality].add(ok)
            if d.status is ExtractionStatus.OK:
                report.fields_extracted_docs.add(ok)
            if got is not None:
                report.by_band[got.band.value].add(ok)
            if ok and got is not None:
                iou = got.bbox.iou(label.bbox) if got.bbox else 0.0
                report.ious.append(iou)
                report.bbox.add(iou >= IOU_HIT)
            elif not ok:
                report.failures.append(
                    {
                        "claim": claim.claim_id,
                        "path": label.path,
                        "expected": label.value,
                        "got": got.value if got else f"<{d.status.value}>",
                        "quality": quality,
                    }
                )


def run(
    agent: ExtractionAgent,
    claims: list[SyntheticClaim],
    data_dir: Path,
    mode: str,
    *,
    oracle: Oracle | None = None,
    progress: bool = True,
) -> Report:
    report = Report(mode=mode)
    for i, claim in enumerate(claims, 1):
        if oracle is not None:
            oracle.claim = claim
        files = [
            (Path(r.file_path).name, (data_dir / r.file_path).read_bytes()) for r in claim.rendered
        ]
        started = time.perf_counter()
        result = agent.extract_claim(files, known_pii=known_pii(claim))
        wall = int((time.perf_counter() - started) * 1000)
        score_claim(report, claim, result, wall)
        if progress:
            _err(
                f"[{i}/{len(claims)}] {claim.claim_id} {result.status.value} "
                f"Rs {result.cost_inr} {wall} ms"
            )
    return report


def to_markdown(s: dict[str, Any]) -> str:
    def rate(t: dict[str, Any]) -> str:
        return f"{t['rate']:.1%} ({t['correct']}/{t['total']})" if t["rate"] is not None else "-"

    lines = [
        f"# Extraction eval ({s['mode']}, {s['claims']} claims)",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Field accuracy (all labelled fields) | {rate(s['field_accuracy'])} |",
        f"| Field accuracy (extracted documents only) | "
        f"{rate(s['field_accuracy_extracted_docs'])} |",
        f"| Bounding box IoU >= 0.5 (correct fields) | {rate(s['bbox_iou_at_0_5'])} |",
        f"| Mean bounding box IoU | {s['bbox_mean_iou']} |",
        f"| Document classification | {rate(s['classification'])} |",
        f"| Documents escalated | {s['documents_escalated']}/{s['documents']} |",
        f"| Claims escalated | {s['claims_escalated']}/{s['claims']} |",
        f"| Cost per claim (Rs, mean) | {s['cost_inr_per_claim_mean']} |",
        f"| LLM calls per claim (mean) | {s['llm_calls_per_claim_mean']} |",
        f"| Latency p50 / p95 (ms, incl. OCR) | {s['latency_ms_p50']} / {s['latency_ms_p95']} |",
        "",
        "## By document",
        "",
        "| Document | Accuracy |",
        "|---|---|",
        *[f"| {k} | {rate(v)} |" for k, v in s["by_document"].items()],
        "",
        "## By page quality",
        "",
        "| Quality | Accuracy |",
        "|---|---|",
        *[f"| {k} | {rate(v)} |" for k, v in s["by_quality"].items()],
        "",
        "## Accuracy by confidence band",
        "",
        "| Band | Accuracy |",
        "|---|---|",
        *[f"| {k} | {rate(v)} |" for k, v in s["accuracy_by_confidence_band"].items()],
        "",
        f"Routes: {s['routes']}",
        "",
        f"Escalation reasons: {s['escalation_reasons']}",
        "",
        f"Consistency issues raised: {s['consistency_issues']}",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--n", type=int, default=20)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--data-dir", type=Path, default=Path("data/synthetic"))
    parser.add_argument("--out-dir", type=Path, default=Path("eval/reports"))
    parser.add_argument("--oracle", action="store_true", help="no API keys; perfect LLM")
    args = parser.parse_args(argv)

    if not (args.data_dir / "claims.jsonl").is_file():
        _err(f"No dataset at {args.data_dir}. Run `make generate` first.")
        return 2
    settings = Settings()
    configure_tracing(settings)
    claims = sample(load_claims(args.data_dir), args.n, args.seed)
    oracle: Oracle | None = None
    if args.oracle:
        oracle = Oracle()
        llm = LLMClient()
        llm.register(FakeProvider(name="oracle", responder=oracle))
        agent = ExtractionAgent.from_settings(settings, llm)
        agent.text_model, agent.vision_model = "oracle:text", "oracle:vision"
        mode = "oracle"
    else:
        llm = build_client(settings)
        if not llm.providers:
            _err(
                "No LLM API keys found. Add GROQ_API_KEY and/or ANTHROPIC_API_KEY to your "
                "local .env (never to .env.example or GitHub), or run with --oracle."
            )
            return 2
        agent = ExtractionAgent.from_settings(settings, llm)
        mode = f"live text={agent.text_model} vision={agent.vision_model}"

    report = run(agent, claims, args.data_dir, mode, oracle=oracle)
    summary = report.summary()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"extraction-{'oracle' if args.oracle else 'live'}-n{len(claims)}"
    (args.out_dir / f"{stem}.json").write_text(json.dumps(summary, indent=2) + "\n")
    markdown = to_markdown(summary)
    (args.out_dir / f"{stem}.md").write_text(markdown)
    sys.stdout.write(markdown + "\n")
    _err(f"Reports written to {args.out_dir / stem}.md and .json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
