"""Send exactly one alert command over the Observer's Linux USB serial CLI."""
from __future__ import annotations

from contextlib import contextmanager
import time
from typing import Callable

import serial

from .transport import TransportError
from .usb_protocol import normalize_line, parse_alert_reply, parse_hashtag, parse_version

BAUD = 115200
READ_TIMEOUT = 0.15
REPLY_TIMEOUT = 6.0
PROBE_TIMEOUT = 2.0
MAX_LINE_BYTES = 8192


@contextmanager
def _open_port(config: dict):
    port = None
    try:
        # Avoid intentionally asserting the ESP32 reset/boot-control lines.
        port = serial.Serial(port=None, baudrate=BAUD, timeout=READ_TIMEOUT,
                             write_timeout=2, exclusive=True, rtscts=False, dsrdtr=False)
        port.dtr = False
        port.rts = False
        port.port = config["serial_port"]
        port.open()
        # Give the UART a moment to settle, then discard unsolicited old output.
        time.sleep(0.3)
        port.reset_input_buffer()
        yield port
    except (OSError, serial.SerialException) as err:
        raise TransportError(
            "USB no disponible: revisa la ruta, permisos, cable y que picocom/otra integración esté cerrada."
        ) from err
    finally:
        if port is not None and port.is_open:
            try:
                port.close()
            except (OSError, serial.SerialException):
                pass


class Session:
    """Read complete lines (including interleaved observer traffic)."""
    def __init__(self, port):
        self.port = port
        self.buffer = bytearray()
        self.ending = b"\r"

    def write(self, command: str, ending: bytes | None = None) -> None:
        payload = command.encode("utf-8") + (self.ending if ending is None else ending)
        count = self.port.write(payload)
        if count != len(payload):
            raise TransportError("Escritura USB incompleta; no se reintentará automáticamente.")

    def wait_for(self, parser: Callable, timeout: float):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            # Parse previously buffered lines before reading more.
            while b"\n" in self.buffer:
                raw, _, rest = self.buffer.partition(b"\n")
                self.buffer = bytearray(rest)
                line = raw.decode("utf-8", errors="replace")
                result = parser(line)
                if result is not None:
                    return result
            chunk = self.port.read(min(max(self.port.in_waiting, 1), 1024))
            if chunk:
                self.buffer.extend(chunk.replace(b"\r", b"\n"))
                if len(self.buffer) > MAX_LINE_BYTES and b"\n" not in self.buffer:
                    self.buffer.clear()
        raise TransportError("El Heltec no respondió dentro del tiempo de espera.")

    def probe(self) -> str:
        # Read-only probe can safely repeat. Never replay alert commands.
        for ending in (b"\r", b"\r\n", b"\n"):
            self.write("ver", ending)
            try:
                version = self.wait_for(parse_version, PROBE_TIMEOUT)
            except TransportError:
                continue
            self.ending = ending
            return version
        raise TransportError("No se detectó una consola USB MeshCore Observer compatible.")

    def verify_channel(self, config: dict) -> None:
        if not config.get("verify_hashtag", True):
            return
        self.write("get alert.hashtag")
        channel = self.wait_for(parse_hashtag, PROBE_TIMEOUT)
        if channel != config["usb_channel"]:
            raise TransportError(
                "El hashtag de alertas configurado en el Heltec no coincide con Home Assistant."
            )


def check_usb(config: dict) -> None:
    """Read-only verification. Does not transmit LoRa packets."""
    with _open_port(config) as port:
        session = Session(port)
        session.probe()
        session.verify_channel(config)


def publish_usb(config: dict, command: str) -> None:
    """Send one alert; await an explicit acceptance, not device reception."""
    # Guard the only public call so raw serial commands can never be injected.
    if not command.startswith("alert test ") or not command.isprintable():
        raise TransportError("Comando de notificación USB no válido.")
    with _open_port(config) as port:
        session = Session(port)
        session.probe()
        session.verify_channel(config)
        # Clear stale interleaved responses before the only transmitting command.
        session.buffer.clear()
        port.reset_input_buffer()
        session.write(command)
        try:
            result = session.wait_for(parse_alert_reply, REPLY_TIMEOUT)
        except TransportError as err:
            raise TransportError(
                "No se confirmó el envío USB. Puede haberse transmitido; no se repetirá automáticamente."
            ) from err
        if result != "ok":
            raise TransportError("El Heltec rechazó el comando de alerta.")
