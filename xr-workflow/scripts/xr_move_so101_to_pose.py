#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

from lerobot.robots.so_follower import SOFollower, SOFollowerRobotConfig


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Move SO101 follower to a target pose JSON.")
    parser.add_argument("--follower-port", required=True)
    parser.add_argument("--follower-id", default="my_so101_follower")
    parser.add_argument("--pose-path", required=True)
    parser.add_argument("--label", default="XR_MOVE")
    parser.add_argument("--step-size", type=float, default=10.0)
    parser.add_argument("--sleep-s", type=float, default=0.12)
    parser.add_argument("--settle-s", type=float, default=0.6)
    return parser.parse_args()


def build_interpolated_targets(current: dict[str, float], target: dict[str, float], step_size: float) -> list[dict[str, float]]:
    deltas = [abs(target[key] - current[key]) for key in target]
    max_delta = max(deltas, default=0.0)
    steps = max(1, int(math.ceil(max_delta / max(step_size, 1e-6))))
    return [
        {key: current[key] + (target[key] - current[key]) * (idx / steps) for key in target}
        for idx in range(1, steps + 1)
    ]


def round_state(state: dict[str, float]) -> dict[str, float]:
    return {key: round(value, 3) for key, value in state.items()}


def main() -> int:
    args = parse_args()
    pose_path = Path(args.pose_path).expanduser().resolve()
    target_state = json.loads(pose_path.read_text(encoding="utf-8"))
    robot = SOFollower(
        SOFollowerRobotConfig(
            port=args.follower_port,
            id=args.follower_id,
            disable_torque_on_disconnect=False,
        )
    )

    print(f"[{args.label}] pose_path={pose_path}")
    print(f"[{args.label}] target_state={json.dumps(round_state(target_state), ensure_ascii=True)}")

    robot.bus.connect()
    try:
        current_obs = robot.bus.sync_read("Present_Position")
        current_state = {
            key: float(current_obs[key.removesuffix(".pos")])
            for key in target_state
            if key.removesuffix(".pos") in current_obs
        }
        print(f"[{args.label}] current_state={json.dumps(round_state(current_state), ensure_ascii=True)}")
        for action in build_interpolated_targets(current_state, target_state, args.step_size):
            robot.bus.sync_write(
                "Goal_Position",
                {key.removesuffix(".pos"): value for key, value in action.items() if key.endswith(".pos")},
            )
            time.sleep(args.sleep_s)
        time.sleep(args.settle_s)
        final_obs = robot.bus.sync_read("Present_Position")
        final_state = {
            key: float(final_obs[key.removesuffix(".pos")])
            for key in target_state
            if key.removesuffix(".pos") in final_obs
        }
        print(f"[{args.label}] final_state={json.dumps(round_state(final_state), ensure_ascii=True)}")
    finally:
        robot.bus.disconnect(False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
