"""Setup and Configure screens.

Add integration -> name, arrive-by time, buffer (own helpers optional)
                -> steps menu: add walk / ride / fixed time, type it out, remove last, finish
Configure       -> steps menu: edit/move/delete/insert any step, add steps,
                   type it out, settings (buffer, helpers), save
"""
from __future__ import annotations

from typing import Any, Optional

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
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
    TextSelectorConfig,
    TimeSelector,
)
from homeassistant.util import slugify

from . import routes as rc
from . import stations as st
from . import transit_chain as tc
from .const import (
    CONF_ACTIVE_ENTITY,
    CONF_ARRIVE_BY_ENTITY,
    CONF_ARRIVE_BY_TIME,
    CONF_BUFFER,
    CONF_LEGS,
    CONF_NAME,
    DOMAIN,
    effective_config,
)

MAX_LEGS = 12
SECTION_HELPERS = "own_helpers"
DEFAULT_ARRIVE_BY = "09:00:00"


def _minutes_selector(max_min: int = 240) -> NumberSelector:
    return NumberSelector(NumberSelectorConfig(
        min=0, max=max_min, step=0.5, mode=NumberSelectorMode.BOX,
        unit_of_measurement="min"))


def _suggested(value: Any) -> dict:
    return {"suggested_value": value} if value not in (None, "", []) else {}


def _helper_fields(defaults: dict[str, Any]) -> dict:
    return {
        vol.Optional(CONF_ARRIVE_BY_ENTITY, description=_suggested(defaults.get(CONF_ARRIVE_BY_ENTITY))):
            EntitySelector(EntitySelectorConfig(domain="input_datetime")),
        vol.Optional(CONF_ACTIVE_ENTITY, description=_suggested(defaults.get(CONF_ACTIVE_ENTITY))):
            EntitySelector(EntitySelectorConfig(domain="input_boolean")),
    }


def _check_entities(hass, values: dict[str, Any]) -> dict[str, str]:
    errors = {}
    for key in (CONF_ARRIVE_BY_ENTITY, CONF_ACTIVE_ENTITY):
        ent = values.get(key)
        if ent and hass.states.get(ent) is None:
            errors[key] = "entity_not_found"
    return errors


def _summary(legs: list[dict[str, Any]]) -> str:
    if not legs:
        return "(no steps yet)"
    return "\n".join(f"{i + 1}. {rc.describe_leg(l)}" for i, l in enumerate(legs))


def _has_ride(legs: list[dict[str, Any]]) -> bool:
    return any("ride" in l for l in legs)


_STATION_OPTIONS: list[SelectOptionDict] = []


def _station_options() -> list[SelectOptionDict]:
    if not _STATION_OPTIONS:
        for s in sorted(st.all_stations(), key=lambda s: (s.name, s.stop_id)):
            _STATION_OPTIONS.append(SelectOptionDict(value=s.stop_id, label=s.label))
    return _STATION_OPTIONS


