#!/usr/bin/env python3
"""Watch SO-ARM101 servo positions so a moved leader arm can be matched to a port.

When no ports are given, USB-serial adapters are auto-discovered and probed for
Feetech IDs 1-6 at 1 Mbps. Detected servos have torque released so the arm can
be moved by hand.

Usage:
    python scripts/watch_arms.py
    python scripts/watch_arms.py COM5 COM6
    python scripts/watch_arms.py --ports COM5 COM6 --interval 0.2
"""

from __future__ import annotations

import argparse
import contextlib
import sys
import time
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
    candidate_serial_ports,
    enable_windows_ansi,
)

PortFactory = Callable[..., FeetechPort]
DEFAULT_INTERVAL_S = 0.2
DEFAULT_MOTION_THRESHOLD = 20

HIGHLIGHT_ON = "\033[7m"
HIGHLIGHT_OFF = "\033[0m"
CLEAR_SCREEN = "\033[H\033[J"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Watch live Feetech servo positions and highlight the arm that is moving."
    )
    parser.add_argument(
        "positional_ports",
        nargs="*",
        help="Optional serial ports, e.g. COM5 COM6 or /dev/ttyACM0 /dev/ttyACM1.",
    )
    parser.add_argument(
        "--ports",
        nargs="+",
        default=None,
        help="Serial ports to watch. Overrides positional ports when provided.",
    )
    parser.add_argument(
        "--baudrate",
        type=int,
        default=DEFAULT_BAUDRATE,
        help="Bus baudrate (default: 1000000).",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_INTERVAL_S,
        help="Polling interval in seconds (default: 0.2).",
    )
    parser.add_argument(
        "--threshold",
        type=int,
        default=DEFAULT_MOTION_THRESHOLD,
        help="Present_Position delta treated as noticeable movement (default: 20).",
    )
    return parser


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.baudrate <= 0:
        parser.error("--baudrate must be a positive integer")
    if args.interval <= 0:
        parser.error("--interval must be positive")
    if args.threshold < 0:
        parser.error("--threshold must be >= 0")
    args.requested_ports = list(args.ports) if args.ports else list(args.positional_ports)
    return args


def probe_port(
    port: str,
    baudrate: int,
    servo_ids: Sequence[int] = DEFAULT_SERVO_IDS,
    port_factory: PortFactory = FeetechPort,
) -> tuple[FeetechPort, list[int]] | None:
    """Open *port* and return it when at least one expected servo responds."""
    bus = port_factory(port, baudrate=baudrate)
    try:
        bus.open()
    except Exception:
        bus.close()
        return None

    found: list[int] = []
    try:
        for servo_id in servo_ids:
            if bus.ping(servo_id) is not None:
                bus.disable_torque(servo_id)
                found.append(servo_id)
    except Exception:
        bus.close()
        return None

    if not found:
        bus.close()
        return None
    return bus, found


def discover_arm_ports(
    requested_ports: Sequence[str] | None,
    baudrate: int,
    servo_ids: Sequence[int] = DEFAULT_SERVO_IDS,
    port_factory: PortFactory = FeetechPort,
    list_ports_fn: Callable[[], Sequence[Any]] | None = None,
) -> list[tuple[FeetechPort, list[int]]]:
    candidates = candidate_serial_ports(requested_ports, list_ports_fn=list_ports_fn)
    detected: list[tuple[FeetechPort, list[int]]] = []
    for port in candidates:
        probed = probe_port(port, baudrate, servo_ids=servo_ids, port_factory=port_factory)
        if probed is not None:
            detected.append(probed)
    return detected


def read_positions(bus: FeetechPort, servo_ids: Sequence[int]) -> dict[int, int | None]:
    return {servo_id: bus.read_present_position(servo_id) for servo_id in servo_ids}


def position_delta(baseline: dict[int, int | None], current: dict[int, int | None]) -> int:
    deltas: list[int] = []
    for servo_id, start in baseline.items():
        now = current.get(servo_id)
        if start is None or now is None:
            continue
        deltas.append(abs(now - start))
    return max(deltas) if deltas else 0


def moving_ports(
    baselines: dict[str, dict[int, int | None]],
    currents: dict[str, dict[int, int | None]],
    threshold: int = DEFAULT_MOTION_THRESHOLD,
) -> list[str]:
    scored = []
    for port, baseline in baselines.items():
        delta = position_delta(baseline, currents.get(port, {}))
        if delta >= threshold:
            scored.append((delta, port))
    scored.sort(reverse=True)
    return [port for _, port in scored]


def format_positions(servo_ids: Sequence[int], positions: dict[int, int | None]) -> str:
    cells = []
    for servo_id in servo_ids:
        value = positions.get(servo_id)
        cells.append("----" if value is None else f"{value:4d}")
    return " ".join(cells)


