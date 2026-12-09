# Plan: VLR calendar subscriptions and the `valorant` event type

Read this whole file first, then read the existing code before changing anything. Follow the conventions already in the repos (naming, error handling, test style, overall frontend style).

## Goal

Let me paste a VLR iCal link (for example `https://www.vlr.gg/event/ical/3207`). The backend stores it as a **subscription**, re-fetches it on a timer, and keeps the matches in the normal `events` table as a new event type `valorant`. The notifier then sends reminders **1 day, 1 hour and 5 minutes** before each match.

Not in scope:

- Exporting my events as an .ics feed.
- Putting matches in the `schedule` table. That table is for university classes and must not trigger notifications. Matches go in `events`.

## Repos

- `calendar-app` (FastAPI + SQLite + React/Vite). Relevant files: `backend/app/database.py`, `backend/app/models.py`, `backend/app/features/calendar.py`, `backend/server/routers/events.py`, `backend/server/main.py`, `frontend/`.
- `notifier-service` (polls calendar-service every 30s). Relevant file: `config.py` (per-type alert rules). Only a small change is needed here.

## What the real VLR feed looks like

Fetched from `https://www.vlr.gg/event/ical/3207`. Header, then one `VEVENT` per match:

```
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//VLR.gg//Event Calendar//EN
CALSCALE:GREGORIAN
METHOD:PUBLISH
X-WR-CALNAME:VCT 2027: Pacific Kickoff - SEA Qualifier Playoffs - VLR.gg
X-PUBLISHED-TTL:PT1H
BEGIN:VEVENT
UID:match-123241@VLR.gg
DTSTAMP:20261209T043709Z
DTSTART:20261209T060000Z
DTEND:20261209T080000Z
SUMMARY:Fancy United Esports vs. Jade Lions - VCT 2027: Pacific Kickoff - S
 EA Qualifier Playoffs
DESCRIPTION:https://www.vlr.gg/798088/fancy-united-esports-vs-jade-lions-vc
 t-2027-pacific-kickoff-sea-qualifier-playoffs-ubsf
URL:https://www.vlr.gg/798088/fancy-united-esports-vs-jade-lions-vct-2027-p
 acific-kickoff-sea-qualifier-playoffs-ubsf
STATUS:CONFIRMED
END:VEVENT
END:VCALENDAR
```

Facts that drive the design:

- `UID` is `match-<id>@VLR.gg` and is stable per match. It is the sync key.
- All times are UTC (`Z`). Convert to `TIMEZONE` (default `Europe/Lisbon`).
- `DTEND` is a placeholder (flat 2h blocks, 4h for a grand final), not the real match length.
- `SUMMARY` changes over time. "Lower Round 2" or "Oasis Gaming vs. TBD" later becomes real team names under the **same UID**. So updates must happen in place.
- `DESCRIPTION` and `URL` are the same match link. Store the URL in the event notes.
- Lines are folded (continuation lines start with a space). Use a real parser, not line splitting.
- `X-WR-CALNAME` can be used as the default subscription name.
- `X-PUBLISHED-TTL:PT1H` means refresh about hourly. Do not poll faster.
- A tournament with no matches yet returns a valid calendar with zero `VEVENT`s (for example event 3121). That is normal, not an error.

## Data model

New table `subscriptions`:

| column | notes |
| --- | --- |
| `id` | primary key |
| `name` | defaults to `X-WR-CALNAME` |
| `url` | the feed URL, unique |
| `event_type` | type given to imported events, default `valorant` |
| `last_fetched_at` | timestamp |
| `last_status` | `ok` or a short error string |
| `created_at` | timestamp |

New columns on `events`:

- `subscription_id` (nullable, foreign key to `subscriptions`)
- `external_uid` (nullable)
- Partial unique index on `(subscription_id, external_uid)` where `external_uid IS NOT NULL`

Write an idempotent migration (SQLite: `CREATE TABLE IF NOT EXISTS`, add columns only if missing). The existing database must keep working untouched.

New event type `valorant` with a label and emoji (suggestion: `🎮 Valorant`). Add it everywhere types are validated or labelled.

## Sync algorithm

Put it in its own module, for example `backend/app/features/subscriptions.py`. Function `sync_subscription(sub_id)`:

1. Fetch the URL with `httpx` (timeout about 15s, size cap about 1 MB, sensible User-Agent).
2. Parse with the `icalendar` library. Check how the existing `/schedule/import` parses .ics and reuse it if it can be shared. If the response is not a valid VCALENDAR, set `last_status` to the error and **change nothing else**.
3. For each `VEVENT`, map fields:
   - `title` = `SUMMARY`
   - start and end = `DTSTART` and `DTEND`, converted from UTC to `TIMEZONE` and stored in the same format existing events use (ISO with offset)
   - `notes` = `URL`
   - `type` = the subscription's `event_type`
   - `recurrence` = none
   - `external_uid` = `UID`
