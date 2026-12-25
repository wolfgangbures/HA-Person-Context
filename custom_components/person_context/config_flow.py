"""Configure one Home containing multiple person profiles."""

from copy import deepcopy
import math

from homeassistant import config_entries
from homeassistant.helpers import selector
from homeassistant.util import slugify
import voluptuous as vol

from .const import (
    CONF_ALARM, CONF_AWAKE_DELAY, CONF_DRIVING, CONF_HOME_SSID, CONF_HOUSEHOLD,
    CONF_INITIAL_STATE, CONF_LEGACY_ID, CONF_NAME, CONF_NAP_LENGTH, CONF_NEARBY,
    CONF_NOT_LEAVING, CONF_PERSON, CONF_PERSONS, CONF_PHASE, CONF_PHONE_CALL,
    CONF_PHONE_PING, CONF_PHONE_TRACKER, CONF_PRESENCE, CONF_PRESENCE_OFF_DELAY,
    CONF_PROFILE, CONF_SLEEP, CONF_SLEEP_LOCATION, CONF_SLEEP_ROOM, CONF_SMART_WAKE,
    CONF_WAKE, CONF_WIFI, DEFAULTS, DOMAIN,
)


def _entity(domain):
    return selector.EntitySelector(selector.EntitySelectorConfig(domain=domain))


class DurationSelector(selector.NumberSelector):
    """Provide a serializable duration field with finite-value validation."""

    def __init__(self):
        super().__init__(selector.NumberSelectorConfig(
            min=0, max=10080, step="any", mode=selector.NumberSelectorMode.BOX,
        ))

    def __call__(self, value):
        value = super().__call__(value)
        if not math.isfinite(value):
            raise vol.Invalid("Duration must be between zero and 10080 minutes")
        return value


def _settings(defaults=False):
    fields = {}
    for key in (CONF_NAP_LENGTH, CONF_SMART_WAKE, CONF_AWAKE_DELAY, CONF_NOT_LEAVING):
        marker = vol.Required(key, default=DEFAULTS[key]) if defaults else vol.Optional(key)
        fields[marker] = DurationSelector()
    marker = vol.Optional(CONF_HOME_SSID, default="") if defaults else vol.Optional(CONF_HOME_SSID)
    fields[marker] = str
    return fields


HOME_SCHEMA = vol.Schema(_settings(defaults=True))
PERSON_SCHEMA = vol.Schema({
    vol.Optional(CONF_PERSON): _entity("person"),
    vol.Optional(CONF_NAME): vol.All(str, vol.Strip, vol.Length(min=1)),
    vol.Optional(CONF_HOUSEHOLD, default=True): bool,
    vol.Optional(CONF_INITIAL_STATE): _entity("input_number"),
    vol.Optional(CONF_LEGACY_ID): vol.All(str, vol.Strip, vol.Match(r"^[a-z0-9_]+$")),
    vol.Optional(CONF_PRESENCE): _entity("binary_sensor"),
    vol.Optional(CONF_PHONE_PING): _entity("binary_sensor"),
    vol.Optional(CONF_PHONE_TRACKER): _entity("device_tracker"),
    vol.Optional(CONF_PHONE_CALL): _entity("sensor"),
    vol.Optional(CONF_WIFI): _entity("sensor"),
    vol.Optional(CONF_PRESENCE_OFF_DELAY, default=10): vol.All(vol.Coerce(int), vol.Range(min=0, max=600)),
    vol.Optional(CONF_DRIVING): _entity("binary_sensor"),
    vol.Optional(CONF_SLEEP): _entity("event"),
    vol.Optional(CONF_WAKE): _entity("event"),
    vol.Optional(CONF_PHASE): _entity("event"),
    vol.Optional(CONF_ALARM): _entity("sensor"),
    vol.Optional(CONF_NEARBY): str,
    vol.Optional(CONF_SLEEP_LOCATION): vol.All(str, vol.Strip, vol.Length(min=1, max=64)),
    vol.Optional(CONF_SLEEP_ROOM): selector.EntitySelector(
        selector.EntitySelectorConfig(domain=["input_text", "input_select", "sensor"])
    ),
    **_settings(),
})


class PersonContextConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Keep the Home and its persons array in a single config entry."""

    VERSION = 1

    def __init__(self):
        self._data = {CONF_PERSONS: []}
        self._reconfiguring = False
        self._editing = None

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        await self.async_set_unique_id("home")
        self._abort_if_unique_id_configured()
        return await self.async_step_home(user_input)

    async def async_step_reconfigure(self, user_input=None):
        self._reconfiguring = True
        self._data = deepcopy(dict(self._get_reconfigure_entry().data))
        return await self.async_step_home(user_input)

    async def async_step_home(self, user_input=None):
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_persons()
        return self.async_show_form(
            step_id="home", data_schema=self.add_suggested_values_to_schema(HOME_SCHEMA, self._data),
        )

    async def async_step_persons(self, user_input=None):
        options = ["add_person"]
        if self._data[CONF_PERSONS]:
            options.extend(["edit_person", "remove_person"])
        options.append("finish")
        return self.async_show_menu(
            step_id="persons", menu_options=options,
        )

    async def async_step_add_person(self, user_input=None):
        self._editing = None
        return await self._person_form("add_person", user_input)

    def _selection_schema(self):
        return vol.Schema({vol.Required(CONF_PROFILE): vol.In({
            profile[CONF_PROFILE]: profile[CONF_NAME] for profile in self._data[CONF_PERSONS]
        })})

    async def async_step_edit_person(self, user_input=None):
        if not self._data[CONF_PERSONS]:
            return self.async_abort(reason="no_persons")
        if user_input is None:
            return self.async_show_form(step_id="edit_person", data_schema=self._selection_schema())
        self._editing = user_input[CONF_PROFILE]
        return await self.async_step_person()

    async def async_step_person(self, user_input=None):
        return await self._person_form("person", user_input)

    async def _person_form(self, step_id, user_input):
        profiles = self._data[CONF_PERSONS]
        current = next((profile for profile in profiles if profile[CONF_PROFILE] == self._editing), {})
        errors = {}
        if user_input is not None:
            data = dict(user_input)
            person_id = data.get(CONF_PERSON)
            person = self.hass.states.get(person_id) if person_id else None
            name = data.get(CONF_NAME) or (person.name if person else "")
            profile_id = current.get(CONF_PROFILE) or person_id or f"manual_{slugify(name)}"
            if person_id and person is None:
                errors["base"] = "person_missing"
            elif not slugify(name):
                errors["base"] = "manual_name"
            elif any(
                item[CONF_PROFILE] != self._editing and (
                    item[CONF_PROFILE] == profile_id or (person_id and item.get(CONF_PERSON) == person_id)
                    or (data.get(CONF_LEGACY_ID) and item.get(CONF_LEGACY_ID) == data[CONF_LEGACY_ID])
                ) for item in profiles
            ):
                errors["base"] = "duplicate_person"
            else:
                data.update({CONF_PROFILE: profile_id, CONF_NAME: name})
                if current:
                    profiles[profiles.index(current)] = data
                else:
                    profiles.append(data)
                return await self.async_step_persons()
        values = user_input if user_input is not None else current
        return self.async_show_form(
            step_id=step_id, errors=errors,
            data_schema=self.add_suggested_values_to_schema(PERSON_SCHEMA, values),
        )

    async def async_step_remove_person(self, user_input=None):
        if user_input is not None:
            self._data[CONF_PERSONS] = [
                profile for profile in self._data[CONF_PERSONS] if profile[CONF_PROFILE] != user_input[CONF_PROFILE]
            ]
            return await self.async_step_persons()
        return self.async_show_form(step_id="remove_person", data_schema=self._selection_schema())

    async def async_step_finish(self, user_input=None):
        if not self._data[CONF_PERSONS]:
            return self.async_show_form(
                step_id="add_person", data_schema=PERSON_SCHEMA, errors={"base": "persons_required"},
            )
        if self._reconfiguring:
            return self.async_update_reload_and_abort(self._get_reconfigure_entry(), data=self._data)
        return self.async_create_entry(title="Home", data=self._data)
