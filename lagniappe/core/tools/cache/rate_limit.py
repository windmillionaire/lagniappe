"""Minimal Redis-backed fixed-window rate limiting helpers."""

from flask import Request
from typing import TypedDict

import hashlib

from .core import cache
from .keys import Keys


class RateLimit(TypedDict):
    allowed: bool
    count: int
    remaining: int
    retry_after: int


def client_ip(request: Request) -> str:
    """Return the most useful client IP from App Engine / proxy headers."""
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()

    if getattr(request, "access_route", None):
        return request.access_route[0]

    return request.remote_addr or "unknown"


def check_limit(
    scope: str, identifier: object, limit: int, window_seconds: int
) -> RateLimit:
    """Increment and evaluate a fixed-window rate limit."""
    digest = hashlib.sha256(str(identifier).encode("utf-8")).hexdigest()[:16]
    key = Keys.RATE_LIMIT.value.format(scope, digest)

    with cache.pipeline() as pipe:
        pipe.incr(key)
        pipe.expire(key, window_seconds, nx=True)
        pipe.ttl(key)
        count, _expired, retry_after = pipe.execute()

    count = int(count)
    retry_after = int(retry_after)
    if retry_after < 0:
        retry_after = window_seconds

    return {
        "allowed": count <= limit,
        "count": count,
        "remaining": max(limit - count, 0),
        "retry_after": retry_after,
    }