4. Upsert by `(subscription_id, external_uid)`:
   - Not found: insert.
   - Found and title, start, end or notes changed: **update in place, keep the same event id**.
   - Found and identical: skip.
5. Deletions, in the same transaction:
   - A UID in the DB but missing from the feed, with a start time in the future: delete.
   - `STATUS:CANCELLED` in the feed: delete.
   - Past matches are never deleted.
   - Guard: if the feed has zero `VEVENT`s but the subscription already has future events, skip deletions this cycle and log a warning (likely a VLR glitch).
6. Wrap the whole sync in one DB transaction. Set `last_fetched_at` and `last_status = ok`.

Keeping the event id stable matters: the notifier recomputes alerts from the current start time every 30s and dedupes by `(event_id, occurrence start, alert key)`, so an in-place time change gets fresh alerts automatically.

## Scheduling

- Background asyncio task started in the FastAPI lifespan. Every 60 minutes it syncs all subscriptions.
- Sync immediately when a subscription is created.
- Per-subscription lock so two syncs never overlap. The app runs a single uvicorn worker, so an in-process lock is enough.
- One failing subscription must not stop the others. Catch and record per subscription.

## API

Same Bearer auth as the other endpoints.

- `POST /subscriptions` with `{ "url": "...", "name": "optional", "event_type": "valorant" }`. Validates the URL, syncs immediately, returns the subscription and the number of events imported.
- `GET /subscriptions` lists subscriptions with `last_fetched_at`, `last_status` and event counts.
- `POST /subscriptions/{id}/sync` runs a sync now.
- `DELETE /subscriptions/{id}` removes the subscription and its imported events.

URL safety: only `https`, and only hosts in an allowlist from env `ALLOWED_FEED_HOSTS` (default `www.vlr.gg,vlr.gg`). This prevents the server from being used to fetch internal addresses.

Event responses should include `subscription_id` (null for manual events) so the UI can tell them apart.

## Protect imported events

The existing `/events/edit` and `/events/delete` match by **fuzzy title**. With many "X vs. Y - VCT ..." events around, a fuzzy match could hit the wrong one. Make these endpoints ignore events where `subscription_id IS NOT NULL`. Imported events are read-only and only change through the sync.

## Frontend

Keep it small:

- A subscriptions panel (settings or a simple page): list, add by URL, "sync now", remove, showing last status and last fetched time.
- Imported events use the `valorant` emoji, are read-only (no edit or delete buttons), and show the match link from notes.

## Notifier change (`notifier-service/config.py`)

Add a `valorant` rule with alerts at **1 day, 1 hour and 5 minutes** before. Match the existing format of the per-type rules in that file. Without this, unknown types fall back to the `other` rules (1 week, 2 days, 1 day, 1 hour), which is wrong.

No other notifier changes are needed. The 2 hour `GRACE` window already stops alerts that are in the past from firing when a feed is first imported.

## Tests (pytest)

Use the sample feed above as a fixture.

- Parsing: folded lines are unwrapped, UTC converts to Lisbon, including a summer date (UTC+1) and a winter date (UTC+0).
- Syncing twice creates no duplicates.
- A changed `SUMMARY` and a changed `DTSTART` update in place and keep the event id.
- A missing future UID is deleted, a missing past UID is kept, `STATUS:CANCELLED` deletes.
- A failed fetch or invalid body changes nothing and records `last_status`.
- Empty feed with existing future events skips deletions.
- Fuzzy edit and delete never touch imported events.
- `POST /subscriptions` rejects non-https URLs and hosts outside the allowlist.
- Notifier: the `valorant` type produces exactly the 1 day, 1 hour and 5 minute alerts.

## Implementation order

1. DB migration, new type, models.
2. Sync module with tests.
3. API endpoints and the edit/delete protection.
4. Background scheduler.
5. Frontend panel.
6. Notifier `valorant` rule.
7. Update the README of both repos (new endpoints, env var, event type, alert rules).

## Known tradeoffs (not for this change)

- The 1 day alert also fires for placeholder matches like "Lower Round 2". If it gets noisy, restrict it later.
- Imported matches accumulate and the notifier fetches all events each cycle. Consider pruning imported matches older than 2 weeks in a later change.
- The end time is a placeholder, so do not show it as the real match length.

## Some explanations

- Dont reuse the import feature already built, thats only for shcedules
- It should be added a new button on the calendar page, to import this tournaments
- The name of the event should be wich teams are playing, example: "MIBR vs LEVIATHAN"
- The discription of the event should be what round the game is, and wich tournament
- Any doughts about what to do, should be asked