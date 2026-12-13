"""Connection manager for the Phoscon Hive lamp.

The lamp accepts a single BLE client. By default the connection is opened on
demand and dropped after a short idle period, which keeps the phone app usable.
With ``keep_connected`` the connection is held open so that live state pushes
and knob events arrive in real time (the phone app then cannot connect).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection
from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback

from . import protocol as p
from .const import IDLE_DISCONNECT, REFRESH_INTERVAL, RETRY_INTERVAL

_LOGGER = logging.getLogger(__name__)

# Errors that mean "the lamp could not be reached or talked to"
_COMM_ERRORS = (BleakError, TimeoutError, OSError)


class HiveConnectionError(Exception):
    """The lamp is not reachable over Bluetooth."""


class HiveDevice:
    """One Hive lamp."""

    def __init__(
        self, hass: HomeAssistant, address: str, name: str, keep_connected: bool = False
    ) -> None:
        self.hass = hass
        self.keep_connected = keep_connected
        self.address = address
        self.name = name
        self.state = p.LampState()
        self.available = True
        self._client: BleakClient | None = None
        self._lock = asyncio.Lock()
        self._seq = 0
        self._idle_handle: asyncio.TimerHandle | None = None
        self._idle_gen = 0
        self._wake = asyncio.Event()
        self._restore_level: int | None = None
        self._listeners: list[Callable[[], None]] = []
        self._event_listeners: list[Callable[[str], None]] = []

    @callback
    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)

    @callback
    def add_event_listener(self, cb: Callable[[str], None]) -> Callable[[], None]:
        self._event_listeners.append(cb)
        return lambda: self._event_listeners.remove(cb)

    @callback
    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    def _next_seq(self) -> int:
        self._seq = (self._seq + 1) & 0xFF
        return self._seq

    def _on_indication(self, _char, data: bytearray) -> None:
        push = p.parse_push(bytes(data))
        if push is not None:
            kind, value = push
            if kind == "knob":
                for cb in list(self._event_listeners):
                    cb(value)  # type: ignore[arg-type]
            else:
                st = self.state
                for key, val in value.items():  # type: ignore[union-attr]
                    setattr(st, key, val)
                self._notify()
            return
        parsed = p.parse_frame(bytes(data))
        if parsed is None:
            return
        cluster, attrs = parsed
        for attr, value in attrs:
            self.state.apply(cluster, attr, value)
        self._notify()

    def _on_disconnect(self, client: BleakClient) -> None:
        _LOGGER.debug("%s disconnected", self.address)
        # A late callback of an old connection must not drop a newer one
        if self._client is not client:
            return
        self._client = None
        if self.keep_connected:
            self.available = False
        self.hass.loop.call_soon_threadsafe(self._notify)

    def _set_available(self, ok: bool, err: BaseException | None = None) -> None:
        """Track availability and log outages once, not on every retry."""
        if ok and not self.available:
            _LOGGER.info("%s is reachable again", self.address)
        elif not ok and self.available:
            _LOGGER.warning(
                "%s is not reachable over Bluetooth (%s). The lamp accepts only one "
                "client: make sure the Phoscon phone app is not connected to it "
                "and that it is within range.",
                self.address,
                err,
            )
        self.available = ok

    @property
    def connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    def _read_frames(self, force: bool = False) -> list[bytes]:
        """Read requests for the attributes we do not know yet (or all)."""
        st = self.state
        wanted = (
            (p.CLUSTER_ONOFF, [0], st.on),
            (p.CLUSTER_LEVEL, [0], st.level),
            (p.CLUSTER_COLOR, [p.ATTR_COLOR_MODE], st.color_mode),
            (
                p.CLUSTER_COLOR,
                [p.ATTR_HUE, p.ATTR_SAT],
                None if st.hue is None or st.sat is None else st.hue,
            ),
            (p.CLUSTER_COLOR, [p.ATTR_TEMP], st.mired),
            (p.CLUSTER_POWER, [p.ATTR_BATTERY_PCT], st.battery),
        )
        return [
            p.build_read(cluster, self._next_seq(), attrs)
            for cluster, attrs, known in wanted
            if force or known is None
        ]

    async def _read_all(self, client: BleakClient) -> None:
        """On an already open connection, re-request every attribute, so that
        silent changes (e.g. battery level) are picked up too."""
        frames = self._read_frames(force=True)
        for frame in frames:
            await client.write_gatt_char(p.CHAR_UUID, frame, response=True)
        if frames:
            await asyncio.sleep(0.5)

    async def _connect(self) -> BleakClient:
        if self._client is not None and self._client.is_connected:
            return self._client
        ble_device: BLEDevice | None = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if ble_device is None:
            raise HiveConnectionError("lamp not seen by any Bluetooth adapter or proxy")
        try:
            client = await establish_connection(
                BleakClientWithServiceCache,
                ble_device,
                self.name,
                disconnected_callback=self._on_disconnect,
                max_attempts=3,
            )
        except _COMM_ERRORS as err:
            raise HiveConnectionError(str(err)) from err
        try:
            await client.start_notify(p.CHAR_UUID, self._on_indication)
            await client.write_gatt_char(p.CHAR_UUID, p.HELLO, response=True)
            # Initial state: ask for everything
            for frame in self._read_frames(force=True):
                await client.write_gatt_char(p.CHAR_UUID, frame, response=True)
            await asyncio.sleep(0.5)  # let the read responses arrive
        except BaseException:
            # Never leave the lamp's single BLE slot occupied after a failure
            self._client = None
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001
                pass
            raise
        if not client.is_connected:
            # _on_disconnect ignores clients not yet stored in self._client, so
            # a drop during the initial reads would otherwise go unnoticed.
            raise HiveConnectionError("connection lost during initial read")
        self._client = client
        return client

    @callback
    def _schedule_idle(self) -> None:
        if self.keep_connected:
            return
        if self._idle_handle:
            self._idle_handle.cancel()
        self._idle_gen += 1
        gen = self._idle_gen
        self._idle_handle = self.hass.loop.call_later(
            IDLE_DISCONNECT,
            lambda: self.hass.async_create_task(self._idle_disconnect(gen)),
        )

    async def _idle_disconnect(self, gen: int) -> None:
        async with self._lock:
            if gen != self._idle_gen:
                return  # a newer command re-armed the timer while we waited
            await self._drop()

    async def _drop(self) -> None:
        if self._idle_handle:
            self._idle_handle.cancel()
            self._idle_handle = None
        client, self._client = self._client, None
        if client is not None and client.is_connected:
            await client.disconnect()

    async def disconnect(self) -> None:
        async with self._lock:
            self._idle_gen += 1
            await self._drop()

    async def async_send(self, *frames: bytes | Callable[[], bytes]) -> None:
        """Send frames. A callable is evaluated after connecting, so it sees
        the freshly read lamp state instead of a stale cached one."""
        async with self._lock:
            try:
                client = await self._connect()
                for frame in frames:
                    data = frame() if callable(frame) else frame
                    await client.write_gatt_char(p.CHAR_UUID, data, response=True)
                self._set_available(True)
            except (HiveConnectionError, *_COMM_ERRORS) as err:
                self._set_available(False, err)
                self._notify()
                self._wake.set()  # retry the connection soon, not after 10 min
                if isinstance(err, HiveConnectionError):
                    raise
                raise HiveConnectionError(str(err)) from err
            finally:
                # Also runs on task cancellation: never leave the lamp's single
                # BLE slot occupied after a failed or cancelled write.
                self._schedule_idle()
        self._notify()

    async def async_refresh(self) -> None:
        """Connect (which reads the full state) without changing anything."""
        async with self._lock:
            try:
                was_connected = self.connected
                client = await self._connect()
                if was_connected:
                    await self._read_all(client)
                self._set_available(True)
            except (HiveConnectionError, *_COMM_ERRORS) as err:
                self._set_available(False, err)
                self._notify()
                if isinstance(err, HiveConnectionError):
                    raise
                raise HiveConnectionError(str(err)) from err
            finally:
                self._schedule_idle()
        self._notify()

    # Convenience helpers -------------------------------------------------
    async def turn_off(self, transition: int = 0) -> None:
        if transition > 0:
            # Fade out; remember the level so the next plain turn_on restores
            # it. Evaluated after connecting, so it sees the freshly read level.
            def _fade_frame() -> bytes:
                self._restore_level = self.state.level or self._restore_level
                return p.move_to_level(self._next_seq(), 0, transition)

            await self.async_send(_fade_frame)
        else:
            await self.async_send(p.on_off(self._next_seq(), False))
        self.state.on = False
        self._notify()

    async def turn_on(
        self,
        level: int | None = None,
        mired: int | None = None,
        hs: tuple[int, int] | None = None,
        transition: int = 4,
    ) -> None:
        restore = self._restore_level
        if level is None and restore and mired is None and hs is None:
            level = restore
        frames: list[bytes | Callable[[], bytes]] = []
        if mired is not None:
            frames.append(p.move_to_color_temp(self._next_seq(), mired, transition))
        elif hs is not None:
            frames.append(p.move_to_hue_sat(self._next_seq(), hs[0], hs[1], transition))
        if level is not None:
            frames.append(p.move_to_level(self._next_seq(), level, transition))
        else:
            # Decided after connecting, from the freshly read level: fade in to
            # it (move-to-level also switches on), or plain On if unknown.
            def _on_frame() -> bytes:
                if self.state.level:
                    return p.move_to_level(self._next_seq(), self.state.level, transition)
                return p.on_off(self._next_seq(), True)

            frames.append(_on_frame)
        await self.async_send(*frames)
        self._restore_level = None  # only forget after a successful write
        # Optimistic state, confirmed by the next report
        self.state.on = True
        if level is not None:
            self.state.level = level
        if mired is not None:
            self.state.mired, self.state.color_mode = mired, p.COLOR_MODE_TEMP
        elif hs is not None:
            self.state.hue, self.state.sat = hs
            self.state.color_mode = p.COLOR_MODE_HS
        self._notify()

    async def run_refresh_loop(self) -> None:
        """Keep state fresh and recover after failed connects."""
        while True:
            try:
                await self.async_refresh()
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Refresh of %s failed: %s", self.address, err)
            # Retry quickly while unreachable. In keep-connected mode this is
            # a cheap liveness check that reconnects after a drop.
            delay = (
                RETRY_INTERVAL
                if self.keep_connected or not self.available
                else REFRESH_INTERVAL
            )
            self._wake.clear()
            # A failed command wakes the loop early
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), delay)
