"""What the dashboard reads from the history: events, who was in them, counts, and corrections.

A visit can name several people (``metadata_json.identities``); a single photo names at most one
(``matched_identity_id``). A person marked "not this person" on an event no longer counts as
seen there, but the event keeps showing the correction.
"""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from fr_core import live_settings
from fr_core.db.models import (
    Event,
    EventPerson,
    EventThing,
    Feedback,
    FeedbackType,
    Identity,
    IdentityGroup,
    IdentityStatus,
    Notification,
    RecognitionStatus,
)
from fr_core.detection.kinds import BY_KEY, CATEGORIES, CATEGORY_NAMES, shown, sort_key
from fr_core.visit.aggregate import thing_times, times_of_track

ACTOR = "dashboard"
# Cells starting with these are run as formulas by spreadsheet programs.
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


@dataclass(frozen=True)
class Filters:
    identity_id: uuid.UUID | None = None
    camera: str | None = None
    who: str = "all"  # all, known or strangers
    since: datetime | None = None
    until: datetime | None = None
    include_ignored: bool = True
    group: str | None = None  # a group's key: visits of somebody now in that group
    include_hidden: bool = False  # visits of nobody but people of hidden groups too
    source: str | None = None  # one of SOURCES: where the visits come from
    thing: str | None = None  # visits with things: "any", a category ("animal") or a kind ("dog")


SOURCES = ("camera", "photo", "video", "live")


def aware(moment: datetime | None) -> datetime | None:
    """Times without a zone are taken as UTC."""
    if moment is None or moment.tzinfo is not None:
        return moment
    return moment.replace(tzinfo=UTC)


def _with_strangers() -> Any:
    return or_(
        Event.recognition_status == RecognitionStatus.UNKNOWN,
        func.coalesce(Event.metadata_json["unknown_track_count"].as_integer(), 0) > 0,
    )


def _conditions(filters: Filters) -> list[Any]:
    where: list[Any] = []
    if filters.identity_id is not None:
        where.append(Event.id.in_(select(EventPerson.event_id).where(EventPerson.identity_id == filters.identity_id)))
    if filters.camera:
        where.append(Event.camera_name == filters.camera)
    if filters.source is not None:
        where.append(_from_source(filters.source))
    if filters.who == "known":
        where.append(Event.recognition_status == RecognitionStatus.MATCHED)
    elif filters.who == "strangers":
        where.append(_with_strangers())
    if filters.thing is not None:
        where.append(_with_thing(filters.thing))
    if filters.since is not None:
        where.append(Event.observed_at >= aware(filters.since))
    if filters.until is not None:
        where.append(Event.observed_at < aware(filters.until))
    if filters.group is not None:
        member = (
            select(EventPerson.event_id)
            .join(IdentityGroup, IdentityGroup.identity_id == EventPerson.identity_id)
            .where(EventPerson.event_id == Event.id, IdentityGroup.group_key == filters.group)
            .correlate(Event)
        )
        where.append(member.exists())
    if not filters.include_hidden and filters.group is None and filters.identity_id is None:
        # Left out: visits of nobody but people whose first group is hidden. Asked for by person or group, shown.
        visible = (
            select(EventPerson.event_id)
            .where(EventPerson.event_id == Event.id, EventPerson.identity_id.not_in(live_settings.hidden_people_query()))
            .correlate(Event)
        )
        anybody = select(EventPerson.event_id).where(EventPerson.event_id == Event.id).correlate(Event)
        where.append(or_(_with_strangers(), visible.exists(), ~anybody.exists()))
    if not filters.include_ignored:
        where.append(~select(Feedback.id).where(
            Feedback.event_id == Event.id, Feedback.feedback_type == FeedbackType.IGNORE,
        ).exists())
    return where


def thing_choice(value: str) -> bool:
    """Whether ``value`` can be asked for: "any", a category or a kind the detector knows."""
    return value == "any" or value in CATEGORIES or value in BY_KEY


