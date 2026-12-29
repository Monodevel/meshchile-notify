"""Bounded MQTT v3.1.1 exchanges using Paho, independent of HA MQTT."""
from __future__ import annotations

import ssl
import time
from typing import Any

import paho.mqtt.client as mqtt

CONNECT_TIMEOUT = 10.0
ACK_TIMEOUT = 10.0


class TransportError(Exception):
    """MQTT operation failed (may have been delivered after transmission)."""


class AuthError(TransportError):
    """Broker rejected authentication or authorization."""


def _pump(client: mqtt.Client, predicate, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TransportError("Tiempo de espera MQTT agotado.")
        rc = client.loop(timeout=min(remaining, 0.5))
        if rc != mqtt.MQTT_ERR_SUCCESS and not predicate():
            raise TransportError(f"Error de red MQTT ({int(rc)}).")


def _exchange(config: dict[str, Any], topic: str | None = None,
              payload: str | None = None) -> None:
    """Connect, optionally publish QoS 1, then disconnect in all cases."""
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id="ha-meshchile-" + config["origin_bridge"][:20],
        protocol=mqtt.MQTTv311,
        clean_session=True,
    )
    client.connect_timeout = CONNECT_TIMEOUT
    client.username_pw_set(config["username"], config["password"])
    client.tls_set_context(ssl.create_default_context())
    result = []

    def on_connect(_client, _userdata, _flags, reason_code, _properties):
        result.append(reason_code)

    client.on_connect = on_connect
    try:
        rc = client.connect(config["host"], config["port"], keepalive=30)
        if rc != mqtt.MQTT_ERR_SUCCESS:
            raise TransportError(f"Error de conexión MQTT ({int(rc)}).")
        _pump(client, lambda: bool(result), CONNECT_TIMEOUT)
        if result[0].is_failure:
            if result[0].value in (134, 135):
                raise AuthError("El broker rechazó el usuario o la contraseña.")
            raise TransportError(f"Conexión rechazada: {result[0]}.")
        if topic is not None:
            info = client.publish(topic, payload, qos=1, retain=False)
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                raise TransportError(f"No se pudo publicar ({int(info.rc)}).")
            # A lost acknowledgement is ambiguous. Do not replay automatically.
            _pump(client, info.is_published, ACK_TIMEOUT)
    except (OSError, RuntimeError, ValueError) as err:
        raise TransportError(f"Falló la operación MQTT/TLS: {type(err).__name__}.") from err
    finally:
        try:
            client.disconnect()
        except (OSError, RuntimeError):
            pass


def check_connection(config: dict[str, Any]) -> None:
    """Validate TLS and authentication without sending a radio message."""
    _exchange(config)


def publish_message(config: dict[str, Any], topic: str, payload: str) -> None:
    """Publish and wait for broker acknowledgment (not LoRa delivery)."""
    _exchange(config, topic, payload)
