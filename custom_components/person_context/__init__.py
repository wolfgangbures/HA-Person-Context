"""One Home config entry with independently persisted person profiles."""

import logging

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.device_registry import async_get as async_get_device_registry
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_registry import async_get as async_get_entity_registry
from homeassistant.helpers.storage import Store
import voluptuous as vol

from .const import (
    CONF_PERSON, CONF_PERSONS, CONF_PROFILE, DOMAIN,
    SERVICE_SET_STATE, SIGNAL_HOUSEHOLD,
)
from .coordinator import PersonContext
from .model import PersonState

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]
_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register actions for all profiles in Home."""
    hass.data.setdefault(DOMAIN, {})

    def resolve_context(call: ServiceCall) -> PersonContext:
        person, profile = call.data.get("person"), call.data.get("profile")
        if bool(person) == bool(profile):
            raise HomeAssistantError("Specify exactly one of person or profile")
        context = next((item for item in hass.data[DOMAIN].values() if
                        (person and item.person == person) or (profile and item.profile == profile)), None)
        if context is None:
            raise HomeAssistantError("No person profile in Home matches the requested target")
        return context

    async def set_state(call: ServiceCall):
        context = resolve_context(call)
        target = PersonState[call.data["state"].upper()]
        if not context.transition(target, call.data.get("reason", "manual action"), call.data["force"]):
            raise HomeAssistantError(f"Transition from {context.state.name.lower()} to {target.name.lower()} is not allowed")

    async def set_sleep_location(call: ServiceCall):
        resolve_context(call).set_sleep_location(call.data.get("location"))

    async def attach(call: ServiceCall):
        error = resolve_context(call).attach(call.data["attached_to"])
        if error:
            raise HomeAssistantError(error)

    async def detach(call: ServiceCall):
        resolve_context(call).detach()

    target_fields = {vol.Optional("person"): cv.entity_id, vol.Optional("profile"): cv.string}
    hass.services.async_register(
        DOMAIN, SERVICE_SET_STATE, set_state,
        schema=vol.Schema({
            **target_fields,
            vol.Required("state"): vol.In([state.name.lower() for state in PersonState if state != PersonState.INITIALIZING]),
            vol.Optional("reason", default="manual action"): cv.string,
            vol.Optional("force", default=False): cv.boolean,
        }),
    )
    hass.services.async_register(
        DOMAIN, "set_sleep_location", set_sleep_location,
        schema=vol.Schema({
            **target_fields,
            vol.Optional("location"): vol.All(cv.string, vol.Strip, vol.Length(min=1, max=64)),
        }),
    )
    hass.services.async_register(
        DOMAIN, "attach", attach,
        schema=vol.Schema({**target_fields, vol.Required("attached_to"): vol.All(cv.string, vol.Strip, vol.Length(min=1))}),
    )
    hass.services.async_register(DOMAIN, "detach", detach, schema=vol.Schema(target_fields))
    return True


async def async_setup_entry(hass: HomeAssistant, entry) -> None:
    """Start all profiles before forwarding the Home platforms."""
    persons = entry.data.get(CONF_PERSONS)
    if not isinstance(persons, list) or not persons:
        raise ConfigEntryError("This prototype entry uses the old per-person format; remove it and create Home")
    profiles = [person[CONF_PROFILE] for person in persons]
    person_entities = [person[CONF_PERSON] for person in persons if person.get(CONF_PERSON)]
    if len(set(profiles)) != len(profiles) or len(set(person_entities)) != len(person_entities):
        raise ConfigEntryError("Home must contain unique person profiles")
    if hass.data[DOMAIN]:
        raise ConfigEntryError("Only one Home instance is supported")
    contexts = {person[CONF_PROFILE]: PersonContext(hass, entry, person) for person in persons}
    started = []
    completed = False
    try:
        for context in contexts.values():
            started.append(context)
            await context.async_start()
        hass.data[DOMAIN].update(contexts)
        for context in contexts.values():
            if context.person:
                context.sync_attachments()
        registry = async_get_device_registry(hass)
        home_device = registry.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, entry.entry_id)},
            name="Home", manufacturer="Person Context",
        )
        for context in contexts.values():
            context.home_device_id = home_device.id
        entry.runtime_data = contexts
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        await _async_cleanup_removed_profiles(hass, entry, profiles)
        completed = True
        async_dispatcher_send(hass, SIGNAL_HOUSEHOLD)
    finally:
        if not completed:
            for profile in contexts:
                hass.data[DOMAIN].pop(profile, None)
            for context in started:
                await context.async_stop()


async def _async_cleanup_removed_profiles(hass, entry, profiles):
    """Remove obsolete profile storage and registry entries after a successful reload."""
    index = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.profiles")
    previous = await index.async_load() or []
    entities = async_get_entity_registry(hass)
    devices = async_get_device_registry(hass)
    for profile in set(previous) - set(profiles):
        await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.{profile}").async_remove()
        identifier = (DOMAIN, f"{entry.entry_id}_{profile}")
        device = devices.async_get_device_by_identifier(identifier, entry.entry_id)
        if device:
            for entity in list(entities.entities.values()):
                if entity.config_entry_id == entry.entry_id and entity.device_id == device.id:
                    entities.async_remove(entity.entity_id)
            devices.async_remove_device(device.id)
        _LOGGER.debug("Removed obsolete person profile %s", profile)
    await index.async_save(profiles)


async def async_unload_entry(hass: HomeAssistant, entry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    for profile, context in entry.runtime_data.items():
        hass.data[DOMAIN].pop(profile, None)
        await context.async_stop()
    return True


async def async_remove_entry(hass: HomeAssistant, entry) -> None:
    index = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.profiles")
    profiles = set(await index.async_load() or [])
    profiles.update(person[CONF_PROFILE] for person in entry.data.get(CONF_PERSONS, []))
    for profile in profiles:
        await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.{profile}").async_remove()
    await index.async_remove()
