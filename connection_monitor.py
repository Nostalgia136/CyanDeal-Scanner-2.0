"""Persistent, spam-resistant connectivity outage state for CyanDeal."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def internet_reachable(*, timeout: int = 5) -> bool:
    """Check network reachability without treating an HTTP response as offline."""
    try:
        with urllib.request.urlopen("https://api.telegram.org", timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


class ConnectionOutageTracker:
    """Detect sustained offline periods and emit one event per transition."""

    def __init__(self, path: str | Path, *, failure_threshold: int = 2):
        self.path = Path(path)
        self.failure_threshold = max(1, int(failure_threshold))
        self.state: dict[str, Any] = {
            "consecutive_failures": 0,
            "outage_started_at": None,
            "disconnect_notice_sent": False,
        }
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.state.update(data)
        except (OSError, json.JSONDecodeError):
            pass

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(self.state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary, self.path)

    def observe(self, connected: bool, *, now: float | None = None) -> dict[str, Any] | None:
        now = time.time() if now is None else float(now)
        if not connected:
            self.state["consecutive_failures"] = int(self.state.get("consecutive_failures", 0)) + 1
            if (
                self.state.get("outage_started_at") is None
                and self.state["consecutive_failures"] >= self.failure_threshold
            ):
                self.state["outage_started_at"] = now
                self.state["disconnect_notice_sent"] = False
                self._save()
                return {"event": "disconnected", "started_at": now}
            self._save()
            if self.state.get("outage_started_at") is not None and not self.state.get("disconnect_notice_sent"):
                return {"event": "disconnected_pending", "started_at": float(self.state["outage_started_at"])}
            return None

        self.state["consecutive_failures"] = 0
        pending_recovery = self.state.get("pending_recovery")
        if isinstance(pending_recovery, dict):
            return {"event": "reconnected_pending", **pending_recovery}
        started_at = self.state.get("outage_started_at")
        if started_at is not None:
            notice_sent = bool(self.state.get("disconnect_notice_sent"))
            recovery = {
                "started_at": float(started_at),
                "ended_at": now,
                "duration_seconds": max(0, int(now - float(started_at))),
                "disconnect_notice_sent": notice_sent,
            }
            self.state["outage_started_at"] = None
            self.state["disconnect_notice_sent"] = False
            self.state["pending_recovery"] = recovery
            self._save()
            return {"event": "reconnected", **recovery}
        self._save()
        return None

    def mark_recovery_notice_sent(self) -> None:
        self.state["pending_recovery"] = None
        self._save()

    def mark_disconnect_notice_sent(self) -> None:
        self.state["disconnect_notice_sent"] = True
        self._save()
