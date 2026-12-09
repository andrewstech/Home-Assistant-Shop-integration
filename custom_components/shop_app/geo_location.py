"""Map pins for Shop parcels that report a position."""

from __future__ import annotations

from typing import Any

from homeassistant.components.geo_location import GeolocationEvent
from homeassistant.const import UnitOfLength
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.location import distance

from .api import Parcel
from .const import DOMAIN
from .coordinator import ShopConfigEntry, ShopCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ShopConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add/remove one pin per active parcel that has coordinates."""
    coordinator = entry.runtime_data
    pins: dict[str, ShopParcelPin] = {}

    @callback
    def _sync() -> None:
        parcels = {
            p.id: p
            for p in (coordinator.data.active if coordinator.data else [])
            if p.latitude is not None and p.longitude is not None
        }
        new = []
        for pid, parcel in parcels.items():
            if pid in pins:
                pins[pid].update_parcel(parcel)
            else:
                pins[pid] = ShopParcelPin(coordinator, parcel)
                new.append(pins[pid])
        for pid in [pid for pid in pins if pid not in parcels]:
            hass.async_create_task(pins.pop(pid).async_remove(force_remove=True))
        if new:
            async_add_entities(new)

    entry.async_on_unload(coordinator.async_add_listener(_sync))
    _sync()


class ShopParcelPin(GeolocationEvent):
    """A parcel on the map."""

    _attr_should_poll = False
    _attr_source = DOMAIN
    _attr_icon = "mdi:package-variant-closed"
    _attr_unit_of_measurement = UnitOfLength.KILOMETERS

    def __init__(self, coordinator: ShopCoordinator, parcel: Parcel) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{coordinator.config_entry.unique_id}_pin_{parcel.id}"
        self._parcel = parcel
        self._apply(parcel)

    def _apply(self, parcel: Parcel) -> None:
        self._parcel = parcel
        self._attr_name = parcel.name
        self._attr_latitude = parcel.latitude
        self._attr_longitude = parcel.longitude
        home = (self.hass or self._coordinator.hass).config
        if parcel.latitude is not None and home.latitude is not None:
            meters = distance(
                home.latitude, home.longitude, parcel.latitude, parcel.longitude
            )
            self._attr_distance = round(meters / 1000, 1) if meters is not None else None

    @callback
    def update_parcel(self, parcel: Parcel) -> None:
        self._apply(parcel)
        if self.hass:
            self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        p = self._parcel
        return {
            "parcel_id": p.id,
            "carrier": p.carrier,
            "seller": p.seller,
            "status": p.status,
            "step_name": p.step_name,
            "eta": p.eta,
            "tracking_code": p.tracking_code,
            "location_name": p.location_name,
            "url": p.url,
        }
