"""Lifecycle state, presence and sleep sessions for one person in Home."""

import logging
import math

from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ALARM, CONF_AWAKE_DELAY, CONF_DRIVING, CONF_HOME_SSID, CONF_INITIAL_STATE,
    CONF_LEGACY_ID, CONF_NAME, CONF_NAP_LENGTH, CONF_NEARBY, CONF_NOT_LEAVING,
    CONF_PERSON, CONF_PHASE, CONF_PHONE_CALL, CONF_PHONE_PING, CONF_PHONE_TRACKER,
    CONF_PRESENCE, CONF_PRESENCE_OFF_DELAY, CONF_PROFILE, CONF_SLEEP,
    CONF_SLEEP_LOCATION, CONF_SLEEP_ROOM, CONF_SMART_WAKE, CONF_WAKE, CONF_WIFI,
    DEFAULTS, DOMAIN, EVENT_CALL, EVENT_SLEEP, EVENT_TRANSITION, SIGNAL_HOUSEHOLD,
)
from .model import PersonState, can_transition

_LOGGER = logging.getLogger(f"custom_components.{DOMAIN}")
_DEBUG = logging.getLogger(f"custom_components.{DOMAIN}.debug")
_VERBOSE = logging.getLogger(f"custom_components.{DOMAIN}.verbose")
INVALID = {None, "", "unknown", "unavailable"}
SLEEP_STATES = {PersonState.PREPARING_SLEEP, PersonState.SLEEPING, PersonState.WAKING}


