from __future__ import annotations

import hashlib
import random
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pymupdf
import pytest
from PIL import Image, ImageDraw

from claimgen.builder import ClaimBuilder
from claimgen.catalog import HOSPITALS
from claimgen.render.fmt import DATE_STYLES, inr
from claimgen.render.layouts import render_bill, render_claim_form, render_discharge_summary
from claimgen.render.scan import ScanParams, degrade, rotate_bbox
from claimgen.scenarios import Scenario
from claimpilot.domain import BoundingBox, FieldLabel


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        ("0", "0.00"),
        ("999", "999.00"),
        ("1000", "1,000.00"),
        ("123456.5", "1,23,456.50"),
        ("12345678", "1,23,45,678.00"),
    ],
)
def test_indian_number_format(amount: str, expected: str) -> None:
    assert inr(Decimal(amount)) == expected


def _printed_candidates(label: FieldLabel) -> set[str]:
    """Ways the canonical value can appear on the page."""
    v = label.value
    out = {v}
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        out |= {date.fromisoformat(v).strftime(f) for f in DATE_STYLES}
    if re.fullmatch(r"\d+\.\d{2}", v):
        out.add(inr(Decimal(v)))
    if v in ("true", "false"):
        out = {"Yes" if v == "true" else "No"}
    if v in ("male", "female", "other"):
        out.add(v.capitalize())
    if label.path.endswith("patient_age"):
        out.add(f"{v} Years")
    return out


def _clip_text(pdf: Path, bbox: BoundingBox) -> str:
    with pymupdf.open(pdf) as doc:
        page = doc[0]
        w, h = page.rect.width, page.rect.height
        rect = pymupdf.Rect(bbox.x0 * w, bbox.y0 * h, bbox.x1 * w, bbox.y1 * h)
        return " ".join(page.get_text("text", clip=rect).split())


@pytest.mark.parametrize("layout", [0, 1, 2])
def test_every_field_bbox_contains_its_value(tmp_path: Path, layout: int) -> None:
    b = ClaimBuilder(seed=layout, as_of=date(2026, 11, 30))
    d = b.build(Scenario.NON_PAYABLES)
    docs = d.documents
    labels = [
        *render_claim_form(tmp_path / "f.pdf", docs.claim_form, d.policy),
        *render_bill(tmp_path / "b.pdf", docs.hospital_bill, layout),
        *render_discharge_summary(
            tmp_path / "s.pdf", docs.discharge_summary, docs.hospital_bill, layout
        ),
    ]
    files = {"claim_form": "f.pdf", "hospital_bill": "b.pdf", "discharge_summary": "s.pdf"}
    n_lines = len(docs.hospital_bill.line_items)
    assert sum(lbl.path.endswith(".amount") for lbl in labels) == n_lines
    for lbl in labels:
        text = _clip_text(tmp_path / files[lbl.document.value], lbl.bbox)
        assert any(c in text for c in _printed_candidates(lbl)), (lbl.path, lbl.value, text)


def test_pdf_rendering_is_byte_deterministic(tmp_path: Path) -> None:
    d = ClaimBuilder(seed=1, as_of=date(2026, 11, 30)).build(Scenario.CLEAN)
    render_bill(tmp_path / "a.pdf", d.documents.hospital_bill, 0)
    render_bill(tmp_path / "b.pdf", d.documents.hospital_bill, 0)
    digest = [hashlib.sha256((tmp_path / f).read_bytes()).hexdigest() for f in ("a.pdf", "b.pdf")]
    assert digest[0] == digest[1]


@pytest.mark.parametrize("angle", [-3.0, -1.2, 0.0, 2.5])
def test_rotate_bbox_tracks_pil_rotation(angle: float) -> None:
    w, h = 600, 800
    box = BoundingBox(page=0, x0=0.2, y0=0.3, x1=0.45, y1=0.34)
    img = Image.new("L", (w, h), 255)
    ImageDraw.Draw(img).rectangle([box.x0 * w, box.y0 * h, box.x1 * w, box.y1 * h], fill=0)
    rotated = np.asarray(img.rotate(angle, fillcolor=255)) < 128
    ys, xs = np.nonzero(rotated)
    observed = (np.min(xs) / w, np.min(ys) / h, np.max(xs) / w, np.max(ys) / h)
    predicted = rotate_bbox(box, angle, w, h)
    tol = 3 / w
    for o, p in zip(
        observed, (predicted.x0, predicted.y0, predicted.x1, predicted.y1), strict=True
    ):
        assert abs(o - p) < tol


def test_degrade_writes_jpeg_and_moves_boxes(tmp_path: Path) -> None:
    d = ClaimBuilder(seed=3, as_of=date(2026, 11, 30)).build(Scenario.CLEAN)
    labels = render_bill(tmp_path / "b.pdf", d.documents.hospital_bill, HOSPITALS[0].layout)
    params = ScanParams.sample(random.Random(0), heavy=True)
    moved = degrade(tmp_path / "b.pdf", tmp_path / "b.jpg", labels, params, noise_seed=1)
    with Image.open(tmp_path / "b.jpg") as img:
        assert img.format == "JPEG"
    assert len(moved) == len(labels)
    assert "low_quality" in params.describe()
    if abs(params.angle) > 0.5:
        assert moved[0].bbox != labels[0].bbox
