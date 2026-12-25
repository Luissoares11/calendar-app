import os
import tempfile
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

test_db = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
os.environ["DATABASE_PATH"] = test_db.name

from app.database import init_db, _conn
from app.features import subscriptions as subs
from app.features.calendar import delete_event, edit_event
from server.auth import CALENDAR_API_TOKEN
from server.main import app

AUTH = {"Authorization": f"Bearer {CALENDAR_API_TOKEN}"}


def utc_in(days: int) -> datetime:
    return (datetime.now(timezone.utc) + timedelta(days=days)).replace(second=0, microsecond=0)


def make_ics(events: list[tuple[str, str, datetime, str]]) -> bytes:
    """Build a calendar with (uid, summary, start_utc, status) events."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Test//Calendar//EN"]
    for uid, summary, start, status in events:
        end = start + timedelta(hours=2)
        lines += [
            "BEGIN:VEVENT",
            f"UID:{uid}",
            f"DTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}",
            f"DTEND:{end.strftime('%Y%m%dT%H%M%SZ')}",
            f"SUMMARY:{summary}",
            "LOCATION:Room 4",
            "DESCRIPTION:Bring the notes",
            f"STATUS:{status}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines).encode()


def events_titled(title: str) -> list[dict]:
    with _conn() as con:
        return [dict(r) for r in con.execute("SELECT * FROM events WHERE title = ?", (title,))]


@pytest.fixture(autouse=True)
def clean_db():
    init_db()
    yield
    with _conn() as con:
        con.execute("DELETE FROM events")


@pytest.fixture
def client():
    return TestClient(app)


class TestFileImport:
    def test_keeps_title_and_details_as_they_are_in_the_file(self):
        result = subs.import_events_file(make_ics([("e1@test", "Dentist appointment", utc_in(3), "CONFIRMED")]))

        assert result["created"] == 1
        event = events_titled("Dentist appointment")[0]
        assert event["type"] == "other"
        assert event["notes"] == "Room 4\nBring the notes"
        assert event["subscription_id"] is None and event["external_uid"] is None

    def test_imported_events_are_regular_editable_events(self):
        subs.import_events_file(make_ics([("e1@test", "Dentist appointment", utc_in(3), "CONFIRMED")]))

        assert edit_event("Dentist appointment", new_title="Dentist moved")["success"] is True
        assert delete_event("Dentist moved")["success"] is True
        assert events_titled("Dentist moved") == []

    def test_adding_the_same_file_twice_adds_nothing_new(self):
        body = make_ics([("e1@test", "Dentist appointment", utc_in(3), "CONFIRMED")])
        subs.import_events_file(body)
        result = subs.import_events_file(body)

        assert result["created"] == 0 and result["skipped"] == 1
        assert len(events_titled("Dentist appointment")) == 1

    def test_cancelled_events_are_skipped(self):
        result = subs.import_events_file(make_ics([("e1@test", "Cancelled thing", utc_in(3), "CANCELLED")]))

        assert result["created"] == 0
        assert events_titled("Cancelled thing") == []

    def test_past_events_are_kept(self):
        subs.import_events_file(make_ics([("old@test", "Last month's meeting", utc_in(-30), "CONFIRMED")]))

        assert len(events_titled("Last month's meeting")) == 1

    def test_endpoint_imports_and_rejects_bad_files(self, client):
        ok = client.post(
            "/events/import-file",
            files={"file": ("cal.ics", make_ics([("e1@test", "Dentist appointment", utc_in(3), "CONFIRMED")]), "text/calendar")},
            headers=AUTH,
        )
        assert ok.status_code == 200
        assert ok.json()["created"] == 1

        bad = client.post(
            "/events/import-file",
            files={"file": ("notes.ics", b"<html>not a calendar</html>", "text/calendar")},
            headers=AUTH,
        )
        assert bad.status_code == 400

    def test_endpoint_requires_auth(self, client):
        response = client.post(
            "/events/import-file",
            files={"file": ("cal.ics", make_ics([]), "text/calendar")},
        )
        assert response.status_code == 401
