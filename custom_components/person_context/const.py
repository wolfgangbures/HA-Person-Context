"""Constants for the Home lifecycle integration."""

DOMAIN = "person_context"
EVENT_TRANSITION = "person_context_transition"
EVENT_SLEEP = "person_context_sleep"
EVENT_CALL = "person_context_call_changed"
SIGNAL_HOUSEHOLD = f"{DOMAIN}_household"
CONF_PERSONS = "persons"
CONF_PROFILE = "profile"
CONF_PERSON = "person"
CONF_NAME = "name"
CONF_INITIAL_STATE = "initial_state"
CONF_LEGACY_ID = "legacy_person_id"
CONF_HOUSEHOLD = "include_in_household"
CONF_PRESENCE = "phone_presence"
CONF_PHONE_TRACKER = "phone_tracker"
CONF_PHONE_PING = "phone_ping"
CONF_PHONE_CALL = "phone_call_state"
CONF_WIFI = "wifi_sensor"
CONF_HOME_SSID = "home_wifi_name"
CONF_PRESENCE_OFF_DELAY = "presence_off_delay"
CONF_DRIVING = "driving_sensor"
CONF_SLEEP = "sleep_tracking"
CONF_WAKE = "smart_wake"
CONF_PHASE = "sleep_phase"
CONF_ALARM = "next_alarm"
CONF_NEARBY = "nearby_zone"
CONF_SLEEP_ROOM = "sleep_room"
CONF_SLEEP_LOCATION = "sleep_location"
CONF_NAP_LENGTH = "nap_length"
CONF_SMART_WAKE = "smart_wake_period"
CONF_AWAKE_DELAY = "awake_home_delay"
CONF_NOT_LEAVING = "not_leaving"
SERVICE_SET_STATE = "set_state"

DEFAULTS = {
    CONF_NAP_LENGTH: 120,
    CONF_SMART_WAKE: 30,
    CONF_AWAKE_DELAY: 3,
    CONF_NOT_LEAVING: 45,
    CONF_HOME_SSID: "",
}
