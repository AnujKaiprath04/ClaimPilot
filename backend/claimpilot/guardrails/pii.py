"""Mask personal data on a page before any LLM sees it, and restore it afterwards.

Detection works on positioned words, so one pass gives both a masked text for
text models and a redacted image for vision models. Each claim gets a
`PIIVault` that hands out stable tokens (`[PERSON_1]`, `[PHONE_1]`, ...): the
same person is the same token on all three documents, which keeps cross-document
checks possible without revealing who it is.

Detectors:
- regex: Indian mobile and landline numbers, policy numbers, member IDs
- label anchors: the value printed after "Name of patient", "Patient Name",
  "Date of birth" and similar labels
- "Dr. <Name>" for treating doctors
- known values (e.g. member names from the policy record), case-insensitive
- every name learned on a page is masked wherever else it appears

After masking, the regexes run again on the masked text and the page is refused
(`PIILeakError`) if anything still matches. Masking fails closed.
"""

from __future__ import annotations

import io
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from PIL import Image, ImageDraw, ImageFont

from claimpilot.documents.page import COLUMN_GAP, Line, Page, Word
from claimpilot.domain import BoundingBox


class PIIKind(StrEnum):
    PERSON = "PERSON"
    PHONE = "PHONE"
    DOB = "DOB"
    POLICY = "POLICY"
    MEMBER = "MEMBER"


class PIILeakError(RuntimeError):
    """Personal data survived masking; the page must not be sent to an LLM."""


PHONE_RE = re.compile(
    r"(?<![\w/])(?:\+91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\d)"  # mobile
    r"|(?<![\w/])0\d{2,4}[ -]\d{6,8}(?!\d)"  # landline with STD code
)
POLICY_RE = re.compile(r"\b[A-Z]{2,}/[A-Z]{2,}/\d{4}/\d{6,}\b")
MEMBER_RE = re.compile(r"\bM\d{6}-\d{2}\b")
REGEX_DETECTORS: tuple[tuple[PIIKind, re.Pattern[str]], ...] = (
    (PIIKind.POLICY, POLICY_RE),
    (PIIKind.MEMBER, MEMBER_RE),
    (PIIKind.PHONE, PHONE_RE),
)

NAME_LABEL_RE = re.compile(
    r"\b(?:name\s+of\s+(?:the\s+)?(?:pat\w*|insured|claimant)|pat\w*'?s?\s+name"
    r"|insured\s+name|name\s+of\s+policy\s*holder)\s*:?",
    re.I,
)
DOB_LABEL_RE = re.compile(r"\b(?:date\s+of\s+birth|d\.?o\.?b\.?)(?:\s*\([^)]*\))?\s*:?", re.I)
DOCTOR_RE = re.compile(r"\bDr\.?\s+((?:[A-Z][A-Za-z'.-]+)(?:\s+[A-Z][A-Za-z'.-]+){0,3})")
DATE_LIKE_RE = re.compile(r"^\d{1,2}[/.-](?:\d{1,2}|[A-Za-z]{3})[/.-]\d{2,4}$")
TOKEN_RE = re.compile(r"\[?\b(PERSON|PHONE|DOB|POLICY|MEMBER)_(\d+)\b\]?")
MAX_NAME_WORDS = 5


@dataclass
class PIIVault:
    """Per-claim mapping between real values and tokens. Never leaves the backend."""

    _by_key: dict[tuple[PIIKind, str], str] = field(default_factory=dict)
    _by_token: dict[str, str] = field(default_factory=dict)
    _counts: dict[PIIKind, int] = field(default_factory=dict)

    @staticmethod
    def _key(kind: PIIKind, value: str) -> tuple[PIIKind, str]:
        if kind is PIIKind.PHONE:
            digits = re.sub(r"\D", "", value)
            return kind, digits[-10:]
        return kind, " ".join(value.split()).casefold()

    def token_for(self, kind: PIIKind, value: str) -> str:
        key = self._key(kind, value)
        if key not in self._by_key:
            n = self._counts.get(kind, 0) + 1
            self._counts[kind] = n
            token = f"[{kind.value}_{n}]"
            self._by_key[key] = token
            self._by_token[token] = value
        return self._by_key[key]

    def names(self) -> list[str]:
        return [self._by_token[t] for (k, _), t in self._by_key.items() if k is PIIKind.PERSON]

    def unmask(self, text: str) -> str:
        """Replace every token (with or without brackets) by the original value."""

        def repl(m: re.Match[str]) -> str:
            return self._by_token.get(f"[{m.group(1)}_{m.group(2)}]", m.group(0))

        return TOKEN_RE.sub(repl, text)

    def remask(self, text: str) -> str:
        """Replace any real value this vault knows by its token (for error messages
        that are about to be shown to an LLM)."""
        for token, value in sorted(self._by_token.items(), key=lambda kv: -len(kv[1])):
            if len(value) >= 3:
                text = re.sub(re.escape(value), token, text, flags=re.I)
        return text

    def __len__(self) -> int:
        return len(self._by_token)


