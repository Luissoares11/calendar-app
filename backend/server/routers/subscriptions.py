from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from typing import Optional

from server.auth import verify_token
from app.features.subscriptions import (
    create_subscription,
    delete_subscription,
    list_subscriptions,
    sync_subscription,
)

router = APIRouter(prefix="/subscriptions", tags=["subscriptions"])


class SubscriptionCreate(BaseModel):
    url: str = Field(..., description="https iCal feed URL, e.g. https://www.vlr.gg/event/ical/3207")
    name: Optional[str] = Field(default=None, description="Defaults to the feed's X-WR-CALNAME")
    event_type: str = Field(default="valorant", description="Type given to imported events")


@router.post("")
def add_subscription(body: SubscriptionCreate, token: str = Depends(verify_token)):
    """Subscribe to a feed and import its events right away."""
    try:
        return create_subscription(body.url, body.name, body.event_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("")
def get_subscriptions(token: str = Depends(verify_token)):
    """All subscriptions with their last sync status and how many events they have."""
    return list_subscriptions()


@router.post("/{sub_id}/sync")
def sync_now(sub_id: int, token: str = Depends(verify_token)):
    if not any(s["id"] == sub_id for s in list_subscriptions()["subscriptions"]):
        raise HTTPException(status_code=404, detail="Subscription not found.")
    return sync_subscription(sub_id)


@router.delete("/{sub_id}")
def remove_subscription(sub_id: int, token: str = Depends(verify_token)):
    """Remove the subscription and the events imported from it."""
    result = delete_subscription(sub_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Subscription not found.")
    return result
