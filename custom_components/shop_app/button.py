"""Refresh button for Shop."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import ShopConfigEntry, ShopCoordinator
from .sensor import shop_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ShopConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the refresh button."""
    async_add_entities([ShopRefreshButton(entry.runtime_data)])


class ShopRefreshButton(CoordinatorEntity[ShopCoordinator], ButtonEntity):
    """Fetch parcels from Shop now."""

    _attr_has_entity_name = True
    _attr_translation_key = "refresh"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: ShopCoordinator) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.unique_id}_refresh"
        self._attr_device_info = shop_device_info(entry)

    @property
    def available(self) -> bool:
        # Stay pressable even after a failed update, so you can retry.
        return True

    async def async_press(self) -> None:
        await self.coordinator.async_request_refresh()
