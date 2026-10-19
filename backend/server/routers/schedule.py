from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile

from server.auth import verify_token
from app.features.schedule import (
    MAX_UPLOAD_BYTES,
    clear_schedule,
    get_schedule,
    import_schedule,
    parse_ics,
    schedule_range,
)

router = APIRouter(prefix="/schedule", tags=["schedule"])


@router.post("/import")
async def import_file(file: UploadFile = File(...), token: str = Depends(verify_token)):
    """
    Replace the whole schedule with the classes in an .ics file.

    On a malformed file the existing schedule is left untouched.
    """
    # Read one byte past the limit so an oversized file is detected without loading it all
    data = await file.read(MAX_UPLOAD_BYTES + 1)

    try:
        classes = parse_ics(data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return import_schedule(classes)


@router.get("")
def list_classes(
    from_: str | None = Query(None, alias="from", description="First date, YYYY-MM-DD"),
    to: str | None = Query(None, description="Last date, YYYY-MM-DD"),
    token: str = Depends(verify_token),
):
    """Classes between two dates (both optional), sorted by start."""
    try:
        return get_schedule(from_, to)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/range")
def classes_range(token: str = Depends(verify_token)):
    """First and last class date, and the number of classes. Empty if nothing is imported."""
    return schedule_range()


@router.delete("")
def delete_schedule(token: str = Depends(verify_token)):
    return clear_schedule()
