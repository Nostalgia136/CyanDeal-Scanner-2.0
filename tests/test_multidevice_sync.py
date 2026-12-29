import json
import tempfile
import unittest
import urllib.error
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from unittest.mock import patch

from multidevice_sync import (
    FirebaseRealtimeClient,
    CloudConfigSynchronizer,
    FirebaseSession,
    FirebaseSessionManager,
    load_or_create_device_secret,
    GoogleFirebaseAuth,
    SyncNotConfigured,
    SyncSettings,
    new_device_id,
    save_session,
    load_session,
    clear_session,
    export_shared_config,
    merge_shared_config,
    ScannerLeaseController,
    MultiDeviceCoordinator,
    MultiDeviceAccountService,
    ScannerCheckpointSynchronizer,
    merge_checkpoint_states,
    export_checkpoint_state,
    load_public_sync_settings,
    save_public_sync_settings,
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


class DeviceProofSecretTests(unittest.TestCase):
    def test_creates_and_persists_random_installation_secret(self):
        saved = []
        with patch("multidevice_sync.load_secret", return_value=""), patch(
            "multidevice_sync.save_secret", side_effect=lambda value, path: saved.append((value, path))
        ):
            secret = load_or_create_device_secret("fake-device-secret.dpapi")
        self.assertGreaterEqual(len(secret), 40)
        self.assertLessEqual(len(secret), 64)
        self.assertEqual(saved[0][0], secret)

    def test_reuses_existing_installation_secret(self):
        existing = "existing-secret-" + "x" * 32
        with patch("multidevice_sync.load_secret", return_value=existing), patch(
            "multidevice_sync.save_secret"
        ) as save:
            secret = load_or_create_device_secret("fake-device-secret.dpapi")
        self.assertEqual(secret, existing)
        save.assert_not_called()


class MultiDeviceSyncTests(unittest.TestCase):
    def test_one_registered_device_keeps_cloud_sync_disabled(self):
        service = MultiDeviceAccountService.__new__(MultiDeviceAccountService)
        service.devices = {"pc-home": {"role": "preferred", "revoked": False}}
        self.assertFalse(service.sync_enabled)

    def test_second_active_device_enables_cloud_sync(self):
        service = MultiDeviceAccountService.__new__(MultiDeviceAccountService)
        service.devices = {
            "pc-home": {"role": "preferred", "revoked": False},
            "pc-office": {"role": "standby", "revoked": False},
        }
        self.assertTrue(service.sync_enabled)

    def test_revoked_devices_do_not_count_toward_sync_activation(self):
        service = MultiDeviceAccountService.__new__(MultiDeviceAccountService)
        service.devices = {
            "pc-home": {"role": "preferred", "revoked": False},
            "old-pc": {"role": "standby", "revoked": True},
        }
        self.assertFalse(service.sync_enabled)

    def test_settings_require_firebase_and_google_configuration(self):
        with self.assertRaises(SyncNotConfigured):
            SyncSettings("", "", "").validate()

    def test_settings_reject_non_https_database_url(self):
        with self.assertRaises(SyncNotConfigured):
            SyncSettings("api-key", "http://example.test", "google-client").validate()

    def test_settings_reject_non_https_device_issuer_url(self):
        with self.assertRaises(SyncNotConfigured):
            SyncSettings(
                "api-key",
                "https://example-default-rtdb.firebaseio.com",
                "google-client",
                issuer_url="http://issuer.example",
            ).validate()

    def test_public_sync_settings_persist_without_client_secret(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sync_settings.json"
            settings = SyncSettings(
                firebase_api_key="firebase-public-key",
                database_url="https://example-default-rtdb.firebaseio.com",
                google_client_id="desktop-client-id",
                google_client_secret="must-not-be-written",
                issuer_url="https://issuer.example",
            )
            save_public_sync_settings(path, settings)
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn("must-not-be-written", raw)
            self.assertNotIn("client_secret", raw)
            loaded = load_public_sync_settings(path)
            self.assertEqual(loaded["firebase_api_key"], "firebase-public-key")
            self.assertEqual(loaded["google_client_id"], "desktop-client-id")
            self.assertEqual(loaded["issuer_url"], "https://issuer.example")

    def test_device_id_is_stable_and_created_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "device.id"
            first = new_device_id(path)
            second = new_device_id(path)
            self.assertEqual(first, second)
            self.assertEqual(len(first), 32)

    def test_google_signin_uses_pkce_and_firebase_exchange(self):
        requests = []
        responses = iter([
            FakeResponse({"access_token": "google-access"}),
            FakeResponse({
                "localId": "google-uid",
                "email": "person@example.com",
                "displayName": "Cyan User",
                "idToken": "firebase-id-token",
                "refreshToken": "firebase-refresh-token",
                "expiresIn": "3600",
            }),
        ])

        def fake_browser_open(auth_url):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(auth_url).query)
            self.assertEqual(query["code_challenge_method"], ["S256"])
            self.assertIn("openid email profile", query["scope"][0])
            redirect_uri = query["redirect_uri"][0]
            state = query["state"][0]

            def callback():
                time.sleep(0.05)
                with urllib.request.urlopen(
                    redirect_uri + "?" + urllib.parse.urlencode({
                        "state": state, "code": "google-auth-code",
                    }),
                    timeout=5,
                ) as response:
                    response.read()

            threading.Thread(target=callback, daemon=True).start()
            return True

        def fake_opener(request, timeout=25):
            requests.append(request)
            return next(responses)

        auth = GoogleFirebaseAuth(
            SyncSettings("firebase-key", "https://example-default-rtdb.firebaseio.com", "desktop-client"),
            opener=fake_opener,
            browser_open=fake_browser_open,
        )
        session = auth.sign_in(timeout=30)
        self.assertEqual(session.uid, "google-uid")
        self.assertEqual(session.email, "person@example.com")
        self.assertEqual(len(requests), 2)
        google_form = urllib.parse.parse_qs(requests[0].data.decode("utf-8"))
        self.assertEqual(google_form["code"], ["google-auth-code"])
        self.assertIn("code_verifier", google_form)
        firebase_body = json.loads(requests[1].data.decode("utf-8"))
        self.assertIn("providerId=google.com", firebase_body["postBody"])
        self.assertIn("firebase-key", requests[1].full_url)

    def test_firebase_refresh_uses_form_encoded_request(self):
        requests = []

        def fake_opener(request, timeout=25):
            requests.append(request)
            return FakeResponse({
                "user_id": "uid-1",
                "id_token": "new-id-token",
                "refresh_token": "new-refresh-token",
                "expires_in": "3600",
            })

        auth = GoogleFirebaseAuth(
            SyncSettings("firebase-key", "https://example-default-rtdb.firebaseio.com", "desktop-client"),
            opener=fake_opener,
            browser_open=lambda _url: True,
        )
        session = auth.refresh("old-refresh-token")
        self.assertEqual(session.id_token, "new-id-token")
        form = urllib.parse.parse_qs(requests[0].data.decode("utf-8"))
        self.assertEqual(form["grant_type"], ["refresh_token"])
        self.assertEqual(form["refresh_token"], ["old-refresh-token"])

    def test_session_manager_refreshes_expired_firebase_token(self):
        expired = FirebaseSession(
            uid="uid-1", email="user@example.com", display_name="Cyan",
            id_token="old-id", refresh_token="old-refresh", expires_at=1,
        )

        class FakeAuth:
            def __init__(self):
                self.calls = []
            def refresh(self, token):
                self.calls.append(token)
                return FirebaseSession(
                    uid="uid-1", email="", display_name="",
                    id_token="new-id", refresh_token="new-refresh",
                    expires_at=time.time() + 3600,
                )

        auth = FakeAuth()
        with patch("multidevice_sync.load_session", return_value=expired), \
             patch("multidevice_sync.save_session") as save:
            manager = FirebaseSessionManager(auth, "session.dpapi")
            self.assertEqual(manager.get_id_token(), "new-id")
            self.assertEqual(auth.calls, ["old-refresh"])
            saved = save.call_args.args[0]
            self.assertEqual(saved.email, "user@example.com")
            self.assertEqual(saved.display_name, "Cyan")

    def test_session_manager_keeps_valid_token_without_refresh(self):
        valid = FirebaseSession(
            uid="uid-1", email="", display_name="",
            id_token="valid-id", refresh_token="refresh", expires_at=time.time() + 3600,
        )

        class FakeAuth:
            def refresh(self, _token):
                raise AssertionError("valid session should not refresh")

        with patch("multidevice_sync.load_session", return_value=valid):
            manager = FirebaseSessionManager(FakeAuth(), "session.dpapi")
            self.assertEqual(manager.get_id_token(), "valid-id")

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
                self.assertEqual(request.get_header("Authorization"), "Bearer id-token")
                if "/devices/device-a.json" in request.full_url:
                    # Device registration is a read-only eligibility check; only
                    # the active-lease read needs an ETag for conditional acquire.
                    self.assertIsNone(request.get_header("X-firebase-etag"))
                    return FakeResponse({"role": "preferred", "revoked": False}, {"ETag": '"d1"'})
                self.assertEqual(request.get_header("X-firebase-etag"), "true")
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
        self.assertEqual(len(calls), 3)

    def test_lease_is_not_stolen_while_another_device_lease_is_live(self):
        calls = []

        def opener(request, timeout=25):
            calls.append(request)
            if "/devices/device-b.json" in request.full_url:
                return FakeResponse({"role": "standby", "revoked": False}, {"ETag": '"d1"'})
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
        self.assertEqual(len(calls), 2)

    def test_lease_refuses_to_run_without_etag(self):
        def opener(request, timeout=25):
            if "/devices/device-a.json" in request.full_url:
                return FakeResponse({"role": "preferred", "revoked": False}, {"ETag": '"d1"'})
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
            if "/devices/device-b.json" in request.full_url:
                return FakeResponse({"role": "standby", "revoked": False}, {"ETag": '"d1"'})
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
            if "/devices/device-b.json" in request.full_url:
                return FakeResponse({"role": "standby", "revoked": False}, {"ETag": '"d1"'})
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
        self.assertEqual(len(calls), 2)

    def test_expired_lease_cannot_be_renewed(self):
        def opener(request, timeout=25):
            if "/devices/device-a.json" in request.full_url:
                return FakeResponse({"role": "preferred", "revoked": False}, {"ETag": '"d1"'})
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

    def test_shared_config_never_exports_plaintext_bot_token(self):
        encrypted_token = {
            "schema_version": 1,
            "kdf": "pbkdf2-hmac-sha256",
            "iterations": 600000,
            "cipher": "aes-256-gcm",
            "salt": "AAAAAAAAAAAAAAAAAAAAAA",
            "nonce": "AAAAAAAAAAAAAAAA",
            "ciphertext": "AAAAAAAAAAAAAAAAAAAAAA",
        }
        exported = export_shared_config({
            "bot_token": "must-not-leak",
            "telegram_bot_token_encrypted": encrypted_token,
            "chat_id": "-100123",
            "error_chat_id": "-100456",
            "telegram_channels": [{"username": "example", "enabled": True}],
            "local_path": "C:/private",
        }, "device-a", revision=4, updated_at=123)
        self.assertEqual(exported["revision"], 4)
        self.assertNotIn("bot_token", exported["data"])
        self.assertEqual(exported["data"]["telegram_bot_token_encrypted"], encrypted_token)
        self.assertNotIn("local_path", exported["data"])
        self.assertEqual(exported["data"]["chat_id"], "-100123")

    def test_remote_config_merge_preserves_local_token_and_accepts_encrypted_envelope(self):
        local = {"bot_token": "local-secret", "chat_id": "old"}
        encrypted_token = {
            "schema_version": 1,
            "kdf": "pbkdf2-hmac-sha256",
            "iterations": 600000,
            "cipher": "aes-256-gcm",
            "salt": "AAAAAAAAAAAAAAAAAAAAAA",
            "nonce": "AAAAAAAAAAAAAAAA",
            "ciphertext": "AAAAAAAAAAAAAAAAAAAAAA",
        }
        remote = {
            "schema_version": 1,
            "revision": 2,
            "data": {
                "chat_id": "new",
                "telegram_channels": [],
                "telegram_bot_token_encrypted": encrypted_token,
            },
        }
        merged = merge_shared_config(local, remote)
        self.assertEqual(merged["bot_token"], "local-secret")
        self.assertEqual(merged["chat_id"], "new")
        self.assertEqual(merged["telegram_bot_token_encrypted"], encrypted_token)

    def test_device_registry_assigns_preferred_standby_and_temporary(self):
        store = {}
        revision = [0]

        class MemoryClient(FirebaseRealtimeClient):
            def __init__(self):
                pass

            def get(self, path, *, with_etag=False):
                value = store.get(path)
                return value, f'"v{revision[0]}"'

            def put(self, path, value, *, etag=None):
                store[path] = value
                revision[0] += 1
                return value

        client = MemoryClient()
        self.assertEqual(client.register_device("uid", "pc-home", "Máy nhà", now=1), "preferred")
        self.assertEqual(client.register_device("uid", "pc-office", "Máy công ty", now=2), "standby")
        self.assertEqual(client.register_device("uid", "phone", "Điện thoại", now=3), "temporary")
        devices = store["users/uid/devices"]
        self.assertEqual(devices["pc-home"]["role"], "preferred")
        self.assertEqual(devices["pc-office"]["role"], "standby")
        self.assertEqual(devices["phone"]["role"], "temporary")

    def test_device_registry_refuses_fourth_device(self):
        store = {
            "users/uid/devices": {
                "a": {"role": "preferred"},
                "b": {"role": "standby"},
                "c": {"role": "temporary"},
            }
        }

        class MemoryClient(FirebaseRealtimeClient):
            def __init__(self):
                pass

            def get(self, path, *, with_etag=False):
                return store.get(path), '"v1"'

            def put(self, path, value, *, etag=None):
                store[path] = value
                return value

        client = MemoryClient()
        with self.assertRaises(Exception):
            client.register_device("uid", "fourth", "Máy thứ tư", now=4)

    def test_revoked_device_slot_can_be_reused(self):
        store = {
            "users/uid/devices": {
                "home": {"role": "preferred", "revoked": False},
                "old-phone": {"role": "temporary", "revoked": True},
                "office": {"role": "standby", "revoked": False},
            }
        }

        class MemoryClient(FirebaseRealtimeClient):
            def __init__(self):
                pass
            def get(self, path, *, with_etag=False):
                return store.get(path), '"v1"'
            def put(self, path, value, *, etag=None):
                store[path] = value
                return value

        role = MemoryClient().register_device("uid", "new-phone", "New phone", now=100)
        self.assertEqual(role, "temporary")
        self.assertFalse(store["users/uid/devices"]["new-phone"]["revoked"])

    def test_revoked_device_id_cannot_silently_reenroll(self):
        store = {
            "users/uid/devices": {
                "old-device": {
                    "role": "preferred",
                    "revoked": True,
                    "revoked_at": 50,
                },
            }
        }

        class MemoryClient(FirebaseRealtimeClient):
            def __init__(self):
                pass

            def get(self, path, *, with_etag=False):
                return store.get(path), '"v1"'

            def put(self, path, value, *, etag=None):
                store[path] = value
                return value

        client = MemoryClient()
        before = json.loads(json.dumps(store))
        with self.assertRaisesRegex(Exception, "đã bị thu hồi"):
            client.register_device("uid", "old-device", "Máy cũ", now=100)
        self.assertEqual(store, before)
        self.assertTrue(store["users/uid/devices"]["old-device"]["revoked"])

    def test_revoke_device_marks_inactive_device_and_frees_slot(self):
        store = {
            "users/uid/devices": {
                "home": {"role": "preferred", "revoked": False},
                "phone": {"role": "temporary", "revoked": False},
            },
            "users/uid/runtime/active_lease": None,
        }

        class MemoryClient(FirebaseRealtimeClient):
            def __init__(self):
                pass
            def get(self, path, *, with_etag=False):
                return store.get(path), '"v1"'
            def put(self, path, value, *, etag=None):
                store[path] = value
                return value

        client = MemoryClient()
        self.assertTrue(client.revoke_device("uid", "phone", now=200))
        self.assertTrue(store["users/uid/devices"]["phone"]["revoked"])

    def test_revoke_refuses_device_that_still_holds_live_lease(self):
        store = {
            "users/uid/devices": {
                "home": {"role": "preferred", "revoked": False},
            },
            "users/uid/runtime/active_lease": {
                "device_id": "home", "lease_id": "lease-home", "expires_at": 500,
            },
        }

        class MemoryClient(FirebaseRealtimeClient):
            def __init__(self):
                pass
            def get(self, path, *, with_etag=False):
                return store.get(path), '"v1"'

        with self.assertRaises(Exception):
            MemoryClient().revoke_device("uid", "home", now=200)

    def test_push_shared_config_uses_etag_and_safe_projection(self):
        writes = []
        class MemoryClient(FirebaseRealtimeClient):
            def __init__(self):
                pass

            def get(self, path, *, with_etag=False):
                return {"revision": 7}, '"v7"'

            def put(self, path, value, *, etag=None):
                writes.append((path, value, etag))
                return value

        client = MemoryClient()
        snapshot = client.push_shared_config("uid", "device-a", {
            "bot_token": "secret",
            "chat_id": "-100123",
            "telegram_channels": [],
        })
        self.assertEqual(snapshot["revision"], 8)
        self.assertNotIn("bot_token", snapshot["data"])
        self.assertEqual(writes[0][2], '"v7"')

    def test_checkpoint_merge_is_monotonic_and_deduplicates(self):
        local = {
            "channels": {"alpha": {"last_seen_id": 100}, "beta": {"last_seen_id": 10}},
            "sent_fingerprints": {"finger-a": 200, "finger-b": 300},
            "sent_deal_signatures": [
                {"tokens": ["deal"], "prices": [100], "links": [], "timestamp": 200, "kind": "deal"}
            ],
            "error_price_reminder": {
                "started_at": 150, "cooldown_until": 1050,
                "next_alerts": [450, 750], "next_index": 0,
            },
            "telegram_admin_offset": 40,
        }
        remote = {
            "channels": {"alpha": {"last_seen_id": 120}},
            "sent_fingerprints": {"finger-a": 250},
            "sent_deal_signatures": [
                {"tokens": ["deal"], "prices": [100], "links": [], "timestamp": 200, "kind": "deal"}
            ],
            "error_price_reminder": {
                "started_at": 150, "cooldown_until": 1050,
                "next_alerts": [450, 750], "next_index": 1,
            },
            "telegram_admin_offset": 50,
        }
        merged = merge_checkpoint_states(local, remote)
        self.assertEqual(merged["channels"]["alpha"]["last_seen_id"], 120)
        self.assertEqual(merged["channels"]["beta"]["last_seen_id"], 10)
        self.assertEqual(merged["sent_fingerprints"]["finger-a"], 250)
        self.assertEqual(len(merged["sent_deal_signatures"]), 1)
        self.assertEqual(merged["error_price_reminder"]["next_index"], 1)
        self.assertEqual(merged["telegram_admin_offset"], 50)

    def test_checkpoint_projection_bounds_history(self):
        state = {
            "channels": {"alpha": {"last_seen_id": 1, "diagnostics": {"private": "omit"}}},
            "expanded_notifications": {
                str(i): {"timestamp": i, "text": "x" * 4000} for i in range(100)
            },
            "unrelated_secret": "must-not-sync",
        }
        projected = export_checkpoint_state(state)
        self.assertEqual(len(projected["expanded_notifications"]), 50)
        self.assertEqual(len(next(iter(projected["expanded_notifications"].values()))["text"]), 3900)
        self.assertNotIn("unrelated_secret", projected)
        self.assertNotIn("diagnostics", projected["channels"]["alpha"])

    def test_checkpoint_preserves_error_gate_and_purchase_links(self):
        source = {
            "literal_error_gate_started_at": 123.5,
            "expanded_notifications": {
                "abc": {
                    "timestamp": 100,
                    "text": "Deal",
                    "purchase_links": ["https://shop.example/item", "javascript:alert(1)"],
                }
            },
        }
        projected = export_checkpoint_state(source)
        self.assertEqual(projected["literal_error_gate_started_at"], 123.5)
        self.assertEqual(
            projected["expanded_notifications"]["abc"]["purchase_links"],
            ["https://shop.example/item"],
        )
        remote = {"literal_error_gate_started_at": 130}
        merged = merge_checkpoint_states(source, remote)
        self.assertEqual(merged["literal_error_gate_started_at"], 130)

    def test_build468_error_reminder_next_due_survives_checkpoint_projection(self):
        source = {
            "error_price_reminder": {
                "started_at": 100,
                "cooldown_until": 1000,
                "next_due": [400, 700],
                "next_index": 1,
            }
        }
        projected = export_checkpoint_state(source)
        reminder = projected["error_price_reminder"]
        self.assertEqual(reminder["next_due"], [400.0, 700.0])
        self.assertEqual(reminder["next_index"], 1)

        merged = merge_checkpoint_states(source, {})
        self.assertEqual(merged["error_price_reminder"]["next_due"], [400.0, 700.0])
        self.assertEqual(merged["error_price_reminder"]["next_index"], 1)

    def test_checkpoint_synchronizer_publishes_with_etag_and_merges_remote(self):
        store = {
            "users/uid/scanner/checkpoint": {
                "schema_version": 1,
                "state": {"channels": {"alpha": {"last_seen_id": 120}}},
            }
        }
        writes = []
        class MemoryClient(FirebaseRealtimeClient):
            def __init__(self):
                pass
            def get(self, path, *, with_etag=False):
                return store.get(path), '"v1"'
            def put(self, path, value, *, etag=None):
                writes.append((path, value, etag))
                store[path] = value
                return value

        sync = ScannerCheckpointSynchronizer(MemoryClient(), "uid", "device-b")
        merged = sync.publish({"channels": {"alpha": {"last_seen_id": 100}}})
        self.assertEqual(merged["channels"]["alpha"]["last_seen_id"], 120)
        self.assertEqual(writes[0][2], '"v1"')
        self.assertEqual(writes[0][1]["updated_by_device"], "device-b")

    def test_checkpoint_initialization_can_be_required_from_current_leader(self):
        class MemoryClient(FirebaseRealtimeClient):
            def __init__(self):
                self.written = None
            def get(self, path, *, with_etag=False):
                return None, '"v1"'
            def put(self, path, value, *, etag=None):
                self.written = value
                return value

        client = MemoryClient()
        sync = ScannerCheckpointSynchronizer(client, "uid", "device-a")
        with self.assertRaises(Exception):
            sync.initialize({}, allow_initialize=False)
        self.assertEqual(sync.initialize({"channels": {"alpha": {"last_seen_id": 1}}})["channels"]["alpha"]["last_seen_id"], 1)
        self.assertIsNotNone(client.written)

    def test_config_synchronizer_pushes_first_device_snapshot(self):
        class FakeClient:
            snapshot = None

            def pull_shared_config(self, _uid):
                return self.snapshot

            def push_shared_config(self, _uid, _device, local):
                self.snapshot = export_shared_config(local, "device-a")
                return self.snapshot

        client = FakeClient()
        sync = CloudConfigSynchronizer(client, "uid", "device-a")
        local = {"bot_token": "local-secret", "chat_id": "-100123", "telegram_channels": []}
        result = sync.initialize(local)
        self.assertEqual(result["chat_id"], "-100123")
        self.assertNotIn("bot_token", client.snapshot["data"])

    def test_config_synchronizer_pulls_existing_snapshot_for_new_device(self):
        class FakeClient:
            snapshot = {
                "schema_version": 1,
                "revision": 3,
                "data": {"chat_id": "-100999", "telegram_channels": []},
            }

            def pull_shared_config(self, _uid):
                return self.snapshot

            def push_shared_config(self, *_args):
                raise AssertionError("existing cloud settings should be pulled")

        sync = CloudConfigSynchronizer(FakeClient(), "uid", "device-b")
        result = sync.initialize({"bot_token": "local-secret", "chat_id": "old"})
        self.assertEqual(result["chat_id"], "-100999")
        self.assertEqual(result["bot_token"], "local-secret")

    def test_remote_config_rejects_malformed_encrypted_bot_token(self):
        remote = {
            "schema_version": 1,
            "data": {
                "telegram_bot_token_encrypted": {
                    "schema_version": 1,
                    "ciphertext": "plaintext-is-not-an-envelope",
                }
            },
        }
        with self.assertRaises(Exception):
            merge_shared_config({}, remote)

    def test_remote_config_rejects_unknown_schema(self):
        with self.assertRaises(Exception):
            merge_shared_config({}, {"schema_version": 99, "data": {}})

    def test_preferred_device_acquires_without_priority_delay(self):
        class FakeClient:
            def read_control(self, _uid):
                return {"desired_state": "running"}

            def read_handoff_request(self, _uid):
                return None

            def read_active_lease(self, _uid):
                return None

        class FakeLease:
            held = False
            def acquire(self):
                self.held = True
                return True
            def is_valid(self):
                return self.held
            def release(self):
                self.held = False
                return True

        started = []
        coordinator = MultiDeviceCoordinator(
            FakeClient(), "uid", "preferred", "preferred", FakeLease(),
            on_start=lambda: started.append("start"),
            on_stop=lambda: None,
        )
        self.assertTrue(coordinator.reconcile())
        self.assertEqual(started, ["start"])

    def test_standby_waits_before_takeover_to_give_preferred_device_priority(self):
        class FakeClient:
            def read_control(self, _uid):
                return {"desired_state": "running"}
            def read_handoff_request(self, _uid):
                return None
            def read_active_lease(self, _uid):
                return None

        class FakeLease:
            held = False
            def acquire(self):
                self.held = True
                return True
            def is_valid(self):
                return self.held
            def release(self):
                self.held = False
                return True

        started = []
        coordinator = MultiDeviceCoordinator(
            FakeClient(), "uid", "standby", "standby", FakeLease(),
            on_start=lambda: started.append("start"),
            on_stop=lambda: None,
        )
        with patch("multidevice_sync.time.monotonic", return_value=10):
            self.assertFalse(coordinator.reconcile())
        with patch("multidevice_sync.time.monotonic", return_value=13):
            self.assertTrue(coordinator.reconcile())
        self.assertEqual(started, ["start"])

    def test_active_standby_releases_lease_for_preferred_handoff(self):
        class FakeClient:
            def read_control(self, _uid):
                return {"desired_state": "running"}
            def read_handoff_request(self, _uid):
                return {
                    "target_device": "standby",
                    "requested_by": "preferred",
                    "expires_at": time.time() + 500,
                }
            def read_active_lease(self, _uid):
                return {"device_id": "standby", "expires_at": time.time() + 500}

        class FakeLease:
            held = True
            def is_valid(self):
                return True
            def release(self):
                self.held = False
                return True

        stopped = []
        lease = FakeLease()
        coordinator = MultiDeviceCoordinator(
            FakeClient(), "uid", "standby", "standby", lease,
            on_start=lambda: None,
            on_stop=lambda: stopped.append("stop"),
        )
        coordinator._scanner_started = True
        self.assertFalse(coordinator.reconcile())
        self.assertEqual(stopped, ["stop"])
        self.assertFalse(lease.held)

    def test_preferred_device_requests_handoff_when_standby_owns_lease(self):
        class FakeClient:
            def __init__(self):
                self.requested = False
            def read_control(self, _uid):
                return {"desired_state": "running"}
            def read_handoff_request(self, _uid):
                return None
            def read_active_lease(self, _uid):
                return {"device_id": "standby", "expires_at": time.time() + 500}
            def request_priority_handoff(self, *_args):
                self.requested = True
                return {"request_id": "r1"}

        class FakeLease:
            held = False
            def acquire(self):
                raise AssertionError("active lease must not be stolen")
            def is_valid(self):
                return False
            def release(self):
                return False

        client = FakeClient()
        coordinator = MultiDeviceCoordinator(
            client, "uid", "preferred", "preferred", FakeLease(),
            on_start=lambda: None,
            on_stop=lambda: None,
        )
        self.assertFalse(coordinator.reconcile())
        self.assertTrue(client.requested)

    def test_handoff_does_not_release_lease_if_local_worker_fails_to_stop(self):
        class FakeClient:
            def read_control(self, _uid):
                return {"desired_state": "stopped"}

        class FakeLease:
            held = True
            released = False
            def release(self):
                self.released = True
                self.held = False
                return True

        lease = FakeLease()
        def fail_to_stop():
            raise RuntimeError("watcher is still busy")
        coordinator = MultiDeviceCoordinator(
            FakeClient(), "uid", "device-a", "preferred", lease,
            on_start=lambda: None,
            on_stop=fail_to_stop,
        )
        coordinator._scanner_started = True
        with self.assertRaises(RuntimeError):
            coordinator.reconcile()
        self.assertTrue(lease.held)
        self.assertFalse(lease.released)
        self.assertTrue(coordinator._scanner_started)

    def test_global_stop_stops_local_scanner_and_releases_lease(self):
        class FakeClient:
            def read_control(self, _uid):
                return {"desired_state": "stopped"}

        class FakeLease:
            held = True
            def is_valid(self):
                return True
            def release(self):
                self.held = False
                return True

        stopped = []
        lease = FakeLease()
        coordinator = MultiDeviceCoordinator(
            FakeClient(), "uid", "device-a", "preferred", lease,
            on_start=lambda: None,
            on_stop=lambda: stopped.append("stop"),
        )
        coordinator._scanner_started = True
        self.assertFalse(coordinator.reconcile())
        self.assertEqual(stopped, ["stop"])
        self.assertFalse(lease.held)

    def test_coordinator_cannot_reacquire_after_local_shutdown(self):
        class FakeClient:
            def set_desired_state(self, *_args):
                raise AssertionError("closing device must not publish Start")
        class FakeLease:
            held = False
            def release(self):
                return False

        coordinator = MultiDeviceCoordinator(
            FakeClient(), "uid", "device-a", "preferred", FakeLease(),
            on_start=lambda: None,
            on_stop=lambda: None,
        )
        coordinator.release_for_exit()
        with self.assertRaises(Exception):
            coordinator.request_start()
        self.assertFalse(coordinator.reconcile())

    def test_scanner_lease_controller_stops_when_renewal_is_lost(self):
        class FakeClient:
            def acquire_lease(self, *_args, **_kwargs):
                return True

            def renew_lease(self, *_args, **_kwargs):
                return False

            def release_lease(self, *_args, **_kwargs):
                return True

        lost = []
        controller = ScannerLeaseController(
            FakeClient(), "uid", "device-a",
            on_lost=lambda: lost.append("stop"),
        )
        self.assertTrue(controller.acquire())
        self.assertFalse(controller.renew())
        self.assertFalse(controller.held)
        self.assertEqual(lost, ["stop"])

    def test_scanner_lease_controller_invalidates_after_safety_deadline(self):
        class FakeClient:
            def acquire_lease(self, *_args, **_kwargs):
                return True

            def renew_lease(self, *_args, **_kwargs):
                return True

            def release_lease(self, *_args, **_kwargs):
                return True

        lost = []
        controller = ScannerLeaseController(
            FakeClient(), "uid", "device-a",
            ttl_seconds=90, safety_margin_seconds=20,
            on_lost=lambda: lost.append("stop"),
        )
        self.assertTrue(controller.acquire())
        controller._deadline_monotonic = 10
        with patch("multidevice_sync.time.monotonic", return_value=11):
            self.assertFalse(controller.is_valid())
        self.assertFalse(controller.held)
        self.assertEqual(lost, ["stop"])

    def test_scanner_lease_controller_does_not_release_unowned_lease(self):
        class FakeClient:
            def acquire_lease(self, *_args, **_kwargs):
                return False

            def renew_lease(self, *_args, **_kwargs):
                raise AssertionError("must not renew")

            def release_lease(self, *_args, **_kwargs):
                raise AssertionError("must not release")

        controller = ScannerLeaseController(FakeClient(), "uid", "device-b")
        self.assertFalse(controller.acquire())
        self.assertFalse(controller.release())

    def test_global_start_stop_commands_increment_generation(self):
        store = {"users/uid/runtime/control": {"desired_state": "stopped", "generation": 4}}
        class MemoryClient(FirebaseRealtimeClient):
            def __init__(self):
                pass

            def get(self, path, *, with_etag=False):
                return store.get(path), '"v1"'

            def put(self, path, value, *, etag=None):
                store[path] = value
                return value

        client = MemoryClient()
        start = client.set_desired_state("uid", "device-a", "running")
        stop = client.set_desired_state("uid", "device-b", "stopped")
        self.assertEqual(start["generation"], 5)
        self.assertEqual(start["desired_state"], "running")
        self.assertEqual(stop["generation"], 6)
        self.assertEqual(stop["desired_state"], "stopped")

    def test_preferred_device_can_request_handoff_from_standby(self):
        store = {
            "users/uid/devices/preferred": {"role": "preferred"},
            "users/uid/devices/standby": {"role": "standby"},
            "users/uid/runtime/active_lease": {
                "device_id": "standby", "lease_id": "lease-b", "expires_at": 500,
            },
        }
        writes = []
        class MemoryClient(FirebaseRealtimeClient):
            def __init__(self):
                pass

            def get(self, path, *, with_etag=False):
                return store.get(path), '"v1"'

            def put(self, path, value, *, etag=None):
                writes.append((path, value, etag))
                store[path] = value
                return value

        client = MemoryClient()
        request = client.request_priority_handoff(
            "uid", "preferred", now=200
        )
        self.assertEqual(request["requested_by"], "preferred")
        self.assertEqual(request["target_device"], "standby")
        self.assertEqual(writes[0][0], "users/uid/runtime/handoff_request")

    def test_standby_can_request_handoff_from_temporary_device(self):
        store = {
            "users/uid/devices/standby": {"role": "standby"},
            "users/uid/devices/phone": {"role": "temporary"},
            "users/uid/runtime/active_lease": {
                "device_id": "phone", "lease_id": "lease-phone", "expires_at": 500,
            },
        }

        class MemoryClient(FirebaseRealtimeClient):
            def __init__(self):
                pass

            def get(self, path, *, with_etag=False):
                return store.get(path), '"v1"'

            def put(self, path, value, *, etag=None):
                store[path] = value
                return value

        request = MemoryClient().request_priority_handoff("uid", "standby", now=200)
        self.assertEqual(request["requested_by"], "standby")
        self.assertEqual(request["target_device"], "phone")

    def test_temporary_device_cannot_reclaim_from_standby(self):
        store = {
            "users/uid/devices/phone": {"role": "temporary"},
            "users/uid/devices/standby": {"role": "standby"},
            "users/uid/runtime/active_lease": {
                "device_id": "standby", "lease_id": "lease-b", "expires_at": 500,
            },
        }

        class MemoryClient(FirebaseRealtimeClient):
            def __init__(self):
                pass

            def get(self, path, *, with_etag=False):
                return store.get(path), '"v1"'

        self.assertIsNone(
            MemoryClient().request_priority_handoff("uid", "phone", now=200)
        )

    def test_periodic_reconcile_completes_standby_priority_delay_without_new_sse_event(self):
        started = threading.Event()
        class MemoryClient:
            def set_desired_state(self, *_args, **_kwargs):
                return {"desired_state": "running"}
            def read_control(self, _uid):
                return {"desired_state": "running", "generation": 1}
            def read_handoff_request(self, _uid):
                return None
            def read_active_lease(self, _uid):
                return None
            def acquire_lease(self, *_args, **_kwargs):
                return True
            def renew_lease(self, *_args, **_kwargs):
                return True
            def release_lease(self, *_args, **_kwargs):
                return True
            def listen(self, _path, stop_event, _callback, **_kwargs):
                stop_event.wait(5)

        client = MemoryClient()
        lease = ScannerLeaseController(
            client, "uid", "device-standby",
            ttl_seconds=90, heartbeat_seconds=15,
        )
        coordinator = MultiDeviceCoordinator(
            client, "uid", "device-standby", "standby", lease,
            on_start=started.set, on_stop=lambda: None,
        )
        self.assertFalse(coordinator.request_start())
        stop_event = threading.Event()
        monitor = threading.Thread(target=coordinator.run_monitor, args=(stop_event,), daemon=True)
        monitor.start()
        try:
            self.assertTrue(started.wait(4))
        finally:
            stop_event.set()
            monitor.join(timeout=2)

    def test_clear_handoff_request_requires_matching_request_id(self):
        store = {
            "users/uid/runtime/handoff_request": {"request_id": "req-a"}
        }
        writes = []
        class MemoryClient(FirebaseRealtimeClient):
            def __init__(self):
                pass

            def get(self, path, *, with_etag=False):
                return store.get(path), '"v1"'

            def put(self, path, value, *, etag=None):
                writes.append((path, value))
                return value

        client = MemoryClient()
        self.assertFalse(client.clear_handoff_request("uid", "req-b"))
        self.assertTrue(client.clear_handoff_request("uid", "req-a"))
        self.assertEqual(len(writes), 1)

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
