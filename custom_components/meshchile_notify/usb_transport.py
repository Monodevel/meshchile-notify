"""Observer USB serial transport with a persistent port and boot-aware probe."""
from __future__ import annotations

import os
import time
from typing import Callable

import serial

from .transport import TransportError
from .usb_protocol import (
    parse_alert_reply, parse_hashtag, parse_version, parse_psk_fingerprint,
    parse_channel_write_reply, psk_fingerprint,
)

BAUD = 115200
READ_TIMEOUT = 0.15
REPLY_TIMEOUT = 6.0
# CP210x/ESP32 can reboot when an application opens the UART. Allow 24 s
# for startup, retrying only the harmless read-only version command.
PROBE_TIMEOUT = 4.0
PROBE_ENDINGS = (b"\r", b"\r", b"\r", b"\r", b"\r\n", b"\n")
MAX_LINE_BYTES = 8192
USB_ERROR = (
    "USB no disponible: revisa la ruta, permisos, cable y que picocom/"
    "otra integración esté cerrada."
)


class ChannelMismatch(TransportError):
    """The firmware reports a different destination."""


class Session:
    """Read complete lines (including interleaved observer traffic)."""
    def __init__(self, port):
        self.port = port
        self.buffer = bytearray()
        self.ending = b"\r"

    def clear_input(self) -> None:
        self.buffer.clear()
        self.port.reset_input_buffer()

    def write(self, command: str, ending: bytes | None = None) -> None:
        payload = command.encode("utf-8") + (self.ending if ending is None else ending)
        count = self.port.write(payload)
        if count != len(payload):
            raise TransportError("Escritura USB incompleta; no se reintentará automáticamente.")

    def wait_for(self, parser: Callable, timeout: float):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            while b"\n" in self.buffer:
                raw, _, rest = self.buffer.partition(b"\n")
                self.buffer = bytearray(rest)
                result = parser(raw.decode("utf-8", errors="replace"))
                if result is not None:
                    return result
            chunk = self.port.read(min(max(self.port.in_waiting, 1), 1024))
            if chunk:
                self.buffer.extend(chunk.replace(b"\r", b"\n"))
                if len(self.buffer) > MAX_LINE_BYTES and b"\n" not in self.buffer:
                    self.buffer.clear()
        raise TransportError("El Heltec no respondió dentro del tiempo de espera.")

    def probe(self) -> str:
        # An initial 'Firmware: ...' boot banner is not a CLI response.
        # The observed CLI can take several seconds to respond to 'ver'.
        for ending in PROBE_ENDINGS:
            self.write("ver", ending)
            try:
                version = self.wait_for(parse_version, PROBE_TIMEOUT)
            except TransportError:
                continue
            self.ending = ending
            return version
        raise TransportError(
            "No se detectó una consola MeshCore Observer después de esperar su arranque."
        )

    def read_hashtag(self) -> str:
        self.clear_input()
        self.write("get alert.hashtag")
        return self.wait_for(parse_hashtag, PROBE_TIMEOUT)

    def read_psk_fingerprint(self) -> str:
        self.clear_input()
        self.write("get alert.psk")
        try:
            return self.wait_for(parse_psk_fingerprint, PROBE_TIMEOUT)
        except TransportError as err:
            raise TransportError("No se pudo verificar la configuración PSK por USB.") from err

    def verify_channel(self, config: dict) -> None:
        if config.get("channel_kind") == "private":
            if self.read_hashtag().lower() not in ("(unset)", "unset", "(sin definir)", ""):
                raise ChannelMismatch("La radio tiene un hashtag activo, no el canal privado esperado.")
            if self.read_psk_fingerprint() != config.get("psk_fingerprint"):
                raise ChannelMismatch("La PSK de la radio no coincide con la configuración.")
        elif config.get("verify_hashtag", True):
            if self.read_hashtag() != config["usb_channel"]:
                raise ChannelMismatch(
                    "El hashtag de alertas configurado en el Heltec no coincide con Home Assistant."
                )

    def configure_channel(self, config: dict, secret: str | None, apply: bool) -> None:
        """Read existing configuration; only write on explicit approval and mismatch."""
        # Preflight private getter before changing any persistent radio settings.
        if config.get("channel_kind") == "private":
            self.read_psk_fingerprint()
        try:
            self.verify_channel(config)
            return
        except ChannelMismatch:
            if not apply:
                raise

        if config.get("channel_kind") == "private":
            if secret is None or psk_fingerprint(secret) != config.get("psk_fingerprint"):
                raise TransportError("No se proporcionó una PSK válida para configurar el Heltec.")
            command = "set alert.psk " + secret
        else:
            command = "set alert.hashtag " + config["usb_channel"]

        self.clear_input()
        self.write(command)
        try:
            reply = self.wait_for(parse_channel_write_reply, REPLY_TIMEOUT)
        except TransportError:
            # A lost acknowledgement is ambiguous: inspect, never replay.
            self.verify_channel(config)
            return
        if reply != "ok":
            raise TransportError("El Heltec rechazó el cambio de canal.")
        self.verify_channel(config)


