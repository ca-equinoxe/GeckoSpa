"""Async lifecycle, discovery, reconnection, and commands for an in.touch 2 spa."""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from geckolib import (
    GeckoAsyncSpaMan,
    GeckoBlower,
    GeckoConstants,
    GeckoPingProtocolHandler,
    GeckoPump,
    GeckoReminderType,
    GeckoSpaEvent,
    GeckoSpaState,
)
from geckolib.driver.protocol.watercare import (
    GeckoWatercareSchedule,
    GeckoWatercareScheduleType,
)
from geckolib.automation.light import GeckoLight

from app.paths import data_dir
from app.models import (
    AccessoryState,
    DiagnosticsState,
    HardwareInfo,
    LightState,
    PackSetting,
    PackSettingsState,
    RegisterValue,
    ReminderState,
    SensorState,
    SpaSnapshot,
    TemperatureState,
    WaterCareSchedule,
    WaterCareState,
)

logger = logging.getLogger("geckospa.manager")

Listener = Callable[[SpaSnapshot], Awaitable[None]]

SETTING_SPECS: list[dict[str, Any]] = [
    {
        "id": "TempUnits",
        "name": "Temperature units",
        "group": "Water",
        "kind": "enum",
        "labels": {"F": "°F", "C": "°C"},
    },
    {
        "id": "MinSetpointG",
        "name": "Minimum setpoint",
        "group": "Water",
        "kind": "temperature",
    },
    {
        "id": "MaxSetpointG",
        "name": "Maximum setpoint",
        "group": "Water",
        "kind": "temperature",
    },
    {
        "id": "LockMode",
        "name": "Lock mode",
        "group": "Access",
        "kind": "enum",
        "labels": {"UNLOCK": "Unlocked", "PARTIAL": "Partial lock", "FULL": "Full lock"},
    },
    {
        "id": "FiltStart",
        "name": "Filter start",
        "group": "Filtration",
        "kind": "time",
    },
    {
        "id": "FiltDur",
        "name": "Filter duration",
        "group": "Filtration",
        "kind": "time",
    },
    {
        "id": "FiltDur2",
        "name": "Second filter duration",
        "group": "Filtration",
        "kind": "time",
    },
    {
        "id": "FiltFreq",
        "name": "Filter cycles per day",
        "group": "Filtration",
        "kind": "number",
        "minimum": 0,
        "maximum": 24,
        "step": 1,
    },
    {
        "id": "O3Usage",
        "name": "Ozone usage",
        "group": "Filtration",
        "kind": "enum",
        "labels": {"Filter": "With filtration", "Always": "Always"},
    },
    {
        "id": "PumpTimeOut",
        "name": "Pump timeout",
        "group": "Timeouts",
        "kind": "number",
        "minimum": 0,
        "maximum": 255,
        "step": 1,
        "unit": "min",
    },
    {
        "id": "LightTimeOut",
        "name": "Light timeout",
        "group": "Timeouts",
        "kind": "number",
        "minimum": 0,
        "maximum": 255,
        "step": 1,
        "unit": "min",
    },
    {
        "id": "L120TimeOut",
        "name": "Light 2 timeout",
        "group": "Timeouts",
        "kind": "number",
        "minimum": 0,
        "maximum": 255,
        "step": 1,
        "unit": "min",
    },
    {
        "id": "AuxTimeOut",
        "name": "Aux timeout",
        "group": "Timeouts",
        "kind": "number",
        "minimum": 0,
        "maximum": 255,
        "step": 1,
        "unit": "min",
    },
    {
        "id": "WaterfallTimeOut",
        "name": "Waterfall timeout",
        "group": "Timeouts",
        "kind": "number",
        "minimum": 0,
        "maximum": 255,
        "step": 1,
        "unit": "min",
    },
    {
        "id": "TimeFormat",
        "name": "Time format",
        "group": "Display",
        "kind": "enum",
        "labels": {"AmPm": "12-hour", "24h": "24-hour", "NA": "Pack default"},
    },
    {
        "id": "KeypadBacklightColor",
        "name": "Keypad backlight",
        "group": "Display",
        "kind": "enum",
        "labels": {
            "OFF": "Off",
            "RED": "Red",
            "GREEN": "Green",
            "YELLOW": "Yellow",
            "BLUE": "Blue",
            "MAGENTA": "Magenta",
            "CYAN": "Cyan",
            "WHITE": "White",
        },
    },
]

WATERCARE_DESCRIPTIONS = {
    "Away From Home": "Keeps the water from freezing and runs only the filtration the pack requires while the spa is unused.",
    "Standard": "Runs the pack's normal daily filtration and holds the heating setpoint.",
    "Energy Saving": "Shifts filtration and heating toward the pack's energy-saving schedule.",
    "Super Energy Saving": "Uses the pack's lowest routine filtration and heating schedule.",
    "Weekender": "Keeps the spa ready for weekend use and relaxes the weekday schedule.",
}

REMINDER_LABELS = {
    "RINSE_FILTER": "Rinse filter",
    "CLEAN_FILTER": "Clean filter",
    "CHANGE_WATER": "Change water",
    "CHECK_SPA": "Spa check-up",
    "CHANGE_OZONATOR": "Change ozonator",
    "CHANGE_VISION_CARTRIDGE": "Change vision cartridge",
}

REMINDER_RESET_DAYS = {
    GeckoReminderType.RINSE_FILTER: 30,
    GeckoReminderType.CLEAN_FILTER: 60,
    GeckoReminderType.CHANGE_WATER: 90,
    GeckoReminderType.CHECK_SPA: 730,
}

WATERCARE_ALIASES = {
    "away": "Away From Home",
    "away from home": "Away From Home",
    "standard": "Standard",
    "energy saving": "Energy Saving",
    "energy": "Energy Saving",
    "super energy saving": "Super Energy Saving",
    "super": "Super Energy Saving",
    "weekender": "Weekender",
}

STATE_ALIASES = {
    "OFF": "OFF",
    "LO": "LO",
    "LOW": "LO",
    "HI": "HI",
    "HIGH": "HI",
    "ON": "ON",
}

