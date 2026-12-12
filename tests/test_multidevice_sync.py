import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from multidevice_sync import (
    FirebaseRealtimeClient,
    FirebaseSession,
    SyncNotConfigured,
    SyncSettings,
    new_device_id,
    save_session,
    load_session,
    clear_session,
)


class FakeHeaders(dict):
    pass


class FakeResponse:
    def __init__(self, payload=None, headers=None):
        self.payload = payload or {}
        self.headers = FakeHeaders(headers or {})

    def read(self):
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class MultiDeviceSyncTests(unittest.TestCase):
    def test_settings_require_firebase_and_google_configuration(self):
        with self.assertRaises(SyncNotConfigured):
            SyncSettings("", "", "").validate()

    def test_settings_reject_non_https_database_url(self):
        with self.assertRaises(SyncNotConfigured):
            SyncSettings("api-key", "http://example.test", "google-client").validate()

    def test_device_id_is_stable_and_created_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "device.id"
            first = new_device_id(path)
            second = new_device_id(path)
            self.assertEqual(first, second)
            self.assertEqual(len(first), 32)

    def test_firebase_session_accepts_signin_response(self):
        session = FirebaseSession.from_auth_response({
            "localId": "uid-1",
            "email": "user@example.com",
            "displayName": "Cyan User",
            "idToken": "id-token",
            "refreshToken": "refresh-token",
            "expiresIn": "3600",
        })
        self.assertEqual(session.uid, "uid-1")
        self.assertEqual(session.email, "user@example.com")
        self.assertEqual(session.id_token, "id-token")
        self.assertEqual(session.refresh_token, "refresh-token")

    def test_firebase_session_accepts_refresh_response(self):
        session = FirebaseSession.from_auth_response({
            "user_id": "uid-2",
            "id_token": "new-id-token",
            "refresh_token": "new-refresh-token",
            "expires_in": "3600",
        })
        self.assertEqual(session.uid, "uid-2")
        self.assertEqual(session.id_token, "new-id-token")

    def test_lease_acquisition_uses_etag_and_if_match(self):
        calls = []

        def opener(request, timeout=25):
            calls.append(request)
            if request.get_method() == "GET":
                self.assertEqual(request.get_header("X-firebase-etag"), "true")
                self.assertEqual(request.get_header("Authorization"), "Bearer id-token")
                return FakeResponse({"expires_at": 100}, {"ETag": '"v1"'})
            self.assertEqual(request.get_method(), "PUT")
            self.assertEqual(request.get_header("If-match"), '"v1"')
            body = json.loads(request.data.decode("utf-8"))
            self.assertEqual(body["device_id"], "device-a")
            return FakeResponse(body, {"ETag": '"v2"'})

        client = FirebaseRealtimeClient(
            "https://example-default-rtdb.firebaseio.com",
            "id-token",
            opener=opener,
        )
        self.assertTrue(client.acquire_lease(
            "uid", "device-a", "lease-a", now=200, ttl_seconds=45
        ))
        self.assertEqual(len(calls), 2)

    def test_lease_is_not_stolen_while_another_device_lease_is_live(self):
        calls = []

        def opener(request, timeout=25):
            calls.append(request)
            return FakeResponse(
                {"device_id": "device-a", "lease_id": "lease-a", "expires_at": 500},
                {"ETag": '"v1"'},
            )

        client = FirebaseRealtimeClient(
            "https://example-default-rtdb.firebaseio.com",
            "id-token",
            opener=opener,
        )
        self.assertFalse(client.acquire_lease(
            "uid", "device-b", "lease-b", now=200
        ))
        self.assertEqual(len(calls), 1)

    def test_lease_refuses_to_run_without_etag(self):
        def opener(request, timeout=25):
            return FakeResponse({"expires_at": 0}, {})

        client = FirebaseRealtimeClient(
            "https://example-default-rtdb.firebaseio.com",
            "id-token",
            opener=opener,
        )
        with self.assertRaises(Exception):
            client.acquire_lease("uid", "device-a", "lease-a", now=200)

    def test_renewal_requires_matching_device_and_lease(self):
        def opener(request, timeout=25):
            return FakeResponse(
                {"device_id": "device-a", "lease_id": "lease-a", "expires_at": 500},
                {"ETag": '"v1"'},
            )

        client = FirebaseRealtimeClient(
            "https://example-default-rtdb.firebaseio.com",
            "id-token",
            opener=opener,
        )
        self.assertFalse(client.renew_lease(
            "uid", "device-b", "lease-b", now=200
        ))

    def test_session_is_saved_only_through_secret_store(self):
        session = FirebaseSession(
            uid="uid-1", email="a@example.com", display_name="A",
            id_token="id-secret", refresh_token="refresh-secret", expires_at=9999,
        )
        saved = {}

        def fake_save(value, path):
            saved["value"] = value
            saved["path"] = path

        with patch("multidevice_sync.save_secret", side_effect=fake_save):
            save_session(session, "session.dpapi")
        self.assertEqual(saved["path"], "session.dpapi")
        self.assertIn("refresh-secret", saved["value"])

        with patch("multidevice_sync.load_secret", return_value=saved["value"]):
            loaded = load_session("session.dpapi")
        self.assertEqual(loaded.uid, "uid-1")
        self.assertEqual(loaded.refresh_token, "refresh-secret")

    def test_empty_session_store_returns_none(self):
        with patch("multidevice_sync.load_secret", return_value=""):
            self.assertIsNone(load_session("missing.dpapi"))

    def test_clear_session_removes_local_token_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "session.dpapi"
            path.write_text("encrypted", encoding="utf-8")
            clear_session(path)
            self.assertFalse(path.exists())

    def test_active_lease_cannot_be_reclaimed_with_same_lease_id_from_other_device(self):
        calls = []

        def opener(request, timeout=25):
            calls.append(request)
            return FakeResponse(
                {"device_id": "device-a", "lease_id": "shared-id", "expires_at": 500},
                {"ETag": '"v1"'},
            )

        client = FirebaseRealtimeClient(
            "https://example-default-rtdb.firebaseio.com",
            "id-token",
            opener=opener,
        )
        self.assertFalse(client.acquire_lease(
            "uid", "device-b", "shared-id", now=200
        ))
        self.assertEqual(len(calls), 1)

    def test_expired_lease_cannot_be_renewed(self):
        def opener(request, timeout=25):
            return FakeResponse(
                {"device_id": "device-a", "lease_id": "lease-a", "expires_at": 100},
                {"ETag": '"v1"'},
            )

        client = FirebaseRealtimeClient(
            "https://example-default-rtdb.firebaseio.com",
            "id-token",
            opener=opener,
        )
        self.assertFalse(client.renew_lease(
            "uid", "device-a", "lease-a", now=200
        ))

    def test_release_requires_matching_device_and_lease(self):
        def opener(request, timeout=25):
            return FakeResponse(
                {"device_id": "device-a", "lease_id": "lease-a", "expires_at": 500},
                {"ETag": '"v1"'},
            )

        client = FirebaseRealtimeClient(
            "https://example-default-rtdb.firebaseio.com",
            "id-token",
            opener=opener,
        )
        self.assertFalse(client.release_lease("uid", "device-b", "lease-b"))


if __name__ == "__main__":
    unittest.main()
