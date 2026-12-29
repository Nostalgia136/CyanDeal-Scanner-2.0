"""HTTPS client for the trusted CyanDeal device-token issuer.

CI also validates this module on the Windows build runner.

The issuer URL is public configuration. Firebase owner ID tokens are sent only
over HTTPS and returned refresh tokens must be persisted with the existing DPAPI
session store; this module never writes credentials to disk or logs them.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable


class DeviceIssuerError(RuntimeError):
    """Raised when the trusted device issuer rejects or cannot process a request."""


class TrustedDeviceIssuerClient:
    def __init__(
        self,
        base_url: str,
        *,
        opener: Callable = urllib.request.urlopen,
        timeout: int = 20,
    ):
        parsed = urllib.parse.urlparse(str(base_url or "").strip())
        if parsed.scheme != "https" or not parsed.netloc:
            raise DeviceIssuerError("Địa chỉ dịch vụ cấp quyền phải dùng HTTPS.")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise DeviceIssuerError("Địa chỉ dịch vụ cấp quyền không hợp lệ.")
        self.base_url = base_url.rstrip("/")
        self.opener = opener
        self.timeout = max(5, min(int(timeout), 30))

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + path,
            data=body,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with self.opener(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
                data = json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            # Do not include request payloads or tokens in the exception.
            try:
                detail = json.loads(exc.read().decode("utf-8", errors="replace"))
                message = str(detail.get("error") or "Dịch vụ cấp quyền từ chối yêu cầu.")
            except (ValueError, AttributeError):
                message = "Dịch vụ cấp quyền từ chối yêu cầu."
            raise DeviceIssuerError(f"{message} (HTTP {exc.code})") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DeviceIssuerError("Không kết nối được dịch vụ ghép nối thiết bị.") from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise DeviceIssuerError("Dịch vụ cấp quyền trả dữ liệu không hợp lệ.") from exc
        if not isinstance(data, dict):
            raise DeviceIssuerError("Dịch vụ cấp quyền trả dữ liệu không hợp lệ.")
        return data

    @staticmethod
    def _required_session(data: dict[str, Any]) -> dict[str, Any]:
        required = ("uid", "id_token", "refresh_token")
        if any(not str(data.get(key) or "").strip() for key in required):
            raise DeviceIssuerError("Dịch vụ không cấp đủ thông tin phiên Firebase.")
        try:
            expires_in = max(60, min(int(data.get("expires_in", 3600)), 3600))
        except (TypeError, ValueError) as exc:
            raise DeviceIssuerError("Thời hạn phiên Firebase không hợp lệ.") from exc
        return {
            "uid": str(data["uid"]),
            "id_token": str(data["id_token"]),
            "refresh_token": str(data["refresh_token"]),
            "expires_in": expires_in,
            "device": data.get("device") if isinstance(data.get("device"), dict) else {},
        }

    def create_session(self, owner_id_token: str, device_id: str, label: str, device_secret: str) -> dict[str, Any]:
        return self._required_session(self._post("/v1/session", {
            "id_token": owner_id_token,
            "device_id": device_id,
            "label": label,
            "device_secret": device_secret,
        }))

    def create_pairing_code(self, owner_id_token: str, device_id: str, device_secret: str) -> dict[str, Any]:
        data = self._post("/v1/pairing/create", {
            "id_token": owner_id_token,
            "device_id": device_id,
            "device_secret": device_secret,
        })
        code = str(data.get("pairing_code") or "")
        if len(code) != 20:
            raise DeviceIssuerError("Dịch vụ không trả mã ghép nối hợp lệ.")
        return {"pairing_code": code, "expires_in": int(data.get("expires_in", 300))}

    def redeem_pairing_code(
        self,
        owner_id_token: str,
        device_id: str,
        label: str,
        pairing_code: str,
        device_secret: str,
    ) -> dict[str, Any]:
        return self._required_session(self._post("/v1/pairing/redeem", {
            "id_token": owner_id_token,
            "device_id": device_id,
            "label": label,
            "pairing_code": pairing_code,
            "device_secret": device_secret,
        }))

    def list_devices(self, owner_id_token: str, device_id: str, device_secret: str) -> list[dict[str, Any]]:
        data = self._post("/v1/devices", {
            "id_token": owner_id_token,
            "device_id": device_id,
            "device_secret": device_secret,
        })
        devices = data.get("devices")
        if not isinstance(devices, list):
            raise DeviceIssuerError("Danh sách thiết bị từ dịch vụ không hợp lệ.")
        return [item for item in devices if isinstance(item, dict)]

    def revoke_device(
        self, owner_id_token: str, device_id: str, target_device_id: str,
        device_secret: str,
    ) -> bool:
        data = self._post("/v1/devices/revoke", {
            "id_token": owner_id_token,
            "device_id": device_id,
            "target_device_id": target_device_id,
            "device_secret": device_secret,
        })
        return data.get("revoked") is True
