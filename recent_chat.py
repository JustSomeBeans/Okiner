from __future__ import annotations

# =============================================================================
# recent_chat.py — In-memory recent chat activity tracking
# -----------------------------------------------------------------------------
# Description: In-memory only, per-guild bounded, 24 hour expiry, never
#              persisted, independent of Crouton activity tracking.
# =============================================================================

from collections import OrderedDict

MAX_USERS_PER_GUILD = 200
TTL_SECONDS = 86400
PURGE_INTERVAL_SECONDS = 1800

_store: dict[int, OrderedDict[int, tuple[float, int]]] = {}
_last_purge: float = 0.0


def clear() -> None:
    """Reset all state (for tests)."""
    global _last_purge
    _store.clear()
    _last_purge = 0.0


def record(guild_id: int, user_id: int, channel_id: int, timestamp: float, now: float) -> None:
    """Record chat activity, enforcing out-of-order drop, capacity bounds, and purge interval."""
    if guild_id not in _store:
        _store[guild_id] = OrderedDict()

    guild_dict = _store[guild_id]

    if user_id in guild_dict:
        existing_timestamp, _ = guild_dict[user_id]
        if timestamp < existing_timestamp:
            return  # out-of-order delivery ignored

    guild_dict[user_id] = (timestamp, channel_id)
    guild_dict.move_to_end(user_id)

    while len(guild_dict) > MAX_USERS_PER_GUILD:
        guild_dict.popitem(last=False)

    if now - _last_purge >= PURGE_INTERVAL_SECONDS:
        purge(now)


def snapshot(guild_id: int, now: float) -> dict[int, tuple[float, int]]:
    """Return a copy of active chatters for guild_id, evicting expired entries."""
    if guild_id not in _store:
        return {}

    guild_dict = _store[guild_id]
    expired_users = [
        uid for uid, (ts, _) in guild_dict.items()
        if now - ts > TTL_SECONDS
    ]
    for uid in expired_users:
        guild_dict.pop(uid, None)

    if not guild_dict:
        _store.pop(guild_id, None)
        return {}

    return dict(guild_dict)


def purge(now: float) -> int:
    """Delete expired entries in every guild, drop empty guilds, set last-purge time, return removed count."""
    global _last_purge
    _last_purge = now
    removed = 0
    empty_guilds = []

    for guild_id, guild_dict in _store.items():
        expired_users = [
            uid for uid, (ts, _) in guild_dict.items()
            if now - ts > TTL_SECONDS
        ]
        for uid in expired_users:
            guild_dict.pop(uid, None)
            removed += 1
        if not guild_dict:
            empty_guilds.append(guild_id)

    for guild_id in empty_guilds:
        _store.pop(guild_id, None)

    return removed


def forget_user(guild_id: int, user_id: int) -> None:
    """Delete user from guild_id store if present, no error if absent."""
    if guild_id in _store:
        _store[guild_id].pop(user_id, None)
        if not _store[guild_id]:
            _store.pop(guild_id, None)


def forget_guild(guild_id: int) -> None:
    """Delete guild_id from store if present, no error if absent."""
    _store.pop(guild_id, None)
