import base64
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image
from requests.exceptions import ReadTimeout, SSLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from vision_check import image_part, request_json


def response(status):
    result = Mock(status_code=status)
    result.json.return_value = {"choices": [{"message": {"content": '{"status":"held"}'}}]}
    return result


class VisionTransportTests(unittest.TestCase):
    def request(self, outcomes, retry):
        with patch("vision_check.requests.Session.post", side_effect=outcomes) as post:
            result = request_json("https://example.com/v1/chat/completions", "demo", "token",
                                  "test", [], on_retry=retry)
        return result, post.call_count

    def test_reconnects_after_timeout_eof_or_service_unavailable(self):
        for transient, reason in (
            (ReadTimeout(), "ReadTimeout"),
            (SSLError("unexpected_eof"), "SSLError"),
            (response(503), "HTTP 503"),
        ):
            with self.subTest(reason=reason):
                retry = Mock()
                result, calls = self.request([transient, response(200)], retry)
                self.assertEqual(result, {"status": "held"})
                self.assertEqual(calls, 2)
                retry.assert_called_once_with(reason)

    def test_reports_timeout_after_one_retry(self):
        retry = Mock()
        with self.assertRaises(ReadTimeout):
            self.request([ReadTimeout(), ReadTimeout()], retry)
        retry.assert_called_once_with("ReadTimeout")

    def test_does_not_resend_permission_or_certificate_errors(self):
        for outcome, exception in (
            (response(403), ValueError),
            (SSLError("certificate_verify_failed"), SSLError),
        ):
            with self.subTest(exception=exception):
                retry = Mock()
                with self.assertRaises(exception):
                    self.request([outcome], retry)
                retry.assert_not_called()

    def test_image_payload_is_jpeg_and_source_is_preserved(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "camera.png"
            Image.new("RGB", (16, 16), "blue").save(path)
            png = path.read_bytes()
            header, payload = image_part(path)["image_url"]["url"].split(",", 1)
            self.assertEqual(header, "data:image/jpeg;base64")
            self.assertTrue(base64.b64decode(payload).startswith(b"\xff\xd8"))
            self.assertEqual(path.read_bytes(), png)


if __name__ == "__main__":
    unittest.main()
