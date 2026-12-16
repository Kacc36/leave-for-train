"""Setup screens: build a route step by step, then tweak it later.

Add integration  -> name, arrive-by helper, buffer, optional on/off switch
                 -> menu: add walk / add train / add fixed time / remove last / finish
Configure        -> helpers, buffer and every walk/fixed time (minutes)
Reconfigure      -> rebuild the steps (e.g. different stations)
"""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)
from homeassistant.util import slugify

from . import routes as rc
from . import stations as st
from . import transit_chain as tc
from .const import (
    CONF_ACTIVE_ENTITY,
    CONF_ARRIVE_BY_ENTITY,
    CONF_BUFFER,
    CONF_LEGS,
    CONF_NAME,
    DOMAIN,
    effective_config,
    minutes_key,
)

MAX_LEGS = 12


def _minutes_selector(max_min: int = 240) -> NumberSelector:
    return NumberSelector(NumberSelectorConfig(
        min=0, max=max_min, step=0.5, mode=NumberSelectorMode.BOX,
        unit_of_measurement="min"))


def _entity_fields(defaults: dict[str, Any]) -> dict:
    return {
        vol.Required(CONF_ARRIVE_BY_ENTITY, default=defaults.get(CONF_ARRIVE_BY_ENTITY, vol.UNDEFINED)):
            EntitySelector(EntitySelectorConfig(domain="input_datetime")),
        vol.Optional(CONF_ACTIVE_ENTITY,
                     description={"suggested_value": defaults.get(CONF_ACTIVE_ENTITY)}):
            EntitySelector(EntitySelectorConfig(domain="input_boolean")),
        vol.Required(CONF_BUFFER, default=defaults.get(CONF_BUFFER, 0)): _minutes_selector(120),
    }


def _check_entities(hass, user_input: dict[str, Any]) -> dict[str, str]:
    errors = {}
    for key in (CONF_ARRIVE_BY_ENTITY, CONF_ACTIVE_ENTITY):
        ent = user_input.get(key)
        if ent and hass.states.get(ent) is None:
            errors[key] = "entity_not_found"
    return errors


def _summary(legs: list[dict[str, Any]]) -> str:
    if not legs:
        return "(no steps yet)"
    return "\n".join(f"{i + 1}. {rc.describe_leg(l)}" for i, l in enumerate(legs))


class LeaveForTrainConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._legs: list[dict[str, Any]] = []
        self._ride_lines: list[str] = []

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        return LeaveForTrainOptionsFlow()

    # --- basics ---------------------------------------------------------
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.hass.async_add_executor_job(st.all_stations)
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _check_entities(self.hass, user_input)
            if not errors:
                await self.async_set_unique_id(slugify(user_input[CONF_NAME]))
                self._abort_if_unique_id_configured()
                self._data = dict(user_input)
                return await self.async_step_legs()
        defaults = user_input or {}
        schema = vol.Schema({
            vol.Required(CONF_NAME, default=defaults.get(CONF_NAME, vol.UNDEFINED)): TextSelector(),
            **_entity_fields(defaults),
        })
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.hass.async_add_executor_job(st.all_stations)
        entry = self._get_reconfigure_entry()
        current = effective_config(entry.data, entry.options)
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _check_entities(self.hass, user_input)
            if not errors:
                self._data = dict(user_input)
                self._legs = [dict(l) for l in current[CONF_LEGS]]
                return await self.async_step_legs()
        defaults = user_input or current
        schema = vol.Schema({
            vol.Required(CONF_NAME, default=defaults.get(CONF_NAME, entry.title)): TextSelector(),
            **_entity_fields(defaults),
        })
        return self.async_show_form(step_id="reconfigure", data_schema=schema, errors=errors)

    # --- the route ------------------------------------------------------
    async def async_step_legs(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = []
        if len(self._legs) < MAX_LEGS:
            options += ["add_walk", "add_ride", "add_fixed"]
        if self._legs:
            options.append("remove_last")
        if any("ride" in l for l in self._legs):
            options.append("finish")
        return self.async_show_menu(
            step_id="legs", menu_options=options,
            description_placeholders={"name": self._data[CONF_NAME],
                                      "legs": _summary(self._legs)})

    async def async_step_add_walk(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            leg: dict[str, Any] = {"walk": user_input["minutes"]}
            label = (user_input.get("label") or "").strip()
            if label and label != "walk":
                leg["label"] = label
            self._legs.append(leg)
            return await self.async_step_legs()
        return self.async_show_form(step_id="add_walk", data_schema=vol.Schema({
            vol.Required("minutes", default=5): _minutes_selector(),
            vol.Optional("label", default="walk"): TextSelector(),
        }))

    async def async_step_add_fixed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._legs.append({"fixed": user_input["minutes"],
                               "label": (user_input.get("label") or "wait").strip()})
            return await self.async_step_legs()
        return self.async_show_form(step_id="add_fixed", data_schema=vol.Schema({
            vol.Required("label", default="AirTrain"): TextSelector(),
            vol.Required("minutes", default=20): _minutes_selector(),
        }))

    async def async_step_add_ride(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            lines = [l for l in user_input.get("lines", []) if l in tc.LINES]
            if lines:
                self._ride_lines = lines
                return await self.async_step_ride_stations()
            errors["lines"] = "pick_a_line"
        return self.async_show_form(step_id="add_ride", errors=errors, data_schema=vol.Schema({
            vol.Required("lines"): SelectSelector(SelectSelectorConfig(
                options=list(tc.LINES), multiple=True, mode=SelectSelectorMode.LIST)),
        }))

    async def async_step_ride_stations(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input["from"] == user_input["to"]:
                errors["to"] = "same_station"
            else:
                self._legs.append({"ride": list(self._ride_lines),
                                   "from": user_input["from"], "to": user_input["to"]})
                return await self.async_step_legs()
        stations = sorted(st.for_lines(self._ride_lines), key=lambda s: (s.name, s.stop_id))
        options = [SelectOptionDict(value=s.stop_id, label=s.label) for s in stations]
        select = SelectSelector(SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN))
        # Handy default: start where the previous train got off.
        prev = next((l["to"] for l in reversed(self._legs) if "ride" in l), None)
        from_default = prev if prev in {s.stop_id for s in stations} else vol.UNDEFINED
        return self.async_show_form(
            step_id="ride_stations", errors=errors,
            description_placeholders={"lines": "/".join(self._ride_lines)},
            data_schema=vol.Schema({
                vol.Required("from", default=from_default): select,
                vol.Required("to"): select,
            }))

    async def async_step_remove_last(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._legs:
            self._legs.pop()
        return await self.async_step_legs()

    async def async_step_finish(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        data = {**self._data, CONF_LEGS: self._legs}
        try:
            rc.route_from_dict(data)
        except rc.RouteConfigError:
            return self.async_abort(reason="invalid_route")
        if self.source == "reconfigure":
            entry = self._get_reconfigure_entry()
            # Step numbers may have changed: drop per-step minute tweaks.
            options = {k: v for k, v in entry.options.items() if not k.startswith("minutes_")}
            options.pop(CONF_ARRIVE_BY_ENTITY, None)
            options.pop(CONF_ACTIVE_ENTITY, None)
            options.pop(CONF_BUFFER, None)
            return self.async_update_reload_and_abort(
                entry, title=data[CONF_NAME], data=data, options=options)
        return self.async_create_entry(title=data[CONF_NAME], data=data)


class LeaveForTrainOptionsFlow(OptionsFlow):
    """Configure: helpers, buffer, and the minutes of each walk/fixed step."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.hass.async_add_executor_job(st.all_stations)
        cfg = effective_config(self.config_entry.data, self.config_entry.options)
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _check_entities(self.hass, user_input)
            if not errors:
                out = dict(user_input)
                out.setdefault(CONF_ACTIVE_ENTITY, None)   # cleared field = no switch
                return self.async_create_entry(data=out)

        fields = _entity_fields(cfg)
        for i, leg in enumerate(cfg[CONF_LEGS]):
            if "walk" in leg or "fixed" in leg:
                fields[vol.Required(minutes_key(i), default=leg.get("walk", leg.get("fixed")))] = \
                    _minutes_selector()
        return self.async_show_form(
            step_id="init", data_schema=vol.Schema(fields), errors=errors,
            description_placeholders={"legs": _summary(cfg[CONF_LEGS])})
