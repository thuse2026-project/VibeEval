"""Keep the runtime and marking materials approved for each imported version."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0017_paper_version_bindings"
down_revision = "0016_r2_publication"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "paper_version_bindings",
        sa.Column("question_version_id", sa.String(128), primary_key=True),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        *(
            sa.Column(key, JSONB, nullable=False)
            for key in ("stage", "spec", "questions", "marking", "objective")
        ),
    )


def downgrade():
    op.drop_table("paper_version_bindings")
