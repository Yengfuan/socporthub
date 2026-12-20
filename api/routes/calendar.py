from datetime import date, timedelta
from html import escape

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from api.auth import get_current_user
from api.config import get_settings
from api.database import get_db
from api.models import (
    CalendarEvent,
    CalendarEventStatus,
    Committee,
    Proposal,
    User,
    UserCommittee,
    UserRole,
    UserStatus,
)
from api.portfolio import admin_can_access_committee, admin_committee_filter
from api.schemas import (
    CalendarEventCreate,
    CalendarEventOut,
    CalendarEventSendBack,
    CalendarEventUpdate,
    CalendarFeedUrlOut,
)
from api.schemas import LinkableProposalOut, LinkedProposalOut
from api.services.calendar_links import LINKABLE_STATUSES, MEMBER_LINKABLE_STATUSES, unlink_event_proposals
from bot.notifications import (
    notify_admins_calendar_link_broken,
    notify_admins_calendar_request,
    notify_calendar_members,
)

router = APIRouter(prefix="/api/calendar", tags=["calendar"])


@router.get("/feed-url", response_model=CalendarFeedUrlOut)
def get_feed_url(request: Request, _user: User = Depends(get_current_user)) -> CalendarFeedUrlOut:
    """Hands the authenticated user the subscribe URL (with token) for their own
    calendar app — keeps the token out of frontend source, only given to approved users."""
    settings = get_settings()
    base = str(request.base_url).rstrip("/")
    url = f"{base}/api/calendar/feed.ics"
    if settings.calendar_feed_token:
        url += f"?token={settings.calendar_feed_token}"
    return CalendarFeedUrlOut(url=url)


