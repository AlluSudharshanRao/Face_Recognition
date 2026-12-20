from __future__ import annotations

import pytest
from pydantic import ValidationError

from fr_core.queue import queue_connection
from test_identities_api import _settings


@pytest.mark.unit
@pytest.mark.parametrize(
    ("changes", "protocol"),
    [({}, None), ({"KAFKA_TLS": "true"}, "SSL"), ({"KAFKA_USERNAME": "a", "KAFKA_PASSWORD": "b"}, "SASL_PLAINTEXT"),
     ({"KAFKA_USERNAME": "a", "KAFKA_PASSWORD": "b", "KAFKA_TLS": "true"}, "SASL_SSL")],
)
def test_sign_in_and_encryption(changes: dict[str, str], protocol: str | None) -> None:
    connection = queue_connection(_settings(**changes))
    assert connection.get("security.protocol") == protocol
    assert connection.get("sasl.password") == changes.get("KAFKA_PASSWORD")
    assert ("sasl.mechanism" in connection) == ("KAFKA_USERNAME" in changes)


@pytest.mark.unit
@pytest.mark.parametrize("half", ["KAFKA_USERNAME", "KAFKA_PASSWORD", "INGEST_TLS_CERT_FILE", "INGEST_TLS_KEY_FILE"])
def test_half_a_sign_in_or_certificate_is_refused(half: str) -> None:
    with pytest.raises(ValidationError, match="only useful together"):
        _settings(**{half: "x"})
