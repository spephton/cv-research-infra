"""Baseline: the four tables as the first deployment created them."""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cvr_jobs",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("owner", sa.String(length=128), nullable=False),
        sa.Column("spec", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("cluster", sa.String(length=64), nullable=False),
        sa.Column("launch_ref", sa.String(length=128), nullable=True),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("host_facts", sa.JSON(), nullable=True),
        sa.Column("run_token_hash", sa.String(length=64), nullable=False),
        sa.Column("run_token_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("teardown_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("teardown_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("torn_down_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("cvr_jobs", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_cvr_jobs_name"), ["name"], unique=False)
        batch_op.create_index(batch_op.f("ix_cvr_jobs_owner"), ["owner"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_cvr_jobs_run_token_hash"), ["run_token_hash"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_cvr_jobs_state"), ["state"], unique=False)

    op.create_table(
        "cvr_tokens",
        sa.Column("id", sa.String(length=16), nullable=False),
        sa.Column("owner", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    with op.batch_alter_table("cvr_tokens", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_cvr_tokens_owner"), ["owner"], unique=False)

    op.create_table(
        "cvr_artifacts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.String(length=32), nullable=False),
        sa.Column("path", sa.String(length=512), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["cvr_jobs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("cvr_artifacts", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_cvr_artifacts_job_id"), ["job_id"], unique=False)

    op.create_table(
        "cvr_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.String(length=32), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["cvr_jobs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("cvr_events", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_cvr_events_job_id"), ["job_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("cvr_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_cvr_events_job_id"))

    op.drop_table("cvr_events")
    with op.batch_alter_table("cvr_artifacts", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_cvr_artifacts_job_id"))

    op.drop_table("cvr_artifacts")
    with op.batch_alter_table("cvr_tokens", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_cvr_tokens_owner"))

    op.drop_table("cvr_tokens")
    with op.batch_alter_table("cvr_jobs", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_cvr_jobs_state"))
        batch_op.drop_index(batch_op.f("ix_cvr_jobs_run_token_hash"))
        batch_op.drop_index(batch_op.f("ix_cvr_jobs_owner"))
        batch_op.drop_index(batch_op.f("ix_cvr_jobs_name"))

    op.drop_table("cvr_jobs")
