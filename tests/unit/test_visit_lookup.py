from __future__ import annotations

from typing import Any

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from fr_ingest.app import get_jwt_claims
from fr_ingest.deps import get_visit_store
from fr_ingest.visits import AmbiguousVisitError
from test_ingest_endpoint import _client_with_overrides, _FakeProducer, _FakeS3


@pytest.mark.unit
def test_visit_lookup_permissions_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client_with_overrides(fake_s3=_FakeS3(), fake_kafka=_FakeProducer())
    overrides = client.app.dependency_overrides
    overrides[get_visit_store] = lambda: None
    asked: list[Any] = []

    def answer(result: Any) -> None:
        def fetch(visit_id: str, *, device_id: str | None, **_kwargs: Any):
            asked.append((visit_id, device_id))
            if isinstance(result, Exception):
                raise result
            return result

        monkeypatch.setattr("fr_ingest.app.fetch_visit_outcome", fetch)

    answer({"status": "pending"})
    assert client.get("/ingest/visit/%20").status_code == 422
    assert client.get("/ingest/visit/v").json() == {"status": "pending"}
    overrides[get_jwt_claims] = lambda: {"device_id": "mine"}
    assert client.get("/ingest/visit/v").status_code == 200
    assert client.get("/ingest/visit/v?device_id=other").status_code == 403
    assert asked == [("v", None), ("v", "mine")]
    answer(AmbiguousVisitError("v"))
    assert client.get("/ingest/visit/v").status_code == 409
    answer(RedisConnectionError("down"))
    assert client.get("/ingest/visit/v").status_code == 503
