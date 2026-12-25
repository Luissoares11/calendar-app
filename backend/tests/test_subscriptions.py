import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

test_db = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
os.environ["DATABASE_PATH"] = test_db.name

from app.database import init_db, _conn
from app.features import subscriptions as subs
from app.features.calendar import delete_event, edit_event, list_events
from app.utils import TIMEZONE
from server.main import app

FIXTURE = Path(__file__).parent / "fixtures" / "vlr_3207.ics"
FEED_URL = "https://www.vlr.gg/event/ical/3207"
AUTH = {"Authorization": "Bearer default-token"}


# ── helpers ───────────────────────────────────────────────────

def utc_in(days: int, hours: int = 0) -> datetime:
    """A UTC time `days` from now, so 'future' stays future."""
    return (datetime.now(timezone.utc) + timedelta(days=days, hours=hours)).replace(second=0, microsecond=0)


def make_feed(matches: list[tuple[str, str, datetime, str]], calname: str = "VCT Test - VLR.gg") -> bytes:
    """Build a feed like VLR's. Each match is (uid, summary, start_utc, status)."""
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//VLR.gg//Event Calendar//EN",
        f"X-WR-CALNAME:{calname}",
    ]
    for uid, summary, start, status in matches:
        end = start + timedelta(hours=2)
        lines += [
            "BEGIN:VEVENT",
            f"UID:{uid}",
            f"DTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}",
            f"DTEND:{end.strftime('%Y%m%dT%H%M%SZ')}",
            f"SUMMARY:{summary}",
            f"URL:https://www.vlr.gg/{uid}",
            f"STATUS:{status}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines).encode()


def fixture_in_future() -> bytes:
    """The sample feed with its match moved to three days from now, so it is not pruned as a week old."""
    start = utc_in(3)
    end = start + timedelta(hours=2)
    body = FIXTURE.read_bytes()
    body = body.replace(b"DTSTART:20261209T060000Z", b"DTSTART:" + start.strftime("%Y%m%dT%H%M%SZ").encode())
    body = body.replace(b"DTEND:20261209T080000Z", b"DTEND:" + end.strftime("%Y%m%dT%H%M%SZ").encode())
    return body


def imported_events(sub_id: int) -> dict:
    with _conn() as con:
        rows = con.execute(
            "SELECT id, external_uid, title, type, start_time, end_time, notes FROM events WHERE subscription_id = ?",
            (sub_id,),
        ).fetchall()
    return {row["external_uid"]: dict(row) for row in rows}


def subscribe(monkeypatch, body: bytes, url: str = FEED_URL) -> int:
    """Create a subscription with `body` as the feed. Returns its id."""
    monkeypatch.setattr(subs, "_fetch", lambda _url: body)
    result = subs.create_subscription(url)
    return result["subscription"]["id"]


@pytest.fixture(autouse=True)
def clean_db():
    init_db()
    yield
    with _conn() as con:
        con.execute("DELETE FROM events")
        con.execute("DELETE FROM subscriptions")


# ── parsing ───────────────────────────────────────────────────

class TestParseFeed:
    def test_folded_lines_are_unwrapped(self):
        feed = subs.parse_feed(FIXTURE.read_bytes())
        event = feed["events"][0]

        assert event["uid"] == "match-123241@VLR.gg"
        assert event["title"] == "Fancy United Esports vs. Jade Lions"
        assert event["notes"] == (
            "Upper Semifinal · VCT 2027: Pacific Kickoff - SEA Qualifier Playoffs\n"
            "https://www.vlr.gg/798088/fancy-united-esports-vs-jade-lions-vct-2027-pacific-kickoff-sea-qualifier-playoffs-ubsf"
        )
        assert feed["name"] == "VCT 2027: Pacific Kickoff - SEA Qualifier Playoffs - VLR.gg"

    def test_winter_utc_converts_to_lisbon(self):
        # December: Lisbon is UTC+0, so 06:00Z stays 06:00
        event = subs.parse_feed(FIXTURE.read_bytes())["events"][0]
        assert event["start"] == "2026-12-09T06:00:00+00:00"
        assert event["end"] == "2026-12-09T08:00:00+00:00"

    def test_summer_utc_converts_to_lisbon(self):
        # July: Lisbon is UTC+1, so 12:00Z becomes 13:00+01:00
        body = make_feed([("match-1@VLR.gg", "A vs. B - Test", datetime(2027, 7, 1, 12, 0), "CONFIRMED")])
        event = subs.parse_feed(body)["events"][0]
        assert event["start"] == "2027-07-01T13:00:00+01:00"

    def test_placeholder_title_gives_the_round(self):
        url = "https://www.vlr.gg/798093/tbd-vct-2027-pacific-kickoff-sea-qualifier-playoffs-lr2"
        body = make_feed([("m1@VLR.gg", "Lower Round 2 - VCT Test", utc_in(3), "CONFIRMED")])
        body = body.replace(b"URL:https://www.vlr.gg/m1@VLR.gg", b"URL:" + url.encode())
        event = subs.parse_feed(body)["events"][0]
        assert event["title"] == "Lower Round 2"
        assert event["notes"] == f"VCT Test\n{url}"

    @pytest.mark.parametrize("code,label", [
        ("gf", "Grand Final"), ("lbf", "Lower Final"), ("lr3", "Lower Round 3"), ("ur1", "Upper Round 1"), ("xyz", "XYZ"),
    ])
    def test_round_codes_from_url(self, code, label):
        assert subs._round_name(f"https://www.vlr.gg/1/some-match-{code}") == label

    def test_empty_calendar_is_valid(self):
        feed = subs.parse_feed(make_feed([]))
        assert feed["vevents"] == 0
        assert feed["events"] == []

    def test_non_calendar_body_is_rejected(self):
        with pytest.raises(ValueError):
            subs.parse_feed(b"<html><body>Service unavailable</body></html>")

    def test_oversized_body_is_rejected(self):
        with pytest.raises(ValueError, match="larger than 1 MB"):
            subs.parse_feed(b"BEGIN:VCALENDAR" + b"x" * (subs.MAX_FEED_BYTES + 1))


# ── sync ──────────────────────────────────────────────────────

class TestSync:
    def test_imports_matches_as_valorant_events(self, monkeypatch):
        sub_id = subscribe(monkeypatch, fixture_in_future())

        events = imported_events(sub_id)
        assert list(events) == ["match-123241@VLR.gg"]
        event = events["match-123241@VLR.gg"]
        assert event["type"] == "valorant"
        assert event["title"] == "Fancy United Esports vs. Jade Lions"

    def test_syncing_twice_creates_no_duplicates(self, monkeypatch):
        body = make_feed([("m1@VLR.gg", "A vs. B - T", utc_in(3), "CONFIRMED")])
        sub_id = subscribe(monkeypatch, body)

        result = subs.sync_subscription(sub_id)

        assert result["created"] == 0 and result["updated"] == 0
        assert len(imported_events(sub_id)) == 1

    def test_changed_title_and_time_update_in_place(self, monkeypatch):
        start = utc_in(3)
        sub_id = subscribe(monkeypatch, make_feed([("m1@VLR.gg", "Lower Round 2 - T", start, "CONFIRMED")]))
        original_id = imported_events(sub_id)["m1@VLR.gg"]["id"]

        new_start = start + timedelta(hours=5)
        monkeypatch.setattr(subs, "_fetch", lambda _url: make_feed([("m1@VLR.gg", "Team A vs. Team B - T", new_start, "CONFIRMED")]))
        result = subs.sync_subscription(sub_id)

        event = imported_events(sub_id)["m1@VLR.gg"]
        assert event["id"] == original_id
        assert event["title"] == "Team A vs. Team B"
        assert event["start_time"] == new_start.astimezone(ZoneInfo(TIMEZONE)).isoformat()
        assert result["updated"] == 1

    def test_missing_future_match_is_deleted_and_past_kept(self, monkeypatch):
        future, past = utc_in(2), utc_in(-2)
        sub_id = subscribe(monkeypatch, make_feed([
            ("future@VLR.gg", "A vs. B - T", future, "CONFIRMED"),
            ("past@VLR.gg", "C vs. D - T", past, "CONFIRMED"),
        ]))

        monkeypatch.setattr(subs, "_fetch", lambda _url: make_feed([("keep@VLR.gg", "E vs. F - T", utc_in(5), "CONFIRMED")]))
        subs.sync_subscription(sub_id)

        uids = set(imported_events(sub_id))
        assert "future@VLR.gg" not in uids
        assert "past@VLR.gg" in uids

    def test_cancelled_match_is_deleted(self, monkeypatch):
        sub_id = subscribe(monkeypatch, make_feed([("m1@VLR.gg", "A vs. B - T", utc_in(2), "CONFIRMED")]))

        monkeypatch.setattr(subs, "_fetch", lambda _url: make_feed([("m1@VLR.gg", "A vs. B - T", utc_in(2), "CANCELLED")]))
        subs.sync_subscription(sub_id)

        assert imported_events(sub_id) == {}

    def test_failed_fetch_changes_nothing_and_records_status(self, monkeypatch):
        sub_id = subscribe(monkeypatch, make_feed([("m1@VLR.gg", "A vs. B - T", utc_in(2), "CONFIRMED")]))
        before = imported_events(sub_id)
        fetched_before = subs.list_subscriptions()["subscriptions"][0]["last_fetched_at"]

        def boom(_url):
            raise ValueError("The feed replied with HTTP 503.")
        monkeypatch.setattr(subs, "_fetch", boom)
        result = subs.sync_subscription(sub_id)

        sub = subs.list_subscriptions()["subscriptions"][0]
        assert result["success"] is False
        assert sub["last_status"] == "The feed replied with HTTP 503."
        assert sub["last_fetched_at"] == fetched_before
        assert imported_events(sub_id) == before

    def test_invalid_body_changes_nothing(self, monkeypatch):
        sub_id = subscribe(monkeypatch, make_feed([("m1@VLR.gg", "A vs. B - T", utc_in(2), "CONFIRMED")]))
        before = imported_events(sub_id)

        monkeypatch.setattr(subs, "_fetch", lambda _url: b"<html>not a calendar</html>")
        result = subs.sync_subscription(sub_id)

        assert result["success"] is False
        assert imported_events(sub_id) == before
        assert "not an iCal calendar" in subs.list_subscriptions()["subscriptions"][0]["last_status"]

    def test_empty_feed_with_future_matches_skips_deletions(self, monkeypatch):
        sub_id = subscribe(monkeypatch, make_feed([("m1@VLR.gg", "A vs. B - T", utc_in(2), "CONFIRMED")]))

        monkeypatch.setattr(subs, "_fetch", lambda _url: make_feed([]))
        result = subs.sync_subscription(sub_id)

        assert result["success"] is True
        assert result["deleted"] == 0
        assert "m1@VLR.gg" in imported_events(sub_id)

    def test_matches_a_week_old_or_more_are_removed(self, monkeypatch):
        feed = make_feed([
            ("week@VLR.gg", "A vs. B - T", utc_in(-8), "CONFIRMED"),
            ("recent@VLR.gg", "C vs. D - T", utc_in(-6), "CONFIRMED"),
        ])
        sub_id = subscribe(monkeypatch, feed)
        monkeypatch.setattr(subs, "_fetch", lambda _url: feed)
        subs.sync_subscription(sub_id)

        assert set(imported_events(sub_id)) == {"recent@VLR.gg"}

    def test_old_matches_are_not_imported(self, monkeypatch):
        sub_id = subscribe(monkeypatch, make_feed([("old@VLR.gg", "A vs. B - T", utc_in(-9), "CONFIRMED")]))
        assert imported_events(sub_id) == {}

    def test_empty_feed_with_no_future_matches_is_fine(self, monkeypatch):
        sub_id = subscribe(monkeypatch, make_feed([]))
        monkeypatch.setattr(subs, "_fetch", lambda _url: make_feed([]))
        assert subs.sync_subscription(sub_id)["success"] is True


# ── protection of imported events ─────────────────────────────

class TestImportedEventsAreReadOnly:
    def test_fuzzy_edit_and_delete_never_touch_imported_events(self, monkeypatch):
        sub_id = subscribe(monkeypatch, make_feed([("m1@VLR.gg", "MIBR vs. LEVIATHAN - T", utc_in(2), "CONFIRMED")]))
        before = imported_events(sub_id)

        assert edit_event("MIBR", new_title="Hacked")["success"] is False
        assert delete_event("MIBR")["success"] is False
        assert imported_events(sub_id) == before

    def test_edit_and_delete_by_id_refuse_imported_events(self, monkeypatch):
        sub_id = subscribe(monkeypatch, make_feed([("m1@VLR.gg", "MIBR vs. LEVIATHAN - T", utc_in(2), "CONFIRMED")]))
        event_id = imported_events(sub_id)["m1@VLR.gg"]["id"]

        assert edit_event("x", new_title="Hacked", event_id=event_id)["success"] is False
        assert delete_event("x", event_id=event_id)["success"] is False

    def test_list_events_marks_imported_events(self, monkeypatch):
        subscribe(monkeypatch, make_feed([("m1@VLR.gg", "MIBR vs. LEVIATHAN - T", utc_in(2), "CONFIRMED")]))
        events = list_events(days_ahead=30)["events"]
        assert events[0]["subscription_id"] is not None


# ── API ───────────────────────────────────────────────────────

@pytest.fixture
def client():
    return TestClient(app)


class TestSubscriptionApi:
    @pytest.mark.parametrize("url", [
        "http://www.vlr.gg/event/ical/3207",
        "https://evil.example.com/feed.ics",
        "https://127.0.0.1/feed.ics",
        "https://vlr.gg.evil.com/feed.ics",
        "ftp://www.vlr.gg/event/ical/3207",
    ])
    def test_rejects_non_https_and_hosts_outside_allowlist(self, client, url):
        response = client.post("/subscriptions", json={"url": url}, headers=AUTH)
        assert response.status_code == 400

    def test_create_syncs_and_returns_subscription(self, client, monkeypatch):
        monkeypatch.setattr(subs, "_fetch", lambda _url: fixture_in_future())
        response = client.post("/subscriptions", json={"url": FEED_URL}, headers=AUTH)

        assert response.status_code == 200
        body = response.json()
        assert body["subscription"]["name"] == "VCT 2027: Pacific Kickoff - SEA Qualifier Playoffs - VLR.gg"
        assert body["subscription"]["event_count"] == 1
        assert body["subscription"]["last_status"] == "ok"

    def test_failed_first_sync_is_reported_and_not_saved(self, client, monkeypatch):
        def boom(_url):
            raise ValueError("The feed replied with HTTP 503.")
        monkeypatch.setattr(subs, "_fetch", boom)

        response = client.post("/subscriptions", json={"url": FEED_URL}, headers=AUTH)

        assert response.status_code == 400
        assert response.json()["detail"] == "The feed replied with HTTP 503."
        assert client.get("/subscriptions", headers=AUTH).json()["total"] == 0

    def test_requires_auth(self, client):
        assert client.get("/subscriptions").status_code == 401

    def test_delete_removes_subscription_and_its_events(self, client, monkeypatch):
        sub_id = subscribe(monkeypatch, make_feed([("m1@VLR.gg", "A vs. B - T", utc_in(2), "CONFIRMED")]))

        response = client.delete(f"/subscriptions/{sub_id}", headers=AUTH)

        assert response.status_code == 200
        assert client.get("/subscriptions", headers=AUTH).json()["total"] == 0
        assert imported_events(sub_id) == {}

    def test_sync_unknown_subscription_is_404(self, client):
        assert client.post("/subscriptions/9999/sync", headers=AUTH).status_code == 404
