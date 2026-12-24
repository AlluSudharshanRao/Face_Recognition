"""Settings people change on the dashboard, and the groups and alert rules that use them.

They are kept in the ``app_settings`` table, so the API and every worker read the same values and a
change applies without a restart. A key that was never changed keeps the value from the environment.

Groups of people are named on the dashboard (table ``person_groups``): Blocked, VIP and Staff to begin
with, and any others. A person can be in several; they follow the first of them in the groups' order,
the most urgent first (Blocked stays first). Each visit falls in the categories of the people in it: a
person's first group, or "known" for a person in no group, plus "unknown" when somebody was not
recognised. The alert rules say, per category, whether the dashboard shows a pop-up, plays a sound,
and whether the alert is sent (to ``NOTIFICATION_CHANNEL``). A visit is alerted when any of its
categories says so. An alert that is not sent is still recorded, as ``suppressed``.

A hidden group raises no alert whatever its rules, and its people are left out of Activity, the
overview and the live view; their visits are still recorded.
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from fr_core.db.models import (
    AppSetting,
    Event,
    Identity,
    IdentityGroup,
    IdentityStatus,
    PersonGroup,
    RecognitionStatus,
)
from fr_core.settings import AppSettings

logger = logging.getLogger("fr_core.live_settings")

BUILT_IN = ("blocked", "vip", "staff")  # the groups there are to begin with
FIRST = "blocked"  # stays the first group, and cannot be deleted
LOOSE = ("known", "unknown")  # the categories of people in no group, and of strangers
RULES = ("popup", "sound", "send")
MAX_GROUPS = 50
NAME_LIMITS = (1, 40)
GROUP_KEY_PATTERN = "^[a-z0-9-]{1,40}$"

# The rules of the groups there are to begin with, and of the categories without a group.
DEFAULT_ALERTS: dict[str, dict[str, bool]] = {
    "blocked": {"popup": True, "sound": True, "send": True},
    "vip": {"popup": True, "sound": False, "send": True},
    "staff": {"popup": False, "sound": False, "send": False},
    "known": {"popup": False, "sound": False, "send": True},
    "unknown": {"popup": False, "sound": False, "send": True},
}

# What can be changed, and within which limits.
MATCH_LIMITS = (0.2, 0.99)
RETENTION_LIMITS = (0, 3650)
KEYS = ("alerts", "match_min_similarity", "frame_retention_days", "unknown_retention_days")
_NUMBERS = ("match_min_similarity", "frame_retention_days", "unknown_retention_days")

CACHE_SECONDS = 5.0
_cache: dict[str, Any] = {"at": float("-inf"), "values": {}}
_cache_lock = threading.Lock()


class InvalidSetting(ValueError):
    """A value outside what is allowed; the message says what is."""


def stored(session: Session) -> dict[str, Any]:
    """The values changed on the dashboard, by key."""
    return {row.key: row.value for row in session.scalars(select(AppSetting).where(AppSetting.key.in_(KEYS)))}


@dataclass(frozen=True)
class Group:
    key: str
    name: str
    position: int
    popup: bool
    sound: bool
    send: bool
    hidden: bool

    def rules(self) -> dict[str, bool]:
        """The rules in force: none for a hidden group."""
        return {rule: (not self.hidden) and bool(getattr(self, rule)) for rule in RULES}

    def as_dict(self) -> dict[str, Any]:
        return {"key": self.key, "name": self.name, "position": self.position, "popup": self.popup,
                "sound": self.sound, "send": self.send, "hidden": self.hidden, "built_in": self.key in BUILT_IN,
                "first": self.key == FIRST}


def _group(row: PersonGroup) -> Group:
    return Group(row.key, row.name, row.position, row.popup, row.sound, row.send, row.hidden)


def groups(session: Session) -> list[Group]:
    """Every group, the most urgent first."""
    return [_group(row) for row in session.scalars(select(PersonGroup).order_by(PersonGroup.position, PersonGroup.key))]


def order(known_groups: list[Group]) -> list[str]:
    """Every category, the most urgent first: a visit is shown as its most urgent one."""
    return [g.key for g in known_groups] + list(LOOSE)


def alert_rules(values: dict[str, Any], known_groups: list[Group]) -> dict[str, dict[str, bool]]:
    """The full rules: each group's, and for the categories without a group the defaults with whatever was changed."""
    changed = values.get("alerts") if isinstance(values.get("alerts"), dict) else {}
    rules = {g.key: g.rules() for g in known_groups}
    for category in LOOSE:
        mine = changed.get(category) if isinstance(changed.get(category), dict) else {}
        rules[category] = {rule: bool(mine.get(rule, value)) for rule, value in DEFAULT_ALERTS[category].items()}
    return rules


