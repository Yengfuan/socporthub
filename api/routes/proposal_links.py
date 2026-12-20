from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from api.auth import get_current_user
from api.database import get_db
from api.models import CalendarEvent, CalendarEventStatus, Proposal, User, UserRole
from api.portfolio import can_manage_proposal
from api.routes.proposals import _to_out, get_visible_proposal
from api.schemas import CalendarLinkRequest, LinkableDateOut, ProposalOut
from api.services.blockouts import date_blockout_clash
from api.services.calendar_links import (
    LINKABLE_STATUSES,
    MEMBER_LINKABLE_STATUSES,
    LinkError,
    link_proposal,
    unlink_proposal,
)

router = APIRouter(prefix="/api/proposals", tags=["proposal-calendar-links"])


def _manageable_proposal(db: Session, user: User, proposal_id: int):
    proposal = get_visible_proposal(db, user, proposal_id)
    if user.role != UserRole.admin and not can_manage_proposal(user, proposal):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the proposal's committee can change its planned date")
    return proposal


def _members_may_change_link(user: User, proposal) -> bool:
    return user.role == UserRole.admin or proposal.status in MEMBER_LINKABLE_STATUSES


def _require_stage(user: User, proposal) -> None:
    """Linking moves the proposal's event date, which members can't otherwise edit once it
    is in review, so they can't change the link then either; admins still can."""
    if not _members_may_change_link(user, proposal):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "The planned date can only be changed while the proposal is a draft or needs action",
        )


@router.get("/{proposal_id}/linkable-dates", response_model=list[LinkableDateOut])
def linkable_dates(
    proposal_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> list[LinkableDateOut]:
    """Upcoming approved dates of the proposal's own CCA, each marked if another CCA's
    block-out sits on it — the proposal side of linking."""
    proposal = _manageable_proposal(db, user, proposal_id)
    if proposal.status not in LINKABLE_STATUSES or not _members_may_change_link(user, proposal):
        return []
    # An entry that already holds another proposal isn't on offer: one entry, one proposal.
    taken = {
        row[0]
        for row in db.query(Proposal.calendar_event_id).filter(
            Proposal.calendar_event_id.isnot(None), Proposal.id != proposal.id
        )
    }
    events = (
        db.query(CalendarEvent)
        .filter(
            CalendarEvent.committee_id == proposal.committee_id,
            CalendarEvent.status == CalendarEventStatus.approved,
            CalendarEvent.event_date >= date.today(),
        )
        .order_by(CalendarEvent.event_date, CalendarEvent.id)
        .all()
    )
    events = [e for e in events if e.id not in taken]
    return [
        LinkableDateOut(
            id=e.id,
            title=e.title,
            date=e.event_date.isoformat(),
            is_blockout=e.is_blockout,
            clash=date_blockout_clash(db, proposal.committee_id, e.event_date),
        )
        for e in events
    ]


@router.post("/{proposal_id}/calendar-link", response_model=ProposalOut)
def link_to_date(
    proposal_id: int,
    req: CalendarLinkRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ProposalOut:
    proposal = _manageable_proposal(db, user, proposal_id)
    _require_stage(user, proposal)
    event = db.get(CalendarEvent, req.calendar_event_id)
    if not event:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Date not found")
    try:
        link_proposal(db, proposal, event)
    except LinkError as err:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(err))
    db.commit()
    db.refresh(proposal)
    return _to_out(proposal)


@router.delete("/{proposal_id}/calendar-link", response_model=ProposalOut)
def unlink_from_date(
    proposal_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> ProposalOut:
    """Unlinks the proposal and clears any notice. Also how a member dismisses a notice
    that is left after the system unlinked it."""
    proposal = _manageable_proposal(db, user, proposal_id)
    if proposal.calendar_event_id is not None:  # dismissing a leftover notice is always fine
        _require_stage(user, proposal)
    unlink_proposal(proposal)
    db.commit()
    db.refresh(proposal)
    return _to_out(proposal)
