from __future__ import annotations

import unittest
from unittest.mock import MagicMock, AsyncMock, patch
import discord
from discord.ext import commands

import recent_chat
from cogs.rp_commands import RPCommands


class TestRecentChatListeners(unittest.TestCase):
    def setUp(self) -> None:
        recent_chat.clear()

    def tearDown(self) -> None:
        recent_chat.clear()

    def test_on_message_records_normal_message(self) -> None:
        bot = MagicMock(spec=commands.Bot)
        cog = RPCommands(bot)

        guild = MagicMock(spec=discord.Guild, id=100)
        author = MagicMock(spec=discord.Member, id=200, bot=False)
        channel = MagicMock(spec=discord.TextChannel, id=300)
        message = MagicMock(spec=discord.Message)
        message.guild = guild
        message.author = author
        message.channel = channel
        message.webhook_id = None
        message.created_at.timestamp.return_value = 12345.0

        with patch("database.get_guild_config", new_callable=AsyncMock) as mock_cfg, \
             patch("cogs.rp_commands.time.time", return_value=12350.0):
            mock_cfg.return_value = MagicMock(honeypot_channel_id=None)

            import asyncio
            asyncio.run(cog.on_message(message))

        snap = recent_chat.snapshot(100, 12350.0)
        self.assertIn(200, snap)
        self.assertEqual(snap[200], (12345.0, 300))

    def test_on_message_ignores_bots_webhooks_dms(self) -> None:
        bot = MagicMock(spec=commands.Bot)
        cog = RPCommands(bot)

        # 1. Bot author
        m1 = MagicMock(spec=discord.Message, guild=MagicMock(), author=MagicMock(bot=True), webhook_id=None)
        # 2. Webhook message
        m2 = MagicMock(spec=discord.Message, guild=MagicMock(), author=MagicMock(bot=False), webhook_id=123)
        # 3. DM (guild is None)
        m3 = MagicMock(spec=discord.Message, guild=None, author=MagicMock(bot=False), webhook_id=None)

        for m in [m1, m2, m3]:
            import asyncio
            asyncio.run(cog.on_message(m))

        self.assertEqual(recent_chat.snapshot(100, 1000.0), {})

    def test_on_message_ignores_honeypot_and_parent(self) -> None:
        bot = MagicMock(spec=commands.Bot)
        cog = RPCommands(bot)

        guild = MagicMock(spec=discord.Guild, id=100)
        author = MagicMock(spec=discord.Member, id=200, bot=False)

        # Direct honeypot channel
        ch1 = MagicMock(id=500, parent_id=None)
        # Thread whose parent is honeypot
        ch2 = MagicMock(id=600, parent_id=500)

        for ch in [ch1, ch2]:
            message = MagicMock(spec=discord.Message)
            message.guild = guild
            message.author = author
            message.channel = ch
            message.webhook_id = None
            message.created_at.timestamp.return_value = 12345.0

            with patch("database.get_guild_config", new_callable=AsyncMock) as mock_cfg:
                cfg = MagicMock()
                cfg.honeypot_channel_id = 500
                mock_cfg.return_value = cfg

                import asyncio
                asyncio.run(cog.on_message(message))

        self.assertEqual(recent_chat.snapshot(100, 10000.0), {})

    def test_on_message_records_when_config_none(self) -> None:
        bot = MagicMock(spec=commands.Bot)
        cog = RPCommands(bot)

        guild = MagicMock(spec=discord.Guild, id=100)
        author = MagicMock(spec=discord.Member, id=200, bot=False)
        channel = MagicMock(spec=discord.TextChannel, id=300)
        message = MagicMock(spec=discord.Message)
        message.guild = guild
        message.author = author
        message.channel = channel
        message.webhook_id = None
        message.created_at.timestamp.return_value = 12345.0

        with patch("database.get_guild_config", new_callable=AsyncMock) as mock_cfg, \
             patch("cogs.rp_commands.time.time", return_value=12350.0):
            mock_cfg.return_value = None

            import asyncio
            asyncio.run(cog.on_message(message))

        snap = recent_chat.snapshot(100, 12350.0)
        self.assertIn(200, snap)

    def test_on_message_failing_config_logs_no_ids(self) -> None:
        bot = MagicMock(spec=commands.Bot)
        cog = RPCommands(bot)

        guild = MagicMock(spec=discord.Guild, id=987654)
        author = MagicMock(spec=discord.Member, id=123456, bot=False)
        channel = MagicMock(spec=discord.TextChannel, id=555555)
        message = MagicMock(spec=discord.Message)
        message.guild = guild
        message.author = author
        message.channel = channel
        message.webhook_id = None

        with patch("database.get_guild_config", new_callable=AsyncMock) as mock_cfg:
            mock_cfg.side_effect = RuntimeError("DB connection failed")

            with self.assertLogs("root", level="ERROR") as cm:
                import asyncio
                asyncio.run(cog.on_message(message))

        # Ensure no IDs appear in logs
        log_output = " ".join(cm.output)
        self.assertNotIn("987654", log_output)
        self.assertNotIn("123456", log_output)
        self.assertNotIn("555555", log_output)
        self.assertEqual(recent_chat.snapshot(987654, 1000.0), {})

    def test_on_member_remove_forgets_user(self) -> None:
        bot = MagicMock(spec=commands.Bot)
        cog = RPCommands(bot)

        recent_chat.record(100, 200, 300, 100.0, 1000.0)
        recent_chat.record(100, 201, 300, 100.0, 1000.0)

        member = MagicMock(spec=discord.Member, id=200)
        member.guild.id = 100

        import asyncio
        asyncio.run(cog.on_member_remove(member))

        snap = recent_chat.snapshot(100, 1000.0)
        self.assertNotIn(200, snap)
        self.assertIn(201, snap)

    def test_on_guild_remove_forgets_guild(self) -> None:
        bot = MagicMock(spec=commands.Bot)
        cog = RPCommands(bot)

        recent_chat.record(100, 200, 300, 100.0, 1000.0)
        recent_chat.record(101, 200, 300, 100.0, 1000.0)

        guild = MagicMock(spec=discord.Guild, id=100)

        import asyncio
        asyncio.run(cog.on_guild_remove(guild))

        self.assertEqual(recent_chat.snapshot(100, 1000.0), {})
        self.assertIn(200, recent_chat.snapshot(101, 1000.0))

    def test_listeners_never_raise(self) -> None:
        bot = MagicMock(spec=commands.Bot)
        cog = RPCommands(bot)

        # Pass malformed objects to ensure no exceptions escape
        import asyncio
        asyncio.run(cog.on_message(None))
        asyncio.run(cog.on_member_remove(None))
        asyncio.run(cog.on_guild_remove(None))


if __name__ == "__main__":
    unittest.main()
