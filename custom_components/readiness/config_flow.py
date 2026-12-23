"""Config flow for Readiness.

Single instance with no setup questions - the household, stock and kits are
all managed in the sidebar panel. The options flow covers the region and
notifications.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_ALERT_TIME,
    CONF_DIGEST_WEEKDAY,
    CONF_MOBILE_SERVICES,
    CONF_NOTIFY_ENABLED,
    CONF_NOTIFY_ENTITIES,
    CONF_REGION,
    CONF_WARN_DAYS,
    DEFAULT_ALERT_TIME,
    DEFAULT_DIGEST_WEEKDAY,
    DEFAULT_REGION,
    DEFAULT_WARN_DAYS,
    DOMAIN,
    NAME,
    REGIONS_DIR,
)
from .regions import load_packs

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


class ReadinessConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is not None:
            return self.async_create_entry(
                title=NAME,
                data={},
                options={
                    CONF_NOTIFY_ENABLED: True,
                    CONF_NOTIFY_ENTITIES: [],  # chosen under Configure
                    CONF_MOBILE_SERVICES: [],
                    CONF_ALERT_TIME: DEFAULT_ALERT_TIME,
                    CONF_DIGEST_WEEKDAY: DEFAULT_DIGEST_WEEKDAY,
                    CONF_WARN_DAYS: DEFAULT_WARN_DAYS,
                    CONF_REGION: DEFAULT_REGION,
                },
            )
        return self.async_show_form(step_id="user", data_schema=vol.Schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> ReadinessOptionsFlow:
        return ReadinessOptionsFlow()


class ReadinessOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        opts = self.config_entry.options
        packs = await self.hass.async_add_executor_job(load_packs, REGIONS_DIR)
        coordinator = self.hass.data.get(DOMAIN, {}).get(self.config_entry.entry_id)
        current = getattr(coordinator, "region", {}).get("name") or "Home Assistant's country"
        regions = [selector.SelectOptionDict(value="auto", label=f"Keep the current region ({current})")] + [
            selector.SelectOptionDict(value=code, label=pack.get("name", code)) for code, pack in sorted(packs.items())
        ]
        region = opts.get(CONF_REGION, DEFAULT_REGION)
        mobile = sorted(s for s in self.hass.services.async_services_for_domain("notify") if s.startswith("mobile_app_"))
        schema = vol.Schema(
            {
                vol.Required(CONF_REGION, default=region if region in packs or region == "auto" else DEFAULT_REGION): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=regions, mode=selector.SelectSelectorMode.DROPDOWN)
                ),
                vol.Required(CONF_NOTIFY_ENABLED, default=opts.get(CONF_NOTIFY_ENABLED, True)): bool,
                vol.Optional(CONF_NOTIFY_ENTITIES, default=opts.get(CONF_NOTIFY_ENTITIES, [])): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="notify", multiple=True)
                ),
                vol.Optional(CONF_MOBILE_SERVICES, default=[s for s in opts.get(CONF_MOBILE_SERVICES, []) if s in mobile]): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=mobile, multiple=True, mode=selector.SelectSelectorMode.LIST)
                ),
                vol.Required(CONF_ALERT_TIME, default=opts.get(CONF_ALERT_TIME, DEFAULT_ALERT_TIME)): selector.TimeSelector(),
                vol.Required(CONF_DIGEST_WEEKDAY, default=str(opts.get(CONF_DIGEST_WEEKDAY, DEFAULT_DIGEST_WEEKDAY))): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[selector.SelectOptionDict(value=str(i), label=d) for i, d in enumerate(WEEKDAYS)],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(CONF_WARN_DAYS, default=opts.get(CONF_WARN_DAYS, DEFAULT_WARN_DAYS)): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=7, max=120, step=1, unit_of_measurement="days", mode=selector.NumberSelectorMode.BOX)
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
