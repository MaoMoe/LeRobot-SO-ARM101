#!/usr/bin/env python3
"""Ping SO-ARM101 Feetech servos and print model / position.

The course notes that this script releases servo torque (Torque_Enable = 0)
so the arm can be moved by hand after the scan.

Usage:
    python scripts/ping_servos.py COM5
    python scripts/ping_servos.py /dev/ttyACM0
    python scripts/ping_servos.py /dev/ttyUSB0 --baudrate 1000000 --ids 1 2 3 4 5 6
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from feetech_hw import (  # noqa: E402
    DEFAULT_BAUDRATE,
    DEFAULT_SERVO_IDS,
    FeetechPort,
    FeetechPortError,
    baudrate_label,
    format_id_range,
    parse_servo_ids,
)

PortFactory = Callable[..., FeetechPort]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Scan Feetech STS3215 / XR3230 servos on a serial port and release torque."
    )
    parser.add_argument(
        "port",
        help="Serial port, e.g. COM5, /dev/ttyACM0, /dev/ttyUSB0, /dev/cu.usbmodem*",
    )
    parser.add_argument(
        "--baudrate",
        type=int,
        default=DEFAULT_BAUDRATE,
        help="Bus baudrate (default: 1000000).",
    )
    parser.add_argument(
        "--ids",
        nargs="+",
        default=None,
        help="Servo IDs to scan (default: 1-6). Accepts '1 2 3', '1-6', or '1,2,3'.",
    )
    return parser


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.servo_ids = parse_servo_ids(args.ids)
    except ValueError as exc:
        parser.error(str(exc))
    if args.baudrate <= 0:
        parser.error("--baudrate must be a positive integer")
    return args


def scan_servos(bus: FeetechPort, servo_ids: Sequence[int]) -> tuple[list[int], list[int], list[str]]:
    """Ping each ID, disable torque, and collect printable status lines."""
    found: list[int] = []
    missing: list[int] = []
    lines: list[str] = []

    for servo_id in servo_ids:
        model = bus.ping(servo_id)
        if model is None:
            missing.append(servo_id)
            lines.append(f"  ID {servo_id}: no response")
            continue

        bus.disable_torque(servo_id)
        position = bus.read_present_position(servo_id)
        found.append(servo_id)
        if position is None:
            lines.append(f"  ID {servo_id}: model={model} present_pos=?")
        else:
            lines.append(f"  ID {servo_id}: model={model} present_pos={position}")

    return found, missing, lines


def run_ping(
    port: str,
    baudrate: int = DEFAULT_BAUDRATE,
    servo_ids: Sequence[int] = DEFAULT_SERVO_IDS,
    port_factory: PortFactory = FeetechPort,
    stdout: Any = None,
) -> int:
    out = stdout if stdout is not None else sys.stdout
    bus = port_factory(port, baudrate=baudrate)
    try:
        try:
            bus.open()
        except FeetechPortError as exc:
            print(str(exc), file=out)
            return 2
        except Exception as exc:
            print(
                f"Failed to open serial port '{port}': {exc}. "
                "Check the port name and that the arm is connected.",
                file=out,
            )
            return 2

        print(
            f"[{port}] opened @{baudrate_label(baudrate)}, scanning servo IDs {format_id_range(servo_ids)} ...",
            file=out,
        )
        found, missing, lines = scan_servos(bus, servo_ids)
        for line in lines:
            print(line, file=out)

        expected = len(servo_ids)
        print(f"[{port}] => {len(found)}/{expected} servos found: {found}", file=out)
        if missing:
            print(f"[{port}] missing IDs: {missing}", file=out)
            return 1
        return 0
    finally:
        bus.close()


def main(argv: Sequence[str] | None = None, port_factory: PortFactory = FeetechPort) -> int:
    args = parse_args(argv)
    return run_ping(
        port=args.port,
        baudrate=args.baudrate,
        servo_ids=args.servo_ids,
        port_factory=port_factory,
    )


if __name__ == "__main__":
    raise SystemExit(main())
