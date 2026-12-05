"""Duplicate-bill history in Postgres, so it survives restarts and is shared by
every API worker. Same interface and scoring as the in-memory history."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from claimpilot.db.models import BillFingerprint
from claimpilot.fraud.similarity import BillRecord, SimilarClaim, compare


def _record(row: BillFingerprint) -> BillRecord:
    lines: Counter[tuple[str, str]] = Counter({(d, a): n for d, a, n in row.lines["lines"]})
    return BillRecord(
        row.claim_number,
        row.member_id,
        row.hospital_id,
        row.bill_number,
        row.admission_date,
        f"{row.gross_amount:.2f}",
        lines,
    )


@dataclass
class DbClaimHistory:
    open_session: Callable[[], AbstractContextManager[Session]]

    def add(self, record: BillRecord) -> None:
        values = {
            "claim_number": record.claim_id,
            "member_id": record.member_id,
            "hospital_id": record.hospital_id,
            "bill_number": record.bill_number,
            "admission_date": record.admission_date,
            "gross_amount": Decimal(record.gross_amount),
            "lines": {"lines": [[d, a, n] for (d, a), n in sorted(record.lines.items())]},
        }
        stmt = insert(BillFingerprint).values(**values)
        stmt = stmt.on_conflict_do_update(
            index_elements=[BillFingerprint.claim_number],
            set_={k: stmt.excluded[k] for k in values if k != "claim_number"},
        )
        with self.open_session() as s:
            s.execute(stmt)

    def similar(self, record: BillRecord, k: int = 3) -> list[SimilarClaim]:
        with self.open_session() as s:
            rows = s.scalars(
                select(BillFingerprint).where(
                    BillFingerprint.hospital_id == record.hospital_id,
                    BillFingerprint.claim_number != record.claim_id,
                )
            ).all()
            found = [compare(record, _record(r)) for r in rows]
        return sorted(found, key=lambda c: -c.similarity)[:k]
