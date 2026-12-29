"""Visual configuration for MeshChile USB or MQTT transport."""
from __future__ import annotations

import logging
import secrets
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers import selector

from .const import (
    DOMAIN, DEFAULT_HOST, DEFAULT_PORT, DEFAULT_PREFIX, DEFAULT_CHANNELS,
    DEFAULT_SENDER, DEFAULT_ISLAND, DEFAULT_MAX_BYTES,
    DEFAULT_SERIAL_PORT, DEFAULT_USB_CHANNEL, DEFAULT_USB_MAX_BYTES,
)
from .protocol import ProtocolError, validate_config
from .transport import AuthError, TransportError, check_connection
from .usb_protocol import validate_usb_config
from .usb_transport import check_usb

_LOGGER = logging.getLogger(__name__)


def _mqtt_schema(values: dict) -> vol.Schema:
    return vol.Schema({
        vol.Required("host", default=values.get("host", DEFAULT_HOST)): str,
        vol.Required("port", default=values.get("port", DEFAULT_PORT)):
            vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
        vol.Required("username", default=values.get("username", "")): str,
        vol.Required("password"): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        ),
        vol.Required("prefix", default=values.get("prefix", DEFAULT_PREFIX)): str,
        vol.Required("channels", default=values.get("channels", DEFAULT_CHANNELS)): str,
        vol.Required("sender", default=values.get("sender", DEFAULT_SENDER)): str,
        vol.Required("origin_island", default=values.get("origin_island", DEFAULT_ISLAND)): str,
        vol.Required("max_bytes", default=values.get("max_bytes", DEFAULT_MAX_BYTES)):
            vol.All(vol.Coerce(int), vol.Range(min=1, max=142)),
    })


def _usb_schema(values: dict) -> vol.Schema:
    return vol.Schema({
        vol.Required("serial_port", default=values.get("serial_port", DEFAULT_SERIAL_PORT)): str,
        vol.Required("usb_channel", default=values.get("usb_channel", DEFAULT_USB_CHANNEL)): str,
        vol.Required("verify_hashtag", default=values.get("verify_hashtag", True)): bool,
        vol.Required("max_bytes", default=values.get("max_bytes", DEFAULT_USB_MAX_BYTES)):
            vol.All(vol.Coerce(int), vol.Range(min=1, max=120)),
    })


class MeshChileConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Choose a single transport and update it without changing the firmware."""
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return self.async_show_menu(step_id="user", menu_options=["usb", "mqtt"])

    async def async_step_reconfigure(self, user_input=None):
        return self.async_show_menu(step_id="reconfigure", menu_options=["usb", "mqtt"])

    async def async_step_usb(self, user_input=None):
        return await self._process("usb", user_input)

    async def async_step_mqtt(self, user_input=None):
        return await self._process("mqtt", user_input)

    async def _process(self, mode, user_input):
        editing = self.source == config_entries.SOURCE_RECONFIGURE
        entry = self._get_reconfigure_entry() if editing else None
        previous = dict(entry.data) if entry else {}
        values = previous if previous.get("transport", "mqtt") == mode else {}
        errors = {}
        if user_input is not None:
            values = user_input
            try:
                if mode == "usb":
                    data = validate_usb_config(user_input)
                    if previous.get("origin_bridge"):
                        data["origin_bridge"] = previous["origin_bridge"]
                    active = getattr(entry, "runtime_data", None) if entry else None
                    if active is not None:
                        await active.async_check_usb(data)
                    else:
                        await self.hass.async_add_executor_job(check_usb, data)
                else:
                    data = validate_config(user_input)
                    data["transport"] = "mqtt"
                    data["origin_bridge"] = previous.get("origin_bridge") or secrets.token_hex(32)
                    await self.hass.async_add_executor_job(check_connection, data)
            except ProtocolError:
                errors["base"] = "invalid_config"
            except AuthError:
                errors["base"] = "invalid_auth"
            except TransportError as err:
                if mode == "usb":
                    _LOGGER.warning("MeshChile USB: %s", err)
                errors["base"] = "usb_failed" if mode == "usb" else "cannot_connect"
            else:
                await self.async_set_unique_id(DOMAIN)
                if editing:
                    self._abort_if_unique_id_mismatch()
                    # Replace previous transport fields, keeping the bridge ID if present.
                    return self.async_update_reload_and_abort(entry, data=data)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title="MeshChile Notify", data=data)
        schema = _usb_schema(values) if mode == "usb" else _mqtt_schema(values)
        return self.async_show_form(step_id=mode, data_schema=schema, errors=errors)
