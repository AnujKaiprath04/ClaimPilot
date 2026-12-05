"""Parse the policy wording into clause-level chunks.

The wording is Markdown: `##` starts a section, `###` starts a clause whose
heading begins with its id (`### C1.i Room rent limit`). One clause is one
chunk, because a clause is the unit a decision cites; clauses are short enough
(30-150 words) that splitting further would separate a limit from its condition.
Each chunk keeps its section and parent ids, so retrieval can filter by section
and a citation of `Excl02.i` also satisfies a check for `Excl02`.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_WORDING = (
    Path(__file__).resolve().parents[3] / "data" / "policy" / "arogya_sanjeevani_v1.md"
)
_SECTION = re.compile(r"^##\s+(\S+)\s+(.*)$")
_CLAUSE = re.compile(r"^###\s+(\S+)\s+(.*)$")
_PRODUCT = re.compile(r"^product_code:\s*(\S+)")


@dataclass(frozen=True, slots=True)
class Clause:
    clause_id: str
    title: str
    text: str
    section_id: str
    section_title: str

    @property
    def parent_id(self) -> str | None:
        head, sep, _ = self.clause_id.rpartition(".")
        return head if sep else None

    def embedding_text(self) -> str:
        """What gets embedded: a short context header plus the clause itself."""
        return f"{self.section_title} > {self.clause_id} {self.title}\n{self.text}"

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.embedding_text().encode()).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class Wording:
    product_code: str
    clauses: tuple[Clause, ...]

    def get(self, clause_id: str) -> Clause:
        for c in self.clauses:
            if c.clause_id == clause_id:
                return c
        raise KeyError(clause_id)

    def ids(self) -> set[str]:
        return {c.clause_id for c in self.clauses}


def cites(cited: str, expected: str) -> bool:
    """True if `cited` is `expected` or one of its sub-clauses (Excl02.i cites Excl02)."""
    return cited == expected or cited.startswith(expected + ".")


def parse_wording(text: str) -> Wording:
    product = ""
    section_id = section_title = ""
    clauses: list[Clause] = []
    current: tuple[str, str] | None = None
    body: list[str] = []

    def flush() -> None:
        if current is not None:
            joined = " ".join(" ".join(body).split())
            if not joined:
                raise ValueError(f"clause {current[0]} has no text")
            clauses.append(
                Clause(current[0], current[1].strip(), joined, section_id, section_title)
            )

    for raw in text.splitlines():
        line = raw.rstrip()
        if m := _PRODUCT.match(line):
            product = m.group(1)
        elif m := _CLAUSE.match(line):
            flush()
            current, body = (m.group(1), m.group(2)), []
        elif m := _SECTION.match(line):
            flush()
            current, body = None, []
            section_id, section_title = m.group(1), m.group(2).strip()
        elif current is not None and line and not line.startswith(">"):
            body.append(line)
    flush()
    if not product:
        raise ValueError("wording has no product_code line")
    ids = [c.clause_id for c in clauses]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate clause ids: {sorted(dupes)}")
    return Wording(product, tuple(clauses))


def load_wording(path: Path = DEFAULT_WORDING) -> Wording:
    return parse_wording(path.read_text(encoding="utf-8"))
