"""Load demo users and the synthetic policies into the database.

    uv run python -m claimpilot.app.seed              # users + policies from data/synthetic

Demo users (local development only):
    admin@claimpilot.local, reviewer@claimpilot.local, claimant@claimpilot.local
    password: SEED_PASSWORD from .env (default "claimpilot-dev", local only)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from claimpilot.app.security import hash_password
from claimpilot.app.service import policy_record
from claimpilot.config import DEV_ENVS, DEV_SEED_PASSWORD, Settings
from claimpilot.db.models import PolicyRecord, User, UserRole
from claimpilot.db.session import make_engine, session_scope
from claimpilot.evaluation.extraction import load_claims

DEMO_USERS = (
    ("admin@claimpilot.local", "Asha Admin", UserRole.ADMIN),
    ("reviewer@claimpilot.local", "Ravi Reviewer", UserRole.REVIEWER),
    ("claimant@claimpilot.local", "Chitra Claimant", UserRole.CLAIMANT),
)


def seed_users(session: Session, password: str) -> int:
    added = 0
    for email, name, role in DEMO_USERS:
        if session.scalars(select(User).where(User.email == email)).first() is None:
            session.add(
                User(email=email, full_name=name, role=role, password_hash=hash_password(password))
            )
            added += 1
    return added


DEMO_POLICY_HOLDER = "claimant@claimpilot.local"


def seed_policies(
    session: Session, data_dir: Path, holder_email: str | None = DEMO_POLICY_HOLDER
) -> int:
    """Load the synthetic policies. In the demo one claimant account holds all of
    them, so it can file any synthetic claim; only a policy's holder may claim on it."""
    owner = (
        session.scalars(select(User.id).where(User.email == holder_email)).first()
        if holder_email
        else None
    )
    policies = {c.policy.policy_number: c.policy for c in load_claims(data_dir)}
    for p in policies.values():
        values = {**policy_record(p), "owner_user_id": owner}
        stmt = insert(PolicyRecord).values(**values)
        session.execute(
            stmt.on_conflict_do_update(
                index_elements=[PolicyRecord.policy_number],
                set_={k: stmt.excluded[k] for k in values if k != "policy_number"},
            )
        )
    return len(policies)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--data-dir", type=Path, default=Path("data/synthetic"))
    args = parser.parse_args(argv)
    settings = Settings()
    password = settings.seed_password.get_secret_value()
    if settings.app_env not in DEV_ENVS and password == DEV_SEED_PASSWORD:
        sys.stderr.write("Set SEED_PASSWORD outside local development.\n")
        return 2
    if not (args.data_dir / "claims.jsonl").is_file():
        sys.stderr.write(f"No dataset at {args.data_dir}. Run `make generate` first.\n")
        return 2
    with session_scope(make_engine(settings.database_url)) as s:
        users = seed_users(s, password)
        policies = seed_policies(s, args.data_dir)
    sys.stdout.write(f"Added {users} users; loaded {policies} policies.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
