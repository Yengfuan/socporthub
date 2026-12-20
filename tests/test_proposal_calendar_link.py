import pytest

from api.database import get_db
from api.main import app
from api.models import Proposal, ProposalStatus
from tests.conftest import auth_header
from tests.test_phase3 import ADMIN, USER_A, _approve_user, register

USER_A2 = 1003  # second member of USER_A's CCA (Block 2)
USER_B = 1002  # member of another CCA (Soccom)
PLANNED = "2030-06-12"
OTHER_DAY = "2030-06-15"


@pytest.fixture
def sent(monkeypatch):
    messages: list[tuple[int, str]] = []

    async def fake_send(chat_id, text, *args, **kwargs):
        messages.append((chat_id, text))

    monkeypatch.setattr("bot.notifications.send_message", fake_send)
    monkeypatch.setattr("bot.notifications._admin_ids", lambda portfolio=None: {ADMIN})
    return messages


@pytest.fixture
def world(client, sent):
    register(client, ADMIN, "admin@example.com")
    _approve_user(client, USER_A, "a@example.com", committee_index=0)
    _approve_user(client, USER_A2, "a2@example.com", committee_index=0)
    _approve_user(client, USER_B, "b@example.com", committee_index=1)
    committees = client.get("/api/committees", headers=auth_header(ADMIN)).json()
    sent.clear()
    return {"block2": committees[0]["id"], "soccom": committees[1]["id"]}


