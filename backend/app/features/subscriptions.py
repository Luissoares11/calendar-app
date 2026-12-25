"""
Calendar subscriptions: keep a remote .ics feed (e.g. VLR match schedules) in the events table.

Imported matches are regular events with a `subscription_id` and an `external_uid`.
They are updated in place when the feed changes, so their ids stay stable.
"""
import asyncio
import logging
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx
from icalendar import Calendar

from app.database import _conn
from app.features.calendar import EVENT_TYPES
from app.utils import TIMEZONE, _now

log = logging.getLogger("subscriptions")

MAX_FEED_BYTES = 1024 * 1024
FETCH_TIMEOUT_SECONDS = 15
SYNC_INTERVAL_SECONDS = 60 * 60
USER_AGENT = "calendar-app-subscription/1.0"
DEFAULT_ALLOWED_HOSTS = "www.vlr.gg,vlr.gg"

# VLR's DTEND is a placeholder, so only used when a feed has no usable end time
DEFAULT_EVENT_LENGTH = timedelta(hours=2)

# Imported matches that started this long ago are removed by the sync, and never imported
PRUNE_AFTER = timedelta(days=7)

# Codes at the end of VLR match URLs, e.g. ".../...-ubsf" is an upper bracket semifinal
ROUND_CODES = {
    "gf": "Grand Final",
    "ubf": "Upper Final",
    "lbf": "Lower Final",
    "ubsf": "Upper Semifinal",
    "lbsf": "Lower Semifinal",
    "ubqf": "Upper Quarterfinal",
    "lbqf": "Lower Quarterfinal",
}


# ── per-subscription locks ────────────────────────────────────

_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(sub_id: int) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(sub_id, threading.Lock())


# ── URL validation ────────────────────────────────────────────

def allowed_hosts() -> set[str]:
    raw = os.getenv("ALLOWED_FEED_HOSTS", DEFAULT_ALLOWED_HOSTS)
    return {host.strip().lower() for host in raw.split(",") if host.strip()}


def validate_feed_url(url: str) -> str:
    """Only https, and only hosts on the allowlist, so the server cannot be used to reach internal addresses."""
    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise ValueError("The feed URL must start with https://.")
    host = (parsed.hostname or "").lower()
    if host not in allowed_hosts():
        raise ValueError(f"'{host}' is not an allowed feed host.")
    return url


# ── parsing ───────────────────────────────────────────────────

def _to_local(value: datetime, tz: ZoneInfo) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=tz)
    return value.astimezone(tz)


def _split_summary(summary: str) -> tuple[str, str]:
    """'Team A vs. Team B - VCT 2027: Pacific Kickoff' -> ('Team A vs. Team B', 'VCT 2027: Pacific Kickoff')."""
    if " - " in summary:
        teams, tournament = summary.split(" - ", 1)
        return teams.strip(), tournament.strip()
    return summary.strip(), ""


def _round_name(url: str) -> str:
    """'Upper Semifinal' for a match URL ending in '-ubsf'. Unknown codes are shown as they are."""
    slug = urlparse(url).path.rstrip("/").rsplit("-", 1)[-1].lower()
    if slug in ROUND_CODES:
        return ROUND_CODES[slug]
    if len(slug) > 2 and slug[:2] in ("ur", "lr") and slug[2:].isdigit():
        return f"{'Upper' if slug[0] == 'u' else 'Lower'} Round {slug[2:]}"
    return slug.upper()


