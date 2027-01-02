"""Requests to change baselines in plain words, each with the result waiting for review.

Revision ID: 0048
Revises: 0047
"""

import sqlalchemy as sa

from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "resume_edits",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", name="fk_resume_edits_user_id_users", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "profile_id",
            sa.Uuid(),
            sa.ForeignKey(
                "profiles.id", name="fk_resume_edits_profile_id_profiles", ondelete="SET NULL"
            ),
            nullable=True,
        ),
        sa.Column("instruction", sa.Text(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("items", sa.JSON(), nullable=False),
        sa.Column("usage", sa.JSON(), nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed')", name="ck_resume_edits_status"
        ),
    )
    op.create_index("ix_resume_edits_user_id", "resume_edits", ["user_id"])
    op.create_index("ix_resume_edits_profile_id", "resume_edits", ["profile_id"])
    op.create_index("ix_resume_edits_status", "resume_edits", ["status"])


def downgrade() -> None:
    op.drop_index("ix_resume_edits_status", table_name="resume_edits")
    op.drop_index("ix_resume_edits_profile_id", table_name="resume_edits")
    op.drop_index("ix_resume_edits_user_id", table_name="resume_edits")
    op.drop_table("resume_edits")
