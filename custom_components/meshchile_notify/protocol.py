"""MeshChan v1 envelope (independent of Home Assistant)."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import json
import re
import secrets
import time

CHANNEL = re.compile(r"[A-Za-z0-9_-]{1,32}\Z")
SENDER = re.compile(r"[A-Za-z0-9_-]{1,32}\Z")
ISLAND = re.compile(r"[A-Z0-9]{3}\Z")
BRIDGE = re.compile(r"[a-fA-F0-9]{64}\Z")
TOPIC_PREFIX = re.compile(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*\Z")


class ProtocolError(ValueError):
    """Invalid outgoing notification."""


def parse_channels(raw: str) -> tuple[str, ...]:
    channels = tuple(part.strip() for part in raw.split(","))
    if not channels or any(not CHANNEL.fullmatch(ch) for ch in channels):
        raise ProtocolError("Canales inválidos. Usa letras, números, guion o guion bajo.")
    if len({ch.lower() for ch in channels}) != len(channels):
        raise ProtocolError("No se admiten canales duplicados.")
    return channels


def validate_config(data: dict) -> dict:
    normalized = dict(data)
    host = normalized["host"].strip()
    if not host or any(c.isspace() or c in "/:" for c in host):
        raise ProtocolError("Host inválido: usa un nombre DNS o una IPv4 sin protocolo.")
    normalized["host"] = host
    normalized["prefix"] = normalized["prefix"].strip().rstrip("/")
    if not TOPIC_PREFIX.fullmatch(normalized["prefix"]):
        raise ProtocolError("Prefijo MQTT inválido.")
    normalized["sender"] = normalized["sender"].strip()
    normalized["origin_island"] = normalized["origin_island"].strip().upper()
    if not SENDER.fullmatch(normalized["sender"]):
        raise ProtocolError("Remitente inválido.")
    if not ISLAND.fullmatch(normalized["origin_island"]):
        raise ProtocolError("Identificador de isla: tres caracteres alfanuméricos.")
    normalized["channels"] = ",".join(parse_channels(normalized["channels"]))
    if not 1 <= normalized["max_bytes"] <= 142:
        raise ProtocolError("El límite debe estar entre 1 y 142 bytes.")
    if not 1 <= normalized["port"] <= 65535:
        raise ProtocolError("Puerto inválido.")
    if not normalized["username"] or not normalized["password"]:
        raise ProtocolError("Se requieren usuario y contraseña.")
    return normalized


def make_message(config: dict, channel: str, message: str,
                 title: str | None = None, *, now: int | None = None,
                 message_id: str | None = None) -> tuple[str, str]:
    if channel not in parse_channels(config["channels"]):
        raise ProtocolError("Canal no configurado.")
    text = f"{title}: {message}" if title else message
    if not message.strip() or "\x00" in text:
        raise ProtocolError("El mensaje está vacío o contiene caracteres no válidos.")
    length = len(text.encode("utf-8"))
    limit = config["max_bytes"]
    if length > limit:
        raise ProtocolError(f"Mensaje de {length} bytes; máximo configurado: {limit}.")
    if not BRIDGE.fullmatch(config["origin_bridge"]):
        raise ProtocolError("Identidad del bridge inválida.")
    data = {
        "v": 1,
        "id": message_id or secrets.token_hex(8),
        "channel": channel,
        "text": text,
        "sender": config["sender"],
        "sender_id": config["sender"],
        "origin_bridge": config["origin_bridge"],
        "origin_island": config["origin_island"],
        "ts": int(time.time()) if now is None else now,
    }
    return f'{config["prefix"]}/{channel}', json.dumps(
        data, ensure_ascii=False, separators=(",", ":")
    )


@dataclass
class RateLimiter:
    """Conservative local rate, applied across all channels."""
    interval: float = 3.0
    per_minute: int = 10
    attempts: deque[float] = field(default_factory=deque)

    def delay(self, now: float) -> float:
        while self.attempts and now - self.attempts[0] >= 60:
            self.attempts.popleft()
        minimum = self.attempts[-1] + self.interval - now if self.attempts else 0
        window = self.attempts[0] + 60 - now if len(self.attempts) >= self.per_minute else 0
        return max(0, minimum, window)

    def record(self, now: float) -> None:
        self.attempts.append(now)
