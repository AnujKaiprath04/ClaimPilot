"""Assemble a full synthetic dataset: build, adjudicate, render, write to disk.

Output layout (under `out_dir`):
    manifest.json          seed, counts, disclaimer
    claims.jsonl           one SyntheticClaim per line (content + ground truth)
    documents/<claim_id>/  claim_form, hospital_bill, discharge_summary (.pdf or .jpg)
"""

from __future__ import annotations

import hashlib
import json
import random
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from claimgen.adjudicate import adjudicate
from claimgen.builder import ClaimBuilder, ClaimDraft
from claimgen.render.layouts import render_bill, render_claim_form, render_discharge_summary
from claimgen.render.scan import ScanParams, degrade
from claimgen.scenarios import Scenario, scenario_counts
from claimpilot.domain import (
    ClaimLabel,
    DocumentType,
    FieldLabel,
    RenderedDocument,
    SyntheticClaim,
)

GENERATOR_VERSION = "1.0.0"
DEFAULT_AS_OF = date(2026, 11, 30)
DISCLAIMER = (
    "Every claim, person, policy, hospital and insurer in this dataset is synthetic. "
    "No real personal or medical data is used."
)


@dataclass(frozen=True, slots=True)
class GenerationConfig:
    n: int = 300
    seed: int = 42
    as_of: date = DEFAULT_AS_OF
    fraud_rate: float | None = None
    render: bool = True
    scan_rate: float = 0.30
    low_quality_rate: float = 0.05


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_drafts(cfg: GenerationConfig) -> list[ClaimDraft]:
    """Build claim content for every scenario, in submission order."""
    counts = scenario_counts(cfg.n, cfg.fraud_rate)
    rng = random.Random(cfg.seed)
    builder = ClaimBuilder(cfg.seed, cfg.as_of)

    order = [s for s, k in counts.items() if s != Scenario.FRAUD_DUPLICATE for _ in range(k)]
    rng.shuffle(order)
    drafts = [builder.build(s) for s in order]

    cutoff = cfg.as_of - timedelta(days=15)
    sources = [
        d
        for d in drafts
        if d.scenario == Scenario.CLEAN and d.documents.claim_form.submitted_on <= cutoff
    ]
    n_dup = counts[Scenario.FRAUD_DUPLICATE]
    if n_dup > len(sources):
        raise ValueError("not enough clean claims to duplicate; increase n")
    drafts += [builder.build_duplicate(src) for src in rng.sample(sources, n_dup)]

    drafts.sort(key=lambda d: (d.documents.claim_form.submitted_on, d.policy.policy_number))
    return drafts


def _with_claim_number(draft: ClaimDraft, claim_id: str) -> ClaimDraft:
    form = draft.documents.claim_form.model_copy(update={"claim_number": claim_id})
    draft.documents = draft.documents.model_copy(update={"claim_form": form})
    return draft


def _render(
    draft: ClaimDraft, claim_id: str, root: Path, cfg: GenerationConfig, rng: random.Random
) -> tuple[tuple[RenderedDocument, ...], tuple[FieldLabel, ...]]:
    folder = root / "documents" / claim_id
    folder.mkdir(parents=True, exist_ok=True)
    docs = draft.documents
    style = draft.hospital.layout
    renderers: dict[DocumentType, Callable[[Path], list[FieldLabel]]] = {
        DocumentType.CLAIM_FORM: lambda p: render_claim_form(p, docs.claim_form, draft.policy),
        DocumentType.HOSPITAL_BILL: lambda p: render_bill(p, docs.hospital_bill, style),
        DocumentType.DISCHARGE_SUMMARY: lambda p: render_discharge_summary(
            p, docs.discharge_summary, docs.hospital_bill, style
        ),
    }
    rendered: list[RenderedDocument] = []
    fields: list[FieldLabel] = []
    for doc_type, render in renderers.items():
        pdf_path = folder / f"{doc_type.value}.pdf"
        labels = render(pdf_path)
        scanned = rng.random() < cfg.scan_rate
        degradations: tuple[str, ...] = ()
        out_path, mime = pdf_path, "application/pdf"
        if scanned:
            params = ScanParams.sample(
                rng, heavy=rng.random() < cfg.low_quality_rate / cfg.scan_rate
            )
            out_path, mime = folder / f"{doc_type.value}.jpg", "image/jpeg"
            labels = degrade(pdf_path, out_path, labels, params, noise_seed=rng.randrange(2**32))
            pdf_path.unlink()
            degradations = params.describe()
        rendered.append(
            RenderedDocument(
                document_type=doc_type,
                file_path=str(out_path.relative_to(root)),
                mime_type=mime,
                is_scanned=scanned,
                page_count=1,
                degradations=degradations,
                sha256=_sha256(out_path),
            )
        )
        fields.extend(labels)
    return tuple(rendered), tuple(fields)