def rules_now(session: Session) -> tuple[dict[str, dict[str, bool]], list[str]]:
    """The rules in force and the categories' order, read from the database."""
    known = groups(session)
    return alert_rules(stored(session), known), order(known)


def current(settings: AppSettings, values: dict[str, Any], known_groups: list[Group]) -> dict[str, Any]:
    """Every changeable setting with its value in force."""
    return {
        "alerts": alert_rules(values, known_groups),
        "match_min_similarity": float(values.get("match_min_similarity", settings.match_min_similarity)),
        "frame_retention_days": int(values.get("frame_retention_days", settings.frame_retention_days)),
        "unknown_retention_days": int(values.get("unknown_retention_days", settings.unknown_retention_days)),
    }


def validate(changes: dict[str, Any], group_keys: Iterable[str] | None = None) -> dict[str, Any]:
    """Check changes; return them cleaned. Unknown keys and values out of range are refused.

    Alert rules may be given for the groups (``group_keys``; None: any key a group could have, to check
    before the database is read) and for the categories without a group.
    """
    shaped = re.compile(GROUP_KEY_PATTERN)
    categories = [*group_keys, *LOOSE] if group_keys is not None else None
    clean: dict[str, Any] = {}
    for key, value in changes.items():
        if key not in KEYS:
            raise InvalidSetting(f"{key} cannot be changed here")
        if key == "match_min_similarity":
            low, high = MATCH_LIMITS
            if isinstance(value, bool) or not isinstance(value, int | float) or not low <= value <= high:
                raise InvalidSetting(f"match strictness must be between {low:.0%} and {high:.0%}")
            clean[key] = round(float(value), 4)
        elif key == "frame_retention_days":
            low, high = RETENTION_LIMITS
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise InvalidSetting(f"photos are kept between {low} and {high} days (0 = forever)")
            clean[key] = value
        elif key == "unknown_retention_days":
            low, high = RETENTION_LIMITS
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise InvalidSetting(f"unknown visitors are kept between {low} and {high} days (0 = forever)")
            clean[key] = value
        else:
            if not isinstance(value, dict):
                raise InvalidSetting("alert rules are given for each group, known and unknown")
            if categories is not None and set(value) - set(categories):
                raise InvalidSetting(f"alert rules are given for {', '.join(categories)}")
            if categories is None and any(not isinstance(c, str) or not shaped.match(c) for c in value):
                raise InvalidSetting("alert rules are given for each group by its key, known and unknown")
            for category, rules in value.items():
                if not isinstance(rules, dict) or set(rules) - set(RULES) or not all(
                    isinstance(flag, bool) for flag in rules.values()
                ):
                    raise InvalidSetting(f"each alert rule is {', '.join(RULES)} set to true or false")
            clean[key] = {category: dict(rules) for category, rules in value.items()}
    return clean


def save(session: Session, changes: dict[str, Any], *, actor: str) -> None:
    """Store validated changes. Every process sees them within ``CACHE_SECONDS``.

    The rules of a group are kept with the group; those of the categories without a group as a setting.
    """
    changes = dict(changes)
    if "alerts" in changes:
        alerts = changes.pop("alerts")
        for group in session.scalars(select(PersonGroup).where(PersonGroup.key.in_(list(alerts)))):
            for rule, flag in alerts[group.key].items():
                setattr(group, rule, flag)
            group.updated_by = actor
        loose = {c: alerts[c] for c in LOOSE if c in alerts}
        if loose:
            kept = session.get(AppSetting, "alerts")
            before = kept.value if kept is not None and isinstance(kept.value, dict) else {}
            merged = {c: {**DEFAULT_ALERTS[c], **(before.get(c) or {}), **loose.get(c, {})} for c in LOOSE
                      if c in loose or c in before}
            changes["alerts"] = merged
    for key, value in changes.items():
        row = session.get(AppSetting, key)
        if row is None:
            session.add(AppSetting(key=key, value=value, updated_by=actor))
        else:
            row.value, row.updated_by = value, actor
    session.flush()
    forget()


def clear(session: Session) -> None:
    """Remove every change: the environment's values and the default alert rules apply again.

    Blocked, VIP and Staff get their first rules back; the groups added on the dashboard keep theirs.
    """
    session.query(AppSetting).filter(AppSetting.key.in_(KEYS)).delete(synchronize_session=False)
    for row in session.scalars(select(PersonGroup).where(PersonGroup.key.in_(BUILT_IN))):
        for rule, flag in DEFAULT_ALERTS[row.key].items():
            setattr(row, rule, flag)
    session.flush()
    forget()


def forget() -> None:
    """Read the stored values again at the next use (after a change in this process, and in tests)."""
    with _cache_lock:
        _cache["at"] = float("-inf")