def parse_feed(data: bytes) -> dict:
    """
    Parse a feed body into {"name": str | None, "vevents": int, "events": [...]}.

    Raises ValueError if the body is not a calendar. A calendar with no matches is valid.
    """
    if len(data) > MAX_FEED_BYTES:
        raise ValueError("The feed is larger than 1 MB.")
    if b"BEGIN:VCALENDAR" not in data:
        raise ValueError("The feed is not an iCal calendar.")

    try:
        calendar = Calendar.from_ical(data)
    except Exception as e:
        raise ValueError(f"The feed is not a valid iCal calendar: {e}")

    tz = ZoneInfo(TIMEZONE)
    name = str(calendar.get("X-WR-CALNAME", "")).strip() or None
    vevents = list(calendar.walk("VEVENT"))
    events = []

    for component in vevents:
        uid = str(component.get("UID", "")).strip()
        dtstart = component.get("DTSTART")
        if not uid or dtstart is None or not isinstance(dtstart.dt, datetime):
            log.warning("skipping feed event without UID or a timed DTSTART")
            continue

        start = _to_local(dtstart.dt, tz)
        dtend = component.get("DTEND")
        end = _to_local(dtend.dt, tz) if dtend is not None and isinstance(dtend.dt, datetime) else None
        if end is None or end <= start:
            end = start + DEFAULT_EVENT_LENGTH

        summary = str(component.get("SUMMARY", "")).strip()
        teams, tournament = _split_summary(summary)
        url = str(component.get("URL", "")).strip()

        # Placeholder matches ("Lower Round 2", "Grand Final") name the round in the title itself
        round_name = _round_name(url) if " vs. " in teams else ""
        context = " · ".join(part for part in (round_name, tournament) if part)

        events.append({
            "uid": uid,
            "title": teams or summary,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "notes": "\n".join(part for part in (context, url) if part),
            "cancelled": str(component.get("STATUS", "")).strip().upper() == "CANCELLED",
        })

    return {"name": name, "vevents": len(vevents), "events": events}


# ── fetching ──────────────────────────────────────────────────

def _fetch(url: str) -> bytes:
    """Download the feed with a timeout and a size cap. Redirects are not followed."""
    try:
        with httpx.Client(timeout=FETCH_TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT}) as client:
            with client.stream("GET", url) as response:
                if response.status_code != 200:
                    raise ValueError(f"The feed replied with HTTP {response.status_code}.")
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_FEED_BYTES:
                        raise ValueError("The feed is larger than 1 MB.")
                    chunks.append(chunk)
                return b"".join(chunks)
    except httpx.HTTPError as e:
        raise ValueError(f"Could not fetch the feed ({e.__class__.__name__}).")


# ── sync ──────────────────────────────────────────────────────

def _record_error(sub_id: int, message: str) -> None:
    """A failed sync only records its status; the events and last_fetched_at stay as they were."""
    with _conn() as con:
        con.execute("UPDATE subscriptions SET last_status = ? WHERE id = ?", (message, sub_id))


def sync_subscription(sub_id: int) -> dict:
    """Fetch one subscription and bring its imported events in line with the feed."""
    with _lock_for(sub_id):
        with _conn() as con:
            sub = con.execute("SELECT id, name, url, event_type FROM subscriptions WHERE id = ?", (sub_id,)).fetchone()
        if sub is None:
            return {"success": False, "message": "Subscription not found."}

        try:
            feed = parse_feed(_fetch(sub["url"]))
        except ValueError as e:
            _record_error(sub_id, str(e))
            log.warning("sync of subscription %s failed: %s", sub_id, e)
            return {"success": False, "status": str(e), "message": str(e)}

        return _apply_feed(sub, feed)


