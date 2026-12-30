#!/usr/bin/env python3
"""Shared Feetech STS3215 / XR3230 helpers for course hardware checks.

Register addresses, protocol version, and 1 Mbps default match
``src/lerobot/motors/feetech/`` (protocol 0, model 777, ``scservo_sdk``).
"""

from __future__ import annotations

import contextlib
import sys
from collections.abc import Callable, Iterable, Sequence
from typing import Any

# Matches src/lerobot/motors/feetech/feetech.py and tables.py
DEFAULT_BAUDRATE = 1_000_000
DEFAULT_PROTOCOL_VERSION = 0
DEFAULT_SERVO_IDS = (1, 2, 3, 4, 5, 6)
STS3215_MODEL_NUMBER = 777

MODEL_NUMBER_ADDR = 3
MODEL_NUMBER_LEN = 2
TORQUE_ENABLE_ADDR = 40
TORQUE_ENABLE_LEN = 1
LOCK_ADDR = 55
LOCK_LEN = 1
PRESENT_POSITION_ADDR = 56
PRESENT_POSITION_LEN = 2
PRESENT_POSITION_SIGN_BIT = 15

TORQUE_DISABLED = 0
LOCK_DISABLED = 0

PREFERRED_PORT_TOKENS = (
    "usb",
    "acm",
    "ch340",
    "ch341",
    "wch",
    "cp210",
    "ftdi",
    "ttyusb",
    "ttyacm",
    "cu.usb",
    "cu.wchusb",
    "cu.usbserial",
    "cu.usbmodem",
)


class FeetechPortError(RuntimeError):
    """Raised when a serial port cannot be opened or configured."""


def decode_sign_magnitude(encoded_value: int, sign_bit_index: int) -> int:
    """Decode Feetech sign-magnitude values (same as lerobot.motors.encoding_utils)."""
    direction_bit = (encoded_value >> sign_bit_index) & 1
    magnitude_mask = (1 << sign_bit_index) - 1
    magnitude = encoded_value & magnitude_mask
    return -magnitude if direction_bit else magnitude


def baudrate_label(baudrate: int) -> str:
    if baudrate == 1_000_000:
        return "1Mbps"
    if baudrate % 1_000_000 == 0:
        return f"{baudrate // 1_000_000}Mbps"
    if baudrate % 1_000 == 0:
        return f"{baudrate // 1_000}kbps"
    return str(baudrate)


def parse_servo_ids(values: Sequence[str] | None, default: Sequence[int] = DEFAULT_SERVO_IDS) -> list[int]:
    """Parse IDs from CLI tokens such as ``1 2 3``, ``1-6``, or ``1,2,6``."""
    if not values:
        return list(default)

    ids: list[int] = []
    for raw in values:
        for token in str(raw).replace(" ", ",").split(","):
            token = token.strip()
            if not token:
                continue
            if "-" in token:
                start_s, end_s = token.split("-", 1)
                start, end = int(start_s), int(end_s)
                step = 1 if start <= end else -1
                ids.extend(range(start, end + step, step))
            else:
                ids.append(int(token))

    unique: list[int] = []
    seen: set[int] = set()
    for servo_id in ids:
        if servo_id not in seen:
            seen.add(servo_id)
            unique.append(servo_id)
    if not unique:
        raise ValueError("No servo IDs were provided.")
    return unique


def format_id_range(ids: Sequence[int]) -> str:
    if not ids:
        return ""
    if list(ids) == list(range(ids[0], ids[0] + len(ids))):
        return f"{ids[0]}-{ids[-1]}"
    return ",".join(str(servo_id) for servo_id in ids)


def import_scservo_sdk() -> Any:
    try:
        import scservo_sdk as scs
    except ImportError as exc:
        raise FeetechPortError(
            "Missing dependency 'feetech-servo-sdk' (import name: scservo_sdk). "
            'Install the course extras with: python -m pip install -e ".[feetech]"'
        ) from exc
    return scs


def patch_set_packet_timeout(port_handler: Any) -> None:
    """Apply the same PortHandler timeout patch used by FeetechMotorsBus."""

    def set_packet_timeout(packet_length: int) -> None:
        port_handler.packet_start_time = port_handler.getCurrentTime()
        port_handler.packet_timeout = (
            port_handler.tx_time_per_byte * packet_length + port_handler.tx_time_per_byte * 3.0 + 50
        )

    port_handler.setPacketTimeout = set_packet_timeout  # noqa: N802


