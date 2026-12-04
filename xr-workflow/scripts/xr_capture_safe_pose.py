#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

from lerobot.robots.so_follower import SOFollower, SOFollowerRobotConfig


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Capture the follower's current pose as a reusable safe pose.")
    parser.add_argument("--follower-port", required=True)
    parser.add_argument("--follower-id", default="my_so101_follower")
    parser.add_argument("--output-path", required=True)
    parser.add_argument(
        "--snap-zero-deg",
        type=float,
        default=5.0,
        help="Normalize arm joints within this absolute degree threshold to 0. Gripper is left unchanged.",
    )
    return parser.parse_args()


def normalize_pose(raw_pose: dict[str, float], snap_zero_deg: float) -> dict[str, float]:
    normalized: dict[str, float] = {}
    for key, value in raw_pose.items():
        if key == "gripper.pos":
            normalized[key] = round(value, 3)
        else:
            normalized[key] = 0.0 if abs(value) <= snap_zero_deg else round(value, 3)
    return normalized


def main() -> int:
    args = parse_args()
    robot = SOFollower(
        SOFollowerRobotConfig(
            port=args.follower_port,
            id=args.follower_id,
            disable_torque_on_disconnect=False,
        )
    )
    robot.bus.connect()
    try:
        obs = robot.bus.sync_read("Present_Position")
        raw_pose = {f"{key}.pos": float(value) for key, value in obs.items()}
    finally:
        robot.bus.disconnect(False)

    normalized = normalize_pose(raw_pose, args.snap_zero_deg)
    output_path = Path(args.output_path).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(normalized, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")

    print(f"[XR_SAFE_POSE] output_path={output_path}")
    print(f"[XR_SAFE_POSE] raw={json.dumps({k: round(v, 3) for k, v in raw_pose.items()}, ensure_ascii=True)}")
    print(f"[XR_SAFE_POSE] normalized={json.dumps(normalized, ensure_ascii=True)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
