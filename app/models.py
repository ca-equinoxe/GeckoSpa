"""Spa state, capabilities, diagnostics, and command payloads."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any, Literal

ConnectionState = Literal["connected", "connecting", "reconnecting", "offline"]


class DumpMixin:
    def model_dump(self, mode: str | None = None) -> dict[str, Any]:
        return asdict(self)


@dataclass
class HardwareInfo(DumpMixin):
    spa_name: str | None = None
    mac_address: str | None = None
    ip_address: str | None = None
    port: int | None = None
    firmware_en: str | None = None
    firmware_co: str | None = None
    pack_type: str | None = None
    pack_revision: str | None = None
    config_version: int | None = None
    log_version: int | None = None
    spa_pack_struct: str | None = None
    rf_signal_percent: int | None = None
    rf_channel: int | None = None
    rf_link: str = "unknown"
    ping_latency_ms: float | None = None
    last_ping_at: str | None = None
    last_data_at: str | None = None
    heartbeat_age_seconds: float | None = None
    responding_to_pings: bool = False


@dataclass
class TemperatureState(DumpMixin):
    available: bool = False
    current: float | None = None
    setpoint: float | None = None
    real_setpoint: float | None = None
    unit: str = "°F"
    unit_code: str = "F"
    minimum: float | None = None
    maximum: float | None = None
    heater: str = "unknown"
    heating: bool = False
    cooling: bool = False
    temperature_valid: bool = False


@dataclass
class AccessoryState(DumpMixin):
    id: str
    name: str
    kind: str
    state: str
    is_on: bool = False
    modes: list[str] = field(default_factory=list)
    pump_type: str | None = None
    variable_speed: bool = False
    percentage: int | None = None


@dataclass
class LightState(DumpMixin):
    id: str
    name: str
    state: str
    is_on: bool = False
    modes: list[str] = field(default_factory=list)


@dataclass
class SensorState(DumpMixin):
    id: str
    name: str
    state: Any = None
    unit: str | None = None
    binary: bool = False
    is_on: bool | None = None


@dataclass
class ReminderState(DumpMixin):
    id: str
    name: str
    days_remaining: int
    status: str
    reset_days: int | None = None


@dataclass
class WaterCareSchedule(DumpMixin):
    mode: str
    schedule_type: str
    number: int
    start_day: int
    stop_day: int
    start_hour: int
    start_minute: int
    stop_hour: int
    stop_minute: int


@dataclass
class WaterCareState(DumpMixin):
    available: bool = False
    mode: str | None = None
    modes: list[str] = field(default_factory=list)
    descriptions: dict[str, str] = field(default_factory=dict)
    filter_clean: bool | None = None
    filter_purge: bool | None = None
    schedules: list[WaterCareSchedule] = field(default_factory=list)


@dataclass
class PackSetting(DumpMixin):
    id: str
    name: str
    group: str
    kind: str
    value: Any = None
    writable: bool = False
    options: list[str] = field(default_factory=list)
    labels: dict[str, str] = field(default_factory=dict)
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    unit: str | None = None


@dataclass
class PackSettingsState(DumpMixin):
    available: bool = False
    items: list[PackSetting] = field(default_factory=list)


@dataclass
class RegisterValue(DumpMixin):
    key: str
    tag: str
    value: Any = None
    accessor_type: str | None = None
    position: int | None = None
    writable: bool = False


@dataclass
class DiagnosticsState(DumpMixin):
    errors: list[str] = field(default_factory=list)
    error_summary: str = "No spa connected"
    sensors: list[SensorState] = field(default_factory=list)
    electrical: list[SensorState] = field(default_factory=list)
    registers: list[RegisterValue] = field(default_factory=list)
    last_error: str | None = None
    reconnect_attempt: int = 0
    next_retry_seconds: float | None = None
    library_state: str | None = None


@dataclass
class SpaSnapshot(DumpMixin):
    updated_at: str
    connection: ConnectionState = "offline"
    connection_detail: str = "Offline"
    hardware: HardwareInfo = field(default_factory=HardwareInfo)
    temperature: TemperatureState = field(default_factory=TemperatureState)
    accessories: list[AccessoryState] = field(default_factory=list)
    lights: list[LightState] = field(default_factory=list)
    switches: list[AccessoryState] = field(default_factory=list)
    water_care: WaterCareState = field(default_factory=WaterCareState)
    reminders: list[ReminderState] = field(default_factory=list)
    settings: PackSettingsState = field(default_factory=PackSettingsState)
    diagnostics: DiagnosticsState = field(default_factory=DiagnosticsState)


@dataclass
class TemperatureCommand:
    temperature: float


@dataclass
class AccessoryCommand:
    state: str | None = None
    action: Literal["cycle"] | None = None
    percentage: int | None = None


@dataclass
class LightCommand:
    state: str | None = None
    mode: str | None = None
    action: Literal["toggle"] | None = None


@dataclass
class WaterCareCommand:
    mode: str


@dataclass
class WaterCareScheduleCommand:
    mode: str
    schedule_type: str
    number: int
    start_day: int
    stop_day: int
    start_hour: int
    start_minute: int
    stop_hour: int
    stop_minute: int


@dataclass
class ReminderCommand:
    action: Literal["reset"] = "reset"


@dataclass
class SettingCommand:
    id: str
    value: Any


@dataclass
class CommandResult(DumpMixin):
    ok: bool
    detail: str
    state: SpaSnapshot


@dataclass
class ErrorBody(DumpMixin):
    detail: str


def parse_payload(cls: type, payload: Any) -> Any:
    if not isinstance(payload, dict):
        raise ValueError("JSON body must be an object")
    allowed = {item.name for item in fields(cls)}
    unknown = set(payload) - allowed
    if unknown:
        raise ValueError(f"Unknown fields: {', '.join(sorted(unknown))}")
    try:
        return cls(**payload)
    except TypeError as error:
        raise ValueError(str(error)) from error
