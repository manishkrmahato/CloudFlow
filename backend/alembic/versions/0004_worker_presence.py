"""Track worker presence for operational metrics."""
from alembic import op
import sqlalchemy as sa

revision = "0004_worker_presence"
down_revision = "0003_job_dispatch"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "worker_presence",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_worker_presence_expires_at", "worker_presence", ["expires_at"])


def downgrade():
    op.drop_table("worker_presence")
