#!/usr/bin/env python3
from __future__ import annotations

import argparse

from lerobot.robots.so_follower import SOFollower, SOFollowerRobotConfig


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Disable torque on SO101 follower motors.")
    parser.add_argument("--follower-port", required=True)
    parser.add_argument("--follower-id", default="my_so101_follower")
    parser.add_argument("--label", default="XR_RELEASE_TORQUE")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    robot = SOFollower(
        SOFollowerRobotConfig(
            port=args.follower_port,
            id=args.follower_id,
            disable_torque_on_disconnect=False,
        )
    )

    print(f"[{args.label}] follower_port={args.follower_port}")
    robot.bus.connect()
    try:
        robot.bus.disable_torque()
        print(f"[{args.label}] torque disabled")
    finally:
        robot.bus.disconnect(False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