ELECTRICAL_HINTS = (
    "volt",
    "amp",
    "current",
    "watt",
    "power",
    "freq",
    "heater",
    "triac",
)


class SpaUnavailable(RuntimeError):
    """Raised when a command needs a connected spa."""


class SpaCommandError(ValueError):
    """Raised when a command is rejected by validation or the pack."""


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, datetime):
        return _iso(value)
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    return str(value)


def _client_id() -> str:
    path = data_dir() / ".client_uuid"
    if path.is_file():
        stored = path.read_text(encoding="utf-8").strip()
        if stored:
            return stored
    created = str(uuid.uuid4())
    path.write_text(created + "\n", encoding="utf-8")
    return created


class _SpaBridge(GeckoAsyncSpaMan):
    """GeckoAsyncSpaMan subclass that forwards library events to SpaManager."""

    def __init__(self, manager: SpaManager, client_uuid: str, **kwargs: str) -> None:
        super().__init__(client_uuid, **kwargs)
        self._manager = manager

    async def handle_event(self, event: GeckoSpaEvent, **kwargs: Any) -> None:
        await self._manager.on_spa_event(event, **kwargs)


class SpaManager:
    """Owns the geckolib session and publishes a complete spa snapshot."""

    def __init__(self) -> None:
        self._spa_ip = os.getenv("SPA_IP", "").strip() or None
        self._spa_mac = os.getenv("SPA_MAC", "").strip() or None
        self._bridge: _SpaBridge | None = None
        self._listeners: list[Listener] = []
        self._lock = asyncio.Lock()
        self._supervisor: asyncio.Task[None] | None = None
        self._notify_task: asyncio.Task[None] | None = None
        self._ping_task: asyncio.Task[None] | None = None
        self._stopping = False
        self._watched_facade_id: int | None = None
        self._connection_detail = "Starting"
        self._last_error: str | None = None
        self._reconnect_attempt = 0
        self._backoff_seconds = 2.0
        self._next_retry_at: float | None = None
        self._ping_latency_ms: float | None = None
        self._busy_since: float | None = None
        self._last_snapshot = self._empty_snapshot()

    def add_listener(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def remove_listener(self, listener: Listener) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    async def start(self) -> None:
        self._stopping = False
        # GeckoAsyncSpaMan auto-locates and auto-connects when spa_address or
        # spa_identifier is passed in. SpaManager already owns discovery and
        # reconnection, so start the library manager with no kwargs and keep
        # SPA_IP / SPA_MAC for this class.
        self._bridge = _SpaBridge(self, _client_id())
        await self._bridge.__aenter__()
        self._supervisor = asyncio.create_task(self._supervise(), name="spa-supervisor")
        self._ping_task = asyncio.create_task(self._ping_loop(), name="spa-ping-latency")
        self._schedule_notify()

    async def stop(self) -> None:
        self._stopping = True
        for task in (self._supervisor, self._ping_task, self._notify_task):
            if task is not None:
                task.cancel()
        for task in (self._supervisor, self._ping_task, self._notify_task):
            if task is not None:
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._supervisor = None
        self._ping_task = None
        self._notify_task = None
        if self._bridge is not None:
            await self._bridge.__aexit__(None, None, None)
            self._bridge = None

    def snapshot(self) -> SpaSnapshot:
        try:
            self._last_snapshot = self._build_snapshot()
        except Exception as error:
            logger.exception("Failed to build spa snapshot")
            self._last_error = str(error)
        return self._last_snapshot

    async def rescan(self) -> SpaSnapshot:
        bridge = self._require_bridge()
        async with self._lock:
            self._connection_detail = "Rescanning the local network"
            self._reconnect_attempt = 0
            self._backoff_seconds = 2.0
            self._next_retry_at = None
            await bridge.async_reset()
            await self._discover_and_connect()
        self._schedule_notify()
        return self.snapshot()

    async def set_temperature(self, temperature: float) -> SpaSnapshot:
        facade = self._require_facade()
        heater = facade.water_heater
        if not heater.is_available:
            raise SpaCommandError("This spa pack does not expose a water heater")
        minimum = float(heater.min_temp)
        maximum = float(heater.max_temp)
        if temperature < minimum or temperature > maximum:
            raise SpaCommandError(
                f"Temperature {temperature} is outside the pack range {minimum} to {maximum}"
            )
        await heater.async_set_target_temperature(temperature)
        self._schedule_notify()
        return self.snapshot()

    async def set_setting(self, setting_id: str, value: Any) -> SpaSnapshot:
        facade = self._require_facade()
        spec = next((item for item in SETTING_SPECS if item["id"] == setting_id), None)
        if spec is None:
            raise SpaCommandError(f"Setting {setting_id} is not supported")
        accessor = facade.spa.accessors.get(setting_id)
        if accessor is None:
            raise SpaCommandError(f"This spa pack does not expose {spec['name']}")
        if accessor.read_write is None:
            raise SpaCommandError(f"{spec['name']} is read-only on this pack")
        prepared = self._prepare_setting_value(facade, spec, accessor, value)
        try:
            await accessor.async_set_value(prepared)
        except (AttributeError, TypeError, ValueError) as error:
            raise SpaCommandError(str(error)) from error
        self._schedule_notify()
        return self.snapshot()

    async def set_accessory(
        self,
        accessory_id: str,
        *,
        state: str | None = None,
        action: str | None = None,
        percentage: int | None = None,
    ) -> SpaSnapshot:
        device = self._find_accessory(accessory_id)
        if action == "cycle":
            await self._cycle_accessory(device)
        elif percentage is not None and isinstance(device, GeckoPump) and device.is_variable_speed:
            if percentage < 0 or percentage > 100:
                raise SpaCommandError("Variable speed must be between 0 and 100")
            if percentage == 0:
                await device.async_turn_off()
            else:
                await device.async_turn_on(percentage=percentage)
        elif state is None:
            raise SpaCommandError("Provide state, percentage, or action=cycle")
        else:
            await self._apply_accessory_state(device, state)
        self._schedule_notify()
        return self.snapshot()

    async def set_light(
        self,
        light_id: str,
        *,
        state: str | None = None,
        mode: str | None = None,
        action: str | None = None,
    ) -> SpaSnapshot:
        light = self._find_light(light_id)
        if action == "toggle" or (state is None and mode is None and action is None):
            if light.is_on:
                await light.async_turn_off()
            else:
                await light.async_turn_on()
        elif mode is not None:
            modes = self._light_modes(light)
            chosen = self._match_mode(mode, modes)
            accessor = getattr(light, "_state_accessor", None)
            if accessor is None:
                raise SpaCommandError(f"Light {light_id} cannot set a mode")
            await accessor.async_set_value(chosen)
        elif state is not None:
            normalized = STATE_ALIASES.get(state.strip().upper())
            if normalized == "OFF":
                await light.async_turn_off()
            elif normalized in {"ON", "HI", "LO"}:
                modes = self._light_modes(light)
                if normalized in modes:
                    accessor = getattr(light, "_state_accessor", None)
                    if accessor is None:
                        raise SpaCommandError(f"Light {light_id} cannot set a mode")
                    await accessor.async_set_value(normalized)
                else:
                    await light.async_turn_on()
            else:
                raise SpaCommandError(f"Unsupported light state {state}")
        self._schedule_notify()
        return self.snapshot()

    async def set_watercare(self, mode: str) -> SpaSnapshot:
        facade = self._require_facade()
        care = facade.water_care
        if not care.is_available:
            raise SpaCommandError("This spa pack does not expose water care")
        resolved = self._resolve_watercare(mode, list(care.modes))
        await care.async_set_mode(resolved)
        self._schedule_notify()
        return self.snapshot()

    async def modify_watercare_schedule(
        self,
        mode: str,
        schedule_type: str,
        number: int,
        start_day: int,
        stop_day: int,
        start_hour: int,
        start_minute: int,
        stop_hour: int,
        stop_minute: int,
    ) -> SpaSnapshot:
        facade = self._require_facade()
        care = facade.water_care
        if not care.is_available:
            raise SpaCommandError("This spa pack does not expose water care")
        resolved = self._resolve_watercare(mode, list(care.modes))
        kind = self._resolve_schedule_type(schedule_type)
        current = next(
            (
                schedule
                for schedule in care.schedules
                if schedule.mode == list(care.modes).index(resolved)
                and schedule.schedule_type == kind
                and schedule.number == number
            ),
            None,
        )
        if current is None:
            raise SpaCommandError(
                f"No {kind.name.lower()} schedule {number} exists for {resolved}"
            )
        try:
            updated = GeckoWatercareSchedule(
                current.mode,
                current.schedule_type,
                current.number,
                int(start_day),
                int(stop_day),
                int(start_hour),
                int(start_minute),
                int(stop_hour),
                int(stop_minute),
            )
        except (TypeError, ValueError) as error:
            raise SpaCommandError(str(error)) from error
        modified = await care.async_modify_schedule(updated)
        if not modified:
            raise SpaCommandError("The spa did not accept the schedule change")
        self._schedule_notify()
        return self.snapshot()

    def _resolve_schedule_type(self, schedule_type: str) -> GeckoWatercareScheduleType:
        cleaned = schedule_type.strip().upper()
        try:
            return GeckoWatercareScheduleType[cleaned]
        except KeyError as error:
            available = ", ".join(item.name for item in GeckoWatercareScheduleType)
            raise SpaCommandError(
                f"Schedule type {schedule_type} is not supported. Available: {available}"
            ) from error

    async def reset_reminder(self, reminder_id: str) -> SpaSnapshot:
        return await self._reset_reminders([reminder_id])

    async def reset_all_reminders(self) -> SpaSnapshot:
        facade = self._require_facade()
        manager = facade.reminders_manager
        if not manager.is_available:
            raise SpaCommandError("This spa pack does not expose maintenance reminders")
        ids = [reminder.reminder_type.name for reminder in manager.reminders]
        if not ids:
            raise SpaCommandError("The spa did not report any maintenance reminders")
        return await self._reset_reminders(ids)

    async def _reset_reminders(self, reminder_ids: list[str]) -> SpaSnapshot:
        facade = self._require_facade()
        manager = facade.reminders_manager
        if not manager.is_available:
            raise SpaCommandError("This spa pack does not expose maintenance reminders")
        def _token(value: str) -> str:
            return value.strip().upper().replace("-", "_").replace(" ", "_")

        wanted = {_token(item) for item in reminder_ids}
        matched = []
        found_tokens: set[str] = set()
        for reminder in manager.reminders:
            aliases = {
                _token(reminder.reminder_type.name),
                _token(reminder.description),
                _token(REMINDER_LABELS.get(reminder.reminder_type.name, "")),
            }
            aliases.discard("")
            if wanted & aliases:
                matched.append(reminder)
                found_tokens.update(aliases)
        missing = wanted - found_tokens
        if missing:
            available = ", ".join(reminder.reminder_type.name for reminder in manager.reminders)
            raise SpaCommandError(
                f"No reminder named {', '.join(sorted(missing))}. Available: {available}"
            )
        for reminder in matched:
            reset_days = REMINDER_RESET_DAYS.get(reminder.reminder_type)
            if reset_days is None:
                raise SpaCommandError(
                    f"{reminder.description} has no known reset interval on this pack"
                )
            reminder.set_days(reset_days)
        await facade.spa.async_set_reminders(
            [
                (reminder.reminder_type, reminder.days)
                for reminder in manager._all_reminders
            ]
        )
        fresh = await facade.spa.async_get_reminders()
        if fresh:
            manager.change_reminders(fresh)
        self._schedule_notify()
        return self.snapshot()

    async def all_off(self) -> SpaSnapshot:
        facade = self._require_facade()
        for pump in facade.pumps:
            if pump.is_on:
                await pump.async_turn_off()
        for blower in facade.blowers:
            if blower.is_on:
                await blower.async_turn_off()
        for light in facade.lights:
            if light.is_on:
                await light.async_turn_off()
        self._schedule_notify()
        return self.snapshot()

    async def on_spa_event(self, event: GeckoSpaEvent, **kwargs: Any) -> None:
        if event == GeckoSpaEvent.CLIENT_FACADE_IS_READY:
            facade = kwargs.get("facade") or (self._bridge.facade if self._bridge else None)
            if facade is not None:
                self._watch_facade(facade)
                self._reconnect_attempt = 0
                self._backoff_seconds = 2.0
                self._next_retry_at = None
                self._last_error = None
                self._connection_detail = "Connected"
        elif event == GeckoSpaEvent.CLIENT_FACADE_TEARDOWN:
            self._watched_facade_id = None
            self._connection_detail = "Connection lost, reconnecting"
        elif event == GeckoSpaEvent.SPA_NOT_FOUND:
            self._connection_detail = "No in.touch 2 module answered on UDP 10022"
        elif event == GeckoSpaEvent.LOCATING_STARTED:
            self._connection_detail = "Searching for the in.touch 2 module"
        elif event == GeckoSpaEvent.CONNECTION_STARTED:
            self._connection_detail = "Connecting to the spa"
        elif event == GeckoSpaEvent.RUNNING_PING_NO_RESPONSE:
            self._connection_detail = "The in.touch 2 module stopped answering pings"
        elif event == GeckoSpaEvent.ERROR_RF_ERROR:
            self._connection_detail = "The Wi-Fi module cannot reach the spa pack"
        elif event in (
            GeckoSpaEvent.CONNECTION_CANNOT_FIND_SPA_PACK,
            GeckoSpaEvent.CONNECTION_CANNOT_FIND_CONFIG_VERSION,
            GeckoSpaEvent.CONNECTION_CANNOT_FIND_LOG_VERSION,
        ):
            self._last_error = "The spa pack revision is not supported by geckolib"
            self._connection_detail = self._last_error
        self._schedule_notify()

    def _watch_facade(self, facade: Any) -> None:
        facade_id = id(facade)
        if self._watched_facade_id == facade_id:
            return
        self._watched_facade_id = facade_id

        def _changed(*_args: Any) -> None:
            self._schedule_notify()

        facade.watch(_changed)
        for device in facade.all_automation_devices:
            device.watch(_changed)

    def _schedule_notify(self) -> None:
        if self._stopping:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._notify_task is not None and not self._notify_task.done():
            return
        self._notify_task = loop.create_task(self._notify_soon())

    async def _notify_soon(self) -> None:
        await asyncio.sleep(0.12)
        snapshot = self.snapshot()
        for listener in list(self._listeners):
            try:
                await listener(snapshot)
            except Exception:
                logger.exception("Spa state listener failed")

    async def _supervise(self) -> None:
        await self._wait_for_states(
            {GeckoSpaState.IDLE, GeckoSpaState.LOCATING_SPAS},
            timeout=16.0,
        )
        async with self._lock:
            await self._discover_and_connect()
        while not self._stopping:
            await asyncio.sleep(1.0)
            bridge = self._bridge
            if bridge is None:
                continue
            if bridge.spa_state == GeckoSpaState.CONNECTED and bridge.facade is not None:
                self._reconnect_attempt = 0
                self._backoff_seconds = 2.0
                self._next_retry_at = None
                self._busy_since = None
                continue
            now = time.monotonic()
            if self._next_retry_at is not None and now < self._next_retry_at:
                continue
            if bridge.spa_state in (
                GeckoSpaState.LOCATING_SPAS,
                GeckoSpaState.CONNECTING,
                GeckoSpaState.SPA_READY,
            ):
                if self._busy_since is None:
                    self._busy_since = now
                # geckolib can sit in CONNECTING after a raced reconnect.
                # Reset and try again instead of waiting forever.
                if now - self._busy_since < 45.0:
                    continue
                logger.warning(
                    "Spa stayed in %s for %.0fs, resetting the connection",
                    bridge.spa_state.name,
                    now - self._busy_since,
                )
                self._busy_since = None
            descriptors = getattr(bridge, "_spa_descriptors", None)
            if (
                bridge.spa_state == GeckoSpaState.LOCATED_SPAS
                and descriptors
                and bridge.facade is None
            ):
                try:
                    async with self._lock:
                        await self._discover_and_connect()
                except Exception as error:
                    self._last_error = str(error)
                    logger.exception("Connect after discovery failed")
                continue
            self._reconnect_attempt += 1
            self._connection_detail = (
                f"Reconnecting, attempt {self._reconnect_attempt}"
            )
            self._schedule_notify()
            try:
                async with self._lock:
                    await bridge.async_reset()
                    await self._wait_for_states(
                        {GeckoSpaState.IDLE, GeckoSpaState.LOCATING_SPAS},
                        timeout=16.0,
                    )
                    await self._discover_and_connect()
            except Exception as error:
                self._last_error = str(error)
                logger.exception("Reconnect attempt failed")
            self._backoff_seconds = min(self._backoff_seconds * 2.0, 60.0)
            self._next_retry_at = time.monotonic() + self._backoff_seconds
            self._schedule_notify()

    async def _wait_for_states(self, states: set[GeckoSpaState], timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self._stopping:
            bridge = self._bridge
            if bridge is None or bridge.spa_state not in states:
                return
            await asyncio.sleep(0.2)

    async def _wait_for_library_connect(self, timeout: float = 30.0) -> bool:
        """Wait if geckolib's sequence pump is already connecting this spa."""
        bridge = self._bridge
        if bridge is None:
            return False
        library_owns_connect = bool(getattr(bridge, "_spa_identifier", None))
        waiting_states = {
            GeckoSpaState.LOCATING_SPAS,
            GeckoSpaState.LOCATED_SPAS,
            GeckoSpaState.CONNECTING,
            GeckoSpaState.SPA_READY,
        }
        if bridge.spa_state == GeckoSpaState.CONNECTED and bridge.facade is not None:
            return True
        if bridge.spa_state not in waiting_states:
            return False
        if not library_owns_connect and bridge.spa_state not in (
            GeckoSpaState.CONNECTING,
            GeckoSpaState.SPA_READY,
        ):
            return False
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self._stopping:
            bridge = self._bridge
            if bridge is None:
                return False
            if bridge.spa_state == GeckoSpaState.CONNECTED and bridge.facade is not None:
                self._watch_facade(bridge.facade)
                self._connection_detail = "Connected"
                self._last_error = None
                return True
            if bridge.spa_state not in waiting_states | {GeckoSpaState.CONNECTED}:
                return False
            await asyncio.sleep(0.2)
        return bool(
            self._bridge is not None
            and self._bridge.spa_state == GeckoSpaState.CONNECTED
            and self._bridge.facade is not None
        )

    async def _discover_and_connect(self) -> None:
        bridge = self._require_bridge()
        if bridge.spa_state == GeckoSpaState.CONNECTED and bridge.facade is not None:
            return
        await self._wait_for_states({GeckoSpaState.LOCATING_SPAS}, timeout=16.0)
        if bridge.spa_state == GeckoSpaState.CONNECTED and bridge.facade is not None:
            return
        if await self._wait_for_library_connect():
            return
        if bridge.spa_state == GeckoSpaState.LOCATING_SPAS:
            self._connection_detail = "Discovery is still running"
            self._last_error = self._connection_detail
            return
        descriptors = getattr(bridge, "_spa_descriptors", None)
        if descriptors is None:
            descriptors = await bridge.async_locate_spas(self._spa_ip, self._spa_mac)
        if not descriptors:
            self._connection_detail = "No in.touch 2 module answered on UDP 10022"
            self._last_error = self._connection_detail
            return
        chosen = descriptors[0]
        if self._spa_mac:
            matched = [
                item
                for item in descriptors
                if item.identifier_as_string.lower() == self._spa_mac.lower()
            ]
            if not matched:
                self._connection_detail = f"No spa matched SPA_MAC {self._spa_mac}"
                self._last_error = self._connection_detail
                return
            chosen = matched[0]
        elif self._spa_ip:
            matched = [item for item in descriptors if item.ipaddress == self._spa_ip]
            if matched:
                chosen = matched[0]
        if bridge.facade is not None:
            return
        if await self._wait_for_library_connect():
            return
        # After the first successful connect, geckolib remembers the spa
        # identifier and its sequence pump reconnects on its own. A second
        # connect from here races that pump and leaves the session stuck.
        if getattr(bridge, "_spa_identifier", None):
            if await self._wait_for_library_connect(timeout=30.0):
                return
            self._connection_detail = "The spa was found but the connection did not finish"
            self._last_error = self._connection_detail
            return
        facade = await bridge.async_connect_to_spa(chosen)
        if facade is None:
            self._connection_detail = "The spa was found but the connection did not finish"
            self._last_error = self._connection_detail
            return
        try:
            await asyncio.wait_for(facade.wait_for_one_update(), timeout=20)
        except TimeoutError:
            logger.warning("Facade connected before the first water-care update finished")
        self._watch_facade(facade)
        self._connection_detail = "Connected"
        self._last_error = None

    async def _ping_loop(self) -> None:
        while not self._stopping:
            await asyncio.sleep(5.0)
            bridge = self._bridge
            spa = None if bridge is None else bridge.spa
            if spa is None or not spa.is_connected or spa._protocol is None:
                continue
            started = time.monotonic()
            try:
                handler = await spa._protocol.get(
                    lambda: GeckoPingProtocolHandler.request(parms=spa.sendparms)
                )
            except Exception as error:
                self._last_error = f"Ping failed: {error}"
                continue
            if handler is not None:
                self._ping_latency_ms = round((time.monotonic() - started) * 1000.0, 1)
                self._schedule_notify()

    def _build_snapshot(self) -> SpaSnapshot:
        bridge = self._bridge
        connection, detail = self._connection_view(bridge)
        retry_in = None
        if self._next_retry_at is not None:
            retry_in = max(0.0, round(self._next_retry_at - time.monotonic(), 1))
        if bridge is None or bridge.facade is None or bridge.spa is None:
            snapshot = self._empty_snapshot()
            snapshot.connection = connection
            snapshot.connection_detail = detail
            snapshot.hardware.ip_address = self._spa_ip
            snapshot.hardware.mac_address = self._spa_mac
            snapshot.diagnostics.last_error = self._last_error
            snapshot.diagnostics.reconnect_attempt = self._reconnect_attempt
            snapshot.diagnostics.next_retry_seconds = retry_in
            snapshot.diagnostics.library_state = (
                None if bridge is None else bridge.spa_state.name
            )
            snapshot.updated_at = datetime.now(tz=UTC).isoformat()
            return snapshot

        facade = bridge.facade
        spa = bridge.spa
        descriptor = spa.descriptor
        last_ping = spa.last_ping_at
        heartbeat_age = None
        if last_ping is not None:
            heartbeat_age = max(
                0.0,
                (datetime.now(tz=UTC) - last_ping.astimezone(UTC)).total_seconds(),
            )
        rf_link = "up" if spa.is_responding_to_pings and spa.signal > 0 else "down"
        if spa.is_responding_to_pings and spa.signal == 0:
            rf_link = "weak"
        pack_class = getattr(spa.struct, "pack_class", None)
        pack_name = getattr(pack_class, "name", None) if pack_class is not None else None
        hardware = HardwareInfo(
            spa_name=descriptor.name,
            mac_address=descriptor.identifier_as_string,
            ip_address=descriptor.ipaddress,
            port=descriptor.port,
            firmware_en=spa.intouch_version_en or None,
            firmware_co=spa.intouch_version_co or None,
            pack_type=str(pack_name or spa.pack_type) if (pack_name or spa.pack_type) else None,
            pack_revision=spa.revision,
            config_version=spa.config_version,
            log_version=spa.log_version,
            spa_pack_struct=spa.revision,
            rf_signal_percent=int(spa.signal),
            rf_channel=int(spa.channel),
            rf_link=rf_link,
            ping_latency_ms=self._ping_latency_ms,
            last_ping_at=_iso(last_ping),
            last_data_at=_iso(spa.last_data_at),
            heartbeat_age_seconds=None if heartbeat_age is None else round(heartbeat_age, 1),
            responding_to_pings=spa.is_responding_to_pings,
        )
        return SpaSnapshot(
            connection=connection,
            connection_detail=detail,
            hardware=hardware,
            temperature=self._temperature(facade),
            accessories=self._accessories(facade),
            lights=self._lights(facade),
            switches=self._switches(facade),
            water_care=self._water_care(facade),
            reminders=self._reminders(facade),
            settings=self._settings(facade),
            diagnostics=self._diagnostics(facade, retry_in),
            updated_at=datetime.now(tz=UTC).isoformat(),
        )

    def _connection_view(self, bridge: _SpaBridge | None) -> tuple[str, str]:
        if bridge is None:
            return "offline", self._connection_detail
        state = bridge.spa_state
        if state == GeckoSpaState.CONNECTED and bridge.facade is not None:
            return "connected", self._connection_detail or "Connected"
        if state in (
            GeckoSpaState.LOCATING_SPAS,
            GeckoSpaState.CONNECTING,
            GeckoSpaState.SPA_READY,
        ):
            return "connecting", self._connection_detail
        descriptors = getattr(bridge, "_spa_descriptors", None)
        if state == GeckoSpaState.LOCATED_SPAS and descriptors:
            return "connecting", self._connection_detail
        if state in (
            GeckoSpaState.ERROR_PING_MISSED,
            GeckoSpaState.ERROR_RF_FAULT,
            GeckoSpaState.ERROR_SPA_NOT_FOUND,
            GeckoSpaState.ERROR_NEEDS_ATTENTION,
            GeckoSpaState.ERROR_NOT_SUPPORTED,
            GeckoSpaState.LOCATED_SPAS,
        ):
            return "reconnecting" if self._reconnect_attempt else "offline", self._connection_detail
        if self._reconnect_attempt:
            return "reconnecting", self._connection_detail
        return "offline", self._connection_detail

    def _temperature(self, facade: Any) -> TemperatureState:
        heater = facade.water_heater
        if not heater.is_available:
            return TemperatureState()
        unit = heater.temperature_unit
        operation = heater.current_operation
        return TemperatureState(
            available=True,
            current=heater.current_temperature,
            setpoint=heater.target_temperature,
            real_setpoint=heater.real_target_temperature,
            unit=unit,
            unit_code="C" if "C" in unit else "F",
            minimum=float(heater.min_temp),
            maximum=float(heater.max_temp),
            heater=str(operation),
            heating=operation == GeckoConstants.WATER_HEATER_HEATING,
            cooling=operation == GeckoConstants.WATER_HEATER_COOLING,
            temperature_valid=heater.is_temperature_valid,
        )

    def _accessories(self, facade: Any) -> list[AccessoryState]:
        items: list[AccessoryState] = []
        for pump in facade.pumps:
            items.append(self._pump_state(pump, self._pump_kind(pump)))
        for blower in facade.blowers:
            items.append(self._pump_state(blower, "blower"))
        return items

    def _pump_kind(self, pump: GeckoPump) -> str:
        key = pump.key.lower()
        if key == "waterfall":
            return "waterfall"
        if "bubble" in pump.name.lower() or key.startswith("bg"):
            return "bubble"
        return "pump"

    def _pump_state(self, pump: GeckoPump, kind: str) -> AccessoryState:
        modes = [str(mode) for mode in pump.modes]
        percentage = None
        state = str(pump.state)
        if pump.is_variable_speed:
            try:
                percentage = int(pump.percentage)
            except (TypeError, ValueError):
                percentage = 0
            state = "OFF" if not pump.is_on else str(percentage)
            modes = ["OFF", "ON"]
        elif not modes:
            modes = ["OFF", "ON"]
        pump_type = None
        if isinstance(pump, GeckoBlower):
            pump_type = "blower"
        else:
            pump_type = pump.pump_type.name.lower()
        return AccessoryState(
            id=pump.key,
            name=pump.name,
            kind=kind,
            state=state,
            is_on=bool(pump.is_on),
            modes=modes,
            pump_type=pump_type,
            variable_speed=bool(pump.is_variable_speed),
            percentage=percentage,
        )

    def _lights(self, facade: Any) -> list[LightState]:
        lights: list[LightState] = []
        for light in facade.lights:
            lights.append(
                LightState(
                    id=light.key,
                    name=light.name,
                    state=str(light.state),
                    is_on=bool(light.is_on),
                    modes=self._light_modes(light),
                )
            )
        return lights

    def _light_modes(self, light: GeckoLight) -> list[str]:
        accessor = getattr(light, "_state_accessor", None)
        if accessor is not None and accessor.items:
            return [str(item) for item in accessor.items]
        return ["OFF", "ON"]

    def _switches(self, facade: Any) -> list[AccessoryState]:
        switches: list[AccessoryState] = []
        for switch in facade.switches:
            state = "ON" if switch.is_on else "OFF"
            switches.append(
                AccessoryState(
                    id=switch.key,
                    name=switch.name,
                    kind="switch",
                    state=state,
                    is_on=bool(switch.is_on),
                    modes=["OFF", "ON"],
                )
            )
        return switches

    def _water_care(self, facade: Any) -> WaterCareState:
        care = facade.water_care
        sensors = {sensor.name: sensor for sensor in facade.binary_sensors}
        clean = sensors.get("Filter Status:Clean")
        purge = sensors.get("Filter Status:Purge")
        schedules: list[WaterCareSchedule] = []
        if care.is_available:
            for schedule in care.schedules:
                mode_index = int(schedule.mode)
                mode_name = (
                    care.modes[mode_index]
                    if 0 <= mode_index < len(care.modes)
                    else str(schedule.mode)
                )
                schedules.append(
                    WaterCareSchedule(
                        mode=mode_name,
                        schedule_type=str(getattr(schedule.schedule_type, "name", schedule.schedule_type)),
                        number=int(schedule.number),
                        start_day=int(schedule.start_day),
                        stop_day=int(schedule.stop_day),
                        start_hour=int(schedule.start_hour),
                        start_minute=int(schedule.start_minute),
                        stop_hour=int(schedule.stop_hour),
                        stop_minute=int(schedule.stop_minute),
                    )
                )
        modes = list(care.modes) if care.is_available else []
        return WaterCareState(
            available=bool(care.is_available),
            mode=None if not care.is_available or care.mode is None else care.state,
            modes=modes,
            descriptions={mode: WATERCARE_DESCRIPTIONS.get(mode, mode) for mode in modes},
            filter_clean=None if clean is None else bool(clean.is_on),
            filter_purge=None if purge is None else bool(purge.is_on),
            schedules=schedules,
        )

    def _reminders(self, facade: Any) -> list[ReminderState]:
        manager = facade.reminders_manager
        if not manager.is_available:
            return []
        reminders: list[ReminderState] = []
        for reminder in manager.reminders:
            days = int(reminder.days)
            if days > 0:
                status = f"{days} days remaining"
            elif days == 0:
                status = "Due today"
            else:
                status = f"Overdue by {-days} days"
            type_name = reminder.reminder_type.name
            reminders.append(
                ReminderState(
                    id=type_name,
                    name=REMINDER_LABELS.get(type_name, reminder.description),
                    days_remaining=days,
                    status=status,
                    reset_days=REMINDER_RESET_DAYS.get(reminder.reminder_type),
                )
            )
        return reminders

    def _settings(self, facade: Any) -> PackSettingsState:
        items: list[PackSetting] = []
        accessors = getattr(facade.spa, "accessors", {})
        heater = facade.water_heater
        unit = heater.temperature_unit if heater.is_available else None
        for spec in SETTING_SPECS:
            accessor = accessors.get(spec["id"])
            if accessor is None:
                continue
            options = [str(item) for item in (accessor.items or [])]
            if spec["kind"] == "enum":
                options = [item for item in options if item != "NA" or str(accessor.value) == "NA"]
            minimum = spec.get("minimum")
            maximum = spec.get("maximum")
            if spec["kind"] == "temperature" and heater.is_available:
                abs_min, abs_max = self._setpoint_bounds(facade)
                minimum = abs_min
                maximum = abs_max
                if spec["id"] == "MinSetpointG" and "MaxSetpointG" in accessors:
                    maximum = min(abs_max, float(accessors["MaxSetpointG"].value))
                if spec["id"] == "MaxSetpointG" and "MinSetpointG" in accessors:
                    minimum = max(abs_min, float(accessors["MinSetpointG"].value))
            items.append(
                PackSetting(
                    id=spec["id"],
                    name=spec["name"],
                    group=spec["group"],
                    kind=spec["kind"],
                    value=_jsonable(accessor.value),
                    writable=accessor.read_write is not None,
                    options=options,
                    labels=dict(spec.get("labels") or {}),
                    minimum=None if minimum is None else float(minimum),
                    maximum=None if maximum is None else float(maximum),
                    step=None if spec.get("step") is None else float(spec["step"]),
                    unit=unit if spec["kind"] == "temperature" else spec.get("unit"),
                )
            )
        return PackSettingsState(available=bool(items), items=items)

    def _prepare_setting_value(
        self, facade: Any, spec: dict[str, Any], accessor: Any, value: Any
    ) -> Any:
        kind = spec["kind"]
        if kind == "enum":
            cleaned = str(value).strip()
            options = [str(item) for item in (accessor.items or [])]
            for option in options:
                if option.lower() == cleaned.lower():
                    return option
            labels = spec.get("labels") or {}
            for option, label in labels.items():
                if str(label).lower() == cleaned.lower() and option in options:
                    return option
            raise SpaCommandError(
                f"{spec['name']} must be one of: {', '.join(options)}"
            )
        if kind == "time":
            text = str(value).strip()
            parts = text.split(":")
            if len(parts) != 2:
                raise SpaCommandError(f"{spec['name']} must be a time like 12:00")
            try:
                hour = int(parts[0])
                minute = int(parts[1])
            except ValueError as error:
                raise SpaCommandError(f"{spec['name']} must be a time like 12:00") from error
            duration = "duration" in spec["name"].lower()
            if duration:
                if hour == 24 and minute == 0:
                    return "24:00"
                if not 0 <= hour <= 23 or not 0 <= minute <= 59:
                    raise SpaCommandError(f"{spec['name']} must be a duration like 01:00")
            elif not 0 <= hour <= 23 or not 0 <= minute <= 59:
                raise SpaCommandError(f"{spec['name']} must be a valid time")
            return f"{hour:02d}:{minute:02d}"
        if kind == "number":
            try:
                number = int(value)
            except (TypeError, ValueError) as error:
                raise SpaCommandError(f"{spec['name']} must be a whole number") from error
            minimum = spec.get("minimum")
            maximum = spec.get("maximum")
            if minimum is not None and number < minimum:
                raise SpaCommandError(f"{spec['name']} must be at least {minimum}")
            if maximum is not None and number > maximum:
                raise SpaCommandError(f"{spec['name']} must be at most {maximum}")
            return number
        if kind == "temperature":
            try:
                temperature = float(value)
            except (TypeError, ValueError) as error:
                raise SpaCommandError(f"{spec['name']} must be a temperature") from error
            accessors = facade.spa.accessors
            minimum, maximum = self._setpoint_bounds(facade)
            if spec["id"] == "MinSetpointG" and "MaxSetpointG" in accessors:
                maximum = min(maximum, float(accessors["MaxSetpointG"].value))
            if spec["id"] == "MaxSetpointG" and "MinSetpointG" in accessors:
                minimum = max(minimum, float(accessors["MinSetpointG"].value))
            if temperature < minimum or temperature > maximum:
                raise SpaCommandError(
                    f"{spec['name']} must be between {minimum} and {maximum}"
                )
            return temperature
        raise SpaCommandError(f"{spec['name']} cannot be changed")

    def _setpoint_bounds(self, facade: Any) -> tuple[float, float]:
        heater = facade.water_heater
        unit_code = "F"
        if heater.is_available and "C" in str(heater.temperature_unit):
            unit_code = "C"
        if unit_code == "C":
            floor, ceiling = 15.0, 40.0
        else:
            floor, ceiling = 59.0, 104.0
        accessors = facade.spa.accessors
        if "MinSetpointG" in accessors:
            floor = min(floor, float(accessors["MinSetpointG"].value))
        if "MaxSetpointG" in accessors:
            ceiling = max(ceiling, float(accessors["MaxSetpointG"].value))
        return floor, ceiling

    def _diagnostics(self, facade: Any, retry_in: float | None) -> DiagnosticsState:
        error_text = str(facade.error_sensor.state)
        errors = [] if error_text in {"None", "No errors or warnings", ""} else [
            part.strip() for part in error_text.split(",") if part.strip()
        ]
        sensors: list[SensorState] = []
        for sensor in facade.sensors:
            sensors.append(
                SensorState(
                    id=sensor.key,
                    name=sensor.name,
                    state=_jsonable(sensor.state),
                    unit=sensor.unit_of_measurement,
                )
            )
        for sensor in facade.binary_sensors:
            sensors.append(
                SensorState(
                    id=sensor.key,
                    name=sensor.name,
                    state=_jsonable(sensor.state),
                    binary=True,
                    is_on=bool(sensor.is_on),
                )
            )
        registers: list[RegisterValue] = []
        electrical: list[SensorState] = []
        for key, accessor in facade.spa.accessors.items():
            value = _jsonable(accessor.value)
            registers.append(
                RegisterValue(
                    key=str(key),
                    tag=str(accessor.tag),
                    value=value,
                    accessor_type=str(accessor.accessor_type),
                    position=int(accessor.pos),
                    writable=bool(accessor.read_write and "W" in str(accessor.read_write).upper()),
                )
            )
            haystack = f"{key} {accessor.tag}".lower()
            if any(hint in haystack for hint in ELECTRICAL_HINTS):
                electrical.append(
                    SensorState(id=str(key), name=str(accessor.tag), state=value)
                )
        registers.sort(key=lambda item: item.key.lower())
        return DiagnosticsState(
            errors=errors,
            error_summary="None" if not errors else ", ".join(errors),
            sensors=sensors,
            electrical=electrical,
            registers=registers,
            last_error=self._last_error,
            reconnect_attempt=self._reconnect_attempt,
            next_retry_seconds=retry_in,
            library_state=None if self._bridge is None else self._bridge.spa_state.name,
        )

    def _empty_snapshot(self) -> SpaSnapshot:
        return SpaSnapshot(
            connection="offline",
            connection_detail=self._connection_detail,
            updated_at=datetime.now(tz=UTC).isoformat(),
        )

    def _require_bridge(self) -> _SpaBridge:
        if self._bridge is None:
            raise SpaUnavailable("The spa manager is not running")
        return self._bridge

    def _require_facade(self) -> Any:
        bridge = self._require_bridge()
        if bridge.facade is None or bridge.spa_state != GeckoSpaState.CONNECTED:
            raise SpaUnavailable("The spa is not connected")
        return bridge.facade

    def _find_accessory(self, accessory_id: str) -> Any:
        facade = self._require_facade()
        wanted = accessory_id.strip().lower()
        for device in [*facade.pumps, *facade.blowers, *facade.switches]:
            if device.key.lower() == wanted or device.name.lower() == wanted:
                return device
        raise SpaCommandError(f"No accessory named {accessory_id}")

    def _find_light(self, light_id: str) -> GeckoLight:
        facade = self._require_facade()
        wanted = light_id.strip().lower()
        for light in facade.lights:
            if light.key.lower() == wanted or light.name.lower() == wanted:
                return light
        raise SpaCommandError(f"No light named {light_id}")

    async def _cycle_accessory(self, device: Any) -> None:
        if isinstance(device, GeckoPump) and device.is_variable_speed:
            current = int(device.percentage or 0)
            nxt = 0 if current >= 100 else (50 if current <= 0 else 100)
            if nxt == 0:
                await device.async_turn_off()
            else:
                await device.async_turn_on(percentage=nxt)
            return
        modes = [str(mode) for mode in getattr(device, "modes", [])] or ["OFF", "ON"]
        current = str(getattr(device, "mode", getattr(device, "state", "OFF")))
        if current not in modes:
            current = "ON" if getattr(device, "is_on", False) else "OFF"
        index = modes.index(current) if current in modes else 0
        chosen = modes[(index + 1) % len(modes)]
        await self._apply_accessory_state(device, chosen)

    async def _apply_accessory_state(self, device: Any, state: str) -> None:
        raw = state.strip()
        if isinstance(device, GeckoPump) and device.is_variable_speed:
            if raw.upper() in {"OFF", "0"}:
                await device.async_turn_off()
                return
            if raw.upper() in {"ON", "HI", "HIGH"}:
                await device.async_turn_on(percentage=100)
                return
            try:
                percentage = int(raw)
            except ValueError as error:
                raise SpaCommandError(f"Unsupported variable-speed state {state}") from error
            if percentage < 0 or percentage > 100:
                raise SpaCommandError("Variable speed must be between 0 and 100")
            if percentage == 0:
                await device.async_turn_off()
            else:
                await device.async_turn_on(percentage=percentage)
            return
        normalized = STATE_ALIASES.get(raw.upper(), raw)
        modes = [str(mode) for mode in getattr(device, "modes", [])]
        if modes:
            chosen = self._match_mode(normalized, modes)
        else:
            chosen = normalized
        if hasattr(device, "async_set_mode") and not isinstance(device, GeckoLight):
            if chosen == "OFF" and hasattr(device, "async_turn_off"):
                await device.async_turn_off()
            else:
                await device.async_set_mode(chosen)
            return
        if chosen == "OFF":
            await device.async_turn_off()
        else:
            await device.async_turn_on()

    def _match_mode(self, requested: str, modes: list[str]) -> str:
        for mode in modes:
            if mode.lower() == requested.lower():
                return mode
        alias = STATE_ALIASES.get(requested.upper())
        if alias:
            for mode in modes:
                if mode.upper() == alias:
                    return mode
            if alias == "ON":
                for candidate in ("HI", "ON", "LO"):
                    for mode in modes:
                        if mode.upper() == candidate:
                            return mode
        raise SpaCommandError(
            f"State {requested} is not supported. Available: {', '.join(modes)}"
        )

    def _resolve_watercare(self, mode: str, modes: list[str]) -> str:
        cleaned = mode.strip()
        for item in modes:
            if item.lower() == cleaned.lower():
                return item
        alias = WATERCARE_ALIASES.get(cleaned.lower())
        if alias and alias in modes:
            return alias
        raise SpaCommandError(
            f"Water care mode {mode} is not available. Available: {', '.join(modes)}"
        )
