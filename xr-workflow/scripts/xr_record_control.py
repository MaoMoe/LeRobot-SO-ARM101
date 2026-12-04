#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import select
import sys
import termios
import tty
from pathlib import Path

from lerobot.utils.robot_utils import precise_sleep


class _NullStopMonitor:
    def poll_action(self) -> str | None:
        return None

    def close(self) -> None:
        return None


class _WebStopMonitor:
    def __init__(self, control_dir: Path):
        self.control_dir = control_dir
        self._clear_signals()

    def _signal_path(self, name: str) -> Path:
        return self.control_dir / f'{name}.signal'

    def _clear_signal(self, name: str) -> None:
        try:
            self._signal_path(name).unlink()
        except FileNotFoundError:
            pass

    def _clear_signals(self) -> None:
        for name in ('save', 'discard', 'stop'):
            self._clear_signal(name)

    def _consume_signal(self, name: str) -> bool:
        path = self._signal_path(name)
        if not path.exists():
            return False
        self._clear_signal(name)
        return True

    def poll_action(self) -> str | None:
        if self._consume_signal('discard'):
            return 'discard'
        if self._consume_signal('save') or self._consume_signal('stop'):
            return 'save'
        return None

    def close(self) -> None:
        self._clear_signals()


class _TTYStopMonitor:
    def __init__(self) -> None:
        self.fd = sys.stdin.fileno()
        self._attrs = termios.tcgetattr(self.fd)
        tty.setcbreak(self.fd)

    def poll_action(self) -> str | None:
        ready, _, _ = select.select([self.fd], [], [], 0)
        if not ready:
            return None
        char = os.read(self.fd, 1).decode('utf-8', errors='ignore')
        if char == ' ':
            return 'save'
        if char.lower() == 'd':
            return 'discard'
        return None

    def close(self) -> None:
        termios.tcsetattr(self.fd, termios.TCSADRAIN, self._attrs)


