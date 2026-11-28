from __future__ import annotations

import unittest
import discord
from discord.ext import commands
from cogs.privacy import Privacy
import cogs.privacy


class TestPrivacyRegistration(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        if hasattr(self, "bot") and self.bot:
            await self.bot.close()

    async def test_privacy_cog_add_cog(self):
        self.bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
        await self.bot.add_cog(Privacy(self.bot))
        self.assertIsNotNone(self.bot.tree.get_command("deletemydata"))
        self.assertIn("Privacy", self.bot.cogs)

    async def test_privacy_setup_function(self):
        self.bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
        await cogs.privacy.setup(self.bot)
        self.assertIsNotNone(self.bot.tree.get_command("deletemydata"))
        self.assertIn("Privacy", self.bot.cogs)


if __name__ == "__main__":
    unittest.main()
