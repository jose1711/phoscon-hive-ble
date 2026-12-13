"""Phoscon Hive lamp over Bluetooth LE."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, CONF_NAME, Platform
from homeassistant.core import HomeAssistant

from .const import CONF_KEEP_CONNECTED, DOMAIN
from .hive import HiveDevice

PLATFORMS = [Platform.EVENT, Platform.LIGHT, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    device = HiveDevice(
        hass,
        entry.data[CONF_ADDRESS],
        entry.data.get(CONF_NAME, "Hive"),
        entry.options.get(CONF_KEEP_CONNECTED, False),
    )
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = device
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    # Read state in the background and retry while the lamp is out of range.
    entry.async_create_background_task(hass, device.run_refresh_loop(), "hive_refresh")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if unload := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        device: HiveDevice = hass.data[DOMAIN].pop(entry.entry_id)
        await device.disconnect()
    return unload


async def _options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
