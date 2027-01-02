"""store ai usage

Revision ID: 20270102_0003
Revises: 20260906_0002
Create Date: 2027-01-02
"""

import sqlalchemy as sa

from alembic import op

revision = "20270102_0003"
down_revision = "20260906_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_usage",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("user_id", sa.UUID(), sa.ForeignKey("users.id")),
        sa.Column("session_id", sa.UUID(), sa.ForeignKey("interview_sessions.id")),
        sa.Column("request_id", sa.String(64), nullable=False),
        sa.Column("purpose", sa.String(64), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("estimated_cost_usd", sa.Float()),
        sa.Column("error", sa.String(128)),
    )
    op.create_index("ix_ai_usage_user_id", "ai_usage", ["user_id"])
    op.create_index("ix_ai_usage_session_id", "ai_usage", ["session_id"])


def downgrade() -> None:
    op.drop_table("ai_usage")
