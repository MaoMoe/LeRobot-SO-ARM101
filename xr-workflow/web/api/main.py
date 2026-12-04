from __future__ import annotations

import asyncio
import contextlib
import glob
import json
import os
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from select import select
from typing import Iterator

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

WORKFLOW_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = Path(__file__).resolve().parents[3]
RAW_DEVICE_PROFILE_ID = os.environ.get('XR_DEVICE_PROFILE_ID') or 'xr_so101'
DEFAULT_DEVICE_PROFILE_ID = 'xr_so101' if RAW_DEVICE_PROFILE_ID == 'so101_xr' else RAW_DEVICE_PROFILE_ID
RUNTIME_ROOT = WORKFLOW_ROOT / 'runtime' / 'console'
LOG_ROOT = RUNTIME_ROOT / 'logs'
DB_PATH = RUNTIME_ROOT / 'xr_console.sqlite3'
DEVICE_ENV_FILE = PROJECT_ROOT / '.runtime' / 'current_device_env.sh'
ENV_PATH = Path(os.environ.get('LEROBOT_ENV_PREFIX') or PROJECT_ROOT / 'env')
DATA_ROOT = Path(os.environ.get('LEROBOT_DATA_ROOT') or PROJECT_ROOT / 'data' / DEFAULT_DEVICE_PROFILE_ID)
OUTPUT_ROOT = Path(os.environ.get('LEROBOT_OUTPUT_ROOT') or PROJECT_ROOT / 'outputs' / DEFAULT_DEVICE_PROFILE_ID)
RECORD_CONTROL_ROOT = RUNTIME_ROOT / 'record-controls'
RECORD_PREVIEW_ROOT = RUNTIME_ROOT / 'record-preview'
RECORD_PREVIEW_STATUS_FILE = RECORD_PREVIEW_ROOT / 'status.json'
RUNTIME_PROBE_CACHE: dict[str, object] = {
    'python_version': None,
    'cuda_checked_at': 0.0,
    'cuda_available': False,
    'gpu_name': None,
}
TELEOP_PREVIEW_ROOT = RUNTIME_ROOT / 'teleop-preview'
TELEOP_PREVIEW_STATUS_FILE = TELEOP_PREVIEW_ROOT / 'status.json'
EXECUTE_PREVIEW_ROOT = RUNTIME_ROOT / 'execute-preview'
EXECUTE_PREVIEW_STATUS_FILE = EXECUTE_PREVIEW_ROOT / 'status.json'
RESTART_SCRIPT = WORKFLOW_ROOT / 'restart.sh'
RESTART_TRIGGER_LOG = RUNTIME_ROOT / 'restart-trigger.log'
PROJECT_CALIBRATION_ROOT = WORKFLOW_ROOT / 'config' / 'calibration'
PROJECT_ROBOT_CALIBRATION_DIR = PROJECT_CALIBRATION_ROOT / 'robots' / 'so_follower'
PROJECT_TELEOP_CALIBRATION_DIR = PROJECT_CALIBRATION_ROOT / 'teleoperators' / 'so_leader'
DEFAULT_CALIBRATION_ROOT = Path(
    os.environ.get('HF_LEROBOT_CALIBRATION', str(Path.home() / '.cache' / 'huggingface' / 'lerobot' / 'calibration'))
).expanduser()
DEFAULT_ROBOT_CALIBRATION_DIR = DEFAULT_CALIBRATION_ROOT / 'robots' / 'so_follower'
DEFAULT_TELEOP_CALIBRATION_DIR = DEFAULT_CALIBRATION_ROOT / 'teleoperators' / 'so_leader'
JOB_LOG_RETENTION_DAYS: dict[str, int] = {
    'succeeded': 7,
    'stopped': 7,
    'failed': 14,
}
JOB_ROW_RETENTION_DAYS = 30
MAX_FINISHED_JOB_ROWS = 200
RECORD_CONTROL_RETENTION_DAYS = 7
XR_DATASET_META_NAME = 'xr_workflow.json'
XR_MODEL_META_NAME = 'xr_workflow.json'


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    cleanup_runtime_history()
    yield


app = FastAPI(title='XR SO101 Console API', version='0.1.0', lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_methods=['*'], allow_headers=['*'])


class CameraConfig(BaseModel):
    camera_type: str = 'none'
    camera_name: str = 'wrist'
    camera_index_or_path: str | None = None
    camera_physical_path: str | None = None
    camera_width: int = 640
    camera_height: int = 480
    camera_fps: float = 30.0
    camera_max_age_ms: int = 500


class DeviceConfig(BaseModel):
    leader_port: str | None = None
    follower_port: str | None = None
    wrist_camera: CameraConfig = CameraConfig(camera_type='none', camera_name='wrist')
    external_camera: CameraConfig = CameraConfig(camera_type='none', camera_name='external')
    camera_type: str | None = None
    camera_name: str | None = None
    camera_index_or_path: str | None = None
    camera_physical_path: str | None = None
    camera_width: int | None = None
    camera_height: int | None = None
    camera_fps: float | None = None


class RecordRequest(BaseModel):
    record_mode: str = 'wrist'
    task_class: str = 'pick_and_place'
    task_label: str = 'pick and place'
    dataset_repo_id: str = 'local/s01_wrist_rgb'
    num_episodes: int = 30
    episode_time_s: int = 0
    fps: int = 15
    force_camera_fps: bool = False


class TrainRequest(BaseModel):
    task_class: str = 'pick_and_place'
    dataset_repo_id: str = 'local/s01_wrist_rgb'
    policy_repo_id: str = ''
    output_dir: str = ''
    batch_size: int = 8
    steps: int = 50000
    policy_device: str = 'cuda'


class ExecuteRequest(BaseModel):
    task: str = ''
    duration_s: int = 30
    fps: int = 30
    policy_device: str = 'cuda'


class CreateTaskRequest(BaseModel):
    name: str
    slug: str
    description: str = ''


class UpdateTaskRequest(BaseModel):
    name: str
    description: str = ''


class DetectRequest(BaseModel):
    duration: float = 1.5
    ready_delay: float = 2.0


class SyncRequest(BaseModel):
    target: str
    direction: str


class CameraAssignRequest(BaseModel):
    role: str
    camera_index_or_path: str
    camera_type: str = 'opencv'


class PreviewRequest(BaseModel):
    role: str = 'auto'
    camera_index_or_path: str | None = None


@dataclass
class RunningJob:
    id: str
    kind: str
    title: str
    process: subprocess.Popen[str]
    log_path: Path
    pid: int
    status: str = 'running'
    exit_code: int | None = None
    stop_requested: bool = False
    lines: deque[str] = field(default_factory=lambda: deque(maxlen=4000))
    lock: threading.Lock = field(default_factory=threading.Lock)


def utc_now() -> str:
    return datetime.utcnow().isoformat(timespec='seconds') + 'Z'


def ensure_runtime_dirs() -> None:
    RUNTIME_ROOT.mkdir(parents=True, exist_ok=True)
    LOG_ROOT.mkdir(parents=True, exist_ok=True)
    RECORD_CONTROL_ROOT.mkdir(parents=True, exist_ok=True)
    RECORD_PREVIEW_ROOT.mkdir(parents=True, exist_ok=True)
    TELEOP_PREVIEW_ROOT.mkdir(parents=True, exist_ok=True)
    EXECUTE_PREVIEW_ROOT.mkdir(parents=True, exist_ok=True)
    PROJECT_ROBOT_CALIBRATION_DIR.mkdir(parents=True, exist_ok=True)
    PROJECT_TELEOP_CALIBRATION_DIR.mkdir(parents=True, exist_ok=True)
    DEVICE_ENV_FILE.parent.mkdir(parents=True, exist_ok=True)


def db() -> sqlite3.Connection:
    ensure_runtime_dirs()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with db() as conn:
        conn.executescript(
            '''
            CREATE TABLE IF NOT EXISTS task_classes (
              id TEXT PRIMARY KEY,
              name TEXT NOT NULL,
              slug TEXT NOT NULL UNIQUE,
              description TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS job_runs (
              id TEXT PRIMARY KEY,
              kind TEXT NOT NULL,
              title TEXT NOT NULL,
              status TEXT NOT NULL,
              pid INTEGER,
              exit_code INTEGER,
              log_path TEXT NOT NULL,
              started_at TEXT NOT NULL,
              ended_at TEXT
            );
            CREATE TABLE IF NOT EXISTS model_pins (
              task_class TEXT PRIMARY KEY,
              model_id TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            '''
        )
        columns = {row['name'] for row in conn.execute("PRAGMA table_info(job_runs)").fetchall()}
        if 'pid' not in columns:
            conn.execute('ALTER TABLE job_runs ADD COLUMN pid INTEGER')
        for slug, name, description in [
            ('pick_and_place', 'Pick And Place', '基础抓取放置流程'),
            ('sorting', 'Sorting', '按类别进行物体分拣'),
        ]:
            conn.execute(
                '''
                INSERT INTO task_classes (id, name, slug, description, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET name=excluded.name, description=excluded.description
                ''',
                (slug, name, slug, description, utc_now()),
            )
        conn.commit()


def parse_utc_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace('Z', ''))
    except ValueError:
        return None


def cleanup_runtime_history() -> None:
    ensure_runtime_dirs()
    now = datetime.utcnow()
    with db() as conn:
        finished_rows = conn.execute(
            '''
            SELECT id, status, log_path, started_at, ended_at
            FROM job_runs
            WHERE status NOT IN ('running', 'stopping')
            ORDER BY COALESCE(ended_at, started_at) DESC
            '''
        ).fetchall()
        active_record_job_ids = {
            str(row['id'])
            for row in conn.execute(
                "SELECT id FROM job_runs WHERE kind = 'record' AND status IN ('running', 'stopping')"
            ).fetchall()
        }
        referenced_logs = {
            str(row['log_path'])
            for row in conn.execute('SELECT log_path FROM job_runs').fetchall()
            if row['log_path']
        }

        finished_kept = 0
        row_ids_to_delete: list[str] = []
        log_paths_to_delete: set[str] = set()
        for row in finished_rows:
            timestamp = parse_utc_timestamp(str(row['ended_at'] or row['started_at'] or ''))
            age = now - timestamp if timestamp else timedelta(0)
            status = str(row['status'] or '')
            log_path = str(row['log_path'] or '')

            if age > timedelta(days=JOB_ROW_RETENTION_DAYS) or finished_kept >= MAX_FINISHED_JOB_ROWS:
                row_ids_to_delete.append(str(row['id']))
                if log_path:
                    log_paths_to_delete.add(log_path)
                continue

            finished_kept += 1
            log_keep_days = JOB_LOG_RETENTION_DAYS.get(status)
            if log_keep_days is not None and age > timedelta(days=log_keep_days) and log_path:
                log_paths_to_delete.add(log_path)

        if row_ids_to_delete:
            conn.executemany('DELETE FROM job_runs WHERE id = ?', [(job_id,) for job_id in row_ids_to_delete])
            conn.commit()

    for log_path_text in log_paths_to_delete:
        try:
            Path(log_path_text).unlink(missing_ok=True)
        except OSError:
            pass

    for path in LOG_ROOT.glob('*.log'):
        if str(path) in referenced_logs:
            continue
        timestamp = datetime.utcfromtimestamp(path.stat().st_mtime)
        if now - timestamp > timedelta(days=1):
            try:
                path.unlink()
            except OSError:
                pass

    for control_dir in RECORD_CONTROL_ROOT.iterdir():
        if not control_dir.is_dir():
            continue
        if control_dir.name in active_record_job_ids:
            continue
        timestamp = datetime.utcfromtimestamp(control_dir.stat().st_mtime)
        if now - timestamp > timedelta(days=RECORD_CONTROL_RETENTION_DAYS):
            shutil.rmtree(control_dir, ignore_errors=True)


def clear_finished_job_history() -> dict[str, int]:
    ensure_runtime_dirs()
    with db() as conn:
        rows = conn.execute(
            '''
            SELECT id, log_path
            FROM job_runs
            WHERE status NOT IN ('running', 'stopping')
            '''
        ).fetchall()
        if not rows:
            return {'deleted_rows': 0, 'deleted_logs': 0}

        row_ids = [str(row['id']) for row in rows]
        candidate_log_paths = {
            str(row['log_path'])
            for row in rows
            if row['log_path']
        }
        conn.executemany('DELETE FROM job_runs WHERE id = ?', [(job_id,) for job_id in row_ids])
        conn.commit()
        referenced_logs = {
            str(row['log_path'])
            for row in conn.execute('SELECT log_path FROM job_runs').fetchall()
            if row['log_path']
        }

    deleted_logs = 0
    for log_path_text in candidate_log_paths:
        if log_path_text in referenced_logs:
            continue
        try:
            Path(log_path_text).unlink(missing_ok=True)
            deleted_logs += 1
        except OSError:
            pass

    return {'deleted_rows': len(row_ids), 'deleted_logs': deleted_logs}


