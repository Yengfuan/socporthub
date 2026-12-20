"""proposals can be linked to an approved calendar date

Revision ID: 0035
Revises: 0034
"""

from alembic import op
import sqlalchemy as sa


revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # No new table, so no row-level-security step. Existing proposals start unlinked.
    op.add_column("proposals", sa.Column("calendar_event_id", sa.Integer(), nullable=True))
    op.add_column("proposals", sa.Column("calendar_link_notice", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_proposals_calendar_event", "proposals", "calendar_events", ["calendar_event_id"], ["id"]
    )
    # One calendar entry holds at most one proposal (NULLs, i.e. unlinked proposals, don't clash).
    op.create_unique_constraint("uq_proposals_calendar_event", "proposals", ["calendar_event_id"])


def downgrade() -> None:
    with op.batch_alter_table("proposals") as batch:
        batch.drop_constraint("uq_proposals_calendar_event", type_="unique")
        batch.drop_constraint("fk_proposals_calendar_event", type_="foreignkey")
        batch.drop_column("calendar_link_notice")
        batch.drop_column("calendar_event_id")
