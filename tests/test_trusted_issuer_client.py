import json
import unittest
import urllib.error

from trusted_issuer_client import DeviceIssuerError, TrustedDeviceIssuerClient


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
    def read(self):
        return json.dumps(self.payload).encode("utf-8")
    def __enter__(self):
        return self
    def __exit__(self, *_args):
        return False


class TrustedIssuerClientTests(unittest.TestCase):
    def test_requires_https_endpoint(self):
        for url in ("", "http://issuer.example", "not-a-url"):
            with self.subTest(url=url), self.assertRaises(DeviceIssuerError):
                TrustedDeviceIssuerClient(url)

    def test_rejects_url_with_embedded_credentials_or_query(self):
        for url in (
            "https://user:pass@issuer.example",
            "https://issuer.example?token=secret",
        ):
            with self.subTest(url=url), self.assertRaises(DeviceIssuerError):
                TrustedDeviceIssuerClient(url)

    def test_create_session_posts_owner_token_and_validates_session(self):
        calls = []
        def opener(request, timeout=20):
            calls.append((request, timeout))
            return FakeResponse({
                "uid": "firebase-owner",
                "id_token": "claimed-id-token",
                "refresh_token": "claimed-refresh-token",
                "expires_in": "3600",
                "device": {"role": "preferred"},
            })
        client = TrustedDeviceIssuerClient("https://issuer.example/", opener=opener)
        result = client.create_session("owner-id-token", "a" * 32, "PC Home", "S" * 43)
        request, timeout = calls[0]
        self.assertEqual(request.full_url, "https://issuer.example/v1/session")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(timeout, 20)
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["id_token"], "owner-id-token")
        self.assertEqual(body["device_id"], "a" * 32)
        self.assertEqual(body["device_secret"], "S" * 43)
        self.assertEqual(result["uid"], "firebase-owner")
        self.assertEqual(result["id_token"], "claimed-id-token")
        self.assertEqual(result["device"]["role"], "preferred")

    def test_rejects_incomplete_session(self):
        client = TrustedDeviceIssuerClient(
            "https://issuer.example",
            opener=lambda *_args, **_kwargs: FakeResponse({"uid": "owner"}),
        )
        with self.assertRaises(DeviceIssuerError):
            client.create_session("owner-token", "a" * 32, "PC", "S" * 43)

    def test_pairing_code_creation_and_redeem(self):
        calls = []
        def opener(request, timeout=20):
            calls.append(json.loads(request.data.decode("utf-8")))
            if request.full_url.endswith("/v1/pairing/create"):
                return FakeResponse({"pairing_code": "A" * 20, "expires_in": 300})
            return FakeResponse({
                "uid": "owner", "id_token": "claimed", "refresh_token": "refresh",
                "expires_in": 3600,
            })
        client = TrustedDeviceIssuerClient("https://issuer.example", opener=opener)
        self.assertEqual(client.create_pairing_code("token", "b" * 32, "S" * 43)["pairing_code"], "A" * 20)
        session = client.redeem_pairing_code("token", "c" * 32, "Laptop", "A" * 20, "T" * 43)
        self.assertEqual(session["uid"], "owner")
        self.assertEqual(calls[1]["pairing_code"], "A" * 20)

    def test_http_errors_do_not_echo_request_tokens(self):
        def opener(_request, timeout=20):
            raise urllib.error.HTTPError(
                "https://issuer.example/v1/session", 403, "Forbidden", {},
                __import__("io").BytesIO(b'{"error":"Device has been revoked."}'),
            )
        client = TrustedDeviceIssuerClient("https://issuer.example", opener=opener)
        with self.assertRaises(DeviceIssuerError) as caught:
            client.create_session("very-secret-owner-token", "d" * 32, "PC", "S" * 43)
        self.assertIn("revoked", str(caught.exception))
        self.assertNotIn("very-secret-owner-token", str(caught.exception))

    def test_list_and_revoke_devices(self):
        calls = []
        def opener(request, timeout=20):
            calls.append(request.full_url)
            if request.full_url.endswith("/v1/devices"):
                return FakeResponse({"devices": [{"device_id": "x"}]})
            return FakeResponse({"revoked": True})
        client = TrustedDeviceIssuerClient("https://issuer.example", opener=opener)
        self.assertEqual(len(client.list_devices("token", "e" * 32, "S" * 43)), 1)
        self.assertTrue(client.revoke_device("token", "e" * 32, "f" * 32, "S" * 43))
        self.assertEqual(calls, [
            "https://issuer.example/v1/devices",
            "https://issuer.example/v1/devices/revoke",
        ])


if __name__ == "__main__":
    unittest.main()