def parse_env_text(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line = line[7:].strip()
        if '=' not in line:
            continue
        key, value = line.split('=', 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def parse_int_env(value: str | None, default: int) -> int:
    try:
        return int(float(value)) if value not in (None, '') else default
    except (TypeError, ValueError):
        return default


def parse_float_env(value: str | None, default: float) -> float:
    try:
        return float(value) if value not in (None, '') else default
    except (TypeError, ValueError):
        return default


def camera_enabled(camera: CameraConfig | None) -> bool:
    return bool(camera and camera.camera_type != 'none' and camera.camera_index_or_path)


def build_camera_config(
    data: dict[str, str],
    *,
    prefix: str,
    default_name: str,
    legacy_camera_name: str | None = None,
) -> CameraConfig:
    legacy_name = (legacy_camera_name or '').strip().lower()
    use_legacy = prefix == 'WRIST_CAMERA' and legacy_name in {'', 'wrist'}
    if prefix == 'EXTERNAL_CAMERA' and legacy_name in {'external', 'fixed'}:
        use_legacy = True

    def env_value(name: str, default: str | None = None) -> str | None:
        prefixed = data.get(f'{prefix}_{name}')
        if prefixed not in (None, ''):
            return prefixed
        if use_legacy:
            legacy = data.get(f'CAMERA_{name}')
            if legacy not in (None, ''):
                return legacy
        return default

    return CameraConfig(
        camera_type=env_value('TYPE', 'none') or 'none',
        camera_name=env_value('NAME', default_name) or default_name,
        camera_index_or_path=env_value('INDEX_OR_PATH') or None,
        camera_physical_path=env_value('PHYSICAL_PATH') or None,
        camera_width=parse_int_env(env_value('WIDTH'), 640),
        camera_height=parse_int_env(env_value('HEIGHT'), 480),
        camera_fps=parse_float_env(env_value('FPS'), 30.0),
        camera_max_age_ms=parse_int_env(env_value('MAX_AGE_MS'), 500),
    )


def preferred_camera(runtime: DeviceConfig) -> CameraConfig:
    if camera_enabled(runtime.wrist_camera):
        return runtime.wrist_camera
    if camera_enabled(runtime.external_camera):
        return runtime.external_camera
    return runtime.wrist_camera


def camera_for_role(runtime: DeviceConfig, role: str) -> CameraConfig:
    if role == 'wrist':
        return runtime.wrist_camera
    if role in {'external', 'fixed'}:
        return runtime.external_camera
    if role == 'auto':
        return preferred_camera(runtime)
    raise HTTPException(status_code=400, detail=f'unsupported camera role: {role}')


def pick_primary_device_for_physical_path(physical_path: str) -> str | None:
    matches = []
    for device in list_video_devices():
        meta = video_device_meta(device)
        if str(meta['physical_path']) == physical_path:
            matches.append(meta)
    if not matches:
        return None
    matches.sort(key=lambda item: (int(item['index']), str(item['device'])))
    return str(matches[0]['device'])


def list_devices_for_physical_path(physical_path: str) -> list[str]:
    matches = []
    for device in list_video_devices():
        meta = video_device_meta(device)
        if str(meta['physical_path']) == physical_path:
            matches.append(meta)
    matches.sort(key=lambda item: (int(item['index']), str(item['device'])))
    return [str(item['device']) for item in matches]


def normalize_camera_binding(camera: CameraConfig) -> tuple[CameraConfig, bool]:
    if camera.camera_type == 'none':
        return camera, False

    updated = camera.model_copy(deep=True)
    changed = False
    current_path = str(updated.camera_index_or_path or '').strip()
    current_physical_path = str(updated.camera_physical_path or '').strip()
    available_devices = set(list_video_devices())

    if current_path and current_path in available_devices:
        meta = video_device_meta(current_path)
        detected_physical_path = str(meta['physical_path'])
        if current_physical_path and detected_physical_path != current_physical_path:
            rebound_path = pick_primary_device_for_physical_path(current_physical_path)
            if rebound_path and rebound_path != current_path:
                updated.camera_index_or_path = rebound_path
                changed = True
            elif current_path:
                updated.camera_index_or_path = None
                changed = True
            return updated, changed
        if current_physical_path != detected_physical_path:
            updated.camera_physical_path = detected_physical_path
            changed = True
        return updated, changed

    if current_physical_path:
        rebound_path = pick_primary_device_for_physical_path(current_physical_path)
        if rebound_path and rebound_path != current_path:
            updated.camera_index_or_path = rebound_path
            changed = True
        return updated, changed

    return updated, changed


def sync_runtime_camera_bindings(runtime: DeviceConfig) -> tuple[DeviceConfig, bool]:
    updated = runtime.model_copy(deep=True)
    changed = False
    updated.wrist_camera, wrist_changed = normalize_camera_binding(updated.wrist_camera)
    updated.external_camera, external_changed = normalize_camera_binding(updated.external_camera)
    changed = wrist_changed or external_changed
    return updated, changed


def read_runtime_env() -> DeviceConfig:
    if not DEVICE_ENV_FILE.exists():
        return DeviceConfig()
    data = parse_env_text(DEVICE_ENV_FILE.read_text(encoding='utf-8'))
    wrist_camera = build_camera_config(data, prefix='WRIST_CAMERA', default_name='wrist', legacy_camera_name=data.get('CAMERA_NAME'))
    external_camera = build_camera_config(data, prefix='EXTERNAL_CAMERA', default_name='external', legacy_camera_name=data.get('CAMERA_NAME'))
    runtime = DeviceConfig(
        leader_port=data.get('LEADER_PORT') or None,
        follower_port=data.get('FOLLOWER_PORT') or None,
        wrist_camera=wrist_camera,
        external_camera=external_camera,
    )
    runtime, changed = sync_runtime_camera_bindings(runtime)
    if changed:
        write_runtime_env(runtime)
    active_camera = runtime.wrist_camera if camera_enabled(runtime.wrist_camera) else runtime.external_camera
    return DeviceConfig(
        leader_port=runtime.leader_port,
        follower_port=runtime.follower_port,
        wrist_camera=runtime.wrist_camera,
        external_camera=runtime.external_camera,
        camera_type=active_camera.camera_type,
        camera_name=active_camera.camera_name,
        camera_index_or_path=active_camera.camera_index_or_path,
        camera_physical_path=active_camera.camera_physical_path,
        camera_width=active_camera.camera_width,
        camera_height=active_camera.camera_height,
        camera_fps=active_camera.camera_fps,
    )


def write_runtime_env(config: DeviceConfig) -> None:
    ensure_runtime_dirs()
    preferred = preferred_camera(config)
    lines = [
        '# Auto-generated by XR Console',
        f'export LEADER_PORT={shlex.quote(config.leader_port or "")}',
        f'export FOLLOWER_PORT={shlex.quote(config.follower_port or "")}',
        f'export WRIST_CAMERA_TYPE={shlex.quote(config.wrist_camera.camera_type)}',
        f'export WRIST_CAMERA_NAME={shlex.quote(config.wrist_camera.camera_name)}',
        f'export WRIST_CAMERA_INDEX_OR_PATH={shlex.quote(config.wrist_camera.camera_index_or_path or "")}',
        f'export WRIST_CAMERA_PHYSICAL_PATH={shlex.quote(config.wrist_camera.camera_physical_path or "")}',
        f'export WRIST_CAMERA_WIDTH={config.wrist_camera.camera_width}',
        f'export WRIST_CAMERA_HEIGHT={config.wrist_camera.camera_height}',
        f'export WRIST_CAMERA_FPS={config.wrist_camera.camera_fps}',
        f'export WRIST_CAMERA_MAX_AGE_MS={config.wrist_camera.camera_max_age_ms}',
        f'export EXTERNAL_CAMERA_TYPE={shlex.quote(config.external_camera.camera_type)}',
        f'export EXTERNAL_CAMERA_NAME={shlex.quote(config.external_camera.camera_name)}',
        f'export EXTERNAL_CAMERA_INDEX_OR_PATH={shlex.quote(config.external_camera.camera_index_or_path or "")}',
        f'export EXTERNAL_CAMERA_PHYSICAL_PATH={shlex.quote(config.external_camera.camera_physical_path or "")}',
        f'export EXTERNAL_CAMERA_WIDTH={config.external_camera.camera_width}',
        f'export EXTERNAL_CAMERA_HEIGHT={config.external_camera.camera_height}',
        f'export EXTERNAL_CAMERA_FPS={config.external_camera.camera_fps}',
        f'export EXTERNAL_CAMERA_MAX_AGE_MS={config.external_camera.camera_max_age_ms}',
        f'export CAMERA_TYPE={shlex.quote(preferred.camera_type)}',
        f'export CAMERA_NAME={shlex.quote(preferred.camera_name)}',
        f'export CAMERA_INDEX_OR_PATH={shlex.quote(preferred.camera_index_or_path or "")}',
        f'export CAMERA_PHYSICAL_PATH={shlex.quote(preferred.camera_physical_path or "")}',
        f'export CAMERA_WIDTH={preferred.camera_width}',
        f'export CAMERA_HEIGHT={preferred.camera_height}',
        f'export CAMERA_FPS={preferred.camera_fps}',
        f'export CAMERA_MAX_AGE_MS={preferred.camera_max_age_ms}',
        f'export RUNTIME_ENV_FILE={shlex.quote(str(DEVICE_ENV_FILE))}',
        '',
    ]
    DEVICE_ENV_FILE.write_text('\n'.join(lines), encoding='utf-8')


def merge_runtime_config(current: DeviceConfig, incoming: DeviceConfig) -> DeviceConfig:
    merged = current.model_copy(deep=True)
    provided = incoming.model_fields_set
    if 'leader_port' in provided:
        merged.leader_port = incoming.leader_port
    if 'follower_port' in provided:
        merged.follower_port = incoming.follower_port
    if 'wrist_camera' in provided:
        merged.wrist_camera = incoming.wrist_camera
    if 'external_camera' in provided:
        merged.external_camera = incoming.external_camera

    legacy_camera_fields = {
        'camera_type',
        'camera_name',
        'camera_index_or_path',
        'camera_physical_path',
        'camera_width',
        'camera_height',
        'camera_fps',
    }
    if legacy_camera_fields & provided and 'wrist_camera' not in provided and 'external_camera' not in provided:
        target_role = incoming.camera_name if incoming.camera_name in {'wrist', 'external'} else preferred_camera(merged).camera_name
        target_attr = 'external_camera' if target_role == 'external' else 'wrist_camera'
        target_camera = getattr(merged, target_attr).model_copy(deep=True)
        if 'camera_type' in provided:
            target_camera.camera_type = incoming.camera_type or 'none'
        if 'camera_name' in provided and incoming.camera_name:
            target_camera.camera_name = incoming.camera_name
        if 'camera_index_or_path' in provided:
            target_camera.camera_index_or_path = incoming.camera_index_or_path
        if 'camera_physical_path' in provided:
            target_camera.camera_physical_path = incoming.camera_physical_path
        if 'camera_width' in provided and incoming.camera_width is not None:
            target_camera.camera_width = incoming.camera_width
        if 'camera_height' in provided and incoming.camera_height is not None:
            target_camera.camera_height = incoming.camera_height
        if 'camera_fps' in provided and incoming.camera_fps is not None:
            target_camera.camera_fps = incoming.camera_fps
        setattr(merged, target_attr, target_camera)

    return merged


def python_bin() -> str:
    candidate = ENV_PATH / 'bin' / 'python'
    return str(candidate if candidate.exists() else sys.executable)


def copy_calibration_files_if_missing(source_dir: Path, target_dir: Path) -> list[str]:
    copied: list[str] = []
    if not source_dir.exists():
        return copied
    target_dir.mkdir(parents=True, exist_ok=True)
    for source_file in sorted(source_dir.glob('*.json')):
        target_file = target_dir / source_file.name
        if target_file.exists():
            continue
        shutil.copy2(source_file, target_file)
        copied.append(str(target_file))
    return copied


def sync_managed_calibration_files() -> dict[str, list[str]]:
    ensure_runtime_dirs()
    project_seeded = [
        *copy_calibration_files_if_missing(DEFAULT_TELEOP_CALIBRATION_DIR, PROJECT_TELEOP_CALIBRATION_DIR),
        *copy_calibration_files_if_missing(DEFAULT_ROBOT_CALIBRATION_DIR, PROJECT_ROBOT_CALIBRATION_DIR),
    ]
    default_restored = [
        *copy_calibration_files_if_missing(PROJECT_TELEOP_CALIBRATION_DIR, DEFAULT_TELEOP_CALIBRATION_DIR),
        *copy_calibration_files_if_missing(PROJECT_ROBOT_CALIBRATION_DIR, DEFAULT_ROBOT_CALIBRATION_DIR),
    ]
    return {
        'project_seeded': project_seeded,
        'default_restored': default_restored,
    }


def shell_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault('XR_DEVICE_PROFILE_ID', DEFAULT_DEVICE_PROFILE_ID)
    env.setdefault('LEROBOT_ENV_PREFIX', str(ENV_PATH))
    env.setdefault('LEROBOT_DATA_ROOT', str(DATA_ROOT))
    env.setdefault('LEROBOT_OUTPUT_ROOT', str(OUTPUT_ROOT))
    env.setdefault('PYTHONUNBUFFERED', '1')
    if extra:
        env.update(extra)
    return env


def probe_python_version() -> str:
    cached = str(RUNTIME_PROBE_CACHE.get('python_version') or '').strip()
    if cached:
        return cached
    proc = subprocess.run([python_bin(), '-c', 'import sys; print(sys.version.split()[0])'], capture_output=True, text=True, env=shell_env())
    version = (proc.stdout or '').strip() or 'unknown'
    RUNTIME_PROBE_CACHE['python_version'] = version
    return version


def probe_cuda() -> tuple[bool, str | None]:
    checked_at = float(RUNTIME_PROBE_CACHE.get('cuda_checked_at') or 0.0)
    if checked_at and (time.time() - checked_at) < 30.0:
        return bool(RUNTIME_PROBE_CACHE.get('cuda_available')), str(RUNTIME_PROBE_CACHE.get('gpu_name') or '') or None
    code = 'import json\ntry:\n import torch\n info={"cuda":bool(torch.cuda.is_available()),"name":torch.cuda.get_device_name(0) if torch.cuda.is_available() else None}\nexcept Exception:\n info={"cuda":False,"name":None}\nprint(json.dumps(info))'
    proc = subprocess.run([python_bin(), '-c', code], capture_output=True, text=True, env=shell_env())
    try:
        data = json.loads(proc.stdout or '{}')
    except json.JSONDecodeError:
        return False, None
    cuda_available = bool(data.get('cuda'))
    gpu_name = data.get('name')
    RUNTIME_PROBE_CACHE.update(
        {
            'cuda_checked_at': time.time(),
            'cuda_available': cuda_available,
            'gpu_name': gpu_name,
        }
    )
    return cuda_available, gpu_name


def list_tty_devices() -> list[str]:
    return sorted(
        set(
            glob.glob('/dev/ttyUSB*')
            + glob.glob('/dev/ttyACM*')
            + glob.glob('/dev/ttyCH341USB*')
        )
    )


def list_video_devices() -> list[str]:
    return sorted(glob.glob('/dev/video*'))


def trigger_console_restart() -> dict[str, str]:
    if not RESTART_SCRIPT.exists():
        raise HTTPException(status_code=500, detail=f'重启脚本不存在: {RESTART_SCRIPT}')
    RUNTIME_ROOT.mkdir(parents=True, exist_ok=True)
    command = f'sleep 1 && bash {shlex.quote(str(RESTART_SCRIPT))}'
    with RESTART_TRIGGER_LOG.open('a', encoding='utf-8') as log_file:
        subprocess.Popen(
            ['bash', '-lc', command],
            stdout=log_file,
            stderr=subprocess.STDOUT,
            text=True,
            env=shell_env(),
            cwd=str(WORKFLOW_ROOT),
            start_new_session=True,
        )
    return {'status': 'restarting', 'message': '已触发前后端重启，页面将在数秒后恢复。'}


def read_text_if_exists(path: Path) -> str | None:
    try:
        return path.read_text(encoding='utf-8').strip()
    except OSError:
        return None


def video_device_meta(device: str) -> dict[str, object]:
    sysfs = Path('/sys/class/video4linux') / Path(device).name
    parent = None
    if sysfs.exists():
        try:
            parent = str(sysfs.resolve().parent)
        except OSError:
            parent = None
    index_text = read_text_if_exists(sysfs / 'index') if sysfs.exists() else None
    return {
        'device': device,
        'name': read_text_if_exists(sysfs / 'name') if sysfs.exists() else None,
        'physical_path': parent or device,
        'index': int(index_text) if index_text and index_text.isdigit() else 9999,
    }


def choose_detected_ports(devices: list[str], runtime: DeviceConfig) -> tuple[str | None, str | None]:
    available = list(dict.fromkeys(devices))
    leader = runtime.leader_port if runtime.leader_port in available else None
    follower = runtime.follower_port if runtime.follower_port in available else None

    remaining = [device for device in available if device not in {leader, follower}]
    if leader is None and remaining:
        leader = remaining.pop(0)
    if follower is None and remaining:
        follower = remaining.pop(0)

    if leader == follower:
        follower = None
    return leader, follower


def parse_detected_ports(output: str) -> tuple[str | None, str | None]:
    leader_match = re.search(r"export LEADER_PORT=([^\s]+)", output)
    follower_match = re.search(r"export FOLLOWER_PORT=([^\s]+)", output)
    leader_port = leader_match.group(1) if leader_match else None
    follower_port = follower_match.group(1) if follower_match else None
    return leader_port, follower_port


def camera_capture_source(value: str) -> str | int:
    source = value.strip()
    if re.fullmatch(r'\d+', source):
        return int(source)
    return source


def role_camera_attr(role: str) -> str:
    if role == 'wrist':
        return 'wrist_camera'
    if role in {'external', 'fixed'}:
        return 'external_camera'
    raise HTTPException(status_code=400, detail=f'unsupported camera role: {role}')


def role_camera_name(role: str) -> str:
    return 'wrist' if role == 'wrist' else 'external'


def clone_camera_for_role(
    source: CameraConfig | None,
    *,
    role: str,
    camera_index_or_path: str,
    camera_physical_path: str | None,
    camera_type: str,
) -> CameraConfig:
    base = source.model_copy(deep=True) if source else CameraConfig()
    base.camera_type = camera_type or 'opencv'
    base.camera_name = role_camera_name(role)
    base.camera_index_or_path = camera_index_or_path
    base.camera_physical_path = camera_physical_path
    return base


def camera_assigned_roles(runtime: DeviceConfig, camera_index_or_path: str, camera_physical_path: str | None = None) -> list[str]:
    roles: list[str] = []
    wrist_match = runtime.wrist_camera.camera_type != 'none' and (
        runtime.wrist_camera.camera_index_or_path == camera_index_or_path
        or (camera_physical_path and runtime.wrist_camera.camera_physical_path == camera_physical_path)
    )
    external_match = runtime.external_camera.camera_type != 'none' and (
        runtime.external_camera.camera_index_or_path == camera_index_or_path
        or (camera_physical_path and runtime.external_camera.camera_physical_path == camera_physical_path)
    )
    if wrist_match:
        roles.append('wrist')
    if external_match:
        roles.append('external')
    return roles


def list_camera_candidates() -> list[dict[str, object]]:
    runtime = read_runtime_env()
    devices = list_video_devices()
    for camera in (runtime.wrist_camera, runtime.external_camera):
        if (
            camera.camera_type != 'none'
            and camera.camera_index_or_path
            and camera.camera_index_or_path != 'none'
            and camera.camera_index_or_path not in devices
        ):
            devices.append(camera.camera_index_or_path)
    grouped: dict[str, list[dict[str, object]]] = defaultdict(list)
    for device in sorted(dict.fromkeys(devices)):
        meta = video_device_meta(device)
        grouped[str(meta['physical_path'])].append(meta)

    items = []
    for metas in grouped.values():
        metas.sort(key=lambda item: (int(item['index']), str(item['device'])))
        assigned_roles = sorted(
            {
                role
                for meta in metas
                        for role in camera_assigned_roles(runtime, str(meta['device']), str(meta['physical_path']))
            }
        )
        primary_meta = metas[0]
        items.append(
            {
                'device': str(primary_meta['device']),
                'label': str(primary_meta.get('name') or primary_meta['device']),
                'nodes': [str(meta['device']) for meta in metas],
                'node_count': len(metas),
                'assigned_roles': assigned_roles,
            }
        )
    items.sort(key=lambda item: str(item['device']))
    return items


def assign_camera_role(payload: CameraAssignRequest) -> DeviceConfig:
    role = payload.role.strip().lower()
    if role not in {'wrist', 'external'}:
        raise HTTPException(status_code=400, detail=f'unsupported camera role: {payload.role}')

    camera_index_or_path = payload.camera_index_or_path.strip()
    if not camera_index_or_path:
        raise HTTPException(status_code=400, detail='camera_index_or_path is required')

    available_devices = set(list_video_devices())
    runtime = read_runtime_env()
    existing_devices = {
        camera.camera_index_or_path
        for camera in (runtime.wrist_camera, runtime.external_camera)
        if camera.camera_index_or_path
    }
    if camera_index_or_path not in available_devices and camera_index_or_path not in existing_devices:
        raise HTTPException(status_code=404, detail=f'camera device not found: {camera_index_or_path}')

    target_attr = role_camera_attr(role)
    other_attr = role_camera_attr('external' if role == 'wrist' else 'wrist')
    target_camera = getattr(runtime, target_attr)
    other_camera = getattr(runtime, other_attr)
    target_meta = video_device_meta(camera_index_or_path)
    camera_physical_path = str(target_meta['physical_path'])
    same_physical_camera = bool(other_camera.camera_physical_path and other_camera.camera_physical_path == camera_physical_path)

    if other_camera.camera_index_or_path == camera_index_or_path or same_physical_camera:
        setattr(
            runtime,
            other_attr,
            CameraConfig(
                camera_type='none',
                camera_name=role_camera_name('external' if role == 'wrist' else 'wrist'),
            ),
        )

    source_camera = target_camera
    if (other_camera.camera_index_or_path == camera_index_or_path or same_physical_camera) and other_camera.camera_type != 'none':
        source_camera = other_camera

    setattr(
        runtime,
        target_attr,
        clone_camera_for_role(
            source_camera,
            role=role,
            camera_index_or_path=camera_index_or_path,
            camera_physical_path=camera_physical_path,
            camera_type=payload.camera_type or 'opencv',
        ),
    )
    write_runtime_env(runtime)
    return read_runtime_env()


def ensure_default_camera_roles() -> DeviceConfig:
    runtime = read_runtime_env()
    wrist_configured = camera_enabled(runtime.wrist_camera)
    external_configured = camera_enabled(runtime.external_camera)
    if wrist_configured and external_configured:
        return runtime

    candidates = list_camera_candidates()
    if not candidates:
        return runtime

    def pick_unassigned_device(current_runtime: DeviceConfig) -> str | None:
        assigned_devices = {
            str(camera.camera_index_or_path)
            for camera in (current_runtime.wrist_camera, current_runtime.external_camera)
            if camera_enabled(camera) and camera.camera_index_or_path
        }
        assigned_physical_paths = {
            str(camera.camera_physical_path)
            for camera in (current_runtime.wrist_camera, current_runtime.external_camera)
            if camera_enabled(camera) and camera.camera_physical_path
        }
        for item in candidates:
            device = str(item['device'])
            if device in assigned_devices:
                continue
            physical_path = str(video_device_meta(device)['physical_path'])
            if physical_path in assigned_physical_paths:
                continue
            return device
        return None

    if not wrist_configured and not external_configured:
        runtime = assign_camera_role(
            CameraAssignRequest(
                role='wrist',
                camera_index_or_path=str(candidates[0]['device']),
                camera_type='opencv',
            )
        )

    if not external_configured:
        external_device = pick_unassigned_device(runtime)
        if external_device:
            runtime = assign_camera_role(
                CameraAssignRequest(
                    role='external',
                    camera_index_or_path=external_device,
                    camera_type='opencv',
                )
            )
    if not wrist_configured:
        wrist_device = pick_unassigned_device(runtime)
        if wrist_device:
            runtime = assign_camera_role(
                CameraAssignRequest(
                    role='wrist',
                    camera_index_or_path=wrist_device,
                    camera_type='opencv',
                )
            )

    return read_runtime_env()


def warm_default_preview_streams(runtime: DeviceConfig) -> dict[str, object]:
    warmed_roles: list[str] = []
    errors: dict[str, str] = {}
    for role, camera in [('wrist', runtime.wrist_camera), ('external', runtime.external_camera)]:
        if not camera_enabled(camera):
            continue
        try:
            ensure_preview_stream(camera)
            warmed_roles.append(role)
        except HTTPException as exc:
            errors[role] = str(exc.detail)
        except Exception as exc:  # pragma: no cover - defensive fallback
            errors[role] = str(exc)
    return {
        'warmed_roles': warmed_roles,
        'errors': errors,
    }


def resolve_preview_camera(role: str, camera_index_or_path: str | None) -> CameraConfig:
    if camera_index_or_path:
        camera_path = camera_index_or_path.strip()
        if not camera_path:
            raise HTTPException(status_code=400, detail='camera_index_or_path is empty')
        runtime = read_runtime_env()
        for camera in (runtime.wrist_camera, runtime.external_camera):
            if camera.camera_index_or_path == camera_path and camera.camera_type != 'none':
                return camera
        if camera_path not in list_video_devices():
            raise HTTPException(status_code=404, detail=f'camera device not found: {camera_path}')
        return CameraConfig(
            camera_type='opencv',
            camera_name='preview',
            camera_index_or_path=camera_path,
            camera_physical_path=str(video_device_meta(camera_path)['physical_path']),
        )
    runtime = read_runtime_env()
    return camera_for_role(runtime, role)


def open_camera_capture(camera: CameraConfig):
    import cv2  # type: ignore

    capture = cv2.VideoCapture(camera_capture_source(str(camera.camera_index_or_path or '')))
    if camera.camera_width:
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, float(camera.camera_width))
    if camera.camera_height:
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, float(camera.camera_height))
    if camera.camera_fps:
        capture.set(cv2.CAP_PROP_FPS, float(camera.camera_fps))
    return capture


