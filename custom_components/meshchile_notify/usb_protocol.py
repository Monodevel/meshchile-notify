"""Observer CLI notification validation; no HA or PySerial dependency."""
from __future__ import annotations

import re
from .protocol import CHANNEL, ProtocolError

USB_MAX_BYTES = 120
ALERT_PREFIX = "[test] "
# Paths need to be real /dev devices, or persistent /dev/serial aliases.
DEVICE = re.compile(r"/dev/(?:ttyUSB[0-9]+|ttyACM[0-9]+|serial/by-(?:id|path)/[^\s/]+)\Z")


def validate_usb_config(data: dict) -> dict:
    config = dict(data)
    port = config["serial_port"].strip()
    channel = config["usb_channel"].strip().lstrip("#")
    if not DEVICE.fullmatch(port):
        raise ProtocolError("Usa /dev/ttyUSBx, /dev/ttyACMx o /dev/serial/by-id/...")
    if not CHANNEL.fullmatch(channel):
        raise ProtocolError("Nombre de canal no válido.")
    if not 1 <= config["max_bytes"] <= USB_MAX_BYTES:
        raise ProtocolError(f"El máximo debe estar entre 1 y {USB_MAX_BYTES} bytes.")
    config.update(transport="usb",serial_port=port,usb_channel=channel,channels=channel)
    return config


def build_alert_command(config: dict, channel: str, message: str,
                        title: str | None = None) -> str:
    if channel != config["usb_channel"]:
        raise ProtocolError("USB solo puede usar el canal de alertas configurado en el Heltec.")
    text = f"{title}: {message}" if title else message
    if not message.strip() or not text.isprintable():
        raise ProtocolError("El mensaje debe contener texto imprimible en una sola línea.")
    length = len(text.encode("utf-8"))
    if length > config["max_bytes"]:
        raise ProtocolError(f"Mensaje de {length} bytes; máximo configurado: {config['max_bytes']}.")
    return "alert test " + text


def normalize_line(raw: str) -> str:
    """Console may prefix command replies with an arrow."""
    line=raw.strip()
    if line.startswith("->"):
        line=line[2:].strip()
    return line


def parse_alert_reply(raw: str) -> str | None:
    line=normalize_line(raw)
    if line == "OK - alert sent" or line.startswith("OK - test sent"):
        return "ok"
    if line.startswith(("Error:", "Err -", "Err:", "Unknown command", "??:")):
        return "error"
    return None


def parse_version(raw: str) -> str | None:
    line=normalize_line(raw)
    if line.startswith("v1.") and "observer" in line.lower():
        return line
    return None


def parse_hashtag(raw: str) -> str | None:
    line=normalize_line(raw)
    if line.startswith(">"):
        return line[1:].strip().lstrip("#")
    return None