def _with_thing(value: str) -> Any:
    """Events with things in them, from the rows the database keeps (migration 0015)."""
    rows = select(EventThing.event_id).where(EventThing.event_id == Event.id).correlate(Event)
    if value in CATEGORIES:
        rows = rows.where(EventThing.category == value)
    elif value != "any":
        rows = rows.where(EventThing.kind == value)
    return rows.exists()


def things_seen(session: Session) -> list[dict[str, Any]]:
    """Each kind of thing seen so far, in how many visits, by category: for Activity's filter."""
    counts = session.execute(
        select(EventThing.kind, EventThing.category, func.count()).group_by(EventThing.kind, EventThing.category)
    ).all()
    found = [shown({"kind": kind, "category": category}) | {"visits": int(visits)} for kind, category, visits in counts]
    return sorted(found, key=lambda row: sort_key(row["kind"]))


def thing_categories() -> list[dict[str, str]]:
    return [{"category": key, "name": CATEGORY_NAMES[key]} for key in CATEGORIES]


def _from_source(source: str) -> Any:
    """As source_of, as a condition on events."""
    visit_id = Event.metadata_json["visit_id"].astext
    checked_photo = or_(visit_id.is_(None), visit_id == "", visit_id.startswith(PHOTO_VISIT_PREFIX, autoescape=True))
    if source == "live":
        return Event.device_id == LIVE_DEVICE
    if source == "photo":
        return and_(Event.device_id == DASHBOARD_DEVICE, checked_photo)
    if source == "video":
        return and_(Event.device_id == DASHBOARD_DEVICE, ~checked_photo)
    if source == "camera":
        return Event.device_id.not_in([DASHBOARD_DEVICE, LIVE_DEVICE])
    raise ValueError(f"unknown source {source!r}")


def event_ids(filters: Filters) -> Any:
    """The events Activity shows with these filters, as a query of their ids."""
    return select(Event.id).where(*_conditions(filters))


