# Person Context: Home

Standalone Home Assistant integration for **person lifecycle logic**: arriving
home, being home or away, driving, preparing to leave, going to bed, sleeping,
napping, and waking up. One config entry named **Home** owns a `persons` array;
each profile has independent state, inputs, entities, timers, and persistence.

**Room inference and the AI room tracker are not part of this integration.**
Sleeping location is an explicit setting, not a room guess.

The integration reads existing Home Assistant entities and publishes properties
and events. It does not operate lights, speakers, phones, locks, or alarms, nor
does it modify or install itself into the running Home Assistant deployment.
Existing household automations remain responsible for their actions.

## Configure a test installation

The `v0.1.0b1` version is a beta intended for testing, not production use.
For a test installation, add `https://github.com/wolfgangbures/HA-Person-Context`
as a custom integration repository in HACS and download **Person Context**.
Alternatively, copy `custom_components/person_context` into the test
installation's `config/custom_components/person_context`.

Restart Home Assistant and add **Person Context** in Settings > Devices &
services:

1. Configure the Home defaults below.
2. Use **Add a person** for each HA person or named manual profile.
3. Use **Finish and save Home** to save the complete array.

Only one Home entry is allowed. Use its **Reconfigure** menu to edit defaults,
add, edit, or remove people. Cancelling leaves the saved configuration unchanged.
At least one person is required. Profile identifiers remain stable when their
names or source entities are edited; removing a profile deletes its stored state
and entities on the next successful reload. Removing Home deletes all its
profile storage.

This is a breaking change from the unpublished per-person-entry prototype.
Remove those old entries in a test instance and create Home afresh. Prototype
entity IDs and saved data are not automatically migrated. Nothing needs to be
changed in the production HA configuration at this stage.

### Home defaults and per-person overrides

All four lifecycle durations are **minutes**, including fractional minutes.
Each can be overridden on a person; remove an override to inherit Home's value.

| Parameter | Default | Meaning |
|---|---:|---|
| `nap_length` | 120 | Maximum interval between session start and next alarm that classifies the session as a nap. |
| `smart_wake_period` | 30 | Start Waking this many minutes before the selected next alarm, if currently Sleeping. Zero disables this alarm-based timer; Sleep as Android wake events still work. |
| `home_wifi_name` | empty | Exact, case-sensitive home SSID. Select the person's Wi-Fi sensor to use it for phone presence. No prefix matching. Empty disables Wi-Fi matching. |
| `awake_home_delay` | 3 | Delay from Awake to Home. |
| `not_leaving` | 45 | Cancel Preparing to Leave and return to Home if no intervening state change occurs within this time. It does not suppress detection of a real departure. |

Durations must be finite and between 0 and 10080 minutes. A zero Awake/Home
delay or Not Leaving timeout evaluates on the next scheduled callback. Zero nap
length means no future alarm qualifies as a nap.

Nap length is a **classification threshold**, not a command to set or ring an
alarm and not a timer that forcibly wakes someone. It is evaluated once per
session, at going-to-bed or sleep-tracking start. A future alarm exactly at the
threshold qualifies; a later or past alarm does not. Missing or invalid alarm
data leaves nap classification unknown. Classification is retained after waking
until the next session so consumer automations can choose appropriate behavior.

The smart-wake timer uses the selected next-alarm sensor (an ISO timestamp with
timezone or Unix seconds). Alarm changes reschedule it; an unavailable alarm
cancels it. If already inside the configured window, waking is evaluated on the
next callback. It only changes a Sleeping profile to Waking and does not end the
session. A subsequent Sleep as Android `smart_period` event cannot duplicate the
state transition.

### Person inputs

Select an existing `person.*` entity, or supply a name for a manual guest/pet
profile. Duplicate HA people and duplicate legacy event IDs are rejected.
All inputs below are optional:

