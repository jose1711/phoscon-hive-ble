import importlib.util
import pathlib
import sys

spec = importlib.util.spec_from_file_location(
    "protocol",
    pathlib.Path(__file__).parent.parent
    / "custom_components"
    / "phoscon_hive_ble"
    / "protocol.py",
)
p = importlib.util.module_from_spec(spec)
sys.modules["protocol"] = p
spec.loader.exec_module(p)


def test_frames_match_capture():
    # Frames captured from the official app
    assert p.move_to_hue_sat(0x0A, 0x1F, 0xFB, 4).hex() == "02000307110a061ffb0400"
    assert p.move_to_level(0x20, 0x0C, 4).hex() == "020800061120040c0400"
    assert p.move_to_color_temp(0x28, 300, 4).hex() == "0200030711280a2c010400"
    assert p.build_read(0x0006, 0x00, [0]).hex() == "020600051000000000"
    assert p.on_off(0x43, False).hex() == "02060003114300"
    assert p.on_off(0x44, True).hex() == "02060003114401"


def test_parse_read_response():
    assert p.parse_frame(bytes.fromhex("120600080841010000001001")) == (6, [(0, 1)])
    assert p.parse_frame(bytes.fromhex("1208000808420100000020fe")) == (8, [(0, 254)])


def test_parse_report():
    assert p.parse_frame(bytes.fromhex("12060007085b0a00001000")) == (6, [(0, 0)])
    assert p.parse_frame(bytes.fromhex("1200030b08410a000020e4010020c8")) == (
        0x300,
        [(0, 0xE4), (1, 0xC8)],
    )
    assert p.parse_frame(bytes.fromhex("1200030808620a070021d000")) == (0x300, [(7, 208)])
    assert p.parse_frame(bytes.fromhex("1200030708610a08003002")) == (0x300, [(8, 2)])


def test_ignores_telemetry_and_garbage():
    assert p.parse_frame(bytes.fromhex("1111ec00000001fe0052fd")) is None
    assert p.parse_frame(b"") is None
    assert p.parse_frame(b"\x12\x00") is None


def test_state_apply():
    s = p.LampState()
    for attr, val in [(0, 1)]:
        s.apply(6, attr, val)
    s.apply(8, 0, 127)
    s.apply(0x300, 8, 2)
    s.apply(0x300, 7, 370)
    assert (s.on, s.level, s.color_mode, s.mired) == (True, 127, 2, 370)


def test_battery():
    assert p.parse_frame(bytes.fromhex("120100080871012100002064")) == (1, [(0x21, 100)])
    s = p.LampState()
    s.apply(1, 0x21, 100)
    assert s.battery == 50
    # unsupported attribute (status 0x86) yields nothing
    assert p.parse_frame(bytes.fromhex("12010006087101200086")) is None


def test_truncated_frames_rejected():
    # OnOff report without its last value byte must not decode as "off"
    assert p.parse_frame(bytes.fromhex("12060007085b0a000010")) is None
    # declared length longer than the data
    assert p.parse_frame(bytes.fromhex("12060007085b0a0000")) is None


def test_push_state_and_knob():
    # frames captured from the lamp (11 bytes)
    assert p.parse_push(bytes.fromhex("1100000000ff0107027201")) == (
        "state",
        {"level": 7, "color_mode": 2, "mired": 370},
    )
    assert p.parse_push(bytes.fromhex("1111ec00000001fe0052fd")) == (
        "state",
        {"level": 0xFE, "color_mode": 0, "hue": 0x52, "sat": 0xFD},
    )
    assert p.parse_push(bytes.fromhex("1100000000ff01fe0272")) is None  # truncated
    assert p.parse_push(bytes.fromhex("1100000000ff01fe077201")) is None  # unknown mode
    assert p.parse_push(bytes.fromhex("10050000")) == ("knob", "rotate_right")
    assert p.parse_push(bytes.fromhex("10060000")) == ("knob", "rotate_left")
    assert p.parse_push(bytes.fromhex("10010000")) == ("knob", "press")
    assert p.parse_push(bytes.fromhex("10ff0000")) is None