def _corrections(session: Session, event_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    found: dict[uuid.UUID, dict[str, Any]] = {}
    if not event_ids:
        return found
    rows = session.execute(
        select(Feedback.event_id, Feedback.identity_id, Feedback.feedback_type).where(
            Feedback.event_id.in_(event_ids), Feedback.actor == ACTOR,
            Feedback.feedback_type.in_([FeedbackType.REJECT_MATCH, FeedbackType.IGNORE]),
        )
    ).all()
    for event_id, identity_id, kind in rows:
        entry = found.setdefault(event_id, {"rejected": set(), "ignored": False})
        if kind == FeedbackType.IGNORE:
            entry["ignored"] = True
        elif identity_id is not None:
            entry["rejected"].add(str(identity_id))
    return found


def _people(event: Event, name: str | None, rejected: set[str]) -> list[dict[str, Any]]:
    meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    people = []
    if isinstance(meta.get("identities"), list):
        for person in meta["identities"]:
            if isinstance(person, dict) and person.get("identity_id"):
                people.append({
                    "identity_id": str(person["identity_id"]),
                    "display_name": person.get("display_name"),
                    "similarity": person.get("max_similarity", person.get("similarity")),
                    "named": bool(person.get("named")),  # named on the dashboard after the visit
                })
    elif event.matched_identity_id is not None:
        people.append({
            "identity_id": str(event.matched_identity_id),
            "display_name": name,
            "similarity": float(event.confidence) if event.confidence is not None else None,
        })
    for person in people:
        person["rejected"] = person["identity_id"] in rejected
    return people


def _things(meta: dict[str, Any]) -> list[dict[str, Any]]:
    """The kinds in an event, animals first: a tag each, such as "dog ×2"."""
    things = [t for t in meta.get("things") or [] if isinstance(t, dict) and t.get("kind")]
    return [shown({"kind": t["kind"], "category": t.get("category"), "most_at_once": int(t.get("most_at_once") or 1)})
            for t in sorted(things, key=lambda t: sort_key(str(t["kind"])))]


def _strangers(event: Event) -> int:
    meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    if meta.get("visit_id"):
        return int(meta.get("unknown_track_count") or 0)
    return 1 if event.recognition_status == RecognitionStatus.UNKNOWN else 0


# Where the dashboard's own visits come from: its Check a photo and Check a video, and its live view.
DASHBOARD_DEVICE = "dashboard"
LIVE_DEVICE = "dashboard-live"
PHOTO_VISIT_PREFIX = "photo-"


def source_of(event: Event, meta: dict[str, Any]) -> str:
    """camera, photo (Check a photo), video (Check a video) or live (the live view, recorded)."""
    if event.device_id == LIVE_DEVICE:
        return "live"
    if event.device_id == DASHBOARD_DEVICE:
        visit_id = str(meta.get("visit_id") or "")
        return "video" if visit_id and not visit_id.startswith(PHOTO_VISIT_PREFIX) else "photo"
    return "camera"


def _row(event: Event, name: str | None, correction: dict[str, Any] | None) -> dict[str, Any]:
    meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    rejected = (correction or {}).get("rejected", set())
    return {
        "event_id": str(event.id),
        "observed_at": event.observed_at.isoformat(),
        "device_id": event.device_id,
        "camera_name": event.camera_name,
        "kind": "visit" if meta.get("visit_id") else "photo",
        "source": source_of(event, meta),
        "recognition_status": event.recognition_status.value,
        "people": _people(event, name, rejected),
        "strangers": _strangers(event),
        "unclear": int(meta.get("unclear_face_sightings") or 0),
        "possible": [p.get("display_name") for p in meta.get("possible_identities") or [] if isinstance(p, dict)],
        "summary": meta.get("summary"),
        "things": _things(meta),
        "has_photo": bool(event.raw_s3_key),
        "ignored": bool((correction or {}).get("ignored")),
        # Kept for the older table: the first person, or None.
        "display_name": name,
        "confidence": float(event.confidence) if event.confidence is not None else None,
    }


def list_events(session: Session, filters: Filters, *, limit: int, offset: int = 0) -> list[dict[str, Any]]:
    rows = session.execute(
        select(Event, Identity.display_name)
        .outerjoin(Identity, Identity.id == Event.matched_identity_id)
        .where(*_conditions(filters))
        .order_by(Event.observed_at.desc(), Event.created_at.desc(), Event.id)
        .offset(offset)
        .limit(limit)
    ).all()
    corrections = _corrections(session, [event.id for event, _ in rows])
    return with_groups(session, [_row(event, name, corrections.get(event.id)) for event, name in rows])


def with_groups(session: Session, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add each person's current groups (the most urgent first) to the rows, and ``group``: the first, or None."""
    groups = live_settings.groups_of(session, {p["identity_id"] for row in rows for p in row["people"]})
    for row in rows:
        for person in row["people"]:
            person["groups"] = groups.get(person["identity_id"]) or []
            person["group"] = (person["groups"] or [None])[0]
    return rows


def get_event(session: Session, event_id: uuid.UUID) -> tuple[Event, dict[str, Any]] | None:
    row = session.execute(
        select(Event, Identity.display_name)
        .outerjoin(Identity, Identity.id == Event.matched_identity_id)
        .where(Event.id == event_id)
    ).first()
    if row is None:
        return None
    event, name = row
    found = with_groups(session, [_row(event, name, _corrections(session, [event.id]).get(event.id))])[0]
    meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    return event, {**found, "seen": seen_in_visit(event), "things_seen": thing_times(meta) if meta.get("visit_id") else []}


def seen_in_visit(event: Event) -> list[dict[str, Any]]:
    """When each person of a visit was on screen, first seen first; empty for a photo, or a visit from before."""
    meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    if not meta.get("visit_id"):
        return []
    tracks = [t.get("track_id") for t in meta.get("tracks") or [] if isinstance(t, dict)]
    seen = [times for track_id in tracks if (times := times_of_track(meta, track_id)) is not None]
    return sorted(seen, key=lambda times: times["first_ms"])


# Each name once, from the index: one step a camera instead of reading every event.
_CAMERAS = text("""
WITH RECURSIVE names AS (
    SELECT min(camera_name) AS name FROM events
    UNION ALL
    SELECT (SELECT min(camera_name) FROM events WHERE camera_name > names.name) FROM names WHERE names.name IS NOT NULL
)
SELECT name FROM names WHERE name IS NOT NULL
""")


def cameras(session: Session) -> list[str]:
    return list(session.scalars(_CAMERAS))


# Counted in the database, by the same rules as ``_row``: a visit counts once, as a visit with strangers if
# anybody unknown was in it, or else as a visit of known people if somebody not marked "not this person" was.
_COUNTS = text("""
WITH e AS (
    -- The summary the database keeps of each event (migration 20261223_0010): about 60 bytes, not the event.
    SELECT event_id AS id, observed_at, strangers, named
    FROM event_summary WHERE observed_at >= :since AND observed_at < :until
        -- Not counted: visits of nobody but people of hidden groups.
        AND NOT (strangers = 0 AND cardinality(named) > 0 AND named <@ CAST(:hidden AS text[]))
), named AS (
    SELECT e.id, p.pid
    FROM e CROSS JOIN LATERAL unnest(e.named) AS p(pid)
    WHERE p.pid <> ALL(CAST(:hidden AS text[])) AND NOT EXISTS (
        SELECT 1 FROM feedback f
        WHERE f.event_id = e.id AND f.actor = :actor AND f.feedback_type = 'reject_match' AND f.identity_id::text = p.pid
    )
), known AS (
    SELECT DISTINCT id FROM named
), per AS (
    -- A join, not EXISTS for each event: that would read all of "named" once an event.
    SELECT e.id,
           least(:hours - 1, floor(extract(epoch FROM e.observed_at - :since) / 3600))::int AS hour,
           e.strangers,
           k.id IS NOT NULL AS known
    FROM e LEFT JOIN known k ON k.id = e.id
)
SELECT hour, count(*) AS visits,
       count(*) FILTER (WHERE strangers > 0) AS stranger_visits,
       coalesce(sum(strangers) FILTER (WHERE strangers > 0), 0) AS strangers,
       count(*) FILTER (WHERE strangers = 0 AND known) AS known_visits,
       (SELECT count(DISTINCT pid) FROM named) AS people_seen
FROM per GROUP BY hour
""")


def overview(session: Session, since: datetime, hours: int, *, latest: int = 8) -> dict[str, Any]:
    """Counts for ``hours`` hours from ``since``, per hour, and the latest events."""
    since = aware(since)
    until = since + timedelta(hours=hours)
    buckets = [{"start": (since + timedelta(hours=h)).isoformat(), "known": 0, "strangers": 0} for h in range(hours)]
    totals = {"visits": 0, "known_visits": 0, "stranger_visits": 0, "strangers": 0}
    people_seen = 0
    hidden = sorted(live_settings.hidden_people(session))
    for row in session.execute(_COUNTS, {"since": since, "until": until, "hours": hours, "actor": ACTOR, "hidden": hidden}):
        totals["visits"] += row.visits
        totals["stranger_visits"] += row.stranger_visits
        totals["strangers"] += row.strangers
        totals["known_visits"] += row.known_visits
        buckets[row.hour]["strangers"] = row.stranger_visits
        buckets[row.hour]["known"] = row.known_visits
        people_seen = row.people_seen
    registered = session.scalar(
        select(func.count()).select_from(Identity).where(Identity.status == IdentityStatus.ACTIVE)
    ) or 0
    return {
        "since": since.isoformat(),
        "until": until.isoformat(),
        "totals": {**totals, "people_seen": people_seen, "people_registered": registered},
        "hours": buckets,
        "latest": list_events(session, Filters(), limit=latest),
    }


# Visits a person was seen at (event_people), less those marked "not this person".
_SEEN = """
SELECT s.identity_id::text AS identity_id, count(*) AS visits, min(s.observed_at) AS first_seen,
       max(s.observed_at) AS last_seen
FROM event_people s
WHERE {only} NOT EXISTS (
    SELECT 1 FROM feedback f
    WHERE f.event_id = s.event_id AND f.identity_id = s.identity_id AND f.feedback_type = 'reject_match'
)
GROUP BY s.identity_id
"""


# The orders the People list can be shown in, and the group filter for people in no group (not a group key).
PEOPLE_SORTS = ("name", "recent", "visits", "added")
NO_GROUP = "_none"


def people(
    session: Session, *, model_name: str, search: str | None = None, limit: int | None = None, offset: int = 0,
    group: str | None = None, sort: str = "name", identity_id: uuid.UUID | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Registered people with their number of photos, visits, and when they were seen first and last.

    By name; ``search`` keeps those whose name holds it, ``group`` those in that group (``NO_GROUP``: in
    none). ``sort`` is one of ``PEOPLE_SORTS``: by name, the most recently seen first, the most visits first,
    or the latest added first. With ``limit``, one page: only its people are counted, so that a page costs the
    same with 20 people as with 20,000. Also returns how many there are.
    """
    from fr_core.db.models import (
        EventPerson,
        Feedback,
        FeedbackType,
        IdentityEmbedding,
        IdentityGroup,
    )

    if sort not in PEOPLE_SORTS:
        raise ValueError(f"unknown order {sort!r}")
    wanted = select(Identity).where(Identity.status == IdentityStatus.ACTIVE)
    if identity_id is not None:
        wanted = wanted.where(Identity.id == identity_id)
    if search and search.strip():
        pattern = "%" + search.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        wanted = wanted.where(func.lower(Identity.display_name).like(pattern, escape="\\"))
    member = select(IdentityGroup.identity_id).where(IdentityGroup.identity_id == Identity.id)
    if group == NO_GROUP:
        wanted = wanted.where(~member.exists())
    elif group:
        wanted = wanted.where(member.where(IdentityGroup.group_key == group).exists())
    total = session.scalar(select(func.count()).select_from(wanted.subquery())) or 0
    by_name = (func.lower(Identity.display_name), Identity.id)
    if sort in ("recent", "visits"):
        # Counted as in _SEEN: a visit somebody said was not this person does not count.
        rejected = select(Feedback.id).where(
            Feedback.event_id == EventPerson.event_id, Feedback.identity_id == EventPerson.identity_id,
            Feedback.feedback_type == FeedbackType.REJECT_MATCH,
        )
        visits = (
            select(EventPerson.identity_id, func.count().label("visits"), func.max(EventPerson.observed_at).label("last"))
            .where(~rejected.exists()).group_by(EventPerson.identity_id).subquery()
        )
        key = visits.c.last if sort == "recent" else visits.c.visits
        wanted = wanted.outerjoin(visits, visits.c.identity_id == Identity.id).order_by(key.desc().nulls_last(), *by_name)
    elif sort == "added":
        wanted = wanted.order_by(Identity.created_at.desc(), Identity.id)
    else:
        wanted = wanted.order_by(*by_name)
    if limit is not None:
        wanted = wanted.limit(limit).offset(offset)
    identities = list(session.scalars(wanted))
    if not identities:
        return [], total
    ids = [identity.id for identity in identities]
    memberships = live_settings.groups_of(session, ids)
    page = limit is not None
    counted = select(IdentityEmbedding.identity_id, func.count()).where(IdentityEmbedding.model_name == model_name)
    if page:
        counted = counted.where(IdentityEmbedding.identity_id.in_(ids))
    photos = dict(session.execute(counted.group_by(IdentityEmbedding.identity_id)).all())
    seen_sql = text(_SEEN.format(only="s.identity_id = ANY(:ids) AND" if page else ""))
    seen = {row.identity_id: row for row in session.execute(seen_sql, {"ids": ids} if page else {})}
    consents = latest_consents(session, ids if page else None)
    result = []
    for identity in identities:
        visit = seen.get(str(identity.id))
        result.append({
            "identity_id": str(identity.id),
            "display_name": identity.display_name,
            "photos": photos.get(identity.id, 0),
            "registered_at": identity.created_at.isoformat() if identity.created_at else None,
            "groups": (mine := memberships.get(str(identity.id)) or []),
            "group": mine[0] if mine else None,
            "has_photo": bool(identity.primary_s3_key),
            "consent": consents.get(identity.id),
            "visits": visit.visits if visit else 0,
            "first_seen": visit.first_seen.isoformat() if visit else None,
            "last_seen": visit.last_seen.isoformat() if visit else None,
        })
    return result, total


def cameras_of(session: Session, identity_id: uuid.UUID, *, limit: int = 3) -> list[dict[str, Any]]:
    """The cameras that saw this person most, with their number of visits; as _SEEN counts them."""
    rejected = select(Feedback.id).where(
        Feedback.event_id == EventPerson.event_id, Feedback.identity_id == EventPerson.identity_id,
        Feedback.feedback_type == FeedbackType.REJECT_MATCH,
    )
    visits = func.count().label("visits")
    rows = session.execute(
        select(Event.camera_name, visits)
        .join(EventPerson, EventPerson.event_id == Event.id)
        .where(EventPerson.identity_id == identity_id, ~rejected.exists())
        .group_by(Event.camera_name).order_by(visits.desc(), Event.camera_name).limit(limit)
    )
    return [{"camera": row.camera_name, "visits": row.visits} for row in rows]


def latest_consents(session: Session, ids: list[uuid.UUID] | None = None) -> dict[uuid.UUID, dict[str, Any]]:
    """Each person's latest consent entry: given or withdrawn, how and when. Of these people only, if given."""
    from fr_core.db.models import PersonConsent

    # Oldest first, so that each person's latest entry is the one left.
    wanted = select(PersonConsent).order_by(PersonConsent.recorded_at, PersonConsent.id)
    if ids is not None:
        wanted = wanted.where(PersonConsent.identity_id.in_(ids))
    rows = session.scalars(wanted)
    return {row.identity_id: consent_row(row) for row in rows}


def consent_row(row: Any) -> dict[str, Any]:
    return {
        "action": row.action, "method": row.method, "purpose": row.purpose, "notes": row.notes,
        "recorded_by": row.recorded_by, "recorded_at": row.recorded_at.isoformat() if row.recorded_at else None,
    }


def events_by_id(session: Session, event_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    """Rows as ``list_events`` gives them, for these events."""
    if not event_ids:
        return {}
    rows = session.execute(
        select(Event, Identity.display_name)
        .outerjoin(Identity, Identity.id == Event.matched_identity_id)
        .where(Event.id.in_(event_ids))
    ).all()
    corrections = _corrections(session, [event.id for event, _ in rows])
    found = with_groups(session, [_row(event, name, corrections.get(event.id)) for event, name in rows])
    return {uuid.UUID(row["event_id"]): row for row in found}


def alerts(session: Session, since: datetime, *, limit: int = 50) -> list[dict[str, Any]]:
    """Events saved after ``since`` that the alert rules want a pop-up for, newest first.

    Each says its ``categories`` and whether to play a ``sound``. The categories are those the alert
    was made with, so a person moved to another group later does not change past alerts. The
    pop-up rules are read now, so a change applies to the alerts still to be shown.
    """
    rules, urgency = live_settings.rules_now(session)
    thing_rules = live_settings.thing_rules(live_settings.stored(session))
    wanted = [category for category in urgency if rules[category]["popup"]]
    if not wanted and not any(r["popup"] and not r["ignore"] for r in thing_rules.values()):
        return []
    rows = session.execute(
        select(Event, Identity.display_name)
        .outerjoin(Identity, Identity.id == Event.matched_identity_id)
        .where(Event.created_at > aware(since))
        .order_by(Event.created_at.desc())
        .limit(500)
    ).all()
    groups = live_settings.groups_of(session, {p for event, _ in rows for p in live_settings.people_in(event)})
    corrections = _corrections(session, [event.id for event, _ in rows])
    recorded = _recorded_categories(session, [event.id for event, _ in rows], urgency)
    found = []
    for event, name in rows:
        row = _row(event, name, corrections.get(event.id))
        people = [p["identity_id"] for p in row["people"] if not p["rejected"]]
        kinds = recorded.get(event.id) or live_settings.categories(people, groups, bool(row["strangers"]), urgency)
        decision = live_settings.decide(kinds, rules, row["things"], thing_rules)
        if decision["popup"]:
            by_people = any(rules.get(category, {}).get("popup") for category in kinds)
            found.append({**row, "categories": kinds, "sound": decision["sound"], "saved_at": event.created_at.isoformat(),
                          "alert_by": "people" if by_people else "things",
                          "thing_alerts": live_settings.alerting_things(row["things"], thing_rules, "popup")})
        if len(found) == limit:
            break
    return with_groups(session, found)


def _recorded_categories(
    session: Session, event_ids: list[uuid.UUID], urgency: list[str],
) -> dict[uuid.UUID, list[str]]:
    """The categories each event's alert was made with, where it has one (less groups deleted since)."""
    if not event_ids:
        return {}
    rows = session.execute(
        select(Notification.event_id, Notification.payload_json["categories"]).where(Notification.event_id.in_(event_ids))
    ).all()
    return {
        event_id: [c for c in kinds if c in urgency]
        for event_id, kinds in rows if isinstance(kinds, list)
    }


def set_correction(session: Session, event_id: uuid.UUID, *, kind: FeedbackType, identity_id: uuid.UUID | None,
                   on: bool) -> None:
    """Mark (or unmark) a person as wrongly named on an event, or a stranger's event as dealt with."""
    same = and_(
        Feedback.event_id == event_id, Feedback.feedback_type == kind, Feedback.actor == ACTOR,
        Feedback.identity_id == identity_id if identity_id is not None else Feedback.identity_id.is_(None),
    )
    existing = session.scalars(select(Feedback).where(same)).all()
    if on and not existing:
        session.add(Feedback(event_id=event_id, identity_id=identity_id, feedback_type=kind, actor=ACTOR))
    if not on:
        for row in existing:
            session.delete(row)
    session.flush()


def _cell(value: Any) -> Any:
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def as_csv(rows: list[dict[str, Any]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    # New columns go at the end, so that sheets made from older downloads still line up.
    writer.writerow(["time", "camera", "recognised", "best score", "strangers", "marked wrong", "event id", "animals and things"])
    for row in rows:
        right = [p for p in row["people"] if not p["rejected"]]
        scores = [p["similarity"] for p in right if isinstance(p.get("similarity"), (int, float))]
        writer.writerow([_cell(v) for v in (
            row["observed_at"], row["camera_name"], "; ".join(p["display_name"] or "" for p in right),
            f"{max(scores):.2f}" if scores else "", row["strangers"],
            "; ".join(p["display_name"] or "" for p in row["people"] if p["rejected"]), row["event_id"],
            "; ".join(f"{t['name']} x{t['most_at_once']}" if t.get("most_at_once", 1) > 1 else t["name"]
                      for t in row.get("things") or []),
        )])
    return out.getvalue()
