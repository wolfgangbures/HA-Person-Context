"""Lifecycle behavior and isolated Home Assistant config-entry tests."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest
import pytest_asyncio

from custom_components.person_context import coordinator
import voluptuous as vol
from custom_components.person_context.config_flow import HOME_SCHEMA, PERSON_SCHEMA
from custom_components.person_context.const import (
    CONF_ALARM, CONF_AWAKE_DELAY, CONF_DRIVING, CONF_HOME_SSID, CONF_HOUSEHOLD,
    CONF_INITIAL_STATE, CONF_LEGACY_ID, CONF_NAME, CONF_NAP_LENGTH, CONF_NEARBY,
    CONF_NOT_LEAVING, CONF_PERSON, CONF_PERSONS, CONF_PHASE, CONF_PHONE_CALL,
    CONF_PHONE_PING, CONF_PHONE_TRACKER, CONF_PRESENCE, CONF_PRESENCE_OFF_DELAY,
    CONF_PROFILE, CONF_SLEEP, CONF_SLEEP_LOCATION, CONF_SLEEP_ROOM, CONF_SMART_WAKE,
    CONF_WAKE, CONF_WIFI, DEFAULTS, DOMAIN,
)
from custom_components.person_context.household import household_summary
from custom_components.person_context.model import PersonState, can_transition


class FakeStore:
    def __init__(self, *_args):
        self.saved = None

    def async_delay_save(self, callback, _delay):
        self.saved = callback()

    async def async_load(self):
        return self.saved

    async def async_save(self, data):
        self.saved = data


class FakeStates:
    def __init__(self):
        self.values = {}

    def get(self, entity_id):
        return self.values.get(entity_id)

    def set(self, entity_id, state, **attrs):
        value = SimpleNamespace(state=state, attributes=attrs)
        self.values[entity_id] = value
        return value


@pytest.fixture
def context(monkeypatch):
    monkeypatch.setattr(coordinator, "Store", FakeStore)
    monkeypatch.setattr(coordinator, "async_dispatcher_send", lambda *_args: None)
    monkeypatch.setattr(coordinator, "async_track_state_change_event", lambda *_args: lambda: None)
    timers = {}

    def later(_hass, delay, callback):
        timers[delay] = callback
        return lambda: timers.pop(delay, None)

    monkeypatch.setattr(coordinator, "async_call_later", later)
    events = []
    states = FakeStates()
    hass = SimpleNamespace(
        states=states, data={DOMAIN: {}},
        bus=SimpleNamespace(async_fire=lambda kind, data: events.append((kind, data))),
    )
    config = {
        CONF_PROFILE: "person.test", CONF_NAME: "Test", CONF_PERSON: "person.test",
        CONF_PRESENCE: "binary_sensor.phone", CONF_PRESENCE_OFF_DELAY: 0,
        CONF_DRIVING: "binary_sensor.car", CONF_SLEEP: "event.tracking",
        CONF_WAKE: "event.wake", CONF_PHASE: "event.phase", CONF_NEARBY: "Near home",
    }
    entry = SimpleNamespace(entry_id="home", data={**DEFAULTS, CONF_PERSONS: [config]})
    result = coordinator.PersonContext(hass, entry, config)
    hass.data[DOMAIN][result.profile] = result
    result.test_timers = timers
    result.test_events = events
    states.set("person.test", "home")
    states.set("binary_sensor.phone", "on")
    result.presence = result._computed_presence()
    result.state = PersonState.HOME
    return result


def change(context, entity_id, state, **attrs):
    old = context.hass.states.get(entity_id)
    new = context.hass.states.set(entity_id, state, **attrs)
    context._changed(SimpleNamespace(data={"entity_id": entity_id, "old_state": old, "new_state": new}))


def test_transition_validation_force_and_event(context):
    assert not can_transition(PersonState.AWAY, PersonState.SLEEPING)
    context.state = PersonState.AWAY
    assert not context.transition(PersonState.SLEEPING, "invalid")
    assert context.transition(PersonState.SLEEPING, "override", force=True)
    assert context.test_events[0] == ("person_context_transition", {
        "person": "person.test", "profile": "person.test", "previous": 2, "current": 5,
        "previous_state": "away", "state": "sleeping", "reason": "override",
        "sleep_location": None, "is_nap": None,
    })
    assert not context.transition(PersonState.INITIALIZING, "invalid", force=True)


def test_legacy_event_is_opt_in_and_noop_is_silent(context):
    context.transition(PersonState.AWAY, "leaving")
    assert [kind for kind, _ in context.test_events] == ["person_context_transition"]
    context.config[CONF_LEGACY_ID] = "guest"
    context.transition(PersonState.HOME, "arriving")
    assert context.test_events[-1] == ("personstate_changed", {"person": "guest", "previous": 2, "current": 3})
    count = len(context.test_events)
    context.transition(PersonState.HOME, "noop")
    assert len(context.test_events) == count


def test_home_wifi_matches_exactly_and_respects_unknowns(context):
    context.config.pop(CONF_PRESENCE)
    context.config[CONF_WIFI] = "sensor.ssid"
    context.entry.data[CONF_HOME_SSID] = "HomeWifi"
    for ssid, expected in (("HomeWifi", "on"), ("HomeWifi-Guest", "off"), ("homewifi", "off"),
                           ("unavailable", None), ("None", None)):
        context.hass.states.set("sensor.ssid", ssid)
        assert context._computed_presence() == expected
    context.config[CONF_HOME_SSID] = "Other"
    context.hass.states.set("sensor.ssid", "Other")
    assert context._computed_presence() == "on"


def test_presence_fusion_and_delayed_disconnect(context):
    context.config.update({CONF_PHONE_PING: "binary_sensor.ping", CONF_PHONE_TRACKER: "device_tracker.phone",
                           CONF_PRESENCE_OFF_DELAY: 10})
    context.hass.states.set("binary_sensor.ping", "off")
    context.hass.states.set("device_tracker.phone", "not_home")
    change(context, "binary_sensor.phone", "off")
    assert context.presence == "on"
    change(context, "binary_sensor.ping", "on")
    assert 10 not in context.test_timers
    change(context, "binary_sensor.ping", "off")
    context.test_timers[10](None)
    assert context.presence == "off"
    change(context, "device_tracker.phone", "unavailable")
    assert context.presence is None


def test_arrival_phone_delay_and_unknown_guard(context):
    context.state = PersonState.AWAY
    context.hass.states.set("person.test", "not_home")
    change(context, "binary_sensor.phone", "off")
    change(context, "person.test", "Near home")
    assert context.state == PersonState.ARRIVING
    change(context, "binary_sensor.phone", "on")
    assert 300 in context.test_timers
    change(context, "binary_sensor.phone", "unavailable")
    context.test_timers[480](None)
    assert context.state == PersonState.ARRIVING
    change(context, "binary_sensor.phone", "on")
    context.test_timers[300](None)
    assert context.state == PersonState.HOME


def test_driving_and_delayed_nearby_exit(context):
    context.hass.states.set("binary_sensor.car", "off")
    change(context, "binary_sensor.car", "on")
    assert context.state == PersonState.DRIVING
    change(context, "binary_sensor.phone", "off")
    context.hass.states.set("person.test", "Near home")
    change(context, "binary_sensor.car", "off")
    change(context, "person.test", "not_home")
    assert context.state == PersonState.ARRIVING
    context.test_timers[60](None)
    assert context.state == PersonState.AWAY


def test_sleep_events_are_fresh_and_complete_lifecycle(context):
    context.hass.states.set("event.tracking", "old", event_type="stopped")
    change(context, "event.tracking", "old", event_type="started")
    assert context.state == PersonState.HOME
    change(context, "event.tracking", "one", event_type="started", restored=True)
    assert context.state == PersonState.HOME
    context.transition(PersonState.PREPARING_SLEEP, "bedtime")
    change(context, "event.tracking", "two", event_type="started")
    assert context.state == PersonState.SLEEPING
    context.hass.states.set("event.wake", "old", event_type="other")
    change(context, "event.wake", "three", event_type="smart_period")
    assert context.state == PersonState.WAKING
    change(context, "event.tracking", "four", event_type="stopped")
    assert context.state == PersonState.AWAKE
    context.test_timers[180](None)
    assert context.state == PersonState.HOME
    assert not context.sleep_session_active


def test_sleep_phase_and_away_session(context):
    context.hass.states.set("event.phase", "old", event_type="light")
    change(context, "event.phase", "next", event_type="deep")
    assert context.state == PersonState.SLEEPING
    assert context.sleep_phase == "deep"
    context.transition(PersonState.AWAY, "test", force=True)
    context.hass.states.set("person.test", "not_home")
    context.hass.states.set("event.tracking", "old", event_type="stopped")
    change(context, "event.tracking", "start", event_type="started")
    assert context.state == PersonState.AWAY
    assert context.sleep_session_active
    assert context.test_events[-1][0] == "person_context_sleep"
    change(context, "event.phase", "awayphase", event_type="light")
    assert context.sleep_phase == "AWAKE_light"
    change(context, "event.tracking", "stop", event_type="stopped")
    assert not context.sleep_session_active
    assert context.sleep_phase is None


@pytest.mark.parametrize("seconds,expected", [(2700, True), (2701, False), (0, False), (-10, False)])
def test_nap_length_exact_threshold_and_person_override(context, monkeypatch, seconds, expected):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(coordinator.dt_util, "utcnow", lambda: now)
    context.entry.data[CONF_NAP_LENGTH] = 120
    context.config.update({CONF_NAP_LENGTH: 45, CONF_ALARM: "sensor.alarm"})
    context.hass.states.set("sensor.alarm", str(now.timestamp() + seconds))
    context.transition(PersonState.PREPARING_SLEEP, "bed")
    assert context.sleep_session_nap is expected
    context.hass.states.set("sensor.alarm", "invalid")
    context.transition(PersonState.SLEEPING, "sleep")
    assert context.sleep_session_nap is expected


@pytest.mark.parametrize("alarm", ["unavailable", "2026-02-31T12:00:00+00:00", "inf", "1e100"])
def test_invalid_alarm_leaves_nap_unknown(context, alarm):
    context.config[CONF_ALARM] = "sensor.alarm"
    context.hass.states.set("sensor.alarm", alarm)
    assert context.transition(PersonState.PREPARING_SLEEP, "bed")
    assert context.sleep_session_active
    assert context.sleep_session_nap is None


def test_smart_wake_window_reschedules_and_event_is_not_duplicated(context, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(coordinator.dt_util, "utcnow", lambda: now)
    context.config.update({CONF_ALARM: "sensor.alarm", CONF_SMART_WAKE: 15})
    context.hass.states.set("sensor.alarm", (now + timedelta(minutes=60)).isoformat())
    context.transition(PersonState.SLEEPING, "sleep")
    assert 2700 in context.test_timers
    change(context, "sensor.alarm", (now + timedelta(minutes=45)).isoformat())
    assert 2700 not in context.test_timers
    assert 1800 in context.test_timers
    context.test_timers[1800](None)
    assert context.state == PersonState.WAKING
    context.hass.states.set("event.wake", "old")
    change(context, "event.wake", "new", event_type="smart_period")
    transitions = [data for kind, data in context.test_events if kind == "person_context_transition" and data["state"] == "waking"]
    assert len(transitions) == 1


def test_zero_smart_wake_disables_alarm_timer_and_removing_alarm_cancels(context):
    context.config.update({CONF_ALARM: "sensor.alarm", CONF_SMART_WAKE: 0})
    context.hass.states.set("sensor.alarm", (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat())
    context.transition(PersonState.SLEEPING, "sleep")
    assert "smart_wake" not in context.timers
    context.config[CONF_SMART_WAKE] = 30
    context._schedule_smart_wake()
    assert "smart_wake" in context.timers
    change(context, "sensor.alarm", "unavailable")
    assert "smart_wake" not in context.timers


@pytest.mark.asyncio
async def test_restoring_sleep_inside_window_schedules_immediate_smart_wake(context, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(coordinator.dt_util, "utcnow", lambda: now)
    context.config.update({CONF_ALARM: "sensor.alarm", CONF_SMART_WAKE: 30})
    context.hass.states.set("sensor.alarm", (now + timedelta(minutes=10)).isoformat())
    context.store.saved = {
        "state": int(PersonState.SLEEPING), "state_started_at": (now - timedelta(hours=7)).isoformat(),
        "sleep_session_active": True, "sleep_session_nap": False,
    }
    await context.async_start()
    assert 0 in context.test_timers
    context.test_timers[0](None)
    assert context.state == PersonState.WAKING
    assert context.sleep_session_active
    assert context.sleep_session_nap is False
    await context.async_stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("state,key,minutes,elapsed,remaining", [
    (PersonState.AWAKE, CONF_AWAKE_DELAY, 2, 100, 20),
    (PersonState.PREPARING_LEAVE, CONF_NOT_LEAVING, 5, 270, 30),
    (PersonState.AWAKE, CONF_AWAKE_DELAY, 1, 100, 0),
])
async def test_custom_timeouts_restore_elapsed_time(context, monkeypatch, state, key, minutes, elapsed, remaining):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(coordinator.dt_util, "utcnow", lambda: now)
    context.entry.data[key] = minutes
    context.store.saved = {"state": int(state), "state_started_at": (now - timedelta(seconds=elapsed)).isoformat()}
    await context.async_start()
    assert remaining in context.test_timers
    assert not context.test_events
    context.test_timers[remaining](None)
    assert context.state == PersonState.HOME
    await context.async_stop()


def test_person_delay_overrides_do_not_change_home_defaults(context):
    context.entry.data.update({CONF_NOT_LEAVING: 45, CONF_AWAKE_DELAY: 3})
    context.config.update({CONF_NOT_LEAVING: 4, CONF_AWAKE_DELAY: 0})
    context.transition(PersonState.PREPARING_LEAVE, "leaving")
    assert 240 in context.test_timers
    context.test_timers[240](None)
    context.transition(PersonState.SLEEPING, "sleep")
    context.transition(PersonState.AWAKE, "wake")
    assert 0 in context.test_timers
    assert context.entry.data[CONF_AWAKE_DELAY] == 3


@pytest.mark.asyncio
async def test_sleep_location_override_restores_and_clears_to_source(context):
    context.config.update({CONF_SLEEP_LOCATION: "Bedroom", CONF_SLEEP_ROOM: "input_select.sleep_room"})
    context.hass.states.set("input_select.sleep_room", "Guest room")
    assert context.sleep_location == "Guest room"
    context.set_sleep_location("Sofa")
    context.store.saved["state_started_at"] = context.state_started_at.isoformat()
    await context.async_start()
    assert context.sleep_location == "Sofa"
    assert context.test_events[-1][1]["sleep_location"] == "Sofa"
    context.set_sleep_location(None)
    assert context.sleep_location == "Guest room"
    context.config.pop(CONF_SLEEP_ROOM)
    assert context.sleep_location == "Bedroom"
    await context.async_stop()


def test_household_sleeping_locations_and_manual_attachment(context):
    manual = coordinator.PersonContext(context.hass, context.entry, {
        CONF_PROFILE: "manual_guest", CONF_NAME: "Guest", CONF_SLEEP_LOCATION: "Guest room",
    })
    context.hass.data[DOMAIN][manual.profile] = manual
    manual.state = PersonState.AWAY
    assert manual.attach(context.profile) is None
    assert manual.state == PersonState.HOME
    assert not manual.transition(PersonState.AWAY, "manual", force=True)
    context.config[CONF_SLEEP_LOCATION] = "Bedroom"
    context.transition(PersonState.SLEEPING, "bed")
    assert manual.state == PersonState.SLEEPING
    assert household_summary(context.contexts.values())["asleep_by_room"] == {"Bedroom": 1, "Guest room": 1}
    context.contexts.pop(context.profile)
    assert not manual.attachment_available
    assert household_summary([manual])["anyone_home"] is None
    manual.detach()
    assert manual.attachment_available
    manual.config[CONF_HOUSEHOLD] = False
    assert household_summary([manual])["anyone_home"] is None


@pytest.mark.asyncio
async def test_migration_seed_is_one_time_and_waits_for_integer(context):
    context.config[CONF_INITIAL_STATE] = "input_number.old_state"
    context.seed_pending = True
    context.state = PersonState.INITIALIZING
    await context.async_start()
    assert context.state == PersonState.INITIALIZING
    change(context, "input_number.old_state", "4.5")
    assert context.state == PersonState.INITIALIZING
    change(context, "input_number.old_state", "9.0")
    assert context.state == PersonState.PREPARING_LEAVE
    change(context, "input_number.old_state", "2.0")
    assert context.state == PersonState.PREPARING_LEAVE
    assert not context.test_events
    await context.async_stop()


def test_phone_call_events_ignore_restores_and_unknown_transitions(context):
    context.config[CONF_PHONE_CALL] = "sensor.call"
    context.hass.states.set("sensor.call", "idle")
    for state in ("ringing", "offhook", "idle", "unavailable", "idle"):
        change(context, "sensor.call", state)
    change(context, "sensor.call", "ringing", restored=True)
    calls = [data for kind, data in context.test_events if kind == "person_context_call_changed"]
    assert [data["active"] for data in calls] == [True, True, False]


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), float("-inf"), 10081])
def test_durations_reject_invalid_values(value):
    with pytest.raises(vol.Invalid):
        HOME_SCHEMA({CONF_NAP_LENGTH: value})
    with pytest.raises(vol.Invalid):
        PERSON_SCHEMA({CONF_AWAKE_DELAY: value})


@pytest.mark.parametrize("value", [0, 0.5, 10080])
def test_durations_accept_valid_values(value):
    assert HOME_SCHEMA({CONF_NAP_LENGTH: value})[CONF_NAP_LENGTH] == value
    assert PERSON_SCHEMA({CONF_AWAKE_DELAY: value})[CONF_AWAKE_DELAY] == value


def test_config_forms_serialize_for_home_assistant():
    import probatio
    from homeassistant.helpers import config_validation as cv

    for schema in (HOME_SCHEMA, PERSON_SCHEMA):
        fields = probatio.to_field_list(schema, custom_serializer=cv.custom_serializer)
        assert {field["name"] for field in fields} == {str(key) for key in schema.schema}


def test_form_translations_match_actual_fields():
    root = Path(__file__).parents[1] / "custom_components" / DOMAIN
    for filename in (root / "strings.json", root / "translations" / "en.json"):
        steps = json.loads(filename.read_text(encoding="utf-8"))["config"]["step"]
        assert set(steps["home"]["data"]) == {str(key) for key in HOME_SCHEMA.schema}
        for step in ("person", "add_person"):
            assert set(steps[step]["data"]) == {str(key) for key in PERSON_SCHEMA.schema}


@pytest_asyncio.fixture
async def ha(tmp_path):
    from homeassistant import loader
    from homeassistant.config_entries import ConfigEntries
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import device_registry, entity_registry, frame

    source = Path(__file__).parents[1] / "custom_components" / DOMAIN
    shutil.copytree(source, tmp_path / "custom_components" / DOMAIN, ignore=shutil.ignore_patterns("__pycache__"))
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    frame.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    device_registry.async_setup(hass)
    await device_registry.async_load(hass)
    entity_registry.async_get(hass)
    await entity_registry.async_load(hass)
    hass.states.async_set("person.alex", "home", {"friendly_name": "Alex"})
    hass.states.async_set("person.sam", "not_home", {"friendly_name": "Sam"})
    hass.states.async_set("sensor.ssid", "HomeWiFi")
    hass.states.async_set("event.tracking", "old", {"event_type": "stopped"})
    yield hass
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state.value == "loaded":
            await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_stop(force=True)


async def create_home(hass):
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, DOMAIN, {})
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert form["step_id"] == "home"
    result = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_HOME_SSID: "HomeWiFi"})
    assert result["type"] == "menu"
    await hass.config_entries.flow.async_configure(form["flow_id"], {"next_step_id": "add_person"})
    result = await hass.config_entries.flow.async_configure(form["flow_id"], {
        CONF_PERSON: "person.alex", CONF_WIFI: "sensor.ssid", CONF_SLEEP: "event.tracking",
        CONF_SLEEP_LOCATION: "Bedroom", CONF_AWAKE_DELAY: 0.5,
    })
    assert result["type"] == "menu"
    await hass.config_entries.flow.async_configure(form["flow_id"], {"next_step_id": "add_person"})
    await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_PERSON: "person.sam", CONF_SLEEP_LOCATION: "Sofa"})
    result = await hass.config_entries.flow.async_configure(form["flow_id"], {"next_step_id": "finish"})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    return result["result"]


@pytest.mark.asyncio
async def test_setup_forms_serialize_at_each_step(ha):
    import probatio
    from homeassistant.helpers import config_validation as cv
    from homeassistant.setup import async_setup_component

    def serialize(result):
        assert result["type"] == "form"
        json.dumps(probatio.to_field_list(result["data_schema"], custom_serializer=cv.custom_serializer))

    assert await async_setup_component(ha, DOMAIN, {})
    home = await ha.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    serialize(home)
    flow_id = home["flow_id"]
    await ha.config_entries.flow.async_configure(flow_id, {CONF_NAP_LENGTH: 0.5})
    person = await ha.config_entries.flow.async_configure(flow_id, {"next_step_id": "add_person"})
    serialize(person)
    await ha.config_entries.flow.async_configure(flow_id, {CONF_PERSON: "person.alex"})
    selection = await ha.config_entries.flow.async_configure(flow_id, {"next_step_id": "edit_person"})
    serialize(selection)
    edit = await ha.config_entries.flow.async_configure(flow_id, {CONF_PROFILE: "person.alex"})
    serialize(edit)


@pytest.mark.asyncio
async def test_single_home_multiple_people_lifecycle_services_and_restore(ha):
    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.helpers import device_registry

    entry = await create_home(ha)
    assert entry.title == "Home"
    assert len(ha.config_entries.async_entries(DOMAIN)) == 1
    assert set(entry.runtime_data) == {"person.alex", "person.sam"}
    assert ha.states.get("sensor.alex_state").state == "home"
    assert ha.states.get("sensor.sam_state").state == "away"
    assert ha.states.get("sensor.alex_sleeping_location").state == "Bedroom"
    assert ha.states.get("binary_sensor.alex_phone_home_presence").state == "on"
    assert ha.states.get("binary_sensor.alex_napping").state == "off"
    devices = device_registry.async_entries_for_config_entry(device_registry.async_get(ha), entry.entry_id)
    assert {device.name for device in devices} == {"Home", "Alex", "Sam"}
    duplicate = await ha.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert duplicate["type"] == "abort"
    await ha.services.async_call(DOMAIN, "set_state", {"person": "person.alex", "state": "preparing_sleep"}, blocking=True)
    ha.states.async_set("event.tracking", "start", {"event_type": "started"})
    await ha.async_block_till_done()
    assert ha.states.get("sensor.alex_state").state == "sleeping"
    assert ha.states.get("sensor.sam_state").state == "away"
    assert ha.states.get("binary_sensor.alex_sleep_tracking").state == "on"
    assert ha.states.get("binary_sensor.alex_napping").state == "unknown"
    await ha.services.async_call(DOMAIN, "set_sleep_location", {"person": "person.alex", "location": "Sofa"}, blocking=True)
    await ha.async_block_till_done()
    assert ha.states.get("sensor.alex_sleeping_location").state == "Sofa"
    assert ha.states.get("sensor.alex_state").attributes["household"]["asleep_by_room"] == {"Sofa": 1}
    with pytest.raises(HomeAssistantError):
        await ha.services.async_call(DOMAIN, "set_state", {"person": "person.alex", "state": "driving"}, blocking=True)
    assert await ha.config_entries.async_reload(entry.entry_id)
    await ha.async_block_till_done()
    assert ha.states.get("sensor.alex_state").state == "sleeping"
    assert ha.states.get("sensor.alex_sleeping_location").state == "Sofa"
    await ha.services.async_call(DOMAIN, "set_sleep_location", {"person": "person.alex"}, blocking=True)
    ha.states.async_set("event.tracking", "stop", {"event_type": "stopped"})
    await ha.async_block_till_done()
    assert ha.states.get("sensor.alex_state").state == "awake"
    assert ha.states.get("sensor.alex_state").attributes["settings"][CONF_AWAKE_DELAY] == 0.5
    assert ha.states.get("sensor.sam_state").attributes["settings"][CONF_AWAKE_DELAY] == 3
    assert ha.states.get("sensor.alex_sleeping_location").state == "Bedroom"


@pytest.mark.asyncio
async def test_reconfigure_edits_array_removes_profile_and_preserves_survivor(ha):
    from homeassistant.helpers.storage import Store

    entry = await create_home(ha)
    await ha.services.async_call(DOMAIN, "set_state", {"person": "person.alex", "state": "preparing_leave"}, blocking=True)
    form = await ha.config_entries.flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id},
    )
    await ha.config_entries.flow.async_configure(form["flow_id"], {**DEFAULTS, CONF_NOT_LEAVING: 12})
    await ha.config_entries.flow.async_configure(form["flow_id"], {"next_step_id": "edit_person"})
    await ha.config_entries.flow.async_configure(form["flow_id"], {CONF_PROFILE: "person.alex"})
    await ha.config_entries.flow.async_configure(form["flow_id"], {
        CONF_PERSON: "person.alex", CONF_NAME: "Alex renamed", CONF_SLEEP_LOCATION: "Bedroom",
    })
    await ha.config_entries.flow.async_configure(form["flow_id"], {"next_step_id": "remove_person"})
    await ha.config_entries.flow.async_configure(form["flow_id"], {CONF_PROFILE: "person.sam"})
    await ha.config_entries.flow.async_configure(form["flow_id"], {"next_step_id": "add_person"})
    await ha.config_entries.flow.async_configure(form["flow_id"], {CONF_NAME: "Guest"})
    result = await ha.config_entries.flow.async_configure(form["flow_id"], {"next_step_id": "finish"})
    assert result["type"] == "abort"
    assert result["reason"] == "reconfigure_successful"
    await ha.async_block_till_done()
    assert set(entry.runtime_data) == {"person.alex", "manual_guest"}
    assert entry.runtime_data["person.alex"].state == PersonState.PREPARING_LEAVE
    assert entry.runtime_data["person.alex"].setting(CONF_NOT_LEAVING) == 12
    assert await Store(ha, 1, f"{DOMAIN}.{entry.entry_id}.person.sam").async_load() is None
    assert ha.states.get("sensor.sam_state") is None
    await ha.services.async_call(DOMAIN, "attach", {"profile": "manual_guest", "attached_to": "person.alex"}, blocking=True)
    assert entry.runtime_data["manual_guest"].state == PersonState.PREPARING_LEAVE
    assert await ha.config_entries.async_reload(entry.entry_id)
    await ha.async_block_till_done()
    assert entry.runtime_data["manual_guest"].attached_profile == "person.alex"
    await ha.services.async_call(DOMAIN, "detach", {"profile": "manual_guest"}, blocking=True)
    assert entry.runtime_data["manual_guest"].attached_profile is None
    entry_id = entry.entry_id
    await ha.config_entries.async_remove(entry_id)
    assert not ha.data[DOMAIN]
    assert await Store(ha, 1, f"{DOMAIN}.{entry_id}.person.alex").async_load() is None
    assert await Store(ha, 1, f"{DOMAIN}.{entry_id}.profiles").async_load() is None


@pytest.mark.asyncio
async def test_configuration_rejects_empty_and_duplicate_people_and_cancel_is_atomic(ha):
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(ha, DOMAIN, {})
    form = await ha.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    await ha.config_entries.flow.async_configure(form["flow_id"], {})
    result = await ha.config_entries.flow.async_configure(form["flow_id"], {"next_step_id": "finish"})
    assert result["errors"]["base"] == "persons_required"
    await ha.config_entries.flow.async_configure(form["flow_id"], {CONF_PERSON: "person.alex"})
    await ha.config_entries.flow.async_configure(form["flow_id"], {"next_step_id": "add_person"})
    result = await ha.config_entries.flow.async_configure(form["flow_id"], {CONF_PERSON: "person.alex"})
    assert result["errors"]["base"] == "duplicate_person"
    await ha.config_entries.flow.async_configure(form["flow_id"], {CONF_NAME: "Guest"})
    result = await ha.config_entries.flow.async_configure(form["flow_id"], {"next_step_id": "finish"})
    entry = result["result"]
    await ha.async_block_till_done()
    original = json.loads(json.dumps(dict(entry.data)))
    form = await ha.config_entries.flow.async_init(DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id})
    await ha.config_entries.flow.async_configure(form["flow_id"], {CONF_NAP_LENGTH: 10})
    await ha.config_entries.flow.async_configure(form["flow_id"], {"next_step_id": "remove_person"})
    await ha.config_entries.flow.async_configure(form["flow_id"], {CONF_PROFILE: "manual_guest"})
    ha.config_entries.flow.async_abort(form["flow_id"])
    assert dict(entry.data) == original
    assert set(entry.runtime_data) == {"person.alex", "manual_guest"}


@pytest.mark.asyncio
async def test_home_setup_failure_cleans_all_profile_listeners_and_timers(ha, monkeypatch):
    from custom_components.person_context import async_setup_entry

    entry = await create_home(ha)
    await ha.services.async_call(DOMAIN, "set_state", {
        "person": "person.alex", "state": "preparing_leave",
    }, blocking=True)
    assert await ha.config_entries.async_unload(entry.entry_id)

    async def fail(*_args):
        raise RuntimeError("platform error")

    monkeypatch.setattr(ha.config_entries, "async_forward_entry_setups", fail)
    with pytest.raises(RuntimeError, match="platform error"):
        await async_setup_entry(ha, entry)
    assert not ha.data[DOMAIN]
    assert all(not context.timers and context.unsubscribe is None for context in entry.runtime_data.values())
