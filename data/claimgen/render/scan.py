"""Turn a clean PDF into a 'scanned' JPEG: skew, blur, noise, paper tint, JPEG artefacts.

Field bounding boxes are transformed with the same rotation so they still point
at the right pixels in the degraded image.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image, ImageFilter

from claimpilot.domain import BoundingBox, FieldLabel

SCAN_DPI = 150


@dataclass(frozen=True, slots=True)
class ScanParams:
    angle: float
    blur: float
    noise: float
    jpeg_quality: int
    heavy: bool

    @classmethod
    def sample(cls, rng: random.Random, heavy: bool) -> ScanParams:
        if heavy:
            return cls(
                rng.uniform(-3.0, 3.0),
                rng.uniform(1.8, 2.6),
                rng.uniform(10, 16),
                rng.randint(25, 40),
                True,
            )
        return cls(
            rng.uniform(-1.5, 1.5),
            rng.uniform(0.3, 0.9),
            rng.uniform(3, 8),
            rng.randint(60, 82),
            False,
        )

    def describe(self) -> tuple[str, ...]:
        tags = [f"skew_{self.angle:+.1f}deg", f"blur_{self.blur:.1f}", f"jpeg_q{self.jpeg_quality}"]
        if self.heavy:
            tags.insert(0, "low_quality")
        return tuple(tags)


def rotate_bbox(bbox: BoundingBox, angle_deg: float, width: int, height: int) -> BoundingBox:
    """Axis-aligned bounds of a box after PIL's counter-clockwise `rotate(angle)`."""
    theta = math.radians(angle_deg)
    cos, sin = math.cos(theta), math.sin(theta)
    cx, cy = width / 2, height / 2
    xs, ys = [], []
    for nx, ny in ((bbox.x0, bbox.y0), (bbox.x1, bbox.y0), (bbox.x0, bbox.y1), (bbox.x1, bbox.y1)):
        dx, dy = nx * width - cx, ny * height - cy
        xs.append((cx + dx * cos + dy * sin) / width)
        ys.append((cy - dx * sin + dy * cos) / height)
    return BoundingBox(
        page=bbox.page,
        x0=max(0.0, min(xs)),
        y0=max(0.0, min(ys)),
        x1=min(1.0, max(xs)),
        y1=min(1.0, max(ys)),
    )


def _rasterize(pdf_path: Path) -> Image.Image:
    with pymupdf.open(pdf_path) as doc:  # type: ignore[no-untyped-call]
        pix = doc[0].get_pixmap(dpi=SCAN_DPI)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def degrade(
    pdf_path: Path,
    out_path: Path,
    labels: list[FieldLabel],
    params: ScanParams,
    noise_seed: int,
) -> list[FieldLabel]:
    img = _rasterize(pdf_path)
    w, h = img.size
    img = img.rotate(
        params.angle, resample=Image.Resampling.BICUBIC, expand=False, fillcolor=(255, 255, 255)
    )
    img = img.filter(ImageFilter.GaussianBlur(params.blur))

    arr = np.asarray(img).astype(np.float64)
    tint = np.array([0.98, 0.96, 0.90])  # aged paper
    noise = np.random.default_rng(noise_seed).normal(0, params.noise, arr.shape[:2])
    arr = arr * tint + noise[..., None]
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    img.save(out_path, format="JPEG", quality=params.jpeg_quality, optimize=True)

    return [
        lbl.model_copy(update={"bbox": rotate_bbox(lbl.bbox, params.angle, w, h)}) for lbl in labels
    ]
