"""Constants for TP-Link Deco."""

from homeassistant.components.device_tracker.const import (
    DEFAULT_CONSIDER_HOME as DEFAULT_CONSIDER_HOME_SPAN,
)

# Base component constants
DOMAIN = "tplink_deco"

COORDINATOR_CLIENTS_KEY = "clients"
COORDINATOR_DECOS_KEY = "decos"
COORDINATOR_MOBILE_KEY = "mobile_data"
COORDINATOR_MODE_KEY = "operating_mode"
COORDINATOR_RESERVATIONS_KEY = "address_reservations"
COORDINATOR_WIRELESS_KEY = "wireless"
SYSLOG_FORWARDER_KEY = "syslog_forwarder"
OPERATING_MODE_ACCESS_POINT = "access_point"
OPERATING_MODE_ROUTER = "router"
OPERATING_MODE_UNKNOWN = "unknown"
CLIENT_BLOCK_CONTROLS_KEY = "client_block_controls"
CLIENT_RENAME_CONTROLS_KEY = "client_rename_controls"
WIFI_OPTIMIZATION_KEY = "wifi_optimization"
LED_STATUS_KEY = "led_status"
MESH_HEALTH_KEY = "mesh_health"
SATELLITE_PERFORMANCE_KEY = "satellite_performance"
SERVICE_CHECK_MESH_HEALTH = "check_mesh_health"

DEFAULT_CONSIDER_HOME = DEFAULT_CONSIDER_HOME_SPAN.total_seconds()
DEFAULT_DECO_POSTFIX = "Deco"
DEFAULT_ENABLE_NEW_CLIENT_TRACKERS = False
DEFAULT_EXPOSE_WIFI_SSIDS = False
DEFAULT_LINK_CLIENT_DEVICES = True
DEFAULT_SCAN_INTERVAL = 30
DEFAULT_TIMEOUT_ERROR_RETRIES = 1
DEFAULT_TIMEOUT_SECONDS = 30
DEFAULT_SYSLOG_ENABLED = False
DEFAULT_SYSLOG_INTERVAL = 300
DEFAULT_SYSLOG_LOG_LEVEL = "ALL"
DEFAULT_SYSLOG_PORT = 514
DEFAULT_SYSLOG_PROTOCOL = "udp"
MIN_SYSLOG_INTERVAL = 60

SYSLOG_PROTOCOL_TCP = "tcp"
SYSLOG_PROTOCOL_UDP = "udp"

DEVICE_TYPE_CLIENT = "client"
DEVICE_TYPE_DECO = "deco"

# Attributes
ATTR_BSSID_BAND2_4 = "bssid_band2_4"
ATTR_BSSID_BAND5 = "bssid_band5"
ATTR_BACKHAUL_BSSID_BAND2_4 = "backhaul_bssid_band2_4"
ATTR_BACKHAUL_BSSID_BAND5 = "backhaul_bssid_band5"
ATTR_CONNECTION_TYPE = "connection_type"
ATTR_DECO_DEVICE = "deco_device"
ATTR_DECO_MAC = "deco_mac"
ATTR_DEVICE_MODEL = "device_model"
ATTR_DEVICE_TYPE = "device_type"
ATTR_DOWN_KILOBYTES_PER_S = "down_kilobytes_per_s"
ATTR_INTERFACE = "interface"
ATTR_INTERNET_ONLINE = "internet_online"
ATTR_MASTER = "master"
ATTR_RESERVED_IP = "reserved_ip"
ATTR_SIGNAL_BAND2_4 = "signal_band2_4"
ATTR_SIGNAL_BAND5 = "signal_band5"
ATTR_SSID = "ssid"
ATTR_UP_KILOBYTES_PER_S = "up_kilobytes_per_s"
ATTR_UI_DEVICE_NAME = "ui_device_name"
ATTR_UPLINK_SOURCE = "uplink_source"

# Config
CONF_CLIENT_PREFIX = "client_prefix"
CONF_CLIENT_POSTFIX = "client_postfix"
CONF_DECO_PREFIX = "deco_prefix"
CONF_DECO_POSTFIX = "deco_postfix"
CONF_DEVICE_LIST_INTERVAL = "device_list_interval"
CONF_ENABLE_NEW_CLIENT_TRACKERS = "enable_new_client_trackers"
CONF_EXPERIMENTAL_CLIENT_BLOCK_CONTROLS = "experimental_client_block_controls"
CONF_EXPERIMENTAL_CLIENT_RENAME_CONTROLS = "experimental_client_rename_controls"
CONF_EXPERIMENTAL_DHCP_RESERVATIONS = "experimental_dhcp_reservations"
CONF_EXPERIMENTAL_WIFI_OPTIMIZATION = "experimental_wifi_optimization"
CONF_EXPERIMENTAL_LED_STATUS = "experimental_led_status"
CONF_ALLOW_WIFI_AUTOMATIONS = "allow_wifi_automations"
CONF_EXPOSE_WIFI_SSIDS = "expose_wifi_ssids"
CONF_LINK_CLIENT_DEVICES = "link_client_devices"
CONF_MANUAL_UPLINKS = "manual_uplinks"
CONF_SATELLITE_PERFORMANCE = "satellite_performance"
CONF_SYSLOG_ENABLED = "syslog_enabled"
CONF_SYSLOG_HOST = "syslog_host"
CONF_SYSLOG_INTERVAL = "syslog_interval"
CONF_SYSLOG_LOG_LEVEL = "syslog_log_level"
CONF_SYSLOG_PORT = "syslog_port"
CONF_SYSLOG_PROTOCOL = "syslog_protocol"
CONF_SYSLOG_RESTAMP_OLD = "syslog_restamp_old"
CONF_TIMEOUT_ERROR_RETRIES = "timeout_error_retries"
CONF_TIMEOUT_SECONDS = "timeout_seconds"
CONF_VERIFY_SSL = "verify_ssl"
CONF_TLS_FINGERPRINT = "tls_fingerprint"
CONF_WIFI_OPTIMIZATION_EMAIL = "wifi_optimization_email"
CONF_WIFI_OPTIMIZATION_FINGERPRINT = "wifi_optimization_fingerprint"

# Signals
SIGNAL_CLIENT_ADDED = f"{DOMAIN}-client-added"
SIGNAL_DECO_ADDED = f"{DOMAIN}-deco-added"

# Services
SERVICE_REBOOT_DECO = "reboot_deco"
SERVICE_PAUSE_POLLING = "pause_polling"
SERVICE_RESUME_POLLING = "resume_polling"
SERVICE_DOWNLOAD_SYSTEM_LOG = "download_system_log"
SERVICE_SCAN_WIFI = "scan_wifi"
SERVICE_OPTIMIZE_WIFI = "optimize_wifi"
SERVICE_SET_CLIENT_BLOCKED = "set_client_blocked"
SERVICE_RENAME_CLIENT = "rename_client"
SERVICE_READ_WIFI_SCAN_RESULT = "read_wifi_scan_result"
# Platforms
PLATFORMS = [
    "device_tracker",
    "sensor",
    "binary_sensor",
    "switch",
    "select",
    "button",
    "text",
]