| Input | Purpose |
|---|---|
| `phone_presence`, `phone_ping` | Existing phone-home and ping binary sensors. |
| `phone_tracker` | Phone device tracker; `home` means present. |
| `wifi_sensor` | Mobile Companion Wi-Fi SSID sensor. |
| `presence_off_delay` | Phone-presence off debounce, **seconds**, default 10, range 0-600. |
| `driving_sensor` | Driving / Android Auto binary sensor. |
| `sleep_tracking` | Sleep as Android tracking event entity (`started` / `stopped`). |
| `smart_wake` | Sleep as Android wake event entity (`smart_period`). |
| `sleep_phase` | Sleep as Android phase event entity. |
| `next_alarm` | Next-alarm timestamp sensor for nap classification and smart waking. |
| `sleep_location` | Default sleeping location, such as Bedroom or Sofa. |
| `sleep_room` | Optional existing sleeping-location helper/sensor; overrides the default. |
| `nearby_zone` | Exact state reported by the person entity for the nearby zone, not its entity ID. |
| `phone_call_state` | Existing sensor with `idle`, `ringing`, or `offhook`. |
| `include_in_household` | Whether the profile contributes to household summaries; default true. |
| `initial_state` | Numeric state helper for one-time initialization only. |
| `legacy_person_id` | Optional legacy event publisher ID; disabled unless configured. |

These are connections to **existing entities**, not direct phone/Sleep as
Android network connections. Their source integrations must be installed.
No credentials, MQTT, AI provider, or external service is required.

Internally, the Home entry is shaped like this (illustrative, not YAML setup):

```yaml
nap_length: 120
smart_wake_period: 30
home_wifi_name: HomeWiFi
awake_home_delay: 3
not_leaving: 45
persons:
  - profile: person.example
    name: Example
    person: person.example
    wifi_sensor: sensor.example_wifi
    sleep_tracking: event.example_sleep_tracking
    smart_wake: event.example_smart_wake
    next_alarm: sensor.example_next_alarm
    sleep_location: Bedroom
    nap_length: 90
  - profile: manual_guest
    name: Guest
    sleep_location: Guest room
```

## Outputs

Each profile is a child device of Home and exposes:

* **State** sensor: the lifecycle state and metadata below.
* **Sleeping location** sensor: the explicit configured/saved location, also
  available while awake.
* **Napping** binary sensor: on during a nap session, off outside a session or
  during a known non-nap session, unknown during an unclassified sleep session.
* **Sleep tracking** binary sensor when a tracking source is configured.
* **Phone home presence** binary sensor when presence inputs are configured.
* **Phone call active** binary sensor when a call-state source is configured.

| Code | State |
|---:|---|
| 0 | initializing |
| 1 | driving |
| 2 | away |
| 3 | home |
| 4 | preparing_sleep |
| 5 | sleeping |
| 6 | waking |
| 7 | awake |
| 8 | arriving |
| 9 | preparing_leave |

State attributes include `state_code`, `state_started_at`, `person`, `profile`,
`location`, `sleep_location`, `sleep_phase`, `sleep_session_active`,
`sleep_session_nap`, `sleep_started_at`, `last_left_home`, effective `settings`,
`attached_to`, `attachment_available`, `phone_call_state`,
`high_accuracy_recommended`, and a shared `household` summary.

`location` is the HA person's zone; `sleep_location` is an explicit sleeping
location. Neither is an inferred room.

### State and sleep rules

* First setup initializes a known home person to Home and another known location
  to Away. Unknown location waits in Initializing. A manual profile initializes
  Away. An optional initial numeric helper is copied once, without events; later
  helper updates are ignored.
* Entering home or the nearby zone requests Arriving. Phone presence confirms
  Home after five minutes, or 30 seconds if already present when arrival starts.
  The ten-minute fallback requires the person entity to be home. After eight
  minutes without home evidence, an absent phone permits returning to Away.
* Leaving home with the phone absent requests Away, delayed two minutes during
  arrival. Leaving the nearby zone during arrival waits one minute. Timers
  recheck evidence. Unknown configured phone data is not assumed absent.
* Phone presence OR-combines configured positive signals. Without a positive,
  all configured signals must be known negative before it becomes off. An
  unavailable source makes it unknown. The off debounce does not delay on or
  unknown. A configured Wi-Fi sensor without a name is only an availability
  guard for departure.
* Android Auto on requests Driving, off requests Arriving in the nearby zone or
  Away otherwise; ignored while Sleeping.
* Use `set_state` for Preparing Sleep or Preparing Leave. Sleep sessions begin
  at Preparing Sleep or Sleeping, or on a fresh tracking-start event.
* Fresh sleep tracking `started` requests Sleeping when allowed; `stopped`
  clears phase, ends the session and requests Awake from Sleeping/Waking.
  `smart_period` requests Waking. A phase event from Home or Preparing Sleep
  requests Sleeping. Away tracking exposes a session without forcing the
  lifecycle out of Away.
