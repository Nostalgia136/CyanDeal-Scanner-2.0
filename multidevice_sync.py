"""Google/Firebase multi-device primitives for CyanDeal.

This module is intentionally independent from the scanner. Cloud control must
be tested before it is allowed to start or stop a Telegram watcher.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import secrets
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from secret_store import load_secret, save_secret
from shared_secret import validate_shared_bot_token_payload
from trusted_issuer_client import DeviceIssuerError, TrustedDeviceIssuerClient


class SyncError(RuntimeError):
    """Base error for account and cloud synchronization failures."""


class SyncNotConfigured(SyncError):
    """Raised when the owner has not configured a Firebase project."""


class AuthenticationError(SyncError):
    """Raised when Google/Firebase authentication fails."""


class LeaseConflict(SyncError):
    """Raised when another device owns the scanner lease."""


@dataclass(frozen=True)
class SyncSettings:
    firebase_api_key: str
    database_url: str
    google_client_id: str
    google_client_secret: str = ""
    issuer_url: str = ""

    def validate(self) -> None:
        missing = [
            name for name, value in (
                ("Firebase Web API Key", self.firebase_api_key),
                ("Firebase Realtime Database URL", self.database_url),
                ("Google OAuth Client ID", self.google_client_id),
            ) if not str(value or "").strip()
        ]
        if missing:
            raise SyncNotConfigured("Thiếu cấu hình: " + ", ".join(missing))
        parsed = urllib.parse.urlparse(self.database_url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise SyncNotConfigured("Database URL phải là địa chỉ HTTPS hợp lệ.")
        issuer_url = str(self.issuer_url or "").strip()
        if issuer_url:
            issuer = urllib.parse.urlparse(issuer_url)
            if issuer.scheme != "https" or not issuer.netloc:
                raise SyncNotConfigured("Dịch vụ cấp quyền thiết bị phải dùng HTTPS.")


@dataclass
class FirebaseSession:
    uid: str
    email: str
    display_name: str
    id_token: str
    refresh_token: str
    expires_at: float

    @classmethod
    def from_auth_response(cls, data: dict[str, Any]) -> "FirebaseSession":
        try:
            return cls(
                uid=str(data["localId"] if "localId" in data else data["user_id"]),
                email=str(data.get("email") or ""),
                display_name=str(data.get("displayName") or ""),
                id_token=str(data.get("idToken") or data.get("id_token") or ""),
                refresh_token=str(data["refreshToken"] if "refreshToken" in data else data["refresh_token"]),
                expires_at=time.time() + int(data.get("expiresIn", data.get("expires_in", 3600))),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise AuthenticationError("Firebase trả về phiên đăng nhập không hợp lệ.") from exc


def load_public_sync_settings(path: str | Path) -> dict[str, str]:
    """Load non-secret Firebase project identifiers from a local JSON file."""
    target = Path(path)
    if not target.exists():
        return {"firebase_api_key": "", "database_url": "", "google_client_id": "", "issuer_url": ""}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SyncError(f"Không đọc được cấu hình đồng bộ: {exc}") from exc
    if not isinstance(data, dict):
        raise SyncError("Cấu hình đồng bộ cục bộ không hợp lệ.")
    return {
        "firebase_api_key": str(data.get("firebase_api_key") or ""),
        "database_url": str(data.get("database_url") or ""),
        "google_client_id": str(data.get("google_client_id") or ""),
        "issuer_url": str(data.get("issuer_url") or ""),
    }


def save_public_sync_settings(path: str | Path, settings: SyncSettings) -> None:
    """Store only public Firebase project identifiers; client secret stays in DPAPI."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "firebase_api_key": settings.firebase_api_key.strip(),
        "database_url": settings.database_url.strip(),
        "google_client_id": settings.google_client_id.strip(),
        "issuer_url": settings.issuer_url.strip(),
    }
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(target)


def save_session(session: FirebaseSession, path: str | Path) -> None:
    """Persist Firebase tokens using the existing Windows DPAPI secret store."""
    payload = json.dumps({
        "uid": session.uid,
        "email": session.email,
        "display_name": session.display_name,
        "id_token": session.id_token,
        "refresh_token": session.refresh_token,
        "expires_at": session.expires_at,
    }, ensure_ascii=False)
    save_secret(payload, path)


