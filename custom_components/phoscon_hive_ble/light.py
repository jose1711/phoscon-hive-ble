"""Light platform for Phoscon Hive."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_HS_COLOR,
    ATTR_TRANSITION,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import protocol as p
from .const import DOMAIN
from .hive import HiveConnectionError, HiveDevice


_UNREACHABLE = (
    "The Hive lamp is not reachable over Bluetooth. Close the Phoscon app on your "
    "phone (it takes over the lamp's single connection) and check the range."
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([HiveLight(hass.data[DOMAIN][entry.entry_id])])


def device_info(device: HiveDevice) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, device.address)},
        connections={("bluetooth", device.address)},
        name=device.name,
        manufacturer="Phoscon",
        model="Hive",
    )


class HiveLight(LightEntity):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    _attr_supported_color_modes = {ColorMode.COLOR_TEMP, ColorMode.HS}
    _attr_supported_features = LightEntityFeature.TRANSITION
    _attr_min_color_temp_kelvin = p.mired_to_kelvin(p.MAX_MIRED)
    _attr_max_color_temp_kelvin = p.mired_to_kelvin(p.MIN_MIRED)

    def __init__(self, device: HiveDevice) -> None:
        self._device = device
        self._attr_unique_id = f"{device.address}_light"
        self._attr_device_info = device_info(device)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._device.add_listener(self._changed))

    @callback
    def _changed(self) -> None:
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return self._device.available

    @property
    def is_on(self) -> bool | None:
        return self._device.state.on

    @property
    def brightness(self) -> int | None:
        level = self._device.state.level
        if level is None:
            return None
        return max(1, round(level * 255 / 254))

    @property
    def color_mode(self) -> ColorMode:
        if self._device.state.color_mode == p.COLOR_MODE_HS:
            return ColorMode.HS
        return ColorMode.COLOR_TEMP

    @property
    def color_temp_kelvin(self) -> int | None:
        mired = self._device.state.mired
        return p.mired_to_kelvin(mired) if mired else None

    @property
    def hs_color(self) -> tuple[float, float] | None:
        s = self._device.state
        if s.hue is None or s.sat is None:
            return None
        return (s.hue * 360 / 254, s.sat * 100 / 254)

    async def async_turn_on(self, **kwargs: Any) -> None:
        level = None
        if ATTR_BRIGHTNESS in kwargs:
            level = max(1, round(kwargs[ATTR_BRIGHTNESS] * 254 / 255))
        mired = hs = None
        if ATTR_COLOR_TEMP_KELVIN in kwargs:
            mired = p.kelvin_to_mired(kwargs[ATTR_COLOR_TEMP_KELVIN])
        elif ATTR_HS_COLOR in kwargs:
            h, s = kwargs[ATTR_HS_COLOR]
            hs = (round(h * 254 / 360), round(s * 254 / 100))
        transition = round(kwargs.get(ATTR_TRANSITION, 0.4) * 10)
        try:
            await self._device.turn_on(level=level, mired=mired, hs=hs, transition=transition)
        except HiveConnectionError as err:
            raise HomeAssistantError(_UNREACHABLE) from err

    async def async_turn_off(self, **kwargs: Any) -> None:
        transition = round(kwargs.get(ATTR_TRANSITION, 0) * 10)
        try:
            await self._device.turn_off(transition)
        except HiveConnectionError as err:
            raise HomeAssistantError(_UNREACHABLE) from err
