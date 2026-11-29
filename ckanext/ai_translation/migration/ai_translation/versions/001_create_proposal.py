"""Create the table of translation proposals.

Revision ID: ai_translation_001
Revises:
"""

from alembic import op
import sqlalchemy as sa


revision = "ai_translation_001"
down_revision = None
branch_labels = None
depends_on = None

TABLE = "ai_translation_proposal"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("package_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("source_digest", sa.String(length=64), nullable=False),
        sa.Column("suggestions", sa.Text(), nullable=False),
        sa.Column("created", sa.DateTime(), nullable=False),
        sa.Column("decided", sa.DateTime(), nullable=True),
        sa.Column("decided_by", sa.String(length=100), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_ai_translation_proposal_package", TABLE, ["package_id"])
    op.create_index("idx_ai_translation_proposal_status", TABLE, ["status"])


def downgrade():
    op.drop_index("idx_ai_translation_proposal_status", table_name=TABLE)
    op.drop_index("idx_ai_translation_proposal_package", table_name=TABLE)
    op.drop_table(TABLE)