class FeetechPort:
    """Minimal protocol-0 Feetech bus wrapper around ``scservo_sdk``."""

    def __init__(
        self,
        port: str,
        baudrate: int = DEFAULT_BAUDRATE,
        protocol_version: int = DEFAULT_PROTOCOL_VERSION,
        sdk: Any | None = None,
    ) -> None:
        self.port = port
        self.baudrate = baudrate
        self.protocol_version = protocol_version
        self._sdk = sdk
        self.port_handler: Any | None = None
        self.packet_handler: Any | None = None
        self._opened = False

    @property
    def is_open(self) -> bool:
        return self._opened

    def open(self) -> None:
        sdk = self._sdk if self._sdk is not None else import_scservo_sdk()
        self._sdk = sdk
        self.port_handler = sdk.PortHandler(self.port)
        patch_set_packet_timeout(self.port_handler)
        self.packet_handler = sdk.PacketHandler(self.protocol_version)

        try:
            opened = self.port_handler.openPort()
        except Exception as exc:
            self.close()
            raise FeetechPortError(_port_error_message(self.port, exc)) from exc

        if not opened:
            self.close()
            raise FeetechPortError(_port_error_message(self.port, "openPort() returned False"))

        try:
            if self.port_handler.getBaudRate() != self.baudrate and not self.port_handler.setBaudRate(
                self.baudrate
            ):
                raise FeetechPortError(
                    f"Failed to set baudrate {self.baudrate} on serial port '{self.port}'."
                )
        except FeetechPortError:
            self.close()
            raise
        except Exception as exc:
            self.close()
            raise FeetechPortError(_port_error_message(self.port, exc)) from exc

        self._opened = True

    def close(self) -> None:
        handler = self.port_handler
        self._opened = False
        if handler is None:
            return
        try:
            with contextlib.suppress(Exception):
                handler.closePort()
        finally:
            self.port_handler = None
            self.packet_handler = None

    def ping(self, servo_id: int) -> int | None:
        self._require_open()
        assert self.packet_handler is not None
        assert self.port_handler is not None
        assert self._sdk is not None
        model_number, comm, error = self.packet_handler.ping(self.port_handler, servo_id)
        if comm != self._sdk.COMM_SUCCESS or error:
            return None
        return int(model_number)

    def disable_torque(self, servo_id: int) -> bool:
        """Write Torque_Enable=0 and Lock=0 so the joint can be moved by hand."""
        torque_ok = self._write_u8(servo_id, TORQUE_ENABLE_ADDR, TORQUE_DISABLED)
        lock_ok = self._write_u8(servo_id, LOCK_ADDR, LOCK_DISABLED)
        return torque_ok and lock_ok

    def read_present_position(self, servo_id: int) -> int | None:
        raw = self._read_u16(servo_id, PRESENT_POSITION_ADDR)
        if raw is None:
            return None
        return decode_sign_magnitude(raw, PRESENT_POSITION_SIGN_BIT)

    def _write_u8(self, servo_id: int, address: int, value: int) -> bool:
        self._require_open()
        assert self.packet_handler is not None
        assert self.port_handler is not None
        assert self._sdk is not None
        comm, error = self.packet_handler.write1ByteTxRx(self.port_handler, servo_id, address, value)
        return comm == self._sdk.COMM_SUCCESS and not error

    def _read_u16(self, servo_id: int, address: int) -> int | None:
        self._require_open()
        assert self.packet_handler is not None
        assert self.port_handler is not None
        assert self._sdk is not None
        value, comm, error = self.packet_handler.read2ByteTxRx(self.port_handler, servo_id, address)
        if comm != self._sdk.COMM_SUCCESS or error:
            return None
        return int(value)

    def _require_open(self) -> None:
        if not self._opened or self.port_handler is None or self.packet_handler is None:
            raise FeetechPortError(f"Serial port '{self.port}' is not open.")

    def __enter__(self) -> FeetechPort:
        self.open()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


def _port_error_message(port: str, detail: Any) -> str:
    return (
        f"Failed to open serial port '{port}': {detail}. "
        "Check that the arm is plugged in, the port name is correct "
        "(Windows: COMx, Linux: /dev/ttyACM0 or /dev/ttyUSB0, macOS: /dev/cu.*), "
        "and that no other program is using the port."
    )


def list_serial_ports(list_ports_fn: Callable[[], Iterable[Any]] | None = None) -> list[Any]:
    if list_ports_fn is None:
        try:
            from serial.tools import list_ports
        except ImportError as exc:
            raise FeetechPortError(
                "Missing dependency 'pyserial'. Install the course extras with: "
                'python -m pip install -e ".[feetech,hardware]"'
            ) from exc
        list_ports_fn = list_ports.comports
    return list(list_ports_fn())


def _port_blob(port_info: Any) -> str:
    parts = [
        str(getattr(port_info, "device", "") or ""),
        str(getattr(port_info, "name", "") or ""),
        str(getattr(port_info, "description", "") or ""),
        str(getattr(port_info, "hwid", "") or ""),
        str(getattr(port_info, "manufacturer", "") or ""),
        str(getattr(port_info, "product", "") or ""),
    ]
    return " ".join(parts).lower()


def is_preferred_serial_port(port_info: Any) -> bool:
    device = str(getattr(port_info, "device", port_info) or "")
    blob = _port_blob(port_info) if not isinstance(port_info, str) else device.lower()
    if device.startswith(("/dev/ttyACM", "/dev/ttyUSB", "/dev/ttyCH")):
        return True
    if device.startswith("/dev/cu.") and any(token in blob for token in ("usb", "wch", "serial")):
        return True
    if device.upper().startswith("COM"):
        return any(token in blob for token in PREFERRED_PORT_TOKENS)
    return any(token in blob for token in PREFERRED_PORT_TOKENS)


def candidate_serial_ports(
    requested: Sequence[str] | None = None,
    list_ports_fn: Callable[[], Iterable[Any]] | None = None,
) -> list[str]:
    """Return user-specified ports, or auto-discovered USB-serial candidates."""
    if requested:
        return list(requested)

    ports = list_serial_ports(list_ports_fn)
    preferred: list[str] = []
    others: list[str] = []
    seen: set[str] = set()
    for info in ports:
        device = str(getattr(info, "device", info))
        if not device or device in seen:
            continue
        seen.add(device)
        if is_preferred_serial_port(info):
            preferred.append(device)
        elif device.upper().startswith("COM") or device.startswith("/dev/"):
            others.append(device)
    return preferred or others


def enable_windows_ansi() -> None:
    if sys.platform != "win32":
        return
    with contextlib.suppress(Exception):
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