def effective(settings: AppSettings, open_session: Callable[[], AbstractContextManager[Session]]) -> AppSettings:
    """``settings`` with the values changed on the dashboard, read at most every few seconds.

    When the database cannot be read, the last values read are used, or else the environment's:
    cameras keep being served while the database is down.
    """
    now = time.monotonic()
    with _cache_lock:
        fresh = now - _cache["at"] < CACHE_SECONDS
        values = _cache["values"]
    if not fresh:
        try:
            with open_session() as session:
                values = stored(session)
        except Exception:  # noqa: BLE001 - whatever fails, cameras must keep being served
            logger.warning("dashboard settings could not be read; using the last ones", exc_info=True)
        with _cache_lock:
            _cache["at"], _cache["values"] = now, values
    update = {key: values[key] for key in _NUMBERS if key in values}
    return settings.model_copy(update=update) if update else settings


# ---- Groups and the people in them ----

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def clean_name(name: Any) -> str:
    """A group's name, trimmed: 1 to 40 characters, no control characters."""
    if not isinstance(name, str):
        raise InvalidSetting("a group's name is text")
    name = " ".join(name.split())
    low, high = NAME_LIMITS
    if not low <= len(name) <= high or _CONTROL.search(name):
        raise InvalidSetting(f"a group's name is {low} to {high} characters")
    return name


def _name_taken(session: Session, name: str, but: str | None = None) -> bool:
    taken = select(PersonGroup.key).where(func.lower(PersonGroup.name) == name.lower())
    if but is not None:
        taken = taken.where(PersonGroup.key != but)
    return session.scalar(taken) is not None


def _flags(changes: dict[str, Any]) -> dict[str, bool]:
    flags = {}
    for flag in (*RULES, "hidden"):
        if flag in changes:
            if not isinstance(changes[flag], bool):
                raise InvalidSetting(f"{flag} is true or false")
            flags[flag] = changes[flag]
    return flags


def create_group(session: Session, changes: dict[str, Any], *, actor: str) -> Group:
    """A new group, the least urgent: it can be moved up afterwards."""
    if set(changes) - {"name", *RULES, "hidden"}:
        raise InvalidSetting("a group has a name, popup, sound, send and hidden")
    name = clean_name(changes.get("name"))
    flags = _flags(changes)
    count, last = session.execute(select(func.count(), func.max(PersonGroup.position))).one()
    if count >= MAX_GROUPS:
        raise InvalidSetting(f"there can be at most {MAX_GROUPS} groups")
    if _name_taken(session, name):
        raise InvalidSetting(f"there is a group called {name} already")
    row = PersonGroup(key="g-" + secrets.token_hex(5), name=name, position=(last or 0) + 1, updated_by=actor,
                      **{flag: flags.get(flag, False) for flag in (*RULES, "hidden")})
    session.add(row)
    session.flush()
    return _group(row)


def update_group(session: Session, key: str, changes: dict[str, Any], *, actor: str) -> Group:
    """Rename a group, change its rules or hide it, or move it: ``position`` 1 is just after Blocked."""
    if set(changes) - {"name", *RULES, "hidden", "position"}:
        raise InvalidSetting("a group has a name, popup, sound, send, hidden and position")
    row = session.get(PersonGroup, key)
    if row is None:
        raise LookupError(key)
    if "name" in changes:
        name = clean_name(changes["name"])
        if _name_taken(session, name, but=key):
            raise InvalidSetting(f"there is a group called {name} already")
        row.name = name
    flags = _flags(changes)
    if key == FIRST and flags.get("hidden"):
        raise InvalidSetting("the Blocked group cannot be hidden")
    for flag, value in flags.items():
        setattr(row, flag, value)
    if "position" in changes:
        position = changes["position"]
        if key == FIRST:
            raise InvalidSetting("Blocked stays the first group")
        if isinstance(position, bool) or not isinstance(position, int) or position < 1:
            raise InvalidSetting("a group's position is 1 or more: Blocked stays first")
        rows = [r for r in session.scalars(select(PersonGroup).order_by(PersonGroup.position, PersonGroup.key))
                if r.key != key]
        rows.insert(min(position, len(rows)), row)
        for index, each in enumerate(rows):
            each.position = index
    row.updated_by = actor
    session.flush()
    return _group(row)


def delete_group(session: Session, key: str) -> None:
    """Its people are left in their other groups, or in none."""
    if key == FIRST:
        raise InvalidSetting("the Blocked group cannot be deleted")
    row = session.get(PersonGroup, key)
    if row is None:
        raise LookupError(key)
    session.execute(delete(IdentityGroup).where(IdentityGroup.group_key == key))
    session.delete(row)
    session.flush()
    for index, each in enumerate(session.scalars(select(PersonGroup).order_by(PersonGroup.position, PersonGroup.key))):
        each.position = index
    session.flush()


