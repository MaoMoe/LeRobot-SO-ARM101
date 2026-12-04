#!/usr/bin/env python3
"""
Read-only helper to probe SO101 serial ports and infer which arm was moved.

Usage examples:

  python xr-workflow/scripts/detect_so101_roles.py
  python xr-workflow/scripts/detect_so101_roles.py --ports /dev/ttyUSB0 /dev/ttyUSB1
  python xr-workflow/scripts/detect_so101_roles.py --duration 1.5
  python xr-workflow/scripts/detect_so101_roles.py --baudrate 1000000
"""

from __future__ import annotations

import argparse
import glob
import math
import time
from dataclasses import dataclass

from lerobot.motors import Motor, MotorNormMode
from lerobot.motors.feetech import FeetechMotorsBus
from lerobot.motors.feetech.tables import MODEL_NUMBER_TABLE


EXPECTED_MODEL_NUMBER = MODEL_NUMBER_TABLE["sts3215"]
EXPECTED_BAUDRATE = 1_000_000
MOTOR_LAYOUT = (
    ("shoulder_pan", 1, MotorNormMode.DEGREES),
    ("shoulder_lift", 2, MotorNormMode.DEGREES),
    ("elbow_flex", 3, MotorNormMode.DEGREES),
    ("wrist_flex", 4, MotorNormMode.DEGREES),
    ("wrist_roll", 5, MotorNormMode.DEGREES),
    ("gripper", 6, MotorNormMode.RANGE_0_100),
)


@dataclass
class PortSnapshot:
    port: str
    baudrate: int
    discovered_ids: list[int]
    model_numbers: dict[str, int | None]
    raw_positions: dict[str, int]


def approx_center_deg(raw_value: int) -> float:
    return (raw_value - 2048) * 360.0 / 4096.0


def candidate_ports(user_ports: list[str] | None) -> list[str]:
    if user_ports:
        return user_ports
    return sorted(
        set(
            glob.glob("/dev/ttyUSB*")
            + glob.glob("/dev/ttyACM*")
            + glob.glob("/dev/ttyCH341USB*")
        )
    )


def build_bus(port: str) -> FeetechMotorsBus:
    motors = {name: Motor(motor_id, "sts3215", norm_mode) for name, motor_id, norm_mode in MOTOR_LAYOUT}
    return FeetechMotorsBus(port=port, motors=motors)


def fast_probe_port(port: str, baudrate: int) -> PortSnapshot | None:
    bus = build_bus(port)
    try:
        bus.connect(handshake=False)
        bus.set_baudrate(baudrate)
        bus.disable_torque()

        discovered_ids: list[int] = []
        model_numbers: dict[str, int | None] = {}
        raw_positions: dict[str, int] = {}

        for name, motor_id, _ in MOTOR_LAYOUT:
            model_number = bus.ping(motor_id)
            model_numbers[name] = model_number
            if model_number is not None:
                discovered_ids.append(motor_id)

        if not discovered_ids:
            return None

        for name, _, _ in MOTOR_LAYOUT:
            value = bus.read("Present_Position", name, normalize=False)
            raw_positions[name] = int(value)

        return PortSnapshot(
            port=port,
            baudrate=baudrate,
            discovered_ids=sorted(discovered_ids),
            model_numbers=model_numbers,
            raw_positions=raw_positions,
        )
    except Exception:
        return None
    finally:
        if bus.is_connected:
            bus.disconnect(disable_torque=False)


def probe_port(port: str, baudrate: int) -> PortSnapshot | None:
    snapshot = fast_probe_port(port, baudrate)
    if snapshot is not None:
        return snapshot
    print(f"[WARN] {port}: fast probe failed at baudrate={baudrate}.")
    return None


