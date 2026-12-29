"""MeshChile Notify integration."""
from __future__ import annotations

import asyncio
import time
import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN, SERVICE_SEND
from .protocol import ProtocolError, RateLimiter, make_message
from .transport import TransportError, publish_message
from .usb_protocol import build_alert_command
from .usb_transport import UsbConnection, check_usb, configure_usb

PLATFORMS = [Platform.NOTIFY]
SERVICE_SCHEMA = vol.Schema({
    vol.Required("channel"): cv.string,
    vol.Required("message"): cv.string,
    vol.Optional("title"): cv.string,
})


class MeshChileClient:
    """Serialize sends and bound the queue; never retry ambiguous delivery."""

    def __init__(self, hass: HomeAssistant, data: dict):
        self.hass = hass
        self.data = dict(data)
        self.lock = asyncio.Lock()
        self.rate = RateLimiter()
        self.pending = 0
        self.closed = False
        self.reconfiguring = False
        self.usb = UsbConnection(self.data) if self.data.get("transport") == "usb" else None

    async def async_check_usb(self, config: dict):
        """Allow reconfiguration to verify an already-open physical port."""
        def verify():
            if self.usb is not None and self.usb.same_port(config):
                self.usb.check(config)
            else:
                check_usb(config)

        async with self.lock:
            if self.closed:
                raise TransportError("La integración se está descargando.")
            await self.hass.async_add_executor_job(verify)

    async def async_configure_usb(self, config: dict, secret: str | None, apply: bool):
        """Change the radio destination atomically with respect to active sends."""
        def configure():
            if self.usb is not None and self.usb.same_port(config):
                self.usb.configure(config, secret, apply)
            else:
                configure_usb(config, secret, apply)

        async with self.lock:
            if self.closed:
                raise TransportError("La integración se está descargando.")
            previous_state = self.reconfiguring
            self.reconfiguring = True
            job = self.hass.async_add_executor_job(configure)
            try:
                await asyncio.shield(job)
            except asyncio.CancelledError:
                try:
                    await job
                finally:
                    # The desired change may already have been written.
                    self.reconfiguring = previous_state or apply
                raise
            except TransportError:
                # A rejected or ambiguous write may have changed the radio.
                # Block old notifications until reconfiguration or reload.
                self.reconfiguring = previous_state or apply
                raise
            # Prevent old-channel actions before the config-flow reload completes.

    async def async_send(self, channel: str, message: str, title: str | None = None):
        usb = self.data.get("transport", "mqtt") == "usb"
        try:
            # Validate before queuing; regenerate MQTT timestamp after waiting.
            if usb:
                build_alert_command(self.data, channel, message, title)
            else:
                make_message(self.data, channel, message, title)
        except ProtocolError as err:
            raise HomeAssistantError(str(err)) from err
        if self.closed or self.reconfiguring or self.pending >= 5:
            raise HomeAssistantError("MeshChile no disponible o cola completa (máx. 5).")
        self.pending += 1
        try:
            async with self.lock:
                if self.closed or self.reconfiguring:
                    raise HomeAssistantError("MeshChile se está descargando o reconfigurando.")
                delay = self.rate.delay(time.monotonic())
                if delay > 15:
                    raise HomeAssistantError(
                        "Límite de frecuencia MeshChile alcanzado; vuelve a intentar más tarde."
                    )
                if delay:
                    await asyncio.sleep(delay)
                if self.closed or self.reconfiguring:
                    raise HomeAssistantError("MeshChile se está descargando o reconfigurando.")
                self.rate.record(time.monotonic())
                if usb:
                    command = build_alert_command(self.data, channel, message, title)
                    job = self.hass.async_add_executor_job(self.usb.send, command)
                else:
                    topic, payload = make_message(self.data, channel, message, title)
                    job = self.hass.async_add_executor_job(publish_message, self.data, topic, payload)
                # Finish the active exchange even if an automation cancels its call.
                try:
                    await asyncio.shield(job)
                except asyncio.CancelledError:
                    try:
                        await job
                    except TransportError:
                        pass
                    raise
                except TransportError as err:
                    raise HomeAssistantError(str(err)) from err
        finally:
            self.pending -= 1


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    client = MeshChileClient(hass, dict(entry.data))
    if client.usb is not None:
        try:
            await client.async_check_usb(client.data)
        except TransportError as err:
            raise ConfigEntryNotReady(str(err)) from err
    entry.runtime_data = client
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        if client.usb is not None:
            await hass.async_add_executor_job(client.usb.close)
        raise

    async def handle(call: ServiceCall):
        await client.async_send(call.data["channel"], call.data["message"], call.data.get("title"))

    hass.services.async_register(DOMAIN, SERVICE_SEND, handle, schema=SERVICE_SCHEMA)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    client = entry.runtime_data
    client.closed = True
    hass.services.async_remove(DOMAIN, SERVICE_SEND)
    # Avoid reconnecting with the same identity before an in-flight call completes.
    async with client.lock:
        if client.usb is not None:
            await hass.async_add_executor_job(client.usb.close)
    return True
