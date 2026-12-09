"""The Shop (shop.com) integration."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import voluptuous as vol
from aiohttp import CookieJar

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import ATTR_CONFIG_ENTRY_ID, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import ShopClient
from .const import (
    CARD_FILENAME,
    CARD_URL_PATH,
    CARD_VERSION,
    CONF_COOKIE,
    CONF_SCAN_INTERVAL,
    CONF_USER_AGENT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    SERVICE_REFRESH,
)
from .coordinator import ShopConfigEntry, ShopCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.GEO_LOCATION, Platform.BUTTON]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the parcels card and load it on every dashboard."""
    card = Path(__file__).parent / "www" / CARD_FILENAME
    try:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(CARD_URL_PATH, str(card), cache_headers=False)]
        )
    except RuntimeError:  # already registered (e.g. integration reloaded)
        pass
    add_extra_js_url(hass, f"{CARD_URL_PATH}?v={CARD_VERSION}")

    async def _refresh(call: ServiceCall) -> None:
        wanted = call.data.get(ATTR_CONFIG_ENTRY_ID)
        entries = [
            e
            for e in hass.config_entries.async_loaded_entries(DOMAIN)
            if not wanted or e.entry_id == wanted
        ]
        if not entries:
            raise ServiceValidationError("No loaded Shop account matches")
        await asyncio.gather(
            *(e.runtime_data.async_request_refresh() for e in entries)
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_REFRESH,
        _refresh,
        schema=vol.Schema(
            {vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string}
        ),
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ShopConfigEntry) -> bool:
    """Set up Shop from a config entry."""
    # A dedicated session with its own cookie jar, so Shop's cookies never mix
    # with Home Assistant's shared session. Closed again on unload.
    session = async_create_clientsession(
        hass, cookie_jar=CookieJar(), auto_cleanup=False
    )
    entry.async_on_unload(session.close)
    client = ShopClient(
        session, entry.data[CONF_COOKIE], entry.data.get(CONF_USER_AGENT)
    )
    coordinator = ShopCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ShopConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_options_updated(hass: HomeAssistant, entry: ShopConfigEntry) -> None:
    """Reload when the scan interval changes (not on our own cookie updates)."""
    coordinator = entry.runtime_data
    minutes = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    if coordinator.update_interval and (
        coordinator.update_interval.total_seconds() != minutes * 60
    ):
        await hass.config_entries.async_reload(entry.entry_id)
