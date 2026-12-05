"""API read model: AI result on the claim, holder phone, bill fingerprints.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-05 10:00:00+00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0004'
down_revision: Union[str, Sequence[str], None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('claims', sa.Column(
        'ai_result', postgresql.JSONB(astext_type=sa.Text()), nullable=True,
        comment='Recommendation, policy findings and fraud assessment, as the reviewer sees them'))
    op.add_column('policies', sa.Column('holder_phone', sa.String(length=30),
                                        server_default='', nullable=False))
    op.create_table(
        'bill_fingerprints',
        sa.Column('claim_number', sa.String(length=40), nullable=False),
        sa.Column('member_id', sa.String(length=40), nullable=False),
        sa.Column('hospital_id', sa.String(length=40), nullable=False),
        sa.Column('bill_number', sa.String(length=60), nullable=False),
        sa.Column('admission_date', sa.Date(), nullable=False),
        sa.Column('gross_amount', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('lines', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'),
                  nullable=False),
        sa.PrimaryKeyConstraint('claim_number', name=op.f('pk_bill_fingerprints')),
    )
    op.create_index(op.f('ix_bill_fingerprints_hospital_id'), 'bill_fingerprints',
                    ['hospital_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_bill_fingerprints_hospital_id'), table_name='bill_fingerprints')
    op.drop_table('bill_fingerprints')
    op.drop_column('policies', 'holder_phone')
    op.drop_column('claims', 'ai_result')
