import pytest

from tests.conftest import auth_header
from tests.test_phase3 import ADMIN, USER_A, _approve_user, register

USER_A2 = 1003  # a second member of USER_A's CCA
USER_B = 1002  # a member of a different CCA
DATE = "2030-05-10"


@pytest.fixture
def sent(monkeypatch):
    """Captures Telegram sends instead of calling the API; admins are fixed to ADMIN."""
    messages: list[tuple[int, str]] = []

    async def fake_send(chat_id, text, *args, **kwargs):
        messages.append((chat_id, text))

    monkeypatch.setattr("bot.notifications.send_message", fake_send)
    monkeypatch.setattr("bot.notifications._admin_ids", lambda portfolio=None: {ADMIN})
    return messages


def _setup(client):
    register(client, ADMIN, "admin@example.com")
    _approve_user(client, USER_A, "a@example.com", committee_index=0)
    _approve_user(client, USER_A2, "a2@example.com", committee_index=0)
    _approve_user(client, USER_B, "b@example.com", committee_index=1)


def _request(client, telegram_id=USER_A, **overrides):
    body = {"title": "Hall Dinner", "event_date": DATE, **overrides}
    resp = client.post("/api/calendar", json=body, headers=auth_header(telegram_id))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _titles(client, telegram_id):
    resp = client.get("/api/calendar?start=2030-05-01&end=2030-05-31", headers=auth_header(telegram_id))
    return [e["title"] for e in resp.json()]


def test_member_request_is_pending_and_visible_only_to_its_cca_and_admins(client, sent):
    _setup(client)
    sent.clear()  # drop the registration messages from setup
    event = _request(client)
    assert event["status"] == "pending"
    assert _titles(client, USER_A) == ["Hall Dinner"]
    assert _titles(client, USER_A2) == ["Hall Dinner"]
    assert _titles(client, ADMIN) == ["Hall Dinner"]
    assert _titles(client, USER_B) == []
    # Not public either: the iCal feed only carries approved dates.
    assert "Hall Dinner" not in client.get("/api/calendar/feed.ics").text
    # Another CCA can't act on it, and gets a 404 rather than a hint that it exists.
    assert client.post(f"/api/calendar/{event['id']}/dismiss-changes", headers=auth_header(USER_B)).status_code == 404


def test_admin_created_events_skip_approval(client, sent):
    _setup(client)
    sent.clear()  # drop the registration messages from setup
    committees = client.get("/api/committees", headers=auth_header(ADMIN)).json()
    resp = client.post(
        "/api/calendar",
        json={"title": "Orientation", "event_date": DATE, "committee_id": committees[0]["id"]},
        headers=auth_header(ADMIN),
    )
    assert resp.json()["status"] == "approved"
    assert _titles(client, USER_B) == ["Orientation"]
    assert sent == []  # no request to approve, so nobody is messaged


def test_request_notifies_admins_then_approval_notifies_the_cca_and_shows_to_everyone(client, sent):
    _setup(client)
    sent.clear()  # drop the registration messages from setup
    event = _request(client)
    assert [chat for chat, _ in sent] == [ADMIN]
    assert "Hall Dinner" in sent[0][1]

    sent.clear()
    approved = client.post(f"/api/calendar/{event['id']}/approve", headers=auth_header(ADMIN))
    assert approved.json()["status"] == "approved"
    assert sorted(chat for chat, _ in sent) == sorted([USER_A, USER_A2])
    assert _titles(client, USER_B) == ["Hall Dinner"]
    assert "Hall Dinner" in client.get("/api/calendar/feed.ics").text
    # Approving twice is refused rather than re-notifying.
    assert client.post(f"/api/calendar/{event['id']}/approve", headers=auth_header(ADMIN)).status_code == 400


def test_only_admin_can_approve_or_send_back(client, sent):
    _setup(client)
    sent.clear()  # drop the registration messages from setup
    event = _request(client)
    for path in ("approve", "send-back"):
        resp = client.post(f"/api/calendar/{event['id']}/{path}", json={}, headers=auth_header(USER_A))
        assert resp.status_code == 403


def test_member_cannot_edit_until_sent_back_then_resubmits(client, sent):
    _setup(client)
    sent.clear()  # drop the registration messages from setup
    event = _request(client)
    url = f"/api/calendar/{event['id']}"
    assert client.patch(url, json={"title": "Changed"}, headers=auth_header(USER_A)).status_code == 403
    assert client.post(f"{url}/resubmit", headers=auth_header(USER_A)).status_code == 400

    sent.clear()
    back = client.post(f"{url}/send-back", json={"note": "Pick another day"}, headers=auth_header(ADMIN))
    assert back.json()["status"] == "sent_back" and back.json()["review_note"] == "Pick another day"
    assert sorted(chat for chat, _ in sent) == sorted([USER_A, USER_A2])
    assert "Pick another day" in sent[0][1]
    assert _titles(client, USER_B) == []  # still hidden from other CCAs

    # Any member of the CCA can now fix it and resubmit; the other CCA still can't.
    assert client.patch(url, json={"event_date": "2030-05-12"}, headers=auth_header(USER_B)).status_code == 404
    assert client.patch(url, json={"event_date": "2030-05-12"}, headers=auth_header(USER_A2)).status_code == 200
    sent.clear()
    again = client.post(f"{url}/resubmit", headers=auth_header(USER_A2)).json()
    assert again["status"] == "pending" and again["review_note"] is None
    assert [chat for chat, _ in sent] == [ADMIN]
    assert "resubmitted" in sent[0][1]


