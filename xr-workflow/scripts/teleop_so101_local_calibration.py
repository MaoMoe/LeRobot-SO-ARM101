#!/usr/bin/env python3
"""
XR teleoperation entrypoint for SO101 that only consumes existing local
calibration files and never rewrites motor calibration values.
"""

from __future__ import annotations

import argparse
import time

from lerobot.robots.so_follower import SOFollower, SOFollowerRobotConfig
from lerobot.teleoperators.so_leader import SOLeader, SOLeaderTeleopConfig
from lerobot.utils.robot_utils import precise_sleep


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="SO101 teleoperation using existing local-only calibration files.")
    parser.add_argument("--leader-port", required=True)
    parser.add_argument("--leader-id", required=True)
    parser.add_argument("--follower-port", required=True)
    parser.add_argument("--follower-id", required=True)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--read-retries", type=int, default=3)
    parser.add_argument("--write-retries", type=int, default=3)
    return parser.parse_args()


def ensure_local_calibration_file(label: str, path) -> None:
    if path.is_file():
        return
    raise FileNotFoundError(
        f"{label} 缺少本地标定文件: {path}\n"
        "当前遥操作不会重新执行范围标定，也不会把偏移写回舵机。\n"
        "请先准备学习阶段生成的本地 calibration JSON。"
    )


def main() -> int:
    args = parse_args()

    teleop = SOLeader(SOLeaderTeleopConfig(port=args.leader_port, id=args.leader_id))
    robot = SOFollower(
        SOFollowerRobotConfig(
            port=args.follower_port,
            id=args.follower_id,
            configure_on_connect=False,
        )
    )

    ensure_local_calibration_file("主手", teleop.calibration_fpath)
    ensure_local_calibration_file("从手", robot.calibration_fpath)

    print("Using existing local calibration files only:")
    print(f"  leader   : {teleop.calibration_fpath}")
    print(f"  follower : {robot.calibration_fpath}")
    print("Connecting teleoperator with local-only calibration...")
    teleop.connect(calibrate=False)
    print("Connecting follower with local-only calibration...")
    robot.connect(calibrate=False)

    print(
        "Teleoperation started. Use Ctrl+C to stop.\n"
        f"Loop fps={args.fps}, read_retries={args.read_retries}, write_retries={args.write_retries}"
    )
    try:
        while True:
            loop_start = time.perf_counter()
            try:
                goal_pos = teleop.bus.sync_read("Present_Position", num_retry=args.read_retries)
                robot.bus.sync_write("Goal_Position", goal_pos, num_retry=args.write_retries)
            except ConnectionError as exc:
                print(f"[warn] transient bus error: {exc}")
                precise_sleep(0.02)
                continue
            dt_s = time.perf_counter() - loop_start
            precise_sleep(max(1 / args.fps - dt_s, 0.0))
    except KeyboardInterrupt:
        pass
    finally:
        teleop.disconnect()
        robot.disconnect()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
