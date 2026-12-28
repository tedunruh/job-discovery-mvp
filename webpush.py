"""Web push (SC-94): the key, who may be sent to, and the send. Shared by the dashboard and the collector.

One secret, VAPID_PRIVATE_KEY (32 bytes, base64url). The public half a browser needs is worked out from it, so there is
only one value to set. Without the key nothing about alerts is shown or sent."""
import base64
import json
import os
import re
from urllib.parse import urlsplit

import requests

# A browser hands us the address to post to. Only the browser makers' own push services are accepted, so a made-up
# "subscription" can never make Scout post to some other server.
PUSH_HOSTS = ("fcm.googleapis.com", "push.apple.com", "push.services.mozilla.com", "notify.windows.com")
SUBJECT = "https://www.scoutmypath.com"
KEEP_SECONDS = 86400   # a phone that is off for more than a day does not get yesterday's alert
_HOST = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)+")


def private_key():
    return os.environ.get("VAPID_PRIVATE_KEY", "").strip()


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def public_key():
    """The browser's applicationServerKey, or "" when there is no usable private key."""
    raw = private_key()
    if not raw:
        return ""
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        secret = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
        if len(secret) != 32 or _b64(secret) != raw.rstrip("="):
            raise ValueError
        number = int.from_bytes(secret, "big")
        key = ec.derive_private_key(number, ec.SECP256R1())
        return _b64(key.public_key().public_bytes(serialization.Encoding.X962,
                                                  serialization.PublicFormat.UncompressedPoint))
    except Exception as e:  # noqa: BLE001 - a bad key switches alerts off, it never breaks a page or a run
        print(f"VAPID_PRIVATE_KEY is not usable: {type(e).__name__}")
        return ""


def configured():
    return bool(public_key())


def allowed_endpoint(url):
    """Strict on purpose: urlsplit and the library that connects read odd addresses differently (a backslash ends the
    host for one and not the other), so anything unusual is refused rather than interpreted."""
    if not isinstance(url, str) or len(url) > 2000 or any(not "!" <= c <= "~" or c == "\\" for c in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = parts.netloc.lower()
    host = host[:-4] if host.endswith(":443") else host
    return (parts.scheme == "https" and bool(_HOST.fullmatch(host))
            and any(host == h or host.endswith("." + h) for h in PUSH_HOSTS))


class _NoRedirects:
    """A push service never needs to send us on; following would let an answer pick the next server."""

    def post(self, *args, **kwargs):
        return requests.post(*args, **{**kwargs, "allow_redirects": False})


def send(sub, title, body, url):
    """One notification to one device. "sent", "gone" (the browser dropped the subscription: forget it) or "failed".
    `url` is a path on Scout; a tap opens it. Never raises, and never prints the address or the key."""
    if not configured() or not allowed_endpoint(sub["endpoint"]):
        return "failed"
    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        print("web push: pywebpush is not installed")
        return "failed"
    try:
        webpush(subscription_info={"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
                data=json.dumps({"title": title, "body": body, "url": url}), vapid_private_key=private_key(),
                vapid_claims={"sub": SUBJECT}, ttl=KEEP_SECONDS, timeout=10,
                requests_session=_NoRedirects())
        return "sent"
    except WebPushException as e:
        status = getattr(e.response, "status_code", None)
        if status in (404, 410):
            return "gone"
        print(f"web push refused: status {status}")
        return "failed"
    except Exception as e:  # noqa: BLE001
        print(f"web push failed: {type(e).__name__}")
        return "failed"
