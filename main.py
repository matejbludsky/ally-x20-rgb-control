import asyncio
import colorsys
import json
import math
import os
import tempfile
import time
from pathlib import Path
from typing import Any

try:
    import decky_plugin
except ImportError:
    decky_plugin = None

try:
    import hid
except ImportError:
    try:
        import hidraw_backend as hid
    except ImportError:
        hid = None


VENDOR_ID = 0x0B05
PRODUCT_ID = 0x1B4C
LAMP_ARRAY_INTERFACE = 0
LAMP_ARRAY_USAGE_PAGES = (0xFF59, 0x59)
LAMP_ARRAY_USAGE = 1
ZONE_NAMES = (
    "Left bottom",
    "Left top",
    "Right top",
    "Right bottom",
)
ZONE_INDICES_BY_COUNT = {
    4: (
        (0,),
        (1,),
        (2,),
        (3,),
    ),
    8: (
        (0, 3),
        (1, 2),
        (5, 6),
        (4, 7),
    ),
}
DEFAULT_SETTINGS = {
    "mode": "solid",
    "brightness": 100,
    "speed": 50,
    "color": "#FF00FF",
}
EFFECT_MODES = ("off", "solid", "pulse", "rainbow", "flash", "circle")
EFFECT_FRAME_RATE = 60
EFFECT_ALIASES = {
    "breathing": "pulse",
    "wave": "circle",
    "color_cycle": "rainbow",
}


class DeviceNotFoundError(RuntimeError):
    pass


class UnsupportedLampCountError(RuntimeError):
    pass


class InvalidColorError(ValueError):
    pass


def log_error(message: str) -> None:
    if decky_plugin is not None:
        decky_plugin.logger.error(message)


def normalize_hex_color(value: Any) -> str:
    if not isinstance(value, str):
        raise InvalidColorError("Colors must be strings in #RRGGBB format.")

    color = value.strip().upper()
    if len(color) != 7 or color[0] != "#":
        raise InvalidColorError(f"Invalid color {value!r}; expected #RRGGBB.")
    try:
        int(color[1:], 16)
    except ValueError as error:
        raise InvalidColorError(
            f"Invalid color {value!r}; expected #RRGGBB."
        ) from error
    return color