def members(session: Session) -> dict[str, int]:
    """How many people each group has."""
    counted = (
        select(IdentityGroup.group_key, func.count())
        .join(Identity, Identity.id == IdentityGroup.identity_id)
        .where(Identity.status == IdentityStatus.ACTIVE)
        .group_by(IdentityGroup.group_key)
    )
    return {key: count for key, count in session.execute(counted)}


def groups_of(session: Session, identity_ids: Iterable[str | uuid.UUID]) -> dict[str, list[str]]:
    """The groups of each person, by identity id as text, the most urgent first (empty: in no group)."""
    ids = {uuid.UUID(str(i)) for i in identity_ids if i}
    if not ids:
        return {}
    found: dict[str, list[str]] = {str(i): [] for i in ids}
    rows = session.execute(
        select(IdentityGroup.identity_id, IdentityGroup.group_key)
        .join(PersonGroup, PersonGroup.key == IdentityGroup.group_key)
        .where(IdentityGroup.identity_id.in_(ids))
        .order_by(PersonGroup.position, PersonGroup.key)
    )
    for identity_id, key in rows:
        found[str(identity_id)].append(key)
    return found


def set_groups(session: Session, identity_id: uuid.UUID, keys: Iterable[str]) -> list[str]:
    """Put somebody in exactly these groups (none: in no group). Returns them, the most urgent first."""
    wanted = list(dict.fromkeys(keys))
    if wanted:
        there = set(session.scalars(select(PersonGroup.key).where(PersonGroup.key.in_(wanted))))
        missing = [key for key in wanted if key not in there]
        if missing:
            raise InvalidSetting(f"there is no group {missing[0]}")
    session.execute(delete(IdentityGroup).where(IdentityGroup.identity_id == identity_id))
    session.add_all(IdentityGroup(identity_id=identity_id, group_key=key) for key in wanted)
    session.flush()
    return groups_of(session, [identity_id])[str(identity_id)]


def add_to_group(session: Session, identity_id: uuid.UUID, key: str) -> None:
    """Somebody's other groups stay."""
    if session.get(PersonGroup, key) is None:
        raise InvalidSetting(f"there is no group {key}")
    # Added twice at the same moment (two people clicking): the second changes nothing instead of failing.
    session.execute(insert(IdentityGroup).values(identity_id=identity_id, group_key=key).on_conflict_do_nothing())
    session.flush()


def remove_from_group(session: Session, identity_id: uuid.UUID, key: str) -> None:
    """Somebody's other groups stay; not being in it already is fine."""
    session.execute(delete(IdentityGroup).where(IdentityGroup.identity_id == identity_id,
                                                IdentityGroup.group_key == key))
    session.flush()


def hidden_people_query() -> Any:
    """The identity ids of people whose first group is hidden, as a query to use in others."""
    first = (
        select(IdentityGroup.identity_id, PersonGroup.hidden)
        .join(PersonGroup, PersonGroup.key == IdentityGroup.group_key)
        .order_by(IdentityGroup.identity_id, PersonGroup.position, PersonGroup.key)
        .distinct(IdentityGroup.identity_id)
        .subquery()
    )
    return select(first.c.identity_id).where(first.c.hidden)


def hidden_people(session: Session) -> set[str]:
    """People whose first group is hidden, by identity id as text."""
    return {str(identity_id) for identity_id in session.scalars(hidden_people_query())}


def people_in(event: Event) -> list[str]:
    """Identity ids named at an event."""
    meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    if isinstance(meta.get("identities"), list):
        return [str(p["identity_id"]) for p in meta["identities"] if isinstance(p, dict) and p.get("identity_id")]
    return [str(event.matched_identity_id)] if event.matched_identity_id else []


def has_strangers(event: Event) -> bool:
    meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    if meta.get("visit_id"):
        return int(meta.get("unknown_track_count") or 0) > 0
    return event.recognition_status == RecognitionStatus.UNKNOWN


def categories(
    people: Iterable[str], memberships: dict[str, list[str]], strangers: bool, urgency: list[str],
) -> list[str]:
    """The categories of a visit, the most urgent first: each person's first group, or "known"."""
    found = {(memberships.get(person) or ["known"])[0] for person in people}
    if strangers:
        found.add("unknown")
    rank = {category: index for index, category in enumerate(urgency)}
    return sorted((c for c in found if c in rank), key=rank.__getitem__)


def decide(found: list[str], rules: dict[str, dict[str, bool]]) -> dict[str, bool]:
    """Whether a visit in these categories gets a pop-up, a sound, and is sent.

    A visit with nobody in it (only unclear faces) is sent as before, without a pop-up.
    """
    if not found:
        return {"popup": False, "sound": False, "send": True}
    return {rule: any(rules.get(category, {}).get(rule, False) for category in found) for rule in RULES}
