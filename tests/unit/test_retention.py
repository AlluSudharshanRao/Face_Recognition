from __future__ import annotations

from typing import Any

import pytest
from botocore.exceptions import ClientError

from fr_core.embeddings.erasure import delete_photos
from fr_core.retention import apply_frame_retention
from test_identities_api import _settings

OTHER = {"ID": "somebody-elses", "Status": "Enabled", "Filter": {"Prefix": "tmp/"}, "Expiration": {"Days": 1}}


class _Bucket:
    def __init__(self, rules: list[dict[str, Any]], error: str = "NoSuchLifecycleConfiguration") -> None:
        self.rules, self.error = rules, error

    def get_bucket_lifecycle_configuration(self, **_kwargs: Any) -> dict[str, Any]:
        if not self.rules:
            raise ClientError({"Error": {"Code": self.error}}, "Get")
        return {"Rules": self.rules}

    def put_bucket_lifecycle_configuration(self, *, LifecycleConfiguration: dict[str, Any], **_kwargs: Any) -> None:  # noqa: N803
        self.rules = LifecycleConfiguration["Rules"]

    def delete_bucket_lifecycle(self, **_kwargs: Any) -> None:
        self.rules = []


@pytest.mark.unit
def test_only_our_rule_is_set_changed_and_removed() -> None:
    for others in ([], [OTHER]):
        bucket = _Bucket(list(others))
        for days in (30, 7):
            apply_frame_retention(bucket, _settings(FRAME_RETENTION_DAYS=days))
            assert bucket.rules[:-1] == others
            assert (bucket.rules[-1]["Expiration"], bucket.rules[-1]["Filter"]) == ({"Days": days}, {"Prefix": "raw/"})
        for _ in range(2):
            apply_frame_retention(bucket, _settings(FRAME_RETENTION_DAYS=0))
            assert bucket.rules == others
    with pytest.raises(ClientError):
        apply_frame_retention(_Bucket([], error="AccessDenied"), _settings())


@pytest.mark.unit
def test_photos_are_deleted_in_batches_and_failures_are_noticed() -> None:
    sent: list[int] = []

    class S3:
        errors: list[Any] = []

        def delete_objects(self, *, Bucket: str, Delete: dict[str, Any]) -> dict[str, Any]:  # noqa: N803
            sent.append(len(Delete["Objects"]))
            return {"Errors": self.errors}

    s3 = S3()
    delete_photos(s3, "b", {f"k{i}" for i in range(2500)})
    delete_photos(s3, "b", set())
    assert sent == [1000, 1000, 500]
    s3.errors = [{"Key": "k"}]
    with pytest.raises(RuntimeError, match="1 photos"):
        delete_photos(s3, "b", {"k"})
