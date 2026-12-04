"""Persist private authoring tasks and individual package imports."""

import sqlalchemy as sa
from alembic import op

revision = "0017_r2_authoring"
down_revision = "0016_r2_publication"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "authoring_tasks",
        sa.Column("task_id", sa.String(39), primary_key=True),
        sa.Column("creator", sa.String(64), nullable=False, index=True),
        sa.Column("created_at", sa.BigInteger, nullable=False),
    )
    op.create_table(
        "authoring_items",
        sa.Column(
            "task_id",
            sa.String(39),
            sa.ForeignKey("authoring_tasks.task_id"),
            primary_key=True,
        ),
        sa.Column("item_key", sa.String(64), primary_key=True),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("repository", sa.String(512), nullable=False),
        sa.Column("source_version", sa.String(71), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("package_sha256", sa.String(64)),
        sa.Column("package", sa.LargeBinary),
        sa.Column("updated_at", sa.BigInteger, nullable=False),
    )


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM authoring_tasks LIMIT 1")).scalar():
        raise RuntimeError("Export authoring records before downgrade")
    op.drop_table("authoring_items")
    op.drop_table("authoring_tasks")
