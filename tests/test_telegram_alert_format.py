import io
import json
import unittest
from unittest.mock import patch

from telegram_sender import send_photo


class _Response:
    def __init__(self, body):
        self.body = body
        self.headers = {"Content-Type": "application/json"}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, *_args):
        return self.body


class TelegramKeyboardTests(unittest.TestCase):
    def test_photo_accepts_multiple_product_buttons_and_expand_callback(self):
        response = _Response(json.dumps({
            "ok": True, "result": {"message_id": 10}
        }).encode())
        keyboard = [
            [{"text": "🛒 MUA NGAY 1", "url": "https://www.lazada.vn/item-one"}],
            [{"text": "🛒 MUA NGAY 2", "url": "https://shopee.vn/item-two"}],
            [{"text": "📖 Xem thêm", "callback_data": "more:abc123"}],
        ]
        with patch("telegram_sender.urllib.request.urlopen", return_value=response) as open_url:
            result = send_photo(
                "TOKEN", "-100123", "https://cdn.example/image.jpg",
                "Deal ngắn", keyboard=keyboard,
            )
        self.assertTrue(result["ok"])
        payload = dict(
            part.split("=", 1)
            for part in open_url.call_args.args[0].data.decode().split("&")
        )
        markup = json.loads(__import__("urllib.parse").parse.unquote_plus(payload["reply_markup"]))
        self.assertEqual(len(markup["inline_keyboard"]), 3)
        self.assertEqual(markup["inline_keyboard"][2][0]["callback_data"], "more:abc123")


if __name__ == "__main__":
    unittest.main()
