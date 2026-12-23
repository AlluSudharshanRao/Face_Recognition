"""Settings people change on the dashboard, and the groups and alert rules that use them.

They are kept in the ``app_settings`` table, so the API and every worker read the same values and a
change applies without a restart. A key that was never changed keeps the value from the environment.

People can be in one group: blocked, VIP or staff. Each visit falls in the categories of the people
in it (a person without a group is "known"), plus "unknown" when somebody was not recognised. The
alert rules say, per category, whether the dashboard shows a pop-up, plays a sound, and whether the
alert is sent (to ``NOTIFICATION_CHANNEL``). A visit is alerted when any of its categories says so.
An alert that is not sent is still recorded, as ``suppressed``.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from fr_core.db.models import AppSetting, Event, Identity, RecognitionStatus
from fr_core.settings import AppSettings

logger = logging.getLogger("fr_core.live_settings")

GROUPS = ("blocked", "vip", "staff")
CATEGORIES = (*GROUPS, "known", "unknown")
# The most urgent first: a visit is shown as its most urgent category.
_URGENCY = {name: rank for rank, name in enumerate(CATEGORIES)}
RULES = ("popup", "sound", "send")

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


def alert_rules(values: dict[str, Any]) -> dict[str, dict[str, bool]]:
    """The full rules: the defaults, with whatever was changed."""
    changed = values.get("alerts") if isinstance(values.get("alerts"), dict) else {}
    rules = {}
    for category, default in DEFAULT_ALERTS.items():
        mine = changed.get(category) if isinstance(changed.get(category), dict) else {}
        rules[category] = {rule: bool(mine.get(rule, value)) for rule, value in default.items()}
    return rules


def current(settings: AppSettings, values: dict[str, Any]) -> dict[str, Any]:
    """Every changeable setting with its value in force."""
    return {
        "alerts": alert_rules(values),
        "match_min_similarity": float(values.get("match_min_similarity", settings.match_min_similarity)),
        "frame_retention_days": int(values.get("frame_retention_days", settings.frame_retention_days)),
        "unknown_retention_days": int(values.get("unknown_retention_days", settings.unknown_retention_days)),
    }


def validate(changes: dict[str, Any]) -> dict[str, Any]:
    """Check changes; return them cleaned. Unknown keys and values out of range are refused."""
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
            if not isinstance(value, dict) or set(value) - set(CATEGORIES):
                raise InvalidSetting(f"alert rules are given for {', '.join(CATEGORIES)}")
            for category, rules in value.items():
                if not isinstance(rules, dict) or set(rules) - set(RULES) or not all(
                    isinstance(flag, bool) for flag in rules.values()
                ):
                    raise InvalidSetting(f"each alert rule is {', '.join(RULES)} set to true or false")
            clean[key] = alert_rules({"alerts": value})
    return clean


def save(session: Session, changes: dict[str, Any], *, actor: str) -> None:
    """Store validated changes. Every process sees them within ``CACHE_SECONDS``."""
    for key, value in changes.items():
        row = session.get(AppSetting, key)
        if row is None:
            session.add(AppSetting(key=key, value=value, updated_by=actor))
        else:
            row.value, row.updated_by = value, actor
    session.flush()
    forget()


def clear(session: Session) -> None:
    """Remove every change: the environment's values and the default alert rules apply again."""
    session.query(AppSetting).filter(AppSetting.key.in_(KEYS)).delete(synchronize_session=False)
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


def group_of(identity: Identity) -> str | None:
    meta = identity.metadata_json if isinstance(identity.metadata_json, dict) else {}
    return meta.get("group") if meta.get("group") in GROUPS else None


def set_group(identity: Identity, group: str | None) -> None:
    if group is not None and group not in GROUPS:
        raise InvalidSetting(f"the group is one of {', '.join(GROUPS)}, or none")
    meta = dict(identity.metadata_json) if isinstance(identity.metadata_json, dict) else {}
    if group is None:
        meta.pop("group", None)
    else:
        meta["group"] = group
    identity.metadata_json = meta or None


def groups_of(session: Session, identity_ids: Iterable[str | uuid.UUID]) -> dict[str, str | None]:
    """The current group of each person, by identity id as text."""
    ids = {uuid.UUID(str(i)) for i in identity_ids if i}
    if not ids:
        return {}
    rows = session.execute(select(Identity.id, Identity.metadata_json).where(Identity.id.in_(ids))).all()
    found: dict[str, str | None] = {}
    for identity_id, meta in rows:
        group = meta.get("group") if isinstance(meta, dict) else None
        found[str(identity_id)] = group if group in GROUPS else None
    return found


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


def categories(people: Iterable[str], groups: dict[str, str | None], strangers: bool) -> list[str]:
    """The categories of a visit, the most urgent first."""
    found = {groups.get(person) or "known" for person in people}
    if strangers:
        found.add("unknown")
    return sorted(found, key=_URGENCY.__getitem__)


def decide(found: list[str], rules: dict[str, dict[str, bool]]) -> dict[str, bool]:
    """Whether a visit in these categories gets a pop-up, a sound, and is sent.

    A visit with nobody in it (only unclear faces) is sent as before, without a pop-up.
    """
    if not found:
        return {"popup": False, "sound": False, "send": True}
    return {rule: any(rules[category][rule] for category in found) for rule in RULES}