def load_session(path: str | Path) -> FirebaseSession | None:
    """Load a locally encrypted Firebase session; never read shared cloud config."""
    raw = load_secret(path)
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return FirebaseSession(
            uid=str(data["uid"]),
            email=str(data.get("email") or ""),
            display_name=str(data.get("display_name") or ""),
            id_token=str(data.get("id_token") or ""),
            refresh_token=str(data["refresh_token"]),
            expires_at=float(data.get("expires_at", 0)),
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise AuthenticationError("Phiên CyanDeal đã lưu không hợp lệ; anh cần đăng nhập lại.") from exc


def clear_session(path: str | Path) -> None:
    """Remove the local encrypted session when the user signs out."""
    target = Path(path)
    try:
        target.unlink()
    except FileNotFoundError:
        return


def load_or_create_device_secret(path: str | Path) -> str:
    """Load a machine-bound DPAPI secret or create a fresh 256-bit installation proof."""
    target = Path(path)
    existing = load_secret(target)
    if existing and re.fullmatch(r"[A-Za-z0-9_-]{40,64}", existing):
        return existing
    secret = secrets.token_urlsafe(32)
    save_secret(secret, target)
    return secret


def new_device_id(path: str | Path) -> str:
    """Read or create a stable, non-secret device identifier."""
    target = Path(path)
    try:
        saved = target.read_text(encoding="utf-8").strip()
        if saved and len(saved) <= 64:
            return saved
    except OSError:
        pass
    device_id = uuid.uuid4().hex
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(device_id, encoding="utf-8")
    temporary.replace(target)
    return device_id


def _json_request(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    opener: Callable = urllib.request.urlopen,
) -> tuple[dict[str, Any], Any]:
    request_headers = {"Accept": "application/json"}
    request_headers.update(headers or {})
    body = None
    if payload is not None:
        request_headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers=request_headers, method=method)
    try:
        with opener(request, timeout=25) as response:
            raw = response.read().decode("utf-8")
            return (json.loads(raw) if raw else {}), response.headers
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:1000]
        if exc.code == 412:
            raise LeaseConflict("Thiết bị khác vừa nhận quyền quét.") from exc
        raise SyncError(f"Dịch vụ đồng bộ trả lỗi HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SyncError(f"Không kết nối được CyanDeal Cloud: {exc}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise SyncError("Dữ liệu nhận từ CyanDeal Cloud không hợp lệ.") from exc


def _form_json_request(
    url: str,
    payload: dict[str, Any],
    *,
    opener: Callable = urllib.request.urlopen,
) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=urllib.parse.urlencode(payload).encode("utf-8"),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with opener(request, timeout=25) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:1000]
        raise AuthenticationError(f"Dịch vụ xác thực từ chối yêu cầu ({exc.code}): {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise AuthenticationError(f"Không hoàn tất xác thực: {exc}") from exc


class GoogleFirebaseAuth:
    """Google OAuth (desktop loopback + PKCE) followed by Firebase Auth."""

    GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
    GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
    FIREBASE_SIGNIN_URL = "https://identitytoolkit.googleapis.com/v1/accounts:signInWithIdp"
    FIREBASE_REFRESH_URL = "https://securetoken.googleapis.com/v1/token"

    def __init__(
        self,
        settings: SyncSettings,
        *,
        opener: Callable = urllib.request.urlopen,
        browser_open: Callable[[str], Any] = webbrowser.open,
        device_secret_path: str | Path | None = None,
    ):
        settings.validate()
        self.settings = settings
        self.opener = opener
        self.browser_open = browser_open

    @staticmethod
    def _b64url(value: bytes) -> str:
        return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")

    def sign_in(self, timeout: int = 180) -> FirebaseSession:
        verifier = self._b64url(secrets.token_bytes(48))
        challenge = self._b64url(hashlib.sha256(verifier.encode("ascii")).digest())
        state = secrets.token_urlsafe(24)
        result: dict[str, str] = {}
        completed = threading.Event()

        class CallbackHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(handler_self):
                parsed = urllib.parse.urlparse(handler_self.path)
                query = urllib.parse.parse_qs(parsed.query)
                if parsed.path != "/oauth2/callback" or query.get("state", [""])[0] != state:
                    handler_self.send_response(400)
                    handler_self.end_headers()
                    handler_self.wfile.write(b"Invalid CyanDeal sign-in response.")
                    return
                result["code"] = query.get("code", [""])[0]
                result["error"] = query.get("error", [""])[0]
                handler_self.send_response(200 if result.get("code") else 400)
                handler_self.send_header("Content-Type", "text/html; charset=utf-8")
                handler_self.end_headers()
                handler_self.wfile.write(
                    "<html><body><h3>CyanDeal</h3><p>Đăng nhập hoàn tất. Anh có thể quay lại ứng dụng.</p></body></html>".encode("utf-8")
                )
                completed.set()

            def log_message(handler_self, _format, *_args):
                return

        server = http.server.HTTPServer(("127.0.0.1", 0), CallbackHandler)
        server.timeout = 1
        redirect_uri = f"http://127.0.0.1:{server.server_port}/oauth2/callback"
        params = {
            "client_id": self.settings.google_client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "select_account",
        }
        auth_url = self.GOOGLE_AUTH_URL + "?" + urllib.parse.urlencode(params)
        try:
            if not self.browser_open(auth_url):
                raise AuthenticationError("Không mở được trình duyệt để đăng nhập Google.")
            deadline = time.monotonic() + max(30, int(timeout))
            while not completed.is_set() and time.monotonic() < deadline:
                server.handle_request()
            if not completed.is_set():
                raise AuthenticationError("Đăng nhập Google đã hết thời gian chờ.")
            if result.get("error"):
                raise AuthenticationError("Google từ chối đăng nhập: " + result["error"])
            if not result.get("code"):
                raise AuthenticationError("Google không trả về mã đăng nhập.")
        finally:
            server.server_close()

        token_payload = {
            "client_id": self.settings.google_client_id,
            "code": result["code"],
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        if self.settings.google_client_secret:
            token_payload["client_secret"] = self.settings.google_client_secret
        google_tokens = _form_json_request(
            self.GOOGLE_TOKEN_URL, token_payload, opener=self.opener
        )
        access_token = str(google_tokens.get("access_token") or "")
        if not access_token:
            raise AuthenticationError("Google không cấp access token.")

        post_body = urllib.parse.urlencode({
            "access_token": access_token,
            "providerId": "google.com",
        })
        firebase_data, _ = _json_request(
            self.FIREBASE_SIGNIN_URL + "?key=" + urllib.parse.quote(self.settings.firebase_api_key),
            method="POST",
            payload={
                "postBody": post_body,
                "requestUri": redirect_uri,
                "returnIdpCredential": True,
                "returnSecureToken": True,
            },
            opener=self.opener,
        )
        return FirebaseSession.from_auth_response(firebase_data)

    def refresh(self, refresh_token: str) -> FirebaseSession:
        url = self.FIREBASE_REFRESH_URL + "?key=" + urllib.parse.quote(self.settings.firebase_api_key)
        data = _form_json_request(
            url,
            {"grant_type": "refresh_token", "refresh_token": refresh_token},
            opener=self.opener,
        )
        return FirebaseSession.from_auth_response(data)


class FirebaseSessionManager:
    """Refresh Firebase ID tokens and keep refresh credentials DPAPI-protected."""

    def __init__(self, auth: GoogleFirebaseAuth, session_path: str | Path):
        self.auth = auth
        self.session_path = Path(session_path)
        self.session = load_session(self.session_path)
        self._lock = threading.RLock()

    def set_session(self, session: FirebaseSession) -> None:
        with self._lock:
            self.session = session
            save_session(session, self.session_path)

    def get_id_token(self, force_refresh: bool = False) -> str:
        with self._lock:
            if self.session is None:
                raise AuthenticationError("Chưa đăng nhập Google vào CyanDeal.")
            if force_refresh or self.session.expires_at <= time.time() + 300:
                previous = self.session
                refreshed = self.auth.refresh(previous.refresh_token)
                if refreshed.uid != previous.uid:
                    raise AuthenticationError("Tài khoản Google sau khi làm mới phiên không khớp.")
                refreshed.email = previous.email or refreshed.email
                refreshed.display_name = previous.display_name or refreshed.display_name
                self.session = refreshed
                save_session(refreshed, self.session_path)
            return self.session.id_token

    def sign_out(self) -> None:
        with self._lock:
            self.session = None
            clear_session(self.session_path)


SHARED_CONFIG_KEYS = (
    "chat_id", "error_chat_id", "telegram_channels", "telegram_admin_users",
    "telegram_bot_token_encrypted",
)


def export_shared_config(
    local_config: dict[str, Any],
    device_id: str,
    *,
    revision: int = 1,
    updated_at: float | None = None,
) -> dict[str, Any]:
    """Export safe settings and an optional encrypted Bot Token envelope; never plaintext secrets or local paths."""
    data = {
        key: local_config[key]
        for key in SHARED_CONFIG_KEYS
        if key in local_config
    }
    if "telegram_bot_token_encrypted" in data:
        try:
            validate_shared_bot_token_payload(data["telegram_bot_token_encrypted"])
        except ValueError as exc:
            raise SyncError("Từ chối đồng bộ Bot Token vì gói mã hóa không hợp lệ.") from exc
    return {
        "schema_version": 1,
        "revision": max(1, int(revision)),
        "updated_at": time.time() if updated_at is None else float(updated_at),
        "updated_by_device": str(device_id),
        "data": data,
    }


def merge_shared_config(
    local_config: dict[str, Any],
    remote_snapshot: dict[str, Any],
) -> dict[str, Any]:
    """Apply a validated cloud snapshot while preserving all device-local secrets."""
    if not isinstance(remote_snapshot, dict) or remote_snapshot.get("schema_version") != 1:
        raise SyncError("Phiên bản cấu hình đồng bộ không được hỗ trợ.")
    data = remote_snapshot.get("data")
    if not isinstance(data, dict):
        raise SyncError("Dữ liệu cấu hình đồng bộ không hợp lệ.")
    if "telegram_bot_token_encrypted" in data:
        try:
            validate_shared_bot_token_payload(data["telegram_bot_token_encrypted"])
        except ValueError as exc:
            raise SyncError("Gói Bot Token mã hóa trên cloud không hợp lệ.") from exc
    merged = dict(local_config)
    for key in SHARED_CONFIG_KEYS:
        if key in data:
            merged[key] = data[key]
    return merged


class FirebaseRealtimeClient:
    """Small REST client; uses ETags for exclusive scanner lease updates."""

    def __init__(
        self,
        database_url: str,
        id_token: str,
        *,
        opener: Callable = urllib.request.urlopen,
        token_provider: Callable[[bool], str] | None = None,
    ):
        parsed = urllib.parse.urlparse(database_url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise SyncNotConfigured("Database URL phải là HTTPS.")
        self.database_url = database_url.rstrip("/")
        self.id_token = id_token
        self.opener = opener
        self.token_provider = token_provider

    def _authorization_header(self) -> str:
        if self.token_provider:
            self.id_token = self.token_provider(False)
        return "Bearer " + self.id_token

    def _url(self, path: str) -> str:
        clean = "/".join(
            urllib.parse.quote(part, safe="") for part in str(path).strip("/").split("/")
        )
        return f"{self.database_url}/{clean}.json"

    def get(self, path: str, *, with_etag: bool = False) -> tuple[Any, str | None]:
        headers = {"Authorization": self._authorization_header()}
        if with_etag:
            headers["X-Firebase-ETag"] = "true"
        data, response_headers = _json_request(
            self._url(path), headers=headers, opener=self.opener
        )
        return data, response_headers.get("ETag")

    def put(self, path: str, value: Any, *, etag: str | None = None) -> Any:
        headers = {"Authorization": self._authorization_header()}
        if etag is not None:
            headers["If-Match"] = etag
        data, _ = _json_request(
            self._url(path), method="PUT", payload=value,
            headers=headers, opener=self.opener,
        )
        return data

    def update(self, path: str, value: dict[str, Any]) -> Any:
        headers = {"Authorization": self._authorization_header()}
        data, _ = _json_request(
            self._url(path), method="PATCH", payload=value,
            headers=headers, opener=self.opener,
        )
        return data

    def acquire_lease(
        self,
        uid: str,
        device_id: str,
        lease_id: str,
        *,
        now: float | None = None,
        ttl_seconds: int = 90,
    ) -> bool:
        """Acquire only if registered, active, and no unexpired lease exists."""
        now = time.time() if now is None else float(now)
        device, _device_etag = self.get(f"users/{uid}/devices/{device_id}")
        if not isinstance(device, dict) or device.get("revoked", False):
            return False
        path = f"users/{uid}/runtime/active_lease"
        current, etag = self.get(path, with_etag=True)
        if not etag:
            raise SyncError("Firebase không trả ETag; từ chối cấp quyền quét thiếu an toàn.")
        if isinstance(current, dict):
            expires_at = float(current.get("expires_at", 0) or 0)
            if expires_at > now and (
                current.get("device_id") != device_id
                or current.get("lease_id") != lease_id
            ):
                return False
        lease = {
            "device_id": str(device_id),
            "lease_id": str(lease_id),
            "heartbeat_at": now,
            "expires_at": now + max(15, int(ttl_seconds)),
        }
        try:
            self.put(path, lease, etag=etag)
            return True
        except LeaseConflict:
            return False

    def renew_lease(
        self,
        uid: str,
        device_id: str,
        lease_id: str,
        *,
        now: float | None = None,
        ttl_seconds: int = 90,
    ) -> bool:
        now = time.time() if now is None else float(now)
        device, _device_etag = self.get(f"users/{uid}/devices/{device_id}")
        if not isinstance(device, dict) or device.get("revoked", False):
            return False
        path = f"users/{uid}/runtime/active_lease"
        current, etag = self.get(path, with_etag=True)
        if not etag or not isinstance(current, dict):
            return False
        if current.get("device_id") != device_id or current.get("lease_id") != lease_id:
            return False
        if float(current.get("expires_at", 0) or 0) <= now:
            return False
        current.update({
            "heartbeat_at": now,
            "expires_at": now + max(15, int(ttl_seconds)),
        })
        try:
            self.put(path, current, etag=etag)
            return True
        except LeaseConflict:
            return False

    def release_lease(self, uid: str, device_id: str, lease_id: str) -> bool:
        path = f"users/{uid}/runtime/active_lease"
        current, etag = self.get(path, with_etag=True)
        if not etag or not isinstance(current, dict):
            return False
        if current.get("device_id") != device_id or current.get("lease_id") != lease_id:
            return False
        try:
            self.put(path, None, etag=etag)
            return True
        except LeaseConflict:
            return False

    def listen(
        self,
        path: str,
        stop_event: threading.Event,
        on_event: Callable[[str, Any], None],
        *,
        on_status: Callable[[str], None] | None = None,
        max_backoff: int = 30,
    ) -> None:
        """Listen to Firebase RTDB SSE events with bounded reconnect backoff."""
        delay = 1
        while not stop_event.is_set():
            request = urllib.request.Request(
                self._url(path),
                headers={
                    "Authorization": self._authorization_header(),
                    "Accept": "text/event-stream",
                    "Cache-Control": "no-cache",
                },
                method="GET",
            )
            try:
                with self.opener(request, timeout=65) as response:
                    if on_status:
                        on_status("Đã kết nối đồng bộ CyanDeal.")
                    event_name = "message"
                    data_lines: list[str] = []
                    while not stop_event.is_set():
                        raw_line = response.readline()
                        if not raw_line:
                            raise SyncError("Luồng đồng bộ đã đóng.")
                        line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                        if not line:
                            if data_lines:
                                payload = json.loads("\n".join(data_lines))
                                if event_name in ("cancel", "auth_revoked"):
                                    raise AuthenticationError("Firebase đã thu hồi quyền đồng bộ.")
                                on_event(event_name, payload)
                                delay = 1
                            event_name = "message"
                            data_lines = []
                        elif line.startswith(":"):
                            continue
                        elif line.startswith("event:"):
                            event_name = line[6:].strip()
                        elif line.startswith("data:"):
                            data_lines.append(line[5:].strip())
            except AuthenticationError as exc:
                if self.token_provider:
                    try:
                        self.id_token = self.token_provider(True)
                        if on_status:
                            on_status("Đã làm mới phiên đăng nhập; đang kết nối lại đồng bộ.")
                        continue
                    except AuthenticationError:
                        pass
                if on_status:
                    on_status(f"Phiên đăng nhập không còn hợp lệ; cần đăng nhập lại. ({exc})")
                return
            except (urllib.error.URLError, TimeoutError, OSError, SyncError, json.JSONDecodeError) as exc:
                if on_status:
                    on_status(f"Mất kết nối đồng bộ; thử lại sau {delay} giây ({exc}).")
                if stop_event.wait(delay):
                    return
                delay = min(max(1, int(max_backoff)), delay * 2)

    def list_devices(self, uid: str) -> dict[str, Any]:
        devices, _etag = self.get(f"users/{uid}/devices")
        if devices is None:
            return {}
        if not isinstance(devices, dict):
            raise SyncError("Danh sách thiết bị trên cloud không hợp lệ.")
        return devices

    def register_device(
        self,
        uid: str,
        device_id: str,
        label: str,
        *,
        now: float | None = None,
        retries: int = 3,
    ) -> str:
        """Register up to three active devices and reuse revoked role slots."""
        now = time.time() if now is None else float(now)
        path = f"users/{uid}/devices"
        role_order = ("preferred", "standby", "temporary")
        for _attempt in range(max(1, int(retries))):
            devices, etag = self.get(path, with_etag=True)
            if not etag:
                raise SyncError("Firebase không trả ETag cho danh sách thiết bị.")
            if devices is None:
                devices = {}
            if not isinstance(devices, dict):
                raise SyncError("Danh sách thiết bị trên cloud không hợp lệ.")

            existing = devices.get(device_id)
            active_devices = {
                key: item for key, item in devices.items()
                if isinstance(item, dict) and not item.get("revoked", False)
            }
            active_roles = {
                str(item.get("role") or "")
                for item in active_devices.values()
            }

            if isinstance(existing, dict) and existing.get("revoked", False):
                # A revoked stable device ID must never silently reactivate on
                # the next sign-in. Re-enrollment requires a new device identity
                # and, ultimately, a trusted server-side authorization flow.
                raise SyncError(
                    "Thiết bị này đã bị thu hồi. Không thể tự đăng ký lại bằng "
                    "mã thiết bị cũ; hãy dùng quy trình ghép nối thiết bị mới."
                )

            if isinstance(existing, dict):
                role = str(existing.get("role") or "temporary")
                existing["label"] = str(label or existing.get("label") or "CyanDeal device")[:80]
                existing["last_registered_at"] = now
                existing["revoked"] = False
                devices[device_id] = existing
            else:
                if len(active_devices) >= 3:
                    raise SyncError("Tài khoản đã có 3 thiết bị đang hoạt động. Hãy thu hồi một thiết bị cũ trước.")
                previous_role = str(existing.get("role") or "") if isinstance(existing, dict) else ""
                role = (
                    previous_role
                    if previous_role in role_order and previous_role not in active_roles
                    else next((candidate for candidate in role_order if candidate not in active_roles), "")
                )
                if not role:
                    raise SyncError("Không còn vị trí thiết bị trống trong tài khoản.")
                record = dict(existing) if isinstance(existing, dict) else {}
                record.update({
                    "label": str(label or "CyanDeal device")[:80],
                    "role": role,
                    "created_at": record.get("created_at", now),
                    "last_registered_at": now,
                    "revoked": False,
                    "presence": {"online": True, "last_seen_at": now},
                })
                record.pop("revoked_at", None)
                devices[device_id] = record
            try:
                self.put(path, devices, etag=etag)
                return role
            except LeaseConflict:
                continue
        raise SyncError("Danh sách thiết bị vừa thay đổi liên tục; chưa đăng ký được thiết bị.")

    def revoke_device(self, uid: str, device_id: str, *, now: float | None = None) -> bool:
        """Revoke an inactive device; a current lease owner must stop first."""
        now = time.time() if now is None else float(now)
        lease = self.read_active_lease(uid)
        if (
            isinstance(lease, dict)
            and lease.get("device_id") == device_id
            and float(lease.get("expires_at", 0) or 0) > now
        ):
            raise SyncError("Thiết bị đang giữ quyền quét; hãy dừng hoặc chuyển quyền trước khi thu hồi.")
        path = f"users/{uid}/devices"
        devices, etag = self.get(path, with_etag=True)
        if not etag or not isinstance(devices, dict):
            return False
        target = devices.get(device_id)
        if not isinstance(target, dict) or target.get("revoked", False):
            return False
        target["revoked"] = True
        target["revoked_at"] = now
        target["presence"] = {"online": False, "last_seen_at": now}
        devices[device_id] = target
        try:
            self.put(path, devices, etag=etag)
            return True
        except LeaseConflict:
            raise SyncError("Danh sách thiết bị vừa thay đổi; anh làm mới rồi thử thu hồi lại nhé.")

    def pull_shared_config(self, uid: str) -> dict[str, Any] | None:
        snapshot, _etag = self.get(f"users/{uid}/config")
        if snapshot is None:
            return None
        if not isinstance(snapshot, dict):
            raise SyncError("Cấu hình đồng bộ trên cloud không hợp lệ.")
        return snapshot

    def push_shared_config(
        self,
        uid: str,
        device_id: str,
        local_config: dict[str, Any],
    ) -> dict[str, Any]:
        """Publish safe settings with ETag protection; caller resolves conflicts."""
        path = f"users/{uid}/config"
        remote, etag = self.get(path, with_etag=True)
        if not etag:
            raise SyncError("Firebase không trả ETag cho cấu hình đồng bộ.")
        revision = int(remote.get("revision", 0)) + 1 if isinstance(remote, dict) else 1
        snapshot = export_shared_config(
            local_config, device_id, revision=revision
        )
        self.put(path, snapshot, etag=etag)
        return snapshot

    def read_control(self, uid: str) -> dict[str, Any]:
        control, _etag = self.get(f"users/{uid}/runtime/control")
        if control is None:
            return {"desired_state": "stopped", "generation": 0}
        if not isinstance(control, dict):
            raise SyncError("Trạng thái điều khiển CyanDeal trên cloud không hợp lệ.")
        return control

    def set_desired_state(
        self,
        uid: str,
        device_id: str,
        desired_state: str,
        *,
        retries: int = 3,
    ) -> dict[str, Any]:
        if desired_state not in ("running", "stopped"):
            raise ValueError("desired_state chỉ nhận running hoặc stopped.")
        path = f"users/{uid}/runtime/control"
        for _attempt in range(max(1, int(retries))):
            current, etag = self.get(path, with_etag=True)
            if not etag:
                raise SyncError("Firebase không trả ETag cho trạng thái điều khiển.")
            if current is None:
                current = {}
            if not isinstance(current, dict):
                raise SyncError("Trạng thái điều khiển CyanDeal không hợp lệ.")
            command = {
                "desired_state": desired_state,
                "generation": int(current.get("generation", 0) or 0) + 1,
                "updated_at": time.time(),
                "updated_by_device": str(device_id),
            }
            try:
                self.put(path, command, etag=etag)
                return command
            except LeaseConflict:
                continue
        raise SyncError("Lệnh điều khiển vừa bị thay đổi; anh thử lại nhé.")

    def read_active_lease(self, uid: str) -> dict[str, Any] | None:
        lease, _etag = self.get(f"users/{uid}/runtime/active_lease")
        return lease if isinstance(lease, dict) else None

    def request_priority_handoff(
        self,
        uid: str,
        requester_device_id: str,
        *,
        now: float | None = None,
        ttl_seconds: int = 120,
    ) -> dict[str, Any] | None:
        """Ask a lower-priority active scanner to stop for a higher-priority device."""
        now = time.time() if now is None else float(now)
        requester, _requester_etag = self.get(f"users/{uid}/devices/{requester_device_id}")
        priorities = {"preferred": 0, "standby": 1, "temporary": 2}
        if not isinstance(requester, dict) or requester.get("role") not in priorities:
            raise SyncError("Không xác định được thứ tự ưu tiên của thiết bị yêu cầu.")
        lease = self.read_active_lease(uid)
        if not lease or float(lease.get("expires_at", 0) or 0) <= now:
            return None
        owner_id = str(lease.get("device_id") or "")
        if not owner_id or owner_id == requester_device_id:
            return None
        owner, _owner_etag = self.get(f"users/{uid}/devices/{owner_id}")
        owner_role = str(owner.get("role") or "temporary") if isinstance(owner, dict) else "temporary"
        if owner_role not in priorities:
            owner_role = "temporary"
        if priorities[str(requester.get("role"))] >= priorities[owner_role]:
            return None
        path = f"users/{uid}/runtime/handoff_request"
        current, etag = self.get(path, with_etag=True)
        if not etag:
            raise SyncError("Firebase không trả ETag cho yêu cầu chuyển quyền.")
        if isinstance(current, dict) and float(current.get("expires_at", 0) or 0) > now:
            if current.get("requested_by") == requester_device_id:
                return current
        request = {
            "request_id": uuid.uuid4().hex,
            "requested_by": requester_device_id,
            "target_device": owner_id,
            "requested_at": now,
            "expires_at": now + max(30, int(ttl_seconds)),
        }
        try:
            self.put(path, request, etag=etag)
            return request
        except LeaseConflict:
            return None

    def read_handoff_request(self, uid: str) -> dict[str, Any] | None:
        request, _etag = self.get(f"users/{uid}/runtime/handoff_request")
        return request if isinstance(request, dict) else None

    def clear_handoff_request(self, uid: str, request_id: str) -> bool:
        path = f"users/{uid}/runtime/handoff_request"
        current, etag = self.get(path, with_etag=True)
        if not etag or not isinstance(current, dict):
            return False
        if current.get("request_id") != request_id:
            return False
        try:
            self.put(path, None, etag=etag)
            return True
        except LeaseConflict:
            return False

    def set_presence(self, uid: str, device_id: str, presence: dict[str, Any]) -> None:
        safe_presence = {
            "online": bool(presence.get("online", True)),
            "app_version": str(presence.get("app_version") or "")[:40],
            "last_seen_at": float(presence.get("last_seen_at", time.time())),
            "role": str(presence.get("role") or "secondary")[:20],
        }
        self.put(f"users/{uid}/devices/{device_id}/presence", safe_presence)


CHECKPOINT_KEYS = (
    "channels", "sent_deal_signatures", "sent_fingerprints",
    "error_price_reminder", "expanded_notifications", "recent_alerts",
    "last_diagnostics", "telegram_admin_offset", "literal_error_gate_started_at",
)


def export_checkpoint_state(state: dict[str, Any]) -> dict[str, Any]:
    """Project only bounded watcher state required for safe failover."""
    source = state if isinstance(state, dict) else {}
    result: dict[str, Any] = {}

    channels = source.get("channels", {})
    if isinstance(channels, dict):
        result["channels"] = {
            str(name): {"last_seen_id": int(value.get("last_seen_id", 0) or 0)}
            for name, value in channels.items()
            if isinstance(value, dict) and value.get("last_seen_id") is not None
        }

    signatures = source.get("sent_deal_signatures", [])
    if isinstance(signatures, list):
        result["sent_deal_signatures"] = [
            item for item in signatures[-500:] if isinstance(item, dict)
        ]

    fingerprints = source.get("sent_fingerprints", {})
    if isinstance(fingerprints, dict):
        result["sent_fingerprints"] = {
            str(key): float(value)
            for key, value in list(fingerprints.items())[-500:]
            if isinstance(value, (int, float))
        }

    reminder = source.get("error_price_reminder")
    if isinstance(reminder, dict):
        projected_reminder = {
            "started_at": float(reminder.get("started_at", 0) or 0),
            "cooldown_until": float(reminder.get("cooldown_until", 0) or 0),
        }
        # Build #468 watcher stores pending reminder times as "next_due".
        # Keep that exact field so a second device can resume the same sequence.
        for schedule_key in ("next_due", "next_alerts"):
            schedule = reminder.get(schedule_key)
            if isinstance(schedule, list):
                projected_reminder[schedule_key] = [
                    float(value) for value in schedule
                    if isinstance(value, (int, float))
                ][:5]
        schedule_length = max(
            (len(projected_reminder.get(key, [])) for key in ("next_due", "next_alerts")),
            default=0,
        )
        projected_reminder["next_index"] = max(
            0, min(schedule_length, int(reminder.get("next_index", 0) or 0))
        )
        result["error_price_reminder"] = projected_reminder

    expanded = source.get("expanded_notifications", {})
    if isinstance(expanded, dict):
        valid_expanded = {
            str(key): {"timestamp": float(value.get("timestamp", 0) or 0),
                       "text": str(value.get("text") or "")[:3900],
                "purchase_links": [str(url) for url in (value.get("purchase_links") if isinstance(value.get("purchase_links"), list) else []) if isinstance(url, str) and url.startswith(("https://", "http://"))][:20]}
            for key, value in expanded.items()
            if isinstance(value, dict)
            and isinstance(value.get("timestamp"), (int, float))
        }
        result["expanded_notifications"] = dict(
            sorted(valid_expanded.items(), key=lambda item: item[1]["timestamp"])[-50:]
        )

    alerts = source.get("recent_alerts", [])
    if isinstance(alerts, list):
        result["recent_alerts"] = [
            item for item in alerts[-100:] if isinstance(item, dict)
        ]

    gate_started = source.get("literal_error_gate_started_at")
    if isinstance(gate_started, (int, float)):
        result["literal_error_gate_started_at"] = float(gate_started)

    diagnostics = source.get("last_diagnostics")
    if isinstance(diagnostics, dict):
        result["last_diagnostics"] = diagnostics
    admin_offset = source.get("telegram_admin_offset")
    if isinstance(admin_offset, (int, float)):
        result["telegram_admin_offset"] = max(0, int(admin_offset))
    return result


def merge_checkpoint_states(
    local_state: dict[str, Any],
    remote_state: dict[str, Any],
) -> dict[str, Any]:
    """Merge failover checkpoints monotonically to reduce duplicate Telegram sends."""
    local = export_checkpoint_state(local_state)
    remote = export_checkpoint_state(remote_state)
    merged = dict(local)

    channels = dict(remote.get("channels", {}))
    for name, item in local.get("channels", {}).items():
        previous = channels.get(name, {})
        channels[name] = {
            "last_seen_id": max(
                int(previous.get("last_seen_id", 0) or 0),
                int(item.get("last_seen_id", 0) or 0),
            )
        }
    if channels:
        merged["channels"] = channels

    signatures_by_key = {}
    for item in list(remote.get("sent_deal_signatures", [])) + list(local.get("sent_deal_signatures", [])):
        key = json.dumps(item, sort_keys=True, ensure_ascii=False)
        signatures_by_key[key] = item
    if signatures_by_key:
        signatures = sorted(
            signatures_by_key.values(),
            key=lambda item: float(item.get("timestamp", 0) or 0),
        )
        merged["sent_deal_signatures"] = signatures[-500:]

    fingerprints = dict(remote.get("sent_fingerprints", {}))
    for key, timestamp in local.get("sent_fingerprints", {}).items():
        fingerprints[key] = max(float(fingerprints.get(key, 0) or 0), float(timestamp))
    if fingerprints:
        merged["sent_fingerprints"] = dict(
            sorted(fingerprints.items(), key=lambda item: item[1])[-500:]
        )

    reminders = [
        item for item in (
            remote.get("error_price_reminder"), local.get("error_price_reminder")
        ) if isinstance(item, dict)
    ]
    if reminders:
        reminders.sort(key=lambda item: float(item.get("started_at", 0) or 0))
        reminder = dict(reminders[-1])
        same_sequence = [
            item for item in reminders
            if float(item.get("started_at", 0) or 0) == float(reminder.get("started_at", 0) or 0)
        ]
        reminder["next_index"] = max(
            int(item.get("next_index", 0) or 0) for item in same_sequence
        )
        reminder["cooldown_until"] = max(
            float(item.get("cooldown_until", 0) or 0) for item in same_sequence
        )
        # Keep the longest known schedule when two devices have the same sequence.
        for schedule_key in ("next_due", "next_alerts"):
            schedules = [
                item.get(schedule_key) for item in same_sequence
                if isinstance(item.get(schedule_key), list)
            ]
            if schedules:
                reminder[schedule_key] = max(schedules, key=len)
        merged["error_price_reminder"] = reminder

    expanded = dict(remote.get("expanded_notifications", {}))
    expanded.update(local.get("expanded_notifications", {}))
    if expanded:
        merged["expanded_notifications"] = dict(
            sorted(expanded.items(), key=lambda item: item[1]["timestamp"])[-50:]
        )

    alert_map = {}
    for item in list(remote.get("recent_alerts", [])) + list(local.get("recent_alerts", [])):
        key = (
            item.get("timestamp"), item.get("channel"), item.get("url"),
            item.get("kind"),
        )
        alert_map[key] = item
    if alert_map:
        merged["recent_alerts"] = sorted(
            alert_map.values(),
            key=lambda item: float(item.get("timestamp", 0) or 0),
        )[-100:]

    gate_started = max(
        float(local.get("literal_error_gate_started_at", 0) or 0),
        float(remote.get("literal_error_gate_started_at", 0) or 0),
    )
    if gate_started:
        merged["literal_error_gate_started_at"] = gate_started

    admin_offset = max(
        int(local.get("telegram_admin_offset", 0) or 0),
        int(remote.get("telegram_admin_offset", 0) or 0),
    )
    if admin_offset:
        merged["telegram_admin_offset"] = admin_offset

    local_diag = local.get("last_diagnostics")
    remote_diag = remote.get("last_diagnostics")
    if isinstance(local_diag, dict) or isinstance(remote_diag, dict):
        if not isinstance(local_diag, dict):
            merged["last_diagnostics"] = remote_diag
        elif not isinstance(remote_diag, dict):
            merged["last_diagnostics"] = local_diag
        else:
            merged["last_diagnostics"] = max(
                (local_diag, remote_diag),
                key=lambda item: str(item.get("checked_at") or ""),
            )
    return merged


class ScannerCheckpointSynchronizer:
    """ETag-protected, bounded watcher checkpoint sync for active scanner devices."""

    def __init__(self, client: FirebaseRealtimeClient, uid: str, device_id: str):
        self.client = client
        self.uid = str(uid)
        self.device_id = str(device_id)
        self.path = f"users/{uid}/scanner/checkpoint"

    def pull(self) -> dict[str, Any] | None:
        snapshot, _etag = self.client.get(self.path)
        if snapshot is None:
            return None
        if not isinstance(snapshot, dict) or snapshot.get("schema_version") != 1:
            raise SyncError("Checkpoint đồng bộ trên cloud không hợp lệ.")
        state = snapshot.get("state")
        if not isinstance(state, dict):
            raise SyncError("Dữ liệu checkpoint trên cloud không hợp lệ.")
        return export_checkpoint_state(state)

    def initialize(
        self, local_state: dict[str, Any], *, allow_initialize: bool = True
    ) -> dict[str, Any]:
        remote = self.pull()
        if remote is None and not allow_initialize:
            raise SyncError("Chưa có checkpoint trên cloud; cần máy quét hiện tại đồng bộ trước.")
        return self.publish(merge_checkpoint_states(local_state, remote or {}))

    def publish(self, local_state: dict[str, Any], *, retries: int = 3) -> dict[str, Any]:
        for _attempt in range(max(1, int(retries))):
            current, etag = self.client.get(self.path, with_etag=True)
            if not etag:
                raise SyncError("Firebase không trả ETag cho checkpoint.")
            remote_state = {}
            if current is not None:
                if not isinstance(current, dict) or current.get("schema_version") != 1:
                    raise SyncError("Checkpoint đồng bộ trên cloud không hợp lệ.")
                remote_state = current.get("state", {})
                if not isinstance(remote_state, dict):
                    raise SyncError("Dữ liệu checkpoint trên cloud không hợp lệ.")
            merged = merge_checkpoint_states(local_state, remote_state)
            snapshot = {
                "schema_version": 1,
                "updated_at": time.time(),
                "updated_by_device": self.device_id,
                "state": export_checkpoint_state(merged),
            }
            try:
                self.client.put(self.path, snapshot, etag=etag)
                return merged
            except LeaseConflict:
                continue
        raise SyncError("Checkpoint vừa thay đổi liên tục; chưa đồng bộ được.")

class CloudConfigSynchronizer:
    """Initial pull/push and explicit publish for non-secret app settings."""

    def __init__(self, client: FirebaseRealtimeClient, uid: str, device_id: str):
        self.client = client
        self.uid = str(uid)
        self.device_id = str(device_id)

    def initialize(
        self,
        local_config: dict[str, Any],
        *,
        allow_initialize: bool = True,
    ) -> dict[str, Any]:
        remote = self.client.pull_shared_config(self.uid)
        if remote is not None:
            return merge_shared_config(local_config, remote)
        if not allow_initialize:
            raise SyncError("Máy ưu tiên chưa đồng bộ cấu hình lên cloud. Hãy mở máy ưu tiên một lần.")
        try:
            self.client.push_shared_config(self.uid, self.device_id, local_config)
            return dict(local_config)
        except LeaseConflict:
            # Another device initialized the first snapshot at the same time.
            remote = self.client.pull_shared_config(self.uid)
            if remote is None:
                raise SyncError("Không đọc lại được cấu hình vừa khởi tạo trên cloud.")
            return merge_shared_config(local_config, remote)

    def publish(self, local_config: dict[str, Any]) -> dict[str, Any]:
        return self.client.push_shared_config(
            self.uid, self.device_id, local_config
        )


class MultiDeviceCoordinator:
    """Global Start/Stop, preferred-device handoff, and one-scanner orchestration."""

    PRIORITY_DELAY_SECONDS = {"preferred": 0, "standby": 2, "temporary": 4}

    def __init__(
        self,
        client: FirebaseRealtimeClient,
        uid: str,
        device_id: str,
        role: str,
        lease: ScannerLeaseController,
        *,
        on_start: Callable[[], None],
        on_stop: Callable[[], None],
        on_status: Callable[[str], None] | None = None,
    ):
        if role not in self.PRIORITY_DELAY_SECONDS:
            raise ValueError("Vai trò thiết bị không hợp lệ.")
        self.client = client
        self.uid = str(uid)
        self.device_id = str(device_id)
        self.role = role
        self.lease = lease
        self.on_start = on_start
        self.on_stop = on_stop
        self.on_status = on_status
        self._no_lease_seen_at: float | None = None
        self._scanner_started = False
        self._closing = False
        self._last_desired_state: str | None = None
        self._lock = threading.RLock()
        self.lease.on_lost = self._on_lease_lost

    def _on_lease_lost(self) -> None:
        with self._lock:
            if self._scanner_started:
                self.on_stop()
                self._scanner_started = False
            if self.on_status:
                self.on_status("Mất quyền quét hoặc mất kết nối cloud; CyanDeal đã dừng quét an toàn.")

    def request_start(self) -> bool:
        if self._closing:
            raise SyncError("Thiết bị đang thoát khỏi chế độ đồng bộ.")
        self.client.set_desired_state(self.uid, self.device_id, "running")
        return self.reconcile()

    def request_stop(self) -> bool:
        self.client.set_desired_state(self.uid, self.device_id, "stopped")
        return self.reconcile()

    def _stop_and_release(self) -> None:
        # Never release leadership until both the watcher and Telegram admin
        # long-poll have actually stopped. If stop fails, keep the lease.
        if self._scanner_started:
            self.on_stop()
            self._scanner_started = False
        self.lease.release()
        self._no_lease_seen_at = None

    def reconcile(self) -> bool:
        """Reconcile local worker with cloud intent and the exclusive lease."""
        with self._lock:
            if self._closing:
                return False
            control = self.client.read_control(self.uid)
            desired_state = str(control.get("desired_state") or "stopped")
            state_changed = desired_state != self._last_desired_state
            self._last_desired_state = desired_state
            if desired_state != "running":
                if self.lease.held or self._scanner_started:
                    self._stop_and_release()
                self._no_lease_seen_at = None
                if state_changed and self.on_status:
                    self.on_status("CyanDeal Cloud đã dừng quét trên toàn bộ thiết bị.")
                return False

            handoff = self.client.read_handoff_request(self.uid)
            now = time.time()
            handoff_live = (
                isinstance(handoff, dict)
                and float(handoff.get("expires_at", 0) or 0) > now
            )

            if self.lease.held:
                if not self.lease.is_valid():
                    return False
                if (
                    handoff_live
                    and handoff.get("target_device") == self.device_id
                    and handoff.get("requested_by") != self.device_id
                ):
                    self._stop_and_release()
                    return False
                return True

            if (
                handoff_live
                and handoff.get("target_device") == self.device_id
                and handoff.get("requested_by") != self.device_id
            ):
                # Let the preferred requester claim the released lease.
                return False

            active = self.client.read_active_lease(self.uid)
            if active and float(active.get("expires_at", 0) or 0) > now:
                self._no_lease_seen_at = None
                self.client.request_priority_handoff(self.uid, self.device_id)
                return False

            monotonic_now = time.monotonic()
            if self._no_lease_seen_at is None:
                self._no_lease_seen_at = monotonic_now
            delay = self.PRIORITY_DELAY_SECONDS[self.role]
            if monotonic_now - self._no_lease_seen_at < delay:
                return False

            if not self.lease.acquire():
                return False

            # Re-check global intent after the conditional lease write. A Stop
            # command racing with acquisition must never start a new worker.
            latest_control = self.client.read_control(self.uid)
            latest_handoff = self.client.read_handoff_request(self.uid)
            latest_handoff_live = (
                isinstance(latest_handoff, dict)
                and float(latest_handoff.get("expires_at", 0) or 0) > time.time()
            )
            if latest_control.get("desired_state") != "running" or (
                latest_handoff_live
                and latest_handoff.get("target_device") == self.device_id
                and latest_handoff.get("requested_by") != self.device_id
            ):
                self.lease.release()
                self._no_lease_seen_at = None
                return False

            if not self.lease.is_valid():
                return False
            try:
                self.on_start()
                self._scanner_started = True
                self._no_lease_seen_at = None
                if latest_handoff_live and latest_handoff.get("requested_by") == self.device_id:
                    self.client.clear_handoff_request(
                        self.uid, str(latest_handoff.get("request_id") or "")
                    )
                if self.on_status:
                    self.on_status("Thiết bị này đã nhận quyền quét CyanDeal.")
                return True
            except Exception:
                self.lease.release()
                raise

    def handle_runtime_event(self, event_name: str, payload: Any) -> None:
        if event_name not in ("put", "patch"):
            return
        try:
            self.reconcile()
        except Exception as exc:
            if self.on_status:
                self.on_status(f"Không đồng bộ được trạng thái quét: {exc}")

    def run_monitor(self, stop_event: threading.Event) -> None:
        """Listen to runtime changes, reconcile priority delays, and renew the lease."""
        heartbeat_stop = threading.Event()
        heartbeat = threading.Thread(
            target=self.lease.run_heartbeat,
            args=(heartbeat_stop,),
            name="CyanDealScannerLeaseHeartbeat",
            daemon=True,
        )

        def periodic_reconcile():
            # SSE delivers changes, while this bounded poll completes role delays
            # and retries after transient reconnects even if no new event arrives.
            while not stop_event.wait(1.0):
                try:
                    self.reconcile()
                except Exception as exc:
                    if self.on_status:
                        self.on_status(f"Không đồng bộ được trạng thái quét: {exc}")

        reconciler = threading.Thread(
            target=periodic_reconcile,
            name="CyanDealRuntimeReconciler",
            daemon=True,
        )
        heartbeat.start()
        reconciler.start()
        try:
            self.client.listen(
                f"users/{self.uid}/runtime",
                stop_event,
                self.handle_runtime_event,
                on_status=self.on_status,
            )
        finally:
            heartbeat_stop.set()
            reconciler.join(timeout=3)
            if not stop_event.is_set() and self.lease.held:
                self._on_lease_lost()
                if not self._scanner_started:
                    self.lease.release()

    def release_for_exit(self) -> bool:
        """Release this device only; keep global desired_state running for failover."""
        with self._lock:
            self._closing = True
            if self._scanner_started:
                self.on_stop()
                self._scanner_started = False
            self._no_lease_seen_at = None
            return self.lease.release()


class MultiDeviceAccountService:
    """Account/session/device bootstrap used by the Windows UI."""

    def __init__(
        self,
        settings: SyncSettings,
        session_path: str | Path,
        device_id_path: str | Path,
        device_label: str,
        *,
        opener: Callable = urllib.request.urlopen,
        browser_open: Callable[[str], Any] = webbrowser.open,
    ):
        self.settings = settings
        self.auth = GoogleFirebaseAuth(
            settings, opener=opener, browser_open=browser_open
        )
        self.sessions = FirebaseSessionManager(self.auth, session_path)
        self.device_id = new_device_id(device_id_path)
        secret_path = device_secret_path or Path(session_path).with_name("sync_device_secret.dpapi")
        self.device_secret = load_or_create_device_secret(secret_path)
        self.device_label = str(device_label or "CyanDeal device")[:80]
        self.opener = opener
        self.client: FirebaseRealtimeClient | None = None
        self.role: str | None = None
        self.devices: dict[str, Any] = {}
        self.coordinator: MultiDeviceCoordinator | None = None
        self.issuer: TrustedDeviceIssuerClient | None = None
        self.pairing_required = False

    @property
    def session(self) -> FirebaseSession | None:
        return self.sessions.session

    @property
    def sync_enabled(self) -> bool:
        return sum(
            1 for item in self.devices.values()
            if isinstance(item, dict) and not item.get("revoked", False)
        ) >= 2

    def _connect(self) -> dict[str, Any]:
        owner_session = self.sessions.session
        if owner_session is None:
            raise AuthenticationError("Chưa đăng nhập Google vào CyanDeal.")
        if not self.settings.issuer_url.strip():
            raise SyncNotConfigured(
                "Chưa cấu hình dịch vụ cấp quyền thiết bị. Đồng bộ an toàn chưa thể bật."
            )
        self.issuer = TrustedDeviceIssuerClient(
            self.settings.issuer_url, opener=self.opener
        )
        owner_token = self.sessions.get_id_token()
        try:
            issued = self.issuer.create_session(
                owner_token, self.device_id, self.device_label, self.device_secret
            )
        except DeviceIssuerError as exc:
            message = str(exc).lower()
            if "pair this device" in message or "trusted device" in message:
                self.client = None
                self.role = None
                self.devices = {}
                self.pairing_required = True
                return self.account_status()
            raise

        claimed_session = FirebaseSession(
            uid=issued["uid"],
            email=owner_session.email,
            display_name=owner_session.display_name,
            id_token=issued["id_token"],
            refresh_token=issued["refresh_token"],
            expires_at=time.time() + issued["expires_in"],
        )
        self.sessions.set_session(claimed_session)
        self.client = FirebaseRealtimeClient(
            self.settings.database_url,
            claimed_session.id_token,
            opener=self.opener,
            token_provider=self.sessions.get_id_token,
        )
        self.role = str((issued.get("device") or {}).get("role") or "temporary")
        self.devices = self.client.list_devices(claimed_session.uid)
        self.pairing_required = False
        return self.account_status()

    def create_pairing_code(self) -> dict[str, Any]:
        if self.issuer is None or self.sessions.session is None or self.pairing_required:
            raise AuthenticationError("Thiết bị này chưa được ghép nối hoặc chưa kết nối dịch vụ.")
        return self.issuer.create_pairing_code(
            self.sessions.get_id_token(), self.device_id, self.device_secret
        )

    def redeem_pairing_code(self, pairing_code: str) -> dict[str, Any]:
        owner_session = self.sessions.session
        if self.issuer is None or owner_session is None or not self.pairing_required:
            raise AuthenticationError("Thiết bị hiện tại không ở trạng thái chờ ghép nối.")
        issued = self.issuer.redeem_pairing_code(
            self.sessions.get_id_token(),
            self.device_id,
            self.device_label,
            str(pairing_code or "").strip().upper(),
            self.device_secret,
        )
        claimed_session = FirebaseSession(
            uid=issued["uid"],
            email=owner_session.email,
            display_name=owner_session.display_name,
            id_token=issued["id_token"],
            refresh_token=issued["refresh_token"],
            expires_at=time.time() + issued["expires_in"],
        )
        self.sessions.set_session(claimed_session)
        return self._connect()

    def sign_in(self) -> dict[str, Any]:
        session = self.auth.sign_in()
        self.sessions.set_session(session)
        return self._connect()

    def restore_session(self) -> dict[str, Any] | None:
        if self.sessions.session is None:
            return None
        self.sessions.get_id_token()
        return self._connect()

    def refresh_devices(self) -> dict[str, Any]:
        if self.client is None or self.sessions.session is None:
            raise AuthenticationError("Chưa kết nối tài khoản CyanDeal.")
        self.devices = self.client.list_devices(self.sessions.session.uid)
        return self.account_status()

    def account_status(self) -> dict[str, Any]:
        session = self.sessions.session
        return {
            "uid": session.uid if session else "",
            "email": session.email if session else "",
            "display_name": session.display_name if session else "",
            "device_id": self.device_id,
            "device_label": self.device_label,
            "role": self.role or "",
            "device_count": sum(
                1 for item in self.devices.values()
                if isinstance(item, dict) and not item.get("revoked", False)
            ),
            "sync_enabled": self.sync_enabled,
            "pairing_required": self.pairing_required,
            "devices": self.devices,
        }

    def initialize_shared_config(self, local_config: dict[str, Any]) -> dict[str, Any]:
        if self.client is None or self.sessions.session is None or not self.role:
            raise AuthenticationError("Chưa kết nối tài khoản CyanDeal.")
        synchronizer = CloudConfigSynchronizer(
            self.client, self.sessions.session.uid, self.device_id
        )
        return synchronizer.initialize(
            local_config,
            allow_initialize=(self.role == "preferred"),
        )

    def initialize_shared_checkpoint(self, local_state: dict[str, Any]) -> dict[str, Any]:
        if self.client is None or self.sessions.session is None:
            raise AuthenticationError("Chưa kết nối tài khoản CyanDeal.")
        return ScannerCheckpointSynchronizer(
            self.client, self.sessions.session.uid, self.device_id
        ).initialize(local_state, allow_initialize=True)

    def synchronize_watcher_state(self, watcher) -> dict[str, Any]:
        if self.client is None or self.sessions.session is None:
            raise AuthenticationError("Chưa kết nối tài khoản CyanDeal.")
        synchronizer = ScannerCheckpointSynchronizer(
            self.client, self.sessions.session.uid, self.device_id
        )
        return watcher.synchronize_state(synchronizer)

    def publish_shared_checkpoint(self, local_state: dict[str, Any]) -> dict[str, Any]:
        if self.client is None or self.sessions.session is None:
            raise AuthenticationError("Chưa kết nối tài khoản CyanDeal.")
        return ScannerCheckpointSynchronizer(
            self.client, self.sessions.session.uid, self.device_id
        ).publish(local_state)

    def pull_shared_checkpoint(self) -> dict[str, Any] | None:
        if self.client is None or self.sessions.session is None:
            raise AuthenticationError("Chưa kết nối tài khoản CyanDeal.")
        return ScannerCheckpointSynchronizer(
            self.client, self.sessions.session.uid, self.device_id
        ).pull()

    def publish_shared_config(self, local_config: dict[str, Any]) -> dict[str, Any] | None:
        if self.client is None or self.sessions.session is None:
            raise AuthenticationError("Chưa kết nối tài khoản CyanDeal.")
        return CloudConfigSynchronizer(
            self.client, self.sessions.session.uid, self.device_id
        ).publish(local_config)

    def create_coordinator(
        self,
        *,
        on_start: Callable[[], None],
        on_stop: Callable[[], None],
        on_status: Callable[[str], None] | None = None,
    ) -> MultiDeviceCoordinator:
        if self.client is None or self.sessions.session is None or not self.role:
            raise AuthenticationError("Chưa kết nối tài khoản CyanDeal.")
        lease = ScannerLeaseController(
            self.client, self.sessions.session.uid, self.device_id
        )
        self.coordinator = MultiDeviceCoordinator(
            self.client,
            self.sessions.session.uid,
            self.device_id,
            self.role,
            lease,
            on_start=on_start,
            on_stop=on_stop,
            on_status=on_status,
        )
        return self.coordinator

    def revoke_device(self, device_id: str) -> bool:
        if self.client is None or self.sessions.session is None:
            raise AuthenticationError("Chưa kết nối tài khoản CyanDeal.")
        if self.issuer is None:
            raise SyncNotConfigured("Chưa cấu hình dịch vụ cấp quyền thiết bị.")
        result = self.issuer.revoke_device(
            self.sessions.get_id_token(), self.device_id, device_id, self.device_secret
        )
        self.devices = self.client.list_devices(self.sessions.session.uid)
        return result

    def close(self, *, sign_out: bool = False) -> None:
        if self.coordinator:
            self.coordinator.release_for_exit()
            self.coordinator = None
        # Signing out removes only this local session. Enrollment is retained so
        # the same device can sign in again; revocation is an explicit owner action.
        if sign_out:
            self.sessions.sign_out()
            self.client = None
            self.issuer = None
            self.role = None
            self.devices = {}
            self.pairing_required = False


class ScannerLeaseController:
    """Fail-closed lease heartbeat wrapper; the caller starts a scanner only after acquire()."""

    def __init__(
        self,
        client: FirebaseRealtimeClient,
        uid: str,
        device_id: str,
        *,
        lease_id: str | None = None,
        ttl_seconds: int = 90,
        heartbeat_seconds: int = 15,
        safety_margin_seconds: int = 45,
        on_lost: Callable[[], None] | None = None,
    ):
        self.client = client
        self.uid = str(uid)
        self.device_id = str(device_id)
        self.lease_id = lease_id or uuid.uuid4().hex
        self.ttl_seconds = max(30, int(ttl_seconds))
        self.heartbeat_seconds = max(5, min(int(heartbeat_seconds), self.ttl_seconds // 3))
        self.safety_margin_seconds = max(5, min(int(safety_margin_seconds), self.ttl_seconds // 2))
        self.on_lost = on_lost
        self.held = False
        self._deadline_monotonic = 0.0
        self._lock = threading.Lock()

    def acquire(self) -> bool:
        with self._lock:
            if self.held:
                return True
            self.held = self.client.acquire_lease(
                self.uid, self.device_id, self.lease_id,
                ttl_seconds=self.ttl_seconds,
            )
            if self.held:
                self._deadline_monotonic = time.monotonic() + self.ttl_seconds
            return self.held

    def renew(self) -> bool:
        with self._lock:
            if not self.held:
                return False
            try:
                renewed = self.client.renew_lease(
                    self.uid, self.device_id, self.lease_id,
                    ttl_seconds=self.ttl_seconds,
                )
            except SyncError:
                renewed = False
            if renewed:
                self._deadline_monotonic = time.monotonic() + self.ttl_seconds
        if not renewed:
            # Keep local leadership marked as held until the worker has actually
            # stopped. This prevents another device taking over while stop is stuck.
            try:
                if self.on_lost:
                    self.on_lost()
            except Exception:
                return False
            with self._lock:
                self.held = False
                self._deadline_monotonic = 0.0
        return renewed

    def release(self) -> bool:
        with self._lock:
            if not self.held:
                return False
            try:
                released = self.client.release_lease(
                    self.uid, self.device_id, self.lease_id
                )
            except SyncError:
                released = False
            self.held = False
            self._deadline_monotonic = 0.0
            return released

    def is_valid(self) -> bool:
        """Return false before lease expiry, with a safety margin after sleep/resume."""
        with self._lock:
            if not self.held:
                return False
            valid = time.monotonic() < self._deadline_monotonic - self.safety_margin_seconds
        if valid:
            return True
        try:
            if self.on_lost:
                self.on_lost()
        except Exception:
            # The worker did not stop: retain the lease and keep heartbeating.
            return False
        with self._lock:
            self.held = False
            self._deadline_monotonic = 0.0
        return False

    def run_heartbeat(self, stop_event: threading.Event) -> None:
        """Run in a daemon thread; a lost lease invokes on_lost and exits."""
        while not stop_event.wait(self.heartbeat_seconds):
            if not self.held:
                continue
            self.renew()


