import fcntl
import glob
import os
import re
from pathlib import Path
from typing import Any


IOC_WRITE = 1
IOC_READ = 2
HID_IOC_TYPE = ord("H")


def _hid_ioctl(direction: int, number: int, size: int) -> int:
    return direction << 30 | (size & 0x3FFF) << 16 | HID_IOC_TYPE << 8 | number


def descriptor_matches_lamparray(descriptor: bytes) -> bool:
    return descriptor.startswith((b"\x06\x59\xff\x09\x01", b"\x06\x59\x00\x09\x01"))


def parse_uevent(value: str) -> dict[str, str]:
    properties: dict[str, str] = {}
    for line in value.splitlines():
        key, separator, item = line.partition("=")
        if separator:
            properties[key] = item
    return properties


def endpoint_from_sysfs(hidraw_path: str) -> dict[str, Any] | None:
    sys_path = Path(hidraw_path)
    device_path = (sys_path / "device").resolve()
    try:
        properties = parse_uevent((device_path / "uevent").read_text(encoding="utf-8"))
        descriptor = (device_path / "report_descriptor").read_bytes()
    except (OSError, UnicodeError):
        return None

    hid_id = re.search(
        r"v([0-9A-Fa-f]{8})p([0-9A-Fa-f]{8})",
        properties.get("MODALIAS", ""),
    )
    if hid_id is None:
        return None

    vendor_id = int(hid_id.group(1), 16)
    product_id = int(hid_id.group(2), 16)
    if (vendor_id, product_id) != (0x0B05, 0x1B4C):
        return None
    if not descriptor_matches_lamparray(descriptor):
        return None
    if not re.search(r":\d+\.0/", f"{device_path}/"):
        return None

    usage_page = int.from_bytes(descriptor[1:3], byteorder="little")
    return {
        "path": f"/dev/{sys_path.name}".encode(),
        "vendor_id": vendor_id,
        "product_id": product_id,
        "interface_number": 0,
        "usage_page": usage_page,
        "usage": 1,
    }


class Device:
    def __init__(self, path: bytes | str):
        self.path = path
        try:
            self.fd = os.open(path, os.O_RDWR)
        except OSError as error:
            raise PermissionError(
                "The LampArray hidraw endpoint cannot be opened with the current "
                "user's permissions."
            ) from error

    def get_feature_report(self, report_id: int, size: int) -> bytes:
        if not 1 <= report_id <= 255 or size < 1:
            raise ValueError("A valid report ID and positive size are required.")
        report = bytearray(size)
        report[0] = report_id
        request = _hid_ioctl(IOC_READ | IOC_WRITE, 0x07, size)
        try:
            fcntl.ioctl(self.fd, request, report, True)
        except OSError as error:
            raise RuntimeError(f"Unable to read HID feature report: {error}") from error
        return bytes(report)

    def send_feature_report(self, report: bytes) -> int:
        data = bytearray(report)
        request = _hid_ioctl(IOC_READ | IOC_WRITE, 0x06, len(data))
        try:
            fcntl.ioctl(self.fd, request, data, True)
        except OSError as error:
            raise RuntimeError(f"Unable to send HID feature report: {error}") from error
        return len(data)

    def close(self) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1


def enumerate(vendor_id: int, product_id: int) -> list[dict[str, Any]]:
    if (vendor_id, product_id) != (0x0B05, 0x1B4C):
        return []

    devices: list[dict[str, Any]] = []
    for path in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        endpoint = endpoint_from_sysfs(path)
        if endpoint is not None:
            devices.append(endpoint)
    return devices
