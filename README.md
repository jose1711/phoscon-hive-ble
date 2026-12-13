# Phoscon Hive (Bluetooth) for Home Assistant

Controls the Phoscon Hive lamp directly over Bluetooth LE, independently of
the Zigbee connection. Unofficial: not affiliated with Phoscon or dresden
elektronik.

This is an alternative to the official (Zigbee-based) integration. It is meant
for people who have no Zigbee dongle, or who simply prefer Bluetooth LE for
this lamp for some reason. It does not require a Zigbee network at all.

It also offers something extra compared to the Zigbee integration: the top knob
is exposed as an event entity, so you can use rotate and press events to
control anything in Home Assistant (automations, dimming other lights, volume
and so on). This works only with "Keep connected" enabled (see
[Connection modes](#connection-modes)).

## Entities

| Entity | Description |
|--------|-------------|
| `light` | On/off, brightness, colour temperature (2500-6000 K), colour (HS), transition |
| `sensor` (Battery) | Battery level, diagnostic. The lamp reports it in 10 % steps |
| `event` (Knob) | `rotate_right`, `rotate_left`, `press` of the top knob. **Only delivered while "Keep connected" is on**, otherwise the entity is unavailable |

## Install

Copy `custom_components/phoscon_hive_ble` to your Home Assistant config
directory (or add the repo to HACS as a custom repository) and restart. The lamp
is discovered automatically; you can also add it manually via *Add integration*.

Requires a Bluetooth adapter in the Home Assistant host or an ESPHome
Bluetooth proxy within range of the lamp.

## Connection modes

The lamp accepts **one** BLE client at a time.

- **Default (on demand):** the integration connects when needed (commands,
  periodic state refresh every 10 min) and drops the connection after 20 s of
  idle. The state of the lamp is therefore only as fresh as the last refresh
  and the knob entity is unavailable.
- **Keep connected** (integration options): the connection is held open.
  State changes and knob events arrive instantly, and the connection is
  re-established within 30 s after a drop. The Phoscon phone app cannot connect
  to the lamp while Home Assistant holds the connection.

## Troubleshooting

- **Entities are unavailable / commands fail with "not reachable":** the lamp
  stops advertising while a client is connected. The **Phoscon phone app
  reconnects to the lamp on its own in the background** (even when closed), so
  force-stop or uninstall it, or turn Bluetooth off on the phone. Then check
  the signal strength at the Home Assistant adapter (-60 dBm worked, a lamp in
  another room may not).
- **No knob events:** enable *Keep connected* (see above).
- **Battery** is also available over Zigbee (cluster 0x0001), but ZHA hides it
  because the lamp claims to be mains powered. A small ZHA quirk can add it.

## Protocol

The lamp tunnels Zigbee ZCL frames through one GATT characteristic
(`76e137ac-b15f-49d7-9c4c-e278e6492ad9`, service `bae55b96-7d19-458d-970c-50613d801bc9`).
No pairing is needed. After enabling indications, write `03`, then:

    request : 02 | cluster (u16 LE) | length | ZCL frame
    response: 12 | cluster (u16 LE) | length | ZCL frame

| Action         | Cluster | Command / attribute                  |
|----------------|---------|--------------------------------------|
| on / off       | 0x0006  | cmd 01 / 00 (02 = toggle)            |
| brightness     | 0x0008  | cmd 04 (level 0..254, transition)    |
| colour temp    | 0x0300  | cmd 0a (mired, transition)           |
| hue/saturation | 0x0300  | cmd 06 (hue, sat 0..254, transition) |
| battery        | 0x0001  | attr 0x0021, half-percent units      |

Unsolicited frames from the lamp:

| First byte | Meaning |
|------------|---------|
| `0x11` | Live state: byte 7 level, byte 8 colour mode (0 = HS, 2 = CT), bytes 9/10 hue/sat or mired (LE) |
| `0x10` | Knob event, byte 1: `01` press, `05` rotate right, `06` rotate left |

The same characteristic also carries a **bootloader/firmware update protocol**
and the OTA cluster (0x0019). This integration never sends them, and you should
not either: a wrong frame can brick the lamp.

## Status

Developed and tested against a Phoscon Hive with firmware `0x00200018`, Home
Assistant 2026.12 and the host's Bluetooth adapter. Not tested: ESPHome
Bluetooth proxies (they need `active: true` and have a limited number of
connection slots, which *Keep connected* occupies permanently), several
lamps, other firmware versions. The hue/saturation command is taken from
captured traffic of the official app.

## Tests

    python3 -m pytest tests

They cover the protocol helpers only (frame building and parsing); the
connection handling is not covered by automated tests.

## License

BSD Zero Clause License (0BSD), see [LICENSE](LICENSE).
