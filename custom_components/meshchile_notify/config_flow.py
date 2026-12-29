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
from .usb_protocol import validate_usb_selection
from .usb_transport import configure_usb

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


def _usb_schema(values: dict, kind: str) -> vol.Schema:
    fields = {
        vol.Required("serial_port", default=values.get("serial_port", DEFAULT_SERIAL_PORT)): str,
        vol.Required("usb_channel", default=values.get("usb_channel", DEFAULT_USB_CHANNEL)): str,
        vol.Required("apply_channel", default=values.get("apply_channel", False)): bool,
        vol.Required("max_bytes", default=values.get("max_bytes", DEFAULT_USB_MAX_BYTES)):
            vol.All(vol.Coerce(int), vol.Range(min=1, max=120)),
    }
    if kind == "private":
        # Deliberately never prefill or retain the PSK in config entries.
        fields[vol.Required("psk")] = selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        )
    return vol.Schema(fields)


class MeshChileConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure one transport and one USB alert channel."""
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return self.async_show_menu(step_id="user", menu_options=["usb", "mqtt"])

    async def async_step_reconfigure(self, user_input=None):
        return self.async_show_menu(step_id="reconfigure", menu_options=["usb", "mqtt"])

    async def async_step_usb(self, user_input=None):
        return self.async_show_menu(step_id="usb", menu_options=["usb_hashtag", "usb_private"])

    async def async_step_usb_hashtag(self, user_input=None):
        return await self._process("usb", user_input, "hashtag")

    async def async_step_usb_private(self, user_input=None):
        return await self._process("usb", user_input, "private")

    async def async_step_mqtt(self, user_input=None):
        return await self._process("mqtt", user_input)

    async def _process(self, mode, user_input, kind=None):
        editing = self.source == config_entries.SOURCE_RECONFIGURE
        entry = self._get_reconfigure_entry() if editing else None
        previous = dict(entry.data) if entry else {}
        values = previous if previous.get("transport", "mqtt") == mode else {}
        errors = {}
        if user_input is not None:
            # Never put a PSK or password into form defaults, even on error.
            values = {k: v for k, v in user_input.items() if k not in ("psk", "password")}
            try:
                # Check entry identity before any user-approved persistent radio change.
                await self.async_set_unique_id(DOMAIN)
                if editing:
                    self._abort_if_unique_id_mismatch()
                else:
                    self._abort_if_unique_id_configured()
                if mode == "usb":
                    data, secret, apply = validate_usb_selection(user_input, kind)
                    if previous.get("origin_bridge"):
                        data["origin_bridge"] = previous["origin_bridge"]
                    active = getattr(entry, "runtime_data", None) if entry else None
                    if active is not None:
                        await active.async_configure_usb(data, secret, apply)
                    else:
                        await self.hass.async_add_executor_job(configure_usb, data, secret, apply)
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
                if editing:
                    return self.async_update_reload_and_abort(entry, data=data)
                return self.async_create_entry(title="MeshChile Notify", data=data)
        schema = _usb_schema(values, kind) if mode == "usb" else _mqtt_schema(values)
        step_id = f"usb_{kind}" if mode == "usb" else "mqtt"
        return self.async_show_form(step_id=step_id, data_schema=schema, errors=errors)
