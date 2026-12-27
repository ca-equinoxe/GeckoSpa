"""FastAPI server, REST commands, and live spa WebSocket."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse

from app.models import (
    AccessoryCommand,
    CommandResult,
    LightCommand,
    ReminderCommand,
    SettingCommand,
    SpaSnapshot,
    TemperatureCommand,
    WaterCareCommand,
    WaterCareScheduleCommand,
    parse_payload,
)
from app.monitor import SpaMonitor
from app.paths import static_dir
from app.spa_manager import SpaCommandError, SpaManager, SpaUnavailable

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("geckospa")

STATIC_DIR = static_dir()
STATIC_HEADERS = {"Cache-Control": "no-cache"}
manager = SpaManager()


class ConnectionHub:
    """Tracks browser sockets and broadcasts spa snapshots."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()

    async def connect(self, socket: WebSocket) -> None:
        await socket.accept()
        self._clients.add(socket)

    def disconnect(self, socket: WebSocket) -> None:
        self._clients.discard(socket)

    async def broadcast(self, snapshot: SpaSnapshot) -> None:
        payload = {"type": "state", "state": snapshot.model_dump(mode="json")}
        stale: list[WebSocket] = []
        for client in list(self._clients):
            try:
                await client.send_json(payload)
            except Exception:
                stale.append(client)
        for client in stale:
            self.disconnect(client)

    async def send_error(self, socket: WebSocket, detail: str) -> None:
        await socket.send_json({"type": "error", "detail": detail})


hub = ConnectionHub()


def _monitor_enabled() -> bool:
    return os.getenv("GECKOSPA_MONITOR", "").strip().lower() in {"1", "true", "yes", "on"}


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    manager.add_listener(hub.broadcast)
    await manager.start()
    logger.info("Spa manager started")
    monitor: SpaMonitor | None = None
    monitor_task: asyncio.Task[None] | None = None
    if _monitor_enabled():
        monitor = SpaMonitor(manager)
        monitor_task = asyncio.create_task(monitor.watch(), name="spa-monitor")
        logger.info("Spa monitor started")
    try:
        yield
    finally:
        if monitor is not None:
            monitor.stop()
        if monitor_task is not None:
            monitor_task.cancel()
            try:
                await monitor_task
            except asyncio.CancelledError:
                pass
        manager.remove_listener(hub.broadcast)
        await manager.stop()
        logger.info("Spa manager stopped")


app = FastAPI(title="GeckoSpa", lifespan=lifespan)


def _http_error(error: Exception) -> HTTPException:
    if isinstance(error, SpaUnavailable):
        return HTTPException(status_code=503, detail=str(error))
    if isinstance(error, (SpaCommandError, ValueError)):
        return HTTPException(status_code=400, detail=str(error))
    logger.exception("Spa command failed")
    return HTTPException(status_code=502, detail=str(error))


async def _json_body(request: Request) -> dict[str, Any]:
    if request.headers.get("content-type", "").startswith("application/json"):
        payload = await request.json()
    else:
        raw = await request.body()
        if not raw:
            return {}
        payload = await request.json()
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="JSON body must be an object")
    return payload


def _command_result(detail: str, state: SpaSnapshot) -> dict[str, Any]:
    return CommandResult(ok=True, detail=detail, state=state).model_dump(mode="json")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers=STATIC_HEADERS)


@app.get("/manifest.json")
async def manifest() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "manifest.json",
        media_type="application/manifest+json",
        headers=STATIC_HEADERS,
    )


@app.get("/sw.js")
async def service_worker() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers=STATIC_HEADERS,
    )


@app.get("/static/{asset_path:path}")
async def static_asset(asset_path: str) -> FileResponse:
    target = (STATIC_DIR / asset_path).resolve()
    if STATIC_DIR.resolve() not in target.parents and target != STATIC_DIR.resolve():
        raise HTTPException(status_code=404, detail="Not found")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(target, headers=STATIC_HEADERS)


@app.get("/api/state")
async def get_state() -> dict[str, Any]:
    return manager.snapshot().model_dump(mode="json")


@app.post("/api/rescan")
async def rescan() -> dict[str, Any]:
    try:
        state = await manager.rescan()
    except Exception as error:
        raise _http_error(error) from error
    return _command_result("Discovery finished", state)


