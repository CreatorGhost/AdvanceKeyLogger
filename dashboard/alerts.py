"""In-memory alert ring buffer and WebSocket fan-out helper."""

from __future__ import annotations

import asyncio
import builtins
import itertools
import json
import logging
import threading
import time
from collections import deque
from typing import Any

logger = logging.getLogger(__name__)


class AlertBuffer:
    """Bounded in-memory list of operator alerts."""

    def __init__(self, max_size: int = 200) -> None:
        self._alerts: deque[dict[str, Any]] = deque(maxlen=max_size)
        self._lock = threading.Lock()
        self._seq = itertools.count(1)

    def add(
        self,
        kind: str,
        message: str,
        *,
        agent_id: str | None = None,
        level: str = "info",
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        alert = {
            "id": str(next(self._seq)),
            "kind": kind,
            "message": message,
            "agent_id": agent_id,
            "level": level,
            "timestamp": time.time(),
            "read": False,
            "data": data or {},
        }
        with self._lock:
            self._alerts.append(alert)
        return alert

    def list(self, since: float | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            alerts = list(self._alerts)
        if since is not None:
            alerts = [a for a in alerts if float(a["timestamp"]) > since]
        alerts.reverse()
        return alerts[:limit]

    def mark_read(self, ids: builtins.list[str] | None = None) -> int:
        updated = 0
        wanted = set(ids) if ids is not None else None
        with self._lock:
            for alert in self._alerts:
                if wanted is not None and alert["id"] not in wanted:
                    continue
                if not alert["read"]:
                    alert["read"] = True
                    updated += 1
        return updated

    def unread_count(self) -> int:
        with self._lock:
            return sum(1 for alert in self._alerts if not alert["read"])


def emit_alert(
    app_state: Any,
    kind: str,
    message: str,
    *,
    agent_id: str | None = None,
    level: str = "info",
    data: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Add an alert to ``app_state.alert_buffer`` and broadcast it over WS."""
    buffer = getattr(app_state, "alert_buffer", None)
    if buffer is None:
        buffer = AlertBuffer()
        try:
            app_state.alert_buffer = buffer
        except Exception:
            return None
    alert = buffer.add(kind, message, agent_id=agent_id, level=level, data=data)
    payload = json.dumps({"type": "alert", "data": alert})
    try:
        running_loop = asyncio.get_running_loop()
        from dashboard.routes.websocket import manager

        running_loop.create_task(manager.broadcast_dashboard(payload))
    except RuntimeError:
        event_loop = getattr(app_state, "event_loop", None)
        if event_loop is not None and event_loop.is_running():
            try:
                from dashboard.routes.websocket import manager

                asyncio.run_coroutine_threadsafe(manager.broadcast_dashboard(payload), event_loop)
            except Exception:
                logger.debug("Failed to schedule alert broadcast", exc_info=True)
    except Exception:
        logger.debug("Failed to broadcast alert", exc_info=True)
    return alert
