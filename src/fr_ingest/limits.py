"""How much one sender may ask for, so that nobody can flood the API or keep guessing the admin token."""

from __future__ import annotations

import ipaddress
import logging
import math
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from threading import Lock

from fastapi import HTTPException
from starlette.requests import Request

logger = logging.getLogger("fr_ingest.limits")

_MAX_SENDERS = 10_000
_WARN_EVERY_S = 60


@dataclass(slots=True)
class _Allowance:
    left: float
    updated: float
    warned: float = -math.inf


class Allowances:
    """A minute's worth may be used at once; after that it comes back evenly.

    Kept in this process: it must also work while Redis is down. With several API processes, each
    one allows the full amount.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = Lock()
        self._senders: OrderedDict[Hashable, _Allowance] = OrderedDict()

    def take(self, sender: Hashable, per_minute: int, amount: int = 1) -> float:
        """Use some of the allowance. Returns 0, or the seconds to wait if it is used up.

        ``amount=0`` only asks whether anything is left.
        """
        if per_minute <= 0:
            return 0
        with self._lock:
            allowance = self._current(sender, per_minute)
            if allowance.left < 1:
                self._warn(sender, allowance)
                return (1 - allowance.left) * 60 / per_minute
            allowance.left -= amount
            return 0

    def charge(self, sender: Hashable, per_minute: int, amount: int) -> None:
        """Use some of the allowance for work already accepted, even if that is more than is left."""
        if per_minute <= 0:
            return
        with self._lock:
            self._current(sender, per_minute).left -= amount

    def _current(self, sender: Hashable, per_minute: int) -> _Allowance:
        now = self._clock()
        allowance = self._senders.setdefault(sender, _Allowance(left=per_minute, updated=now))
        allowance.left = min(per_minute, allowance.left + (now - allowance.updated) * per_minute / 60)
        allowance.updated = now
        # The longest unseen are forgotten first; most of them have their full allowance back anyway.
        self._senders.move_to_end(sender)
        if len(self._senders) > _MAX_SENDERS:
            self._senders.popitem(last=False)
        return allowance

    @staticmethod
    def _warn(sender: Hashable, allowance: _Allowance) -> None:
        """Once a minute, because a flood must not fill the log as well."""
        if allowance.updated - allowance.warned >= _WARN_EVERY_S:
            allowance.warned = allowance.updated
            logger.warning("too many requests, refusing some", extra={"sender": sender})


def client_address(request: Request) -> str:
    """Where a request comes from. Behind a proxy or tunnel on this machine, uvicorn fills in the
    real address; for a proxy elsewhere, FORWARDED_ALLOW_IPS has to name it."""
    host = request.client.host if request.client else "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if isinstance(address, ipaddress.IPv4Address):
        return str(address)
    if address.ipv4_mapped:
        return str(address.ipv4_mapped)
    # One IPv6 customer has a whole /64 of addresses to choose from.
    return str(ipaddress.ip_network((int(address), 64), strict=False))


def too_many(wait_seconds: float) -> HTTPException:
    seconds = max(1, math.ceil(wait_seconds))
    return HTTPException(
        status_code=429,
        detail=f"too many requests; try again in {seconds} s",
        headers={"Retry-After": str(seconds)},
    )