def _date(client, committee_id, title="Hall Dinner", day=PLANNED, blockout=False):
    resp = client.post(
        "/api/calendar",
        json={"title": title, "event_date": day, "committee_id": committee_id, "is_blockout": blockout},
        headers=auth_header(ADMIN),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _proposal(client, telegram_id=USER_A, title="Dinner", day=PLANNED):
    resp = client.post(
        "/api/proposals",
        json={"title": title, "event_date": day, "save_draft": True},
        headers=auth_header(telegram_id),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _link(client, proposal_id, event_id, telegram_id=USER_A):
    return client.post(
        f"/api/proposals/{proposal_id}/calendar-link",
        json={"calendar_event_id": event_id},
        headers=auth_header(telegram_id),
    )


def _get(client, proposal_id, telegram_id=USER_A):
    return client.get(f"/api/proposals/{proposal_id}", headers=auth_header(telegram_id)).json()


def _set_status(proposal_id, status):
    db = next(app.dependency_overrides[get_db]())
    db.get(Proposal, proposal_id).status = status
    db.commit()


def test_linking_moves_the_proposal_onto_the_planned_date(client, world):
    event = _date(client, world["block2"])
    pid = _proposal(client, day=OTHER_DAY)
    resp = _link(client, pid, event)
    assert resp.status_code == 200
    body = resp.json()
    assert body["calendar_event_id"] == event and body["event_date"] == PLANNED
    assert body["calendar_event_title"] == "Hall Dinner" and body["date_mismatch"] is None


def test_only_approved_dates_of_the_same_cca_can_be_linked(client, world):
    pid = _proposal(client)
    other_cca = _date(client, world["soccom"])
    assert _link(client, pid, other_cca).status_code == 400
    # A member's own request is pending until approved, so it can't be picked.
    pending = client.post(
        "/api/calendar", json={"title": "Draft plan", "event_date": PLANNED}, headers=auth_header(USER_A)
    ).json()
    assert pending["status"] == "pending"
    assert _link(client, pid, pending["id"]).status_code == 400
    listed = client.get(f"/api/proposals/{pid}/linkable-dates", headers=auth_header(USER_A)).json()
    assert [d["title"] for d in listed] == []
    client.post(f"/api/calendar/{pending['id']}/approve", headers=auth_header(ADMIN))
    listed = client.get(f"/api/proposals/{pid}/linkable-dates", headers=auth_header(USER_A)).json()
    assert [d["title"] for d in listed] == ["Draft plan"]


def test_another_cca_cannot_link_or_list(client, world):
    event = _date(client, world["block2"])
    pid = _proposal(client)
    assert _link(client, pid, event, telegram_id=USER_B).status_code == 404
    assert client.get(f"/api/proposals/{pid}/linkable-dates", headers=auth_header(USER_B)).status_code == 404
    # Any member of the proposal's CCA can, and so can an admin.
    assert _link(client, pid, event, telegram_id=USER_A2).status_code == 200
    assert _link(client, pid, event, telegram_id=ADMIN).status_code == 200


def test_picker_marks_dates_that_fall_on_another_ccas_blockout_and_allows_own_blockouts(client, world):
    _date(client, world["soccom"], title="Night Cycling", day=PLANNED, blockout=True)
    mine = _date(client, world["block2"], title="Dinner", day=PLANNED)
    own_block = _date(client, world["block2"], title="Our block-out", day=OTHER_DAY, blockout=True)
    pid = _proposal(client)
    listed = {d["title"]: d for d in client.get(f"/api/proposals/{pid}/linkable-dates", headers=auth_header(USER_A)).json()}
    assert "Soccom" in listed["Dinner"]["clash"] and "Night Cycling" in listed["Dinner"]["clash"]
    assert listed["Our block-out"]["clash"] is None and listed["Our block-out"]["is_blockout"] is True
    assert _link(client, pid, own_block).status_code == 200
    assert mine  # linking to a clashing date is still allowed; the proposal shows the warning


def test_one_entry_holds_one_proposal_but_a_day_can_have_several_entries(client, world):
    event = _date(client, world["block2"], title="Hall Dinner")
    second_entry_same_day = _date(client, world["block2"], title="Games Night")
    p1, p2 = _proposal(client, title="One"), _proposal(client, title="Two")
    assert _link(client, p1, event).status_code == 200
    # The entry is taken: refused, and not offered in the picker either.
    refused = _link(client, p2, event)
    assert refused.status_code == 400 and '"One"' in refused.json()["detail"]
    offered = [d["title"] for d in client.get(f"/api/proposals/{p2}/linkable-dates", headers=auth_header(USER_A)).json()]
    assert offered == ["Games Night"]
    # Another entry on the same day takes the second proposal.
    assert _link(client, p2, second_entry_same_day).status_code == 200
    assert _get(client, p1)["event_date"] == _get(client, p2)["event_date"] == PLANNED
    # Re-linking the same pair, or moving a proposal off an entry, frees that entry again.
    assert _link(client, p1, event).status_code == 200
    client.delete(f"/api/proposals/{p1}/calendar-link", headers=auth_header(USER_A))
    assert _link(client, p2, event).status_code == 200


def test_calendar_shows_the_linked_proposal_only_to_its_cca_and_admins(client, world):
    event = _date(client, world["block2"])
    pid = _proposal(client, title="One")
    _link(client, pid, event)
    window = "/api/calendar?start=2030-06-01&end=2030-06-30"
    assert client.get(window, headers=auth_header(USER_A)).json()[0]["linked_proposal"]["title"] == "One"
    assert client.get(window, headers=auth_header(ADMIN)).json()[0]["linked_proposal"]["id"] == pid
    assert client.get(window, headers=auth_header(USER_B)).json()[0]["linked_proposal"] is None


def test_calendar_side_lists_the_ccas_open_proposals_until_the_entry_is_taken(client, world):
    event = _date(client, world["block2"])
    elsewhere = _date(client, world["block2"], title="Other date", day=OTHER_DAY)
    p1 = _proposal(client, title="Open one")
    p2 = _proposal(client, title="Planned elsewhere")
    _link(client, p2, elsewhere)
    soccom_proposal = _proposal(client, telegram_id=USER_B, title="Soccom's")
    assert soccom_proposal
    listed = client.get(f"/api/calendar/{event}/linkable-proposals", headers=auth_header(USER_A)).json()
    assert sorted(p["title"] for p in listed) == ["Open one", "Planned elsewhere"]
    assert client.get(f"/api/calendar/{event}/linkable-proposals", headers=auth_header(USER_B)).status_code == 404
    _link(client, p1, event)
    assert client.get(f"/api/calendar/{event}/linkable-proposals", headers=auth_header(USER_A)).json() == []


def test_mismatch_is_flagged_when_either_date_moves_and_clears_when_they_agree(client, world):
    event = _date(client, world["block2"])
    pid = _proposal(client)
    _link(client, pid, event)
    assert _get(client, pid)["date_mismatch"] is None

    client.patch(f"/api/proposals/{pid}", json={"event_date": OTHER_DAY}, headers=auth_header(USER_A))
    flagged = _get(client, pid)
    assert "15 Jun 2030" in flagged["date_mismatch"] and "12 Jun 2030" in flagged["date_mismatch"]
    assert flagged["calendar_event_id"] == event  # flagged, not unlinked

    client.patch(f"/api/proposals/{pid}", json={"event_date": PLANNED}, headers=auth_header(USER_A))
    assert _get(client, pid)["date_mismatch"] is None

    # An admin moving the calendar date flags it from the other side, without unlinking.
    client.patch(f"/api/calendar/{event}", json={"event_date": OTHER_DAY}, headers=auth_header(ADMIN))
    after = _get(client, pid)
    assert after["date_mismatch"] and after["calendar_event_id"] == event


def test_sending_a_date_back_unlinks_flags_and_messages_the_admins(client, world, sent):
    event = _date(client, world["block2"])
    p1 = _proposal(client, title="One")
    _link(client, p1, event)
    sent.clear()
    client.post(f"/api/calendar/{event}/send-back", json={"note": "clash"}, headers=auth_header(ADMIN))
    body = _get(client, p1)
    assert body["calendar_event_id"] is None
    assert "sent back" in body["calendar_link_notice"] and "Hall Dinner" in body["calendar_link_notice"]
    admin_messages = [text for chat, text in sent if chat == ADMIN]
    assert len(admin_messages) == 1 and "One" in admin_messages[0]

    # A member clears the notice with the same call that unlinks.
    assert client.delete(f"/api/proposals/{p1}/calendar-link", headers=auth_header(USER_A2)).json()["calendar_link_notice"] is None
    assert _get(client, p1)["calendar_link_notice"] is None


def test_deleting_a_date_unlinks_its_proposals(client, world, sent):
    event = _date(client, world["block2"])
    pid = _proposal(client)
    _link(client, pid, event)
    sent.clear()
    assert client.delete(f"/api/calendar/{event}", headers=auth_header(ADMIN)).status_code == 204
    body = _get(client, pid)
    assert body["calendar_event_id"] is None and "deleted" in body["calendar_link_notice"]
    assert body["event_date"] == PLANNED  # the proposal keeps its own date
    assert len([1 for chat, _ in sent if chat == ADMIN]) == 1


def test_linking_again_clears_the_notice(client, world):
    event = _date(client, world["block2"])
    pid = _proposal(client)
    _link(client, pid, event)
    client.post(f"/api/calendar/{event}/send-back", json={}, headers=auth_header(ADMIN))
    assert _get(client, pid)["calendar_link_notice"]
    client.post(f"/api/calendar/{event}/approve", headers=auth_header(ADMIN))
    assert _link(client, pid, event).json()["calendar_link_notice"] is None


def test_finished_proposals_cannot_be_linked(client, world):
    event = _date(client, world["block2"])
    pid = _proposal(client)
    _set_status(pid, ProposalStatus.finished)
    assert _link(client, pid, event).status_code == 403  # a member is past the stage where they may change it
    assert _link(client, pid, event, telegram_id=ADMIN).status_code == 400  # and it's closed to admins too
    assert client.get(f"/api/proposals/{pid}/linkable-dates", headers=auth_header(USER_A)).json() == []


def _finish(client, pid):
    _set_status(pid, ProposalStatus.submitted)
    resp = client.patch(f"/api/proposals/{pid}", json={"status": "finished"}, headers=auth_header(ADMIN))
    assert resp.status_code == 200, resp.text
    return resp.json()


def _dated_entries(client, day):
    resp = client.get(f"/api/calendar?start={day}&end={day}", headers=auth_header(ADMIN))
    return resp.json()


def test_finishing_on_the_planned_day_reuses_the_date(client, world, sent):
    event = _date(client, world["block2"])
    pid = _proposal(client)
    _link(client, pid, event)
    sent.clear()
    body = _finish(client, pid)
    assert [e["id"] for e in _dated_entries(client, PLANNED)] == [event]  # no duplicate entry
    assert body["calendar_event_id"] == event and body["calendar_link_notice"] is None
    assert not [1 for chat, _ in sent if chat == ADMIN]


def test_finishing_on_another_day_creates_the_entry_unlinks_and_tells_the_admins(client, world, sent):
    event = _date(client, world["block2"])
    pid = _proposal(client)
    _link(client, pid, event)
    client.patch(f"/api/proposals/{pid}", json={"event_date": OTHER_DAY}, headers=auth_header(USER_A))
    sent.clear()
    body = _finish(client, pid)
    assert [e["title"] for e in _dated_entries(client, OTHER_DAY)] == ["Dinner"]  # real date gets an entry
    assert [e["id"] for e in _dated_entries(client, PLANNED)] == [event]  # planned date is left for the admin
    assert body["calendar_event_id"] is None and "planned for" in body["calendar_link_notice"]
    admin_messages = [text for chat, text in sent if chat == ADMIN]
    assert len(admin_messages) == 1 and "Hall Dinner" in admin_messages[0]


def test_finishing_without_a_link_still_creates_the_entry(client, world):
    pid = _proposal(client)
    _finish(client, pid)
    assert [e["title"] for e in _dated_entries(client, PLANNED)] == ["Dinner"]


def test_deleting_a_proposal_unlinks_others_planned_on_the_entry_it_created(client, world):
    creator = _proposal(client, title="Creator")
    _finish(client, creator)
    created_entry = _dated_entries(client, PLANNED)[0]["id"]
    other = _proposal(client, title="Other", day=OTHER_DAY)
    assert _link(client, other, created_entry).status_code == 200
    assert client.delete(f"/api/proposals/{creator}", headers=auth_header(ADMIN)).status_code == 204
    body = _get(client, other)
    assert body["calendar_event_id"] is None and "removed" in body["calendar_link_notice"]


def test_members_cannot_change_the_planned_date_once_the_proposal_is_in_review(client, world):
    event = _date(client, world["block2"])
    other = _date(client, world["block2"], title="Another date", day=OTHER_DAY)
    pid = _proposal(client)
    _link(client, pid, event)
    _set_status(pid, ProposalStatus.in_review)

    # A member can't move it (that would change a date they can't edit), nor unlink it.
    assert _link(client, pid, other).status_code == 403
    assert client.delete(f"/api/proposals/{pid}/calendar-link", headers=auth_header(USER_A)).status_code == 403
    assert client.get(f"/api/proposals/{pid}/linkable-dates", headers=auth_header(USER_A)).json() == []
    body = _get(client, pid)
    assert body["calendar_event_id"] == event and body["event_date"] == PLANNED  # nothing changed

    # Admins still can, at any open stage.
    offered = client.get(f"/api/proposals/{pid}/linkable-dates", headers=auth_header(ADMIN)).json()
    assert sorted(d["title"] for d in offered) == ["Another date", "Hall Dinner"]
    assert _link(client, pid, other, telegram_id=ADMIN).status_code == 200
    assert client.delete(f"/api/proposals/{pid}/calendar-link", headers=auth_header(ADMIN)).status_code == 200


def test_calendar_side_offers_members_only_editable_proposals_but_admins_all_open_ones(client, world):
    event = _date(client, world["block2"])
    draft = _proposal(client, title="Draft one")
    in_review = _proposal(client, title="In review one")
    _set_status(in_review, ProposalStatus.in_review)
    member = client.get(f"/api/calendar/{event}/linkable-proposals", headers=auth_header(USER_A)).json()
    admin = client.get(f"/api/calendar/{event}/linkable-proposals", headers=auth_header(ADMIN)).json()
    assert [p["id"] for p in member] == [draft]
    assert sorted(p["id"] for p in admin) == sorted([draft, in_review])


def test_a_member_can_still_dismiss_a_leftover_notice_after_the_proposal_has_moved_on(client, world):
    event = _date(client, world["block2"])
    pid = _proposal(client, day=OTHER_DAY)
    _link(client, pid, event)
    client.patch(f"/api/proposals/{pid}", json={"event_date": OTHER_DAY}, headers=auth_header(USER_A))
    _finish(client, pid)  # finished on another day: unlinked with a notice
    assert _get(client, pid)["calendar_link_notice"]
    cleared = client.delete(f"/api/proposals/{pid}/calendar-link", headers=auth_header(USER_A))
    assert cleared.status_code == 200 and cleared.json()["calendar_link_notice"] is None
