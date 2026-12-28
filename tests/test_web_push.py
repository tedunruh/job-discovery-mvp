"""SC-94: web push keys, who may be sent to, the send, and turning a device on and off (no network or database)."""
import base64
import os
import unittest
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

import webpush
from dashboard import alerts
from dashboard import app as dapp

GOOD = "https://fcm.googleapis.com/fcm/send/abc123"


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def a_key():
    return b64(ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big"))


def a_subscription(endpoint=GOOD):
    point = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"id": 1, "endpoint": endpoint, "p256dh": b64(point), "auth": b64(os.urandom(16))}


class Keys(unittest.TestCase):
    def test_the_public_key_is_worked_out_from_the_private_one(self):
        with mock.patch.dict(os.environ, {"VAPID_PRIVATE_KEY": a_key()}):
            raw = webpush.public_key()
        self.assertEqual(len(base64.urlsafe_b64decode(raw + "=")), 65)

    def test_no_key_or_a_bad_one_switches_alerts_off(self):
        for value in ("", "not a key"):
            with mock.patch.dict(os.environ, {"VAPID_PRIVATE_KEY": value}):
                self.assertFalse(webpush.configured(), value)

    def test_only_the_browser_makers_push_services(self):
        for url, ok in ((GOOD, True), ("https://web.push.apple.com/QGh", True),
                        ("https://updates.push.services.mozilla.com/wpush/v2/x", True),
                        ("https://wns2-bn1p.notify.windows.com/w/?token=x", True),
                        ("http://fcm.googleapis.com/x", False), ("https://example.com/x", False),
                        ("https://fcm.googleapis.com.example.com/x", False), ("https://127.0.0.1/x", False),
                        ("https://user@fcm.googleapis.com/x", False), ("https://fcm.googleapis.com:8443/x", False),
                        ("", False), (None, False)):
            self.assertEqual(webpush.allowed_endpoint(url), ok, url)


class Sending(unittest.TestCase):
    def send(self, status):
        answer = mock.Mock(status_code=status, text="", reason="", headers={})
        with mock.patch.dict(os.environ, {"VAPID_PRIVATE_KEY": a_key()}), \
             mock.patch("requests.post", return_value=answer) as post:
            return webpush.send(a_subscription(), "Title", "Body", "/?settings=1"), post

    def test_sent_and_encrypted(self):
        result, post = self.send(201)
        self.assertEqual(result, "sent")
        self.assertNotIn(b"Title", post.call_args.kwargs["data"])

    def test_a_dropped_subscription_is_gone(self):
        self.assertEqual(self.send(410)[0], "gone")
        self.assertEqual(self.send(404)[0], "gone")

    def test_another_refusal_is_a_failure(self):
        self.assertEqual(self.send(500)[0], "failed")

    def test_an_address_that_is_not_a_push_service_is_never_posted_to(self):
        with mock.patch.dict(os.environ, {"VAPID_PRIVATE_KEY": a_key()}), mock.patch("requests.post") as post:
            self.assertEqual(webpush.send(a_subscription("https://example.com/x"), "t", "b", "/"), "failed")
        post.assert_not_called()


class Routes(unittest.TestCase):
    def setUp(self):
        self.client = dapp.app.test_client()
        self.client.set_cookie(dapp.SESSION_COOKIE, "t")
        patches = [mock.patch.object(dapp, "get_conn"), mock.patch.object(dapp, "get_session_user", lambda c, t: (7, False)),
                   mock.patch.object(alerts, "get_conn"), mock.patch.object(alerts, "get_push_subscriptions", lambda c, u: [])]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def body(self, endpoint=GOOD):
        sub = a_subscription(endpoint)
        return {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}, "device": "iPhone"}

    def test_turning_on_saves_the_device_for_the_signed_in_person(self):
        with mock.patch.object(alerts, "save_push_subscription") as save:
            self.assertEqual(self.client.post("/alerts/on", json=self.body()).status_code, 200)
        self.assertEqual((save.call_args.args[1], save.call_args.args[2], save.call_args.args[5]), (7, GOOD, "iPhone"))

    def test_a_made_up_address_or_a_form_post_is_refused(self):
        with mock.patch.object(alerts, "save_push_subscription") as save:
            self.assertEqual(self.client.post("/alerts/on", json=self.body("https://example.com/x")).status_code, 400)
            self.assertEqual(self.client.post("/alerts/on", data={"endpoint": GOOD}).status_code, 400)
        save.assert_not_called()

    def test_turning_off_names_the_person_as_well_as_the_device(self):
        with mock.patch.object(alerts, "delete_push_subscription") as delete:
            self.assertEqual(self.client.post("/alerts/off", json={"id": 3}).status_code, 200)
            self.assertEqual(self.client.post("/alerts/off", json={"id": "3"}).status_code, 400)
        self.assertEqual(delete.call_args_list[0].args[1:], (7, 3))
        self.assertEqual(delete.call_count, 1)

    def test_signed_out_nobody_can_read_or_change_devices(self):
        client = dapp.app.test_client()
        for method, path in (("get", "/alerts/state"), ("post", "/alerts/on"), ("post", "/alerts/off"), ("post", "/alerts/test")):
            response = getattr(client, method)(path)
            self.assertEqual(response.status_code, 302, path)
            self.assertIn("/login", response.headers["Location"])

    def test_the_app_files_are_public(self):
        client = dapp.app.test_client()
        self.assertEqual(client.get("/manifest.webmanifest").get_json()["display"], "standalone")
        response = client.get("/sw.js")
        self.assertEqual((response.status_code, response.headers["Cache-Control"]), (200, "no-cache"))
        response.close()


if __name__ == "__main__":
    unittest.main()
