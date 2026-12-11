"""Sensors for Shop."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .api import Parcel, ShopData
from .const import BASE_URL, DOMAIN, STEP_OUT_FOR_DELIVERY
from .contract import contract_buckets
from .coordinator import ShopConfigEntry, ShopCoordinator


def _delivered_today(data: ShopData) -> list[Parcel]:
    today = dt_util.now().date()
    out = []
    for parcel in data.recent:
        when = parcel.delivered_at_dt
        if parcel.status == "DELIVERED" and when and dt_util.as_local(when).date() == today:
            out.append(parcel)
    return out


def _last_delivered(data: ShopData) -> Parcel | None:
    delivered = [p for p in data.recent if p.status == "DELIVERED" and p.delivered_at_dt]
    return max(delivered, key=lambda p: p.delivered_at_dt) if delivered else None


def _out_for_delivery(data: ShopData) -> list[Parcel]:
    return [p for p in data.active if p.step == STEP_OUT_FOR_DELIVERY]


def _with_problems(data: ShopData) -> list[Parcel]:
    return [p for p in data.active if p.exceptions]


def _parcels_attr(parcels: list[Parcel]) -> dict[str, Any]:
    return {"parcels": [p.as_dict() for p in parcels]}


def _contract_parcels(data: ShopData, key: str) -> list[dict[str, Any]]:
    return contract_buckets(data.active, data.recent)[key]


@dataclass(frozen=True, kw_only=True)
class ShopSensorDescription(SensorEntityDescription):
    """Describes a Shop sensor."""

    value_fn: Callable[[ShopData], Any]
    attrs_fn: Callable[[ShopData], dict[str, Any]] | None = None


SENSORS: tuple[ShopSensorDescription, ...] = (
    ShopSensorDescription(
        key="active",
        translation_key="active",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.active),
        attrs_fn=lambda d: _parcels_attr(d.active),
    ),
    ShopSensorDescription(
        key="out_for_delivery",
        translation_key="out_for_delivery",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_out_for_delivery(d)),
        attrs_fn=lambda d: _parcels_attr(_out_for_delivery(d)),
    ),
    ShopSensorDescription(
        key="delivered_today",
        translation_key="delivered_today",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_delivered_today(d)),
        attrs_fn=lambda d: _parcels_attr(_delivered_today(d)),
    ),
    ShopSensorDescription(
        key="problems",
        translation_key="problems",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_with_problems(d)),
        attrs_fn=lambda d: _parcels_attr(_with_problems(d)),
    ),
    ShopSensorDescription(
        key="recent",
        translation_key="recent",
        value_fn=lambda d: len(d.recent),
        attrs_fn=lambda d: _parcels_attr(d.recent),
    ),
    ShopSensorDescription(
        key="last_delivered",
        translation_key="last_delivered",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: (p := _last_delivered(d)) and p.delivered_at_dt,
        attrs_fn=lambda d: (p := _last_delivered(d)) and p.as_dict() or {},
    ),
    # Parcel Aggregator discovers these by unique_id suffix. They sit beside
    # the card sensors above; those keys and their as_dict() payload stay.
    ShopSensorDescription(
        key="incoming_parcels",
        translation_key="incoming_parcels",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_contract_parcels(d, "incoming_parcels")),
        attrs_fn=lambda d: {"parcels": _contract_parcels(d, "incoming_parcels")},
    ),
    ShopSensorDescription(
        key="delivered_parcels",
        translation_key="delivered_parcels",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_contract_parcels(d, "delivered_parcels")),
        attrs_fn=lambda d: {"parcels": _contract_parcels(d, "delivered_parcels")},
    ),
    ShopSensorDescription(
        key="awaiting_pickup",
        translation_key="awaiting_pickup",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_contract_parcels(d, "awaiting_pickup")),
        attrs_fn=lambda d: {"parcels": _contract_parcels(d, "awaiting_pickup")},
    ),
    ShopSensorDescription(
        key="en_route_to_pickup_point",
        translation_key="en_route_to_pickup_point",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_contract_parcels(d, "en_route_to_pickup_point")),
        attrs_fn=lambda d: {"parcels": _contract_parcels(d, "en_route_to_pickup_point")},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ShopConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Shop sensors."""
    coordinator = entry.runtime_data
    async_add_entities(ShopSensor(coordinator, desc) for desc in SENSORS)


class ShopSensor(CoordinatorEntity[ShopCoordinator], SensorEntity):
    """A Shop sensor."""

    _attr_has_entity_name = True
    # Parcel lists can be large and change every poll: keep them out of history.
    _unrecorded_attributes = frozenset(
        {"parcels", "events", "last_update", "update_interval_minutes"}
    )
    entity_description: ShopSensorDescription

    def __init__(
        self, coordinator: ShopCoordinator, description: ShopSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.unique_id}_{description.key}"
        self._attr_device_info = shop_device_info(entry)

    @property
    def native_value(self) -> int | datetime | None:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        attrs: dict[str, Any] = {}
        if self.entity_description.attrs_fn is not None:
            attrs.update(self.entity_description.attrs_fn(self.coordinator.data))
        if self.entity_description.key == "active":
            last = self.coordinator.last_success
            interval = self.coordinator.update_interval
            attrs["last_update"] = last.isoformat() if last else None
            attrs["update_interval_minutes"] = (
                int(interval.total_seconds() // 60) if interval else None
            )
        return attrs or None


def shop_device_info(entry: ShopConfigEntry) -> DeviceInfo:
    """The one Shop device all entities belong to."""
    return DeviceInfo(
        identifiers={(DOMAIN, str(entry.unique_id))},
        name=entry.title,
        manufacturer="Shopify",
        model="Shop",
        entry_type=DeviceEntryType.SERVICE,
        configuration_url=f"{BASE_URL}/orders",
    )
