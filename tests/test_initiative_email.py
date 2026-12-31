import pytest

from api.database import get_db
from api.main import app
from api.models import Committee
from tests.conftest import auth_header
from tests.test_phase4 import ADMIN, USER_A, _register_and_approve


@pytest.fixture()
def member(client):
    client.post("/api/auth/register", json={"email": "admin@example.com"}, headers=auth_header(ADMIN))
    _register_and_approve(client, USER_A, "a@example.com")
    db = next(app.dependency_overrides[get_db]())
    db.query(Committee).update({"rf_name": "Prof RF", "rf_email": "rf@example.com"})
    db.commit()
    return client


def _create(client, **extra):
    body = {
        "title": "Plant Corner", "category": "initiative", "event_date": "2027-02-01",
        "blast_message": "Come along", "doc_link": "https://docs.google.com/document/d/x/edit",
    } | extra
    return client.post("/api/proposals", json=body, headers=auth_header(USER_A))


def test_initiative_requires_doc_link(member):
    res = _create(member, doc_link=None)
    assert res.status_code == 400
    assert "link" in res.json()["detail"]


def test_initiative_cannot_skip_email_workflow(member):
    proposal = _create(member).json()
    res = member.patch(f"/api/proposals/{proposal['id']}", json={"status": "finished"}, headers=auth_header(ADMIN))
    assert res.status_code == 400
    assert res.json()["detail"] == "Initiative proposals must be approved through the email workflow"
    draft = member.get(f"/api/email/preview/{proposal['id']}", headers=auth_header(ADMIN)).json()
    assert "Initiative Proposal" in draft["subject"]
    assert "Your initiative proposal" in draft["body"]
    assert "To: rf@example.com, karyne@nus.edu.sg" in draft["body"]
