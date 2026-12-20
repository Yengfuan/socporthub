from tests.conftest import auth_header
from tests.test_phase3 import ADMIN, USER_A, _approve_user, register


def test_a_half_filled_draft_saves_but_cannot_be_submitted_for_review(client):
    register(client, ADMIN, "admin@example.com")
    _approve_user(client, USER_A, "a@example.com", committee_index=0)
    created = client.post(
        "/api/proposals",
        json={"title": "Movie Night", "category": "event", "event_date": "2030-06-12", "save_draft": True},
        headers=auth_header(USER_A),
    )
    assert created.status_code == 201, created.text
    pid = created.json()["id"]

    # Saving an edit with everything optional left empty is fine: it is work in progress.
    saved = client.patch(
        f"/api/proposals/{pid}",
        json={"title": "Movie Night v2", "description": None, "event_date": None, "event_time": None,
              "doc_link": None, "blast_message": None},
        headers=auth_header(USER_A),
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["title"] == "Movie Night v2" and saved.json()["event_date"] is None

    # The requirements bite when it is submitted for review.
    submitted = client.patch(f"/api/proposals/{pid}", json={"status": "in_review"}, headers=auth_header(USER_A))
    assert submitted.status_code == 400
