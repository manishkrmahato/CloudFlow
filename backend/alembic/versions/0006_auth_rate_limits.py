"""Add shared authentication rate limits."""
from alembic import op
import sqlalchemy as sa

revision = "0006_auth_rate_limits"
down_revision = "0005_product_jobs"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "auth_rate_limits",
        sa.Column("window", sa.Integer(), primary_key=True),
        sa.Column("scope", sa.String(12), primary_key=True),
        sa.Column("source", sa.String(48), primary_key=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
    )


def downgrade():
    op.drop_table("auth_rate_limits")
