"""On-device HTTP and WebSocket server for the Android app."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from typing import Any

from aiohttp import WSMsgType, web

from app.models import (
    AccessoryCommand,
    CommandResult,
    LightCommand,
    ReminderCommand,
    SettingCommand,
    TemperatureCommand,
    WaterCareCommand,
    WaterCareScheduleCommand,
    parse_payload,
)
from app.paths import static_dir
from app.spa_manager import SpaCommandError, SpaManager, SpaUnavailable

logger = logging.getLogger("geckospa.android")

_thread: threading.Thread | None = None
_loop: asyncio.AbstractEventLoop | None = None
_runner: web.AppRunner | None = None
_manager: SpaManager | None = None
_ready = threading.Event()
_start_error: str | None = None
_clients: set[web.WebSocketResponse] = set()


def start(home: str, static: str, port: int) -> None:
    """Start the local server if it is not already running."""
    global _thread, _start_error
    os.environ["HOME"] = home
    os.environ["GECKOSPA_DATA_DIR"] = home
    os.environ["GECKOSPA_STATIC"] = static
    if _thread is not None and _thread.is_alive():
        return
    _ready.clear()
    _start_error = None
    _thread = threading.Thread(
        target=_run,
        args=(int(port),),
        name="geckospa-android-server",
        daemon=True,
    )
    _thread.start()
    if not _ready.wait(timeout=20):
        raise RuntimeError(_start_error or "The spa server did not start")
    if _start_error:
        raise RuntimeError(_start_error)


def stop() -> None:
    loop = _loop
    if loop is None:
        return
    future = asyncio.run_coroutine_threadsafe(_shutdown(), loop)
    try:
        future.result(timeout=10)
    except Exception:
        logger.exception("Failed to stop the Android spa server")
    loop.call_soon_threadsafe(loop.stop)
    thread = _thread
    if thread is not None:
        thread.join(timeout=10)


def is_ready() -> bool:
    return _ready.is_set() and _start_error is None


def _run(port: int) -> None:
    global _loop, _start_error
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    loop = asyncio.new_event_loop()
    _loop = loop
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(_startup(port))
        _ready.set()
        loop.run_forever()
    except Exception as error:
        _start_error = str(error)
        logger.exception("Android spa server failed")
        _ready.set()
    finally:
        try:
            loop.run_until_complete(_shutdown())
        except Exception:
            logger.exception("Android spa server cleanup failed")
        loop.close()
        _loop = None


async def _startup(port: int) -> None:
    global _manager, _runner
    manager = SpaManager()
    manager.add_listener(_broadcast)
    await manager.start()
    _manager = manager
    app = web.Application()
    app.router.add_get("/", _index)
    app.router.add_get("/manifest.json", _manifest)
    app.router.add_get("/sw.js", _service_worker)
    app.router.add_get("/static/{asset_path:.*}", _static_asset)
    app.router.add_get("/api/state", _get_state)
    app.router.add_post("/api/rescan", _rescan)
    app.router.add_post("/api/temperature", _set_temperature)
    app.router.add_post("/api/accessory/{accessory_id}", _set_accessory)
    app.router.add_post("/api/light/{light_id}", _set_light)
    app.router.add_post("/api/watercare", _set_watercare)
    app.router.add_post("/api/watercare/schedule", _modify_watercare_schedule)
    app.router.add_post("/api/settings", _set_setting)
    app.router.add_post("/api/reminders/reset-all", _reset_all_reminders)
    app.router.add_post("/api/reminders/{reminder_id}", _reset_reminder)
    app.router.add_post("/api/all-off", _all_off)
    app.router.add_get("/ws", _websocket)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", port)
    await site.start()
    _runner = runner
    logger.info("Android spa server listening on 127.0.0.1:%s", port)


async def _shutdown() -> None:
    global _manager, _runner
    for client in list(_clients):
        await client.close()
    _clients.clear()
    if _runner is not None:
        await _runner.cleanup()
        _runner = None
    if _manager is not None:
        await _manager.stop()
        _manager = None


def _require_manager() -> SpaManager:
    if _manager is None:
        raise SpaUnavailable("The spa manager is not running")
    return _manager


async def _broadcast(snapshot: Any) -> None:
    payload = json.dumps({"type": "state", "state": snapshot.model_dump(mode="json")})
    stale: list[web.WebSocketResponse] = []
    for client in list(_clients):
        try:
            await client.send_str(payload)
        except Exception:
            stale.append(client)
    for client in stale:
        _clients.discard(client)


def _json_error(status: int, detail: str) -> web.Response:
    return web.json_response({"detail": detail}, status=status)


def _map_error(error: Exception) -> web.Response:
    if isinstance(error, SpaUnavailable):
        return _json_error(503, str(error))
    if isinstance(error, (SpaCommandError, ValueError)):
        return _json_error(400, str(error))
    logger.exception("Spa command failed")
    return _json_error(502, str(error))


async def _read_json(request: web.Request) -> dict[str, Any]:
    if not request.can_read_body:
        return {}
    raw = await request.text()
    if not raw.strip():
        return {}
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("JSON body must be an object")
    return payload


def _result(detail: str, state: Any) -> web.Response:
    return web.json_response(CommandResult(ok=True, detail=detail, state=state).model_dump(mode="json"))


_STATIC_HEADERS = {"Cache-Control": "no-cache"}


async def _index(_request: web.Request) -> web.FileResponse:
    return web.FileResponse(static_dir() / "index.html", headers=_STATIC_HEADERS)


async def _manifest(_request: web.Request) -> web.FileResponse:
    return web.FileResponse(static_dir() / "manifest.json", headers=_STATIC_HEADERS)


async def _service_worker(_request: web.Request) -> web.FileResponse:
    return web.FileResponse(static_dir() / "sw.js", headers=_STATIC_HEADERS)


async def _static_asset(request: web.Request) -> web.StreamResponse:
    root = static_dir().resolve()
    target = (root / request.match_info["asset_path"]).resolve()
    if root not in target.parents and target != root:
        return _json_error(404, "Not found")
    if not target.is_file():
        return _json_error(404, "Not found")
    return web.FileResponse(target, headers=_STATIC_HEADERS)


async def _get_state(_request: web.Request) -> web.Response:
    return web.json_response(_require_manager().snapshot().model_dump(mode="json"))


async def _rescan(_request: web.Request) -> web.Response:
    try:
        state = await _require_manager().rescan()
    except Exception as error:
        return _map_error(error)
    return _result("Discovery finished", state)


async def _set_temperature(request: web.Request) -> web.Response:
    try:
        command = parse_payload(TemperatureCommand, await _read_json(request))
        state = await _require_manager().set_temperature(float(command.temperature))
    except Exception as error:
        return _map_error(error)
    return _result("Setpoint updated", state)


async def _set_accessory(request: web.Request) -> web.Response:
    accessory_id = request.match_info["accessory_id"]
    try:
        command = parse_payload(AccessoryCommand, await _read_json(request))
        state = await _require_manager().set_accessory(
            accessory_id,
            state=command.state,
            action=command.action,
            percentage=command.percentage,
        )
    except Exception as error:
        return _map_error(error)
    return _result(f"{accessory_id} updated", state)


async def _set_light(request: web.Request) -> web.Response:
    light_id = request.match_info["light_id"]
    try:
        command = parse_payload(LightCommand, await _read_json(request))
        state = await _require_manager().set_light(
            light_id,
            state=command.state,
            mode=command.mode,
            action=command.action,
        )
    except Exception as error:
        return _map_error(error)
    return _result(f"{light_id} updated", state)


async def _set_watercare(request: web.Request) -> web.Response:
    try:
        command = parse_payload(WaterCareCommand, await _read_json(request))
        state = await _require_manager().set_watercare(command.mode)
    except Exception as error:
        return _map_error(error)
    return _result("Water care mode updated", state)


async def _modify_watercare_schedule(request: web.Request) -> web.Response:
    try:
        command = parse_payload(WaterCareScheduleCommand, await _read_json(request))
        state = await _require_manager().modify_watercare_schedule(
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
        return _map_error(error)
    return _result("Water care schedule updated", state)


async def _set_setting(request: web.Request) -> web.Response:
    try:
        command = parse_payload(SettingCommand, await _read_json(request))
        state = await _require_manager().set_setting(command.id, command.value)
    except Exception as error:
        return _map_error(error)
    return _result("Setting updated", state)


async def _reset_all_reminders(_request: web.Request) -> web.Response:
    try:
        state = await _require_manager().reset_all_reminders()
    except Exception as error:
        return _map_error(error)
    return _result("Maintenance reminders reset", state)


async def _reset_reminder(request: web.Request) -> web.Response:
    reminder_id = request.match_info["reminder_id"]
    try:
        payload = await _read_json(request)
        command = parse_payload(ReminderCommand, payload or {"action": "reset"})
        if command.action != "reset":
            raise SpaCommandError("Reminder action must be reset")
        state = await _require_manager().reset_reminder(reminder_id)
    except Exception as error:
        return _map_error(error)
    return _result(f"{reminder_id} reset", state)


async def _all_off(_request: web.Request) -> web.Response:
    try:
        state = await _require_manager().all_off()
    except Exception as error:
        return _map_error(error)
    return _result("Pumps, blowers, and lights turned off", state)


async def _websocket(request: web.Request) -> web.WebSocketResponse:
    socket = web.WebSocketResponse()
    await socket.prepare(request)
    _clients.add(socket)
    try:
        await socket.send_json({"type": "state", "state": _require_manager().snapshot().model_dump(mode="json")})
        async for message in socket:
            if message.type != WSMsgType.TEXT:
                if message.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                    break
                continue
            try:
                payload = json.loads(message.data)
            except json.JSONDecodeError:
                await socket.send_json({"type": "error", "detail": "WebSocket messages must be JSON objects"})
                continue
            if not isinstance(payload, dict):
                await socket.send_json({"type": "error", "detail": "WebSocket messages must be JSON objects"})
                continue
            kind = payload.get("type")
            if kind == "ping":
                await socket.send_json({"type": "pong"})
            elif kind == "state":
                await socket.send_json(
                    {"type": "state", "state": _require_manager().snapshot().model_dump(mode="json")}
                )
            else:
                await socket.send_json({"type": "error", "detail": f"Unknown message type {kind}"})
    finally:
        _clients.discard(socket)
    return socket
