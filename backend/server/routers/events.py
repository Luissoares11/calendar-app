from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile

from server.auth import verify_token
from app.models import EventCreate, EventUpdate, EventDelete, EventComplete
from app.features.calendar import add_event, delete_event, edit_event, list_events, set_completed
from app.features.subscriptions import MAX_FEED_BYTES, import_events_file

router = APIRouter(prefix="/events", tags=["events"])


@router.post("")
def create_event(body: EventCreate, token: str = Depends(verify_token)):
    """
    Create a new event.

    Example:
    ```json
    {
      "action": "add",
      "title": "University Meeting",
      "type": "meeting",
      "date": "2026-09-05",
      "time": "14:30",
      "notes": "Discuss project plans",
      "recurrence": "none"
    }
    ```
    """
    result = add_event(
        title=body.title,
        date_str=body.date,
        time_str=body.time,
        event_type=body.type,
        notes=body.notes,
        recurrence=body.recurrence or "none",
        is_task=body.is_task,
    )

    if not result["success"]:
        raise HTTPException(status_code=400, detail=result["message"])

    return result


@router.get("")
def get_events(
    list: bool = Query(True, alias="list"),
    days: int = Query(30, description="Number of days ahead to fetch"),
    past: bool = Query(False, description="Include past events"),
    all: bool = Query(False, description="Get all events"),
    token: str = Depends(verify_token)
):
    """
    List events with flexible filtering.

    Query parameters:
    - `list=true` — enable listing (required)
    - `days=30` — look ahead this many days (default 30)
    - `past=true` — show past events instead
    - `all=true` — show all events (ignores date filters)

    Example: `/events?list=true&days=7`
    """
    if not list:
        raise HTTPException(status_code=400, detail="list parameter is required")

    result = list_events(
        days_ahead=days,
        include_past=past,
        all_events=all
    )

    return result


@router.post("/edit")
def update_event(body: EventUpdate, token: str = Depends(verify_token)):
    """
    Update an existing event.

    Example:
    ```json
    {
      "action": "edit",
      "title": "University Meeting",
      "new_title": "Updated Meeting",
      "new_date": "2026-09-06",
      "new_time": "15:00"
    }
    ```
    """
    result = edit_event(
        title=body.title,
        new_title=body.new_title,
        new_date_str=body.new_date,
        new_time_str=body.new_time,
        new_notes=body.new_notes,
        new_type=body.new_type,
        new_is_task=body.new_is_task,
        event_id=body.id,
    )

    if not result["success"]:
        raise HTTPException(status_code=400, detail=result["message"])

    return result


@router.patch("/{event_id}")
def complete_event(event_id: str, body: EventComplete, token: str = Depends(verify_token)):
    """Mark a task as done (`completed: true`) or not done (`completed: false`)."""
    result = set_completed(event_id, body.completed)

    if not result["success"]:
        raise HTTPException(status_code=404, detail=result["message"])

    return result


@router.post("/delete")
def remove_event(body: EventDelete, token: str = Depends(verify_token)):
    """
    Delete an event by title.

    Example:
    ```json
    {
      "action": "delete",
      "title": "University Meeting"
    }
    ```
    """
    result = delete_event(body.title, event_id=body.id)

    if not result["success"]:
        raise HTTPException(status_code=404, detail=result["message"])

    return result


@router.post("/import-file")
async def import_file(file: UploadFile = File(...), token: str = Depends(verify_token)):
    """
    Add the events in an uploaded .ics file as regular, editable events.

    One-time import: the file is not kept, and events already on the calendar are not added twice.
    """
    # Read one byte past the limit so an oversized file is detected without loading it all
    data = await file.read(MAX_FEED_BYTES + 1)

    try:
        return import_events_file(data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/health")
def health():
    """Health check endpoint."""
    return {"status": "ok", "service": "calendar"}
