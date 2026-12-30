from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

COMM_SUCCESS = 0
COMM_RX_TIMEOUT = -6


@dataclass
class FakeServo:
    model: int = 777
    position: int = 2048
    torque: int = 1
    lock: int = 1
    responds: bool = True


@dataclass
class FakeBusState:
    servos: dict[int, FakeServo] = field(default_factory=dict)
    open_error: Exception | None = None
    opened: bool = False
    closed: bool = False
    baudrate: int = 1_000_000


class FakePortHandler:
    def __init__(self, port_name: str, state: FakeBusState) -> None:
        self.port_name = port_name
        self.state = state
        self.is_open = False
        self.baudrate = 1_000_000
        self.ser = None
        self.packet_start_time = 0.0
        self.packet_timeout = 0.0
        self.tx_time_per_byte = 0.01

    def openPort(self) -> bool:  # noqa: N802
        if self.state.open_error is not None:
            raise self.state.open_error
        self.is_open = True
        self.ser = object()
        self.state.opened = True
        self.state.closed = False
        return True

    def setBaudRate(self, baudrate: int) -> bool:  # noqa: N802
        self.baudrate = baudrate
        self.state.baudrate = baudrate
        return True

    def getBaudRate(self) -> int:  # noqa: N802
        return self.baudrate

    def closePort(self) -> None:  # noqa: N802
        self.is_open = False
        self.ser = None
        self.state.closed = True
        self.state.opened = False

    def getCurrentTime(self) -> float:  # noqa: N802
        return 0.0

    def setPacketTimeout(self, packet_length: int) -> None:  # noqa: N802
        self.packet_timeout = packet_length


class FakePacketHandler:
    def __init__(self, protocol_version: int, state: FakeBusState) -> None:
        self.protocol_version = protocol_version
        self.state = state

    def ping(self, port: FakePortHandler, scs_id: int) -> tuple[int, int, int]:
        servo = self.state.servos.get(scs_id)
        if servo is None or not servo.responds:
            return 0, COMM_RX_TIMEOUT, 0
        return servo.model, COMM_SUCCESS, 0

    def write1ByteTxRx(  # noqa: N802
        self, port: FakePortHandler, scs_id: int, address: int, value: int
    ) -> tuple[int, int]:
        servo = self.state.servos.get(scs_id)
        if servo is None or not servo.responds:
            return COMM_RX_TIMEOUT, 0
        if address == 40:
            servo.torque = value
        elif address == 55:
            servo.lock = value
        return COMM_SUCCESS, 0

    def read2ByteTxRx(self, port: FakePortHandler, scs_id: int, address: int) -> tuple[int, int, int]:  # noqa: N802
        servo = self.state.servos.get(scs_id)
        if servo is None or not servo.responds:
            return 0, COMM_RX_TIMEOUT, 0
        if address == 56:
            return servo.position, COMM_SUCCESS, 0
        if address == 3:
            return servo.model, COMM_SUCCESS, 0
        return 0, COMM_SUCCESS, 0


def make_six_servos(positions: list[int] | None = None) -> dict[int, FakeServo]:
    ticks = positions or [1901, 1898, 1546, 1604, 154, 1841]
    return {servo_id: FakeServo(position=ticks[servo_id - 1]) for servo_id in range(1, 7)}


def make_sdk(buses: dict[str, FakeBusState]) -> Any:
    sdk = SimpleNamespace(COMM_SUCCESS=COMM_SUCCESS)

    def port_handler(port_name: str) -> FakePortHandler:
        state = buses.setdefault(port_name, FakeBusState())
        return FakePortHandler(port_name, state)

    def packet_handler(protocol_version: int) -> FakePacketHandler:
        # Bound later by FeetechPort after PortHandler is created; use a dispatcher.
        return _DispatchPacketHandler(protocol_version, buses)

    sdk.PortHandler = port_handler
    sdk.PacketHandler = packet_handler
    return sdk


class _DispatchPacketHandler:
    def __init__(self, protocol_version: int, buses: dict[str, FakeBusState]) -> None:
        self.protocol_version = protocol_version
        self.buses = buses

    def _state(self, port: FakePortHandler) -> FakeBusState:
        return self.buses[port.port_name]

    def ping(self, port: FakePortHandler, scs_id: int) -> tuple[int, int, int]:
        return FakePacketHandler(self.protocol_version, self._state(port)).ping(port, scs_id)

    def write1ByteTxRx(  # noqa: N802
        self, port: FakePortHandler, scs_id: int, address: int, value: int
    ) -> tuple[int, int]:
        return FakePacketHandler(self.protocol_version, self._state(port)).write1ByteTxRx(
            port, scs_id, address, value
        )

    def read2ByteTxRx(self, port: FakePortHandler, scs_id: int, address: int) -> tuple[int, int, int]:  # noqa: N802
        return FakePacketHandler(self.protocol_version, self._state(port)).read2ByteTxRx(
            port, scs_id, address
        )


def make_port_factory(sdk: Any):
    from feetech_hw import FeetechPort

    def factory(port: str, baudrate: int = 1_000_000, **kwargs: Any) -> FeetechPort:
        return FeetechPort(port, baudrate=baudrate, sdk=sdk)

    return factory


def port_info(device: str, description: str = "", hwid: str = "", manufacturer: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        device=device,
        name=device,
        description=description,
        hwid=hwid,
        manufacturer=manufacturer,
        product="",
    )
