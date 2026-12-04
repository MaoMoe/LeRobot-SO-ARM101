#!/usr/bin/env python3
from __future__ import annotations

import contextlib
import json
import logging
import os
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import cv2
import lerobot.rollout.inference.sync as inference_sync
import lerobot.rollout.strategies.base as rollout_base
import numpy as np
from lerobot.utils.constants import OBS_STR
from lerobot.utils.feature_utils import build_dataset_frame
from lerobot.cameras.opencv import OpenCVCamera
from lerobot.robots.so_follower import SOFollower
from lerobot.scripts.lerobot_rollout import main as lerobot_rollout_main

LOGGER = logging.getLogger(__name__)
TRACE_LIMIT = int(os.environ.get("XR_ROLLOUT_TRACE_LIMIT", "12"))
TIMING_LIMIT = int(os.environ.get("XR_ROLLOUT_TIMING_LIMIT", "20"))
XR_EXECUTE_USE_SHARED_CAMERA_STREAM = os.environ.get("XR_EXECUTE_USE_SHARED_CAMERA_STREAM") == "1"
XR_EXECUTE_SHARED_CAMERA_ROOT = Path(
    os.environ.get("XR_EXECUTE_SHARED_CAMERA_ROOT")
    or Path(__file__).resolve().parents[1] / "runtime" / "console" / "execute-preview"
)


# #region debug-point D:rollout-timing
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


@contextlib.contextmanager
def relax_camera_fps_validation():
    original_validate_fps = OpenCVCamera._validate_fps

    def best_effort_validate_fps(self: OpenCVCamera) -> None:
        if self.videocapture is None:
            return original_validate_fps(self)

        if self.fps is None:
            return

        requested_fps = float(self.fps)
        success = self.videocapture.set(cv2.CAP_PROP_FPS, requested_fps)
        actual_fps = float(self.videocapture.get(cv2.CAP_PROP_FPS))
        if not success or actual_fps <= 0:
            LOGGER.warning(
                "%s could not strictly apply requested fps=%s; continuing with device default stream profile.",
                self,
                requested_fps,
            )
            return

        if abs(actual_fps - requested_fps) > max(0.5, requested_fps * 0.05):
            LOGGER.warning(
                "%s reported actual_fps=%.3f after requesting fps=%.3f; continuing with the camera-reported value.",
                self,
                actual_fps,
                requested_fps,
            )
        self.fps = actual_fps

    OpenCVCamera._validate_fps = best_effort_validate_fps
    try:
        yield
    finally:
        OpenCVCamera._validate_fps = original_validate_fps


