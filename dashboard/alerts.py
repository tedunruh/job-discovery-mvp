"""Job alerts on the person's own devices (SC-94, design SC-95): the installable app's files, and turning a device on,
off and testing it. The state the Settings dialog shows is read by field-guide/js/alerts.js."""
import os
from zoneinfo import ZoneInfo

from flask import g, jsonify, request, send_from_directory

import webpush
from db.db import (clear_queued_alert_emails, delete_push_endpoint, delete_push_subscription, get_conn,
                   get_push_subscriptions, save_push_subscription)

LOCAL_TZ = ZoneInfo("America/Chicago")
DEVICE_NAME_LIMIT = 60
TEST_TITLE = "Alerts are working"
TEST_BODY = "This is how I'll reach you on this device."

MANIFEST = {
    "name": "Scout", "short_name": "Scout", "id": "/", "start_url": "/", "scope": "/", "display": "standalone",
    "background_color": "#faf9f7", "theme_color": "#faf9f7",
    "icons": [{"src": f"/static/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png"} for n in (192, 512)],
}


def _with_conn(work):
    conn = get_conn()
    try:
        result = work(conn)
        conn.commit()
        return result
    finally:
        conn.close()


def _devices(user_id):
    rows = _with_conn(lambda conn: get_push_subscriptions(conn, user_id))
    return [{"id": r["id"], "name": r["device"], "endpoint": r["endpoint"],
             "since": r["created_at"].astimezone(LOCAL_TZ).strftime("%b %-d")} for r in rows]


def _text(value, limit):
    return "".join(c for c in value if c.isprintable()).strip()[:limit] if isinstance(value, str) else ""


def register_alerts(app, require_login):
    app.context_processor(lambda: {"push_ready": webpush.configured})

    @app.route("/manifest.webmanifest")
    def web_manifest():
        response = jsonify(MANIFEST)
        response.mimetype = "application/manifest+json"
        return response

    @app.route("/sw.js")
    def service_worker():
        # At the root so it covers the whole site; asked for again each time so a fix reaches phones.
        response = send_from_directory(app.static_folder, "sw.js", mimetype="text/javascript")
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.route("/alerts/state")
    @require_login
    def alerts_state():
        return jsonify(key=webpush.public_key(), devices=_devices(g.user_id), emails=os.environ.get("ALERT_EMAILS") == "1")

    @app.route("/alerts/on", methods=["POST"])
    @require_login
    def alerts_on():
        # JSON only: another site cannot send it with this person's cookie without the browser asking first.
        data = request.get_json(silent=True) if request.is_json else None
        data = data if isinstance(data, dict) else {}
        keys = data.get("keys") if isinstance(data.get("keys"), dict) else {}
        endpoint = _text(data.get("endpoint"), 2001)
        p256dh, auth = _text(keys.get("p256dh"), 200), _text(keys.get("auth"), 100)
        device = _text(data.get("device"), DEVICE_NAME_LIMIT) or "A device"
        if not (webpush.allowed_endpoint(endpoint) and p256dh and auth):
            return jsonify(error="not a subscription"), 400
        def turn_on(conn):
            save_push_subscription(conn, g.user_id, endpoint, p256dh, auth, device)
            clear_queued_alert_emails(conn, g.user_id)

        _with_conn(turn_on)
        return jsonify(devices=_devices(g.user_id))

    @app.route("/alerts/off", methods=["POST"])
    @require_login
    def alerts_off():
        data = request.get_json(silent=True) if request.is_json else None
        number = data.get("id") if isinstance(data, dict) else None
        if not isinstance(number, int):
            return jsonify(error="which device?"), 400
        _with_conn(lambda conn: delete_push_subscription(conn, g.user_id, number))
        return jsonify(devices=_devices(g.user_id))

    @app.route("/alerts/test", methods=["POST"])
    @require_login
    def alerts_test():
        if not request.is_json:
            return jsonify(error="not allowed"), 400
        sent = 0
        for row in _with_conn(lambda conn: get_push_subscriptions(conn, g.user_id)):
            result = webpush.send(row, TEST_TITLE, TEST_BODY, "/?settings=1")
            if result == "sent":
                sent += 1
            elif result == "gone":
                _with_conn(lambda conn, e=row["endpoint"]: delete_push_endpoint(conn, e))
        return jsonify(sent=sent, devices=_devices(g.user_id))
