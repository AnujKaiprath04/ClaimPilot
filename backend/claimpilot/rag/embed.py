"""Text embeddings for clause retrieval.

The default is WordLlama `l2_supercat` (256 dimensions): a static embedding
model whose weights ship inside the pip package (16 MB), so retrieval works
offline, in CI and on a laptop with no GPU, in about a millisecond per text.
Anything with the `Embedder` shape can replace it (a hosted embedding API, or a
larger local model); each stored vector records the model that made it.
"""

from __future__ import annotations

import shutil
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt

Vector = npt.NDArray[np.float32]


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> Vector:
        """Unit-length row vectors, one per text."""
        ...


@lru_cache(maxsize=1)
def _wordllama() -> Any:
    import wordllama  # noqa: PLC0415 - optional heavy import
    from wordllama import WordLlama  # noqa: PLC0415

    # The package ships its tokenizer under `tokenizers/`, but `load()` only looks
    # there in its cache directory, then tries Hugging Face. Point the cache at a
    # copy of the bundled file so loading never needs the network.
    bundled = Path(wordllama.__file__).parent / "tokenizers"
    cache = Path(tempfile.gettempdir()) / "claimpilot-wordllama"
    (cache / "tokenizers").mkdir(parents=True, exist_ok=True)
    for f in bundled.glob("*.json"):
        target = cache / "tokenizers" / f.name
        if not target.exists():
            shutil.copy(f, target)
    return WordLlama.load(config="l2_supercat", dim=256, cache_dir=cache)


class WordLlamaEmbedder:
    name = "wordllama:l2_supercat_256"
    dim = 256

    def embed(self, texts: list[str]) -> Vector:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        vectors = np.asarray(_wordllama().embed(texts, norm=True), dtype=np.float32)
        return vectors


def default_embedder() -> Embedder:
    return WordLlamaEmbedder()
