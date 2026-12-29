"""Native notification entity for each selected channel."""
from __future__ import annotations

from homeassistant.components.notify import NotifyEntity, NotifyEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .protocol import parse_channels


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities(
        MeshChileNotify(entry.runtime_data, entry.entry_id, channel)
        for channel in parse_channels(entry.data["channels"])
    )


class MeshChileNotify(NotifyEntity):
    _attr_should_poll = False
    _attr_supported_features = NotifyEntityFeature.TITLE
    _attr_icon = "mdi:radio-tower"

    def __init__(self, client, entry_id: str, channel: str):
        self._client = client
        self._channel = channel
        self._attr_unique_id = f"{entry_id}_{channel}"
        self._attr_name = f"MeshChile {channel}"

    async def async_send_message(self, message: str, title: str | None = None, **kwargs):
        await self._client.async_send(self._channel, message, title)