@dataclass(frozen=True, slots=True)
class PIISpan:
    kind: PIIKind
    token: str
    line: int
    words: tuple[int, ...]
    """Indices into `page.lines[line].words`."""
    start: int
    end: int
    """Character range in `page.lines[line].text`."""


@dataclass
class MaskedPage:
    text: str
    """Layout text with every PII span replaced by its token."""
    spans: list[PIISpan]
    image: bytes | None
    """The page image with PII boxes painted over, if the page has an image."""


def _word_offsets(line: Line) -> list[tuple[int, int]]:
    out, pos = [], 0
    for w in line.words:
        out.append((pos, pos + len(w.text)))
        pos += len(w.text) + 1
    return out


def _words_in(offsets: list[tuple[int, int]], start: int, end: int) -> tuple[int, ...]:
    return tuple(i for i, (s, e) in enumerate(offsets) if s < end and e > start)


def _anchored_value(line: Line, anchor_end: int, *, max_words: int) -> tuple[int, int] | None:
    """Char range of the value words that follow a label, up to the next column."""
    offsets = _word_offsets(line)
    idx = [i for i, (s, _) in enumerate(offsets) if s >= anchor_end]
    if not idx:
        return None
    taken = [idx[0]]
    for i in idx[1:max_words]:
        prev, cur = line.words[i - 1], line.words[i]
        if cur.bbox.x0 - prev.bbox.x1 > COLUMN_GAP or prev.text.endswith(":"):
            break
        taken.append(i)
    while taken and line.words[taken[-1]].text.endswith(":"):
        taken.pop()  # ran into the next label
    if not taken:
        return None
    return offsets[taken[0]][0], offsets[taken[-1]][1]


def _looks_like_name(text: str) -> bool:
    return len(text) >= 2 and not any(ch.isdigit() for ch in text) and "[" not in text


def _detect_line(line: Line, known: list[tuple[PIIKind, str]]) -> list[tuple[PIIKind, int, int]]:
    text = line.text
    found: list[tuple[PIIKind, int, int]] = []
    for kind, pattern in REGEX_DETECTORS:
        found += [(kind, m.start(), m.end()) for m in pattern.finditer(text)]
    for m in NAME_LABEL_RE.finditer(text):
        rng = _anchored_value(line, m.end(), max_words=MAX_NAME_WORDS)
        if rng and _looks_like_name(text[rng[0] : rng[1]]):
            found.append((PIIKind.PERSON, *rng))
    for m in DOB_LABEL_RE.finditer(text):
        rng = _anchored_value(line, m.end(), max_words=3)
        if rng and DATE_LIKE_RE.match(text[rng[0] : rng[1]].replace(" ", "")):
            found.append((PIIKind.DOB, *rng))
    for m in DOCTOR_RE.finditer(text):
        found.append((PIIKind.PERSON, m.start(1), m.end(1)))
    lowered = text.casefold()
    for kind, value in known:
        needle = " ".join(value.split()).casefold()
        if len(needle) < 3:
            continue
        for m in re.finditer(rf"(?<!\w){re.escape(needle)}(?!\w)", lowered):
            found.append((kind, m.start(), m.end()))
    return found


def _resolve_overlaps(
    spans: list[tuple[PIIKind, int, int]],
) -> list[tuple[PIIKind, int, int]]:
    """Keep the longest of overlapping spans."""
    kept: list[tuple[PIIKind, int, int]] = []
    for s in sorted(spans, key=lambda s: (-(s[2] - s[1]), s[1])):
        if all(s[2] <= k[1] or s[1] >= k[2] for k in kept):
            kept.append(s)
    return sorted(kept, key=lambda s: s[1])


