"""Policy clause retrieval: embedding (pgvector), full-text vector, ordering.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-05 05:56:56.631066+00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '0002'
down_revision: Union[str, Sequence[str], None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('policy_clauses', sa.Column('position', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('policy_clauses', sa.Column('section_ref', sa.String(length=40), nullable=False, server_default=''))
    op.add_column('policy_clauses', sa.Column('parent_ref', sa.String(length=40), nullable=True))
    op.add_column('policy_clauses', sa.Column('content_sha', sa.String(length=64), nullable=True))
    op.add_column('policy_clauses', sa.Column('embedding', Vector(), nullable=True))
    op.add_column('policy_clauses', sa.Column('embedding_model', sa.String(length=80), nullable=True))
    op.add_column('policy_clauses', sa.Column('search_tsv', postgresql.TSVECTOR(), sa.Computed("to_tsvector('english', coalesce(title, '') || ' ' || text)", persisted=True), nullable=False))
    # Existing rows get defaults; then the defaults are dropped so the ORM owns them.
    op.alter_column('policy_clauses', 'position', server_default=None)
    op.alter_column('policy_clauses', 'section_ref', server_default=None)
    op.create_index('ix_policy_clauses_search_tsv', 'policy_clauses', ['search_tsv'], unique=False, postgresql_using='gin')


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_policy_clauses_search_tsv', table_name='policy_clauses', postgresql_using='gin')
    op.drop_column('policy_clauses', 'search_tsv')
    op.drop_column('policy_clauses', 'embedding_model')
    op.drop_column('policy_clauses', 'embedding')
    op.drop_column('policy_clauses', 'content_sha')
    op.drop_column('policy_clauses', 'parent_ref')
    op.drop_column('policy_clauses', 'section_ref')
    op.drop_column('policy_clauses', 'position')