def normalize_settings(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("Settings must be an object.")

    legacy_zones = value.get("zones")
    legacy_color = (
        legacy_zones[0]
        if isinstance(legacy_zones, list) and legacy_zones
        else DEFAULT_SETTINGS["color"]
    )
    color = normalize_hex_color(value.get("color", legacy_color))

    mode = value.get("mode", DEFAULT_SETTINGS["mode"])
    if (
        value.get("enabled") is False
        and "color" not in value
        and legacy_zones is not None
    ):
        mode = "off"
    mode = EFFECT_ALIASES.get(mode, mode)
    if mode not in EFFECT_MODES:
        raise ValueError(
            f"Unsupported mode {mode!r}; expected one of {', '.join(EFFECT_MODES)}."
        )

    brightness = value.get("brightness", DEFAULT_SETTINGS["brightness"])
    if not isinstance(brightness, int) or isinstance(brightness, bool):
        raise ValueError("brightness must be an integer from 0 to 100.")
    if not 0 <= brightness <= 100:
        raise ValueError("brightness must be an integer from 0 to 100.")

    speed = value.get("speed", DEFAULT_SETTINGS["speed"])
    if not isinstance(speed, int) or isinstance(speed, bool):
        raise ValueError("speed must be an integer from 0 to 100.")
    if not 0 <= speed <= 100:
        raise ValueError("speed must be an integer from 0 to 100.")

    return {
        "enabled": mode != "off" and brightness > 0,
        "mode": mode,
        "brightness": brightness,
        "speed": speed,
        "color": color,
        "zones": [color] * len(ZONE_NAMES),
    }


def endpoint_matches(device_info: dict[str, Any]) -> bool:
    return (
        device_info.get("vendor_id") == VENDOR_ID
        and device_info.get("product_id") == PRODUCT_ID
        and device_info.get("interface_number") == LAMP_ARRAY_INTERFACE
        and device_info.get("usage_page") in LAMP_ARRAY_USAGE_PAGES
        and device_info.get("usage") == LAMP_ARRAY_USAGE
    )


def discover_endpoint(hid_module: Any = None) -> dict[str, Any]:
    hid_api = hid_module or hid
    if hid_api is None:
        raise RuntimeError("The Python hid module is unavailable.")

    try:
        devices = hid_api.enumerate(VENDOR_ID, PRODUCT_ID)
    except Exception as error:
        raise RuntimeError(f"Unable to enumerate HID devices: {error}") from error

    endpoints = [device for device in devices if endpoint_matches(device)]
    if not endpoints:
        raise DeviceNotFoundError(
            "ASUS LampArray endpoint 0B05:1B4C interface 0 was not found."
        )
    return endpoints[0]


def open_endpoint(endpoint: dict[str, Any], hid_module: Any = None) -> Any:
    hid_api = hid_module or hid
    if hid_api is None:
        raise RuntimeError("The Python hid module is unavailable.")

    path = endpoint.get("path")
    if path is None:
        raise RuntimeError("The discovered LampArray endpoint has no HID path.")

    try:
        device_type = getattr(hid_api, "Device", None)
        if device_type is not None:
            return device_type(path=path)

        device = hid_api.device()
        device.open_path(path)
        return device
    except Exception as error:
        raise RuntimeError(
            "The LampArray endpoint was found but cannot be opened. "
            "Check your user's hidraw ACL/permissions. If needed, use the "
            "optional udev rule described in the README; do not run Decky as root."
        ) from error


def read_lamp_count(device: Any) -> int:
    try:
        attributes = bytes(device.get_feature_report(0x01, 25))
    except Exception as error:
        raise RuntimeError(f"Unable to read the LampArray LampCount: {error}") from error

    if len(attributes) < 3:
        raise RuntimeError("LampArray attributes response is too short.")

    lamp_bytes = attributes[1:3] if attributes[0] == 0x01 else attributes[:2]
    lamp_count = int.from_bytes(lamp_bytes, byteorder="little")
    if lamp_count not in ZONE_INDICES_BY_COUNT:
        raise UnsupportedLampCountError(
            f"Unsupported LampCount {lamp_count}; expected 4 or 8 lamps."
        )
    return lamp_count


def colors_for_lamps(lamp_count: int, zone_colors: list[str]) -> list[str]:
    if lamp_count not in ZONE_INDICES_BY_COUNT:
        raise UnsupportedLampCountError(
            f"Unsupported LampCount {lamp_count}; expected 4 or 8 lamps."
        )
    if len(zone_colors) != len(ZONE_NAMES):
        raise ValueError("Exactly four zone colors are required.")

    normalized = [normalize_hex_color(color) for color in zone_colors]
    lamp_colors = ["#000000"] * lamp_count
    for zone_index, lamp_indices in enumerate(ZONE_INDICES_BY_COUNT[lamp_count]):
        for lamp_index in lamp_indices:
            lamp_colors[lamp_index] = normalized[zone_index]
    return lamp_colors


def build_update_report(lamp_count: int, zone_colors: list[str]) -> bytes:
    lamp_colors = colors_for_lamps(lamp_count, zone_colors)
    report = bytearray((0x04, lamp_count, 0x01))
    for lamp_id in range(lamp_count):
        report.extend(lamp_id.to_bytes(2, byteorder="little"))
    for color in lamp_colors:
        report.extend(
            (
                int(color[1:3], 16),
                int(color[3:5], 16),
                int(color[5:7], 16),
                0xFF,
            )
        )
    return bytes(report)


def _rgb_to_hex(red: int, green: int, blue: int) -> str:
    return f"#{red:02X}{green:02X}{blue:02X}"


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    normalized = normalize_hex_color(color)
    return (
        int(normalized[1:3], 16),
        int(normalized[3:5], 16),
        int(normalized[5:7], 16),
    )


def _scale_color(color: str, factor: float) -> str:
    red, green, blue = _hex_to_rgb(color)
    amount = max(0.0, min(1.0, factor))
    return _rgb_to_hex(
        round(red * amount),
        round(green * amount),
        round(blue * amount),
    )


def effect_cycle_seconds(mode: str, speed: int = 50) -> float:
    slow, fast = {
        "pulse": (8.0, 1.2),
        "rainbow": (30.0, 4.0),
        "flash": (4.0, 0.8),
        "circle": (12.0, 1.8),
    }.get(mode, (1.0, 1.0))
    amount = max(0.0, min(1.0, speed / 100.0))
    return slow + (fast - slow) * amount


def colors_for_effect(settings: Any, elapsed: float = 0.0) -> list[str]:
    normalized = normalize_settings(settings)
    if normalized["mode"] == "off" or normalized["brightness"] == 0:
        return ["#000000"] * len(ZONE_NAMES)

    brightness = normalized["brightness"] / 100.0
    mode = normalized["mode"]
    phase = (elapsed / effect_cycle_seconds(mode, normalized["speed"])) % 1.0
    color = normalized["color"]

    if mode == "solid":
        return [_scale_color(color, brightness)] * len(ZONE_NAMES)

    if mode == "pulse":
        pulse = 0.08 + 0.92 * (
            (1 - math.cos(phase * 2 * math.pi)) / 2
        )
        return [_scale_color(color, brightness * pulse)] * len(ZONE_NAMES)

    if mode == "rainbow":
        colors = []
        for index in range(len(ZONE_NAMES)):
            offset = index / len(ZONE_NAMES)
            red, green, blue = colorsys.hsv_to_rgb(
                (phase + offset) % 1.0, 1.0, brightness
            )
            colors.append(
                _rgb_to_hex(
                    round(red * 255),
                    round(green * 255),
                    round(blue * 255),
                )
            )
        return colors

    if mode == "flash":
        factor = brightness * (
            0.05 + 0.95 * ((1 - math.cos(phase * 2 * math.pi)) / 2)
        )
        return [_scale_color(color, factor)] * len(ZONE_NAMES)

    position = phase * len(ZONE_NAMES)
    colors = []
    for index in range(len(ZONE_NAMES)):
        distance = abs(index - position)
        distance = min(distance, len(ZONE_NAMES) - distance)
        wave = 0.5 + 0.5 * math.cos(
            distance * 2 * math.pi / len(ZONE_NAMES)
        )
        colors.append(
            _scale_color(color, brightness * (0.08 + 0.92 * wave * wave))
        )
    return colors


def close_device(device: Any) -> None:
    close = getattr(device, "close", None)
    if close is not None:
        close()


def open_lamparray_session(
    hid_module: Any = None,
) -> tuple[Any, int, dict[str, Any]]:
    endpoint = discover_endpoint(hid_module)
    device = open_endpoint(endpoint, hid_module)
    try:
        lamp_count = read_lamp_count(device)
        claim_result = device.send_feature_report(bytes((0x06, 0x00)))
        if claim_result is not None and claim_result < 2:
            raise RuntimeError("The LampArray control-claim report was rejected.")
        return device, lamp_count, endpoint
    except Exception:
        close_device(device)
        raise


def write_colors_to_session(
    device: Any,
    lamp_count: int,
    zone_colors: list[str],
    enabled: bool = True,
) -> dict[str, Any]:
    colors = [normalize_hex_color(color) for color in zone_colors]
    effective_colors = colors if enabled else ["#000000"] * len(ZONE_NAMES)
    report = build_update_report(lamp_count, effective_colors)
    try:
        update_result = device.send_feature_report(report)
    except Exception as error:
        raise RuntimeError(f"Unable to update the LampArray endpoint: {error}") from error
    if update_result is not None and update_result < len(report):
        raise RuntimeError("The LampArray color update report was rejected.")
    return {
        "lamp_count": lamp_count,
        "endpoint": "0B05:1B4C interface 0",
        "enabled": enabled,
    }


def apply_colors(
    zone_colors: list[str], enabled: bool = True, hid_module: Any = None
) -> dict[str, Any]:
    device, lamp_count, _endpoint = open_lamparray_session(hid_module)
    try:
        return write_colors_to_session(device, lamp_count, zone_colors, enabled)
    finally:
        close_device(device)


class SettingsStore:
    def __init__(self, directory: Path):
        self.directory = directory
        self.path = directory / "settings.json"

    def load(self) -> dict[str, Any]:
        try:
            with self.path.open("r", encoding="utf-8") as stream:
                return normalize_settings(json.load(stream))
        except FileNotFoundError:
            return normalize_settings(DEFAULT_SETTINGS)
        except (OSError, json.JSONDecodeError, ValueError) as error:
            log_error(f"Unable to load Ally X20 RGB Control settings: {error}")
            return normalize_settings(DEFAULT_SETTINGS)

    def save(self, value: dict[str, Any]) -> None:
        settings = normalize_settings(value)
        self.directory.mkdir(parents=True, exist_ok=True)
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.directory,
                prefix=".settings-",
                suffix=".json",
                delete=False,
            ) as stream:
                json.dump(settings, stream, separators=(",", ":"))
                temporary_path = Path(stream.name)
            os.replace(temporary_path, self.path)
        except OSError as error:
            try:
                temporary_path.unlink(missing_ok=True)
            except UnboundLocalError:
                pass
            raise RuntimeError(f"Unable to save plugin settings: {error}") from error