* Attribute-only event updates, restored events, and recovery from unknown event
  sources are not replayed. Away phase data is prefixed `AWAKE_`.
* Awake and Preparing Leave use their configurable Home timeouts. State timeout
  elapsed time survives reloads/restarts; overdue timeouts are evaluated after
  setup. Smart-wake scheduling is reconstructed from the current alarm. Phone
  and zone debounce timers restart, rather than counting downtime.
* State validation prevents inappropriate automatic transitions. A repeated
  request for the current state produces no event.

### Events

`person_context_transition` fires once per accepted state change. It includes
`person`, `profile`, numeric `previous` and `current`, string `previous_state`
and `state`, `reason`, `sleep_location`, and `is_nap`.

`person_context_sleep` carries fresh sleep events, including while away, plus
`location_changed` from the sleeping-location action and `smart_period` from
the configured alarm timer. Data includes `person`, `profile`, `source`,
`event_type`, `state`, `location`, `sleep_location`, `sleep_phase`,
`session_active`, and `is_nap`.

`person_context_call_changed` carries fresh recognized call transitions with
`person`, `profile`, `previous`, `state`, `active`, and `location`.
It does not pause music or maintain a household call counter.

Example consumer:

```yaml
triggers:
  - trigger: event
    event_type: person_context_transition
    event_data:
      person: person.example
      state: arriving
```

Legacy `personstate_changed` is opt-in and emits `person`, `previous`, and
`current`. Disable the old publisher before enabling it to prevent duplicate
actions. It does **not** update old numeric helpers.

### Actions

Request a validated transition using exactly one of `person` or `profile`:

```yaml
action: person_context.set_state
data:
  person: person.example
  state: preparing_sleep
  reason: Going to bed
```

Invalid transitions raise errors. `force: true` bypasses state validation, but
cannot choose Initializing or override a linked profile's ownership.

Set a persisted sleeping location:

```yaml
action: person_context.set_sleep_location
data:
  person: person.example
  location: Sofa
```

Omit `location` to clear the saved override and return to the selected source
entity, or to the default if no source is configured. An unavailable configured
source is unknown, not silently replaced by the default.

For manual profiles, use `profile: manual_guest`. A dependent manual profile
can mirror a loaded, initialized HA-person profile:

```yaml
action: person_context.attach
data:
  profile: manual_pet
  attached_to: person.example
```

`person_context.detach` with `profile` stops mirroring and retains the current
state. Attachments persist and cannot form cycles; only manual profiles can
follow HA-person profiles. A missing source makes the dependent state unavailable
and its household occupancy uncertain. Independent state/sleep transitions are
blocked while linked. Sleeping location remains independently configured.

### Household summary

All profiles' State sensors share `household` counts and conditions:
`tracked_count`, `home_count`, `awake_count`, `asleep_count`,
`initializing_count`, `arriving_count`, `unavailable_count`, `anyone_home`,
`everyone_home_asleep`, `asleep_by_room`, and `asleep_room_unknown`.
The historical `asleep_by_room` field means **explicit sleeping locations**.

Home includes Home, Preparing Sleep, Sleeping, Waking, Awake, and Preparing
Leave. Sleeping and Waking count as asleep; Arriving is separate. Unknown
initialization, missing attachment sources, or arrival can make booleans null
rather than a guessed false. Excluded profiles do not contribute.

## Logging and validation

Warnings use `custom_components.person_context`. Enable debugging independently:

```yaml
logger:
  logs:
    custom_components.person_context.debug: debug
    custom_components.person_context.verbose: debug
```

Debug logs report transitions and rejected operations. Verbose logs contain
source state updates and may include Wi-Fi names or locations; enable only when
needed. Treat logs and recorded state as personal data.

Focused tests include isolated real-Home-Assistant setup, singleton configuration,
multiple people, reconfiguration, storage cleanup, lifecycle transitions, exact
SSID matching, nap thresholds, smart-wake rescheduling, and persisted timeouts.
The isolated runtime is Home Assistant 2026.12.2; other releases are unverified.

Existing household actions and legacy consumers still require deliberate
migration and testing before deployment. This integration is not a HomeState
controller and does not implement AI tracking, room inference, cross-site MQTT,
music/volume protection, or phone high-accuracy commands. The optional
`high_accuracy_recommended` attribute is read-only.

The project repository is https://github.com/wolfgangbures/HA-Person-Context.
