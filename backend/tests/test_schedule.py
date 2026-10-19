import os
import tempfile
from pathlib import Path

import pytest

# Separate test database (set before the app imports read DATABASE_PATH)
os.environ.setdefault("DATABASE_PATH", tempfile.NamedTemporaryFile(delete=False, suffix=".db").name)

from app.database import init_db, _conn
from app.features.schedule import clear_schedule, get_schedule, import_schedule, parse_ics, schedule_range

FIXTURE = Path(__file__).parent / "fixtures" / "fcup_horario.ics"


@pytest.fixture(scope="function", autouse=True)
def fresh_schedule():
    init_db()
    yield
    clear_schedule()


@pytest.fixture
def imported():
    """The fixture file, imported into an empty schedule."""
    classes = parse_ics(FIXTURE.read_bytes())
    import_schedule(classes)
    return classes


def _on(day: str) -> list[dict]:
    return get_schedule(from_date=day, to_date=day)["classes"]


class TestParsing:
    def test_fixture_has_168_classes(self, imported):
        assert len(imported) == 168

    def test_first_class(self, imported):
        first = get_schedule()["classes"][0]
        assert first["title"] == "CC1002 (T)"
        assert first["course_code"] == "CC1002"
        assert first["start"].startswith("2026-09-14T09:00:00")  # Monday
        assert first["location"] == "FC1005 - FCUP"
        assert first["teacher"] == "MJGA"

    def test_times_are_lisbon_time(self, imported):
        first = get_schedule()["classes"][0]
        assert first["start"].endswith("+01:00")

    def test_friday_cc2005_lasts_two_hours(self, imported):
        friday_cc2005 = [c for c in imported if c["title"] == "CC2005 (T)" and c["start"].startswith("2026-09-18")]
        assert len(friday_cc2005) == 1
        start = friday_cc2005[0]["start"]
        end = friday_cc2005[0]["end"]
        assert start[11:16] == "14:00"
        assert end[11:16] == "16:00"

    def test_tp_and_pl_classes_last_two_hours(self, imported):
        for c in imported:
            if "(TP)" in c["title"] or "(PL)" in c["title"]:
                assert c["start"][11:16] != c["end"][11:16]
                from datetime import datetime
                duration = datetime.fromisoformat(c["end"]) - datetime.fromisoformat(c["start"])
                assert duration.total_seconds() == 2 * 3600, c["title"]


class TestImport:
    def test_range_after_import(self, imported):
        info = schedule_range()
        assert info["count"] == 168
        assert info["first_date"] == "2026-09-14"
        assert info["last_date"] == "2026-12-15"

    def test_no_classes_on_holidays(self, imported):
        assert _on("2026-10-05") == []
        assert _on("2026-10-27") == []

    def test_last_two_days(self, imported):
        for day in ("2026-12-14", "2026-12-15"):
            classes = _on(day)
            by_time = {c["start"][11:16]: c["title"] for c in classes}
            assert by_time.get("09:00") == "CC1001 (PL)", day
            assert by_time.get("11:00") == "M1002 (T)", day
            assert by_time.get("12:00") == "M1001 (T)", day

    def test_reimport_is_idempotent(self, imported):
        import_schedule(parse_ics(FIXTURE.read_bytes()))
        assert schedule_range()["count"] == 168

    def test_malformed_file_keeps_existing_schedule(self, imported):
        with pytest.raises(ValueError):
            parse_ics(b"this is not a calendar")
        assert schedule_range()["count"] == 168

    def test_calendar_without_events_is_rejected(self):
        empty = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n"
        with pytest.raises(ValueError, match="No classes"):
            parse_ics(empty)

    def test_oversized_file_is_rejected(self):
        with pytest.raises(ValueError, match="too large"):
            parse_ics(b"x" * (5 * 1024 * 1024 + 1))


class TestQueries:
    def test_range_is_empty_when_nothing_imported(self):
        assert schedule_range() == {"first_date": None, "last_date": None, "count": 0}

    def test_date_range_filter(self, imported):
        week = get_schedule(from_date="2026-09-14", to_date="2026-09-18")["classes"]
        assert week
        assert all("2026-09-14" <= c["day"] <= "2026-09-18" for c in week)

    def test_results_sorted_by_start(self, imported):
        starts = [c["start"] for c in get_schedule()["classes"]]
        assert starts == sorted(starts)

    def test_invalid_date_is_rejected(self):
        with pytest.raises(ValueError, match="not a valid date"):
            get_schedule(from_date="14/09/2026")

    def test_clear_removes_everything(self, imported):
        assert clear_schedule()["deleted"] == 168
        assert schedule_range()["count"] == 0
