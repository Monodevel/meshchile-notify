"""MeshChile Notify integration."""
from __future__ import annotations

import asyncio
import time
import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN, SERVICE_SEND
from .protocol import ProtocolError, RateLimiter, make_message
from .transport import TransportError, publish_message
from .usb_protocol import build_alert_command
from .usb_transport import publish_usb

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
        if self.closed or self.pending >= 5:
            raise HomeAssistantError("MeshChile no disponible o cola completa (máx. 5).")
        self.pending += 1
        try:
            async with self.lock:
                if self.closed:
                    raise HomeAssistantError("MeshChile se está descargando.")
                delay = self.rate.delay(time.monotonic())
                if delay > 15:
                    raise HomeAssistantError(
                        "Límite de frecuencia MeshChile alcanzado; vuelve a intentar más tarde."
                    )
                if delay:
                    await asyncio.sleep(delay)
                if self.closed:
                    raise HomeAssistantError("MeshChile se está descargando.")
                self.rate.record(time.monotonic())
                if usb:
                    command = build_alert_command(self.data, channel, message, title)
                    job = self.hass.async_add_executor_job(publish_usb, self.data, command)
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
    entry.runtime_data = client
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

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
        pass
    return True
