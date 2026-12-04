"""Join the paper and authoring migrations and persist private binding status."""

import sqlalchemy as sa
from alembic import op

revision = "0019_authoring_paper_bind"
down_revision = ("0018_authoring_version", "0017_paper_version_bindings")
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "authoring_items",
        sa.Column(
            "binding_status", sa.String(12), nullable=False, server_default="pending"
        ),
    )


def downgrade():
    op.drop_column("authoring_items", "binding_status")