def print_snapshot(snapshot: PortSnapshot) -> None:
    print(f"\n=== {snapshot.port} ===")
    print(f"baudrate: {snapshot.baudrate}")
    print(f"discovered ids: {snapshot.discovered_ids}")
    model_ok = all(value == EXPECTED_MODEL_NUMBER for value in snapshot.model_numbers.values() if value is not None)
    print(f"model check (expect sts3215={EXPECTED_MODEL_NUMBER}): {'OK' if model_ok else 'MISMATCH'}")
    print("positions:")
    for name, _, _ in MOTOR_LAYOUT:
        raw_value = snapshot.raw_positions[name]
        approx_deg = approx_center_deg(raw_value)
        print(f"  {name:14s} raw={raw_value:4d}  approx_center_deg={approx_deg:7.2f}")


def score_motion(before: PortSnapshot, after: PortSnapshot) -> float:
    score = 0.0
    for name, _, _ in MOTOR_LAYOUT:
        score += abs(after.raw_positions[name] - before.raw_positions[name])
    return score


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe SO101 ports without writing motor settings.")
    parser.add_argument("--ports", nargs="*", help="Ports to probe, e.g. /dev/ttyUSB0 /dev/ttyUSB1")
    parser.add_argument("--duration", type=float, default=1.5, help="Seconds to wait while you manually move the leader arm.")
    parser.add_argument("--baudrate", type=int, default=EXPECTED_BAUDRATE, help="Known bus baudrate.")
    parser.add_argument("--auto-confirm", action="store_true", help="Skip interactive ENTER prompt and begin after a short preparation delay.")
    parser.add_argument("--ready-delay", type=float, default=2.0, help="Seconds to wait before motion capture when --auto-confirm is enabled.")
    args = parser.parse_args()

    ports = candidate_ports(args.ports)
    if not ports:
        print("No /dev/ttyUSB* or /dev/ttyACM* devices found.")
        return 1

    print("Candidate ports:", ", ".join(ports))
    print(f"Using fast probe baudrate: {args.baudrate}")
    print("\n[Step 1] Initial read-only probe")
    print("Disabling torque on readable buses so you can move the arm by hand.")
    initial_snapshots = [snapshot for port in ports if (snapshot := probe_port(port, baudrate=args.baudrate)) is not None]
    if len(initial_snapshots) < 2:
        print("\nLess than two readable ports were found.")
        return 2

    for snapshot in initial_snapshots:
        print_snapshot(snapshot)

    print("\n[Step 2] Manual role check")
    if args.auto_confirm:
        print(f"Auto-confirm enabled. Prepare to move the arm you believe is the LEADER in {args.ready_delay:.1f} seconds...")
        time.sleep(args.ready_delay)
    else:
        input(f"Press ENTER when you are ready. After pressing ENTER, manually move the arm you believe is the LEADER for {args.duration:.1f} seconds...")
    print("Capturing motion now...")
    time.sleep(args.duration)

    final_snapshots = [snapshot for port in ports if (snapshot := probe_port(port, baudrate=args.baudrate)) is not None]
    snapshot_by_port = {snapshot.port: snapshot for snapshot in final_snapshots}

    print("\nMotion scores:")
    ranked: list[tuple[float, str]] = []
    for before in initial_snapshots:
        after = snapshot_by_port.get(before.port)
        if after is None:
            continue
        score = score_motion(before, after)
        ranked.append((score, before.port))
        print(f"  {before.port}: total_delta_raw={score:.1f}")

    if not ranked:
        print("\nNo comparable second read was collected.")
        return 3

    ranked.sort(reverse=True)
    best_score, best_port = ranked[0]

    if math.isclose(best_score, 0.0, abs_tol=1e-6):
        print("\nNo motion was detected on any readable port.")
        return 4

    print("\nInference:")
    print(f"  moved_port   = {best_port}")
    print("  suggestion   = treat the moved port as LEADER if that is the arm you physically manipulated")

    other_ports = [port for _, port in ranked[1:]]
    if other_ports:
        print(f"  other_port   = {other_ports[0]}")

    print("\nSuggested shell exports:")
    if other_ports:
        print(f"  export LEADER_PORT={best_port}")
        print(f"  export FOLLOWER_PORT={other_ports[0]}")
    else:
        print(f"  export LEADER_PORT={best_port}")

    print("\nInterpretation help:")
    print("  - If positions change when you move the arm, protocol is talking correctly.")
    print("  - If no motion is detected, move one arm more aggressively and run again.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
