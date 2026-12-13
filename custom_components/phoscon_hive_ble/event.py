"""Event entity for the Hive's rotary knob."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .hive import HiveDevice
from .light import device_info


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([HiveKnob(hass.data[DOMAIN][entry.entry_id])])


class HiveKnob(EventEntity):
    """Knob events. Only delivered while the connection is kept open."""

    _attr_has_entity_name = True
    _attr_translation_key = "knob"
    _attr_event_types = ["rotate_right", "rotate_left", "press"]

    def __init__(self, device: HiveDevice) -> None:
        self._device = device
        self._attr_unique_id = f"{device.address}_knob"
        self._attr_device_info = device_info(device)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._device.add_event_listener(self._on_event))
        self.async_on_remove(self._device.add_listener(self._changed))

    @property
    def available(self) -> bool:
        # Events can only arrive while the lamp connection is open
        return self._device.available and self._device.connected

    @callback
    def _changed(self) -> None:
        self.async_write_ha_state()

    @callback
    def _on_event(self, event_type: str) -> None:
        self._trigger_event(event_type)
        self.async_write_ha_state()
