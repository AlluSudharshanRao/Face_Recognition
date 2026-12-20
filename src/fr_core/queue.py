"""How every program connects to the queue."""

from __future__ import annotations

from fr_core.settings import AppSettings


def queue_connection(settings: AppSettings) -> dict[str, str]:
    """Address, sign-in and encryption, for a confluent-kafka client."""
    connection = {"bootstrap.servers": settings.kafka_brokers}
    if settings.kafka_username:
        connection.update(
            {
                "sasl.mechanism": "SCRAM-SHA-256",
                "sasl.username": settings.kafka_username,
                "sasl.password": settings.kafka_password or "",
            }
        )
    if settings.kafka_username or settings.kafka_tls:
        connection["security.protocol"] = (
            f"{'SASL_' if settings.kafka_username else ''}{'SSL' if settings.kafka_tls else 'PLAINTEXT'}"
        )
    return connection