def settings_directory() -> Path:
    if decky_plugin is not None:
        configured = getattr(decky_plugin, "DECKY_PLUGIN_SETTINGS_DIR", None)
        if configured:
            return Path(configured)
    return Path(__file__).resolve().parent / ".settings"


async def restore_plugin_settings(plugin_state: Any) -> dict[str, Any]:
    settings = plugin_state.store.load()
    try:
        return await apply_plugin_settings(plugin_state, settings)
    except Exception as error:
        log_error(f"Unable to restore Ally X20 RGB Control settings: {error}")
        return {
            **settings,
            "status": "Restore failed",
            "error": str(error),
        }


async def apply_plugin_settings(
    plugin_state: Any, settings: Any
) -> dict[str, Any]:
    normalized = normalize_settings(settings)
    await stop_effect_loop(plugin_state)
    async with plugin_state.lock:
        try:
            rendered_colors = colors_for_effect(normalized)
            result = await asyncio.to_thread(
                apply_colors, rendered_colors, normalized["enabled"]
            )
            plugin_state.store.save(normalized)
            plugin_state.active_settings = normalized
            plugin_state.last_error = ""
            plugin_state.last_status = (
                f"{normalized['mode'].replace('_', ' ').title()} active"
                if normalized["enabled"]
                else "Lighting off"
            )
            if normalized["enabled"] and normalized["mode"] != "solid":
                plugin_state.effect_task = asyncio.create_task(
                    run_effect_loop(plugin_state),
                    name="ally-x20-rgb-effect",
                )
            return {
                **normalized,
                **result,
                "status": plugin_state.last_status,
            }
        except Exception as error:
            plugin_state.last_error = str(error)
            plugin_state.last_status = "Update failed"
            log_error(plugin_state.last_error)
            raise