def _fmt_date(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def _snapshot(e: CalendarEvent) -> dict:
    return {"title": e.title, "description": e.description, "date": e.event_date.isoformat(), "is_blockout": e.is_blockout}


def _diff(before: dict, after: dict) -> list[dict]:
    """Human-readable differences between two snapshots, for the 'what changed' notice
    and the Telegram message."""
    out = []
    if before["title"] != after["title"]:
        out.append({"field": "Title", "before": before["title"], "after": after["title"]})
    if before["date"] != after["date"]:
        out.append(
            {
                "field": "Date",
                "before": _fmt_date(date.fromisoformat(before["date"])),
                "after": _fmt_date(date.fromisoformat(after["date"])),
            }
        )
    if before["is_blockout"] != after["is_blockout"]:
        out.append(
            {
                "field": "Block-out",
                "before": "on" if before["is_blockout"] else "off",
                "after": "on" if after["is_blockout"] else "off",
            }
        )
    if (before["description"] or "") != (after["description"] or ""):
        out.append({"field": "Description", "before": before["description"] or "none", "after": after["description"] or "none"})
    return out


def _to_out(e: CalendarEvent, viewer: User | None = None) -> CalendarEventOut:
    changes = []
    # Only the CCA's own members see the notice; admins made the edit.
    if viewer is not None and viewer.role != UserRole.admin and e.original_values and e.committee_id in viewer.committee_ids:
        changes = _diff(e.original_values, _snapshot(e))
    # The planned proposal belongs to the CCA (proposals are committee-scoped), so only its
    # members and admins see which ones are on this date.
    linked = None
    if viewer is not None and e.linked_proposal and (viewer.role == UserRole.admin or e.committee_id in viewer.committee_ids):
        linked = LinkedProposalOut(id=e.linked_proposal.id, title=e.linked_proposal.title, status=e.linked_proposal.status)
    return CalendarEventOut(
        linked_proposal=linked,
        id=e.id,
        title=e.title,
        description=e.description,
        date=e.event_date.isoformat(),
        committee_id=e.committee_id,
        committee_name=e.committee.name,
        committee_color=e.committee.color,
        is_blockout=e.is_blockout,
        status=e.status.value,
        review_note=e.review_note,
        changes=changes,
    )


def _committee_telegram_ids(db: Session, committee_id: int) -> list[int]:
    rows = (
        db.query(User.telegram_id)
        .join(UserCommittee, UserCommittee.user_id == User.id)
        .filter(UserCommittee.committee_id == committee_id, User.status == UserStatus.approved)
        .all()
    )
    return [r[0] for r in rows]


def _is_member_request(e: CalendarEvent) -> bool:
    """Whether a member (not an admin, not a finished proposal) put this event on the
    calendar. Only those carry the 'what changed' notice and notify the CCA on edit."""
    return e.proposal_id is None and e.creator.role != UserRole.admin


def _get_member_event(db: Session, user: User, event_id: int) -> CalendarEvent:
    event = db.get(CalendarEvent, event_id)
    # 404 rather than 403 for another CCA's event, so pending dates don't leak.
    if not event or event.committee_id not in user.committee_ids:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Event not found")
    return event


def _get_admin_event(db: Session, admin: User, event_id: int) -> CalendarEvent:
    if admin.role != UserRole.admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin access required")
    event = db.get(CalendarEvent, event_id)
    if not event:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Event not found")
    if not admin_can_access_committee(admin, event.committee):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Event is outside your portfolio")
    return event


@router.get("", response_model=list[CalendarEventOut])
def get_events(
    start: date | None = None,
    end: date | None = None,
    committee_id: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[CalendarEventOut]:
    today = date.today()
    time_min = start or (today.replace(day=1) - timedelta(days=31))
    time_max = end or (today.replace(day=1) + timedelta(days=62))

    query = db.query(CalendarEvent).filter(
        CalendarEvent.event_date >= time_min, CalendarEvent.event_date <= time_max
    )
    if committee_id is not None:
        query = query.filter(CalendarEvent.committee_id == committee_id)
    if user.role == UserRole.admin:
        query = query.join(CalendarEvent.committee).filter(admin_committee_filter(user))
    else:
        # Pending and sent-back dates are visible to their own CCA only.
        query = query.filter(
            or_(
                CalendarEvent.status == CalendarEventStatus.approved,
                CalendarEvent.committee_id.in_(user.committee_ids),
            )
        )

    return [_to_out(e, user) for e in query.order_by(CalendarEvent.event_date).all()]


@router.get("/blockouts", response_model=list[CalendarEventOut])
def list_blockouts(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[CalendarEventOut]:
    """Upcoming approved block-out dates for every committee — what the Calendar tab's
    "Block-out dates" button shows. Past block-outs are history, so they're left out,
    and a requested block-out doesn't count until an admin approves it."""
    query = db.query(CalendarEvent).filter(
        CalendarEvent.is_blockout.is_(True),
        CalendarEvent.status == CalendarEventStatus.approved,
        CalendarEvent.event_date >= date.today(),
    )
    if user.role == UserRole.admin:
        query = query.join(CalendarEvent.committee).filter(admin_committee_filter(user))
    return [_to_out(e, user) for e in query.order_by(CalendarEvent.event_date).all()]


@router.get("/pending", response_model=list[CalendarEventOut])
def list_pending(
    db: Session = Depends(get_db),
    admin: User = Depends(get_current_user),
) -> list[CalendarEventOut]:
    """Requests waiting for an admin, soonest date first, across all months — the
    "Awaiting approval" list on the Calendar tab."""
    if admin.role != UserRole.admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin access required")
    query = (
        db.query(CalendarEvent)
        .join(CalendarEvent.committee)
        .filter(CalendarEvent.status == CalendarEventStatus.pending, admin_committee_filter(admin))
    )
    return [_to_out(e, admin) for e in query.order_by(CalendarEvent.event_date).all()]


@router.post("", response_model=CalendarEventOut, status_code=status.HTTP_201_CREATED)
async def add_event(
    req: CalendarEventCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CalendarEventOut:
    if user.role == UserRole.admin:
        if req.committee_id is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "committee_id is required for admin-created events")
        committee_id = req.committee_id
    else:
        if not user.committee_ids:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "You are not assigned to a committee yet")
        committee_id = req.committee_id if req.committee_id in user.committee_ids else sorted(user.committee_ids)[0]

    committee = db.get(Committee, committee_id)
    if not committee:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Committee not found")
    if user.role == UserRole.admin and not admin_can_access_committee(user, committee):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Committee is outside your portfolio")

    is_request = user.role != UserRole.admin  # an admin's own events skip approval
    event = CalendarEvent(
        committee_id=committee.id,
        created_by=user.id,
        title=req.title,
        description=req.description,
        event_date=req.event_date,
        is_blockout=req.is_blockout,
        status=CalendarEventStatus.pending if is_request else CalendarEventStatus.approved,
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    if is_request:
        await notify_admins_calendar_request(committee.name, event.title, _fmt_date(event.event_date), event.is_blockout)
    return _to_out(event, user)


@router.patch("/{event_id}", response_model=CalendarEventOut)
async def update_event(
    event_id: int,
    req: CalendarEventUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CalendarEventOut:
    if user.role == UserRole.admin:
        event = _get_admin_event(db, user, event_id)
    else:
        event = _get_member_event(db, user, event_id)
        if event.status != CalendarEventStatus.sent_back:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only edit a date after an admin sends it back")

    before = _snapshot(event)
    if req.title is not None:
        event.title = req.title
    if req.description is not None:
        event.description = req.description
    if req.event_date is not None:
        event.event_date = req.event_date
    if req.is_blockout is not None:
        event.is_blockout = req.is_blockout
    after = _snapshot(event)

    changed_by_admin = user.role == UserRole.admin and before != after and _is_member_request(event)
    if user.role != UserRole.admin:
        # The CCA's own edit starts a fresh request, so the old notice no longer applies.
        event.original_values = None
    elif changed_by_admin:
        # Keep the first-submitted values across several admin edits, so the notice shows
        # the net change; drop it if the edits cancel out.
        base = event.original_values or before
        event.original_values = None if base == after else base
    db.commit()
    db.refresh(event)

    if changed_by_admin:
        lines = "\n".join(
            f"• {escape(c['field'])}: {escape(c['before'])} → <b>{escape(c['after'])}</b>" for c in _diff(before, after)
        )
        await notify_calendar_members(
            _committee_telegram_ids(db, event.committee_id),
            f"✏️ An admin edited your calendar request <b>{escape(event.title)}</b>:\n{lines}",
        )
    return _to_out(event, user)


@router.post("/{event_id}/approve", response_model=CalendarEventOut)
async def approve_event(
    event_id: int, db: Session = Depends(get_db), admin: User = Depends(get_current_user)
) -> CalendarEventOut:
    event = _get_admin_event(db, admin, event_id)
    if event.status == CalendarEventStatus.approved:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Already approved")
    event.status = CalendarEventStatus.approved
    event.review_note = None
    db.commit()
    db.refresh(event)
    await notify_calendar_members(
        _committee_telegram_ids(db, event.committee_id),
        f"✅ <b>{escape(event.title)}</b> on {escape(_fmt_date(event.event_date))} was approved and is now on the calendar.",
    )
    return _to_out(event, admin)


@router.post("/{event_id}/send-back", response_model=CalendarEventOut)
async def send_back_event(
    event_id: int,
    req: CalendarEventSendBack,
    db: Session = Depends(get_db),
    admin: User = Depends(get_current_user),
) -> CalendarEventOut:
    event = _get_admin_event(db, admin, event_id)
    if event.status == CalendarEventStatus.sent_back:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Already sent back")
    # A date that's no longer approved can't hold proposals: detach them and flag each.
    detached = unlink_event_proposals(db, event, "was sent back by an admin")
    detached_titles = [p.title for p in detached]
    event.status = CalendarEventStatus.sent_back
    event.review_note = (req.note or "").strip() or None
    db.commit()
    db.refresh(event)
    await _tell_admins_about_unlinked(_event_label(event), detached_titles, "was sent back")
    text = f"↩️ <b>{escape(event.title)}</b> was sent back"
    text += f": {escape(event.review_note)}" if event.review_note else "."
    await notify_calendar_members(
        _committee_telegram_ids(db, event.committee_id), text + " You can edit it and resubmit."
    )
    return _to_out(event, admin)


@router.post("/{event_id}/resubmit", response_model=CalendarEventOut)
async def resubmit_event(
    event_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> CalendarEventOut:
    event = _get_member_event(db, user, event_id)
    if event.status != CalendarEventStatus.sent_back:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Only a date that was sent back can be resubmitted")
    event.status = CalendarEventStatus.pending
    event.review_note = None
    db.commit()
    db.refresh(event)
    await notify_admins_calendar_request(
        event.committee.name, event.title, _fmt_date(event.event_date), event.is_blockout, resubmitted=True
    )
    return _to_out(event, user)


@router.post("/{event_id}/dismiss-changes", response_model=CalendarEventOut)
def dismiss_changes(
    event_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> CalendarEventOut:
    """A CCA member acknowledges the 'admin edited this' notice; it clears for the whole CCA."""
    event = _get_member_event(db, user, event_id)
    event.original_values = None
    db.commit()
    db.refresh(event)
    return _to_out(event, user)


@router.get("/{event_id}/linkable-proposals", response_model=list[LinkableProposalOut])
def linkable_proposals(
    event_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> list[LinkableProposalOut]:
    """The CCA's open proposals that could be planned on this approved date: the calendar
    side of linking. A proposal planned on another date is included (picking it moves it)."""
    if user.role == UserRole.admin:
        event = _get_admin_event(db, user, event_id)
    else:
        event = _get_member_event(db, user, event_id)
    if event.status != CalendarEventStatus.approved or event.linked_proposal is not None:
        return []  # one entry, one proposal: nothing to offer once it has one
    proposals = (
        db.query(Proposal)
        .filter(
            Proposal.committee_id == event.committee_id,
            Proposal.status.in_(LINKABLE_STATUSES if user.role == UserRole.admin else MEMBER_LINKABLE_STATUSES),
        )
        .order_by(Proposal.id.desc())
        .all()
    )
    return [LinkableProposalOut(id=p.id, title=p.title, status=p.status, event_date=p.event_date) for p in proposals]


async def _tell_admins_about_unlinked(event_label: str, proposal_titles: list[str], what: str) -> None:
    if not proposal_titles:
        return
    names = ", ".join(f"<b>{escape(t)}</b>" for t in proposal_titles)
    await notify_admins_calendar_link_broken(f"The planned date {event_label} {what}. Unlinked from: {names}.")


def _event_label(event: CalendarEvent) -> str:
    return f"<b>{escape(event.title)}</b> ({escape(_fmt_date(event.event_date))})"


@router.delete("/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_event(
    event_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    if user.role == UserRole.admin:
        event = _get_admin_event(db, user, event_id)
    else:
        event = _get_member_event(db, user, event_id)
        if event.status == CalendarEventStatus.approved:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an admin can delete an approved date")
    detached = unlink_event_proposals(db, event, "was deleted")
    detached_titles, label = [p.title for p in detached], _event_label(event)
    db.flush()  # the proposals must stop pointing at the row before it goes
    db.delete(event)
    db.commit()
    await _tell_admins_about_unlinked(label, detached_titles, "was deleted")


def _escape_ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")


@router.get("/feed.ics")
def calendar_feed(
    token: str | None = None,
    db: Session = Depends(get_db),
) -> Response:
    """Public iCalendar feed for subscribing from Google/Apple/Outlook calendar apps.

    No Telegram auth here — calendar apps can't send our custom header — so this is
    protected only by an optional shared token in the URL, same trust model as Google
    Calendar's own "secret address in iCal format" feature.
    """
    settings = get_settings()
    if settings.calendar_feed_token and token != settings.calendar_feed_token:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid or missing feed token")

    # Requests still waiting on an admin (or sent back) aren't public yet.
    events = (
        db.query(CalendarEvent)
        .filter(CalendarEvent.status == CalendarEventStatus.approved)
        .order_by(CalendarEvent.event_date)
        .all()
    )

    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Social Port Hub//EN", "CALSCALE:GREGORIAN"]
    now_stamp = date.today().strftime("%Y%m%dT000000Z")
    for e in events:
        start_str = e.event_date.strftime("%Y%m%d")
        end_str = (e.event_date + timedelta(days=1)).strftime("%Y%m%d")
        label = "BLOCKED: " if e.is_blockout else ""
        summary = _escape_ics_text(f"[{e.committee.name}] {label}{e.title}")
        lines += ["BEGIN:VEVENT", f"UID:{e.id}@socporthub", f"DTSTAMP:{now_stamp}"]
        lines += [f"DTSTART;VALUE=DATE:{start_str}", f"DTEND;VALUE=DATE:{end_str}", f"SUMMARY:{summary}"]
        if e.description:
            lines.append(f"DESCRIPTION:{_escape_ics_text(e.description)}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")

    return Response(content="\r\n".join(lines), media_type="text/calendar")