def generate(cfg: GenerationConfig, out_dir: Path) -> dict[str, Any]:
    """Generate the dataset into out_dir and return the manifest."""
    out_dir.mkdir(parents=True, exist_ok=True)
    drafts = build_drafts(cfg)
    ids = {id(d): f"CLM-{cfg.as_of.year}-{i:05d}" for i, d in enumerate(drafts, start=1)}
    render_rng = random.Random(cfg.seed + 1)

    claims: list[SyntheticClaim] = []
    for raw in drafts:
        claim_id = ids[id(raw)]
        draft = _with_claim_number(raw, claim_id)
        result = adjudicate(
            draft.policy, draft.member_id, draft.condition, draft.documents, is_fraud=draft.is_fraud
        )
        label = ClaimLabel(
            expected_decision=result.decision,
            claimed_amount=draft.documents.claim_form.claimed_amount,
            payable_amount=result.payable,
            reasons=result.reasons,
            is_fraud=draft.is_fraud,
            fraud_patterns=draft.fraud_patterns,
            duplicate_of=ids[id(draft.duplicate_source)] if draft.duplicate_source else None,
            scenario=draft.scenario.value,
        )
        rendered, fields = (
            _render(draft, claim_id, out_dir, cfg, render_rng) if cfg.render else ((), ())
        )
        claims.append(
            SyntheticClaim(
                claim_id=claim_id,
                member_id=draft.member_id,
                policy=draft.policy,
                documents=draft.documents,
                label=label,
                rendered=rendered,
                fields=fields,
            )
        )

    with (out_dir / "claims.jsonl").open("w", encoding="utf-8") as fh:
        for claim in claims:
            fh.write(claim.model_dump_json() + "\n")
    manifest = build_manifest(claims, cfg)
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def build_manifest(claims: list[SyntheticClaim], cfg: GenerationConfig) -> dict[str, Any]:
    docs = [r for c in claims for r in c.rendered]
    return {
        "generator_version": GENERATOR_VERSION,
        "disclaimer": DISCLAIMER,
        "seed": cfg.seed,
        "as_of": cfg.as_of.isoformat(),
        "n_claims": len(claims),
        "fraud_rate": round(sum(c.label.is_fraud for c in claims) / max(len(claims), 1), 4),
        "by_scenario": dict(sorted(Counter(c.label.scenario for c in claims).items())),
        "by_decision": dict(
            sorted(Counter(c.label.expected_decision.value for c in claims).items())
        ),
        "by_fraud_pattern": dict(
            sorted(Counter(p.value for c in claims for p in c.label.fraud_patterns).items())
        ),
        "documents": len(docs),
        "scanned_documents": sum(d.is_scanned for d in docs),
        "low_quality_documents": sum("low_quality" in d.degradations for d in docs),
        "labelled_fields": sum(len(c.fields) for c in claims),
    }


def load_claims(path: Path) -> list[SyntheticClaim]:
    with path.open(encoding="utf-8") as fh:
        return [SyntheticClaim.model_validate_json(line) for line in fh if line.strip()]
