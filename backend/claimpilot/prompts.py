"""Load versioned prompt files from `backend/prompts/`.

A prompt is referenced as `<agent>/<name>` plus a version (`v1`). The file
`<agent>/<name>.<version>.md` may include `{{common}}`, which is replaced by
`<agent>/_common.<version>.md`. The returned id (`extract/hospital_bill@v1`)
and content hash are stored with every LLM call, so eval results and audit
entries always name the exact prompt that produced them.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DEFAULT_DIR = Path(__file__).resolve().parents[1] / "prompts"


@dataclass(frozen=True, slots=True)
class Prompt:
    name: str
    version: str
    text: str

    @property
    def id(self) -> str:
        return f"{self.name}@{self.version}"

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()[:12]


def prompts_dir() -> Path:
    return Path(os.environ.get("CLAIMPILOT_PROMPTS_DIR", DEFAULT_DIR))


@lru_cache(maxsize=64)
def load_prompt(name: str, version: str = "v1") -> Prompt:
    root = prompts_dir()
    path = root / f"{name}.{version}.md"
    if not path.is_file():
        raise FileNotFoundError(f"prompt {name}@{version} not found at {path}")
    text = path.read_text(encoding="utf-8")
    if "{{common}}" in text:
        agent = name.split("/", maxsplit=1)[0]
        common = (root / agent / f"_common.{version}.md").read_text(encoding="utf-8")
        text = text.replace("{{common}}", common.strip())
    return Prompt(name, version, text.strip())