def persist_camera_runtime_selection(camera: CameraConfig, selected_device: str) -> None:
    if camera.camera_name not in {'wrist', 'external'}:
        return
    runtime = read_runtime_env()
    target_attr = role_camera_attr(camera.camera_name)
    target_camera = getattr(runtime, target_attr)
    if target_camera.camera_type == 'none':
        return
    if target_camera.camera_index_or_path == selected_device:
        return
    if camera.camera_physical_path and target_camera.camera_physical_path and target_camera.camera_physical_path != camera.camera_physical_path:
        return
    target_camera.camera_index_or_path = selected_device
    if camera.camera_physical_path:
        target_camera.camera_physical_path = camera.camera_physical_path
    setattr(runtime, target_attr, target_camera)
    write_runtime_env(runtime)


def preview_camera_key(camera: CameraConfig) -> str:
    return str(camera.camera_physical_path or camera.camera_index_or_path or camera.camera_name or '')


def preview_device_candidates(camera: CameraConfig) -> list[str]:
    candidates: list[str] = []
    if camera.camera_index_or_path:
        candidates.append(str(camera.camera_index_or_path))
    if camera.camera_physical_path:
        for device in list_devices_for_physical_path(str(camera.camera_physical_path)):
            if device not in candidates:
                candidates.append(device)
    return candidates


def preview_target_fps(camera: CameraConfig) -> int:
    requested = int(round(camera.camera_fps)) if camera.camera_fps else 15
    return max(8, min(requested, 25))


def clear_record_preview_files() -> None:
    clear_shared_preview_files(RECORD_PREVIEW_ROOT, RECORD_PREVIEW_STATUS_FILE)


def clear_teleop_preview_files() -> None:
    clear_shared_preview_files(TELEOP_PREVIEW_ROOT, TELEOP_PREVIEW_STATUS_FILE)


def clear_execute_preview_files() -> None:
    clear_shared_preview_files(EXECUTE_PREVIEW_ROOT, EXECUTE_PREVIEW_STATUS_FILE)


def clear_shared_preview_files(root: Path, status_file: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(FileNotFoundError):
        status_file.unlink()
    for image_path in root.glob('*.jpg'):
        with contextlib.suppress(FileNotFoundError):
            image_path.unlink()


def record_camera_roles_for_mode(record_mode: str) -> list[tuple[str, CameraConfig]]:
    runtime = read_runtime_env()
    requested_roles: list[str]
    if record_mode == 'external':
        requested_roles = ['external']
    elif record_mode == 'dual':
        requested_roles = ['wrist', 'external']
    else:
        requested_roles = ['wrist']

    roles: list[tuple[str, CameraConfig]] = []
    missing: list[str] = []
    for role in requested_roles:
        camera = camera_for_role(runtime, role)
        if camera.camera_type == 'none' or not camera.camera_index_or_path:
            missing.append(role)
            continue
        roles.append((role, camera))
    if missing:
        missing_text = '、'.join(missing)
        raise HTTPException(status_code=400, detail=f'录制需要先配置摄像头: {missing_text}')
    return roles


def teleop_camera_roles() -> list[tuple[str, CameraConfig]]:
    runtime = read_runtime_env()
    roles: list[tuple[str, CameraConfig]] = []
    for role in ['wrist', 'external']:
        camera = camera_for_role(runtime, role)
        if camera.camera_type == 'none' or not camera.camera_index_or_path:
            continue
        roles.append((role, camera))
    return roles


def build_record_preview_payload(
    *,
    record_mode: str,
    primary_role: str,
    roles: dict[str, dict[str, object]],
    updated_at: float | None = None,
) -> dict[str, object]:
    return {
        'active': bool(roles),
        'record_mode': record_mode,
        'primary_role': primary_role,
        'updated_at': updated_at if updated_at is not None else time.time(),
        'roles': roles,
    }


def write_record_preview_status(
    *,
    record_mode: str,
    primary_role: str,
    roles: dict[str, dict[str, object]],
    updated_at: float | None = None,
) -> None:
    RECORD_PREVIEW_ROOT.mkdir(parents=True, exist_ok=True)
    payload = build_record_preview_payload(
        record_mode=record_mode,
        primary_role=primary_role,
        roles=roles,
        updated_at=updated_at,
    )
    RECORD_PREVIEW_STATUS_FILE.write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding='utf-8')


def persist_record_preview_frame(role: str, frame) -> None:
    persist_shared_preview_frame(RECORD_PREVIEW_ROOT, role, frame)


def write_teleop_preview_status(
    *,
    primary_role: str,
    roles: dict[str, dict[str, object]],
    updated_at: float | None = None,
) -> None:
    TELEOP_PREVIEW_ROOT.mkdir(parents=True, exist_ok=True)
    payload = {
        'active': bool(roles),
        'primary_role': primary_role,
        'updated_at': updated_at if updated_at is not None else time.time(),
        'roles': roles,
    }
    TELEOP_PREVIEW_STATUS_FILE.write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding='utf-8')


def persist_teleop_preview_frame(role: str, frame) -> None:
    persist_shared_preview_frame(TELEOP_PREVIEW_ROOT, role, frame)


def write_execute_preview_status(
    *,
    run_mode: str,
    primary_role: str,
    roles: dict[str, dict[str, object]],
    updated_at: float | None = None,
) -> None:
    EXECUTE_PREVIEW_ROOT.mkdir(parents=True, exist_ok=True)
    payload = {
        'active': bool(roles),
        'run_mode': run_mode,
        'primary_role': primary_role,
        'updated_at': updated_at if updated_at is not None else time.time(),
        'roles': roles,
    }
    EXECUTE_PREVIEW_STATUS_FILE.write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding='utf-8')


def persist_execute_preview_frame(role: str, frame) -> None:
    persist_shared_preview_frame(EXECUTE_PREVIEW_ROOT, role, frame)


