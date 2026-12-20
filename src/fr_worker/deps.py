from __future__ import annotations

from functools import lru_cache

import boto3
from confluent_kafka import Consumer, Producer

from fr_core.queue import queue_connection
from fr_core.settings import AppSettings, get_settings


def get_app_settings() -> AppSettings:
    return get_settings()


@lru_cache
def get_s3_client_cached(endpoint: str, access_key: str, secret_key: str):
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name="us-east-1",
    )


def get_s3_client(settings: AppSettings):
    return get_s3_client_cached(settings.s3_endpoint, settings.s3_access_key, settings.s3_secret_key)


def build_producer(settings: AppSettings) -> Producer:
    return Producer(queue_connection(settings))


def build_consumer(settings: AppSettings, *, group_id: str, auto_offset_reset: str = "earliest") -> Consumer:
    return Consumer(
        {
            **queue_connection(settings),
            "group.id": group_id,
            "auto.offset.reset": auto_offset_reset,
            "enable.auto.commit": False,
            # How long the cameras of a crashed worker wait for another one. Heartbeats come from a
            # thread of their own, so a slow frame does not count as a crash.
            "session.timeout.ms": 10_000,
        }
    )

