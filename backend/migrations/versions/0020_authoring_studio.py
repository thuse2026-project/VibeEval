"""Private snapshots, versioned drafts, job leases and verified publication receipts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0020_authoring_studio"
down_revision = "0019_authoring_paper_bind"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "authoring_sources",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("creator", sa.String(64), nullable=False),
        sa.Column("repository", sa.String(512), nullable=False),
        sa.Column("version", sa.String(71), nullable=False),
        sa.Column("origin", sa.String(24), nullable=False),
        sa.Column("manifest", JSONB, nullable=False),
        sa.Column("snapshot", JSONB, nullable=False),
        sa.Column("created_at", sa.BigInteger, nullable=False),
    )
    op.create_index(
        "ix_authoring_sources_creator_created_at",
        "authoring_sources",
        ["creator", "created_at"],
    )
    op.create_table(
        "authoring_drafts",
        sa.Column(
            "task_id",
            sa.String(39),
            sa.ForeignKey("authoring_tasks.task_id"),
            primary_key=True,
        ),
        sa.Column("item_key", sa.String(64), primary_key=True),
        sa.Column(
            "source_id",
            sa.String(40),
            sa.ForeignKey("authoring_sources.id"),
            nullable=True,
        ),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("revision", sa.BigInteger, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("session", JSONB, nullable=False),
        sa.Column("updated_at", sa.BigInteger, nullable=False),
    )
    op.create_index(
        "ix_authoring_drafts_updated_at", "authoring_drafts", ["updated_at"]
    )
    op.create_table(
        "authoring_revisions",
        sa.Column("task_id", sa.String(39), primary_key=True),
        sa.Column("item_key", sa.String(64), primary_key=True),
        sa.Column("revision", sa.BigInteger, primary_key=True),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("snapshot", JSONB, nullable=False),
        sa.Column("request_key", sa.String(96), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(32), nullable=False),
        sa.Column("created_at", sa.BigInteger, nullable=False),
        sa.ForeignKeyConstraint(
            ["task_id", "item_key"],
            ["authoring_drafts.task_id", "authoring_drafts.item_key"],
        ),
        sa.UniqueConstraint("task_id", "request_key"),
    )
    op.create_table(
        "authoring_runs",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("task_id", sa.String(39), nullable=False),
        sa.Column("item_key", sa.String(64), nullable=False),
        sa.Column("creator", sa.String(64), nullable=False),
        sa.Column("revision", sa.BigInteger, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("request_key", sa.String(96), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("step", sa.String(32), nullable=False),
        sa.Column("error_code", sa.String(80), nullable=True),
        sa.Column("lease", sa.String(64), nullable=True),
        sa.Column("deadline", sa.BigInteger, nullable=False),
        sa.Column("available_at", sa.BigInteger, nullable=False),
        sa.Column("attempts", sa.BigInteger, nullable=False),
        sa.Column("calls", JSONB, nullable=False),
        sa.Column("checkpoint", JSONB, nullable=False),
        sa.Column("created_at", sa.BigInteger, nullable=False),
        sa.Column("updated_at", sa.BigInteger, nullable=False),
        sa.ForeignKeyConstraint(
            ["task_id", "item_key"],
            ["authoring_drafts.task_id", "authoring_drafts.item_key"],
        ),
        sa.UniqueConstraint("task_id", "request_key"),
    )
    op.create_index(
        "ix_authoring_runs_task_id_item_key_created_at",
        "authoring_runs",
        ["task_id", "item_key", "created_at"],
    )
    op.create_index(
        "ix_authoring_runs_status_available_at",
        "authoring_runs",
        ["status", "available_at"],
    )
    op.create_index(
        "ix_authoring_runs_running_author",
        "authoring_runs",
        ["creator"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index(
        "ix_authoring_runs_active_task",
        "authoring_runs",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued','running')"),
    )
    op.create_table(
        "authoring_events",
        sa.Column(
            "task_id",
            sa.String(39),
            sa.ForeignKey("authoring_tasks.task_id"),
            primary_key=True,
        ),
        sa.Column("sequence", sa.BigInteger, primary_key=True),
        sa.Column("item_key", sa.String(64), nullable=False),
        sa.Column("job_id", sa.String(40), nullable=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("data", JSONB, nullable=False),
        sa.Column("created_at", sa.BigInteger, nullable=False),
    )
    op.create_table(
        "authoring_proofs",
        sa.Column(
            "job_id",
            sa.String(40),
            sa.ForeignKey("authoring_runs.id"),
            primary_key=True,
        ),
        sa.Column("task_id", sa.String(39), nullable=False),
        sa.Column("item_key", sa.String(64), nullable=False),
        sa.Column("revision", sa.BigInteger, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("role", sa.String(24), nullable=False),
        sa.Column("evidence_hash", sa.String(64), nullable=False),
        sa.Column("evidence", JSONB, nullable=False),
        sa.Column("package", sa.LargeBinary, nullable=True),
        sa.Column("created_at", sa.BigInteger, nullable=False),
        sa.ForeignKeyConstraint(
            ["task_id", "item_key"],
            ["authoring_drafts.task_id", "authoring_drafts.item_key"],
        ),
    )
    op.create_index(
        "ix_authoring_proofs_task_id_item_key_revision",
        "authoring_proofs",
        ["task_id", "item_key", "revision"],
    )
    op.create_table(
        "authoring_releases",
        sa.Column("task_id", sa.String(39), primary_key=True),
        sa.Column("item_key", sa.String(64), primary_key=True),
        sa.Column(
            "question_version_id",
            sa.String(128),
            sa.ForeignKey("paper_version_bindings.question_version_id"),
            nullable=False,
        ),
        sa.Column(
            "job_id", sa.String(40), sa.ForeignKey("authoring_runs.id"), nullable=False
        ),
        sa.Column("checksum", sa.String(64), nullable=False),
        sa.Column("binding_hash", sa.String(64), nullable=False),
        sa.Column("receipt", JSONB, nullable=False),
        sa.Column("created_at", sa.BigInteger, nullable=False),
        sa.ForeignKeyConstraint(
            ["task_id", "item_key"],
            ["authoring_drafts.task_id", "authoring_drafts.item_key"],
        ),
    )
    op.create_index(
        "ix_authoring_releases_question_version_id",
        "authoring_releases",
        ["question_version_id"],
    )


def downgrade():
    op.drop_table("authoring_releases")
    op.drop_table("authoring_proofs")
    op.drop_table("authoring_events")
    op.drop_table("authoring_runs")
    op.drop_table("authoring_revisions")
    op.drop_table("authoring_drafts")
    op.drop_table("authoring_sources")
