"""Notices when a data source stops delivering, and when it comes back."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from ..db import Database

SETTING = "tracker_health"


@dataclass(frozen=True)
class Source:
    label: str
    quiet_after_s: int
    hint: str


SOURCES: dict[str, Source] = {
    "pusher": Source("PC pusher", 20 * 60, "Check that the PC is on and `python -m gtdumper push` is running."),
    "telemetry": Source("Server and player telemetry", 30 * 60, "Every telemetry request has been failing."),
    "cdn": Source("CDN hunt", 60 * 60, "No Akamai bucket answered; new leaks would be missed."),
}


def _ago(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 120:
        return f"{minutes} min"
    hours = minutes // 60
    return f"{hours} h" if hours < 48 else f"{hours // 24} days"


class HealthMonitor:
    """A source is watched once it has delivered; time while this process was off does not count as quiet."""

    def __init__(self, db: Database, started_at: float | None = None) -> None:
        self.db = db
        self.started_at = started_at or time.time()

    def _state(self) -> dict[str, dict[str, Any]]:
        return self.db.get_setting(SETTING, {}) or {}

    def mark_ok(self, source: str, now: float | None = None) -> None:
        state = self._state()
        state[source] = {**state.get(source, {}), "last_ok_at": now or time.time()}
        self.db.set_setting(SETTING, state)

    def report(self, disabled: set[str] | None = None, now: float | None = None) -> list[dict[str, Any]]:
        now = now or time.time()
        state = self._state()
        rows = []
        for key, source in SOURCES.items():
            entry = state.get(key) or {}
            last_ok = float(entry.get("last_ok_at") or 0)
            silent_for = now - max(last_ok, self.started_at)
            if key in (disabled or set()):
                status = "off"
            elif not last_ok:
                status = "never"
            else:
                status = "quiet" if silent_for > source.quiet_after_s else "ok"
            rows.append({
                "key": key,
                "label": source.label,
                "status": status,
                "last_ok_at": last_ok,
                "quiet_after_s": source.quiet_after_s,
                "hint": source.hint,
                "alerted_at": float(entry.get("alerted_at") or 0),
            })
        return rows

    def check(self, disabled: set[str] | None = None, now: float | None = None) -> list[dict[str, Any]]:
        """Alerts for sources that just went quiet or just recovered; each change is reported once."""
        now = now or time.time()
        state = self._state()
        alerts: list[dict[str, Any]] = []
        for row in self.report(disabled, now):
            entry = state.get(row["key"], {})
            if row["status"] == "quiet" and not row["alerted_at"]:
                entry.update({"alerted_at": now, "quiet_since": row["last_ok_at"]})
                alerts.append(self._alert(row, "CRITICAL", f"{row['label']} Went Quiet",
                                          f"Nothing received for {_ago(now - row['last_ok_at'])}. {row['hint']}"))
            elif row["status"] == "ok" and row["alerted_at"] and row["last_ok_at"] > row["alerted_at"]:
                entry["alerted_at"] = 0
                silence = _ago(now - float(entry.get("quiet_since") or row["alerted_at"]))
                alerts.append(self._alert(row, "UPDATE", f"{row['label']} Is Back",
                                          f"Data is arriving again after {silence} of silence."))
        if alerts:
            self.db.set_setting(SETTING, {**self._state(), **{k: v for k, v in state.items() if v}})
        return alerts

    @staticmethod
    def _alert(row: dict[str, Any], severity: str, title: str, summary: str) -> dict[str, Any]:
        return {"severity": severity, "category": "TRACKER_HEALTH", "title": title, "summary": summary,
                "payload": {"source": row["key"], "status": row["status"]}}


def telemetry_succeeded(raw: dict[str, Any]) -> bool:
    parts = [
        *(raw.get("server_data") or {}).values(),
        raw.get("detail") or {},
        *(raw.get("stores") or {}).values(),
    ]
    return any(p.get("ok") for p in parts if isinstance(p, dict))
