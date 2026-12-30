from __future__ import annotations

import io

import ping_servos
from fakes import FakeBusState, FakeServo, make_port_factory, make_sdk, make_six_servos

SCREENSHOT_POSITIONS = [1901, 1898, 1546, 1604, 154, 1841]


def test_parse_args_defaults() -> None:
    args = ping_servos.parse_args(["COM5"])
    assert args.port == "COM5"
    assert args.baudrate == 1_000_000
    assert args.servo_ids == [1, 2, 3, 4, 5, 6]


def test_parse_args_linux_and_macos_ports_and_ids() -> None:
    args = ping_servos.parse_args(["/dev/ttyACM0", "--baudrate", "500000", "--ids", "1-3", "6"])
    assert args.port == "/dev/ttyACM0"
    assert args.baudrate == 500000
    assert args.servo_ids == [1, 2, 3, 6]

    mac = ping_servos.parse_args(["/dev/cu.usbmodem123", "--ids", "1,2,4"])
    assert mac.port == "/dev/cu.usbmodem123"
    assert mac.servo_ids == [1, 2, 4]


def test_successful_scan_matches_course_output() -> None:
    buses = {"COM5": FakeBusState(servos=make_six_servos(SCREENSHOT_POSITIONS))}
    factory = make_port_factory(make_sdk(buses))
    stdout = io.StringIO()

    code = ping_servos.run_ping("COM5", port_factory=factory, stdout=stdout)

    assert code == 0
    output = stdout.getvalue()
    assert "[COM5] opened @1Mbps, scanning servo IDs 1-6 ..." in output
    assert "  ID 1: model=777 present_pos=1901" in output
    assert "  ID 2: model=777 present_pos=1898" in output
    assert "  ID 3: model=777 present_pos=1546" in output
    assert "  ID 4: model=777 present_pos=1604" in output
    assert "  ID 5: model=777 present_pos=154" in output
    assert "  ID 6: model=777 present_pos=1841" in output
    assert "[COM5] => 6/6 servos found: [1, 2, 3, 4, 5, 6]" in output
    assert buses["COM5"].closed is True
    for servo in buses["COM5"].servos.values():
        assert servo.torque == 0
        assert servo.lock == 0


def test_missing_servos_are_reported_and_nonzero() -> None:
    servos = make_six_servos(SCREENSHOT_POSITIONS)
    servos[3].responds = False
    servos[5].responds = False
    buses = {"COM6": FakeBusState(servos=servos)}
    factory = make_port_factory(make_sdk(buses))
    stdout = io.StringIO()

    code = ping_servos.run_ping("COM6", port_factory=factory, stdout=stdout)

    assert code == 1
    output = stdout.getvalue()
    assert "  ID 3: no response" in output
    assert "  ID 5: no response" in output
    assert "[COM6] => 4/6 servos found: [1, 2, 4, 6]" in output
    assert "[COM6] missing IDs: [3, 5]" in output
    assert buses["COM6"].closed is True
    assert servos[1].torque == 0
    assert servos[3].torque == 1


def test_invalid_port_is_reported_and_closed() -> None:
    buses = {"COM99": FakeBusState(open_error=FileNotFoundError("could not open port COM99"))}
    factory = make_port_factory(make_sdk(buses))
    stdout = io.StringIO()

    code = ping_servos.run_ping("COM99", port_factory=factory, stdout=stdout)

    assert code == 2
    output = stdout.getvalue()
    assert "Failed to open serial port 'COM99'" in output
    assert "COM99" in output
    assert buses["COM99"].closed is True


def test_main_uses_cli_port() -> None:
    buses = {"/dev/ttyUSB0": FakeBusState(servos=make_six_servos())}
    factory = make_port_factory(make_sdk(buses))
    code = ping_servos.main(["/dev/ttyUSB0"], port_factory=factory)
    assert code == 0
    assert buses["/dev/ttyUSB0"].closed is True


def test_unresponsive_id_does_not_write_torque() -> None:
    servos = {1: FakeServo(position=1000, responds=False)}
    buses = {"COM5": FakeBusState(servos=servos)}
    factory = make_port_factory(make_sdk(buses))
    stdout = io.StringIO()
    code = ping_servos.run_ping("COM5", servo_ids=[1], port_factory=factory, stdout=stdout)
    assert code == 1
    assert servos[1].torque == 1
