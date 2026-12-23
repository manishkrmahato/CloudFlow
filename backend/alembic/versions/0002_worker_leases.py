"""Add attempt ownership, leases and retry scheduling."""
from alembic import op
import sqlalchemy as sa

revision = "0002_worker_leases"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("jobs", sa.Column("attempt_id", sa.Uuid()))
    op.add_column("jobs", sa.Column("lease_expires_at", sa.DateTime(timezone=True)))
    op.add_column("jobs", sa.Column("retry_at", sa.DateTime(timezone=True)))
    op.add_column("jobs", sa.Column("run_attempt_count", sa.Integer(), server_default="0", nullable=False))
    op.create_index("ix_jobs_status_retry_at", "jobs", ["status", "retry_at"])
    op.create_index("ix_jobs_status_lease_expires_at", "jobs", ["status", "lease_expires_at"])


def downgrade():
    op.drop_index("ix_jobs_status_lease_expires_at", table_name="jobs")
    op.drop_index("ix_jobs_status_retry_at", table_name="jobs")
    for name in ("run_attempt_count", "retry_at", "lease_expires_at", "attempt_id"):
        op.drop_column("jobs", name)