class UsbConnection:
    """Keep the port open to avoid restarting the repeater on each alert.

    All methods are blocking and must run in one serialized executor call
    at a time. Closing after ambiguous transmission never replays an alert.
    """
    def __init__(self, config: dict):
        self.config = dict(config)
        self.port = None
        self.session = None

    def same_port(self, config: dict) -> bool:
        return os.path.realpath(self.config["serial_port"]) == os.path.realpath(
            config["serial_port"]
        )

    def close(self) -> None:
        port = self.port
        self.port = None
        self.session = None
        if port is not None and port.is_open:
            try:
                port.close()
            except (OSError, serial.SerialException):
                pass

    def _ensure_session(self) -> Session:
        if self.port is not None and self.port.is_open and self.session is not None:
            return self.session
        self.close()
        self.port = serial.Serial(
            port=None, baudrate=BAUD, timeout=READ_TIMEOUT,
            write_timeout=2, exclusive=True, rtscts=False, dsrdtr=False,
        )
        self.port.dtr = False
        self.port.rts = False
        self.port.port = self.config["serial_port"]
        self.port.open()
        time.sleep(0.3)
        self.port.reset_input_buffer()
        self.session = Session(self.port)
        self.session.probe()
        return self.session

    def check(self, config: dict | None = None) -> None:
        """Read-only check, optionally verifying new settings on the same device."""
        try:
            session = self._ensure_session()
            session.verify_channel(self.config if config is None else config)
        except (OSError, serial.SerialException) as err:
            self.close()
            raise TransportError(USB_ERROR) from err
        except TransportError:
            self.close()
            raise

    def configure(self, config: dict, secret: str | None, apply: bool) -> None:
        """Program the selected channel after explicit configuration-form approval."""
        try:
            self._ensure_session().configure_channel(config, secret, apply)
        except (OSError, serial.SerialException) as err:
            self.close()
            raise TransportError(USB_ERROR) from err
        except TransportError:
            self.close()
            raise

    def send(self, command: str) -> None:
        if not command.startswith("alert test ") or not command.isprintable():
            raise TransportError("Comando de notificación USB no válido.")
        try:
            session = self._ensure_session()
            session.verify_channel(self.config)
            session.clear_input()
            session.write(command)
            try:
                result = session.wait_for(parse_alert_reply, REPLY_TIMEOUT)
            except TransportError as err:
                raise TransportError(
                    "No se confirmó el envío USB. Puede haberse transmitido; "
                    "no se repetirá automáticamente."
                ) from err
            if result != "ok":
                raise TransportError("El Heltec rechazó el comando de alerta.")
        except (OSError, serial.SerialException) as err:
            self.close()
            raise TransportError(USB_ERROR) from err
        except TransportError:
            # Any failed command/ack may leave the stream out of sync. Reconnect
            # on a later independent call, never automatically replay an alert.
            self.close()
            raise


def check_usb(config: dict) -> None:
    """Temporary read-only connection for initial configuration."""
    connection = UsbConnection(config)
    try:
        connection.check()
    finally:
        connection.close()


def publish_usb(config: dict, command: str) -> None:
    """One-shot helper; HA uses the persistent UsbConnection instead."""
    connection = UsbConnection(config)
    try:
        connection.send(command)
    finally:
        connection.close()


def configure_usb(config: dict, secret: str | None, apply: bool) -> None:
    """Temporary connection for a user's explicit channel configuration."""
    connection = UsbConnection(config)
    try:
        connection.configure(config, secret, apply)
    finally:
        connection.close()
