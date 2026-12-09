"""Config flow for Shop."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from aiohttp import CookieJar

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from .api import ShopApiError, ShopAuthError, ShopClient
from .const import (
    BASE_URL,
    CONF_COOKIE,
    CONF_SCAN_INTERVAL,
    CONF_USER_AGENT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

_COOKIE_SELECTOR = TextSelector(TextSelectorConfig(multiline=True))
# Hassfest forbids URLs inside strings.json; they're filled in here instead.
_PLACEHOLDERS = {"orders_url": f"{BASE_URL}/orders"}


async def _validate(
    hass: HomeAssistant, cookie: str, user_agent: str | None
) -> tuple[dict[str, Any], str]:
    """Check the cookie works. Returns (user, possibly-rotated cookie)."""
    session = async_create_clientsession(
        hass, cookie_jar=CookieJar(), auto_cleanup=False
    )
    try:
        client = ShopClient(session, cookie, user_agent)
        user = await client.async_get_user()
        await client.async_list("active", 1)
        return user, client.export_cookies() or cookie
    finally:
        await session.close()


class ShopConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Shop."""

    VERSION = 1

    async def _try(
        self, user_input: dict[str, Any]
    ) -> tuple[dict[str, str], dict[str, Any] | None, str | None]:
        errors: dict[str, str] = {}
        try:
            user, cookie = await _validate(
                self.hass,
                user_input[CONF_COOKIE],
                user_input.get(CONF_USER_AGENT) or None,
            )
        except ShopAuthError:
            errors["base"] = "invalid_auth"
        except ShopApiError:
            errors["base"] = "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error validating Shop cookie")
            errors["base"] = "unknown"
        else:
            return errors, user, cookie
        return errors, None, None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors, user, cookie = await self._try(user_input)
            if user is not None:
                await self.async_set_unique_id(str(user.get("id") or user.get("email")))
                self._abort_if_unique_id_configured()
                data = {CONF_COOKIE: cookie}
                if user_input.get(CONF_USER_AGENT):
                    data[CONF_USER_AGENT] = user_input[CONF_USER_AGENT]
                title = user.get("email") or user.get("displayName") or "Shop"
                return self.async_create_entry(title=f"Shop ({title})", data=data)

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_COOKIE): _COOKIE_SELECTOR,
                    vol.Optional(CONF_USER_AGENT): str,
                }
            ),
            errors=errors,
            description_placeholders=_PLACEHOLDERS,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            merged = {CONF_USER_AGENT: entry.data.get(CONF_USER_AGENT), **user_input}
            errors, user, cookie = await self._try(merged)
            if user is not None:
                await self.async_set_unique_id(str(user.get("id") or user.get("email")))
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_COOKIE: cookie}
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_COOKIE): _COOKIE_SELECTOR}),
            errors=errors,
            description_placeholders=_PLACEHOLDERS,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return ShopOptionsFlow()


class ShopOptionsFlow(OptionsFlow):
    """Polling interval."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL])}
            )
        current = self.config_entry.options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL, default=current): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL,
                            max=MAX_SCAN_INTERVAL,
                            step=5,
                            unit_of_measurement="min",
                            mode=NumberSelectorMode.BOX,
                        )
                    )
                }
            ),
        )