def detect(page: Page, vault: PIIVault, known: Iterable[tuple[PIIKind, str]] = ()) -> list[PIISpan]:
    """Find PII on a page. Names learned here (or earlier, in `vault`) are masked
    everywhere on the page, which catches a name repeated in free text."""
    known_list = list(known)
    raw = [_detect_line(line, known_list) for line in page.lines]
    learned = {
        (PIIKind.PERSON, page.lines[li].text[s:e])
        for li, spans in enumerate(raw)
        for kind, s, e in spans
        if kind is PIIKind.PERSON
    }
    learned |= {(PIIKind.PERSON, n) for n in vault.names()}
    extra = list(learned - set(known_list))
    out: list[PIISpan] = []
    for li, line in enumerate(page.lines):
        spans = raw[li] + (_detect_line(line, extra) if extra else [])
        offsets = _word_offsets(line)
        for kind, s, e in _resolve_overlaps(spans):
            token = vault.token_for(kind, line.text[s:e])
            out.append(PIISpan(kind, token, li, _words_in(offsets, s, e), s, e))
    return out


def masked_layout_text(page: Page, spans: list[PIISpan]) -> str:
    by_line: dict[int, list[PIISpan]] = {}
    for sp in spans:
        by_line.setdefault(sp.line, []).append(sp)
    out: list[str] = []
    for li, line in enumerate(page.lines):
        texts = [w.text for w in line.words]
        offsets = _word_offsets(line)
        for sp in by_line.get(li, []):
            first, last = sp.words[0], sp.words[-1]
            texts[first] = (
                line.text[offsets[first][0] : sp.start]
                + sp.token
                + line.text[sp.end : offsets[last][1]]
            )
            for i in sp.words[1:]:
                texts[i] = ""
        parts: list[str] = []
        prev: Word | None = None
        for w, t in zip(line.words, texts, strict=True):
            if t:
                if prev is not None:
                    parts.append(" | " if w.bbox.x0 - prev.bbox.x1 > COLUMN_GAP else " ")
                parts.append(t)
            prev = w
        out.append("".join(parts))
    return "\n".join(out)


def _union(boxes: list[BoundingBox]) -> BoundingBox:
    return BoundingBox(
        page=boxes[0].page,
        x0=min(b.x0 for b in boxes),
        y0=min(b.y0 for b in boxes),
        x1=max(b.x1 for b in boxes),
        y1=max(b.y1 for b in boxes),
    )


def redact_image(page: Page, spans: list[PIISpan]) -> bytes | None:
    """Paint each PII span white and stamp its token, so a vision model can still
    read *that* a value is there and refer to it by token."""
    if page.image is None:
        return None
    img = Image.open(io.BytesIO(page.image)).convert("RGB")
    draw = ImageDraw.Draw(img)
    w, h = img.size
    for sp in spans:
        box = _union([page.lines[sp.line].words[i].bbox for i in sp.words])
        pad = 0.003
        rect = (
            (box.x0 - pad) * w,
            (box.y0 - pad) * h,
            (box.x1 + pad) * w,
            (box.y1 + pad) * h,
        )
        draw.rectangle(rect, fill="white")
        size = max(10, int((rect[3] - rect[1]) * 0.75))
        font = ImageFont.load_default(size=size)
        draw.text((rect[0] + 2, rect[1]), sp.token, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def assert_no_leak(text: str, vault: PIIVault) -> None:
    for kind, pattern in REGEX_DETECTORS:
        if m := pattern.search(text):
            raise PIILeakError(f"{kind.value} pattern still present after masking at {m.start()}")
    lowered = text.casefold()
    for name in vault.names():
        needle = " ".join(name.split()).casefold()
        if re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", lowered):
            raise PIILeakError("a detected person name is still present after masking")


def mask_page(page: Page, vault: PIIVault, known: Iterable[tuple[PIIKind, str]] = ()) -> MaskedPage:
    spans = detect(page, vault, known)
    text = masked_layout_text(page, spans)
    assert_no_leak(text, vault)
    return MaskedPage(text=text, spans=spans, image=redact_image(page, spans))