class XRRecordControl:
    def __init__(self, *, num_episodes: int, episode_time_s: float, dataset_repo_id: str, record_mode: str):
        self.num_episodes = num_episodes
        self.episode_time_s = episode_time_s
        self.dataset_repo_id = dataset_repo_id
        self.record_mode = record_mode
        self.auto_confirm = os.environ.get('XR_AUTO_CONFIRM_RECORD', '0') == '1'
        control_dir_raw = os.environ.get('XR_RECORD_CONTROL_DIR', '').strip()
        self.control_dir = Path(control_dir_raw) if control_dir_raw else None
        self.web_mode = self.control_dir is not None and os.environ.get('XR_RECORD_CONTROL_MODE', '') == 'web'
        self.ready_delay = float(os.environ.get('XR_AUTO_CONFIRM_RECORD_READY_DELAY', '2.0') or 2.0)
        if self.control_dir is not None:
            self.control_dir.mkdir(parents=True, exist_ok=True)

    def _write_status(
        self,
        *,
        phase: str,
        current_episode: int,
        recorded_episodes: int,
        message: str,
    ) -> None:
        if self.control_dir is None:
            return
        payload = {
            'phase': phase,
            'current_episode': current_episode,
            'num_episodes': self.num_episodes,
            'recorded_episodes': recorded_episodes,
            'dataset_repo_id': self.dataset_repo_id,
            'record_mode': self.record_mode,
            'message': message,
        }
        (self.control_dir / 'status.json').write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding='utf-8')

    def _consume_signal(self, name: str) -> bool:
        if self.control_dir is None:
            return False
        path = self.control_dir / f'{name}.signal'
        if not path.exists():
            return False
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return True

    def _consume_record_action(self) -> str | None:
        if self._consume_signal('discard'):
            return 'discard'
        if self._consume_signal('save') or self._consume_signal('stop'):
            return 'save'
        return None

    def wait_for_episode_start(self, episode_idx: int, recorded_episodes: int) -> None:
        current_episode = episode_idx + 1
        prompt = f'Press ENTER to start episode {current_episode}/{self.num_episodes} (duration={self.episode_time_s:.1f}s)...'
        if self.web_mode:
            self._consume_signal('stop')
            self._consume_signal('save')
            self._consume_signal('discard')
            self._consume_signal('start')
            self._write_status(
                phase='waiting_start',
                current_episode=current_episode,
                recorded_episodes=recorded_episodes,
                message=f'第 {current_episode}/{self.num_episodes} 集已就绪，请点击“开始当前”。',
            )
            print(prompt)
            print('[XR] Waiting for web start button...')
            while not self._consume_signal('start'):
                precise_sleep(0.1)
            return
        if self.auto_confirm:
            self._write_status(
                phase='countdown',
                current_episode=current_episode,
                recorded_episodes=recorded_episodes,
                message=f'第 {current_episode}/{self.num_episodes} 集将于 {self.ready_delay:.1f}s 后自动开始。',
            )
            print(prompt)
            print(f'[XR] Auto-start enabled. Starting in {self.ready_delay:.1f}s so you can reset the object/arm.')
            precise_sleep(max(self.ready_delay, 0.0))
            return
        if not sys.stdin.isatty():
            raise RuntimeError(
                'Recording requires interactive stdin for ENTER prompts. '
                'Set XR_RECORD_CONTROL_MODE=web or XR_AUTO_CONFIRM_RECORD=1 when launching from the web console.'
            )
        self._write_status(
            phase='waiting_start',
            current_episode=current_episode,
            recorded_episodes=recorded_episodes,
            message=f'第 {current_episode}/{self.num_episodes} 集等待开始。终端按 ENTER 开始。',
        )
        input(prompt)

    def start_monitor(self, episode_idx: int, recorded_episodes: int):
        current_episode = episode_idx + 1
        self._write_status(
            phase='recording',
            current_episode=current_episode,
            recorded_episodes=recorded_episodes,
            message=f'第 {current_episode}/{self.num_episodes} 集录制中。可点击“保存当前”或“废弃当前”。',
        )
        if self.web_mode:
            print('[XR] Recording... use the web "保存当前" or "废弃当前" button to finish this episode.')
            return _WebStopMonitor(self.control_dir)
        if sys.stdin.isatty():
            print('[XR] Recording... press SPACE to save current episode, or press D to discard it.')
            return _TTYStopMonitor()
        return _NullStopMonitor()

    def mark_saving(self, episode_idx: int, recorded_episodes: int) -> None:
        current_episode = episode_idx + 1
        self._write_status(
            phase='saving',
            current_episode=current_episode,
            recorded_episodes=recorded_episodes,
            message=f'第 {current_episode}/{self.num_episodes} 集保存中。',
        )

    def mark_saved(self, episode_idx: int, recorded_episodes: int) -> None:
        current_episode = episode_idx + 1
        phase = 'completed' if recorded_episodes >= self.num_episodes else 'waiting_start'
        message = (
            f'录制完成，共保存 {recorded_episodes}/{self.num_episodes} 集。'
            if phase == 'completed'
            else f'已保存第 {current_episode}/{self.num_episodes} 集，准备下一集。'
        )
        self._write_status(
            phase=phase,
            current_episode=min(current_episode + 1, self.num_episodes),
            recorded_episodes=recorded_episodes,
            message=message,
        )

    def mark_discarding(self, episode_idx: int, recorded_episodes: int) -> None:
        current_episode = episode_idx + 1
        self._write_status(
            phase='discarding',
            current_episode=current_episode,
            recorded_episodes=recorded_episodes,
            message=f'第 {current_episode}/{self.num_episodes} 集废弃中。',
        )

    def mark_discarded(self, episode_idx: int, recorded_episodes: int, *, reason: str | None = None) -> None:
        current_episode = episode_idx + 1
        base_message = (
            f'已废弃第 {current_episode}/{self.num_episodes} 集，准备下一集。'
            if recorded_episodes < self.num_episodes
            else f'录制结束，共保存 {recorded_episodes}/{self.num_episodes} 集。'
        )
        message = f'{base_message} {reason}'.strip() if reason else base_message
        self._write_status(
            phase='waiting_start',
            current_episode=min(current_episode + 1, self.num_episodes),
            recorded_episodes=recorded_episodes,
            message=message,
        )

    def wait_for_interruption_resolution(
        self,
        *,
        episode_idx: int,
        recorded_episodes: int,
        saved_frames: int,
        reason: str,
    ) -> str:
        current_episode = episode_idx + 1
        if saved_frames <= 0:
            self._write_status(
                phase='interrupted',
                current_episode=current_episode,
                recorded_episodes=recorded_episodes,
                message=f'{reason} 当前集尚未形成可保存内容，将自动废弃。',
            )
            return 'discard'

        if self.web_mode:
            self._write_status(
                phase='interrupted',
                current_episode=current_episode,
                recorded_episodes=recorded_episodes,
                message=f'{reason} 请恢复设备后点击“保存当前”或“废弃当前”。',
            )
            print(f'[XR] {reason}')
            print('[XR] Waiting for web decision: save current episode or discard it...')
            while True:
                action = self._consume_record_action()
                if action is not None:
                    return action
                precise_sleep(0.1)

        if self.auto_confirm or not sys.stdin.isatty():
            print(f'[XR] {reason} Falling back to discarding the current episode in non-interactive mode.')
            return 'discard'

        prompt = (
            f'[XR] {reason}\n'
            'Press ENTER to save current episode, or type d then ENTER to discard it: '
        )
        response = input(prompt).strip().lower()
        return 'discard' if response == 'd' else 'save'

    def finalize(self, *, recorded_episodes: int, phase: str, message: str) -> None:
        self._write_status(
            phase=phase,
            current_episode=min(recorded_episodes + 1, self.num_episodes),
            recorded_episodes=recorded_episodes,
            message=message,
        )