class _StepEditor:
    """Add / edit steps. Shared by the setup flow and the Configure flow.

    The class using it sets self._legs and implements _back() (its steps menu).
    """

    _legs: list[dict[str, Any]]
    _edit_index: Optional[int] = None   # replacing this step
    _insert_at: Optional[int] = None    # inserting before this position

    async def _back(self) -> ConfigFlowResult:
        raise NotImplementedError

    def _editing(self, kind: str) -> dict[str, Any]:
        if self._edit_index is not None and kind in self._legs[self._edit_index]:
            return self._legs[self._edit_index]
        return {}

    async def _put(self, leg: dict[str, Any]) -> ConfigFlowResult:
        if self._edit_index is not None:
            self._legs[self._edit_index] = leg
        elif self._insert_at is not None:
            self._legs.insert(self._insert_at, leg)
        else:
            self._legs.append(leg)
        self._edit_index = self._insert_at = None
        return await self._back()

    async def async_step_add_walk(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            leg: dict[str, Any] = {"walk": user_input["minutes"]}
            label = (user_input.get("label") or "").strip()
            if label and label != "walk":
                leg["label"] = label
            return await self._put(leg)
        cur = self._editing("walk")
        return self.async_show_form(step_id="add_walk", data_schema=vol.Schema({
            vol.Required("minutes", default=cur.get("walk", 5)): _minutes_selector(),
            vol.Optional("label", default=cur.get("label", "walk")): TextSelector(),
        }))

    async def async_step_add_fixed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return await self._put({"fixed": user_input["minutes"],
                                    "label": (user_input.get("label") or "wait").strip()})
        cur = self._editing("fixed")
        return self.async_show_form(step_id="add_fixed", data_schema=vol.Schema({
            vol.Required("label", default=cur.get("label", "AirTrain")): TextSelector(),
            vol.Required("minutes", default=cur.get("fixed", 20)): _minutes_selector(),
        }))

    async def async_step_add_ride(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.hass.async_add_executor_job(st.all_stations)
        problem = ""
        if user_input is not None:
            try:
                leg = rc.resolve_ride(user_input["from"], user_input["to"],
                                      user_input.get("lines") or None)
            except rc.RouteConfigError as err:
                problem = f"**Problem:** {err}"
            else:
                return await self._put(leg)
        cur = user_input or self._editing("ride")
        if not cur:
            # Handy default: get on where the previous train let you off.
            upto = self._insert_at if self._insert_at is not None else len(self._legs)
            prev = next((l["to"] for l in reversed(self._legs[:upto]) if "ride" in l), None)
            cur = {"from": prev} if prev else {}
        station = SelectSelector(SelectSelectorConfig(
            options=_station_options(), mode=SelectSelectorMode.DROPDOWN, custom_value=True))
        lines = SelectSelector(SelectSelectorConfig(
            options=list(tc.LINES), multiple=True, mode=SelectSelectorMode.DROPDOWN))
        return self.async_show_form(
            step_id="add_ride",
            description_placeholders={"problem": problem},
            data_schema=vol.Schema({
                vol.Required("from", description=_suggested(cur.get("from"))): station,
                vol.Required("to", description=_suggested(cur.get("to"))): station,
                vol.Optional("lines", description=_suggested(
                    list(cur.get("lines") or cur.get("ride") or []))): lines,
            }))

    async def async_step_type_route(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.hass.async_add_executor_job(st.all_stations)
        problem = ""
        text = rc.route_to_text(self._legs)
        if user_input is not None:
            text = user_input.get("route", "")
            try:
                legs = rc.parse_route_text(text)
                if len(legs) > MAX_LEGS:
                    raise rc.RouteConfigError(f"at most {MAX_LEGS} steps")
            except rc.RouteConfigError as err:
                problem = f"**Problem:** {err}"
            else:
                self._legs[:] = legs
                self._edit_index = self._insert_at = None
                return await self._back()
        return self.async_show_form(
            step_id="type_route",
            description_placeholders={"problem": problem},
            data_schema=vol.Schema({
                vol.Required("route", description=_suggested(text)):
                    TextSelector(TextSelectorConfig(multiline=True)),
            }))


class LeaveForTrainConfigFlow(_StepEditor, ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._legs = []

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        return LeaveForTrainOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.hass.async_add_executor_job(st.all_stations)
        errors: dict[str, str] = {}
        if user_input is not None:
            helpers = user_input.get(SECTION_HELPERS) or {}
            errors = _check_entities(self.hass, helpers)
            if not errors:
                await self.async_set_unique_id(slugify(user_input[CONF_NAME]))
                self._abort_if_unique_id_configured()
                self._data = {
                    CONF_NAME: user_input[CONF_NAME].strip(),
                    CONF_ARRIVE_BY_TIME: user_input.get(CONF_ARRIVE_BY_TIME) or DEFAULT_ARRIVE_BY,
                    CONF_BUFFER: user_input.get(CONF_BUFFER, 0),
                    CONF_ARRIVE_BY_ENTITY: helpers.get(CONF_ARRIVE_BY_ENTITY) or None,
                    CONF_ACTIVE_ENTITY: helpers.get(CONF_ACTIVE_ENTITY) or None,
                }
                return await self._back()
        d = user_input or {}
        schema = vol.Schema({
            vol.Required(CONF_NAME, default=d.get(CONF_NAME, vol.UNDEFINED)): TextSelector(),
            vol.Required(CONF_ARRIVE_BY_TIME, default=d.get(CONF_ARRIVE_BY_TIME, DEFAULT_ARRIVE_BY)):
                TimeSelector(),
            vol.Required(CONF_BUFFER, default=d.get(CONF_BUFFER, 15)): _minutes_selector(120),
            vol.Optional(SECTION_HELPERS): section(
                vol.Schema(_helper_fields(d.get(SECTION_HELPERS) or {})), {"collapsed": True}),
        })
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def _back(self) -> ConfigFlowResult:
        return await self.async_step_legs()

    async def async_step_legs(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = []
        if len(self._legs) < MAX_LEGS:
            options += ["add_walk", "add_ride", "add_fixed"]
        options.append("type_route")
        if self._legs:
            options.append("remove_last")
        if _has_ride(self._legs):
            options.append("finish")
        return self.async_show_menu(
            step_id="legs", menu_options=options,
            description_placeholders={"legs": _summary(self._legs)})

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
        return self.async_create_entry(title=data[CONF_NAME], data=data)


STEP_ACTIONS = ["edit", "move_up", "move_down", "insert_before", "insert_after", "delete"]


class LeaveForTrainOptionsFlow(_StepEditor, OptionsFlow):
    """Configure: edit the steps in place, and the buffer / helpers."""

    def __init__(self) -> None:
        self._cfg: dict[str, Any] = {}
        self._legs = []

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.hass.async_add_executor_job(st.all_stations)
        if not self._cfg:
            self._cfg = effective_config(self.config_entry.data, self.config_entry.options)
            self._legs = [dict(l) for l in self._cfg.get(CONF_LEGS, [])]
        return await self._back()

    async def _back(self) -> ConfigFlowResult:
        return await self.async_step_steps()

    async def async_step_steps(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = []
        if self._legs:
            options.append("edit_step")
        if len(self._legs) < MAX_LEGS:
            options += ["add_walk", "add_ride", "add_fixed"]
        options += ["type_route", "settings"]
        if _has_ride(self._legs):
            options.append("save")
        return self.async_show_menu(
            step_id="steps", menu_options=options,
            description_placeholders={"legs": _summary(self._legs)})

    async def async_step_edit_step(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            i = int(user_input["step"])
            action = user_input["action"]
            if action == "edit":
                self._edit_index = i
                leg = self._legs[i]
                kind = "add_ride" if "ride" in leg else "add_fixed" if "fixed" in leg else "add_walk"
                return await getattr(self, f"async_step_{kind}")()
            if action in ("insert_before", "insert_after"):
                self._insert_at = i if action == "insert_before" else i + 1
                return await self.async_step_insert()
            if action == "delete":
                self._legs.pop(i)
            elif action == "move_up" and i > 0:
                self._legs[i - 1], self._legs[i] = self._legs[i], self._legs[i - 1]
            elif action == "move_down" and i < len(self._legs) - 1:
                self._legs[i + 1], self._legs[i] = self._legs[i], self._legs[i + 1]
            return await self._back()
        steps = [SelectOptionDict(value=str(i), label=f"{i + 1}. {rc.describe_leg(l)}")
                 for i, l in enumerate(self._legs)]
        return self.async_show_form(step_id="edit_step", data_schema=vol.Schema({
            vol.Required("step", default="0"): SelectSelector(SelectSelectorConfig(
                options=steps, mode=SelectSelectorMode.LIST)),
            vol.Required("action", default="edit"): SelectSelector(SelectSelectorConfig(
                options=STEP_ACTIONS, mode=SelectSelectorMode.DROPDOWN,
                translation_key="step_action")),
        }))

    async def async_step_insert(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="insert",
                                    menu_options=["add_walk", "add_ride", "add_fixed"])

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _check_entities(self.hass, user_input)
            if not errors:
                self._cfg[CONF_BUFFER] = user_input.get(CONF_BUFFER, 0)
                old = self._cfg.get(CONF_ARRIVE_BY_ENTITY)
                if old and not user_input.get(CONF_ARRIVE_BY_ENTITY):
                    # Moving to the built-in time box: start it at the helper's time.
                    attrs = getattr(self.hass.states.get(old), "attributes", {})
                    if "hour" in attrs and "minute" in attrs:
                        self._cfg[CONF_ARRIVE_BY_TIME] = f"{attrs['hour']:02d}:{attrs['minute']:02d}:00"
                # A cleared field means: use the route's built-in time box / switch.
                self._cfg[CONF_ARRIVE_BY_ENTITY] = user_input.get(CONF_ARRIVE_BY_ENTITY) or None
                self._cfg[CONF_ACTIVE_ENTITY] = user_input.get(CONF_ACTIVE_ENTITY) or None
                return await self._back()
        d = user_input or self._cfg
        return self.async_show_form(step_id="settings", errors=errors, data_schema=vol.Schema({
            vol.Required(CONF_BUFFER, default=d.get(CONF_BUFFER, 0)): _minutes_selector(120),
            **_helper_fields(d),
        }))

    async def async_step_save(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        out = {
            CONF_BUFFER: self._cfg.get(CONF_BUFFER, 0),
            CONF_ARRIVE_BY_ENTITY: self._cfg.get(CONF_ARRIVE_BY_ENTITY) or None,
            CONF_ACTIVE_ENTITY: self._cfg.get(CONF_ACTIVE_ENTITY) or None,
            CONF_LEGS: self._legs,
        }
        if self._cfg.get(CONF_ARRIVE_BY_TIME):
            out[CONF_ARRIVE_BY_TIME] = self._cfg[CONF_ARRIVE_BY_TIME]
        try:
            rc.route_from_dict({**self._cfg, **out})
        except rc.RouteConfigError:
            return self.async_abort(reason="invalid_route")
        return self.async_create_entry(data=out)