def _apply_feed(sub, feed: dict) -> dict:
    """Upsert and delete in one transaction. Matches are keyed by UID."""
    now = _now()
    created = updated = deleted = 0

    with _conn() as con:
        existing = {
            row["external_uid"]: row
            for row in con.execute(
                "SELECT id, external_uid, title, type, start_time, end_time, notes FROM events WHERE subscription_id = ?",
                (sub["id"],),
            )
        }

        seen_uids = set()
        cancelled_uids = set()
        cutoff = now - PRUNE_AFTER

        for ev in feed["events"]:
            if ev["cancelled"]:
                cancelled_uids.add(ev["uid"])
                continue
            # Matches that started a week or more ago are not imported at all
            if datetime.fromisoformat(ev["start"]) < cutoff:
                continue
            seen_uids.add(ev["uid"])

            row = existing.get(ev["uid"])
            if row is None:
                con.execute(
                    "INSERT INTO events (id, title, type, start_time, end_time, notes, recurrence, is_task, subscription_id, external_uid) "
                    "VALUES (?, ?, ?, ?, ?, ?, NULL, 0, ?, ?)",
                    (str(uuid.uuid4()), ev["title"], sub["event_type"], ev["start"], ev["end"], ev["notes"], sub["id"], ev["uid"]),
                )
                created += 1
            elif (row["title"], row["type"], row["start_time"], row["end_time"], row["notes"]) != (
                ev["title"], sub["event_type"], ev["start"], ev["end"], ev["notes"],
            ):
                con.execute(
                    "UPDATE events SET title = ?, type = ?, start_time = ?, end_time = ?, notes = ? WHERE id = ?",
                    (ev["title"], sub["event_type"], ev["start"], ev["end"], ev["notes"], row["id"]),
                )
                updated += 1

        # Removed if: cancelled in the feed, a week old or more, or missing from the feed while still upcoming
        to_delete = set()
        for uid in cancelled_uids:
            if uid in existing:
                to_delete.add(existing[uid]["id"])

        for row in existing.values():
            if datetime.fromisoformat(row["start_time"]) < cutoff:
                to_delete.add(row["id"])

        has_future = [
            row for row in existing.values()
            if datetime.fromisoformat(row["start_time"]) > now
        ]
        if feed["vevents"] == 0 and has_future:
            log.warning("feed for subscription %s is empty but has upcoming matches; skipping missing-match deletions", sub["id"])
        else:
            for uid, row in existing.items():
                if uid in seen_uids or uid in cancelled_uids:
                    continue
                if datetime.fromisoformat(row["start_time"]) > now:
                    to_delete.add(row["id"])

        for event_id in to_delete:
            con.execute("DELETE FROM events WHERE id = ?", (event_id,))
        deleted = len(to_delete)

        con.execute(
            "UPDATE subscriptions SET last_fetched_at = ?, last_status = 'ok', name = COALESCE(name, ?) WHERE id = ?",
            (now.isoformat(), feed["name"], sub["id"]),
        )

    return {
        "success": True,
        "status": "ok",
        "created": created,
        "updated": updated,
        "deleted": deleted,
        "total": len(seen_uids),
        "message": f"Synced: {created} added, {updated} updated, {deleted} removed.",
    }


# ── subscription management ───────────────────────────────────

_SUBSCRIPTION_QUERY = """
    SELECT s.id, s.name, s.url, s.event_type, s.last_fetched_at, s.last_status, s.created_at,
           COUNT(e.id) AS event_count
    FROM subscriptions s
    LEFT JOIN events e ON e.subscription_id = s.id
"""


def _subscription_row(sub_id: int) -> dict | None:
    with _conn() as con:
        row = con.execute(_SUBSCRIPTION_QUERY + " WHERE s.id = ? GROUP BY s.id", (sub_id,)).fetchone()
    return dict(row) if row else None


def list_subscriptions() -> dict:
    with _conn() as con:
        rows = con.execute(_SUBSCRIPTION_QUERY + " GROUP BY s.id ORDER BY s.id").fetchall()
    subscriptions = [dict(row) for row in rows]
    return {"success": True, "subscriptions": subscriptions, "total": len(subscriptions)}


def create_subscription(url: str, name: str | None = None, event_type: str = "valorant") -> dict:
    """Sync the new subscription straight away. If the sync fails, nothing is saved and the error is raised."""
    url = validate_feed_url(url)
    event_type = event_type.lower()
    if event_type not in EVENT_TYPES:
        raise ValueError(f"Unknown event type '{event_type}'.")

    try:
        with _conn() as con:
            cur = con.execute(
                "INSERT INTO subscriptions (name, url, event_type) VALUES (?, ?, ?)",
                ((name or "").strip() or None, url, event_type),
            )
            sub_id = cur.lastrowid
    except sqlite3.IntegrityError:
        raise ValueError("This calendar is already subscribed.")

    sync = sync_subscription(sub_id)
    if not sync["success"]:
        # Nothing was imported, so drop the subscription and report why
        delete_subscription(sub_id)
        raise ValueError(sync["message"])
    return {"success": True, "subscription": _subscription_row(sub_id), "sync": sync}


