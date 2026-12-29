"""Configuration values."""
DOMAIN = "meshchile_notify"
DEFAULT_HOST = "bridge-msc.meshchile.cl"
DEFAULT_PORT = 8884
DEFAULT_PREFIX = "meshchan/CL"
DEFAULT_CHANNELS = "bots"
DEFAULT_SENDER = "HOME-ASSISTANT"
DEFAULT_ISLAND = ""
DEFAULT_MAX_BYTES = 120
MAX_BYTES = 142
SERVICE_SEND = "send_message"
CONF_PREFIX = "prefix"
CONF_CHANNELS = "channels"
CONF_SENDER = "sender"
CONF_ISLAND = "origin_island"
CONF_BRIDGE = "origin_bridge"
CONF_MAX_BYTES = "max_bytes"

CONF_TRANSPORT = "transport"
TRANSPORT_USB = "usb"
TRANSPORT_MQTT = "mqtt"
DEFAULT_SERIAL_PORT = "/dev/ttyUSB0"
DEFAULT_SERIAL_BAUD = 115200
DEFAULT_USB_CHANNEL = "ha-alertas"
DEFAULT_USB_MAX_BYTES = 100