async def stop_effect_loop(plugin_state: Any) -> None:
    task = getattr(plugin_state, "effect_task", None)
    if task is not None and task is not asyncio.current_task():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    plugin_state.effect_task = None


async def run_effect_loop(plugin_state: Any) -> None:
    device: Any = None
    try:
        device, lamp_count, _endpoint = await asyncio.to_thread(
            open_lamparray_session
        )
        started_at = time.monotonic()
        next_frame_at = started_at
        frame_interval = 1 / EFFECT_FRAME_RATE
        while True:
            settings = normalize_settings(plugin_state.active_settings)
            now = time.monotonic()
            rendered = colors_for_effect(settings, now - started_at)
            async with plugin_state.lock:
                result = write_colors_to_session(
                    device, lamp_count, rendered, settings["enabled"]
                )
                plugin_state.last_status = (
                    f"{settings['mode'].replace('_', ' ').title()} active"
                    f" · {result['lamp_count']} lamps"
                )
            next_frame_at += frame_interval
            remaining = next_frame_at - time.monotonic()
            if remaining <= 0:
                next_frame_at = time.monotonic()
                await asyncio.sleep(0)
            else:
                await asyncio.sleep(remaining)
    except asyncio.CancelledError:
        raise
    except Exception as error:
        plugin_state.last_error = str(error)
        plugin_state.last_status = "Effect stopped"
        log_error(f"Ally X20 effect loop stopped: {error}")
    finally:
        if device is not None:
            close_device(device)


class Plugin:
    store = SettingsStore(settings_directory())
    lock = asyncio.Lock()
    last_error = ""
    last_status = "Not applied yet"
    active_settings = normalize_settings(DEFAULT_SETTINGS)
    effect_task: asyncio.Task[Any] | None = None

    async def get_settings(self) -> dict[str, Any]:
        return self.store.load()

    async def save_settings(self, settings: Any) -> dict[str, Any]:
        normalized = normalize_settings(settings)
        self.store.save(normalized)
        return normalized

    async def apply_settings(self, settings: Any) -> dict[str, Any]:
        return await apply_plugin_settings(self, settings)

    async def get_status(self) -> dict[str, Any]:
        endpoint = ""
        lamp_count = None
        error = self.last_error
        try:
            discovered = discover_endpoint()
            endpoint = str(discovered.get("path", ""))
            device = open_endpoint(discovered)
            try:
                lamp_count = read_lamp_count(device)
            finally:
                close_device(device)
        except Exception as current_error:
            error = str(current_error)

        return {
            "available": lamp_count is not None,
            "lamp_count": lamp_count,
            "endpoint": endpoint,
            "status": self.last_status,
            "error": error,
            "mode": self.active_settings["mode"],
        }

    async def restore_settings(self) -> dict[str, Any]:
        return await restore_plugin_settings(self)

    async def _main(self) -> None:
        await restore_plugin_settings(self)

    async def _resume(self) -> None:
        await restore_plugin_settings(self)

    async def _unload(self) -> None:
        await stop_effect_loop(self)
