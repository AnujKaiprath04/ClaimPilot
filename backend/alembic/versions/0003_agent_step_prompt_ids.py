"""Agent steps: room for several model and prompt ids per step.

A graph node can use more than one prompt (extraction runs one per document),
so the model and prompt columns hold comma-separated ids.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-05 07:20:00+00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '0003'
down_revision: Union[str, Sequence[str], None] = '0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column('agent_steps', 'model', type_=sa.String(length=300),
                    existing_type=sa.String(length=100), existing_nullable=True,
                    comment='Comma-separated if several')
    op.alter_column('agent_steps', 'prompt_version', type_=sa.String(length=300),
                    existing_type=sa.String(length=60), existing_nullable=True,
                    comment='Comma-separated prompt ids used by the step')


def downgrade() -> None:
    # longer ids are cut to fit the old columns
    op.alter_column('agent_steps', 'prompt_version', type_=sa.String(length=60),
                    existing_type=sa.String(length=300), existing_nullable=True, comment=None,
                    postgresql_using='left(prompt_version, 60)')
    op.alter_column('agent_steps', 'model', type_=sa.String(length=100),
                    existing_type=sa.String(length=300), existing_nullable=True, comment=None,
                    postgresql_using='left(model, 100)')