def test_admin_edit_shows_the_net_change_until_dismissed(client, sent):
    _setup(client)
    sent.clear()  # drop the registration messages from setup
    event = _request(client, description=None)
    url = f"/api/calendar/{event['id']}"
    client.post(f"{url}/approve", headers=auth_header(ADMIN))

    sent.clear()
    client.patch(url, json={"event_date": "2030-05-17"}, headers=auth_header(ADMIN))
    client.patch(url, json={"title": "Hall Dinner 2030", "is_blockout": True}, headers=auth_header(ADMIN))
    assert sorted(chat for chat, _ in sent) == sorted([USER_A, USER_A2] * 2)  # both edits notify the CCA

    seen = client.get("/api/calendar?start=2030-05-01&end=2030-05-31", headers=auth_header(USER_A)).json()[0]
    changes = {c["field"]: (c["before"], c["after"]) for c in seen["changes"]}
    assert changes == {
        "Title": ("Hall Dinner", "Hall Dinner 2030"),
        "Date": ("10 May 2030", "17 May 2030"),
        "Block-out": ("off", "on"),
    }
    # The admin and other CCAs don't see the notice.
    admin_view = client.get("/api/calendar?start=2030-05-01&end=2030-05-31", headers=auth_header(ADMIN)).json()[0]
    assert admin_view["changes"] == []

    # One member dismissing clears it for the whole CCA.
    assert client.post(f"{url}/dismiss-changes", headers=auth_header(USER_A)).json()["changes"] == []
    other = client.get("/api/calendar?start=2030-05-01&end=2030-05-31", headers=auth_header(USER_A2)).json()[0]
    assert other["changes"] == []


def test_admin_edits_that_cancel_out_leave_no_notice(client, sent):
    _setup(client)
    sent.clear()  # drop the registration messages from setup
    event = _request(client)
    url = f"/api/calendar/{event['id']}"
    client.patch(url, json={"event_date": "2030-05-17"}, headers=auth_header(ADMIN))
    client.patch(url, json={"event_date": DATE}, headers=auth_header(ADMIN))
    seen = client.get("/api/calendar?start=2030-05-01&end=2030-05-31", headers=auth_header(USER_A)).json()[0]
    assert seen["changes"] == []


def test_editing_an_admin_created_event_does_not_message_anyone(client, sent):
    _setup(client)
    sent.clear()  # drop the registration messages from setup
    committees = client.get("/api/committees", headers=auth_header(ADMIN)).json()
    event_id = client.post(
        "/api/calendar",
        json={"title": "Orientation", "event_date": DATE, "committee_id": committees[0]["id"]},
        headers=auth_header(ADMIN),
    ).json()["id"]
    client.patch(f"/api/calendar/{event_id}", json={"title": "Orientation Week"}, headers=auth_header(ADMIN))
    assert sent == []
    seen = client.get("/api/calendar?start=2030-05-01&end=2030-05-31", headers=auth_header(USER_A)).json()[0]
    assert seen["changes"] == []


def test_member_can_delete_a_pending_request_but_not_an_approved_date(client, sent):
    _setup(client)
    sent.clear()  # drop the registration messages from setup
    event = _request(client)
    assert client.delete(f"/api/calendar/{event['id']}", headers=auth_header(USER_B)).status_code == 404
    assert client.delete(f"/api/calendar/{event['id']}", headers=auth_header(USER_A2)).status_code == 204

    event = _request(client)
    client.post(f"/api/calendar/{event['id']}/approve", headers=auth_header(ADMIN))
    assert client.delete(f"/api/calendar/{event['id']}", headers=auth_header(USER_A)).status_code == 403
    assert client.delete(f"/api/calendar/{event['id']}", headers=auth_header(ADMIN)).status_code == 204


def test_admin_can_send_an_approved_date_back(client, sent):
    _setup(client)
    sent.clear()  # drop the registration messages from setup
    event = _request(client)
    client.post(f"/api/calendar/{event['id']}/approve", headers=auth_header(ADMIN))
    back = client.post(f"/api/calendar/{event['id']}/send-back", json={}, headers=auth_header(ADMIN))
    assert back.json()["status"] == "sent_back"
    assert _titles(client, USER_B) == []
    assert "Hall Dinner" not in client.get("/api/calendar/feed.ics").text


def test_pending_list_is_admin_only_and_holds_only_waiting_requests(client, sent):
    _setup(client)
    waiting = _request(client, title="Waiting")
    approved = _request(client, title="Approved")
    client.post(f"/api/calendar/{approved['id']}/approve", headers=auth_header(ADMIN))
    assert client.get("/api/calendar/pending", headers=auth_header(USER_A)).status_code == 403
    listed = client.get("/api/calendar/pending", headers=auth_header(ADMIN)).json()
    assert [e["id"] for e in listed] == [waiting["id"]]