@app.post("/api/temperature")
async def set_temperature(request: Request) -> dict[str, Any]:
    try:
        command = parse_payload(TemperatureCommand, await _json_body(request))
        state = await manager.set_temperature(float(command.temperature))
    except Exception as error:
        raise _http_error(error) from error
    return _command_result("Setpoint updated", state)


@app.post("/api/accessory/{accessory_id}")
async def set_accessory(accessory_id: str, request: Request) -> dict[str, Any]:
    try:
        command = parse_payload(AccessoryCommand, await _json_body(request))
        state = await manager.set_accessory(
            accessory_id,
            state=command.state,
            action=command.action,
            percentage=command.percentage,
        )
    except Exception as error:
        raise _http_error(error) from error
    return _command_result(f"{accessory_id} updated", state)


@app.post("/api/light/{light_id}")
async def set_light(light_id: str, request: Request) -> dict[str, Any]:
    try:
        command = parse_payload(LightCommand, await _json_body(request))
        state = await manager.set_light(
            light_id,
            state=command.state,
            mode=command.mode,
            action=command.action,
        )
    except Exception as error:
        raise _http_error(error) from error
    return _command_result(f"{light_id} updated", state)


@app.post("/api/watercare")
async def set_watercare(request: Request) -> dict[str, Any]:
    try:
        command = parse_payload(WaterCareCommand, await _json_body(request))
        state = await manager.set_watercare(command.mode)
    except Exception as error:
        raise _http_error(error) from error
    return _command_result("Water care mode updated", state)


@app.post("/api/watercare/schedule")
async def modify_watercare_schedule(request: Request) -> dict[str, Any]:
    try:
        command = parse_payload(WaterCareScheduleCommand, await _json_body(request))
        state = await manager.modify_watercare_schedule(
            command.mode,
            command.schedule_type,
            int(command.number),
            int(command.start_day),
            int(command.stop_day),
            int(command.start_hour),
            int(command.start_minute),
            int(command.stop_hour),
            int(command.stop_minute),
        )
    except Exception as error:
        raise _http_error(error) from error
    return _command_result("Water care schedule updated", state)


@app.post("/api/settings")
async def set_setting(request: Request) -> dict[str, Any]:
    try:
        command = parse_payload(SettingCommand, await _json_body(request))
        state = await manager.set_setting(command.id, command.value)
    except Exception as error:
        raise _http_error(error) from error
    return _command_result("Setting updated", state)


@app.post("/api/reminders/reset-all")
async def reset_all_reminders() -> dict[str, Any]:
    try:
        state = await manager.reset_all_reminders()
    except Exception as error:
        raise _http_error(error) from error
    return _command_result("Maintenance reminders reset", state)


@app.post("/api/reminders/{reminder_id}")
async def reset_reminder(reminder_id: str, request: Request) -> dict[str, Any]:
    try:
        payload = await _json_body(request)
        command = parse_payload(ReminderCommand, payload or {"action": "reset"})
        if command.action != "reset":
            raise SpaCommandError("Reminder action must be reset")
        state = await manager.reset_reminder(reminder_id)
    except Exception as error:
        raise _http_error(error) from error
    return _command_result(f"{reminder_id} reset", state)


@app.post("/api/all-off")
async def all_off() -> dict[str, Any]:
    try:
        state = await manager.all_off()
    except Exception as error:
        raise _http_error(error) from error
    return _command_result("Pumps, blowers, and lights turned off", state)


@app.websocket("/ws")
async def spa_socket(socket: WebSocket) -> None:
    await hub.connect(socket)
    try:
        await socket.send_json({"type": "state", "state": manager.snapshot().model_dump(mode="json")})
        while True:
            message = await socket.receive_json()
            if not isinstance(message, dict):
                await hub.send_error(socket, "WebSocket messages must be JSON objects")
                continue
            kind = message.get("type")
            if kind == "ping":
                await socket.send_json({"type": "pong"})
            elif kind == "state":
                await socket.send_json({"type": "state", "state": manager.snapshot().model_dump(mode="json")})
            else:
                await hub.send_error(socket, f"Unknown message type {kind}")
    except WebSocketDisconnect:
        hub.disconnect(socket)
    except Exception as error:
        logger.info("WebSocket closed: %s", error)
        hub.disconnect(socket)
        try:
            await hub.send_error(socket, str(error))
        except Exception:
            pass


@app.exception_handler(HTTPException)
async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
