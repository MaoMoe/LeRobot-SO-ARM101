from __future__ import annotations

import io

import watch_arms
from fakes import FakeBusState, make_port_factory, make_sdk, make_six_servos, port_info
from feetech_hw import candidate_serial_ports


def test_parse_args_defaults() -> None:
    args = watch_arms.parse_args([])
    assert args.requested_ports == []
    assert args.baudrate == 1_000_000
    assert args.interval == watch_arms.DEFAULT_INTERVAL_S


def test_parse_args_positional_and_flags() -> None:
    args = watch_arms.parse_args(["COM5", "COM6"])
    assert args.requested_ports == ["COM5", "COM6"]

    flagged = watch_arms.parse_args(
        ["--ports", "/dev/ttyACM0", "/dev/ttyACM1", "--baudrate", "1000000", "--interval", "0.5"]
    )
    assert flagged.requested_ports == ["/dev/ttyACM0", "/dev/ttyACM1"]
    assert flagged.interval == 0.5


def test_auto_discovery_prefers_usb_serial_ports() -> None:
    ports = [
        port_info("COM1", description="Communications Port"),
        port_info("/dev/ttyS0", description="Serial Port"),
        port_info("COM5", description="USB-SERIAL CH340", hwid="USB VID:PID=1A86:7523"),
        port_info("/dev/ttyACM0", description="USB ACM"),
        port_info("/dev/cu.usbserial-0001", description="USB Serial"),
        port_info("/dev/ttyUSB1", description="FTDI USB"),
    ]
    discovered = candidate_serial_ports(list_ports_fn=lambda: ports)
    assert discovered == ["COM5", "/dev/ttyACM0", "/dev/cu.usbserial-0001", "/dev/ttyUSB1"]


def test_probe_keeps_ports_with_servos_and_releases_torque() -> None:
    buses = {
        "COM5": FakeBusState(servos=make_six_servos([1901, 1898, 1546, 1604, 154, 1841])),
        "COM6": FakeBusState(servos=make_six_servos([1863, 1905, 1368, 1845, 162, 1723])),
        "COM7": FakeBusState(servos={}),
    }
    factory = make_port_factory(make_sdk(buses))
    detected = watch_arms.discover_arm_ports(
        ["COM5", "COM6", "COM7"],
        baudrate=1_000_000,
        port_factory=factory,
    )
    try:
        assert [bus.port for bus, _ in detected] == ["COM5", "COM6"]
        assert buses["COM5"].servos[1].torque == 0
        assert buses["COM6"].servos[6].torque == 0
        assert buses["COM7"].closed is True
    finally:
        watch_arms.close_buses([bus for bus, _ in detected])
        assert buses["COM5"].closed is True
        assert buses["COM6"].closed is True


def test_movement_delta_highlights_moved_arm() -> None:
    baseline = {1: 1901, 2: 1898, 3: 1546, 4: 1604, 5: 154, 6: 1841}
    still = {1: 1902, 2: 1898, 3: 1546, 4: 1604, 5: 154, 6: 1841}
    moved = {1: 1901, 2: 2100, 3: 1546, 4: 1604, 5: 154, 6: 1841}

    assert watch_arms.position_delta(baseline, still) == 1
    assert watch_arms.position_delta(baseline, moved) == 202
    moving = watch_arms.moving_ports(
        {"COM5": baseline, "COM6": baseline},
        {"COM5": still, "COM6": moved},
        threshold=20,
    )
    assert moving == ["COM6"]

    frame = watch_arms.format_watch_frame(
        [
            ("COM5", [1, 2, 3, 4, 5, 6], still, 1),
            ("COM6", [1, 2, 3, 4, 5, 6], moved, 202),
        ],
        moving,
    )
    assert "COM6" in frame
    assert "<< MOVING" in frame
    assert "Most movement: COM6" in frame


def test_watch_loop_prints_live_positions_and_closes_ports() -> None:
    buses = {
        "COM5": FakeBusState(servos=make_six_servos([1901, 1898, 1546, 1604, 154, 1841])),
        "COM6": FakeBusState(servos=make_six_servos([1863, 1905, 1368, 1845, 162, 1723])),
    }
    factory = make_port_factory(make_sdk(buses))
    stdout = io.StringIO()
    sleeps: list[float] = []

    def sleeper(interval: float) -> None:
        sleeps.append(interval)
        buses["COM6"].servos[2].position = 2200

    code = watch_arms.run_watch(
        requested_ports=["COM5", "COM6"],
        port_factory=factory,
        stdout=stdout,
        sleeper=sleeper,
        max_iterations=2,
        interval=0.01,
    )

    output = stdout.getvalue()
    assert code == 0
    assert "Torque disabled" in output
    assert "COM5" in output
    assert "COM6" in output
    assert "2200" in output
    assert "<< MOVING" in output
    assert sleeps == [0.01]
    assert buses["COM5"].closed is True
    assert buses["COM6"].closed is True


def test_watch_exits_cleanly_on_keyboard_interrupt() -> None:
    buses = {"COM5": FakeBusState(servos=make_six_servos())}
    factory = make_port_factory(make_sdk(buses))
    stdout = io.StringIO()

    def sleeper(_interval: float) -> None:
        raise KeyboardInterrupt

    code = watch_arms.run_watch(
        requested_ports=["COM5"],
        port_factory=factory,
        stdout=stdout,
        sleeper=sleeper,
        max_iterations=5,
    )
    assert code == 0
    assert "Stopped watching arms." in stdout.getvalue()
    assert buses["COM5"].closed is True


def test_no_ports_returns_error() -> None:
    stdout = io.StringIO()
    code = watch_arms.run_watch(
        requested_ports=None,
        list_ports_fn=lambda: [],
        stdout=stdout,
        max_iterations=1,
    )
    assert code == 1
    assert "No candidate serial ports found" in stdout.getvalue()


def test_main_auto_discovers_when_no_ports_passed() -> None:
    buses = {"COM5": FakeBusState(servos=make_six_servos())}
    factory = make_port_factory(make_sdk(buses))
    ports = [port_info("COM5", description="USB-SERIAL CH340")]
    code = watch_arms.main(
        [],
        port_factory=factory,
        list_ports_fn=lambda: ports,
        max_iterations=1,
    )
    assert code == 0
    assert buses["COM5"].closed is True
