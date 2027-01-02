"""store ai quality results

Revision ID: 20270102_0004
Revises: 20270102_0003
Create Date: 2027-01-02
"""

import sqlalchemy as sa

from alembic import op

revision = "20270102_0004"
down_revision = "20270102_0003"
branch_labels = None
depends_on = None


def _id_and_time() -> list[sa.Column]:
    return [
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "evaluation_runs",
        *_id_and_time(),
        sa.Column("dataset", sa.String(128), nullable=False),
        sa.Column("dataset_hash", sa.String(16), nullable=False),
        sa.Column("setup", sa.JSON(), nullable=False),
        sa.Column("scores", sa.JSON(), nullable=False),
    )
    op.create_table(
        "evaluation_results",
        *_id_and_time(),
        sa.Column("run_id", sa.UUID(), sa.ForeignKey("evaluation_runs.id"), nullable=False),
        sa.Column("question_id", sa.String(64), nullable=False),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("scores", sa.JSON(), nullable=False),
        sa.Column("problem", sa.String(32)),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("answer", sa.Text()),
    )
    op.create_index("ix_evaluation_results_run_id", "evaluation_results", ["run_id"])


def downgrade() -> None:
    op.drop_table("evaluation_results")
    op.drop_table("evaluation_runs")
