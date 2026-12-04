#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import os
import time
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

from lerobot.robots.so_follower import SOFollower, SOFollowerRobotConfig


# #region debug-point A:prealign-state
def _xr_debug_emit(hypothesis_id: str, location: str, msg: str, data: dict | None = None) -> None:
    env_path = Path(__file__).resolve().parents[2] / ".dbg" / "rollout-status-packet.env"
    debug_url = "http://127.0.0.1:7777/event"
    session_id = "rollout-status-packet"
    try:
        env_text = env_path.read_text(encoding="utf-8")
        for line in env_text.splitlines():
            if line.startswith("DEBUG_SERVER_URL="):
                debug_url = line.split("=", 1)[1].strip() or debug_url
            elif line.startswith("DEBUG_SESSION_ID="):
                session_id = line.split("=", 1)[1].strip() or session_id
    except Exception:
        pass

    payload = {
        "sessionId": session_id,
        "runId": os.environ.get("XR_DEBUG_RUN_ID", "pre-fix"),
        "hypothesisId": hypothesis_id,
        "location": location,
        "msg": f"[DEBUG] {msg}",
        "data": data or {},
    }
    try:
        urllib.request.urlopen(
            urllib.request.Request(
                debug_url,
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
            ),
            timeout=0.2,
        ).read()
    except Exception:
        pass


# #endregion


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Pre-align SO101 follower to a dataset's median start state.")
    parser.add_argument("--dataset-root", required=True)
    parser.add_argument("--follower-port", required=True)
    parser.add_argument("--follower-id", default="my_so101_follower")
    parser.add_argument("--step-size", type=float, default=10.0, help="Maximum per-step delta in normalized joint units.")
    parser.add_argument("--sleep-s", type=float, default=0.12, help="Sleep between interpolation steps.")
    parser.add_argument("--settle-s", type=float, default=0.6, help="Final settle time after the last step.")
    parser.add_argument("--gripper-dwell-s", type=float, default=0.8, help="Pause after the standalone gripper pre-open step.")
    parser.add_argument("--save-pose-path", default="", help="Optional path to persist the final prealign pose as JSON.")
    return parser.parse_args()


def load_median_start_state(dataset_root: Path) -> dict[str, float]:
    info_path = dataset_root / "meta" / "info.json"
    if not info_path.is_file():
        raise FileNotFoundError(f"Missing dataset info: {info_path}")
    info = json.loads(info_path.read_text(encoding="utf-8"))
    state_feature = info.get("features", {}).get("observation.state", {})
    state_names = list(state_feature.get("names") or [])
    if not state_names:
        raise ValueError(f"Dataset {dataset_root} does not declare observation.state names")

    parquet_files = sorted((dataset_root / "data").glob("chunk-*/file-*.parquet"))
    if not parquet_files:
        raise FileNotFoundError(f"No parquet files found under {dataset_root / 'data'}")

    first_frames: list[np.ndarray] = []
    for parquet_path in parquet_files:
        df = pd.read_parquet(parquet_path, columns=["episode_index", "frame_index", "observation.state"])
        if df.empty:
            continue
        df = df.sort_values(["episode_index", "frame_index"])
        first_rows = df.groupby("episode_index", as_index=False).first()
        for state in first_rows["observation.state"]:
            first_frames.append(np.asarray(state, dtype=float))

    if not first_frames:
        raise ValueError(f"No episode start states found in {dataset_root}")

    median_state = np.median(np.stack(first_frames), axis=0)
    return {name: float(value) for name, value in zip(state_names, median_state.tolist(), strict=True)}


def build_interpolated_targets(current: dict[str, float], target: dict[str, float], step_size: float) -> list[dict[str, float]]:
    deltas = [abs(target[key] - current[key]) for key in target]
    max_delta = max(deltas, default=0.0)
    steps = max(1, int(math.ceil(max_delta / max(step_size, 1e-6))))
    targets = []
    for idx in range(1, steps + 1):
        alpha = idx / steps
        targets.append({key: current[key] + (target[key] - current[key]) * alpha for key in target})
    return targets


def round_state(state: dict[str, float]) -> dict[str, float]:
    return {key: round(value, 3) for key, value in state.items()}


