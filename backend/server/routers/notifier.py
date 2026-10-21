import json
import os
import urllib.error
import urllib.request

from fastapi import APIRouter, Depends, HTTPException

from server.auth import verify_token

router = APIRouter(prefix="/notifier", tags=["notifier"])

# Set on the server only. The browser never sees the notifier token.
NOTIFIER_URL = os.getenv("NOTIFIER_URL", "").rstrip("/")
NOTIFIER_TOKEN = os.getenv("NOTIFIER_TOKEN", "")
TIMEOUT_SECONDS = 10


def _call_notifier(method: str, path: str, body: dict | None = None, authorized: bool = False) -> dict:
    """Forward a request to notifier-service and return its JSON reply."""
    if not NOTIFIER_URL:
        raise HTTPException(status_code=503, detail="Notifications are not configured on the server.")

    headers = {"Content-Type": "application/json"}
    if authorized:
        headers["Authorization"] = f"Bearer {NOTIFIER_TOKEN}"
    data = json.dumps(body).encode() if body is not None else None

    request = urllib.request.Request(f"{NOTIFIER_URL}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Notifier replied with status {e.code}.")
    except (urllib.error.URLError, TimeoutError):
        raise HTTPException(status_code=502, detail="Notifier is unreachable.")


@router.get("/vapid-public-key")
def vapid_public_key():
    """Public key the browser needs to subscribe. Not secret."""
    return _call_notifier("GET", "/vapid-public-key")


@router.post("/subscribe")
def subscribe(body: dict, token: str = Depends(verify_token)):
    """Store this device's push subscription with the notifier."""
    return _call_notifier("POST", "/subscribe", body, authorized=True)
