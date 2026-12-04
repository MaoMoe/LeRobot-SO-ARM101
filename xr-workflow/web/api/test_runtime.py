from unittest.mock import patch

from api.main import (
    CameraConfig,
    DeviceConfig,
    ensure_default_camera_roles,
    format_job_conflict_message,
    format_serial_holders_message,
    jobs_conflict,
    list_tty_devices,
    parse_env_text,
    parse_fuser_pids,
)


def test_parse_env_text() -> None:
    text = """
    export LEADER_PORT=/dev/ttyUSB1
    export FOLLOWER_PORT='/dev/ttyUSB0'
    CAMERA_TYPE=opencv
    """
    parsed = parse_env_text(text)
    assert parsed['LEADER_PORT'] == '/dev/ttyUSB1'
    assert parsed['FOLLOWER_PORT'] == '/dev/ttyUSB0'
    assert parsed['CAMERA_TYPE'] == 'opencv'


def test_parse_fuser_pids() -> None:
    text = """
    /dev/ttyUSB0:        1827972
    /dev/ttyUSB1:        1827972 1828001
    """
    assert parse_fuser_pids(text) == [1827972, 1828001]


def test_format_serial_holders_message() -> None:
    message = format_serial_holders_message(
        [{'pid': 1827972, 'cmdline': 'python /home/xrobot/xrarm/lerobot/scripts/teleop_so101_local_calibration.py'}],
        'SO101 遥操作',
    )
    assert 'SO101 遥操作' in message
    assert '1827972' in message
    assert 'teleop_so101_local_calibration.py' in message


def test_list_tty_devices_includes_ch341() -> None:
    with patch('api.main.glob.glob') as mock_glob:
        mock_glob.side_effect = [
            ['/dev/ttyUSB1'],
            ['/dev/ttyACM0'],
            ['/dev/ttyCH341USB0', '/dev/ttyCH341USB1'],
        ]
        assert list_tty_devices() == [
            '/dev/ttyACM0',
            '/dev/ttyCH341USB0',
            '/dev/ttyCH341USB1',
            '/dev/ttyUSB1',
        ]


def test_jobs_conflict() -> None:
    assert jobs_conflict('teleop', 'record') is True
    assert jobs_conflict('teleop', 'train') is False


def test_format_job_conflict_message() -> None:
    rows = [{'title': 'SO101 遥操作'}]
    message = format_job_conflict_message('record', rows)  # type: ignore[arg-type]
    assert '机械臂串口' in message
    assert 'SO101 遥操作' in message


def test_ensure_default_camera_roles_preserves_single_external_camera() -> None:
    runtime = DeviceConfig(
        external_camera=CameraConfig(
            camera_type='opencv',
            camera_name='external',
            camera_index_or_path='/dev/video0',
            camera_physical_path='usb-camera-0',
        )
    )
    with (
        patch('api.main.read_runtime_env', return_value=runtime),
        patch('api.main.list_camera_candidates', return_value=[{'device': '/dev/video0'}]),
        patch('api.main.assign_camera_role') as mock_assign_camera_role,
    ):
        updated = ensure_default_camera_roles()

    assert updated.external_camera.camera_index_or_path == '/dev/video0'
    assert updated.external_camera.camera_name == 'external'
    assert updated.wrist_camera.camera_type == 'none'
    mock_assign_camera_role.assert_not_called()
