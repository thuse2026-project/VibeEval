"""Persist a context-independent question version for authored packages."""

import sqlalchemy as sa
from alembic import op

revision = "0018_authoring_version"
down_revision = "0017_r2_authoring"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "authoring_items",
        sa.Column("content_sha256", sa.String(64)),
        if_not_exists=True,
    )


def downgrade():
    op.drop_column("authoring_items", "content_sha256")
