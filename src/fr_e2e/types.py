"""E2E result types."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class HappyPathResult:
    ok: bool
    device_id: str
    identity_id: str
    request_ids: list[str]
    event_request_id: str | None
    checks: dict[str, bool] = field(default_factory=dict)
    message: str = ""

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "device_id": self.device_id,
            "identity_id": self.identity_id,
            "request_ids": self.request_ids,
            "event_request_id": self.event_request_id,
            "checks": self.checks,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class DrillResult:
    name: str
    passed: bool
    expected: str
    observed: str

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "passed": self.passed,
            "expected": self.expected,
            "observed": self.observed,
        }
