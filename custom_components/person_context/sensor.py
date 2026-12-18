"""Person lifecycle and sleeping-location sensors under Home."""

from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import DeviceInfo

from .const import CONF_PERSON, DEFAULTS, DOMAIN, SIGNAL_HOUSEHOLD
from .household import household_summary


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([
        entity for context in entry.runtime_data.values()
        for entity in (PersonContextSensor(context), SleepLocationSensor(context))
    ])


class PersonContextSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_name = "State"
    _attr_icon = "mdi:account"

    def __init__(self, context):
        self.context = context
        self._attr_unique_id = f"{context.unique_id}_state"
        self._attr_device_info = DeviceInfo(**context.device_info)

    async def async_added_to_hass(self):
        self.async_on_remove(async_dispatcher_connect(self.hass, self.context.signal, self.async_write_ha_state))
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_HOUSEHOLD, self.async_write_ha_state))

    @property
    def native_value(self):
        return self.context.state.name.lower()

    @property
    def available(self):
        return self.context.attachment_available

    @property
    def extra_state_attributes(self):
        return {
            "state_code": int(self.context.state),
            "state_started_at": self.context.state_started_at.isoformat(),
            "attached_to": self.context.attached_profile,
            "attachment_available": self.context.attachment_available,
            "person": self.context.person,
            "profile": self.context.profile,
            "location": self.context.value(CONF_PERSON),
            "phone_call_state": self.context.call_state,
            "high_accuracy_recommended": self.context.high_accuracy_recommended,
            "sleep_phase": self.context.sleep_phase,
            "sleep_session_active": self.context.sleep_session_active,
            "sleep_session_nap": self.context.sleep_session_nap,
            "sleep_started_at": self.context.sleep_started_at,
            "sleep_location": self.context.sleep_location,
            "last_left_home": self.context.last_left_home,
            "settings": {key: self.context.setting(key) for key in DEFAULTS},
            "household": household_summary(self.hass.data[DOMAIN].values()),
        }


class SleepLocationSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_name = "Sleeping location"
    _attr_icon = "mdi:bed"

    def __init__(self, context):
        self.context = context
        self._attr_unique_id = f"{context.unique_id}_sleep_location"
        self._attr_device_info = DeviceInfo(**context.device_info)

    async def async_added_to_hass(self):
        self.async_on_remove(async_dispatcher_connect(self.hass, self.context.signal, self.async_write_ha_state))

    @property
    def native_value(self):
        return self.context.sleep_location