def persist_shared_preview_frame(root: Path, role: str, frame) -> None:
    image = frame
    if getattr(frame, 'ndim', 0) == 3 and getattr(frame, 'shape', [0, 0, 0])[2] == 3:
        import cv2  # type: ignore

        image = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
    ok, encoded = cv2.imencode('.jpg', image, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    if not ok:
        raise RuntimeError(f'共享预览编码失败: {role}')
    image_path = root / f'{role}.jpg'
    temp_path = image_path.with_suffix('.tmp')
    temp_path.write_bytes(encoded.tobytes())
    temp_path.replace(image_path)


def _detach_record_camera_stream_locked() -> tuple[object | None, object | None]:
    stop_event = RECORD_CAMERA_STREAM.get('stop_event')
    worker = RECORD_CAMERA_STREAM.get('worker')
    RECORD_CAMERA_STREAM.update(
        {
            'active': False,
            'record_mode': '',
            'primary_role': '',
            'roles': {},
            'stop_event': None,
            'worker': None,
        }
    )
    return stop_event, worker


def _finalize_record_camera_stream_stop(stop_event: object | None, worker: object | None) -> None:
    if isinstance(stop_event, threading.Event):
        stop_event.set()
    if isinstance(worker, threading.Thread) and worker.is_alive():
        worker.join(timeout=2.0)


def stop_record_camera_stream(clear_preview: bool = True) -> dict[str, object]:
    stale_stop_event = None
    stale_worker = None
    with RECORD_CAMERA_STREAM_LOCK:
        stale_stop_event, stale_worker = _detach_record_camera_stream_locked()
    _finalize_record_camera_stream_stop(stale_stop_event, stale_worker)
    if clear_preview:
        clear_record_preview_files()
    return read_record_preview_status()


def _detach_teleop_camera_stream_locked() -> tuple[object | None, object | None]:
    stop_event = TELEOP_CAMERA_STREAM.get('stop_event')
    worker = TELEOP_CAMERA_STREAM.get('worker')
    TELEOP_CAMERA_STREAM.update(
        {
            'active': False,
            'primary_role': '',
            'roles': {},
            'stop_event': None,
            'worker': None,
        }
    )
    return stop_event, worker


def _finalize_teleop_camera_stream_stop(stop_event: object | None, worker: object | None) -> None:
    if isinstance(stop_event, threading.Event):
        stop_event.set()
    if isinstance(worker, threading.Thread) and worker.is_alive():
        worker.join(timeout=2.0)


def stop_teleop_camera_stream(clear_preview: bool = True) -> dict[str, object]:
    stale_stop_event = None
    stale_worker = None
    with TELEOP_CAMERA_STREAM_LOCK:
        stale_stop_event, stale_worker = _detach_teleop_camera_stream_locked()
    _finalize_teleop_camera_stream_stop(stale_stop_event, stale_worker)
    if clear_preview:
        clear_teleop_preview_files()
    return read_teleop_preview_status()


def _record_camera_stream_worker(
    record_mode: str,
    primary_role: str,
    cameras: dict[str, object],
    role_meta: dict[str, dict[str, object]],
    stop_event: threading.Event,
    publish_fps: int,
) -> None:
    publish_interval_s = 1.0 / max(publish_fps, 1)
    last_publish_at = {role: 0.0 for role in role_meta}
    write_record_preview_status(record_mode=record_mode, primary_role=primary_role, roles=role_meta)
    try:
        while not stop_event.is_set():
            loop_start = time.perf_counter()
            published = False
            for role, camera in cameras.items():
                try:
                    frame = camera.read_latest(max_age_ms=1000)
                except (ConnectionError, TimeoutError, RuntimeError):
                    continue
                now = time.monotonic()
                if now - last_publish_at.get(role, 0.0) < publish_interval_s:
                    continue
                persist_record_preview_frame(role, frame)
                last_publish_at[role] = now
                published = True
            if published:
                write_record_preview_status(
                    record_mode=record_mode,
                    primary_role=primary_role,
                    roles=role_meta,
                    updated_at=time.time(),
                )
            elapsed = time.perf_counter() - loop_start
            time.sleep(max(publish_interval_s - elapsed, 0.02))
    finally:
        for camera in cameras.values():
            with contextlib.suppress(Exception):
                camera.disconnect()
        clear_record_preview_files()


def ensure_record_camera_stream(record_mode: str, publish_fps: int = 15) -> dict[str, object]:
    roles = record_camera_roles_for_mode(record_mode)
    stop_record_camera_stream(clear_preview=True)

    opened_cameras: dict[str, object] = {}
    role_meta: dict[str, dict[str, object]] = {}
    try:
        for role, camera in roles:
            opened_camera = open_lerobot_preview_camera(camera)
            opened_cameras[role] = opened_camera
            selected_device = str(getattr(opened_camera, 'index_or_path', camera.camera_index_or_path) or '')
            role_meta[role] = {
                'active': True,
                'camera_name': str(camera.camera_name or role),
                'device': selected_device,
                'image_path': str(RECORD_PREVIEW_ROOT / f'{role}.jpg'),
            }
            if selected_device:
                persist_camera_runtime_selection(camera, selected_device)
    except Exception:
        for opened_camera in opened_cameras.values():
            with contextlib.suppress(Exception):
                opened_camera.disconnect()
        clear_record_preview_files()
        raise

    primary_role = roles[0][0] if roles else ''
    stop_event = threading.Event()
    worker = threading.Thread(
        target=_record_camera_stream_worker,
        args=(record_mode, primary_role, opened_cameras, role_meta, stop_event, max(8, publish_fps)),
        name='xr-record-camera-service',
        daemon=True,
    )
    with RECORD_CAMERA_STREAM_LOCK:
        RECORD_CAMERA_STREAM.update(
            {
                'active': True,
                'record_mode': record_mode,
                'primary_role': primary_role,
                'roles': role_meta,
                'stop_event': stop_event,
                'worker': worker,
            }
        )
    worker.start()

    deadline = time.time() + 8.0
    while time.time() < deadline:
        status = read_record_preview_status()
        if bool(status.get('active')) and status.get('roles'):
            return status
        time.sleep(0.05)

    stop_record_camera_stream(clear_preview=True)
    raise HTTPException(status_code=503, detail='录制共享相机流启动超时')


def _teleop_camera_stream_worker(
    primary_role: str,
    cameras: dict[str, object],
    role_meta: dict[str, dict[str, object]],
    stop_event: threading.Event,
    publish_fps: int,
) -> None:
    publish_interval_s = 1.0 / max(publish_fps, 1)
    last_publish_at = {role: 0.0 for role in role_meta}
    write_teleop_preview_status(primary_role=primary_role, roles=role_meta)
    try:
        while not stop_event.is_set():
            loop_start = time.perf_counter()
            published = False
            for role, camera in cameras.items():
                try:
                    frame = camera.read_latest(max_age_ms=1000)
                except (ConnectionError, TimeoutError, RuntimeError):
                    continue
                now = time.monotonic()
                if now - last_publish_at.get(role, 0.0) < publish_interval_s:
                    continue
                persist_teleop_preview_frame(role, frame)
                last_publish_at[role] = now
                published = True
            if published:
                write_teleop_preview_status(
                    primary_role=primary_role,
                    roles=role_meta,
                    updated_at=time.time(),
                )
            elapsed = time.perf_counter() - loop_start
            time.sleep(max(publish_interval_s - elapsed, 0.02))
    finally:
        for camera in cameras.values():
            with contextlib.suppress(Exception):
                camera.disconnect()
        clear_teleop_preview_files()


def ensure_teleop_camera_stream(publish_fps: int = 15) -> dict[str, object]:
    roles = teleop_camera_roles()
    if not roles:
        return read_teleop_preview_status()
    stop_teleop_camera_stream(clear_preview=True)

    opened_cameras: dict[str, object] = {}
    role_meta: dict[str, dict[str, object]] = {}
    try:
        for role, camera in roles:
            opened_camera = open_lerobot_preview_camera(camera)
            opened_cameras[role] = opened_camera
            selected_device = str(getattr(opened_camera, 'index_or_path', camera.camera_index_or_path) or '')
            role_meta[role] = {
                'active': True,
                'camera_name': str(camera.camera_name or role),
                'device': selected_device,
                'image_path': str(TELEOP_PREVIEW_ROOT / f'{role}.jpg'),
            }
            if selected_device:
                persist_camera_runtime_selection(camera, selected_device)
    except Exception:
        for opened_camera in opened_cameras.values():
            with contextlib.suppress(Exception):
                opened_camera.disconnect()
        clear_teleop_preview_files()
        raise

    primary_role = roles[0][0] if roles else ''
    stop_event = threading.Event()
    worker = threading.Thread(
        target=_teleop_camera_stream_worker,
        args=(primary_role, opened_cameras, role_meta, stop_event, max(8, publish_fps)),
        name='xr-teleop-camera-service',
        daemon=True,
    )
    with TELEOP_CAMERA_STREAM_LOCK:
        TELEOP_CAMERA_STREAM.update(
            {
                'active': True,
                'primary_role': primary_role,
                'roles': role_meta,
                'stop_event': stop_event,
                'worker': worker,
            }
        )
    worker.start()

    deadline = time.time() + 8.0
    while time.time() < deadline:
        status = read_teleop_preview_status()
        if bool(status.get('active')) and status.get('roles'):
            return status
        time.sleep(0.05)

    stop_teleop_camera_stream(clear_preview=True)
    raise HTTPException(status_code=503, detail='遥操作共享相机流启动超时')


def read_record_preview_status() -> dict[str, object]:
    default_status = {
        'active': False,
        'record_mode': '',
        'primary_role': '',
        'updated_at': 0.0,
        'roles': {},
    }
    if not RECORD_PREVIEW_STATUS_FILE.exists():
        return default_status
    try:
        payload = json.loads(RECORD_PREVIEW_STATUS_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return default_status
    roles: dict[str, dict[str, object]] = {}
    raw_roles = payload.get('roles')
    if isinstance(raw_roles, dict):
        for role, raw_value in raw_roles.items():
            if not isinstance(raw_value, dict):
                continue
            roles[str(role)] = {
                'active': bool(raw_value.get('active', True)),
                'camera_name': str(raw_value.get('camera_name') or role),
                'device': str(raw_value.get('device') or ''),
                'image_path': str(raw_value.get('image_path') or ''),
            }
    active = bool(payload.get('active')) and any(bool(item.get('active')) for item in roles.values())
    return {
        'active': active,
        'record_mode': str(payload.get('record_mode') or ''),
        'primary_role': str(payload.get('primary_role') or ''),
        'updated_at': float(payload.get('updated_at') or 0.0),
        'roles': roles,
    }


def read_teleop_preview_status() -> dict[str, object]:
    default_status = {
        'active': False,
        'primary_role': '',
        'updated_at': 0.0,
        'roles': {},
    }
    if not TELEOP_PREVIEW_STATUS_FILE.exists():
        return default_status
    try:
        payload = json.loads(TELEOP_PREVIEW_STATUS_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return default_status
    roles: dict[str, dict[str, object]] = {}
    raw_roles = payload.get('roles')
    if isinstance(raw_roles, dict):
        for role, raw_value in raw_roles.items():
            if not isinstance(raw_value, dict):
                continue
            roles[str(role)] = {
                'active': bool(raw_value.get('active', True)),
                'camera_name': str(raw_value.get('camera_name') or role),
                'device': str(raw_value.get('device') or ''),
                'image_path': str(raw_value.get('image_path') or ''),
            }
    active = bool(payload.get('active')) and any(bool(item.get('active')) for item in roles.values())
    return {
        'active': active,
        'primary_role': str(payload.get('primary_role') or ''),
        'updated_at': float(payload.get('updated_at') or 0.0),
        'roles': roles,
    }


def execute_camera_roles_for_run_mode(run_mode: str) -> list[tuple[str, CameraConfig]]:
    runtime = read_runtime_env()
    requested_roles: list[str]
    if run_mode == 'external_rgb_rollout':
        requested_roles = ['external']
    elif run_mode == 'dual_rgb_rollout':
        requested_roles = ['wrist', 'external']
    else:
        requested_roles = ['wrist']

    roles: list[tuple[str, CameraConfig]] = []
    missing: list[str] = []
    for role in requested_roles:
        camera = camera_for_role(runtime, role)
        if camera.camera_type == 'none' or not camera.camera_index_or_path:
            missing.append(role)
            continue
        roles.append((role, camera))
    if missing:
        missing_text = '、'.join(missing)
        raise HTTPException(status_code=400, detail=f'执行需要先配置摄像头: {missing_text}')
    return roles


def _detach_execute_camera_stream_locked() -> tuple[object | None, object | None]:
    stop_event = EXECUTE_CAMERA_STREAM.get('stop_event')
    worker = EXECUTE_CAMERA_STREAM.get('worker')
    EXECUTE_CAMERA_STREAM.update(
        {
            'active': False,
            'run_mode': '',
            'primary_role': '',
            'roles': {},
            'stop_event': None,
            'worker': None,
        }
    )
    return stop_event, worker


def _finalize_execute_camera_stream_stop(stop_event: object | None, worker: object | None) -> None:
    if isinstance(stop_event, threading.Event):
        stop_event.set()
    if isinstance(worker, threading.Thread) and worker.is_alive():
        worker.join(timeout=2.0)


def stop_execute_camera_stream(clear_preview: bool = True) -> dict[str, object]:
    stale_stop_event = None
    stale_worker = None
    with EXECUTE_CAMERA_STREAM_LOCK:
        stale_stop_event, stale_worker = _detach_execute_camera_stream_locked()
    _finalize_execute_camera_stream_stop(stale_stop_event, stale_worker)
    if clear_preview:
        clear_execute_preview_files()
    return read_execute_preview_status()


def _execute_camera_stream_worker(
    run_mode: str,
    primary_role: str,
    cameras: dict[str, object],
    role_meta: dict[str, dict[str, object]],
    stop_event: threading.Event,
    publish_fps: int,
) -> None:
    publish_interval_s = 1.0 / max(publish_fps, 1)
    last_publish_at = {role: 0.0 for role in role_meta}
    write_execute_preview_status(run_mode=run_mode, primary_role=primary_role, roles=role_meta)
    try:
        while not stop_event.is_set():
            loop_start = time.perf_counter()
            published = False
            for role, camera in cameras.items():
                try:
                    frame = camera.read_latest(max_age_ms=1000)
                except (ConnectionError, TimeoutError, RuntimeError):
                    continue
                now = time.monotonic()
                if now - last_publish_at.get(role, 0.0) < publish_interval_s:
                    continue
                persist_execute_preview_frame(role, frame)
                last_publish_at[role] = now
                published = True
            if published:
                write_execute_preview_status(
                    run_mode=run_mode,
                    primary_role=primary_role,
                    roles=role_meta,
                    updated_at=time.time(),
                )
            elapsed = time.perf_counter() - loop_start
            time.sleep(max(publish_interval_s - elapsed, 0.02))
    finally:
        for camera in cameras.values():
            with contextlib.suppress(Exception):
                camera.disconnect()
        clear_execute_preview_files()


def ensure_execute_camera_stream(run_mode: str, publish_fps: int = 15) -> dict[str, object]:
    roles = execute_camera_roles_for_run_mode(run_mode)
    stop_execute_camera_stream(clear_preview=True)

    opened_cameras: dict[str, object] = {}
    role_meta: dict[str, dict[str, object]] = {}
    try:
        for role, camera in roles:
            opened_camera = open_lerobot_preview_camera(camera)
            opened_cameras[role] = opened_camera
            selected_device = str(getattr(opened_camera, 'index_or_path', camera.camera_index_or_path) or '')
            role_meta[role] = {
                'active': True,
                'camera_name': str(camera.camera_name or role),
                'device': selected_device,
                'image_path': str(EXECUTE_PREVIEW_ROOT / f'{role}.jpg'),
            }
            if selected_device:
                persist_camera_runtime_selection(camera, selected_device)
    except Exception:
        for opened_camera in opened_cameras.values():
            with contextlib.suppress(Exception):
                opened_camera.disconnect()
        clear_execute_preview_files()
        raise

    primary_role = roles[0][0] if roles else ''
    stop_event = threading.Event()
    worker = threading.Thread(
        target=_execute_camera_stream_worker,
        args=(run_mode, primary_role, opened_cameras, role_meta, stop_event, max(8, publish_fps)),
        name='xr-execute-camera-service',
        daemon=True,
    )
    with EXECUTE_CAMERA_STREAM_LOCK:
        EXECUTE_CAMERA_STREAM.update(
            {
                'active': True,
                'run_mode': run_mode,
                'primary_role': primary_role,
                'roles': role_meta,
                'stop_event': stop_event,
                'worker': worker,
            }
        )
    worker.start()

    deadline = time.time() + 8.0
    while time.time() < deadline:
        status = read_execute_preview_status()
        if bool(status.get('active')) and status.get('roles'):
            return status
        time.sleep(0.05)

    stop_execute_camera_stream(clear_preview=True)
    raise HTTPException(status_code=503, detail='执行共享相机流启动超时')


def read_execute_preview_status() -> dict[str, object]:
    default_status = {
        'active': False,
        'run_mode': '',
        'primary_role': '',
        'updated_at': 0.0,
        'roles': {},
    }
    if not EXECUTE_PREVIEW_STATUS_FILE.exists():
        return default_status
    try:
        payload = json.loads(EXECUTE_PREVIEW_STATUS_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return default_status
    roles: dict[str, dict[str, object]] = {}
    raw_roles = payload.get('roles')
    if isinstance(raw_roles, dict):
        for role, raw_value in raw_roles.items():
            if not isinstance(raw_value, dict):
                continue
            roles[str(role)] = {
                'active': bool(raw_value.get('active', True)),
                'camera_name': str(raw_value.get('camera_name') or role),
                'device': str(raw_value.get('device') or ''),
                'image_path': str(raw_value.get('image_path') or ''),
            }
    active = bool(payload.get('active')) and any(bool(item.get('active')) for item in roles.values())
    return {
        'active': active,
        'run_mode': str(payload.get('run_mode') or ''),
        'primary_role': str(payload.get('primary_role') or ''),
        'updated_at': float(payload.get('updated_at') or 0.0),
        'roles': roles,
    }


def resolve_execute_preview_entry(camera: CameraConfig) -> tuple[dict[str, object], dict[str, object] | None]:
    status = read_execute_preview_status()
    if not status['active']:
        return status, None
    roles = status['roles'] if isinstance(status.get('roles'), dict) else {}
    camera_name = str(camera.camera_name or '')
    if camera_name in roles and bool(roles[camera_name].get('active')):
        return status, roles[camera_name]
    requested_device = str(camera.camera_index_or_path or '')
    if requested_device:
        for entry in roles.values():
            if bool(entry.get('active')) and str(entry.get('device') or '') == requested_device:
                return status, entry
    primary_role = str(status.get('primary_role') or '')
    if primary_role in roles and bool(roles[primary_role].get('active')):
        return status, roles[primary_role]
    for entry in roles.values():
        if bool(entry.get('active')):
            return status, entry
    return status, None


def resolve_record_preview_entry(camera: CameraConfig) -> tuple[dict[str, object], dict[str, object] | None]:
    status = read_record_preview_status()
    if not status['active']:
        return status, None
    roles = status['roles'] if isinstance(status.get('roles'), dict) else {}
    camera_name = str(camera.camera_name or '')
    if camera_name in roles and bool(roles[camera_name].get('active')):
        return status, roles[camera_name]
    requested_device = str(camera.camera_index_or_path or '')
    if requested_device:
        for entry in roles.values():
            if bool(entry.get('active')) and str(entry.get('device') or '') == requested_device:
                return status, entry
    primary_role = str(status.get('primary_role') or '')
    if primary_role in roles and bool(roles[primary_role].get('active')):
        return status, roles[primary_role]
    for entry in roles.values():
        if bool(entry.get('active')):
            return status, entry
    return status, None


def resolve_teleop_preview_entry(camera: CameraConfig) -> tuple[dict[str, object], dict[str, object] | None]:
    status = read_teleop_preview_status()
    if not status['active']:
        return status, None
    roles = status['roles'] if isinstance(status.get('roles'), dict) else {}
    camera_name = str(camera.camera_name or '')
    if camera_name in roles and bool(roles[camera_name].get('active')):
        return status, roles[camera_name]
    requested_device = str(camera.camera_index_or_path or '')
    if requested_device:
        for entry in roles.values():
            if bool(entry.get('active')) and str(entry.get('device') or '') == requested_device:
                return status, entry
    primary_role = str(status.get('primary_role') or '')
    if primary_role in roles and bool(roles[primary_role].get('active')):
        return status, roles[primary_role]
    for entry in roles.values():
        if bool(entry.get('active')):
            return status, entry
    return status, None


def manual_preview_stream_status() -> dict[str, object]:
    with PREVIEW_STREAM_LOCK:
        entries = {
            camera_key: {
                'active': bool(entry.get('active')),
                'device': str(entry.get('device') or ''),
                'has_frame': bool(entry.get('frame_bytes')),
                'updated_at': float(entry.get('frame_ts') or 0.0),
                'error': str(entry.get('error') or ''),
            }
            for camera_key, entry in PREVIEW_STREAMS.items()
        }
    latest_key = ''
    latest_entry: dict[str, object] = {}
    if entries:
        latest_key = max(entries, key=lambda camera_key: float(entries[camera_key].get('updated_at') or 0.0))
        latest_entry = entries[latest_key]
    errors = [str(entry.get('error') or '') for entry in entries.values() if str(entry.get('error') or '')]
    updated_at = max((float(entry.get('updated_at') or 0.0) for entry in entries.values()), default=0.0)
    has_frame = any(bool(entry.get('has_frame')) for entry in entries.values())
    return {
        'active': bool(entries),
        'camera_key': latest_key,
        'device': str(latest_entry.get('device') or ''),
        'has_frame': has_frame,
        'updated_at': updated_at,
        'error': errors[0] if errors else '',
        'camera_keys': sorted(entries),
        'entries': entries,
    }


def read_manual_preview_entry(camera_key: str) -> dict[str, object] | None:
    with PREVIEW_STREAM_LOCK:
        entry = PREVIEW_STREAMS.get(camera_key)
        if not isinstance(entry, dict):
            return None
        return {
            'active': bool(entry.get('active')),
            'device': str(entry.get('device') or ''),
            'frame_bytes': entry.get('frame_bytes') or b'',
            'frame_ts': float(entry.get('frame_ts') or 0.0),
            'error': str(entry.get('error') or ''),
        }


def preview_stream_status() -> dict[str, object]:
    manual = manual_preview_stream_status()
    teleop = read_teleop_preview_status()
    execute = read_execute_preview_status()
    record = read_record_preview_status()
    teleop_roles = teleop['roles'] if isinstance(teleop.get('roles'), dict) else {}
    execute_roles = execute['roles'] if isinstance(execute.get('roles'), dict) else {}
    roles = record['roles'] if isinstance(record.get('roles'), dict) else {}
    source = ''
    if execute.get('active'):
        source = 'execute'
    elif record.get('active'):
        source = 'record'
    elif teleop.get('active'):
        source = 'teleop'
    elif manual.get('active'):
        source = 'ffmpeg'
    return {
        **manual,
        'teleop_active': bool(teleop.get('active')),
        'teleop_primary_role': str(teleop.get('primary_role') or ''),
        'teleop_roles': sorted(str(role) for role, entry in teleop_roles.items() if bool(entry.get('active'))),
        'execute_active': bool(execute.get('active')),
        'execute_run_mode': str(execute.get('run_mode') or ''),
        'execute_primary_role': str(execute.get('primary_role') or ''),
        'execute_roles': sorted(str(role) for role, entry in execute_roles.items() if bool(entry.get('active'))),
        'record_active': bool(record.get('active')),
        'record_mode': str(record.get('record_mode') or ''),
        'record_primary_role': str(record.get('primary_role') or ''),
        'record_roles': sorted(str(role) for role, entry in roles.items() if bool(entry.get('active'))),
        'source': source,
    }


def _detach_preview_stream_locked(camera_key: str | None = None) -> list[tuple[object | None, object | None]]:
    if camera_key is not None:
        entry = PREVIEW_STREAMS.pop(camera_key, None)
        if not isinstance(entry, dict):
            return []
        return [(entry.get('stop_event'), entry.get('worker'))]

    stale_entries = [(entry.get('stop_event'), entry.get('worker')) for entry in PREVIEW_STREAMS.values()]
    PREVIEW_STREAMS.clear()
    return stale_entries


def _finalize_preview_stream_stop(stale_entries: list[tuple[object | None, object | None]]) -> None:
    for stop_event, worker in stale_entries:
        if isinstance(stop_event, threading.Event):
            stop_event.set()
    for _, worker in stale_entries:
        if isinstance(worker, threading.Thread) and worker.is_alive():
            worker.join(timeout=1.5)


def stop_preview_stream(camera: CameraConfig | None = None) -> dict[str, object]:
    stale_entries: list[tuple[object | None, object | None]] = []
    camera_key = preview_camera_key(camera) if camera else None
    with PREVIEW_STREAM_LOCK:
        stale_entries = _detach_preview_stream_locked(camera_key)
    _finalize_preview_stream_stop(stale_entries)
    return preview_stream_status()


def preview_stream_commands(device: str, camera: CameraConfig) -> list[list[str]]:
    fps = preview_target_fps(camera)
    size = f"{int(camera.camera_width or 640)}x{int(camera.camera_height or 480)}"
    base = [
        'ffmpeg',
        '-hide_banner',
        '-loglevel',
        'error',
        '-fflags',
        'nobuffer',
        '-f',
        'v4l2',
    ]
    input_args = [
        '-framerate',
        str(fps),
        '-video_size',
        size,
        '-i',
        device,
    ]
    output_args = [
        '-vf',
        f'fps={fps}',
        '-f',
        'image2pipe',
        '-vcodec',
        'mjpeg',
        '-q:v',
        '5',
        '-',
    ]
    return [
        [*base, '-input_format', 'mjpeg', *input_args, *output_args],
        [*base, *input_args, *output_args],
    ]


def _set_preview_stream_frame(camera_key: str, device: str, frame_bytes: bytes) -> None:
    frame_ts = time.time()
    with PREVIEW_STREAM_LOCK:
        entry = PREVIEW_STREAMS.get(camera_key)
        if isinstance(entry, dict) and entry.get('active'):
            entry['device'] = device
            entry['frame_bytes'] = frame_bytes
            entry['frame_ts'] = frame_ts
            entry['error'] = ''


def _run_preview_stream_command(camera: CameraConfig, camera_key: str, device: str, command: list[str], stop_event: threading.Event) -> tuple[bool, str]:
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    buffer = b''
    deadline = time.time() + 4.0
    had_frame = False
    error_message = ''
    try:
        while not stop_event.is_set():
            if process.poll() is not None:
                break
            ready, _, _ = select([process.stdout], [], [], 0.5) if process.stdout else ([], [], [])
            if not ready:
                if not had_frame and time.time() > deadline:
                    error_message = f'摄像头预览启动超时: {device}'
                    break
                continue
            chunk = process.stdout.read1(65536) if process.stdout else b''
            if not chunk:
                continue
            buffer += chunk
            while True:
                start = buffer.find(b'\xff\xd8')
                if start < 0:
                    if len(buffer) > 524288:
                        buffer = buffer[-262144:]
                    break
                end = buffer.find(b'\xff\xd9', start + 2)
                if end < 0:
                    if len(buffer) > 4194304:
                        buffer = buffer[-1048576:]
                    break
                frame_bytes = buffer[start : end + 2]
                buffer = buffer[end + 2 :]
                had_frame = True
                _set_preview_stream_frame(camera_key, device, frame_bytes)
                persist_camera_runtime_selection(camera, device)
        if not error_message and not stop_event.is_set() and not had_frame:
            stderr_text = b''
            if process.stderr:
                stderr_text = process.stderr.read() or b''
            detail = stderr_text.decode('utf-8', errors='ignore').strip()
            error_message = detail or f'无法启动摄像头预览: {device}'
        return had_frame, error_message
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                process.kill()


def _preview_stream_worker(camera: CameraConfig, stop_event: threading.Event) -> None:
    camera_key = preview_camera_key(camera)
    device_candidates = preview_device_candidates(camera)
    last_error = '无法启动摄像头预览'
    while not stop_event.is_set():
        had_frame = False
        for device in device_candidates:
            for command in preview_stream_commands(device, camera):
                had_frame, last_error = _run_preview_stream_command(camera, camera_key, device, command, stop_event)
                if stop_event.is_set():
                    return
                if had_frame:
                    break
            if had_frame:
                break
        with PREVIEW_STREAM_LOCK:
            entry = PREVIEW_STREAMS.get(camera_key)
            if isinstance(entry, dict) and entry.get('active'):
                entry['error'] = '' if had_frame else last_error
        if had_frame:
            time.sleep(0.2)
            continue
        time.sleep(0.3)


def ensure_preview_stream(camera: CameraConfig) -> dict[str, object]:
    if camera.camera_type == 'none' or not camera.camera_index_or_path:
        raise HTTPException(status_code=404, detail='camera not configured')
    if not shutil.which('ffmpeg'):
        raise HTTPException(status_code=503, detail='当前环境未安装 ffmpeg，无法启动预览')
    if not preview_device_candidates(camera):
        raise HTTPException(status_code=404, detail='camera device not found')

    camera_key = preview_camera_key(camera)
    stale_entries: list[tuple[object | None, object | None]] = []
    with PREVIEW_STREAM_LOCK:
        entry = PREVIEW_STREAMS.get(camera_key)
        worker = entry.get('worker') if isinstance(entry, dict) else None
        if not (isinstance(entry, dict) and entry.get('active') and isinstance(worker, threading.Thread) and worker.is_alive()):
            stale_entries = _detach_preview_stream_locked(camera_key)
    _finalize_preview_stream_stop(stale_entries)

    with PREVIEW_STREAM_LOCK:
        entry = PREVIEW_STREAMS.get(camera_key)
        worker = entry.get('worker') if isinstance(entry, dict) else None
        if not (isinstance(entry, dict) and entry.get('active') and isinstance(worker, threading.Thread) and worker.is_alive()):
            stop_event = threading.Event()
            worker = threading.Thread(target=_preview_stream_worker, args=(camera, stop_event), daemon=True)
            PREVIEW_STREAMS[camera_key] = {
                'active': True,
                'device': '',
                'frame_bytes': b'',
                'frame_ts': 0.0,
                'error': '',
                'stop_event': stop_event,
                'worker': worker,
            }
            worker.start()

    deadline = time.time() + 8.0
    while time.time() < deadline:
        entry = read_manual_preview_entry(camera_key)
        if entry is None:
            break
        if entry['frame_bytes']:
            return preview_stream_status()
        if entry['error']:
            raise HTTPException(status_code=503, detail=str(entry['error']))
        time.sleep(0.1)
    entry = read_manual_preview_entry(camera_key)
    if entry is not None and entry['frame_bytes']:
        return preview_stream_status()
    raise HTTPException(status_code=503, detail=str((entry or {}).get('error') or '启动摄像头预览超时'))


def preview_stream_generator(camera: CameraConfig) -> Iterator[bytes]:
    camera_key = preview_camera_key(camera)
    ensure_preview_stream(camera)
    boundary = b'--frame\r\nContent-Type: image/jpeg\r\n\r\n'
    last_ts = 0.0
    while True:
        entry = read_manual_preview_entry(camera_key)
        if entry is None or not entry['active']:
            break
        frame_bytes = entry['frame_bytes']
        frame_ts = float(entry['frame_ts'] or 0.0)
        if frame_bytes and frame_ts != last_ts:
            last_ts = frame_ts
            yield boundary + frame_bytes + b'\r\n'
            continue
        time.sleep(0.05)


def record_preview_stream_generator(camera: CameraConfig) -> Iterator[bytes]:
    boundary = b'--frame\r\nContent-Type: image/jpeg\r\n\r\n'
    last_mtime_ns = -1
    while True:
        status, entry = resolve_record_preview_entry(camera)
        if entry is None:
            break
        image_path_text = str(entry.get('image_path') or '')
        if not image_path_text:
            time.sleep(0.05)
            continue
        image_path = Path(image_path_text)
        try:
            stat = image_path.stat()
        except FileNotFoundError:
            time.sleep(0.05)
            continue
        if stat.st_size <= 0 or stat.st_mtime_ns == last_mtime_ns:
            time.sleep(0.05)
            continue
        try:
            frame_bytes = image_path.read_bytes()
        except OSError:
            time.sleep(0.05)
            continue
        if not frame_bytes:
            time.sleep(0.05)
            continue
        last_mtime_ns = stat.st_mtime_ns
        yield boundary + frame_bytes + b'\r\n'
        if not status.get('active'):
            break


def execute_preview_stream_generator(camera: CameraConfig) -> Iterator[bytes]:
    boundary = b'--frame\r\nContent-Type: image/jpeg\r\n\r\n'
    last_mtime_ns = -1
    while True:
        status, entry = resolve_execute_preview_entry(camera)
        if entry is None:
            break
        image_path_text = str(entry.get('image_path') or '')
        if not image_path_text:
            time.sleep(0.05)
            continue
        image_path = Path(image_path_text)
        try:
            stat = image_path.stat()
        except FileNotFoundError:
            time.sleep(0.05)
            continue
        if stat.st_size <= 0 or stat.st_mtime_ns == last_mtime_ns:
            time.sleep(0.05)
            continue
        try:
            frame_bytes = image_path.read_bytes()
        except OSError:
            time.sleep(0.05)
            continue
        if not frame_bytes:
            time.sleep(0.05)
            continue
        last_mtime_ns = stat.st_mtime_ns
        yield boundary + frame_bytes + b'\r\n'
        if not status.get('active'):
            break


def teleop_preview_stream_generator(camera: CameraConfig) -> Iterator[bytes]:
    boundary = b'--frame\r\nContent-Type: image/jpeg\r\n\r\n'
    last_mtime_ns = -1
    while True:
        status, entry = resolve_teleop_preview_entry(camera)
        if entry is None:
            break
        image_path_text = str(entry.get('image_path') or '')
        if not image_path_text:
            time.sleep(0.05)
            continue
        image_path = Path(image_path_text)
        try:
            stat = image_path.stat()
        except FileNotFoundError:
            time.sleep(0.05)
            continue
        if stat.st_size <= 0 or stat.st_mtime_ns == last_mtime_ns:
            time.sleep(0.05)
            continue
        try:
            frame_bytes = image_path.read_bytes()
        except OSError:
            time.sleep(0.05)
            continue
        if not frame_bytes:
            time.sleep(0.05)
            continue
        last_mtime_ns = stat.st_mtime_ns
        yield boundary + frame_bytes + b'\r\n'
        if not status.get('active'):
            break


def open_lerobot_preview_camera(camera: CameraConfig):
    import cv2  # type: ignore
    from lerobot.cameras import ColorMode, Cv2Backends
    from lerobot.cameras.opencv import OpenCVCamera, OpenCVCameraConfig

    device_candidates: list[str] = []
    if camera.camera_index_or_path:
        device_candidates.append(str(camera.camera_index_or_path))
    if camera.camera_physical_path:
        for device in list_devices_for_physical_path(str(camera.camera_physical_path)):
            if device not in device_candidates:
                device_candidates.append(device)
    if not device_candidates:
        raise HTTPException(status_code=503, detail='camera open failed: no candidate device')

    preview_cases = [
        # WSL cameras proved stable with `/dev/video0 + V4L2 + MJPG`, so try that first.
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
    ]

    last_error: Exception | None = None
    for device in device_candidates:
        source = camera_capture_source(device)
        for case in preview_cases:
            preview_camera = None
            try:
                width = camera.camera_width if case['use_requested'] else None
                height = camera.camera_height if case['use_requested'] else None
                fps = int(round(camera.camera_fps)) if case['use_requested'] and camera.camera_fps else None
                config = OpenCVCameraConfig(
                    index_or_path=source,
                    color_mode=ColorMode.RGB,
                    width=width,
                    height=height,
                    fps=fps,
                    warmup_s=1,
                    fourcc=case['fourcc'],
                    backend=case['backend'],
                )
                preview_camera = OpenCVCamera(config)
                preview_camera.connect()
                persist_camera_runtime_selection(camera, device)
                return preview_camera
            except Exception as exc:
                last_error = exc
                try:
                    if preview_camera is not None:
                        preview_camera.disconnect()
                except Exception:
                    pass
    raise HTTPException(status_code=503, detail=f'camera open failed: {last_error}')


def read_preview_frame(capture, timeout_s: float = 1.5):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        ok, frame = capture.read()
        if ok and frame is not None:
            return frame
        time.sleep(0.05)
    return None


def system_status() -> dict[str, object]:
    runtime = read_runtime_env()
    cuda_available, gpu_name = probe_cuda()
    active_camera = preferred_camera(runtime)
    return {
        'is_orin': os.uname().machine == 'aarch64',
        'project_root': str(PROJECT_ROOT),
        'env_path': str(ENV_PATH),
        'data_root': str(DATA_ROOT),
        'output_root': str(OUTPUT_ROOT),
        'python_version': probe_python_version(),
        'cuda_available': cuda_available,
        'gpu_name': gpu_name,
        'runtime_env_file': str(DEVICE_ENV_FILE),
        'tty_devices': list_tty_devices(),
        'video_devices': list_video_devices(),
        'camera_type': active_camera.camera_type,
        'camera_name': active_camera.camera_name,
        'camera_index_or_path': active_camera.camera_index_or_path,
        'camera_width': active_camera.camera_width,
        'camera_height': active_camera.camera_height,
        'camera_fps': active_camera.camera_fps,
        **runtime.model_dump(),
    }


def read_dataset_info(dataset_dir: Path) -> dict[str, object]:
    info_path = dataset_dir / 'meta' / 'info.json'
    if not info_path.exists():
        return {}
    try:
        return json.loads(info_path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return {}


def read_dataset_runtime_meta(dataset_dir: Path) -> dict[str, object]:
    meta_path = dataset_dir / 'meta' / XR_DATASET_META_NAME
    if not meta_path.exists():
        return {}
    try:
        return json.loads(meta_path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return {}


def read_model_runtime_meta(model_dir: Path) -> dict[str, object]:
    meta_path = model_dir / XR_MODEL_META_NAME
    if not meta_path.exists():
        return {}
    try:
        return json.loads(meta_path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return {}


def infer_task_class_from_name(name: str) -> str:
    return 'sorting' if 'sort' in name.lower() else 'pick_and_place'


def resolve_task_class(meta: dict[str, object], *, fallback_name: str) -> str:
    task_class = str(meta.get('task_class') or '').strip()
    if task_class:
        return task_class
    return infer_task_class_from_name(fallback_name)


def extract_image_keys(feature_keys: set[str]) -> list[str]:
    image_keys = []
    for key in sorted(feature_keys):
        if key.startswith('observation.images.'):
            image_keys.append(key.removeprefix('observation.images.'))
        elif key == 'observation.image':
            image_keys.append('external')
    return image_keys


def infer_vision_category(image_keys: list[str]) -> tuple[str, str]:
    unique_keys = list(dict.fromkeys(image_keys))
    if len(unique_keys) >= 2:
        return 'dual', '双摄像头'
    if unique_keys == ['wrist']:
        return 'wrist', '腕部摄像头'
    if unique_keys:
        return 'external', '外部摄像头'
    return 'state_only', '无图'


def infer_dataset_profile(features: dict[str, object]) -> dict[str, object]:
    feature_keys = set(features.keys())
    has_images = any(key.startswith('observation.images.') or key == 'observation.image' for key in feature_keys)
    image_keys = extract_image_keys(feature_keys)
    vision_category, vision_label = infer_vision_category(image_keys)
    has_state = 'observation.state' in feature_keys
    has_env_state = 'observation.environment_state' in feature_keys
    rename_map: dict[str, str] = {}
    train_mode = 'unsupported'
    train_label = '暂不支持'
    if has_images:
        train_mode = 'wrist_rgb_act'
        train_label = f'{vision_label}训练'
    elif has_env_state or has_state:
        train_mode = 'state_only_act'
        train_label = '无图训练'
        if has_state and not has_env_state:
            rename_map = {'observation.state': 'observation.environment_state'}
    return {
        'has_images': has_images,
        'image_keys': image_keys,
        'vision_category': vision_category,
        'vision_label': vision_label,
        'has_state': has_state,
        'has_env_state': has_env_state,
        'train_mode': train_mode,
        'train_label': train_label,
        'rename_map': rename_map,
    }


def scan_datasets() -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    if not DATA_ROOT.exists():
        return items
    for namespace in sorted(p for p in DATA_ROOT.iterdir() if p.is_dir()):
        for dataset_dir in sorted(p for p in namespace.iterdir() if p.is_dir()):
            repo_id = f'{namespace.name}/{dataset_dir.name}'
            info = read_dataset_info(dataset_dir)
            runtime_meta = read_dataset_runtime_meta(dataset_dir)
            profile = infer_dataset_profile(info.get('features', {}))
            items.append({
                'id': repo_id.replace('/', '__'),
                'task_class': resolve_task_class(runtime_meta, fallback_name=repo_id),
                'repo_id': repo_id,
                'local_path': str(dataset_dir),
                'task_label': str(runtime_meta.get('task_label') or dataset_dir.name.replace('_', ' ')),
                'episode_count': int(info.get('total_episodes') or len(list(dataset_dir.glob('episodes/*')))),
                'record_fps': int(round(float(info.get('fps') or 0))) if info.get('fps') else None,
                'notes': 'filesystem scan',
                'created_at': datetime.utcfromtimestamp(dataset_dir.stat().st_mtime).isoformat(timespec='seconds') + 'Z',
                **profile,
            })
    return sorted(items, key=lambda item: item['created_at'], reverse=True)


def get_model_pins() -> dict[str, str]:
    with db() as conn:
        rows = conn.execute('SELECT task_class, model_id FROM model_pins').fetchall()
    return {row['task_class']: row['model_id'] for row in rows}


def build_model_policy_path(model_dir: Path) -> Path | None:
    candidates = [model_dir / 'checkpoints' / 'last' / 'pretrained_model']
    checkpoints_dir = model_dir / 'checkpoints'
    if checkpoints_dir.exists():
        numbered = sorted(
            [path for path in checkpoints_dir.iterdir() if path.is_dir() and path.name.isdigit()],
            key=lambda path: int(path.name),
            reverse=True,
        )
        candidates.extend(path / 'pretrained_model' for path in numbered)
    for candidate in candidates:
        if (candidate / 'config.json').exists() and (candidate / 'model.safetensors').exists():
            return candidate
    return None


def read_model_config(policy_path: Path | None) -> dict[str, object]:
    if policy_path is None:
        return {}
    config_path = policy_path / 'config.json'
    if not config_path.exists():
        return {}
    try:
        return json.loads(config_path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return {}


def infer_model_profile(config: dict[str, object]) -> dict[str, object]:
    features = config.get('input_features') if isinstance(config.get('input_features'), dict) else {}
    feature_keys = set(features.keys()) if isinstance(features, dict) else set()
    has_images = any(key.startswith('observation.images.') or key == 'observation.image' for key in feature_keys)
    image_keys = extract_image_keys(feature_keys)
    vision_category, vision_label = infer_vision_category(image_keys)
    has_state = 'observation.state' in feature_keys
    has_env_state = 'observation.environment_state' in feature_keys
    rename_map: dict[str, str] = {}
    run_mode = 'unsupported'
    run_label = '暂不支持执行'
    if vision_category == 'wrist':
        run_mode = 'wrist_rgb_rollout'
        run_label = '腕部摄像头执行'
    elif vision_category == 'external':
        run_mode = 'external_rgb_rollout'
        run_label = '外部摄像头执行'
    elif vision_category == 'dual':
        run_label = '双摄执行待接入'
    elif has_state or has_env_state:
        run_mode = 'state_only_rollout'
        run_label = '无图执行'
        if has_env_state:
            rename_map = {'observation.state': 'observation.environment_state'}
    return {
        'has_images': has_images,
        'image_keys': image_keys,
        'vision_category': vision_category,
        'vision_label': vision_label,
        'has_state': has_state,
        'has_env_state': has_env_state,
        'policy_type': str(config.get('type') or ''),
        'run_mode': run_mode,
        'run_label': run_label,
        'rename_map': rename_map,
    }


def scan_models() -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    pins = get_model_pins()
    dataset_entries = scan_datasets()
    datasets_by_policy_repo: dict[str, dict[str, object]] = {}
    for dataset_entry in dataset_entries:
        artifacts = build_train_defaults(
            str(dataset_entry['repo_id']),
            str(dataset_entry.get('train_mode') or 'unsupported'),
            str(dataset_entry.get('vision_category') or 'state_only'),
        )
        datasets_by_policy_repo[artifacts['policy_repo_id']] = dataset_entry
    train_root = OUTPUT_ROOT / 'train'
    if not train_root.exists():
        return items
    for model_dir in sorted(p for p in train_root.iterdir() if p.is_dir()):
        policy_path = build_model_policy_path(model_dir)
        config = read_model_config(policy_path)
        profile = infer_model_profile(config)
        policy_repo_id = f'local/{model_dir.name}'
        runtime_meta = read_model_runtime_meta(model_dir)
        matched_dataset = datasets_by_policy_repo.get(policy_repo_id)
        task_class = resolve_task_class(runtime_meta, fallback_name=model_dir.name)
        if matched_dataset and not str(runtime_meta.get('task_class') or '').strip():
            task_class = str(matched_dataset.get('task_class') or task_class)
        items.append({
            'id': model_dir.name,
            'task_class': task_class,
            'dataset_id': matched_dataset.get('repo_id') if matched_dataset else None,
            'policy_repo_id': policy_repo_id,
            'output_dir': str(model_dir),
            'policy_path': str(policy_path) if policy_path else '',
            'status': 'ready' if policy_path else ('empty' if not any(model_dir.iterdir()) else 'incomplete'),
            'steps': 0,
            'pinned': pins.get(task_class) == model_dir.name,
            'created_at': datetime.utcfromtimestamp(model_dir.stat().st_mtime).isoformat(timespec='seconds') + 'Z',
            'recommended_execute_fps': matched_dataset.get('record_fps') if matched_dataset else None,
            **profile,
        })
    return sorted(items, key=lambda item: item['created_at'], reverse=True)


def get_model_entry(model_id: str) -> dict[str, object]:
    for item in scan_models():
        if str(item['id']) == model_id:
            return item
    raise HTTPException(status_code=404, detail=f'模型不存在: {model_id}')


def default_task_text(task_class: str) -> str:
    return {
        'pick_and_place': 'pick and place',
        'sorting': 'sorting',
    }.get(task_class, task_class.replace('_', ' '))


def ensure_model_deletable(model_id: str) -> Path:
    active_rows = active_jobs_by_kind({'train', 'execute'})
    if active_rows:
        titles = '，'.join(str(row['title']) for row in active_rows)
        raise HTTPException(status_code=409, detail=f'当前存在运行中的训练或执行任务: {titles}。请先停止任务后再删除模型。')

    model_path = (OUTPUT_ROOT / 'train' / model_id).resolve()
    train_root = (OUTPUT_ROOT / 'train').resolve()
    try:
        model_path.relative_to(train_root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail='模型路径非法，已拒绝删除。') from exc

    if not model_path.exists() or not model_path.is_dir():
        raise HTTPException(status_code=404, detail=f'模型不存在: {model_id}')

    return model_path


def delete_model(model_id: str) -> dict[str, object]:
    model_path = ensure_model_deletable(model_id)
    shutil.rmtree(model_path)
    with db() as conn:
        conn.execute('DELETE FROM model_pins WHERE model_id = ?', (model_id,))
        conn.commit()
    return {'ok': True, 'model_id': model_id, 'output_dir': str(model_path)}


def build_record_defaults(task_class: str, record_mode: str) -> dict[str, str]:
    suffix = {
        'wrist': 'wrist_camera',
        'external': 'external_camera',
        'dual': 'dual_camera',
        'wrist_rgb': 'wrist_camera',
        'state_only': 'state_action',
    }.get(record_mode, 'camera_record')
    dataset_slug = f'{task_class}_{suffix}'.replace('-', '_')
    return {
        'record_mode': record_mode,
        'dataset_repo_id': f'local/{dataset_slug}',
    }


def build_train_defaults(dataset_repo_id: str, train_mode: str, vision_category: str = 'state_only') -> dict[str, str]:
    dataset_slug = (dataset_repo_id.split('/', 1)[-1] if '/' in dataset_repo_id else dataset_repo_id).replace('/', '_')
    if train_mode == 'state_only_act':
        suffix = 'act_state_only'
    elif vision_category == 'external':
        suffix = 'act_external_rgb'
    elif vision_category == 'dual':
        suffix = 'act_dual_rgb'
    else:
        suffix = 'act_wrist_rgb'
    model_slug = f'{dataset_slug}_{suffix}'
    return {
        'policy_repo_id': f'local/{model_slug}',
        'output_dir': str(OUTPUT_ROOT / 'train' / model_slug),
    }


def write_model_runtime_meta(output_dir: str | Path, *, task_class: str, dataset_repo_id: str) -> None:
    model_dir = Path(output_dir)
    model_dir.mkdir(parents=True, exist_ok=True)
    meta_path = model_dir / XR_MODEL_META_NAME
    payload = {
        'task_class': task_class,
        'dataset_repo_id': dataset_repo_id,
        'updated_at': utc_now(),
    }
    meta_path.write_text(json.dumps(payload, ensure_ascii=True, indent=2) + '\n', encoding='utf-8')


def get_dataset_entry(repo_id: str) -> dict[str, object]:
    for item in scan_datasets():
        if str(item['repo_id']) == repo_id:
            return item
    raise HTTPException(status_code=404, detail=f'训练数据集不存在: {repo_id}')


def record_control_dir(job_id: str) -> Path:
    return RECORD_CONTROL_ROOT / job_id


def record_control_status_path(job_id: str) -> Path:
    return record_control_dir(job_id) / 'status.json'


def record_control_signal_path(job_id: str, action: str) -> Path:
    return record_control_dir(job_id) / f'{action}.signal'


def ensure_record_control_dir(job_id: str) -> Path:
    path = record_control_dir(job_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_record_control_status(job_id: str) -> dict[str, object]:
    path = record_control_status_path(job_id)
    if not path.exists():
        row = job_row(job_id)
        return {
            'job_id': job_id,
            'phase': 'idle',
            'current_episode': 0,
            'num_episodes': 0,
            'recorded_episodes': 0,
            'dataset_repo_id': '',
            'record_mode': '',
            'message': '当前还没有录制控制状态。',
            'job_status': row['status'] if row else 'missing',
        }
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        payload = {
            'job_id': job_id,
            'phase': 'unknown',
            'current_episode': 0,
            'num_episodes': 0,
            'recorded_episodes': 0,
            'dataset_repo_id': '',
            'record_mode': '',
            'message': '录制控制状态文件损坏。',
        }
    row = job_row(job_id)
    payload['job_status'] = row['status'] if row else 'missing'
    if row:
        row_status = str(row['status'] or '')
        if row_status == 'succeeded':
            payload['phase'] = 'completed'
            if not str(payload.get('message') or '').strip():
                payload['message'] = '录制已完成。'
        elif row_status == 'stopped':
            payload['phase'] = 'stopped'
            if not str(payload.get('message') or '').strip():
                payload['message'] = '录制已停止。'
        elif row_status == 'failed':
            payload['phase'] = 'failed'
            if not str(payload.get('message') or '').strip():
                payload['message'] = '录制失败，请检查日志。'
    return payload


def touch_record_control_signal(job_id: str, action: str) -> dict[str, object]:
    row = job_row(job_id)
    if row is None or row['kind'] != 'record':
        raise HTTPException(status_code=404, detail='未找到对应的录制任务。')
    normalized_action = 'save' if action == 'stop' else action
    if normalized_action not in {'start', 'save', 'discard'}:
        raise HTTPException(status_code=400, detail=f'不支持的录制控制动作: {action}')
    ensure_record_control_dir(job_id)
    record_control_signal_path(job_id, normalized_action).write_text(utc_now(), encoding='utf-8')
    return read_record_control_status(job_id)


def active_jobs_by_kind(kinds: set[str]) -> list[sqlite3.Row]:
    return [row for row in active_job_rows() if str(row['kind']) in kinds]


def ensure_dataset_deletable(repo_id: str) -> Path:
    active_rows = active_jobs_by_kind({'record', 'train'})
    if active_rows:
        titles = '，'.join(str(row['title']) for row in active_rows)
        raise HTTPException(status_code=409, detail=f'当前存在运行中的录制或训练任务: {titles}。请先停止任务后再删除数据集。')

    if not repo_id or '/' not in repo_id:
        raise HTTPException(status_code=400, detail='仅支持删除本地数据集 repo_id，例如 local/example_dataset。')

    dataset_path = (DATA_ROOT / repo_id).resolve()
    data_root = DATA_ROOT.resolve()
    try:
        dataset_path.relative_to(data_root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail='数据集路径非法，已拒绝删除。') from exc

    if not dataset_path.exists() or not dataset_path.is_dir():
        raise HTTPException(status_code=404, detail=f'数据集不存在: {repo_id}')

    return dataset_path


def delete_dataset(repo_id: str) -> dict[str, object]:
    dataset_path = ensure_dataset_deletable(repo_id)
    shutil.rmtree(dataset_path)
    return {'ok': True, 'repo_id': repo_id, 'local_path': str(dataset_path)}


RUNNING: dict[str, RunningJob] = {}
RUNNING_LOCK = threading.RLock()
JOB_RESOURCE_GROUPS: dict[str, set[str]] = {
    'teleop': {'serial'},
    'record': {'serial'},
    'calibrate': {'serial'},
    'train': {'train'},
    'execute': {'serial'},
    'sync': {'sync'},
}
SERIAL_JOB_PATTERNS: dict[str, tuple[str, ...]] = {
    'teleop': (
        'xr_teleop.sh',
        'teleop_so101.sh',
        'teleop_so101_local_calibration.py',
    ),
    'record': (
        'xr_record_visual.sh',
        'record_visual_so101_local_calibration.py',
        'xr_record_control.py',
        '04_record_so101.sh',
        '05_record_so101_wrist_rgb.sh',
    ),
    'calibrate': (
        '02_calibrate_so101.sh',
        'calibrate_so101.sh',
        'calibrate_so101_range_only.py',
    ),
}

PREVIEW_STREAM_LOCK = threading.Lock()
PREVIEW_STREAMS: dict[str, dict[str, object]] = {}
TELEOP_CAMERA_STREAM_LOCK = threading.Lock()
TELEOP_CAMERA_STREAM: dict[str, object] = {
    'active': False,
    'primary_role': '',
    'roles': {},
    'stop_event': None,
    'worker': None,
}
RECORD_CAMERA_STREAM_LOCK = threading.Lock()
RECORD_CAMERA_STREAM: dict[str, object] = {
    'active': False,
    'record_mode': '',
    'primary_role': '',
    'roles': {},
    'stop_event': None,
    'worker': None,
}
EXECUTE_CAMERA_STREAM_LOCK = threading.Lock()
EXECUTE_CAMERA_STREAM: dict[str, object] = {
    'active': False,
    'run_mode': '',
    'primary_role': '',
    'roles': {},
    'stop_event': None,
    'worker': None,
}


def insert_job(job_id: str, kind: str, title: str, log_path: str, pid: int) -> None:
    with db() as conn:
        conn.execute(
            'INSERT INTO job_runs (id, kind, title, status, pid, log_path, started_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
            (job_id, kind, title, 'running', pid, log_path, utc_now()),
        )
        conn.commit()


def finish_job(job_id: str, status: str, exit_code: int | None) -> None:
    with db() as conn:
        conn.execute(
            'UPDATE job_runs SET status = ?, exit_code = ?, ended_at = ? WHERE id = ?',
            (status, exit_code, utc_now(), job_id),
        )
        conn.commit()
    cleanup_runtime_history()


def mark_job_status(job_id: str, status: str) -> None:
    with db() as conn:
        conn.execute('UPDATE job_runs SET status = ? WHERE id = ?', (status, job_id))
        conn.commit()


def job_row(job_id: str):
    with db() as conn:
        return conn.execute(
            'SELECT id, kind, title, status, pid, started_at, ended_at, exit_code, log_path FROM job_runs WHERE id = ?',
            (job_id,),
        ).fetchone()


def is_pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def job_resources(kind: str) -> set[str]:
    return JOB_RESOURCE_GROUPS.get(kind, set())


def jobs_conflict(kind_a: str, kind_b: str) -> bool:
    return bool(job_resources(kind_a) & job_resources(kind_b))


def active_job_rows() -> list[sqlite3.Row]:
    with db() as conn:
        rows = conn.execute(
            "SELECT id, kind, title, status, pid, started_at, ended_at, exit_code, log_path "
            "FROM job_runs WHERE status IN ('running', 'stopping') ORDER BY started_at DESC"
        ).fetchall()
    alive_rows: list[sqlite3.Row] = []
    for row in rows:
        if is_pid_alive(row['pid']):
            alive_rows.append(row)
        else:
            finish_job(row['id'], 'stopped', row['exit_code'])
    return alive_rows


def conflicting_active_job_rows(kind: str) -> list[sqlite3.Row]:
    return [row for row in active_job_rows() if jobs_conflict(kind, str(row['kind']))]


def first_active_job_title_for_resource(resource: str) -> str | None:
    for row in active_job_rows():
        if resource in job_resources(str(row['kind'])):
            return str(row['title'])
    return None


def format_job_conflict_message(kind: str, rows: list[sqlite3.Row]) -> str:
    resource_names = {
        'serial': '机械臂串口',
        'train': '训练资源',
    }
    resources = job_resources(kind)
    resource_text = '、'.join(resource_names.get(item, item) for item in sorted(resources)) or '当前资源'
    titles = '，'.join(str(row['title']) for row in rows)
    return f'当前已有占用{resource_text}的任务: {titles}'


def parse_fuser_pids(raw_text: str) -> list[int]:
    return sorted({int(pid) for pid in re.findall(r'\b\d+\b', raw_text)})


def read_pid_cmdline(pid: int) -> str:
    try:
        raw = Path(f'/proc/{pid}/cmdline').read_bytes()
    except OSError:
        return ''
    return raw.replace(b'\x00', b' ').decode('utf-8', errors='replace').strip()


def list_serial_holders(devices: list[str] | None = None) -> list[dict[str, object]]:
    device_list = devices or list_tty_devices()
    if not device_list:
        return []

    proc = subprocess.run(
        ['fuser', *device_list],
        capture_output=True,
        text=True,
        env=shell_env(),
    )
    pids = parse_fuser_pids((proc.stdout or '') + '\n' + (proc.stderr or ''))
    holders: list[dict[str, object]] = []
    for pid in pids:
        cmdline = read_pid_cmdline(pid)
        holders.append(
            {
                'pid': pid,
                'cmdline': cmdline,
                'project_process': str(PROJECT_ROOT) in cmdline,
            }
        )
    return holders


def format_serial_holders_message(holders: list[dict[str, object]], active_title: str | None = None) -> str:
    lines = ['检测前发现串口正被占用，请先停止当前任务后再执行 01 自动检测。']
    if active_title:
        lines.append(f'当前疑似占用任务: {active_title}')
    lines.append('')
    lines.append('占用进程:')
    for holder in holders:
        cmdline = str(holder.get('cmdline') or '').strip() or '[unknown]'
        lines.append(f"  pid={holder['pid']} cmd={cmdline}")
    lines.append('')
    lines.append('建议操作:')
    lines.append('  1. 先回到网页停止 03/04/05 等任务。')
    lines.append('  2. 若页面已经失去状态，再手动 kill 残留进程。')
    lines.append('  3. 确认 /dev/ttyUSB0 和 /dev/ttyUSB1 不再被占用后，重新执行 01。')
    return '\n'.join(lines)


def process_matches_job_kind(cmdline: str, job_kind: str) -> bool:
    if not cmdline:
        return False
    return any(token in cmdline for token in SERIAL_JOB_PATTERNS.get(job_kind, ()))


def child_pid_map() -> dict[int, list[int]]:
    proc = subprocess.run(
        ['ps', '-eo', 'pid=,ppid='],
        capture_output=True,
        text=True,
        env=shell_env(),
        check=False,
    )
    mapping: dict[int, list[int]] = {}
    for line in (proc.stdout or '').splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        pid, ppid = int(parts[0]), int(parts[1])
        mapping.setdefault(ppid, []).append(pid)
    return mapping


def descendant_pids(root_pid: int) -> list[int]:
    mapping = child_pid_map()
    result: list[int] = []
    stack = [root_pid]
    seen = {root_pid}
    while stack:
        current = stack.pop()
        for child in mapping.get(current, []):
            if child in seen:
                continue
            seen.add(child)
            result.append(child)
            stack.append(child)
    return result


def wait_for_pid_exit(pid: int, timeout_s: float) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if not is_pid_alive(pid):
            return True
        time.sleep(0.1)
    return not is_pid_alive(pid)


def kill_project_processes_for_job(job_kind: str) -> None:
    holders = list_serial_holders()
    for holder in holders:
        pid = int(holder['pid'])
        cmdline = str(holder.get('cmdline') or '')
        if str(PROJECT_ROOT) not in cmdline:
            continue
        if not process_matches_job_kind(cmdline, job_kind):
            continue
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                break
            if wait_for_pid_exit(pid, 0.8):
                break


def job_summary(job_id: str) -> dict[str, object]:
    with RUNNING_LOCK:
        running = RUNNING.get(job_id)
    if running:
        row = job_row(job_id)
        return {
            'id': running.id,
            'kind': running.kind,
            'title': running.title,
            'status': running.status,
            'pid': running.pid,
            'started_at': row['started_at'] if row else '',
            'ended_at': row['ended_at'] if row else None,
            'exit_code': running.exit_code,
            'log_path': str(running.log_path),
        }
    row = job_row(job_id)
    if row is None:
        raise KeyError(job_id)
    return dict(row)


def monitor_job(job: RunningJob) -> None:
    assert job.process.stdout is not None
    for line in job.process.stdout:
        with job.lock:
            job.lines.append(line)
            with job.log_path.open('a', encoding='utf-8') as handle:
                handle.write(line)
    exit_code = job.process.wait()
    status = 'stopped' if job.stop_requested else ('succeeded' if exit_code == 0 else 'failed')
    with RUNNING_LOCK:
        job.status = status
        job.exit_code = exit_code
        RUNNING.pop(job.id, None)
    if job.kind == 'teleop':
        stop_teleop_camera_stream(clear_preview=True)
    if job.kind == 'record':
        stop_record_camera_stream(clear_preview=True)
    if job.kind == 'execute':
        stop_execute_camera_stream(clear_preview=True)
    finish_job(job.id, status, exit_code)


def start_job(
    kind: str,
    title: str,
    command: str,
    extra_env: dict[str, str] | None = None,
    job_id: str | None = None,
) -> dict[str, object]:
    with RUNNING_LOCK:
        conflicts = conflicting_active_job_rows(kind)
        if conflicts:
            raise RuntimeError(format_job_conflict_message(kind, conflicts))
        job_id = job_id or str(uuid.uuid4())
        log_path = LOG_ROOT / f'{job_id}.log'
        proc = subprocess.Popen(
            ['bash', '-lc', f'cd {shlex.quote(str(PROJECT_ROOT))} && {command}'],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=shell_env(extra_env),
            preexec_fn=os.setsid,
        )
        job = RunningJob(job_id, kind, title, proc, log_path, proc.pid)
        RUNNING[job_id] = job
        insert_job(job_id, kind, title, str(log_path), proc.pid)
    threading.Thread(target=monitor_job, args=(job,), daemon=True).start()
    return job_summary(job_id)


def stop_job(job_id: str) -> dict[str, object]:
    with RUNNING_LOCK:
        job = RUNNING.get(job_id)
    row = job_row(job_id)
    if row is None:
        raise KeyError(job_id)

    pid = job.pid if job else row['pid']
    if not pid:
        return job_summary(job_id)

    try:
        pgid = os.getpgid(pid)
    except ProcessLookupError:
        finish_job(job_id, 'stopped', row['exit_code'])
        return job_summary(job_id)

    if job:
        job.stop_requested = True
        job.status = 'stopping'
    mark_job_status(job_id, 'stopping')

    for sig, wait_s in ((signal.SIGINT, 1.2), (signal.SIGTERM, 2.0), (signal.SIGKILL, 0.8)):
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            break
        try:
            if job:
                job.process.wait(timeout=wait_s)
                break
            else:
                time.sleep(wait_s)
                os.kill(pid, 0)
        except subprocess.TimeoutExpired:
            continue
        except ProcessLookupError:
            break

    if is_pid_alive(pid):
        for child_pid in descendant_pids(pid):
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.kill(child_pid, sig)
                except ProcessLookupError:
                    break
                if wait_for_pid_exit(child_pid, 0.6):
                    break

    if is_pid_alive(pid) or list_serial_holders():
        kill_project_processes_for_job(str(row['kind']))

    if job and job.process.poll() is None:
        return job_summary(job_id)

    finish_job(job_id, 'stopped', None)
    return job_summary(job_id)


def run_detect_and_set_ports(duration: float, ready_delay: float) -> dict[str, object]:
    calibration_sync = sync_managed_calibration_files()
    holders = list_serial_holders()
    if holders:
        active_title = first_active_job_title_for_resource('serial')
        raise HTTPException(
            status_code=409,
            detail={
                'message': '检测前发现串口被占用',
                'raw_output': format_serial_holders_message(
                    holders,
                    active_title,
                ),
                'holders': holders,
            },
        )
    detect_script = WORKFLOW_ROOT / 'scripts' / 'detect_so101_roles.py'
    if not detect_script.exists():
        raise HTTPException(status_code=500, detail={'message': '缺少主从机检测脚本', 'raw_output': str(detect_script)})

    proc = subprocess.run(
        [
            python_bin(),
            str(detect_script),
            '--duration',
            str(duration),
            '--auto-confirm',
            '--ready-delay',
            str(ready_delay),
        ],
        capture_output=True,
        text=True,
        env=shell_env(),
        cwd=str(PROJECT_ROOT),
        timeout=max(20.0, ready_delay + duration + 10.0),
    )
    output = ((proc.stdout or '') + (proc.stderr or '')).strip()
    leader_port, follower_port = parse_detected_ports(output)
    runtime_config = read_runtime_env()
    tty_devices = list_tty_devices()

    if proc.returncode == 0 and leader_port:
        runtime_config.leader_port = leader_port
        runtime_config.follower_port = follower_port
        write_runtime_env(runtime_config)
        runtime_config = ensure_default_camera_roles()
        warm_default_preview_streams(runtime_config)
    elif proc.returncode == 0:
        raise HTTPException(
            status_code=500,
            detail={
                'message': '动作检测已执行，但未解析出主从机端口',
                'raw_output': output,
            },
        )
    else:
        raise HTTPException(
            status_code=500,
            detail={
                'message': '主从机动作检测失败',
                'raw_output': output,
            },
        )

    return {
        'tty_devices': tty_devices,
        'video_devices': list_video_devices(),
        'runtime_config': runtime_config,
        'runtime_env_file': str(DEVICE_ENV_FILE),
        'calibration_sync': calibration_sync,
        'raw_output': output,
        'duration': duration,
        'ready_delay': ready_delay,
        'leader_port': runtime_config.leader_port,
        'follower_port': runtime_config.follower_port,
    }


@app.get('/api/system/status')
def get_system_status():
    return system_status()


@app.get('/')
def root():
    return {
        'name': 'XR SO101 Console API',
        'status': 'ok',
        'docs': '/docs',
        'health': '/api/health',
        'system_status': '/api/system/status',
    }


@app.get('/api/health')
def health():
    return {'status': 'ok'}


@app.post('/api/system/load-env')
def load_env_check():
    return system_status()


@app.post('/api/system/restart-all')
def restart_all_services():
    return trigger_console_restart()


@app.post('/api/system/sync')
def run_sync(payload: SyncRequest):
    if payload.target not in ['data', 'models'] or payload.direction not in ['pull', 'push']:
        raise HTTPException(status_code=400, detail="Invalid sync target or direction")
    command = f"make {payload.direction}-{payload.target}"
    title = f"{'推送' if payload.direction == 'push' else '拉取'}{'数据' if payload.target == 'data' else '模型'}"
    try:
        return start_job('sync', title, f"cd dev/edgekit-orin && {command}")
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post('/api/devices/detect')
def detect_devices(payload: DetectRequest):
    return run_detect_and_set_ports(payload.duration, payload.ready_delay)


@app.get('/api/devices/current')
def current_devices():
    return {'runtime_env_file': str(DEVICE_ENV_FILE), 'runtime_config': read_runtime_env()}


@app.get('/api/cameras')
def get_camera_candidates():
    return list_camera_candidates()


@app.get('/api/camera/preview/status')
def get_camera_preview_status():
    return preview_stream_status()


@app.get('/api/camera/preview/stream')
def camera_preview_stream(role: str = 'auto', camera_index_or_path: str | None = None):
    camera = resolve_preview_camera(role, camera_index_or_path)
    _, execute_entry = resolve_execute_preview_entry(camera)
    if execute_entry is not None:
        return StreamingResponse(
            execute_preview_stream_generator(camera),
            media_type='multipart/x-mixed-replace; boundary=frame',
        )
    _, record_entry = resolve_record_preview_entry(camera)
    if record_entry is not None:
        return StreamingResponse(
            record_preview_stream_generator(camera),
            media_type='multipart/x-mixed-replace; boundary=frame',
        )
    _, teleop_entry = resolve_teleop_preview_entry(camera)
    if teleop_entry is not None:
        return StreamingResponse(
            teleop_preview_stream_generator(camera),
            media_type='multipart/x-mixed-replace; boundary=frame',
        )
    return StreamingResponse(
        preview_stream_generator(camera),
        media_type='multipart/x-mixed-replace; boundary=frame',
    )


@app.post('/api/camera/preview/start')
def camera_preview_start(payload: PreviewRequest):
    camera = resolve_preview_camera(payload.role, payload.camera_index_or_path)
    return ensure_preview_stream(camera)


@app.post('/api/camera/preview/stop')
def camera_preview_stop(payload: PreviewRequest | None = None):
    camera = None
    if payload and (payload.camera_index_or_path or payload.role != 'auto'):
        with contextlib.suppress(HTTPException):
            camera = resolve_preview_camera(payload.role, payload.camera_index_or_path)
    return stop_preview_stream(camera)


@app.post('/api/cameras/assign')
def set_camera_role(payload: CameraAssignRequest):
    return {
        'saved': True,
        'runtime_env_file': str(DEVICE_ENV_FILE),
        'runtime_config': assign_camera_role(payload),
    }


@app.post('/api/devices/runtime')
def save_runtime_config(config: DeviceConfig):
    merged = merge_runtime_config(read_runtime_env(), config)
    write_runtime_env(merged)
    return {'saved': True, 'runtime_env_file': str(DEVICE_ENV_FILE), 'runtime_config': read_runtime_env()}


@app.post('/api/teleop/start')
def start_teleop():
    try:
        stop_preview_stream()
        stop_teleop_camera_stream(clear_preview=True)
        ensure_teleop_camera_stream(publish_fps=15)
        return start_job('teleop', 'SO101 遥操作', 'XR_HOLD_ON_ERROR=0 bash ./xr-workflow/scripts/xr_teleop.sh')
    except RuntimeError as exc:
        stop_teleop_camera_stream(clear_preview=True)
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post('/api/record/start')
def start_record(payload: RecordRequest):
    stop_preview_stream()
    stop_execute_camera_stream(clear_preview=True)
    record_mode = payload.record_mode if payload.record_mode in {'wrist', 'external', 'dual'} else 'wrist'
    ensure_record_camera_stream(record_mode, publish_fps=max(payload.fps, 12))
    defaults = build_record_defaults(payload.task_class, record_mode)
    dataset_repo_id = payload.dataset_repo_id or defaults['dataset_repo_id']
    episode_time_s = max(payload.episode_time_s, 0)
    job_id = str(uuid.uuid4())
    control_dir = ensure_record_control_dir(job_id)
    env = {
        'TASK': payload.task_label,
        'TASK_CLASS': payload.task_class,
        'DATASET_REPO_ID': dataset_repo_id,
        'NUM_EPISODES': str(payload.num_episodes),
        'EPISODE_TIME_S': str(episode_time_s),
        'FPS': str(payload.fps),
        'FORCE_CAMERA_FPS': '1' if payload.force_camera_fps else '0',
        'XR_RECORD_CONTROL_MODE': 'web',
        'XR_RECORD_CONTROL_DIR': str(control_dir),
        'RECORD_MODE': record_mode,
        'XR_RECORD_MODE_LABEL': record_mode,
        'XR_RECORD_USE_SHARED_CAMERA_STREAM': '1',
        'XR_RECORD_SHARED_CAMERA_ROOT': str(RECORD_PREVIEW_ROOT),
    }
    command = 'XR_HOLD_ON_ERROR=0 bash ./xr-workflow/scripts/xr_record_visual.sh'
    title = {
        'wrist': f'录制 腕部摄像头 {dataset_repo_id}',
        'external': f'录制 外部摄像头 {dataset_repo_id}',
        'dual': f'录制 双摄像头 {dataset_repo_id}',
    }[record_mode]
    try:
        return start_job('record', title, command, env, job_id=job_id)
    except RuntimeError as exc:
        stop_record_camera_stream(clear_preview=True)
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get('/api/record/{job_id}/control')
def get_record_control(job_id: str):
    return read_record_control_status(job_id)


@app.post('/api/record/{job_id}/episodes/start')
def start_record_episode(job_id: str):
    return touch_record_control_signal(job_id, 'start')


@app.post('/api/record/{job_id}/episodes/stop')
def stop_record_episode(job_id: str):
    return touch_record_control_signal(job_id, 'stop')


@app.post('/api/record/{job_id}/episodes/save')
def save_record_episode(job_id: str):
    return touch_record_control_signal(job_id, 'save')


@app.post('/api/record/{job_id}/episodes/discard')
def discard_record_episode(job_id: str):
    return touch_record_control_signal(job_id, 'discard')


@app.post('/api/train/start')
def start_train(payload: TrainRequest):
    dataset_entry = get_dataset_entry(payload.dataset_repo_id)
    train_mode = str(dataset_entry.get('train_mode') or 'unsupported')
    if train_mode == 'unsupported':
        raise HTTPException(status_code=400, detail=f'当前数据集不支持自动训练: {payload.dataset_repo_id}')
    defaults = build_train_defaults(payload.dataset_repo_id, train_mode, str(dataset_entry.get('vision_category') or 'state_only'))
    policy_repo_id = payload.policy_repo_id or defaults['policy_repo_id']
    output_dir = payload.output_dir or defaults['output_dir']
    rename_map = dataset_entry.get('rename_map') or {}
    train_label = str(dataset_entry.get('train_label') or 'ACT')
    task_class = str(dataset_entry.get('task_class') or payload.task_class or 'pick_and_place')
    env = {
        'DATASET_REPO_ID': payload.dataset_repo_id,
        'DATASET_ROOT': str(dataset_entry.get('local_path') or ''),
        'POLICY_REPO_ID': policy_repo_id,
        'POLICY_TYPE': 'act',
        'BATCH_SIZE': str(payload.batch_size),
        'STEPS': str(payload.steps),
        'POLICY_DEVICE': payload.policy_device,
        'WANDB_ENABLE': 'false',
        'PUSH_TO_HUB': 'false',
        'OUTPUT_DIR': output_dir,
        'RENAME_MAP_JSON': json.dumps(rename_map, ensure_ascii=True) if rename_map else '',
    }
    try:
        env['JOB_NAME'] = Path(output_dir).name
        return start_job('train', f'训练 {train_label} {policy_repo_id}', 'XR_HOLD_ON_ERROR=0 bash ./xr-workflow/scripts/xr_train_act.sh', env)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post('/api/models/{model_id}/execute')
def start_model_execute(model_id: str, payload: ExecuteRequest):
    stop_preview_stream()
    stop_execute_camera_stream(clear_preview=True)
    model_entry = get_model_entry(model_id)
    if str(model_entry.get('status')) != 'ready':
        raise HTTPException(status_code=400, detail=f'当前模型尚未准备好执行: {model_id}')
    run_mode = str(model_entry.get('run_mode') or 'unsupported')
    if run_mode == 'unsupported':
        raise HTTPException(status_code=400, detail=f'当前模型不支持自动执行: {model_id}')

    task_text = payload.task.strip() or default_task_text(str(model_entry.get('task_class') or 'pick_and_place'))
    rename_map = model_entry.get('rename_map') or {}
    execute_camera_role = ''
    execute_camera_name = ''
    if run_mode == 'wrist_rgb_rollout':
        execute_camera_role = 'wrist'
        execute_camera_name = 'wrist'
    elif run_mode == 'external_rgb_rollout':
        execute_camera_role = 'external'
        execute_camera_name = 'external'
    dataset_root = ''
    dataset_repo_id = str(model_entry.get('dataset_id') or '')
    if dataset_repo_id:
        try:
            dataset_root = str(get_dataset_entry(dataset_repo_id).get('local_path') or '')
        except HTTPException:
            dataset_root = ''
    env = {
        'POLICY_PATH': str(model_entry.get('policy_path') or ''),
        'POLICY_DEVICE': payload.policy_device,
        'TASK': task_text,
        'EXECUTE_DURATION_S': str(payload.duration_s),
        'EXECUTE_FPS': str(payload.fps),
        'MODEL_HAS_IMAGES': '1' if bool(model_entry.get('has_images')) else '0',
        'EXECUTE_CAMERA_ROLE': execute_camera_role,
        'EXECUTE_CAMERA_NAME': execute_camera_name,
        'RENAME_MAP_JSON': json.dumps(rename_map, ensure_ascii=True) if rename_map else '',
        'DATASET_REPO_ID': dataset_repo_id,
        'DATASET_ROOT': dataset_root,
    }
    if bool(model_entry.get('has_images')) and run_mode in {'wrist_rgb_rollout', 'external_rgb_rollout'}:
        ensure_execute_camera_stream(run_mode, publish_fps=max(payload.fps, 12))
        env['XR_EXECUTE_USE_SHARED_CAMERA_STREAM'] = '1'
        env['XR_EXECUTE_SHARED_CAMERA_ROOT'] = str(EXECUTE_PREVIEW_ROOT)
    title = f"执行 {model_entry['policy_repo_id']}"
    try:
        return start_job('execute', title, 'XR_HOLD_ON_ERROR=0 bash ./xr-workflow/scripts/xr_run_policy.sh', env)
    except RuntimeError as exc:
        stop_execute_camera_stream(clear_preview=True)
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get('/api/jobs')
def get_jobs():
    with db() as conn:
        rows = conn.execute('SELECT id, kind, title, status, started_at, ended_at, exit_code, log_path FROM job_runs ORDER BY started_at DESC LIMIT 50').fetchall()
    items = [dict(row) for row in rows]
    with RUNNING_LOCK:
        running_ids = [running.id for running in RUNNING.values()]
    for running_id in running_ids:
        items = [job_summary(running_id)] + [item for item in items if item['id'] != running_id]
    return items


@app.get('/api/jobs/{job_id}')
def get_job(job_id: str):
    summary = job_summary(job_id)
    with RUNNING_LOCK:
        running = RUNNING.get(job_id)
    if running:
        with running.lock:
            logs = list(running.lines)
    else:
        path = Path(summary['log_path'])
        logs = path.read_text(encoding='utf-8').splitlines(True)[-500:] if path.exists() else []
    return {**summary, 'logs': logs}


@app.post('/api/jobs/{job_id}/stop')
def stop_job_endpoint(job_id: str):
    return stop_job(job_id)


@app.post('/api/jobs/clear')
def clear_jobs_endpoint():
    return clear_finished_job_history()


@app.websocket('/api/jobs/{job_id}/logs')
async def stream_logs(websocket: WebSocket, job_id: str):
    await websocket.accept()
    offset = 0
    try:
        while True:
            detail = get_job(job_id)
            lines = detail['logs'][offset:]
            for line in lines:
                await websocket.send_text(line)
            offset = len(detail['logs'])
            if detail['status'] in {'succeeded', 'failed', 'stopped'} and not lines:
                await websocket.send_text('[job-status] ' + detail['status'])
                break
            await asyncio.sleep(0.4)
    except WebSocketDisconnect:
        return


@app.get('/api/tasks')
def get_tasks():
    with db() as conn:
        rows = conn.execute('SELECT id, name, slug, description, created_at FROM task_classes ORDER BY created_at ASC').fetchall()
    return [dict(row) for row in rows]


@app.post('/api/tasks')
def save_task(payload: CreateTaskRequest):
    with db() as conn:
        conn.execute('INSERT INTO task_classes (id, name, slug, description, created_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT(slug) DO UPDATE SET name=excluded.name, description=excluded.description', (payload.slug, payload.name, payload.slug, payload.description, utc_now()))
        conn.commit()
        row = conn.execute('SELECT id, name, slug, description, created_at FROM task_classes WHERE slug = ?', (payload.slug,)).fetchone()
    return dict(row)


@app.put('/api/tasks/{task_id}')
def update_task(task_id: str, payload: UpdateTaskRequest):
    with db() as conn:
        conn.execute(
            'UPDATE task_classes SET name = ?, description = ? WHERE id = ?',
            (payload.name, payload.description, task_id),
        )
        conn.commit()
        row = conn.execute(
            'SELECT id, name, slug, description, created_at FROM task_classes WHERE id = ?',
            (task_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f'任务类不存在: {task_id}')
    return dict(row)


@app.get('/api/datasets')
def get_datasets():
    return scan_datasets()


@app.delete('/api/datasets/{dataset_id}')
def delete_dataset_endpoint(dataset_id: str, repo_id: str):
    return delete_dataset(repo_id)


@app.get('/api/models')
def get_models():
    return scan_models()


@app.delete('/api/models/{model_id}')
def delete_model_endpoint(model_id: str):
    return delete_model(model_id)


@app.post('/api/models/{model_id}/pin')
def pin_model(model_id: str, task_class: str):
    with db() as conn:
        conn.execute('INSERT INTO model_pins (task_class, model_id, updated_at) VALUES (?, ?, ?) ON CONFLICT(task_class) DO UPDATE SET model_id=excluded.model_id, updated_at=excluded.updated_at', (task_class, model_id, utc_now()))
        conn.commit()
    return {'ok': True, 'task_class': task_class, 'model_id': model_id}


@app.get('/api/camera/preview')
def camera_preview(role: str = 'auto', camera_index_or_path: str | None = None):
    camera = resolve_preview_camera(role, camera_index_or_path)
    if camera.camera_type == 'none' or not camera.camera_index_or_path:
        raise HTTPException(status_code=404, detail='camera not configured')
    import cv2  # type: ignore
    preview_camera = open_lerobot_preview_camera(camera)
    try:
        first_frame = preview_camera.read()
    except Exception as exc:
        try:
            preview_camera.disconnect()
        except Exception:
            pass
        raise HTTPException(status_code=503, detail=f'camera frame read failed: {exc}') from exc
    try:
        success, encoded = cv2.imencode('.jpg', cv2.cvtColor(first_frame, cv2.COLOR_RGB2BGR))
        if not success:
            raise HTTPException(status_code=503, detail='camera frame encode failed')
        return Response(content=encoded.tobytes(), media_type='image/jpeg')
    finally:
        preview_camera.disconnect()


if __name__ == '__main__':
    import uvicorn
    host = os.environ.get('XR_CONSOLE_API_HOST', '0.0.0.0')
    port = int(os.environ.get('XR_CONSOLE_API_PORT') or os.environ.get('PORT') or '8001')
    uvicorn.run('api.main:app', host=host, port=port, reload=False)
