"""Each Scout run keeps its counts (docs/scout_spec.md, What a run records), and an API token can
be limited to reading them.

Revision ID: 0047
Revises: 0046
"""

import sqlalchemy as sa

from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Null for every run made before this: their counts were only written out in their notes.
    op.add_column("smartsearch_runs", sa.Column("funnel", sa.JSON(), nullable=True))
    op.add_column(
        "api_tokens",
        sa.Column("scope", sa.String(20), nullable=False, server_default="full"),
    )
    op.create_check_constraint(
        "ck_api_tokens_scope", "api_tokens", "scope IN ('full', 'scout_read')"
    )


def downgrade() -> None:
    # Without the column every token has full access, so the limited ones go first.
    op.execute("DELETE FROM api_tokens WHERE scope <> 'full'")
    op.drop_constraint("ck_api_tokens_scope", "api_tokens", type_="check")
    op.drop_column("api_tokens", "scope")
    op.drop_column("smartsearch_runs", "funnel")