@dataclass
class XRExecuteSharedCameraStream:
    root: Path
    camera_name: str

    @property
    def status_path(self) -> Path:
        return self.root / "status.json"

    def _read_status(self) -> dict:
        try:
            return json.loads(self.status_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, ValueError, TypeError):
            return {"active": False, "roles": {}}

    def _resolve_entry(self) -> dict | None:
        status = self._read_status()
        if not bool(status.get("active")):
            return None
        roles = status.get("roles")
        if not isinstance(roles, dict):
            return None
        entry = roles.get(self.camera_name)
        if isinstance(entry, dict) and bool(entry.get("active", True)):
            return entry
        primary_role = str(status.get("primary_role") or "")
        fallback = roles.get(primary_role)
        if isinstance(fallback, dict) and bool(fallback.get("active", True)):
            return fallback
        return None

    def wait_until_ready(self, timeout_s: float = 8.0) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            entry = self._resolve_entry()
            if entry and str(entry.get("image_path") or ""):
                return
            time.sleep(0.05)
        raise RuntimeError(f"shared execute camera stream is not ready for {self.camera_name}")

    def get_latest_frame(self, max_age_ms: int = 500):
        deadline = time.monotonic() + max(2.0, max_age_ms / 1000.0 + 1.0)
        while time.monotonic() < deadline:
            entry = self._resolve_entry()
            if entry is None:
                time.sleep(0.02)
                continue
            image_path_text = str(entry.get("image_path") or "")
            if not image_path_text:
                time.sleep(0.02)
                continue
            image_path = Path(image_path_text)
            try:
                stat = image_path.stat()
            except FileNotFoundError:
                time.sleep(0.02)
                continue
            age_ms = (time.time() - stat.st_mtime) * 1e3
            if age_ms > max_age_ms:
                time.sleep(0.02)
                continue
            try:
                frame_bytes = image_path.read_bytes()
            except OSError:
                time.sleep(0.02)
                continue
            if not frame_bytes:
                time.sleep(0.02)
                continue
            frame_bgr = cv2.imdecode(np.frombuffer(frame_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
            if frame_bgr is None:
                time.sleep(0.02)
                continue
            return cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        raise RuntimeError(f"shared execute camera stream has no fresh frame for {self.camera_name}")


@contextlib.contextmanager
def maybe_use_shared_execute_camera_stream():
    if not XR_EXECUTE_USE_SHARED_CAMERA_STREAM:
        yield
        return

    original_connect = OpenCVCamera.connect
    original_read_latest = OpenCVCamera.read_latest
    original_disconnect = OpenCVCamera.disconnect
    original_is_connected = OpenCVCamera.is_connected

    def shared_camera_name(camera: OpenCVCamera) -> str | None:
        index_or_path = str(getattr(camera, "index_or_path", "") or "")
        if index_or_path.startswith("shared:"):
            return index_or_path.split(":", 1)[1] or None
        return None

    def patched_connect(self: OpenCVCamera, warmup: bool = True) -> None:
        camera_name = shared_camera_name(self)
        if not camera_name:
            return original_connect(self, warmup=warmup)
        stream = XRExecuteSharedCameraStream(root=XR_EXECUTE_SHARED_CAMERA_ROOT, camera_name=camera_name)
        stream.wait_until_ready()
        self._xr_shared_execute_stream = stream
        self._xr_shared_execute_connected = True
        if warmup:
            frame = stream.get_latest_frame(max_age_ms=1000)
            with self.frame_lock:
                self.latest_frame = frame
                self.latest_timestamp = time.perf_counter()
                self.new_frame_event.set()

    def patched_read_latest(self: OpenCVCamera, max_age_ms: int = 500):
        stream = getattr(self, "_xr_shared_execute_stream", None)
        if getattr(self, "_xr_shared_execute_connected", False) and isinstance(stream, XRExecuteSharedCameraStream):
            frame = stream.get_latest_frame(max_age_ms=max_age_ms)
            with self.frame_lock:
                self.latest_frame = frame
                self.latest_timestamp = time.perf_counter()
                self.new_frame_event.set()
            return frame
        return original_read_latest(self, max_age_ms=max_age_ms)

    def patched_disconnect(self: OpenCVCamera) -> None:
        if getattr(self, "_xr_shared_execute_connected", False):
            self._xr_shared_execute_connected = False
            self._xr_shared_execute_stream = None
            with self.frame_lock:
                self.latest_frame = None
                self.latest_timestamp = None
                self.new_frame_event.clear()
            return
        return original_disconnect(self)

    def patched_is_connected(self: OpenCVCamera) -> bool:
        if getattr(self, "_xr_shared_execute_connected", False):
            return True
        return original_is_connected.fget(self)

    OpenCVCamera.connect = patched_connect
    OpenCVCamera.read_latest = patched_read_latest
    OpenCVCamera.disconnect = patched_disconnect
    OpenCVCamera.is_connected = property(patched_is_connected)
    try:
        yield
    finally:
        OpenCVCamera.connect = original_connect
        OpenCVCamera.read_latest = original_read_latest
        OpenCVCamera.disconnect = original_disconnect
        OpenCVCamera.is_connected = original_is_connected


@contextlib.contextmanager
def trace_so101_rollout():
    original_get_observation = SOFollower.get_observation
    original_send_action = SOFollower.send_action
    original_camera_read_latest = OpenCVCamera.read_latest
    original_send_next_action = rollout_base.send_next_action
    original_get_action = inference_sync.SyncInferenceEngine.get_action
    original_base_setup = rollout_base.BaseStrategy.setup
    obs_counter = 0
    action_counter = 0
    obs_timing_counter = 0
    action_timing_counter = 0
    last_camera_reads: list[dict[str, float | str]] = []
    last_send_action_ms = 0.0
    last_policy_get_action_ms = 0.0

    def traced_camera_read_latest(self: OpenCVCamera, max_age_ms: int = 500):
        start = time.perf_counter()
        frame = original_camera_read_latest(self, max_age_ms=max_age_ms)
        dt_ms = (time.perf_counter() - start) * 1e3
        last_camera_reads.append(
            {
                "camera": str(getattr(self, "camera_index", None) or getattr(self, "index_or_path", None) or self),
                "dt_ms": round(dt_ms, 3),
            }
        )
        return frame

    def traced_get_observation(self: SOFollower):
        nonlocal obs_counter, obs_timing_counter
        last_camera_reads.clear()
        start = time.perf_counter()
        obs = original_get_observation(self)
        total_ms = (time.perf_counter() - start) * 1e3
        obs_counter += 1
        if obs_counter <= TRACE_LIMIT:
            state_keys = [
                "shoulder_pan.pos",
                "shoulder_lift.pos",
                "elbow_flex.pos",
                "wrist_flex.pos",
                "wrist_roll.pos",
                "gripper.pos",
            ]
            compact_state = {
                key: round(float(obs[key]), 3) for key in state_keys if key in obs and isinstance(obs[key], (int, float))
            }
            camera_summary = {}
            for key, value in obs.items():
                if not key.startswith("external") and key != "external":
                    continue
                if hasattr(value, "shape"):
                    frame_mean = float(value.mean()) if getattr(value, "size", 0) else 0.0
                    camera_summary[key] = {
                        "shape": tuple(int(part) for part in value.shape),
                        "mean": round(frame_mean, 3),
                    }
            LOGGER.info("[XR_TRACE][obs#%d] state=%s camera=%s", obs_counter, compact_state, camera_summary)
        obs_timing_counter += 1
        if obs_timing_counter <= TIMING_LIMIT:
            camera_total_ms = sum(float(item["dt_ms"]) for item in last_camera_reads)
            state_read_ms = max(0.0, total_ms - camera_total_ms)
            timing_payload = {
                "obs_index": obs_timing_counter,
                "robot": str(self),
                "total_ms": round(total_ms, 3),
                "state_read_ms": round(state_read_ms, 3),
                "camera_total_ms": round(camera_total_ms, 3),
                "camera_reads": last_camera_reads.copy(),
            }
            LOGGER.info(
                "[XR_TIMING][obs#%d] total_ms=%.3f state_read_ms=%.3f camera_total_ms=%.3f camera_reads=%s",
                obs_timing_counter,
                total_ms,
                state_read_ms,
                camera_total_ms,
                last_camera_reads,
            )
            _xr_debug_emit("D", "xr_rollout.get_observation", "Observation timing captured", timing_payload)
        return obs

    def traced_send_action(self: SOFollower, action):
        nonlocal action_counter, last_send_action_ms
        action_counter += 1
        start = time.perf_counter()
        if action_counter <= TRACE_LIMIT:
            compact_action = {
                key: round(float(value), 3)
                for key, value in action.items()
                if key.endswith(".pos") and isinstance(value, (int, float))
            }
            LOGGER.info("[XR_TRACE][act#%d] command=%s", action_counter, compact_action)
        sent = original_send_action(self, action)
        last_send_action_ms = (time.perf_counter() - start) * 1e3
        if action_counter <= TIMING_LIMIT:
            LOGGER.info("[XR_TIMING][write#%d] send_action_ms=%.3f", action_counter, last_send_action_ms)
            _xr_debug_emit(
                "D",
                "xr_rollout.send_action",
                "Action write timing captured",
                {"action_index": action_counter, "send_action_ms": round(last_send_action_ms, 3)},
            )
        return sent

    def traced_get_action(self, obs_frame):
        nonlocal last_policy_get_action_ms
        start = time.perf_counter()
        action = original_get_action(self, obs_frame)
        last_policy_get_action_ms = (time.perf_counter() - start) * 1e3
        return action

    def traced_send_next_action(obs_processed, obs_raw, ctx, interpolator):
        nonlocal action_timing_counter
        start = time.perf_counter()
        action_dict = original_send_next_action(obs_processed, obs_raw, ctx, interpolator)
        total_ms = (time.perf_counter() - start) * 1e3
        if action_dict is None:
            return None
        action_timing_counter += 1
        if action_timing_counter <= TIMING_LIMIT:
            inference_and_processing_ms = max(0.0, total_ms - last_send_action_ms)
            processing_overhead_ms = max(0.0, inference_and_processing_ms - last_policy_get_action_ms)
            timing_payload = {
                "action_index": action_timing_counter,
                "total_ms": round(total_ms, 3),
                "inference_and_processing_ms": round(inference_and_processing_ms, 3),
                "policy_get_action_ms": round(last_policy_get_action_ms, 3),
                "processing_overhead_ms": round(processing_overhead_ms, 3),
                "send_action_ms": round(last_send_action_ms, 3),
            }
            LOGGER.info(
                "[XR_TIMING][act#%d] total_ms=%.3f policy_get_action_ms=%.3f processing_overhead_ms=%.3f send_action_ms=%.3f",
                action_timing_counter,
                total_ms,
                last_policy_get_action_ms,
                processing_overhead_ms,
                last_send_action_ms,
            )
            _xr_debug_emit("D", "xr_rollout.send_next_action", "Action timing captured", timing_payload)
        return action_dict

    def traced_base_setup(self, ctx):
        original_base_setup(self, ctx)
        if os.environ.get("XR_POLICY_WARMUP", "1") != "1":
            return
        warmup_start = time.perf_counter()
        obs_raw = ctx.hardware.robot_wrapper.get_observation()
        obs_processed = ctx.processors.robot_observation_processor(obs_raw)
        obs_frame = build_dataset_frame(ctx.data.dataset_features, obs_processed, prefix=OBS_STR)
        action_tensor = ctx.policy.inference.get_action(obs_frame)
        ctx.policy.inference.reset()
        warmup_ms = (time.perf_counter() - warmup_start) * 1e3
        action_len = int(action_tensor.numel()) if action_tensor is not None else 0
        LOGGER.info(
            "[XR_WARMUP] completed warmup_ms=%.3f action_len=%d",
            warmup_ms,
            action_len,
        )
        _xr_debug_emit(
            "D",
            "xr_rollout.base_setup",
            "Completed rollout warmup before control loop",
            {"warmup_ms": round(warmup_ms, 3), "action_len": action_len},
        )

    OpenCVCamera.read_latest = traced_camera_read_latest
    SOFollower.get_observation = traced_get_observation
    SOFollower.send_action = traced_send_action
    inference_sync.SyncInferenceEngine.get_action = traced_get_action
    rollout_base.send_next_action = traced_send_next_action
    rollout_base.BaseStrategy.setup = traced_base_setup
    try:
        yield
    finally:
        OpenCVCamera.read_latest = original_camera_read_latest
        SOFollower.get_observation = original_get_observation
        SOFollower.send_action = original_send_action
        inference_sync.SyncInferenceEngine.get_action = original_get_action
        rollout_base.send_next_action = original_send_next_action
        rollout_base.BaseStrategy.setup = original_base_setup


def main() -> None:
    sys.argv[0] = "lerobot-rollout"
    with relax_camera_fps_validation(), maybe_use_shared_execute_camera_stream(), trace_so101_rollout():
        lerobot_rollout_main()


if __name__ == "__main__":
    main()
