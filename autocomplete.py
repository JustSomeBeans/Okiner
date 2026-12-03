from __future__ import annotations

# =============================================================================
# autocomplete.py — app_commands autocomplete handlers
# -----------------------------------------------------------------------------
# Imported by:  cogs/rp_commands.py → rp_type_autocomplete,
#                                     rp_target_autocomplete, EVERYONE_TARGET
# Imports from: utils.py            → normalize_rp_type
#               recent_chat         → snapshot (per-guild in-memory recency; no database)
#               config.py           → EVERYONE_TARGET
#               time                → stdlib
#               discord             → discord.Interaction, discord.Member
#               discord.app_commands → app_commands.Choice
# =============================================================================

import time
import discord
from discord import app_commands

from config import EVERYONE_TARGET
from utils import normalize_rp_type
import recent_chat


async def rp_type_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """Autocomplete RP types saved for the current guild."""
    if interaction.guild_id is None:
        return []

    bot = interaction.client
    if bot.db_pool is None:
        return []

    normalized = normalize_rp_type(current)
    escaped = normalized.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped}%"
    async with bot.db_pool.acquire() as conn:
        result = await conn.execute(
            """
            SELECT type
            FROM rp_types
            WHERE guild_id = ? AND LOWER(type) LIKE ? ESCAPE '\\'
            ORDER BY type COLLATE NOCASE
            LIMIT 25
            """,
            (interaction.guild_id, pattern),
        )
        rows = await result.fetchall()

    return [app_commands.Choice(name=row[0], value=row[0]) for row in rows]


async def rp_target_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """Autocomplete RP targets, including a safe everyone option."""
    guild = interaction.guild
    if guild is None:
        return []

    needle = current.strip().lower()
    choices: list[app_commands.Choice[str]] = []

    # Keep the special option visible without ever turning it into @everyone.
    if EVERYONE_TARGET.startswith(needle) or not needle:
        choices.append(app_commands.Choice(name=EVERYONE_TARGET, value=EVERYONE_TARGET))

    members: list[discord.Member] = []
    for member in guild.members:
        searchable_values = (
            member.display_name.lower(),
            member.name.lower(),
            str(member.id),
        )
        if needle and not any(needle in value for value in searchable_values):
            continue
        members.append(member)

    seen: dict[int, float] = {}
    snap = recent_chat.snapshot(guild.id, time.time())
    if snap:
        viewer_id = interaction.user.id
        channel_perms_cache: dict[int, bool] = {}
        for member in members:
            if member.id == viewer_id:
                continue
            if member.id in snap:
                timestamp, channel_id = snap[member.id]
                if channel_id not in channel_perms_cache:
                    channel = guild.get_channel_or_thread(channel_id)
                    if channel is None:
                        channel_perms_cache[channel_id] = False
                    else:
                        try:
                            channel_perms_cache[channel_id] = channel.permissions_for(interaction.user).view_channel
                        except Exception:
                            channel_perms_cache[channel_id] = False
                if channel_perms_cache[channel_id]:
                    seen[member.id] = timestamp

    members.sort(
        key=lambda member: (
            not (
                needle
                and needle in member.display_name.lower()
                and needle in member.name.lower()
            ),
            0 if member.id in seen else 1,
            -seen[member.id] if member.id in seen else 0.0,
            member.display_name.lower(),
            member.name.lower(),
        )
    )
    for member in members[: 25 - len(choices)]:
        label = member.display_name
        if member.name != member.display_name:
            label = f"{member.display_name} (@{member.name})"
        choices.append(app_commands.Choice(name=label[:100], value=str(member.id)))

    return choices[:25]
