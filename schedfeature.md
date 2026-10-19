# Feature spec: Schedule (ICS import, weekly view, dashboard "Today" card)
## Context

Repos (all mine, GitHub user `Luissoares11`):

- `calendar-app`: standalone FastAPI microservice, REST API (`POST /events`, `GET /events?list=true`, `/events/edit`, `/events/delete`), bearer-token auth, SQLite.
    React + Vite PWA (vite-plugin-pwa), dark Apple-style design, month grid with dot indicators. This is the UI I use on my iPhone. It has a dashboard page with a "next 30 days" card.
- `notifier-service`: polls calendar-service `/events` and sends Web Push alerts.

## Goal

Let me import my university class schedule from an `.ics` file and see it in a dedicated Schedule page, plus a "Today" card on the dashboard. The schedule must never appear on the existing calendar page (to avoid clutter).

## Key design decisions (already made, do not re-litigate)

1. **Classes live in their own table, separate from events.** They are not stored in the `events` table and are not returned by `GET /events`. This keeps them off the calendar page and keeps the notifier from sending alerts for ~170 classes.
2. **The service parses the `.ics`.** calendar-app uploads the file, calendar-service parses it (use the `icalendar` library) and stores the result. Any client can reuse it later.
3. **Import replaces the whole current schedule**, in one transaction (delete all, insert new). This makes re-importing safe and idempotent. Do not rely on `UID` values to match events.
4. **No recurrence logic.** The `.ics` already contains one `VEVENT` per class occurrence. Store each one as a row.
5. Timezone is `Europe/Lisbon`. Parse timezone-aware datetimes, store them unambiguously (ISO 8601 with offset or UTC), and render in local time in the app.

## Backend (calendar-service)

New table (name it as fits the existing conventions), one row per class occurrence:

- `id`
- `title` (from `SUMMARY`, e.g. `CC1002 (T)`)
- `course_code` (derive from title: the part before the first space, e.g. `CC1002`)
- `start` and `end` (timezone-aware)
- `location` (from `LOCATION`, e.g. `FC1005 - FCUP`)
- `teacher` (from `DESCRIPTION`, e.g. `Teacher: MJGA` -> `MJGA`; keep the raw text if parsing fails)

New endpoints (same bearer-token auth as the rest):

- `POST /schedule/import`: multipart file upload of an `.ics`. Validate it, parse it, replace the schedule in one transaction. Return the number of events imported plus the first and last class date. On a malformed file, return a clear error and leave the existing schedule untouched.
- `GET /schedule?from=&to=`: classes in a date range (both params optional, ISO dates), sorted by start.
- `GET /schedule/range`: `{ first_date, last_date, count }`, or empty values if nothing is imported.
- `DELETE /schedule`: clear everything.

Tests (pytest): use the provided file as a fixture (copy `fcup_horario.ics` into the tests fixtures folder). Expected result:

- 168 events
- first event: Monday 2026-09-14 09:00 (CC1002 (T), FC1005)
- last event date: 2026-12-15
- no classes on Monday 2026-10-05 or Tuesday 2026-10-27
- 2026-12-14 and 2026-12-15 each have CC1001 (PL) at 09:00, M1002 (T) at 11:00 and M1001 (T) at 12:00
- Friday CC2005 (T) lasts 2 hours (14:00-16:00); every (TP) and (PL) lasts 2 hours

## Frontend (calendar-app)

### 1. New "Schedule" page

- Add it to the app navigation, using the existing routing and nav pattern.
- **Import button** at the top. It opens a file picker restricted to `.ics`, uploads to `POST /schedule/import`, shows loading and error states, then refreshes the view.
- Empty state (nothing imported yet): short message and the Import button.
- **Week view, one week at a time**, Monday to Sunday ordering, but only show Saturday and Sunday columns if they contain classes.
  - Time axis from the earliest start to the latest end across the whole schedule, rounded to full hours.
  - Each class is a block positioned by start and duration, showing title, room and teacher. Colour by `course_code` (stable colour per course, taken from a small palette that fits the dark design).
  - Header shows the week range (e.g. `14 Sep - 18 Sep 2026`) and the dates of each day. Highlight today's column.
  - Previous / next week buttons and a "Today" button. Swipe left/right on mobile if it fits the existing app.
- **Week range:** the first week is the week (Monday start) containing the first class, the last week is the week containing the last class. Include every week in between, even if it has no classes (show an empty week). Navigation is clamped to this range.
- **Initial week to show:**
  - if today is inside the range, show the week containing today;
  - if today is before the first week, show the first week;
  - if today is after the last week, show the last week.
  - After a fresh import, apply the same rule.
- Must work well on iPhone (the PWA is my main client): the week grid should be readable on a narrow screen (horizontal scroll or a compact layout is fine, but decide and explain your choice in the plan).

### 2. Dashboard "Today" card

- New card placed **directly before the "next 30 days" card**.
- Shows everything happening today (the current local day), merged and sorted by start time: classes from `/schedule` and normal events from the existing events API.
- Each row: time range, title, location if present, and a small marker that distinguishes a class from a normal event (reuse the existing styling for events).
- Empty state: a short "Nothing today" message.
- Refreshes when the app regains focus or the date changes (do not show yesterday's data after midnight).
- If the dashboard already has a concept of a "selected day", tell me in the plan and we decide whether the card follows it. Default is the real current day.

### 3. Calendar page

- Do not change what it shows. Classes must not appear there. (They won't, since they are not in `/events`, but verify.)

## Phases

1. **Backend:** table, parser, endpoints, tests. Verify with curl and the fixture.
2. **Schedule page:** nav entry, import button, week view with the range and initial-week rules.
3. **Dashboard:** "Today" card.
4. **Polish:** loading and error states, empty states, mobile layout check, README note for the new endpoints.

## Out of scope (for now)

- Editing or deleting individual classes in the UI
- Notifications for classes
- Importing PDFs or scraping the university site
- Multiple schedules or semesters at once
- Any change to `notifier-service`

## Definition of done

- Importing `fcup_horario.ics` from the Schedule page shows 14 weeks, from the week of 14 Sep 2026 to the week of 14 Dec 2026.
- Re-importing the same file does not create duplicates.
- Opening the app on a date before 14 Sep 2026 shows the first week; on a date inside the range shows the current week; after 15 Dec 2026 shows the last week.
- The dashboard "Today" card appears right before the "next 30 days" card and lists today's classes and events in time order.
- The calendar page looks exactly as before.
- Tests pass.