class PersonContext:
    """Keep independent state and timers for a member of Home."""

    def __init__(self, hass, entry, config):
        self.hass = hass
        self.entry = entry
        self.config = config
        self.profile = config[CONF_PROFILE]
        self.name = config[CONF_NAME]
        self.person = config.get(CONF_PERSON)
        self.unique_id = f"{entry.entry_id}_{self.profile}"
        self.home_device_id = None
        self.signal = f"{DOMAIN}_{self.unique_id}"
        self.state = PersonState.INITIALIZING
        self.state_started_at = dt_util.utcnow()
        self.attached_profile = None
        self.last_left_home = None
        self.sleep_phase = None
        self.sleep_session_active = False
        self.sleep_session_nap = None
        self.sleep_started_at = None
        self.sleep_location_override = None
        self.presence = None
        self.presence_cancel = None
        self.seed_pending = bool(config.get(CONF_INITIAL_STATE))
        self.seed_warning_logged = False
        self.store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.{self.profile}")
        self.timers = {}
        self.unsubscribe = None

    def value(self, key):
        entity_id = self.config.get(key)
        obj = self.hass.states.get(entity_id) if entity_id else None
        return obj.state if obj else None

    def setting(self, key):
        return self.config.get(key, self.entry.data.get(key, DEFAULTS[key]))

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self.unique_id)},
            "name": self.name,
            "manufacturer": "Person Context",
            "via_device_id": self.home_device_id,
        }

    @property
    def sleep_location(self):
        if self.sleep_location_override:
            return self.sleep_location_override
        location = self.value(CONF_SLEEP_ROOM) if self.config.get(CONF_SLEEP_ROOM) else self.config.get(CONF_SLEEP_LOCATION)
        return location if location not in INVALID else None

    def set_sleep_location(self, location):
        self.sleep_location_override = location
        self._save()
        self._sleep_notice("location_changed", "action")
        self._notify()

    def _notify(self):
        async_dispatcher_send(self.hass, self.signal)
        async_dispatcher_send(self.hass, SIGNAL_HOUSEHOLD)

    @property
    def contexts(self):
        return self.hass.data[DOMAIN]

    def _phone_absent(self):
        return not self.has_presence_source or self.presence == "off"

    @property
    def has_presence_source(self):
        return any(self.config.get(key) for key in (CONF_PRESENCE, CONF_PHONE_PING, CONF_PHONE_TRACKER)) or bool(
            self.config.get(CONF_WIFI) and self.setting(CONF_HOME_SSID)
        )

    def _computed_presence(self):
        evidence = []
        for key in (CONF_PRESENCE, CONF_PHONE_PING):
            if self.config.get(key):
                value = self.value(key)
                evidence.append(value == "on" if value in ("on", "off") else None)
        if self.config.get(CONF_PHONE_TRACKER):
            value = self.value(CONF_PHONE_TRACKER)
            evidence.append(value == "home" if value not in INVALID else None)
        if self.config.get(CONF_WIFI) and self.setting(CONF_HOME_SSID):
            value = self.value(CONF_WIFI)
            evidence.append(None if value in INVALID or value.lower() == "none" else value == self.setting(CONF_HOME_SSID))
        if any(value is True for value in evidence):
            return "on"
        if evidence and all(value is False for value in evidence):
            return "off"
        return None

    def _update_presence(self):
        value = self._computed_presence()
        delay = self.config.get(CONF_PRESENCE_OFF_DELAY, 10)
        if value == "off" and self.presence == "on" and delay and self.presence_cancel:
            return
        if self.presence_cancel:
            self.presence_cancel()
            self.presence_cancel = None
        if value == "off" and self.presence == "on" and delay:
            @callback
            def finish(_now):
                self.presence_cancel = None
                self._set_presence(self._computed_presence())
            self.presence_cancel = async_call_later(self.hass, delay, finish)
        else:
            self._set_presence(value)

    def _set_presence(self, value):
        previous = self.presence
        self.presence = value
        if previous != value:
            self._presence_changed(value)
            self._notify()

    async def async_start(self):
        saved = await self.store.async_load()
        if saved:
            try:
                self.state = PersonState(saved["state"])
                started = dt_util.parse_datetime(saved["state_started_at"])
                if started and started.tzinfo and started <= dt_util.utcnow():
                    self.state_started_at = started
                else:
                    _LOGGER.warning("Invalid state start time for %s; restarting timeout", self.profile)
                self.seed_pending = False
                self.last_left_home = saved.get("last_left_home")
                attachment = saved.get("attached_profile")
                self.attached_profile = attachment if isinstance(attachment, str) and not self.person else None
                self.sleep_phase = saved.get("sleep_phase")
                self.sleep_session_active = saved.get("sleep_session_active", False)
                self.sleep_session_nap = saved.get("sleep_session_nap")
                self.sleep_started_at = saved.get("sleep_started_at")
                self.sleep_location_override = saved.get("sleep_location_override")
            except (KeyError, ValueError, TypeError):
                _LOGGER.warning("Invalid saved state for %s; reinitializing", self.profile)
                self.state = PersonState.INITIALIZING
        if self.state == PersonState.INITIALIZING:
            self._initialize()
        self.presence = self._computed_presence()
        entities = [self.config[key] for key in (
            CONF_PERSON, CONF_INITIAL_STATE, CONF_PRESENCE, CONF_PHONE_PING,
            CONF_PHONE_TRACKER, CONF_PHONE_CALL, CONF_WIFI, CONF_DRIVING,
            CONF_SLEEP, CONF_WAKE, CONF_PHASE, CONF_ALARM, CONF_SLEEP_ROOM,
        ) if self.config.get(key)]
        if entities:
            self.unsubscribe = async_track_state_change_event(self.hass, list(set(entities)), self._changed)
        self._start_state_timers()

    def _initialize(self):
        if self.seed_pending:
            try:
                number = float(self.value(CONF_INITIAL_STATE))
                if not math.isfinite(number) or not number.is_integer():
                    raise ValueError("state must be an integer")
                self.state = PersonState(int(number))
                if self.state == PersonState.INITIALIZING:
                    return False
            except (TypeError, ValueError):
                if not self.seed_warning_logged:
                    _LOGGER.warning("Waiting for a valid initial state from %s", self.config[CONF_INITIAL_STATE])
                    self.seed_warning_logged = True
                return False
            self.seed_pending = False
        elif not self.person:
            self.state = PersonState.AWAY
        else:
            location = self.value(CONF_PERSON)
            if location in INVALID:
                return False
            self.state = PersonState.HOME if location == "home" else PersonState.AWAY
        self.state_started_at = dt_util.utcnow()
        self._save()
        return True

    def _save(self):
        self.store.async_delay_save(self._storage_data, 1)

    def _storage_data(self):
        return {
            "state": int(self.state), "state_started_at": self.state_started_at.isoformat(),
            "attached_profile": self.attached_profile, "last_left_home": self.last_left_home,
            "sleep_phase": self.sleep_phase, "sleep_session_active": self.sleep_session_active,
            "sleep_session_nap": self.sleep_session_nap, "sleep_started_at": self.sleep_started_at,
            "sleep_location_override": self.sleep_location_override,
        }

    @property
    def attachment_available(self):
        if not self.attached_profile:
            return True
        source = self.contexts.get(self.attached_profile)
        return bool(source and source.person and source.state != PersonState.INITIALIZING)

    def attach(self, profile_id):
        if self.person:
            return "Only manual profiles can follow another person"
        source = self.contexts.get(profile_id)
        if not source or not source.person or source.state == PersonState.INITIALIZING:
            return "The selected person profile must be loaded and initialized"
        self.attached_profile = source.profile
        self._cancel_timers()
        self._save()
        self.sync_attachments()
        return None

    def detach(self):
        if self.attached_profile:
            self.attached_profile = None
            self._save()
            self._start_state_timers()
            self._notify()

    def sync_attachments(self):
        for profile in self.contexts.values():
            if not profile.attached_profile:
                continue
            source = self.contexts.get(profile.attached_profile)
            if source and source.person and source.state != PersonState.INITIALIZING:
                profile.transition(source.state, "following attached person", force=True, attachment_sync=True)
            profile._notify()

    @property
    def call_state(self):
        state = self.value(CONF_PHONE_CALL)
        return state if state in ("idle", "ringing", "offhook") else None

    @property
    def high_accuracy_recommended(self):
        location = self.value(CONF_PERSON)
        nearby = self.config.get(CONF_NEARBY)
        if not self.person or not nearby or location in INVALID or self.state == PersonState.INITIALIZING:
            return None
        return self.state in (PersonState.AWAY, PersonState.ARRIVING) and location == nearby

    def _alarm_time(self):
        if not self.config.get(CONF_ALARM):
            return None
        raw = self.value(CONF_ALARM)
        if raw in INVALID:
            return None
        try:
            timestamp = float(raw)
        except (ValueError, TypeError):
            try:
                parsed = dt_util.parse_datetime(raw)
            except (ValueError, TypeError):
                parsed = None
            if parsed and parsed.tzinfo:
                return dt_util.as_utc(parsed)
        else:
            if math.isfinite(timestamp):
                try:
                    return dt_util.utc_from_timestamp(timestamp)
                except (ValueError, OverflowError, OSError):
                    pass
        _LOGGER.warning("Invalid next alarm from %s for %s", self.config[CONF_ALARM], self.profile)
        return None

    def _begin_sleep_session(self):
        if self.sleep_session_active:
            return
        now = dt_util.utcnow()
        self.sleep_started_at = now.isoformat()
        self.sleep_session_active = True
        alarm = self._alarm_time()
        self.sleep_session_nap = (
            0 < (alarm - now).total_seconds() <= self.setting(CONF_NAP_LENGTH) * 60 if alarm else None
        )
        self._save()

    def _end_sleep_session(self):
        if self.sleep_session_active:
            self.sleep_session_active = False
            self._save()
        self._cancel("smart_wake")

    async def async_stop(self):
        if self.unsubscribe:
            self.unsubscribe()
            self.unsubscribe = None
        self._cancel_timers()
        if self.presence_cancel:
            self.presence_cancel()
            self.presence_cancel = None
        if not self.seed_pending:
            await self.store.async_save(self._storage_data())

    def _cancel(self, name):
        cancel = self.timers.pop(name, None)
        if cancel:
            cancel()

    def _cancel_timers(self):
        for name in list(self.timers):
            self._cancel(name)

    def _later(self, name, seconds, fn):
        self._cancel(name)

        @callback
        def run(_now):
            self.timers.pop(name, None)
            fn()

        self.timers[name] = async_call_later(self.hass, seconds, run)

    def _start_state_timers(self):
        if self.attached_profile:
            return

        def remaining(seconds):
            elapsed = (dt_util.utcnow() - self.state_started_at).total_seconds()
            return max(0, math.ceil(seconds - elapsed))

        if self.state == PersonState.AWAKE:
            self._later("awake", remaining(self.setting(CONF_AWAKE_DELAY) * 60),
                        lambda: self.transition(PersonState.HOME, "awake timeout"))
        elif self.state == PersonState.PREPARING_LEAVE:
            self._later("leaving", remaining(self.setting(CONF_NOT_LEAVING) * 60),
                        lambda: self.transition(PersonState.HOME, "departure cancelled after timeout"))
        elif self.state == PersonState.ARRIVING:
            if self.presence == "on":
                self._later("phone_arrival", 30, self._phone_home)
            self._later("arrival_away", remaining(480), self._arrival_away)
            self._later("arrival_home", remaining(600), self._arrival_home)
        self._schedule_smart_wake()

    def _schedule_smart_wake(self):
        self._cancel("smart_wake")
        if self.attached_profile or self.state != PersonState.SLEEPING or not self.setting(CONF_SMART_WAKE):
            return
        alarm = self._alarm_time()
        if alarm and alarm > dt_util.utcnow():
            seconds = (alarm - dt_util.utcnow()).total_seconds() - self.setting(CONF_SMART_WAKE) * 60
            self._later("smart_wake", max(0, seconds), self._smart_wake)

    def _smart_wake(self):
        if self.state == PersonState.SLEEPING and self.transition(PersonState.WAKING, "configured smart wake period"):
            self._sleep_notice("smart_period", "next_alarm")

    def _phone_home(self):
        if self.state == PersonState.ARRIVING and self.presence == "on":
            self.transition(PersonState.HOME, "phone presence confirmed")

    def _arrival_away(self):
        if self.state == PersonState.ARRIVING and self.value(CONF_PERSON) not in INVALID | {"home"} and self._phone_absent():
            self.transition(PersonState.AWAY, "arrival timeout without home evidence")

    def _arrival_home(self):
        if self.state == PersonState.ARRIVING and self.value(CONF_PERSON) == "home":
            self.transition(PersonState.HOME, "arrival timeout with home location")

    def transition(self, target, reason, force=False, attachment_sync=False):
        previous = self.state
        if (self.attached_profile and not attachment_sync) or not can_transition(previous, target, force):
            _DEBUG.debug("Blocked %s: %s to %s (%s)", self.profile, previous.name, target.name, reason)
            return False
        if previous == target:
            return True
        if target in (PersonState.PREPARING_SLEEP, PersonState.SLEEPING):
            self._begin_sleep_session()
        elif previous in SLEEP_STATES and target not in SLEEP_STATES:
            self._end_sleep_session()
        self.state = target
        self.state_started_at = dt_util.utcnow()
        if target in (PersonState.AWAY, PersonState.DRIVING) and previous in (
            PersonState.HOME, PersonState.AWAKE, PersonState.PREPARING_LEAVE,
        ):
            self.last_left_home = self.state_started_at.isoformat()
        self._cancel_timers()
        self._start_state_timers()
        self._save()
        _DEBUG.debug("Transition %s: %s to %s (%s)", self.profile, previous.name, target.name, reason)
        self.hass.bus.async_fire(EVENT_TRANSITION, {
            "person": self.person, "profile": self.profile, "previous": int(previous), "current": int(target),
            "previous_state": previous.name.lower(), "state": target.name.lower(), "reason": reason,
            "sleep_location": self.sleep_location, "is_nap": self.sleep_session_nap,
        })
        if legacy_id := self.config.get(CONF_LEGACY_ID):
            self.hass.bus.async_fire("personstate_changed", {
                "person": legacy_id, "previous": int(previous), "current": int(target),
            })
        self._notify()
        if self.person:
            self.sync_attachments()
        return True

    @callback
    def _changed(self, event):
        entity, old, new = (event.data[key] for key in ("entity_id", "old_state", "new_state"))
        _VERBOSE.debug("Input %s: %s: %s -> %s", self.profile, entity,
                       old.state if old else None, new.state if new else None)
        if entity in (self.config.get(CONF_PRESENCE), self.config.get(CONF_PHONE_PING),
                      self.config.get(CONF_PHONE_TRACKER), self.config.get(CONF_WIFI)):
            self._update_presence()
        if entity == self.config.get(CONF_ALARM):
            self._schedule_smart_wake()
        if self.state == PersonState.INITIALIZING:
            if self._initialize():
                self._start_state_timers()
                if self.person:
                    self.sync_attachments()
            self._notify()
            return
        if new and old and old.state not in INVALID and new.state not in INVALID and old.state != new.state:
            if entity == self.person:
                self._location_changed(old.state, new.state)
            elif entity == self.config.get(CONF_DRIVING):
                self._driving_changed(new.state)
            elif not new.attributes.get("restored", False):
                if entity in (self.config.get(CONF_SLEEP), self.config.get(CONF_WAKE), self.config.get(CONF_PHASE)):
                    self._sleep_event(entity, new.attributes.get("event_type"))
                elif entity == self.config.get(CONF_PHONE_CALL) and old.state in ("idle", "ringing", "offhook") and self.call_state:
                    self.hass.bus.async_fire(EVENT_CALL, {
                        "person": self.person, "profile": self.profile, "previous": old.state,
                        "state": new.state, "active": new.state != "idle", "location": self.value(CONF_PERSON),
                    })
        self._notify()

    def _location_changed(self, old, new):
        nearby = self.config.get(CONF_NEARBY)
        if new in {"home", nearby} and old != "home" and new != old:
            self.transition(PersonState.ARRIVING, "entered home or nearby zone")
        elif old == "home" and new != "home" and self._phone_absent():
            if self.state == PersonState.ARRIVING:
                self._later("left_home", 120, self._left_home)
            else:
                self.transition(PersonState.AWAY, "left home zone")
        elif nearby and old == nearby and new == "not_home" and self.state == PersonState.ARRIVING:
            self._later("left_nearby", 60, self._left_nearby)

    def _left_home(self):
        if self.state == PersonState.ARRIVING and self.value(CONF_PERSON) not in INVALID | {"home"} and self._phone_absent():
            self.transition(PersonState.AWAY, "left home during arrival")

    def _left_nearby(self):
        if self.state == PersonState.ARRIVING and self.value(CONF_PERSON) == "not_home" and self._phone_absent():
            self.transition(PersonState.AWAY, "left nearby zone")

    def _presence_changed(self, value):
        if self.state == PersonState.ARRIVING:
            if value == "on":
                self._later("phone_arrival", 300, self._phone_home)
            else:
                self._cancel("phone_arrival")
        wifi_available = not self.config.get(CONF_WIFI) or self.value(CONF_WIFI) not in INVALID
        if value == "off" and wifi_available and self.value(CONF_PERSON) not in INVALID | {"home"}:
            self.transition(PersonState.AWAY, "phone disconnected outside home")

    def _driving_changed(self, value):
        if self.state == PersonState.SLEEPING:
            return
        if value == "on":
            self.transition(PersonState.DRIVING, "driving sensor connected")
        elif value == "off":
            target = PersonState.ARRIVING if self.config.get(CONF_NEARBY) and self.value(CONF_PERSON) == self.config[CONF_NEARBY] else PersonState.AWAY
            self.transition(target, "driving sensor disconnected")

    def _sleep_notice(self, event_type, source):
        self.hass.bus.async_fire(EVENT_SLEEP, {
            "person": self.person, "profile": self.profile, "source": source, "event_type": event_type,
            "state": self.state.name.lower(), "location": self.value(CONF_PERSON),
            "sleep_location": self.sleep_location, "sleep_phase": self.sleep_phase,
            "session_active": self.sleep_session_active, "is_nap": self.sleep_session_nap,
        })

    def _sleep_event(self, entity, event_type):
        if not isinstance(event_type, str) or not event_type:
            return
        if self.attached_profile:
            _DEBUG.debug("Ignoring independent sleep input for attached profile %s", self.profile)
            return
        location = self.value(CONF_PERSON)
        if entity == self.config.get(CONF_PHASE):
            self.sleep_phase = event_type if self.state in (PersonState.HOME, PersonState.PREPARING_SLEEP, PersonState.SLEEPING) else f"AWAKE_{event_type}"
            self._save()
            if self.state in (PersonState.HOME, PersonState.PREPARING_SLEEP):
                self.transition(PersonState.SLEEPING, "sleep phase detected")
        elif entity == self.config.get(CONF_SLEEP) and event_type == "stopped":
            self.sleep_phase = None
            self._end_sleep_session()
            self._save()
            if self.state in (PersonState.SLEEPING, PersonState.WAKING):
                self.transition(PersonState.AWAKE, "sleep tracking stopped")
        elif entity == self.config.get(CONF_SLEEP) and event_type == "started":
            self._begin_sleep_session()
            if not self.person or location not in INVALID | {"not_home"}:
                self.transition(PersonState.SLEEPING, "sleep tracking started")
        elif entity == self.config.get(CONF_WAKE) and event_type == "smart_period" and self.state == PersonState.SLEEPING:
            self.transition(PersonState.WAKING, "smart wake event")
        self._sleep_notice(event_type, entity)
