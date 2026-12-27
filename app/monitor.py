"""Headless spa monitor that alerts on lost communication and low water temperature."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.models import SpaSnapshot
from app.paths import data_dir
from app.spa_manager import SpaManager

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("geckospa.monitor")

DEFAULT_COMMS_TIMEOUT_SECONDS = 300.0
DEFAULT_MIN_TEMP = 101.0
DEFAULT_POLL_SECONDS = 5.0
DEFAULT_REMIND_SECONDS = 1800.0
DEFAULT_STALE_DATA_SECONDS = 90.0


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    return float(raw)


def _iso_now() -> str:
    return datetime.now(tz=UTC).isoformat()


def communicating(snapshot: SpaSnapshot, stale_after: float) -> bool:
    """Return True when the monitor is still receiving live spa data."""
    if snapshot.connection != "connected":
        return False
    hardware = snapshot.hardware
    if hardware.responding_to_pings:
        return True
    age = hardware.heartbeat_age_seconds
    if age is not None and age <= stale_after:
        return True
    if snapshot.temperature.temperature_valid and snapshot.temperature.current is not None:
        last_data = hardware.last_data_at
        if last_data:
            try:
                stamped = datetime.fromisoformat(last_data)
            except ValueError:
                return True
            if stamped.tzinfo is None:
                stamped = stamped.replace(tzinfo=UTC)
            age_seconds = (datetime.now(tz=UTC) - stamped.astimezone(UTC)).total_seconds()
            return age_seconds <= stale_after
        return True
    return False


@dataclass
class AlertState:
    comms_alerted: bool = False
    temp_alerted: bool = False
    last_comms_alert_at: float | None = None
    last_temp_alert_at: float | None = None


class Notifier:
    """Writes alerts to the journal, a local log, Pushover, and ntfy when configured."""

    def __init__(self) -> None:
        self._topic = os.getenv("NTFY_TOPIC", "").strip()
        self._server = os.getenv("NTFY_SERVER", "https://ntfy.sh").strip().rstrip("/")
        self._pushover_token = os.getenv("PUSHOVER_TOKEN", "").strip()
        self._pushover_user = os.getenv("PUSHOVER_USER", "").strip()
        self._log_path = data_dir() / "alerts.log"

    @property
    def subscribe_url(self) -> str | None:
        if not self._topic:
            return None
        return f"{self._server}/{self._topic}"

    @property
    def pushover_configured(self) -> bool:
        return bool(self._pushover_token and self._pushover_user)

    async def send(self, title: str, message: str, *, priority: str = "high", tags: str = "warning") -> None:
        line = f"{_iso_now()} {title}: {message}"
        logger.warning("%s", line)
        try:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._log_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            logger.exception("Could not write the alert log")
        if self.pushover_configured:
            await asyncio.to_thread(self._post_pushover, title, message, priority)
        if self._topic:
            await asyncio.to_thread(self._post_ntfy, title, message, priority, tags)

    def _post_pushover(self, title: str, message: str, priority: str) -> None:
        payload = urllib.parse.urlencode(
            {
                "token": self._pushover_token,
                "user": self._pushover_user,
                "title": title,
                "message": message,
                "priority": "1" if priority == "high" else "0",
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            "https://api.pushover.net/1/messages.json",
            data=payload,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                response.read()
        except (urllib.error.URLError, TimeoutError, OSError):
            logger.exception("Pushover alert failed")

    def _post_ntfy(self, title: str, message: str, priority: str, tags: str) -> None:
        request = urllib.request.Request(
            f"{self._server}/{self._topic}",
            data=message.encode("utf-8"),
            method="POST",
            headers={
                "Title": title,
                "Priority": priority,
                "Tags": tags,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                response.read()
        except (urllib.error.URLError, TimeoutError, OSError):
            logger.exception("ntfy alert failed")


class SpaMonitor:
    """Watches SpaManager snapshots and raises the configured alerts."""

    def __init__(self, manager: SpaManager | None = None) -> None:
        self.manager = manager if manager is not None else SpaManager()
        self._owns_manager = manager is None
        self.notifier = Notifier()
        self.alerts = AlertState()
        self.comms_timeout = _env_float("COMMS_TIMEOUT_SECONDS", DEFAULT_COMMS_TIMEOUT_SECONDS)
        self.min_temp = _env_float("MIN_TEMP", DEFAULT_MIN_TEMP)
        self.poll_seconds = _env_float("POLL_SECONDS", DEFAULT_POLL_SECONDS)
        self.remind_seconds = _env_float("REMIND_SECONDS", DEFAULT_REMIND_SECONDS)
        self.stale_after = _env_float("STALE_DATA_SECONDS", DEFAULT_STALE_DATA_SECONDS)
        self._started_at = time.monotonic()
        self._last_good_comms = self._started_at
        self._status_path = data_dir() / "monitor-status.json"
        self._alert_state_path = data_dir() / "alert-state.json"
        self._restore_task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._load_alert_state()

    async def run(self) -> None:
        if self._owns_manager:
            await self.manager.start()
        try:
            await self.watch()
        finally:
            if self._owns_manager:
                await self.manager.stop()

    async def watch(self) -> None:
        """Poll the current spa session and raise alerts. Does not open a second connection."""
        logger.info(
            "Monitoring spa: comms timeout %.0fs, minimum temperature %.1f",
            self.comms_timeout,
            self.min_temp,
        )
        if self.notifier.pushover_configured:
            logger.info("Phone alerts publish through Pushover")
        if self.notifier.subscribe_url:
            logger.info("Phone alerts publish to %s", self.notifier.subscribe_url)
        while not self._stop.is_set():
            await self._tick()
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_seconds)
            except TimeoutError:
                continue

    def stop(self) -> None:
        self._stop.set()

    async def _tick(self) -> None:
        snapshot = self.manager.snapshot()
        now = time.monotonic()
        live = communicating(snapshot, self.stale_after)
        if live:
            self._last_good_comms = now
            if self.alerts.comms_alerted:
                self._schedule_restore_notice()
        else:
            lost_for = now - self._last_good_comms
            if lost_for >= self.comms_timeout:
                await self._maybe_alert_comms(snapshot, lost_for, now)

        if live:
            await self._check_temperature(snapshot, now)

        self._write_status(snapshot, live, now)

    async def _maybe_alert_comms(self, snapshot: SpaSnapshot, lost_for: float, now: float) -> None:
        due = (
            not self.alerts.comms_alerted
            or self.alerts.last_comms_alert_at is None
            or (now - self.alerts.last_comms_alert_at) >= self.remind_seconds
        )
        if not due:
            return
        minutes = lost_for / 60.0
        await self.notifier.send(
            "Spa communication lost",
            (
                f"No live spa data for {minutes:.1f} minutes. "
                f"{snapshot.connection_detail or snapshot.connection}."
            ),
        )
        self.alerts.comms_alerted = True
        self.alerts.last_comms_alert_at = now
        self._save_alert_state()

    async def _check_temperature(self, snapshot: SpaSnapshot, now: float) -> None:
        temp = snapshot.temperature
        if not temp.available or not temp.temperature_valid or temp.current is None:
            return
        unit = temp.unit or ""
        current = float(temp.current)
        if current < self.min_temp:
            due = (
                not self.alerts.temp_alerted
                or self.alerts.last_temp_alert_at is None
                or (now - self.alerts.last_temp_alert_at) >= self.remind_seconds
            )
            if not due:
                return
            setpoint = "" if temp.setpoint is None else f", setpoint {temp.setpoint:.1f}{unit}"
            await self.notifier.send(
                "Spa temperature low",
                f"Water is {current:.1f}{unit}{setpoint}. Alert threshold is {self.min_temp:.1f}{unit}.",
            )
            self.alerts.temp_alerted = True
            self.alerts.last_temp_alert_at = now
            self._save_alert_state()
            return
        if self.alerts.temp_alerted:
            await self.notifier.send(
                "Spa temperature recovered",
                f"Water is back to {current:.1f}{unit}.",
                priority="default",
                tags="white_check_mark",
            )
            self.alerts.temp_alerted = False
            self.alerts.last_temp_alert_at = None
            self._save_alert_state()

    def _schedule_restore_notice(self) -> None:
        if self._restore_task is not None and not self._restore_task.done():
            return
        self._restore_task = asyncio.create_task(self._notify_restored(), name="spa-restore-notice")

    async def _notify_restored(self) -> None:
        snapshot = self.manager.snapshot()
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline and not self._stop.is_set():
            snapshot = self.manager.snapshot()
            temp = snapshot.temperature
            if communicating(snapshot, self.stale_after) and temp.temperature_valid and temp.current is not None:
                break
            await asyncio.sleep(1.0)
        if not self.alerts.comms_alerted:
            return
        if not communicating(snapshot, self.stale_after):
            return
        await self.notifier.send(
            "Spa back online",
            self._online_message(snapshot),
            priority="default",
            tags="white_check_mark",
        )
        self.alerts.comms_alerted = False
        self.alerts.last_comms_alert_at = None
        self._save_alert_state()

    def _online_message(self, snapshot: SpaSnapshot) -> str:
        hardware = snapshot.hardware
        name = hardware.spa_name or "Spa"
        parts = [f"{name} is back online."]
        temp = snapshot.temperature
        unit = temp.unit or ""
        if temp.temperature_valid and temp.current is not None:
            parts.append(f"Water is {temp.current:.1f}{unit}.")
            if temp.setpoint is not None:
                parts.append(f"Setpoint is {temp.setpoint:.1f}{unit}.")
            if temp.heater and temp.heater != "unknown":
                parts.append(f"Heater is {temp.heater.lower()}.")
        else:
            parts.append("Water temperature is not available yet.")
        if hardware.ip_address:
            parts.append(f"Address {hardware.ip_address}.")
        return " ".join(parts)

    def _load_alert_state(self) -> None:
        try:
            payload = json.loads(self._alert_state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        self.alerts.comms_alerted = bool(payload.get("comms_alerted"))
        self.alerts.temp_alerted = bool(payload.get("temp_alerted"))

    def _save_alert_state(self) -> None:
        payload = {
            "comms_alerted": self.alerts.comms_alerted,
            "temp_alerted": self.alerts.temp_alerted,
            "updated_at": _iso_now(),
        }
        try:
            self._alert_state_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        except OSError:
            logger.exception("Could not write alert state")

    def _write_status(self, snapshot: SpaSnapshot, live: bool, now: float) -> None:
        payload: dict[str, Any] = {
            "updated_at": _iso_now(),
            "communicating": live,
            "seconds_since_comms": round(now - self._last_good_comms, 1),
            "comms_alerted": self.alerts.comms_alerted,
            "temp_alerted": self.alerts.temp_alerted,
            "min_temp": self.min_temp,
            "comms_timeout_seconds": self.comms_timeout,
            "connection": snapshot.connection,
            "connection_detail": snapshot.connection_detail,
            "temperature": snapshot.temperature.model_dump(mode="json"),
            "hardware": {
                "spa_name": snapshot.hardware.spa_name,
                "ip_address": snapshot.hardware.ip_address,
                "mac_address": snapshot.hardware.mac_address,
                "rf_link": snapshot.hardware.rf_link,
                "responding_to_pings": snapshot.hardware.responding_to_pings,
                "heartbeat_age_seconds": snapshot.hardware.heartbeat_age_seconds,
                "last_data_at": snapshot.hardware.last_data_at,
            },
        }
        try:
            self._status_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        except OSError:
            logger.exception("Could not write monitor status")


async def _main() -> None:
    monitor = SpaMonitor()
    loop = asyncio.get_running_loop()
    for signal_name in ("SIGINT", "SIGTERM"):
        try:
            loop.add_signal_handler(getattr(signal, signal_name), monitor.stop)
        except (NotImplementedError, RuntimeError, AttributeError):
            pass
    await monitor.run()


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
