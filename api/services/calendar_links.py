"""Linking a proposal to an approved calendar date (many proposals : one date).

The link lives on Proposal.calendar_event_id. The proposal's own event_date stays the
source of truth for the event itself; the link only says which planned date it was meant
for, and a difference between the two is flagged, never silently fixed."""

from datetime import date

from sqlalchemy.orm import Session

from api.models import CalendarEvent, CalendarEventStatus, Proposal, ProposalStatus

# Once a proposal has finished (or moved on to grading), its date is history: it can no
# longer be re-linked, though an existing link and its notice can still be cleared.
LINKABLE_STATUSES = (
    ProposalStatus.draft,
    ProposalStatus.needs_action,
    ProposalStatus.in_review,
    ProposalStatus.submitted,
)
# Members may only change a proposal's planned date where they may edit its date at all
# (linking sets the event date); admins can at any open stage above.
MEMBER_LINKABLE_STATUSES = (ProposalStatus.draft, ProposalStatus.needs_action)
_FINISHED_STATUSES = (ProposalStatus.finished, ProposalStatus.grading, ProposalStatus.final)


class LinkError(ValueError):
    """The link isn't allowed; the message is safe to show the user."""


def fmt_date(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def link_proposal(db: Session, proposal: Proposal, event: CalendarEvent) -> None:
    if proposal.status not in LINKABLE_STATUSES:
        raise LinkError("A finished proposal can't be linked to a planned date")
    if event.committee_id != proposal.committee_id:
        raise LinkError("A proposal can only be linked to a date of its own CCA")
    if event.status != CalendarEventStatus.approved:
        raise LinkError("Only an approved date can be linked")
    taken = (
        db.query(Proposal).filter(Proposal.calendar_event_id == event.id, Proposal.id != proposal.id).first()
    )
    if taken is not None:
        raise LinkError(f'That date is already planned for "{taken.title}". Unlink it first.')
    proposal.calendar_event_id = event.id
    proposal.event_date = event.event_date  # the proposal now sits on the planned day
    proposal.calendar_link_notice = None


def unlink_proposal(proposal: Proposal, notice: str | None = None) -> None:
    proposal.calendar_event_id = None
    proposal.calendar_link_notice = notice


def date_mismatch(proposal: Proposal) -> str | None:
    """Computed on read (never stored): the proposal's date and its linked date differ."""
    event = proposal.calendar_event
    if event is None or proposal.status in _FINISHED_STATUSES:
        return None
    if proposal.event_date == event.event_date:
        return None
    mine = fmt_date(proposal.event_date) if proposal.event_date else "no date"
    return f'This proposal has {mine}, but it is linked to "{event.title}" on {fmt_date(event.event_date)}.'


def unlink_event_proposals(db: Session, event: CalendarEvent, reason: str) -> list[Proposal]:
    """Detaches every proposal planned on `event` (sent back or about to be deleted) and
    leaves each a notice saying why. Returns them so the caller can tell the admins."""
    proposals = db.query(Proposal).filter(Proposal.calendar_event_id == event.id).all()
    for p in proposals:
        unlink_proposal(
            p,
            f'The planned date "{event.title}" ({fmt_date(event.event_date)}) {reason}, '
            "so this proposal was unlinked. Pick another date or confirm its date is right.",
        )
    return proposals
