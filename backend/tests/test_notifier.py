import pytest
from fastapi import HTTPException

from server.routers import notifier


def test_not_configured_returns_503(monkeypatch):
    monkeypatch.setattr(notifier, "NOTIFIER_URL", "")
    with pytest.raises(HTTPException) as err:
        notifier._call_notifier("GET", "/vapid-public-key")
    assert err.value.status_code == 503


def test_unreachable_notifier_returns_502(monkeypatch):
    # Port 9 is closed here, so the connection is refused straight away
    monkeypatch.setattr(notifier, "NOTIFIER_URL", "http://127.0.0.1:9")
    with pytest.raises(HTTPException) as err:
        notifier._call_notifier("GET", "/vapid-public-key")
    assert err.value.status_code == 502
