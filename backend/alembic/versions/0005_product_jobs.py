"""Add product job results, cache identity and submission quotas."""
from alembic import op
import sqlalchemy as sa

revision = "0005_product_jobs"
down_revision = "0004_worker_presence"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("uq_jobs_input_s3_key", "jobs", type_="unique")
    op.add_column("jobs", sa.Column("cache_key", sa.String(80)))
    op.add_column("jobs", sa.Column("cache_hit", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("jobs", sa.Column("preset_label", sa.String(60)))
    op.add_column("jobs", sa.Column("result_metadata", sa.JSON()))
    op.create_index("ix_jobs_input_s3_key", "jobs", ["input_s3_key"])
    op.create_index("ix_jobs_user_cache", "jobs", ["user_id", "cache_key"])
    op.create_table(
        "job_submissions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("job_count", sa.Integer(), nullable=False),
    )
    op.create_index("ix_job_submissions_user_time", "job_submissions", ["user_id", "created_at"])


def downgrade():
    op.create_unique_constraint("uq_jobs_input_s3_key", "jobs", ["input_s3_key"])
    op.drop_table("job_submissions")
    for name in ("ix_jobs_input_s3_key", "ix_jobs_user_cache"):
        op.drop_index(name, table_name="jobs")
    for name in ("result_metadata", "preset_label", "cache_hit", "cache_key"):
        op.drop_column("jobs", name)
