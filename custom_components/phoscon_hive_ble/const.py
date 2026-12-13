"""Constants for the Phoscon Hive BLE integration."""

DOMAIN = "phoscon_hive_ble"
LOCAL_NAME = "Hive"
IDLE_DISCONNECT = 20  # seconds; the lamp accepts only one BLE client at a time
REFRESH_INTERVAL = 600  # seconds between state refreshes (briefly occupies the lamp)
RETRY_INTERVAL = 30  # seconds between attempts while the lamp is unreachable
CONF_KEEP_CONNECTED = "keep_connected"
