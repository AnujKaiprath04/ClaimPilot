"""The trained fraud model: XGBoost plus everything needed to use it the same way
it was trained (feature order, reference stats, review threshold).

Explanations are SHAP values from XGBoost's built-in TreeSHAP
(`pred_contribs=True`): exact per-feature contributions to the log-odds of
fraud for one claim, which add up to the model's output. No separate SHAP
library is needed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import xgboost as xgb

from claimpilot.fraud.features import FEATURES, FeatureRow, ReferenceStats

DEFAULT_MODEL_DIR = Path(__file__).resolve().parents[3] / "models" / "fraud"


@dataclass
class FraudModel:
    booster: xgb.Booster
    reference: ReferenceStats
    threshold: float
    """Scores at or above this go to a fraud investigator (chosen for high recall)."""
    high_threshold: float
    """Scores at or above this are high risk (chosen for high precision)."""
    version: str
    meta: dict[str, Any] = field(default_factory=dict)

    def _matrix(self, rows: list[FeatureRow]) -> xgb.DMatrix:
        x = np.asarray([r.vector() for r in rows], dtype=np.float32)
        return xgb.DMatrix(x, feature_names=list(FEATURES))

    def predict(self, rows: list[FeatureRow]) -> npt.NDArray[np.float32]:
        return np.asarray(self.booster.predict(self._matrix(rows)), dtype=np.float32)

    def contributions(self, row: FeatureRow) -> dict[str, float]:
        """SHAP value per feature (log-odds); positive pushes towards fraud."""
        contrib = self.booster.predict(self._matrix([row]), pred_contribs=True)[0]
        return {f: float(c) for f, c in zip(FEATURES, contrib[:-1], strict=True)}

    def save(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.booster.save_model(directory / "model.json")
        self.reference.save(directory / "reference.json")
        meta = {
            **self.meta,
            "version": self.version,
            "threshold": self.threshold,
            "high_threshold": self.high_threshold,
            "features": list(FEATURES),
        }
        (directory / "meta.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")

    @classmethod
    def load(cls, directory: Path = DEFAULT_MODEL_DIR) -> FraudModel:
        meta = json.loads((directory / "meta.json").read_text())
        if meta["features"] != list(FEATURES):
            raise ValueError("model was trained on a different feature set; retrain it")
        booster = xgb.Booster()
        booster.load_model(directory / "model.json")
        return cls(
            booster,
            ReferenceStats.load(directory / "reference.json"),
            meta["threshold"],
            meta["high_threshold"],
            meta["version"],
            meta,
        )
