"""Expose sleep-tracking status separately from person state."""

from homeassistant.components.binary_sensor import BinarySensorEntity, BinarySensorDeviceClass
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import DeviceInfo

from .const import CONF_PHONE_CALL, CONF_SLEEP


async def async_setup_entry(hass, entry, async_add_entities):
    entities = []
    for context in entry.runtime_data.values():
        entities.append(NappingSensor(context))
        if context.config.get(CONF_SLEEP):
            entities.append(SleepTrackingSensor(context))
        if context.has_presence_source:
            entities.append(PhonePresenceSensor(context))
        if context.config.get(CONF_PHONE_CALL):
            entities.append(PhoneCallSensor(context))
    async_add_entities(entities)


class SleepTrackingSensor(BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_name = "Sleep tracking"
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(self, context):
        self.context = context
        self._attr_unique_id = f"{context.unique_id}_sleep_tracking"
        self._attr_device_info = DeviceInfo(**context.device_info)

    async def async_added_to_hass(self):
        self.async_on_remove(async_dispatcher_connect(self.hass, self.context.signal, self.async_write_ha_state))

    @property
    def available(self):
        obj = self.hass.states.get(self.context.config[CONF_SLEEP])
        return bool(obj and obj.state not in ("unknown", "unavailable") and obj.attributes.get("event_type") in ("started", "stopped"))

    @property
    def is_on(self):
        obj = self.hass.states.get(self.context.config[CONF_SLEEP])
        return bool(obj and obj.attributes.get("event_type") == "started")


class PhonePresenceSensor(BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_name = "Phone home presence"
    _attr_device_class = BinarySensorDeviceClass.PRESENCE

    def __init__(self, context):
        self.context = context
        self._attr_unique_id = f"{context.unique_id}_phone_home_presence"
        self._attr_device_info = DeviceInfo(**context.device_info)

    async def async_added_to_hass(self):
        self.async_on_remove(async_dispatcher_connect(self.hass, self.context.signal, self.async_write_ha_state))

    @property
    def available(self):
        return self.context.presence is not None

    @property
    def is_on(self):
        return self.context.presence == "on"


class PhoneCallSensor(BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_name = "Phone call active"

    def __init__(self, context):
        self.context = context
        self._attr_unique_id = f"{context.unique_id}_phone_call_active"
        self._attr_device_info = DeviceInfo(**context.device_info)

    async def async_added_to_hass(self):
        self.async_on_remove(async_dispatcher_connect(self.hass, self.context.signal, self.async_write_ha_state))

    @property
    def available(self):
        return self.context.call_state is not None

    @property
    def is_on(self):
        return self.context.call_state in ("ringing", "offhook")


class NappingSensor(BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_name = "Napping"
    _attr_icon = "mdi:sleep"

    def __init__(self, context):
        self.context = context
        self._attr_unique_id = f"{context.unique_id}_napping"
        self._attr_device_info = DeviceInfo(**context.device_info)

    async def async_added_to_hass(self):
        self.async_on_remove(async_dispatcher_connect(self.hass, self.context.signal, self.async_write_ha_state))

    @property
    def available(self):
        return self.context.attachment_available

    @property
    def is_on(self):
        if not self.context.sleep_session_active:
            return False
        return self.context.sleep_session_nap