def main() -> int:
    args = parse_args()
    dataset_root = Path(args.dataset_root).expanduser().resolve()
    target_state = load_median_start_state(dataset_root)
    robot = SOFollower(
        SOFollowerRobotConfig(
            port=args.follower_port,
            id=args.follower_id,
            disable_torque_on_disconnect=False,
        )
    )

    print(f"[XR_PREALIGN] dataset_root={dataset_root}")
    print(f"[XR_PREALIGN] follower_port={args.follower_port}")
    print(f"[XR_PREALIGN] target_state={json.dumps(round_state(target_state), ensure_ascii=True)}")

    robot.bus.connect()
    try:
        current_obs = robot.bus.sync_read("Present_Position")
        current_state = {
            key: float(current_obs[key.removesuffix(".pos")])
            for key in target_state
            if key.removesuffix(".pos") in current_obs
        }
        print(f"[XR_PREALIGN] current_state={json.dumps(round_state(current_state), ensure_ascii=True)}")
        # #region debug-point A:prealign-current
        _xr_debug_emit(
            "A",
            "xr_prealign.current_state",
            "Captured prealign current state",
            {"dataset_root": str(dataset_root), "state": round_state(current_state)},
        )
        # #endregion

        body_keys = [key for key in target_state if key != "gripper.pos"]
        body_target = {key: target_state[key] for key in body_keys}
        body_state = {key: current_state[key] for key in body_keys}
        gripper_key = "gripper.pos"

        print(f"[XR_PREALIGN] phase=body_align target={json.dumps(round_state(body_target), ensure_ascii=True)}")
        for action in build_interpolated_targets(body_state, body_target, args.step_size):
            robot.bus.sync_write(
                "Goal_Position",
                {
                    key.removesuffix(".pos"): value
                    for key, value in {**action, gripper_key: current_state[gripper_key]}.items()
                    if key.endswith(".pos")
                },
            )
            time.sleep(args.sleep_s)

        body_obs = robot.bus.sync_read("Present_Position")
        body_state_after = {
            key: float(body_obs[key.removesuffix(".pos")])
            for key in target_state
            if key.removesuffix(".pos") in body_obs
        }
        print(f"[XR_PREALIGN] phase=body_align_done state={json.dumps(round_state(body_state_after), ensure_ascii=True)}")

        gripper_target = float(target_state[gripper_key])
        preopen_action = {
            key: float(body_obs[key.removesuffix(".pos")])
            for key in body_keys
            if key.removesuffix(".pos") in body_obs
        }
        preopen_action[gripper_key] = gripper_target
        print(f"[XR_PREALIGN] phase=gripper_preopen target={round(gripper_target, 3)} dwell_s={args.gripper_dwell_s}")
        robot.bus.sync_write(
            "Goal_Position",
            {key.removesuffix(".pos"): value for key, value in preopen_action.items() if key.endswith(".pos")},
        )
        time.sleep(args.gripper_dwell_s)
        time.sleep(args.settle_s)

        final_obs = robot.bus.sync_read("Present_Position")
        final_state = {
            key: float(final_obs[key.removesuffix(".pos")])
            for key in target_state
            if key.removesuffix(".pos") in final_obs
        }
        print(f"[XR_PREALIGN] final_state={json.dumps(round_state(final_state), ensure_ascii=True)}")
        if args.save_pose_path:
            save_path = Path(args.save_pose_path).expanduser().resolve()
            save_path.parent.mkdir(parents=True, exist_ok=True)
            save_path.write_text(json.dumps(round_state(final_state), ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
            print(f"[XR_PREALIGN] saved_pose_path={save_path}")
        # #region debug-point A:prealign-final
        _xr_debug_emit(
            "A",
            "xr_prealign.final_state",
            "Captured prealign final state before disconnect",
            {"dataset_root": str(dataset_root), "state": round_state(final_state)},
        )
        # #endregion
    finally:
        # #region debug-point A:prealign-disconnect
        _xr_debug_emit(
            "A",
            "xr_prealign.disconnect",
            "Disconnecting prealign robot instance",
            {"follower_port": args.follower_port},
        )
        # #endregion
        robot.bus.disconnect(False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
