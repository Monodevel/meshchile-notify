"""Observer CLI notification validation; no HA or PySerial dependency."""
from __future__ import annotations

import hashlib
import re
from .protocol import CHANNEL, ProtocolError

USB_MAX_BYTES = 120
PSK = re.compile(r"[0-9A-Fa-f]{32}\Z")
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



def psk_fingerprint(secret: str) -> str:
    """Digest of a 16-byte channel secret; never return the raw key."""
    if not PSK.fullmatch(secret):
        raise ProtocolError("La PSK debe contener exactamente 32 caracteres hexadecimales.")
    return hashlib.sha256(bytes.fromhex(secret)).hexdigest()


def validate_usb_selection(data: dict, kind: str) -> tuple[dict, str | None, bool]:
    """Construct persistent config; keep PSK/application flag ephemeral."""
    values = dict(data)
    secret = values.pop("psk", None)
    apply = bool(values.pop("apply_channel", False))
    values.pop("psk_fingerprint", None)
    if kind not in ("hashtag", "private"):
        raise ProtocolError("Tipo de canal inválido.")
    config = validate_usb_config(values)
    config["channel_kind"] = kind
    config["verify_hashtag"] = kind == "hashtag"
    if kind == "hashtag":
        if config["usb_channel"].lower() in ("public", "test", "bot"):
            raise ProtocolError("El firmware no permite este canal para alertas.")
        return config, None, apply
    if not isinstance(secret, str):
        raise ProtocolError("Introduce la PSK privada de 32 caracteres hexadecimales.")
    secret = secret.strip()
    config["psk_fingerprint"] = psk_fingerprint(secret)
    return config, secret.lower(), apply


def parse_psk_fingerprint(raw: str) -> str | None:
    """Read the serial response without returning or logging the key."""
    line = normalize_line(raw)
    if not line.startswith(">"):
        return None
    value = line[1:].strip()
    if value.lower() in ("(unset)", "unset", "(sin definir)"):
        return ""
    if PSK.fullmatch(value):
        return psk_fingerprint(value)
    return None


def parse_channel_write_reply(raw: str) -> str | None:
    line = normalize_line(raw)
    if line == "OK - alert.psk updated" or line.startswith("OK - alert.hashtag:"):
        return "ok"
    if line.startswith(("Error:", "Err -", "Err:", "Unknown command", "??:")):
        return "error"
    return None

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
