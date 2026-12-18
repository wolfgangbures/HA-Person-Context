"""Derived household occupancy based on explicitly included profiles."""

from .const import CONF_HOUSEHOLD
from .model import PersonState

ASLEEP = {PersonState.SLEEPING, PersonState.WAKING}
ACTIVE = {
    PersonState.HOME, PersonState.PREPARING_SLEEP,
    PersonState.AWAKE, PersonState.PREPARING_LEAVE,
}


def household_summary(contexts, unavailable_count=0):
    """Return counts and tri-state household conditions."""
    profiles = [context for context in contexts if context.config.get(CONF_HOUSEHOLD, True)]
    asleep = [context for context in profiles if getattr(context, "attachment_available", True) and context.state in ASLEEP]
    awake_count = sum(getattr(context, "attachment_available", True) and context.state in ACTIVE for context in profiles)
    unknown_count = sum(not getattr(context, "attachment_available", True) or context.state == PersonState.INITIALIZING for context in profiles)
    arriving_count = sum(getattr(context, "attachment_available", True) and context.state == PersonState.ARRIVING for context in profiles)
    home_count = len(asleep) + awake_count
    by_room = {}
    unknown_room = 0
    for context in asleep:
        if room := context.sleep_location:
            by_room[room] = by_room.get(room, 0) + 1
        else:
            unknown_room += 1
    anyone_home = True if home_count else None if unknown_count or arriving_count or unavailable_count or not profiles else False
    everyone_asleep = (
        False if awake_count else
        None if unknown_count or arriving_count or unavailable_count or not profiles else
        bool(asleep)
    )
    return {
        "tracked_count": len(profiles),
        "home_count": home_count,
        "asleep_count": len(asleep),
        "awake_count": awake_count,
        "initializing_count": unknown_count,
        "unavailable_count": unavailable_count,
        "arriving_count": arriving_count,
        "anyone_home": anyone_home,
        "everyone_home_asleep": everyone_asleep,
        "asleep_by_room": by_room,
        "asleep_room_unknown": unknown_room,
    }
