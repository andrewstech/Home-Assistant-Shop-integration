"""Data update coordinator for Shop."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import ShopAuthError, ShopClient, ShopData, ShopError
from .const import (
    CONF_COOKIE,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MANUAL_REFRESH_COOLDOWN,
)

_LOGGER = logging.getLogger(__name__)

type ShopConfigEntry = ConfigEntry[ShopCoordinator]


class ShopCoordinator(DataUpdateCoordinator[ShopData]):
    """Polls shop.com and keeps the stored cookie in step with Shop's rotations."""

    config_entry: ShopConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: ShopConfigEntry, client: ShopClient
    ) -> None:
        minutes = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=minutes),
            # Manual refreshes (button, action, card) run at once, but repeated
            # presses within 30 s are merged into one request to Shop.
            request_refresh_debouncer=Debouncer(
                hass, _LOGGER, cooldown=MANUAL_REFRESH_COOLDOWN, immediate=True
            ),
        )
        self.client = client
        self.last_success: datetime | None = None

    async def _async_update_data(self) -> ShopData:
        try:
            data = await self.client.async_fetch()
        except ShopAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ShopError as err:
            raise UpdateFailed(str(err)) from err
        finally:
            self._persist_cookies()
        self.last_success = dt_util.utcnow()
        return data

    def _persist_cookies(self) -> None:
        cookie = self.client.export_cookies()
        if cookie and cookie != self.config_entry.data.get(CONF_COOKIE):
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data={**self.config_entry.data, CONF_COOKIE: cookie},
            )
