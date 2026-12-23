"""Add the job dispatch outbox."""
from alembic import op
import sqlalchemy as sa

revision = "0003_job_dispatch"
down_revision = "0002_worker_leases"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "job_dispatch",
        sa.Column("job_id", sa.Uuid(), sa.ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("available_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("failures", sa.Integer(), server_default="0", nullable=False),
    )
    op.create_index("ix_job_dispatch_available_at", "job_dispatch", ["available_at"])


def downgrade():
    op.drop_table("job_dispatch")
