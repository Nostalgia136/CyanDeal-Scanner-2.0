import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from telegram_sender import send_photo


class _FakeResponse:
    def __init__(self, body, headers=None):
        self._body = body
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size=-1):
        return self._body if size is None or size < 0 else self._body[:size]


class TelegramSenderTests(unittest.TestCase):
    def test_uploads_photo_bytes_when_telegram_cannot_fetch_remote_url(self):
        rejected = HTTPError(
            "https://api.telegram.org/botTOKEN/sendPhoto",
            400,
            "Bad Request",
            {},
            io.BytesIO(b'{"ok":false,"description":"failed to get HTTP URL content"}'),
        )
        image = _FakeResponse(
            b"\xff\xd8\xfffake-jpeg-data",
            {"Content-Type": "image/jpeg"},
        )
        sent = _FakeResponse(
            json.dumps({"ok": True, "result": {"message_id": 1}}).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        with patch(
            "telegram_sender.urllib.request.urlopen",
            side_effect=[rejected, image, sent],
        ) as open_url:
            result = send_photo(
                "TOKEN", "-100123", "https://cdn.example/photo.jpg",
                "Test caption", url="https://www.lazada.vn/item",
            )

        self.assertTrue(result["ok"])
        self.assertEqual(open_url.call_count, 3)
        upload_request = open_url.call_args_list[2].args[0]
        self.assertIn("multipart/form-data", upload_request.headers["Content-type"])
        self.assertIn(b'name="photo"; filename="photo.jpg"', upload_request.data)
        self.assertIn(b"fake-jpeg-data", upload_request.data)
        self.assertIn(b"reply_markup", upload_request.data)

    def test_keeps_fast_url_send_when_telegram_accepts_photo_url(self):
        sent = _FakeResponse(
            json.dumps({"ok": True, "result": {"message_id": 2}}).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        with patch("telegram_sender.urllib.request.urlopen", return_value=sent) as open_url:
            result = send_photo(
                "TOKEN", "-100123", "https://cdn.example/photo.jpg", "Test"
            )
        self.assertTrue(result["ok"])
        open_url.assert_called_once()


if __name__ == "__main__":
    unittest.main()
