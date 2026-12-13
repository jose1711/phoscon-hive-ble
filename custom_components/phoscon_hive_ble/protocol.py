"""Pure-python protocol helpers for the Phoscon Hive BLE lamp.

The lamp tunnels Zigbee ZCL frames through a single GATT characteristic:

    request : 02 | cluster (u16 LE) | length | ZCL frame
    response: 12 | cluster (u16 LE) | length | ZCL frame
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

SERVICE_UUID = "bae55b96-7d19-458d-970c-50613d801bc9"
CHAR_UUID = "76e137ac-b15f-49d7-9c4c-e278e6492ad9"

CLUSTER_POWER = 0x0001
CLUSTER_ONOFF = 0x0006
CLUSTER_LEVEL = 0x0008
CLUSTER_COLOR = 0x0300

# ZCL commands
CMD_READ_ATTRS = 0x00
CMD_READ_RSP = 0x01
CMD_REPORT = 0x0A

ONOFF_OFF = 0x00
ONOFF_ON = 0x01
LEVEL_MOVE_TO_LEVEL_ONOFF = 0x04
COLOR_MOVE_TO_HUE_SAT = 0x06
COLOR_MOVE_TO_TEMP = 0x0A

# Color control attributes
ATTR_HUE = 0x0000
ATTR_SAT = 0x0001
ATTR_TEMP = 0x0007
ATTR_COLOR_MODE = 0x0008

# Power configuration attributes
ATTR_BATTERY_PCT = 0x0021  # half-percent units (0..200)

COLOR_MODE_HS = 0
COLOR_MODE_TEMP = 2

# Mired range advertised by the lamp (2500 K .. 6000 K)
MIN_MIRED = 167
MAX_MIRED = 400

_TYPE_SIZES = {
    0x10: 1,  # bool
    0x20: 1,  # uint8
    0x21: 2,  # uint16
    0x30: 1,  # enum8
}

HELLO = b"\x03"


def build_command(cluster: int, seq: int, command: int, payload: bytes = b"") -> bytes:
    """Build a cluster-specific command frame."""
    zcl = bytes([0x11, seq & 0xFF, command]) + payload
    return bytes([0x02]) + struct.pack("<HB", cluster, len(zcl)) + zcl


def build_read(cluster: int, seq: int, attrs: list[int]) -> bytes:
    """Build a read-attributes frame."""
    zcl = bytes([0x10, seq & 0xFF, CMD_READ_ATTRS])
    for attr in attrs:
        zcl += struct.pack("<H", attr)
    return bytes([0x02]) + struct.pack("<HB", cluster, len(zcl)) + zcl


def on_off(seq: int, on: bool) -> bytes:
    return build_command(CLUSTER_ONOFF, seq, ONOFF_ON if on else ONOFF_OFF)


def move_to_level(seq: int, level: int, transition: int = 4) -> bytes:
    """Level 0..254, transition in 1/10 s. Also switches the lamp on/off."""
    level = max(0, min(254, level))
    return build_command(
        CLUSTER_LEVEL,
        seq,
        LEVEL_MOVE_TO_LEVEL_ONOFF,
        bytes([level]) + struct.pack("<H", transition),
    )


def move_to_hue_sat(seq: int, hue: int, sat: int, transition: int = 4) -> bytes:
    """Hue and saturation in 0..254, transition in 1/10 s."""
    return build_command(
        CLUSTER_COLOR,
        seq,
        COLOR_MOVE_TO_HUE_SAT,
        bytes([max(0, min(254, hue)), max(0, min(254, sat))])
        + struct.pack("<H", transition),
    )


def move_to_color_temp(seq: int, mired: int, transition: int = 4) -> bytes:
    mired = max(MIN_MIRED, min(MAX_MIRED, mired))
    return build_command(
        CLUSTER_COLOR, seq, COLOR_MOVE_TO_TEMP, struct.pack("<HH", mired, transition)
    )


@dataclass
class LampState:
    """Last known lamp state."""

    on: bool | None = None
    level: int | None = None  # 0..254
    hue: int | None = None  # 0..254
    sat: int | None = None  # 0..254
    mired: int | None = None
    color_mode: int | None = None
    battery: int | None = None  # percent
    raw: dict[tuple[int, int], int] = field(default_factory=dict)

    def apply(self, cluster: int, attr: int, value: int) -> None:
        self.raw[(cluster, attr)] = value
        if cluster == CLUSTER_ONOFF and attr == 0:
            self.on = bool(value)
        elif cluster == CLUSTER_POWER and attr == ATTR_BATTERY_PCT:
            self.battery = min(100, round(value / 2))
        elif cluster == CLUSTER_LEVEL and attr == 0:
            self.level = value
        elif cluster == CLUSTER_COLOR:
            if attr == ATTR_HUE:
                self.hue = value
            elif attr == ATTR_SAT:
                self.sat = value
            elif attr == ATTR_TEMP:
                self.mired = value
            elif attr == ATTR_COLOR_MODE:
                self.color_mode = value


def parse_frame(data: bytes) -> tuple[int, list[tuple[int, int]]] | None:
    """Parse a read response / attribute report.

    Returns (cluster, [(attr, value), ...]) or None when the frame is not an
    attribute response (e.g. the unrelated ``0x11`` telemetry frames).
    """
    if len(data) < 7 or data[0] != 0x12:
        return None
    cluster, length = struct.unpack_from("<HB", data, 1)
    zcl = data[4 : 4 + length]
    if len(zcl) != length or len(zcl) < 3:
        return None  # truncated or malformed frame
    command = zcl[2]
    pos = 3
    out: list[tuple[int, int]] = []
    try:
        while pos < len(zcl):
            (attr,) = struct.unpack_from("<H", zcl, pos)
            pos += 2
            if command == CMD_READ_RSP:
                status = zcl[pos]
                pos += 1
                if status != 0:
                    continue
            elif command != CMD_REPORT:
                return None
            dtype = zcl[pos]
            pos += 1
            size = _TYPE_SIZES.get(dtype)
            if size is None:
                break  # unknown type, cannot continue parsing safely
            if pos + size > len(zcl):
                break  # attribute value cut short
            value = int.from_bytes(zcl[pos : pos + size], "little")
            pos += size
            out.append((attr, value))
    except (IndexError, struct.error):
        pass
    return (cluster, out) if out else None


def kelvin_to_mired(kelvin: int) -> int:
    return round(1_000_000 / kelvin)


def mired_to_kelvin(mired: int) -> int:
    return round(1_000_000 / mired)


# Knob events (frames starting with 0x10), second byte selects the event
KNOB_EVENTS = {0x01: "press", 0x05: "rotate_right", 0x06: "rotate_left"}


def parse_push(data: bytes) -> tuple[str, object] | None:
    """Parse unsolicited frames.

    ``0x11`` frames push the live state, ``0x10`` frames are knob events.
    Returns ("state", dict) / ("knob", event_type) or None.
    """
    if len(data) >= 11 and data[0] == 0x11:
        mode = data[8]
        state: dict[str, int] = {"level": data[7], "color_mode": mode}
        if mode == COLOR_MODE_HS:
            state["hue"], state["sat"] = data[9], data[10]
        elif mode == COLOR_MODE_TEMP:
            state["mired"] = data[9] | (data[10] << 8)
        else:
            return None
        return ("state", state)
    if len(data) >= 2 and data[0] == 0x10:
        event = KNOB_EVENTS.get(data[1])
        if event:
            return ("knob", event)
    return None
