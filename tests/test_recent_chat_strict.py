"""Strict tests for the /rp recent-chat suggestions: every case is built so that the rule
under test changes the visible result, and every negative has a positive control."""
from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import discord

import autocomplete
import recent_chat
from cogs.rp_commands import RPCommands

NOW = 2_000_000.0
EARLY = 1000.0  # below PURGE_INTERVAL_SECONDS, so record() never auto-purges in these fixtures
GUILD_ID = 100


def _member(member_id: int, name: str) -> MagicMock:
    member = MagicMock(spec=discord.Member, id=member_id, display_name=name)
    member.name = name
    return member


def _channel(visible=True, raises=False, viewer=None):
    channel = MagicMock()
    if raises:
        channel.permissions_for.side_effect = RuntimeError("boom")
    elif viewer is not None:
        channel.permissions_for.side_effect = lambda user: MagicMock(view_channel=(user is viewer))
    else:
        channel.permissions_for.return_value = MagicMock(view_channel=visible)
    return channel


class TestVisibilityAndExpiry(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        recent_chat.clear()
        self.viewer = MagicMock(id=99)
        self.guild = MagicMock(spec=discord.Guild)
        self.guild.id = GUILD_ID
        self.alice, self.bob = _member(1, "Alice"), _member(2, "Bob")
        self.guild.members = [self.alice, self.bob]
        self.interaction = MagicMock(spec=discord.Interaction)
        self.interaction.guild = self.guild
        self.interaction.user = self.viewer

    def tearDown(self):
        recent_chat.clear()

    def _channels(self, mapping):
        self.guild.get_channel_or_thread.side_effect = lambda channel_id: mapping.get(channel_id)

    async def _names(self, needle=""):
        with patch("autocomplete.time.time", return_value=NOW):
            choices = await autocomplete.rp_target_autocomplete(self.interaction, needle)
        return [c.name for c in choices]

    async def test_a_member_whose_last_message_is_in_a_channel_the_viewer_cannot_see_is_not_ranked(self):
        recent_chat.record(GUILD_ID, 1, 10, NOW - 10, EARLY)    # Alice: newest, but in a hidden channel
        recent_chat.record(GUILD_ID, 2, 20, NOW - 500, EARLY)   # Bob: older, in a visible channel
        self._channels({10: _channel(visible=False), 20: _channel(visible=True)})
        self.assertEqual(await self._names(), ["everyone", "Bob", "Alice"])

    async def test_positive_control_both_visible_ranks_by_recency(self):
        recent_chat.record(GUILD_ID, 1, 10, NOW - 10, EARLY)
        recent_chat.record(GUILD_ID, 2, 20, NOW - 500, EARLY)
        self._channels({10: _channel(visible=True), 20: _channel(visible=True)})
        self.assertEqual(await self._names(), ["everyone", "Alice", "Bob"])

    async def test_a_deleted_channel_does_not_rank_its_chatter(self):
        recent_chat.record(GUILD_ID, 1, 10, NOW - 10, EARLY)
        recent_chat.record(GUILD_ID, 2, 20, NOW - 500, EARLY)
        self._channels({20: _channel(visible=True)})  # channel 10 no longer exists
        self.assertEqual(await self._names(), ["everyone", "Bob", "Alice"])

    async def test_a_permission_error_is_treated_as_not_visible(self):
        recent_chat.record(GUILD_ID, 1, 10, NOW - 10, EARLY)
        recent_chat.record(GUILD_ID, 2, 20, NOW - 500, EARLY)
        self._channels({10: _channel(raises=True), 20: _channel(visible=True)})
        self.assertEqual(await self._names(), ["everyone", "Bob", "Alice"])

    async def test_visibility_is_judged_for_the_viewer_not_for_the_chatter(self):
        recent_chat.record(GUILD_ID, 1, 10, NOW - 500, EARLY)   # Alice older
        recent_chat.record(GUILD_ID, 2, 10, NOW - 10, EARLY)    # Bob newer, same channel
        self._channels({10: _channel(viewer=self.viewer)})       # visible only to the viewer
        self.assertEqual(await self._names(), ["everyone", "Bob", "Alice"])

    async def test_expired_entries_do_not_rank_anyone(self):
        carol, zed = _member(3, "Carol"), _member(4, "Zed")
        self.guild.members = [self.bob, carol, zed]
        recent_chat.record(GUILD_ID, 2, 20, NOW - 60, EARLY)                           # Bob: fresh
        recent_chat.record(GUILD_ID, 4, 20, NOW - recent_chat.TTL_SECONDS - 60, EARLY)  # Zed: expired
        self._channels({20: _channel(visible=True)})
        # Carol never chatted. Expired Zed must NOT be ranked ahead of her.
        self.assertEqual(await self._names(), ["everyone", "Bob", "Carol", "Zed"])


class TestListenerGuards(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        recent_chat.clear()
        self.cog = RPCommands(MagicMock())

    def tearDown(self):
        recent_chat.clear()

    def _message(self, *, user_id=200, bot=False, webhook_id=None, channel=None, guild="default"):
        message = MagicMock(spec=discord.Message)
        message.guild = MagicMock(spec=discord.Guild, id=GUILD_ID) if guild == "default" else guild
        message.author = MagicMock(spec=discord.Member, id=user_id, bot=bot)
        message.channel = channel if channel is not None else MagicMock(id=300, parent_id=None)
        message.webhook_id = webhook_id
        message.created_at.timestamp.return_value = NOW - 5
        return message

    async def _send(self, message, config=None):
        with patch("database.get_guild_config", new_callable=AsyncMock, return_value=config), \
             patch("cogs.rp_commands.time.time", return_value=NOW):
            await self.cog.on_message(message)

    def _recorded(self):
        return set(recent_chat.snapshot(GUILD_ID, NOW))

    async def test_a_normal_message_is_recorded_positive_control(self):
        await self._send(self._message(user_id=200))
        self.assertEqual(self._recorded(), {200})

    async def test_bot_messages_are_not_recorded(self):
        await self._send(self._message(user_id=201, bot=True))
        await self._send(self._message(user_id=200))
        self.assertEqual(self._recorded(), {200})

    async def test_webhook_messages_are_not_recorded(self):
        await self._send(self._message(user_id=201, webhook_id=555))
        await self._send(self._message(user_id=200))
        self.assertEqual(self._recorded(), {200})

    async def test_direct_messages_are_ignored_without_any_error(self):
        with self.assertNoLogs(level="ERROR"):
            await self._send(self._message(guild=None))
        self.assertEqual(self._recorded(), set())

    async def test_a_thread_under_the_honeypot_channel_is_not_recorded(self):
        config = MagicMock(honeypot_channel_id=500)
        thread = MagicMock(id=600, parent_id=500)
        elsewhere = MagicMock(id=700, parent_id=None)
        await self._send(self._message(user_id=201, channel=thread), config)
        await self._send(self._message(user_id=200, channel=elsewhere), config)
        self.assertEqual(self._recorded(), {200})

    async def test_cleanup_failures_never_escape_the_member_and_guild_listeners(self):
        member = MagicMock(id=200)
        member.guild = MagicMock(id=GUILD_ID)
        with patch("recent_chat.forget_user", side_effect=RuntimeError("boom")), self.assertLogs(level="ERROR"):
            await self.cog.on_member_remove(member)
        with patch("recent_chat.forget_guild", side_effect=RuntimeError("boom")), self.assertLogs(level="ERROR"):
            await self.cog.on_guild_remove(MagicMock(id=GUILD_ID))

    async def test_a_recording_failure_never_escapes_on_message(self):
        with patch("recent_chat.record", side_effect=RuntimeError("boom")), self.assertLogs(level="ERROR"):
            await self._send(self._message())


if __name__ == "__main__":
    unittest.main()
