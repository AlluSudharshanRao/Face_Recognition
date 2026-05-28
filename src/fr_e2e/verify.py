"""Post-run database verification for E2E."""

from __future__ import annotations

from sqlalchemy import create_engine, text

from fr_core.settings import AppSettings


def verify_pipeline_outcome(
    settings: AppSettings,
    *,
    device_id: str,
    consensus_request_id: str,
) -> dict[str, bool]:
    engine = create_engine(settings.database_url, future=True)
    checks: dict[str, bool] = {}
    with engine.connect() as conn:
        checks["one_event"] = (
            conn.execute(
                text("SELECT COUNT(*) FROM events WHERE device_id = :dev"),
                {"dev": device_id},
            ).scalar_one()
            == 1
        )
        checks["one_notification"] = (
            conn.execute(
                text(
                    "SELECT COUNT(*) FROM notifications n "
                    "JOIN events e ON e.id = n.event_id WHERE e.device_id = :dev"
                ),
                {"dev": device_id},
            ).scalar_one()
            == 1
        )
        checks["notification_sent"] = (
            conn.execute(
                text(
                    "SELECT COUNT(*) FROM notifications n "
                    "JOIN events e ON e.id = n.event_id "
                    "WHERE e.device_id = :dev AND n.status = 'sent'"
                ),
                {"dev": device_id},
            ).scalar_one()
            == 1
        )
        stages = conn.execute(
            text(
                "SELECT stage, status FROM audit_log "
                "WHERE request_id = :rid ORDER BY id"
            ),
            {"rid": consensus_request_id},
        ).fetchall()
        stage_map = {row[0]: row[1] for row in stages}
        for stage in ("stage4.worker", "stage5.match", "stage6.voting", "stage7.notify"):
            checks[f"audit_{stage}"] = stage_map.get(stage) == "succeeded"
    return checks
