import unittest
from unittest import mock

import webpush


class Addresses(unittest.TestCase):
    def test_the_browser_makers_addresses_pass(self):
        for url in ("https://web.push.apple.com/QNabc", "https://fcm.googleapis.com/fcm/send/a:APA91b",
                    "https://updates.push.services.mozilla.com/wpush/v2/gAAA", "https://wns2-by3p.notify.windows.com/w/?token=a%2bb",
                    "https://web.push.apple.com:443/x"):
            self.assertTrue(webpush.allowed_endpoint(url), url)

    def test_anything_that_could_reach_elsewhere_is_refused(self):
        for url in ("https://127.0.0.1\\.push.apple.com/x", "https://evil.test\\.push.apple.com/x", "https://evil.test/x",
                    "https://a@web.push.apple.com/x", "https://evil.test#.push.apple.com", "https://evil.test%2f.push.apple.com/x",
                    "https://[::1].push.apple.com/x", "http://web.push.apple.com/x", "https://web.push.apple.com:8443/x",
                    "https://web.push.apple.com/a b", "https://web.push.apple.com/\x00", "https://push.apple.com.evil.test/x", "", None):
            self.assertFalse(webpush.allowed_endpoint(url), repr(url))

    def test_a_redirect_is_never_followed(self):
        with mock.patch.object(webpush.requests, "post") as post:
            webpush._NoRedirects().post("https://web.push.apple.com/x", data=b"")
        self.assertFalse(post.call_args.kwargs["allow_redirects"])


if __name__ == "__main__":
    unittest.main()
