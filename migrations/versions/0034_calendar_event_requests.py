"""calendar events can be member requests that an admin approves

Revision ID: 0034
Revises: 0033
"""

from alembic import op
import sqlalchemy as sa


revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # No new table, so no row-level-security step. Every existing event becomes
    # approved, so nothing on the calendar changes for anyone.
    op.add_column(
        "calendar_events",
        sa.Column("status", sa.String(length=20), nullable=False, server_default="approved"),
    )
    op.add_column("calendar_events", sa.Column("review_note", sa.Text(), nullable=True))
    op.add_column("calendar_events", sa.Column("original_values", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("calendar_events") as batch:
        batch.drop_column("original_values")
        batch.drop_column("review_note")
        batch.drop_column("status")