def delete_subscription(sub_id: int) -> dict | None:
    """Remove the subscription and every event imported from it. Returns None if it does not exist."""
    with _lock_for(sub_id):
        with _conn() as con:
            if con.execute("SELECT 1 FROM subscriptions WHERE id = ?", (sub_id,)).fetchone() is None:
                return None
            events_removed = con.execute("DELETE FROM events WHERE subscription_id = ?", (sub_id,)).rowcount
            con.execute("DELETE FROM subscriptions WHERE id = ?", (sub_id,))
    return {"success": True, "events_removed": events_removed, "message": f"Removed subscription and {events_removed} events."}


# ── background sync ───────────────────────────────────────────

def import_events_file(data: bytes) -> dict:
    """
    Import the events in an uploaded .ics file as regular events (any calendar file, not only matches).

    Titles and details are kept as they are in the file. Cancelled events are skipped, and an event
    already on the calendar (same title and start) is not added twice.
    """
    if len(data) > MAX_FEED_BYTES:
        raise ValueError("The file is larger than 1 MB.")
    if b"BEGIN:VCALENDAR" not in data:
        raise ValueError("The file is not an iCal calendar.")
    try:
        calendar = Calendar.from_ical(data)
    except Exception as e:
        raise ValueError(f"The file is not a valid iCal calendar: {e}")

    tz = ZoneInfo(TIMEZONE)
    created = skipped = 0

    with _conn() as con:
        present = {
            (row["title"], row["start_time"])
            for row in con.execute("SELECT title, start_time FROM events")
        }

        for component in calendar.walk("VEVENT"):
            title = str(component.get("SUMMARY", "")).strip() or "(no title)"
            dtstart = component.get("DTSTART")
            if dtstart is None or not isinstance(dtstart.dt, datetime):
                skipped += 1  # all-day or undated events have no time to place them at
                continue
            if str(component.get("STATUS", "")).strip().upper() == "CANCELLED":
                skipped += 1
                continue

            start = _to_local(dtstart.dt, tz)
            dtend = component.get("DTEND")
            end = _to_local(dtend.dt, tz) if dtend is not None and isinstance(dtend.dt, datetime) else None
            if end is None or end <= start:
                end = start + timedelta(hours=1)

            details = [
                str(component.get("LOCATION", "")).strip(),
                str(component.get("DESCRIPTION", "")).strip(),
                str(component.get("URL", "")).strip(),
            ]
            notes = "\n".join(part for part in details if part)

            key = (title, start.isoformat())
            if key in present:
                skipped += 1
                continue
            con.execute(
                "INSERT INTO events (id, title, type, start_time, end_time, notes, recurrence, is_task) "
                "VALUES (?, ?, 'other', ?, ?, ?, NULL, 0)",
                (str(uuid.uuid4()), title, start.isoformat(), end.isoformat(), notes),
            )
            present.add(key)
            created += 1

    return {
        "success": True,
        "created": created,
        "skipped": skipped,
        "message": f"Added {created} events ({skipped} skipped: already added, cancelled or without a time).",
    }


def sync_all() -> None:
    with _conn() as con:
        ids = [row["id"] for row in con.execute("SELECT id FROM subscriptions")]
    for sub_id in ids:
        try:
            sync_subscription(sub_id)
        except Exception:
            # One broken subscription must not stop the others
            log.exception("unexpected error syncing subscription %s", sub_id)


async def run_periodic_sync() -> None:
    """Started in the FastAPI lifespan. Runs a sync of every subscription each hour."""
    while True:
        await asyncio.sleep(SYNC_INTERVAL_SECONDS)
        try:
            await asyncio.to_thread(sync_all)
        except Exception:
            log.exception("periodic subscription sync failed")
