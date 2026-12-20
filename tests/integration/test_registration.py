"""Registering people against the real database."""

from __future__ import annotations

import threading
import uuid

import pytest
from sqlalchemy import delete

from fr_core.db.models import Identity, IdentityStatus
from fr_core.embeddings.registration import RegistrationConflict, add_photo, register_face
from fr_core.embeddings.store import create_identity, deactivate_identity, search_best_match
from fr_worker.db import session_scope

ALEX, OTHER, THIRD = ([1.0 if i == n else 0.0 for i in range(512)] for n in range(3))
ALEX_GLASSES = [0.8, 0, 0, 0.6] + [0.0] * 508  # 0.80 like ALEX


@pytest.fixture
def people():
    """A private embedding model name, so nobody else in the database can match."""
    tag = uuid.uuid4().hex[:8]

    class People:
        model = f"pytest-{tag}"
        name = f"pytest-Alex-{tag}"

        def register(self, vector, name=None, **options):
            with session_scope() as session:
                return register_face(
                    session, display_name=name or self.name, vector=vector, model_name=self.model,
                    min_similarity=0.4, **{"max_photos": 3, **options},
                )

        def add(self, identity_id, vector, **options):
            with session_scope() as session:
                return add_photo(
                    session, identity_id=uuid.UUID(str(identity_id)), vector=vector, model_name=self.model,
                    min_similarity=0.4, **{"max_photos": 3, **options},
                )

        def who(self, vector):
            with session_scope() as session:
                match = search_best_match(session, vector, model_name=self.model, min_similarity=0.4)
                return str(match.identity_id) if match else None

    yield People()
    with session_scope() as session:
        session.execute(delete(Identity).where(Identity.display_name.ilike(f"pytest-%{tag}%")))


def _conflict(call, *args, **kwargs) -> dict:
    with pytest.raises(RegistrationConflict) as caught:
        call(*args, **kwargs)
    return caught.value.detail


@pytest.mark.integration
def test_same_name_never_replaces_another_persons_face(people) -> None:
    first = people.register(ALEX)
    detail = _conflict(people.register, OTHER, name=people.name.upper())
    assert (detail["code"], detail["identity_id"]) == ("name_in_use", first["identity_id"])
    assert people.who(ALEX) == first["identity_id"]
    assert people.who(OTHER) is None

    second = people.register(OTHER, separate_person=True)
    assert second["created"] and second["identity_id"] != first["identity_id"]
    assert people.who(OTHER) == second["identity_id"]
    more = people.register(OTHER)  # with two people of that name, the face decides
    assert (more["created"], more["identity_id"]) == (False, second["identity_id"])


@pytest.mark.integration
def test_same_person_gets_another_photo(people) -> None:
    first = people.register(ALEX)
    second = people.register(ALEX_GLASSES, name=f"  {people.name} ")
    assert (second["created"], second["identity_id"], second["photo_count"]) == (False, first["identity_id"], 2)
    assert people.register(ALEX)["photo_count"] == 2  # the same photo again adds nothing
    only_like_glasses = [0.0, 0, 0, 1.0] + [0.0] * 508
    assert people.who(only_like_glasses) == first["identity_id"]


@pytest.mark.integration
def test_known_face_under_another_name_is_questioned(people) -> None:
    first = people.register(ALEX)
    other_name = people.name.replace("Alex", "Sam")
    detail = _conflict(people.register, ALEX_GLASSES, name=other_name)
    assert (detail["code"], detail["display_name"]) == ("face_already_registered", first["display_name"])
    assert people.register(ALEX_GLASSES, name=other_name, separate_person=True)["created"]


@pytest.mark.integration
def test_person_created_by_name_only_gets_the_first_photo(people) -> None:
    with session_scope() as session:
        identity_id = str(create_identity(session, display_name=people.name).id)
    result = people.register(ALEX)
    assert (result["created"], result["identity_id"], result["photo_count"]) == (False, identity_id, 1)


@pytest.mark.integration
def test_deactivated_person_does_not_block_the_name_or_face(people) -> None:
    first = people.register(ALEX)
    with session_scope() as session:
        assert deactivate_identity(session, uuid.UUID(first["identity_id"])).status == IdentityStatus.INACTIVE
    assert _conflict(people.add, first["identity_id"], ALEX)["code"] == "identity_inactive"
    assert people.register(ALEX)["created"]


@pytest.mark.integration
def test_adding_photos_is_checked(people) -> None:
    alex = people.register(ALEX)["identity_id"]
    sam = people.register(OTHER, name=people.name + "-Sam")["identity_id"]
    assert _conflict(people.add, alex, OTHER)["code"] == "face_already_registered"
    assert _conflict(people.add, alex, OTHER, replace=True)["code"] == "face_already_registered"
    assert _conflict(people.add, alex, THIRD)["code"] == "face_mismatch"
    with pytest.raises(KeyError):
        people.add(uuid.uuid4(), ALEX)

    assert people.add(alex, THIRD, allow_mismatch=True)["photo_count"] == 2
    assert people.add(alex, ALEX_GLASSES)["photo_count"] == 3
    fourth = [0.9, 0, 0, 0, 0.436] + [0.0] * 507
    assert _conflict(people.add, alex, fourth)["code"] == "too_many_photos"
    assert people.add(alex, fourth, replace=True)["photo_count"] == 1
    assert people.who(THIRD) is None
    assert people.who(OTHER) == sam


@pytest.mark.integration
def test_two_registrations_at_once_do_not_both_take_the_name(people) -> None:
    outcomes: list[str] = []
    start = threading.Barrier(2)

    def register(vector) -> None:
        start.wait()
        try:
            people.register(vector)
            outcomes.append("created")
        except RegistrationConflict as exc:
            outcomes.append(exc.detail["code"])

    threads = [threading.Thread(target=register, args=(v,)) for v in (ALEX, OTHER)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert sorted(outcomes) == ["created", "name_in_use"]


@pytest.mark.integration
def test_spaces_in_a_name_do_not_matter(people) -> None:
    with session_scope() as session:
        identity = create_identity(session, display_name=people.name)
        identity.display_name = people.name.replace("Alex", "Alex  Smith")  # saved by an earlier version
        identity_id = str(identity.id)
    result = people.register(ALEX, name=people.name.replace("Alex", "Alex Smith") + " ")
    assert (result["created"], result["identity_id"]) == (False, identity_id)


@pytest.mark.integration
def test_twins_can_each_add_photos(people) -> None:
    alex = people.register(ALEX)["identity_id"]
    sam_name = people.name.replace("Alex", "Sam")
    sam = people.register(ALEX_GLASSES, name=sam_name, separate_person=True)["identity_id"]
    closer_to_alex = [0.95, 0, 0, 0.312] + [0.0] * 508
    assert people.who(closer_to_alex) == alex
    assert people.register(closer_to_alex, name=sam_name)["identity_id"] == sam
