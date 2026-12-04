#!/usr/bin/env python3
"""
SO101 visual recording entrypoint for XR workflows.

Supports:
  - wrist camera recording
  - external camera recording
  - dual camera recording
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from lerobot.cameras import ColorMode, Cv2Backends
from lerobot.cameras.opencv import OpenCVCamera, OpenCVCameraConfig
from lerobot.datasets import LeRobotDataset
from lerobot.robots.so_follower import SOFollower, SOFollowerRobotConfig
from lerobot.teleoperators.so_leader import SOLeader, SOLeaderTeleopConfig
from lerobot.utils.constants import ACTION, OBS_STR
from lerobot.utils.feature_utils import (
    build_dataset_frame,
    combine_feature_dicts,
    hw_to_dataset_features,
)
from lerobot.utils.robot_utils import precise_sleep

from xr_record_control import XRRecordControl

LOGGER = logging.getLogger(__name__)
WORKFLOW_ROOT = Path(__file__).resolve().parents[1]
RECORD_PREVIEW_ROOT = WORKFLOW_ROOT / 'runtime' / 'console' / 'record-preview'
RECORD_PREVIEW_STATUS_FILE = RECORD_PREVIEW_ROOT / 'status.json'
RECORD_PREVIEW_MAX_FPS = 12.0
CAMERA_PROBE_RETRIES = 4
CAMERA_PROBE_RETRY_DELAY_S = 0.35
MAX_CONSECUTIVE_RECORD_ERRORS = int(os.environ.get('XR_RECORD_MAX_CONSECUTIVE_ERRORS', '15') or 15)
USE_SHARED_CAMERA_STREAM = os.environ.get('XR_RECORD_USE_SHARED_CAMERA_STREAM') == '1'

CAMERA_OPEN_CASES = (
    {'fourcc': 'MJPG', 'backend': Cv2Backends.V4L2, 'use_requested': True},
    {'fourcc': 'MJPG', 'backend': Cv2Backends.V4L2, 'use_requested': False},
    {'fourcc': 'YUYV', 'backend': Cv2Backends.V4L2, 'use_requested': True},
    {'fourcc': None, 'backend': Cv2Backends.V4L2, 'use_requested': True},
    {'fourcc': None, 'backend': Cv2Backends.V4L2, 'use_requested': False},
    {'fourcc': 'MJPG', 'backend': Cv2Backends.ANY, 'use_requested': True},
    {'fourcc': 'YUYV', 'backend': Cv2Backends.ANY, 'use_requested': True},
    {'fourcc': None, 'backend': Cv2Backends.ANY, 'use_requested': True},
    {'fourcc': 'MJPG', 'backend': Cv2Backends.ANY, 'use_requested': False},
    {'fourcc': 'YUYV', 'backend': Cv2Backends.ANY, 'use_requested': False},
    {'fourcc': None, 'backend': Cv2Backends.ANY, 'use_requested': False},
)


def parse_index_or_path(raw: str) -> int | Path:
    if raw.isdigit():
        return int(raw)
    return Path(raw)


def camera_fourcc_to_str(fourcc_code: float) -> str:
    value = int(round(fourcc_code))
    if value <= 0:
        return 'auto'
    return ''.join(chr((value >> 8 * i) & 0xFF) for i in range(4))


def build_camera_config(
    index_or_path: int | Path,
    *,
    fps: int | None,
    width: int | None,
    height: int | None,
    fourcc: str | None = None,
    backend: Cv2Backends = Cv2Backends.ANY,
) -> OpenCVCameraConfig:
    config_kwargs = {
        'index_or_path': index_or_path,
        'color_mode': ColorMode.RGB,
        'fps': fps,
        'width': width,
        'height': height,
        'warmup_s': 1,
        'fourcc': fourcc,
        'backend': backend,
    }
    return OpenCVCameraConfig(**config_kwargs)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Record an SO101 visual dataset using local-only calibration.')
    parser.add_argument('--leader-port', required=True)
    parser.add_argument('--leader-id', required=True)
    parser.add_argument('--follower-port', required=True)
    parser.add_argument('--follower-id', required=True)
    parser.add_argument('--record-mode', choices=('wrist', 'external', 'dual'), default='wrist')

    parser.add_argument('--primary-camera-name', required=True)
    parser.add_argument('--primary-camera-index-or-path', required=True)
    parser.add_argument('--primary-camera-width', type=int, default=640)
    parser.add_argument('--primary-camera-height', type=int, default=480)
    parser.add_argument('--primary-camera-fps', type=float, default=30.0)
    parser.add_argument('--primary-camera-max-age-ms', type=int, default=500)

    parser.add_argument('--secondary-camera-name')
    parser.add_argument('--secondary-camera-index-or-path')
    parser.add_argument('--secondary-camera-width', type=int, default=640)
    parser.add_argument('--secondary-camera-height', type=int, default=480)
    parser.add_argument('--secondary-camera-fps', type=float, default=30.0)
    parser.add_argument('--secondary-camera-max-age-ms', type=int, default=500)

    parser.add_argument('--fps', type=int, default=15)
    parser.add_argument('--force-camera-fps', action='store_true')
    parser.add_argument('--read-retries', type=int, default=3)
    parser.add_argument('--write-retries', type=int, default=3)
    parser.add_argument('--num-episodes', type=int, default=30)
    parser.add_argument('--episode-time-s', type=float, default=0.0)
    parser.add_argument('--dataset-repo-id', default='local/s01_visual')
    parser.add_argument(
        '--dataset-root',
        default=os.environ.get(
            'LEROBOT_DATA_ROOT',
            str(Path(__file__).resolve().parents[2] / 'data' / os.environ.get('XR_DEVICE_PROFILE_ID', 'xr_so101')),
        ),
    )
    parser.add_argument('--task', default='pick and place')
    parser.add_argument('--task-class', default='pick_and_place')
    return parser.parse_args()


def resolve_recording_camera_config(
    *,
    camera_name: str,
    index_or_path: int | Path,
    fps: int,
    width: int,
    height: int,
    force_camera_fps: bool,
) -> OpenCVCameraConfig:
    if not (isinstance(index_or_path, Path) and str(index_or_path).startswith('/dev/video')):
        return build_camera_config(index_or_path, fps=fps, width=width, height=height)

    last_error: Exception | None = None
    for attempt in range(1, CAMERA_PROBE_RETRIES + 1):
        for case in CAMERA_OPEN_CASES:
            candidate = build_camera_config(
                index_or_path,
                fps=fps if case['use_requested'] else None,
                width=width if case['use_requested'] else None,
                height=height if case['use_requested'] else None,
                fourcc=case['fourcc'],
                backend=case['backend'],
            )
            probe_camera: OpenCVCamera | None = None
            try:
                probe_camera = OpenCVCamera(candidate)
                with maybe_relax_camera_fps_validation(force_camera_fps):
                    probe_camera.connect()
                frame = probe_camera.read()
                if frame is None or getattr(frame, 'size', 0) == 0:
                    raise RuntimeError('camera returned an empty frame during probe')
                if probe_camera.videocapture is None:
                    raise RuntimeError('videocapture is not initialized after probe')

                actual_width = int(round(probe_camera.videocapture.get(cv2.CAP_PROP_FRAME_WIDTH))) or width
                actual_height = int(round(probe_camera.videocapture.get(cv2.CAP_PROP_FRAME_HEIGHT))) or height
                actual_fps_raw = float(probe_camera.videocapture.get(cv2.CAP_PROP_FPS))
                actual_fps = int(round(actual_fps_raw)) if actual_fps_raw > 0 else fps
                actual_fourcc = camera_fourcc_to_str(probe_camera.videocapture.get(cv2.CAP_PROP_FOURCC))
                print(
                    f'[XR] Camera probe matched for {camera_name}: '
                    f'source={index_or_path} backend={case["backend"].name} fourcc={actual_fourcc} '
                    f'width={actual_width} height={actual_height} fps={actual_fps}'
                )
                return build_camera_config(
                    index_or_path,
                    fps=actual_fps,
                    width=actual_width,
                    height=actual_height,
                    fourcc=case['fourcc'] or (None if actual_fourcc == 'auto' else actual_fourcc),
                    backend=case['backend'],
                )
            except Exception as exc:
                last_error = exc
            finally:
                if probe_camera is not None:
                    try:
                        probe_camera.disconnect()
                    except Exception:
                        pass
        if attempt < CAMERA_PROBE_RETRIES:
            print(
                f'[XR] Camera probe retry {attempt}/{CAMERA_PROBE_RETRIES - 1} for {camera_name} '
                f'after open failure: {last_error}'
            )
            precise_sleep(CAMERA_PROBE_RETRY_DELAY_S)

    raise RuntimeError(f'Failed to open camera {camera_name} ({index_or_path}) with preview-aligned settings: {last_error}')


def build_cameras(args: argparse.Namespace) -> tuple[dict[str, OpenCVCameraConfig], int]:
    primary_source = parse_index_or_path(args.primary_camera_index_or_path)
    cameras = {
        args.primary_camera_name: resolve_recording_camera_config(
            camera_name=args.primary_camera_name,
            index_or_path=primary_source,
            fps=int(round(args.primary_camera_fps)),
            width=args.primary_camera_width,
            height=args.primary_camera_height,
            force_camera_fps=args.force_camera_fps,
        )
    }
    max_age_ms = args.primary_camera_max_age_ms

    if args.secondary_camera_name and args.secondary_camera_index_or_path:
        secondary_source = parse_index_or_path(args.secondary_camera_index_or_path)
        cameras[args.secondary_camera_name] = resolve_recording_camera_config(
            camera_name=args.secondary_camera_name,
            index_or_path=secondary_source,
            fps=int(round(args.secondary_camera_fps)),
            width=args.secondary_camera_width,
            height=args.secondary_camera_height,
            force_camera_fps=args.force_camera_fps,
        )
        max_age_ms = max(max_age_ms, args.secondary_camera_max_age_ms)

    return cameras, max_age_ms


def build_shared_camera_feature_shapes(args: argparse.Namespace) -> tuple[dict[str, tuple[int, int, int]], int]:
    camera_shapes = {
        args.primary_camera_name: (args.primary_camera_height, args.primary_camera_width, 3),
    }
    max_age_ms = args.primary_camera_max_age_ms
    if args.secondary_camera_name and args.secondary_camera_index_or_path:
        camera_shapes[args.secondary_camera_name] = (args.secondary_camera_height, args.secondary_camera_width, 3)
        max_age_ms = max(max_age_ms, args.secondary_camera_max_age_ms)
    return camera_shapes, max_age_ms


@contextlib.contextmanager
def maybe_relax_camera_fps_validation(force_camera_fps: bool):
    if force_camera_fps:
        yield
        return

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
                '%s could not strictly apply requested fps=%s; continuing with device default stream profile.',
                self,
                requested_fps,
            )
            return

        if abs(actual_fps - requested_fps) > max(0.5, requested_fps * 0.05):
            LOGGER.warning(
                '%s reported actual_fps=%.3f after requesting fps=%.3f; continuing with the camera-reported value.',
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


def log_connected_camera_profiles(robot: SOFollower) -> None:
    for camera_name, camera in robot.cameras.items():
        if camera.videocapture is None:
            print(f'[XR] Camera connected without capture handle: {camera_name}')
            continue
        actual_width = int(round(camera.videocapture.get(cv2.CAP_PROP_FRAME_WIDTH)))
        actual_height = int(round(camera.videocapture.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        actual_fps = float(camera.videocapture.get(cv2.CAP_PROP_FPS))
        actual_fourcc = camera_fourcc_to_str(camera.videocapture.get(cv2.CAP_PROP_FOURCC))
        print(
            f'[XR] Camera active for recording: '
            f'name={camera_name} source={camera.index_or_path} backend={Cv2Backends(camera.backend).name} '
            f'config_fourcc={camera.config.fourcc or "auto"} actual_fourcc={actual_fourcc} '
            f'config_width={camera.width} config_height={camera.height} '
            f'actual_width={actual_width} actual_height={actual_height} '
            f'config_fps={camera.fps} actual_fps={actual_fps:.2f} color_mode={camera.color_mode.value}'
        )


class XRRecordPreviewPublisher:
    def __init__(self, publish_fps: float = RECORD_PREVIEW_MAX_FPS) -> None:
        self.publish_interval_s = 1.0 / max(publish_fps, 1.0)
        self.roles: dict[str, dict[str, str]] = {}
        self.last_publish_at: dict[str, float] = {}
        self.primary_role = ''

    def _clear_files(self) -> None:
        with contextlib.suppress(FileNotFoundError):
            RECORD_PREVIEW_STATUS_FILE.unlink()
        if RECORD_PREVIEW_ROOT.exists():
            for image_path in RECORD_PREVIEW_ROOT.glob('*.jpg'):
                with contextlib.suppress(FileNotFoundError):
                    image_path.unlink()

    def start(self, robot: SOFollower, record_mode: str) -> None:
        RECORD_PREVIEW_ROOT.mkdir(parents=True, exist_ok=True)
        self._clear_files()
        self.roles = {}
        self.last_publish_at = {}
        self.primary_role = ''
        for camera_name, camera in robot.cameras.items():
            role = str(camera_name)
            image_path = RECORD_PREVIEW_ROOT / f'{role}.jpg'
            device = str(camera.index_or_path)
            self.roles[role] = {
                'camera_name': role,
                'device': device,
                'image_path': str(image_path),
            }
            self.last_publish_at[role] = 0.0
            if not self.primary_role:
                self.primary_role = role
        payload = {
            'active': bool(self.roles),
            'record_mode': record_mode,
            'primary_role': self.primary_role,
            'updated_at': time.time(),
            'roles': {
                role: {
                    'active': True,
                    'camera_name': meta['camera_name'],
                    'device': meta['device'],
                    'image_path': meta['image_path'],
                }
                for role, meta in self.roles.items()
            },
        }
        RECORD_PREVIEW_STATUS_FILE.write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding='utf-8')

    def publish(self, camera_name: str, frame) -> None:
        meta = self.roles.get(camera_name)
        if meta is None:
            return
        now = time.monotonic()
        if now - self.last_publish_at.get(camera_name, 0.0) < self.publish_interval_s:
            return
        image = frame
        if getattr(frame, 'ndim', 0) == 3 and getattr(frame, 'shape', [0, 0, 0])[2] == 3:
            image = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
        ok, encoded = cv2.imencode('.jpg', image, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if not ok:
            return
        image_path = Path(meta['image_path'])
        temp_path = image_path.with_suffix('.tmp')
        temp_path.write_bytes(encoded.tobytes())
        temp_path.replace(image_path)
        self.last_publish_at[camera_name] = now

    def stop(self) -> None:
        self._clear_files()
        self.roles = {}
        self.last_publish_at = {}
        self.primary_role = ''


class XRRecordCameraStream:
    def __init__(
        self,
        *,
        robot: SOFollower,
        preview_publisher: XRRecordPreviewPublisher,
        camera_max_age_ms: int,
        target_fps: int,
    ) -> None:
        self.robot = robot
        self.preview_publisher = preview_publisher
        self.camera_max_age_ms = camera_max_age_ms
        self.loop_interval_s = 1.0 / max(target_fps, 1)
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.worker: threading.Thread | None = None
        self.latest_frames: dict[str, object] = {}
        self.latest_timestamps: dict[str, float] = {}
        self.last_error = ''

    @staticmethod
    def _clone_frame(frame):
        return frame.copy() if hasattr(frame, 'copy') else frame

    def _loop(self) -> None:
        while not self.stop_event.is_set():
            loop_start = time.perf_counter()
            for cam_key, cam in self.robot.cameras.items():
                camera_name = str(cam_key)
                try:
                    frame = cam.read_latest(max_age_ms=self.camera_max_age_ms)
                except (ConnectionError, TimeoutError, RuntimeError) as exc:
                    self.last_error = str(exc)
                    continue
                frame_copy = self._clone_frame(frame)
                with self.lock:
                    self.latest_frames[camera_name] = frame_copy
                    self.latest_timestamps[camera_name] = time.monotonic()
                    self.last_error = ''
                self.preview_publisher.publish(camera_name, frame_copy)
            elapsed = time.perf_counter() - loop_start
            precise_sleep(max(self.loop_interval_s - elapsed, 0.0))

    def start(self) -> None:
        if self.worker is not None and self.worker.is_alive():
            return
        self.stop_event.clear()
        self.worker = threading.Thread(target=self._loop, name='xr-record-camera-stream', daemon=True)
        self.worker.start()

    def get_latest_frame(self, camera_name: str, timeout_s: float = 2.0):
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            with self.lock:
                frame = self.latest_frames.get(camera_name)
                if frame is not None:
                    return self._clone_frame(frame)
            precise_sleep(0.02)
        detail = f': {self.last_error}' if self.last_error else ''
        raise RuntimeError(f'camera stream has no frame for {camera_name}{detail}')

    def stop(self) -> None:
        self.stop_event.set()
        if self.worker is not None and self.worker.is_alive():
            self.worker.join(timeout=1.5)
        self.worker = None
        with self.lock:
            self.latest_frames = {}
            self.latest_timestamps = {}
        self.last_error = ''


class XRSharedPreviewCameraStream:
    def __init__(self, *, camera_names: list[str], max_age_ms: int) -> None:
        shared_root = os.environ.get('XR_RECORD_SHARED_CAMERA_ROOT')
        self.root = Path(shared_root) if shared_root else RECORD_PREVIEW_ROOT
        self.status_path = self.root / 'status.json'
        self.camera_names = camera_names
        self.max_age_ms = max_age_ms

    def _read_status(self) -> dict[str, object]:
        try:
            return json.loads(self.status_path.read_text(encoding='utf-8'))
        except (FileNotFoundError, OSError, ValueError, TypeError):
            return {'active': False, 'roles': {}}

    def _resolve_entry(self, camera_name: str) -> dict[str, object] | None:
        status = self._read_status()
        if not bool(status.get('active')):
            return None
        roles = status.get('roles')
        if not isinstance(roles, dict):
            return None
        entry = roles.get(camera_name)
        if isinstance(entry, dict) and bool(entry.get('active', True)):
            return entry
        return None

    def start(self) -> None:
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            ready = True
            for camera_name in self.camera_names:
                entry = self._resolve_entry(camera_name)
                if not entry or not str(entry.get('image_path') or ''):
                    ready = False
                    break
            if ready:
                return
            precise_sleep(0.05)
        raise RuntimeError(f'shared camera stream is not ready for {", ".join(self.camera_names)}')

    def get_latest_frame(self, camera_name: str, timeout_s: float = 2.0):
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            entry = self._resolve_entry(camera_name)
            if entry is None:
                precise_sleep(0.02)
                continue
            image_path_text = str(entry.get('image_path') or '')
            if not image_path_text:
                precise_sleep(0.02)
                continue
            image_path = Path(image_path_text)
            try:
                stat = image_path.stat()
            except FileNotFoundError:
                precise_sleep(0.02)
                continue
            age_ms = (time.time() - stat.st_mtime) * 1e3
            if age_ms > self.max_age_ms:
                precise_sleep(0.02)
                continue
            try:
                frame_bytes = image_path.read_bytes()
            except OSError:
                precise_sleep(0.02)
                continue
            if not frame_bytes:
                precise_sleep(0.02)
                continue
            frame_bgr = cv2.imdecode(np.frombuffer(frame_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
            if frame_bgr is None:
                precise_sleep(0.02)
                continue
            return cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        raise RuntimeError(f'shared camera stream has no fresh frame for {camera_name}')

    def stop(self) -> None:
        return


def write_dataset_runtime_meta(dataset_path: Path, *, dataset_repo_id: str, task: str, task_class: str, record_mode: str) -> None:
    meta_dir = dataset_path / 'meta'
    meta_dir.mkdir(parents=True, exist_ok=True)
    meta_path = meta_dir / 'xr_workflow.json'
    payload = {
        'dataset_repo_id': dataset_repo_id,
        'task_label': task,
        'task_class': task_class,
        'record_mode': record_mode,
    }
    meta_path.write_text(json.dumps(payload, ensure_ascii=True, indent=2) + '\n', encoding='utf-8')


def record_episode(
    *,
    teleop: SOLeader,
    robot: SOFollower,
    dataset: LeRobotDataset,
    fps: int,
    duration_s: float,
    task: str,
    read_retries: int,
    write_retries: int,
    stop_monitor,
    record_control: XRRecordControl,
    episode_idx: int,
    recorded_episodes: int,
    camera_names: list[str],
    camera_stream,
) -> tuple[int, str]:
    control_interval = 1.0 / fps
    start_t = time.perf_counter()
    dropped_frames = 0
    saved_frames = 0
    consecutive_errors = 0
    auto_stop_enabled = duration_s > 0

    while True:
        if auto_stop_enabled and time.perf_counter() - start_t >= duration_s:
            print(f'[XR] Episode reached max duration: {duration_s:.1f}s')
            return saved_frames, 'save'
        loop_start = time.perf_counter()

        try:
            obs_pos = robot.bus.sync_read('Present_Position', num_retry=read_retries)
            obs = {f'{motor}.pos': val for motor, val in obs_pos.items()}
            for camera_name in camera_names:
                obs[camera_name] = camera_stream.get_latest_frame(camera_name)
            observation_frame = build_dataset_frame(dataset.features, obs, prefix=OBS_STR)

            action_pos = teleop.bus.sync_read('Present_Position', num_retry=read_retries)
            action = {f'{motor}.pos': val for motor, val in action_pos.items()}
            robot.bus.sync_write('Goal_Position', action_pos, num_retry=write_retries)
            action_frame = build_dataset_frame(dataset.features, action, prefix=ACTION)
        except (ConnectionError, TimeoutError, RuntimeError) as exc:
            dropped_frames += 1
            consecutive_errors += 1
            print(f'[warn] transient record error, dropped frame {dropped_frames}: {exc}')
            if consecutive_errors >= MAX_CONSECUTIVE_RECORD_ERRORS:
                reason = (
                    f'第 {episode_idx + 1}/{record_control.num_episodes} 集连续出现 {consecutive_errors} 次设备/相机异常，'
                    '当前集已暂停。'
                )
                resolution = record_control.wait_for_interruption_resolution(
                    episode_idx=episode_idx,
                    recorded_episodes=recorded_episodes,
                    saved_frames=saved_frames,
                    reason=reason,
                )
                return saved_frames, resolution
            precise_sleep(0.02)
            continue

        frame = {**observation_frame, **action_frame, 'task': task}
        dataset.add_frame(frame)
        saved_frames += 1
        consecutive_errors = 0

        action = stop_monitor.poll_action()
        if action == 'discard':
            print('[XR] Episode discard requested. Dropping current episode buffer...')
            return saved_frames, 'discard'
        if action == 'save':
            print('[XR] Episode save requested. Finishing current episode...')
            return saved_frames, 'save'

        dt_s = time.perf_counter() - loop_start
        precise_sleep(max(control_interval - dt_s, 0.0))

    return saved_frames, 'save'


def main() -> int:
    args = parse_args()
    shared_camera_mode = USE_SHARED_CAMERA_STREAM
    if shared_camera_mode:
        camera_feature_shapes, camera_max_age_ms = build_shared_camera_feature_shapes(args)
        cameras: dict[str, OpenCVCameraConfig] = {}
    else:
        cameras, camera_max_age_ms = build_cameras(args)
        camera_feature_shapes = {name: (config.height, config.width, 3) for name, config in cameras.items()}
    dataset_path = Path(args.dataset_root) / args.dataset_repo_id
    if dataset_path.exists():
        raise FileExistsError(
            f'Dataset target already exists: {dataset_path}. '
            'Set a new DATASET_REPO_ID or remove the old dataset directory first.'
        )

    teleop = SOLeader(SOLeaderTeleopConfig(port=args.leader_port, id=args.leader_id))
    robot = SOFollower(
        SOFollowerRobotConfig(
            port=args.follower_port,
            id=args.follower_id,
            configure_on_connect=False,
            cameras=cameras,
        )
    )
    dataset_features = combine_feature_dicts(
        hw_to_dataset_features(robot.action_features, ACTION),
        hw_to_dataset_features(robot.observation_features, OBS_STR, use_video=False),
        hw_to_dataset_features(camera_feature_shapes, OBS_STR, use_video=True),
    )
    dataset = LeRobotDataset.create(
        repo_id=args.dataset_repo_id,
        fps=args.fps,
        root=dataset_path,
        robot_type=robot.name,
        features=dataset_features,
        use_videos=True,
    )
    write_dataset_runtime_meta(
        dataset_path,
        dataset_repo_id=args.dataset_repo_id,
        task=args.task,
        task_class=args.task_class,
        record_mode=args.record_mode,
    )
    record_control = XRRecordControl(
        num_episodes=args.num_episodes,
        episode_time_s=args.episode_time_s,
        dataset_repo_id=args.dataset_repo_id,
        record_mode=args.record_mode,
    )
    camera_names = list(camera_feature_shapes)
    preview_publisher = XRRecordPreviewPublisher() if not shared_camera_mode else None
    if shared_camera_mode:
        camera_stream = XRSharedPreviewCameraStream(camera_names=camera_names, max_age_ms=camera_max_age_ms)
    else:
        camera_stream = XRRecordCameraStream(
            robot=robot,
            preview_publisher=preview_publisher,
            camera_max_age_ms=camera_max_age_ms,
            target_fps=max(args.fps, int(RECORD_PREVIEW_MAX_FPS)),
        )
    recorded_episodes = 0

    print('Connecting teleoperator with local-only calibration...')
    teleop.connect(calibrate=False)
    print(
        f'Connecting follower + {len(camera_names)} camera(s) with '
        f'{"shared-stream" if shared_camera_mode else "local-only"} recording mode...'
    )
    with maybe_relax_camera_fps_validation(args.force_camera_fps):
        robot.connect(calibrate=False)
    if cameras:
        log_connected_camera_profiles(robot)
    elif shared_camera_mode:
        print(f'[XR] Using shared camera stream for: {", ".join(camera_names)}')
    if preview_publisher is not None:
        preview_publisher.start(robot, args.record_mode)
    camera_stream.start()
    if args.episode_time_s > 0:
        print(f'Per-episode max duration: {args.episode_time_s:.1f}s (0 means manual stop only)')
    else:
        print('Per-episode max duration disabled. Use "保存当前" or "废弃当前" to finish each episode.')
    if args.force_camera_fps:
        print('Camera FPS is forced to the configured value.')
    else:
        print('Camera FPS is not forced. The device default stream profile will be used.')

    try:
        while recorded_episodes < args.num_episodes:
            episode_idx = recorded_episodes
            record_control.wait_for_episode_start(episode_idx, recorded_episodes)
            stop_monitor = record_control.start_monitor(episode_idx, recorded_episodes)
            try:
                saved_frames, episode_result = record_episode(
                    teleop=teleop,
                    robot=robot,
                    dataset=dataset,
                    fps=args.fps,
                    duration_s=args.episode_time_s,
                    task=args.task,
                    read_retries=args.read_retries,
                    write_retries=args.write_retries,
                    stop_monitor=stop_monitor,
                    record_control=record_control,
                    episode_idx=episode_idx,
                    recorded_episodes=recorded_episodes,
                    camera_names=camera_names,
                    camera_stream=camera_stream,
                )
            finally:
                stop_monitor.close()

            if episode_result == 'discard' or saved_frames <= 0 or not dataset.has_pending_frames():
                record_control.mark_discarding(episode_idx, recorded_episodes)
                dataset.clear_episode_buffer()
                discard_reason = (
                    f'第 {episode_idx + 1}/{args.num_episodes} 集已废弃。'
                    if saved_frames > 0
                    else f'第 {episode_idx + 1}/{args.num_episodes} 集未采到有效帧，已废弃。'
                )
                record_control.mark_discarded(episode_idx, recorded_episodes, reason=discard_reason)
                print(f'[warn] {discard_reason}')
                continue

            record_control.mark_saving(episode_idx, recorded_episodes)
            dataset.save_episode()
            recorded_episodes += 1
            record_control.mark_saved(episode_idx, recorded_episodes)
            print(f'Saved episode {recorded_episodes}/{args.num_episodes}')
    finally:
        if dataset.has_pending_frames():
            dataset.clear_episode_buffer()
        dataset.finalize()
        camera_stream.stop()
        if preview_publisher is not None:
            preview_publisher.stop()
        if robot.is_connected:
            robot.disconnect()
        if teleop.is_connected:
            teleop.disconnect()

    record_control.finalize(
        recorded_episodes=recorded_episodes,
        phase='completed',
        message=f'录制完成，已保存 {recorded_episodes}/{args.num_episodes} 集。',
    )
    print(f'Dataset saved under path: {dataset_path}')
    print(f'Dataset repo_id: {args.dataset_repo_id}')
    print(f'Camera keys: {", ".join(f"observation.images.{name}" for name in camera_names)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
