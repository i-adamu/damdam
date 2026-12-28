"""Atomic, per-identifier delivery limits shared by email and phone codes."""

import math
from collections.abc import Callable
from typing import Any, Protocol
from uuid import uuid4


class TransactionStore(Protocol):
    def transaction(
        self, func: Callable[[Any], None], *watches: str
    ) -> object: ...


class SendThrottled(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after
        super().__init__(retry_after)


def reserve_send(
    store: TransactionStore, key: str, now: float, cooldown: int, hourly_limit: int
) -> None:
    """Watch the bucket through commit so parallel workers cannot both send."""
    cutoff = now - 3600

    def reserve(pipe: Any) -> None:
        recent = pipe.zrangebyscore(key, f"({cutoff}", "+inf", withscores=True)
        if recent:
            retry_at = recent[-1][1] + cooldown
            if len(recent) >= hourly_limit:
                retry_at = max(retry_at, recent[0][1] + 3600)
            if retry_at > now:
                raise SendThrottled(math.ceil(retry_at - now))
        pipe.multi()
        pipe.zremrangebyscore(key, "-inf", cutoff)
        pipe.zadd(key, {str(uuid4()): now})
        pipe.expire(key, 3600)

    store.transaction(reserve, key)
