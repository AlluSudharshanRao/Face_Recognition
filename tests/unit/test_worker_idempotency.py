from __future__ import annotations

import pytest

from fr_core.db.models import AuditStatus


@pytest.mark.unit
def test_audit_status_enum_values() -> None:
    # Small sanity check: enum values match migration-defined strings.
    assert AuditStatus.SUCCEEDED.value == "succeeded"
    assert AuditStatus.STARTED.value == "started"
    assert AuditStatus.FAILED.value == "failed"

