"""Rate limiting service functions.

Implements Redis sorted-set sliding-window rate limiting for login/password.
Two focused check functions match the calling context:
  check_ip_rate_limit(ip, r)       -- for dependencies.py (IP-only context)
  check_username_rate_limit(email, r) -- for router.py (email available after body parse)
  record_failure(ip, email, r)     -- writes both rl:ip and rl:user keys

D-09: Sequential Redis commands (no Lua). Race condition under high concurrency
is accepted for demo scale.
D-11 deviation (per RESEARCH.md Pitfall 2): Uses str(time.time_ns()) as the ZADD
member (nanosecond precision) with now_ms as score. Prevents same-millisecond member
collision where two failures in the same ms would overwrite the same member instead of
adding a new entry, causing ZCARD to undercount. D-09 documents the accepted race;
this change does not affect D-09 scope.
"""
import time

import redis

from app.core.config import settings


def check_ip_rate_limit(
    ip: str,
    r: redis.Redis,
) -> bool:
    """Return True if the IP is currently rate-limited.

    Operation order per D-10:
    1. ZREMRANGEBYSCORE — prune entries older than the sliding window.
    2. ZCARD — count surviving entries.
    3. Return True (blocked) if count >= RATE_LIMIT_MAX_ATTEMPTS.

    Args:
        ip: Client IP address (use "unknown" if request.client is None).
        r: Synchronous redis.Redis client (decode_responses=True).

    Returns:
        True if blocked (caller should raise 429), False if allowed.
    """
    now_ms: int = time.time_ns() // 1_000_000
    cutoff_ms: int = now_ms - (settings.RATE_LIMIT_WINDOW_SECONDS * 1_000)
    ip_key = f"rl:ip:{ip}"

    r.zremrangebyscore(ip_key, "-inf", cutoff_ms)
    count: int = r.zcard(ip_key)
    return count >= settings.RATE_LIMIT_MAX_ATTEMPTS


def check_username_rate_limit(
    email: str,
    r: redis.Redis,
) -> bool:
    """Return True if the username is currently rate-limited.

    Operation order per D-10:
    1. ZREMRANGEBYSCORE — prune entries older than the sliding window.
    2. ZCARD — count surviving entries.
    3. Return True (blocked) if count >= RATE_LIMIT_MAX_ATTEMPTS.

    Args:
        email: Lowercase email address (D-05: must be pre-lowercased by caller).
        r: Synchronous redis.Redis client (decode_responses=True).

    Returns:
        True if blocked (caller should raise 429), False if allowed.
    """
    now_ms: int = time.time_ns() // 1_000_000
    cutoff_ms: int = now_ms - (settings.RATE_LIMIT_WINDOW_SECONDS * 1_000)
    user_key = f"rl:user:{email}"

    r.zremrangebyscore(user_key, "-inf", cutoff_ms)
    count: int = r.zcard(user_key)
    return count >= settings.RATE_LIMIT_MAX_ATTEMPTS


def record_failure(
    ip: str,
    email: str,
    r: redis.Redis,
) -> None:
    """Record a failed login attempt for both the IP and username sorted sets.

    Uses str(time.time_ns()) as the sorted-set member (nanosecond precision,
    effectively unique) and now_ms (milliseconds) as the score. This ensures
    two failures arriving in the same millisecond are stored as distinct entries
    and ZCARD returns the correct count. (D-11 deviation — see module docstring.)

    EXPIRE resets the TTL on each failure so the key does not persist indefinitely
    after activity stops.

    Args:
        ip: Client IP address (use "unknown" if request.client is None).
        email: Lowercase email address (D-05: must be pre-lowercased by caller).
        r: Synchronous redis.Redis client (decode_responses=True).
    """
    now_ms: int = time.time_ns() // 1_000_000
    # Member key must be str (decode_responses=True on Redis client)
    member: str = str(time.time_ns())

    for key in (f"rl:ip:{ip}", f"rl:user:{email}"):
        # zadd mapping: {member_str: score_numeric}
        r.zadd(key, {member: now_ms})
        # expire requires int (not float)
        r.expire(key, int(settings.RATE_LIMIT_WINDOW_SECONDS))
