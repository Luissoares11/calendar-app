import re
import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo

from icalendar import Calendar

from app.database import _conn
from app.utils import TIMEZONE

MAX_UPLOAD_BYTES = 5 * 1024 * 1024

# "Teacher: MJGA" -> "MJGA"; anything else is kept as raw text
TEACHER_PATTERN = re.compile(r"^\s*Teacher:\s*(.+?)\s*$", re.IGNORECASE)


# ── parsing ───────────────────────────────────────────────────

def _to_local(value, tz: ZoneInfo) -> datetime:
    """Return a timezone-aware datetime in the app's timezone."""
    if not isinstance(value, datetime):
        raise ValueError("All-day events are not supported; every class needs a start and end time.")
    if value.tzinfo is None:
        return value.replace(tzinfo=tz)
    return value.astimezone(tz)


def parse_ics(data: bytes) -> list[dict]:
    """
    Parse an .ics file into one dict per class occurrence.

    Raises ValueError with a message the user can act on if the file is
    too large, is not a calendar, or has events without a usable time.
    """
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("The file is too large (the limit is 5 MB).")

    try:
        calendar = Calendar.from_ical(data)
    except Exception as e:
        raise ValueError(f"The file is not a valid .ics calendar: {e}")

    tz = ZoneInfo(TIMEZONE)
    classes = []

    for component in calendar.walk("VEVENT"):
        title = str(component.get("SUMMARY", "")).strip()
        dtstart = component.get("DTSTART")
        dtend = component.get("DTEND")

        if not title or dtstart is None or dtend is None:
            raise ValueError("An event is missing its SUMMARY, DTSTART or DTEND.")

        start = _to_local(dtstart.dt, tz)
        end = _to_local(dtend.dt, tz)
        if end <= start:
            raise ValueError(f"'{title}' ends before it starts.")

        description = str(component.get("DESCRIPTION", "")).strip()
        match = TEACHER_PATTERN.match(description)

        classes.append({
            "title": title,
            "course_code": title.split(" ")[0],
            "start": start.isoformat(),
            "end": end.isoformat(),
            "day": start.date().isoformat(),
            "location": str(component.get("LOCATION", "")).strip(),
            "teacher": match.group(1) if match else description,
        })

    if not classes:
        raise ValueError("No classes were found in the file.")

    return classes


# ── storage ───────────────────────────────────────────────────

def _summary(classes: list[dict]) -> dict:
    days = sorted(c["day"] for c in classes)
    return {"count": len(classes), "first_date": days[0] if days else None, "last_date": days[-1] if days else None}


def import_schedule(classes: list[dict]) -> dict:
    """Replace the whole schedule in one transaction."""
    with _conn() as con:
        con.execute("DELETE FROM schedule_classes")
        con.executemany(
            "INSERT INTO schedule_classes (id, title, course_code, start, end, day, location, teacher) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (str(uuid.uuid4()), c["title"], c["course_code"], c["start"], c["end"],
                 c["day"], c["location"], c["teacher"])
                for c in classes
            ]
        )

    return {"success": True, "message": f"Imported {len(classes)} classes.", **_summary(classes)}


def _check_iso_date(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError(f"'{value}' is not a valid date. Use YYYY-MM-DD.")


def get_schedule(from_date: str | None = None, to_date: str | None = None) -> dict:
    """Classes between two dates (inclusive), sorted by start."""
    start_day = _check_iso_date(from_date)
    end_day = _check_iso_date(to_date)

    query = "SELECT id, title, course_code, start, end, day, location, teacher FROM schedule_classes WHERE 1=1"
    params = []
    if start_day:
        query += " AND day >= ?"
        params.append(start_day)
    if end_day:
        query += " AND day <= ?"
        params.append(end_day)
    query += " ORDER BY start"

    with _conn() as con:
        rows = con.execute(query, params).fetchall()

    classes = [dict(row) for row in rows]
    return {"success": True, "classes": classes, "total": len(classes)}


def schedule_range() -> dict:
    """First and last class date, and how many classes are stored."""
    with _conn() as con:
        row = con.execute("SELECT MIN(day) AS first_date, MAX(day) AS last_date, COUNT(*) AS count FROM schedule_classes").fetchone()

    return {"first_date": row["first_date"], "last_date": row["last_date"], "count": row["count"]}


def clear_schedule() -> dict:
    with _conn() as con:
        deleted = con.execute("DELETE FROM schedule_classes").rowcount

    return {"success": True, "deleted": deleted, "message": f"Removed {deleted} classes."}
