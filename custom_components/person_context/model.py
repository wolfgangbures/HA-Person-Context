"""Portable person-state rules, independent of Home Assistant."""

from enum import IntEnum


class PersonState(IntEnum):
    INITIALIZING = 0
    DRIVING = 1
    AWAY = 2
    HOME = 3
    PREPARING_SLEEP = 4
    SLEEPING = 5
    WAKING = 6
    AWAKE = 7
    ARRIVING = 8
    PREPARING_LEAVE = 9


ALLOWED = {
    PersonState.DRIVING: {PersonState.AWAY, PersonState.HOME, PersonState.AWAKE, PersonState.ARRIVING, PersonState.PREPARING_LEAVE},
    PersonState.AWAY: {PersonState.DRIVING, PersonState.HOME, PersonState.AWAKE, PersonState.ARRIVING, PersonState.PREPARING_LEAVE},
    PersonState.HOME: {PersonState.AWAY, PersonState.DRIVING, PersonState.AWAKE, PersonState.ARRIVING, PersonState.SLEEPING, PersonState.PREPARING_LEAVE},
    PersonState.PREPARING_SLEEP: {PersonState.HOME, PersonState.AWAKE},
    PersonState.SLEEPING: {PersonState.HOME, PersonState.PREPARING_SLEEP, PersonState.AWAKE, PersonState.WAKING},
    PersonState.WAKING: {PersonState.SLEEPING},
    PersonState.AWAKE: {PersonState.SLEEPING, PersonState.WAKING},
    PersonState.ARRIVING: {PersonState.DRIVING, PersonState.AWAY},
    PersonState.PREPARING_LEAVE: {PersonState.HOME, PersonState.AWAKE},
}


def can_transition(previous: PersonState, target: PersonState, force: bool = False) -> bool:
    """Return whether a change is permitted; a no-op is always permitted."""
    return previous == target or (target != PersonState.INITIALIZING and (force or previous in ALLOWED[target]))