def format_watch_frame(
    snapshots: Sequence[tuple[str, Sequence[int], dict[int, int | None], int]],
    moving: Sequence[str],
    use_color: bool = False,
) -> str:
    lines = [
        "Watching arm ports. Move the leader arm by hand to see which port changes. Ctrl+C to stop.",
        "",
    ]
    moving_set = set(moving)
    strongest = moving[0] if moving else None
    for port, servo_ids, positions, delta in snapshots:
        marker = ""
        if port in moving_set:
            marker = "  << MOVING" if port == strongest else "  << moved"
        line = (
            f"{port:16s} IDs {list(servo_ids)}  pos: {format_positions(servo_ids, positions)}"
            f"  delta={delta}{marker}"
        )
        if use_color and port in moving_set:
            line = f"{HIGHLIGHT_ON}{line}{HIGHLIGHT_OFF}"
        lines.append(line)
    if strongest:
        lines.extend(["", f"Most movement: {strongest}"])
    else:
        lines.extend(["", "Most movement: (none yet)"])
    return "\n".join(lines)


def close_buses(buses: Sequence[FeetechPort]) -> None:
    for bus in buses:
        with contextlib.suppress(Exception):
            bus.close()


def run_watch(
    requested_ports: Sequence[str] | None = None,
    baudrate: int = DEFAULT_BAUDRATE,
    interval: float = DEFAULT_INTERVAL_S,
    threshold: int = DEFAULT_MOTION_THRESHOLD,
    servo_ids: Sequence[int] = DEFAULT_SERVO_IDS,
    port_factory: PortFactory = FeetechPort,
    list_ports_fn: Callable[[], Sequence[Any]] | None = None,
    stdout: Any = None,
    sleeper: Callable[[float], None] = time.sleep,
    max_iterations: int | None = None,
) -> int:
    out = stdout if stdout is not None else sys.stdout
    enable_windows_ansi()

    try:
        candidates = candidate_serial_ports(requested_ports, list_ports_fn=list_ports_fn)
    except FeetechPortError as exc:
        print(str(exc), file=out)
        return 2

    if not candidates:
        print(
            "No candidate serial ports found. Plug in the arm USB adapters or pass ports explicitly, "
            "e.g. python scripts/watch_arms.py COM5 COM6",
            file=out,
        )
        return 1

    print(f"Probing {len(candidates)} port(s) at {baudrate} baud: {', '.join(candidates)}", file=out)
    detected = discover_arm_ports(
        candidates,
        baudrate=baudrate,
        servo_ids=servo_ids,
        port_factory=port_factory,
        list_ports_fn=list_ports_fn,
    )
    buses = [bus for bus, _ in detected]
    if not detected:
        print(
            "No Feetech servos responded on the candidate ports. "
            "Check power, USB cables, and that ping_servos.py can see IDs 1-6.",
            file=out,
        )
        close_buses(buses)
        return 1

    print(
        "Torque disabled on detected servos. Move an arm by hand to identify its port.",
        file=out,
    )

    baselines: dict[str, dict[int, int | None]] = {}
    id_map: dict[str, list[int]] = {}
    bus_map: dict[str, FeetechPort] = {}
    for bus, found_ids in detected:
        bus_map[bus.port] = bus
        id_map[bus.port] = found_ids
        baselines[bus.port] = read_positions(bus, found_ids)

    use_color = bool(getattr(out, "isatty", lambda: False)())
    iteration = 0
    try:
        while True:
            currents: dict[str, dict[int, int | None]] = {}
            snapshots: list[tuple[str, Sequence[int], dict[int, int | None], int]] = []
            for port, bus in bus_map.items():
                current = read_positions(bus, id_map[port])
                currents[port] = current
                delta = position_delta(baselines[port], current)
                snapshots.append((port, id_map[port], current, delta))

            moving = moving_ports(baselines, currents, threshold=threshold)
            frame = format_watch_frame(snapshots, moving, use_color=use_color)
            if use_color:
                print(CLEAR_SCREEN + frame, file=out, flush=True)
            else:
                print(frame, file=out, flush=True)
                print("", file=out, flush=True)

            iteration += 1
            if max_iterations is not None and iteration >= max_iterations:
                return 0
            sleeper(interval)
    except KeyboardInterrupt:
        print("\nStopped watching arms.", file=out)
        return 0
    finally:
        close_buses(buses)


def main(
    argv: Sequence[str] | None = None,
    port_factory: PortFactory = FeetechPort,
    list_ports_fn: Callable[[], Sequence[Any]] | None = None,
    max_iterations: int | None = None,
) -> int:
    args = parse_args(argv)
    requested = args.requested_ports or None
    return run_watch(
        requested_ports=requested,
        baudrate=args.baudrate,
        interval=args.interval,
        threshold=args.threshold,
        port_factory=port_factory,
        list_ports_fn=list_ports_fn,
        max_iterations=max_iterations,
    )


if __name__ == "__main__":
    raise SystemExit(main())
