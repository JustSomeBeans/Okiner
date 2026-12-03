from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch
import discord

import autocomplete
import recent_chat


class TestTargetAutocomplete(unittest.TestCase):
    def setUp(self) -> None:
        recent_chat.clear()

    def tearDown(self) -> None:
        recent_chat.clear()

    def test_autocomplete_has_no_database(self) -> None:
        self.assertFalse(hasattr(autocomplete, "database"))

    def test_empty_store_alphabetical(self) -> None:
        guild = MagicMock(spec=discord.Guild)
        m1 = MagicMock(spec=discord.Member, id=1, display_name="Charlie")
        m1.name = "Charlie"
        m2 = MagicMock(spec=discord.Member, id=2, display_name="Alice")
        m2.name = "Alice"
        m3 = MagicMock(spec=discord.Member, id=3, display_name="Bob")
        m3.name = "Bob"
        guild.members = [m1, m2, m3]

        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = guild
        interaction.user.id = 99

        with patch("autocomplete.time.time", return_value=1000.0):
            import asyncio
            choices = asyncio.run(autocomplete.rp_target_autocomplete(interaction, ""))

        # Expected: "everyone", then Alice, Bob, Charlie alphabetically
        self.assertEqual(len(choices), 4)
        self.assertEqual(choices[0].name, "everyone")
        self.assertEqual(choices[1].name, "Alice")
        self.assertEqual(choices[2].name, "Bob")
        self.assertEqual(choices[3].name, "Charlie")

    def test_recency_order_with_unseen_alphabetical(self) -> None:
        guild = MagicMock(spec=discord.Guild)
        m1 = MagicMock(spec=discord.Member, id=1, display_name="Charlie")
        m1.name = "Charlie"
        m2 = MagicMock(spec=discord.Member, id=2, display_name="Alice")
        m2.name = "Alice"
        m3 = MagicMock(spec=discord.Member, id=3, display_name="Bob")
        m3.name = "Bob"
        guild.members = [m1, m2, m3]

        ch = MagicMock()
        ch.permissions_for.return_value.view_channel = True
        guild.get_channel_or_thread.return_value = ch

        # Bob (3) chatted at 500, Charlie (1) chatted at 800. Alice (2) unseen.
        # Recents first: Charlie (800), Bob (500), then unseen Alice alphabetically.
        recent_chat.record(guild.id, 3, 10, 500.0, 1000.0)
        recent_chat.record(guild.id, 1, 10, 800.0, 1000.0)

        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = guild
        interaction.user.id = 99

        with patch("autocomplete.time.time", return_value=1000.0):
            import asyncio
            choices = asyncio.run(autocomplete.rp_target_autocomplete(interaction, ""))

        self.assertEqual(choices[0].name, "everyone")
        self.assertEqual(choices[1].name, "Charlie")
        self.assertEqual(choices[2].name, "Bob")
        self.assertEqual(choices[3].name, "Alice")

    def test_typed_text_filters_and_recency(self) -> None:
        guild = MagicMock(spec=discord.Guild)
        m1 = MagicMock(spec=discord.Member, id=1, display_name="TestA")
        m1.name = "TestA"
        m2 = MagicMock(spec=discord.Member, id=2, display_name="TestB")
        m2.name = "TestB"
        guild.members = [m1, m2]

        ch = MagicMock()
        ch.permissions_for.return_value.view_channel = True
        guild.get_channel_or_thread.return_value = ch

        recent_chat.record(guild.id, 1, 10, 200.0, 1000.0)
        recent_chat.record(guild.id, 2, 10, 500.0, 1000.0)

        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = guild
        interaction.user.id = 99

        with patch("autocomplete.time.time", return_value=1000.0):
            import asyncio
            choices = asyncio.run(autocomplete.rp_target_autocomplete(interaction, "test"))

        # Both match "test", TestB is more recent (500 > 200) - no everyone when filtered by non-empty needle
        self.assertEqual(choices[0].name, "TestB")
        self.assertEqual(choices[1].name, "TestA")

    def test_empty_input_everyone_and_recents_cap(self) -> None:
        guild = MagicMock(spec=discord.Guild)
        members = []
        for i in range(30):
            name_str = f"User{i:02d}"
            m = MagicMock(spec=discord.Member, id=i+1, display_name=name_str)
            m.name = name_str
            members.append(m)
        guild.members = members

        ch = MagicMock()
        ch.permissions_for.return_value.view_channel = True
        guild.get_channel_or_thread.return_value = ch

        # Record recent chat for some users
        for i in range(5):
            recent_chat.record(guild.id, i+1, 10, float(100 + i), 1000.0)

        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = guild
        interaction.user.id = 99

        with patch("autocomplete.time.time", return_value=1000.0):
            import asyncio
            choices = asyncio.run(autocomplete.rp_target_autocomplete(interaction, ""))

        self.assertEqual(len(choices), 25)
        self.assertEqual(choices[0].name, "everyone")

    def test_invisible_channels_ignored(self) -> None:
        guild = MagicMock(spec=discord.Guild)
        m1 = MagicMock(spec=discord.Member, id=1, display_name="Alice")
        m1.name = "Alice"
        guild.members = [m1]

        ch = MagicMock()
        ch.permissions_for.return_value.view_channel = False
        guild.get_channel_or_thread.return_value = ch

        recent_chat.record(guild.id, 1, 10, 500.0, 1000.0)

        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = guild
        interaction.user.id = 99

        with patch("autocomplete.time.time", return_value=1000.0):
            import asyncio
            choices = asyncio.run(autocomplete.rp_target_autocomplete(interaction, ""))

        # Alice should be treated as unseen because channel view_channel is False
        self.assertEqual(len(choices), 2)
        self.assertEqual(choices[0].name, "everyone")
        self.assertEqual(choices[1].name, "Alice")

    def test_missing_channels_ignored(self) -> None:
        guild = MagicMock(spec=discord.Guild)
        m1 = MagicMock(spec=discord.Member, id=1, display_name="Alice")
        m1.name = "Alice"
        guild.members = [m1]
        guild.get_channel_or_thread.return_value = None

        recent_chat.record(guild.id, 1, 10, 500.0, 1000.0)

        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = guild
        interaction.user.id = 99

        with patch("autocomplete.time.time", return_value=1000.0):
            import asyncio
            choices = asyncio.run(autocomplete.rp_target_autocomplete(interaction, ""))

        self.assertEqual(len(choices), 2)
        self.assertEqual(choices[0].name, "everyone")
        self.assertEqual(choices[1].name, "Alice")

    def test_viewer_own_chat_ignored(self) -> None:
        guild = MagicMock(spec=discord.Guild)
        m1 = MagicMock(spec=discord.Member, id=99, display_name="Viewer")
        m1.name = "Viewer"
        m2 = MagicMock(spec=discord.Member, id=1, display_name="Alice")
        m2.name = "Alice"
        guild.members = [m1, m2]

        ch = MagicMock()
        ch.permissions_for.return_value.view_channel = True
        guild.get_channel_or_thread.return_value = ch

        recent_chat.record(guild.id, 99, 10, 900.0, 1000.0)
        recent_chat.record(guild.id, 1, 10, 500.0, 1000.0)

        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = guild
        interaction.user.id = 99

        with patch("autocomplete.time.time", return_value=1000.0):
            import asyncio
            choices = asyncio.run(autocomplete.rp_target_autocomplete(interaction, ""))

        # Viewer's own chat does not count for them; Alice is recents, Viewer is unseen alphabetical
        self.assertEqual(choices[0].name, "everyone")
        self.assertEqual(choices[1].name, "Alice")
        self.assertEqual(choices[2].name, "Viewer")

    def test_both_names_match_outranks_recency(self) -> None:
        guild = MagicMock(spec=discord.Guild)
        m1 = MagicMock(spec=discord.Member, id=1, display_name="Bob")
        m1.name = "other"
        m2 = MagicMock(spec=discord.Member, id=2, display_name="Bob")
        m2.name = "bob"
        guild.members = [m1, m2]

        ch = MagicMock()
        ch.permissions_for.return_value.view_channel = True
        guild.get_channel_or_thread.return_value = ch

        # m1 is recent, m2 is unseen
        recent_chat.record(guild.id, 1, 10, 900.0, 1000.0)

        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = guild
        interaction.user.id = 99

        with patch("autocomplete.time.time", return_value=1000.0):
            import asyncio
            choices = asyncio.run(autocomplete.rp_target_autocomplete(interaction, "bob"))

        # Both-names-match tier (m2) outranks recency (m1) - no everyone when filtered by non-empty needle
        self.assertEqual(choices[0].name, "Bob (@bob)")
        self.assertEqual(choices[1].name, "Bob (@other)")

    def test_other_guilds_ignored(self) -> None:
        guild = MagicMock(spec=discord.Guild)
        guild.id = 123
        m1 = MagicMock(spec=discord.Member, id=1, display_name="Alice")
        m1.name = "Alice"
        guild.members = [m1]

        # Record in guild 456
        recent_chat.record(456, 1, 10, 900.0, 1000.0)

        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = guild
        interaction.user.id = 99

        with patch("autocomplete.time.time", return_value=1000.0):
            import asyncio
            choices = asyncio.run(autocomplete.rp_target_autocomplete(interaction, ""))

        self.assertEqual(len(choices), 2)
        self.assertEqual(choices[1].name, "Alice")

    def test_expired_entries_ignored(self) -> None:
        guild = MagicMock(spec=discord.Guild)
        m1 = MagicMock(spec=discord.Member, id=1, display_name="Alice")
        m1.name = "Alice"
        guild.members = [m1]

        ch = MagicMock()
        ch.permissions_for.return_value.view_channel = True
        guild.get_channel_or_thread.return_value = ch

        # Recorded at timestamp 100.0, now is 100000.0 (> TTL_SECONDS = 86400)
        recent_chat.record(guild.id, 1, 10, 100.0, 100000.0)

        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = guild
        interaction.user.id = 99

        with patch("autocomplete.time.time", return_value=100000.0):
            import asyncio
            choices = asyncio.run(autocomplete.rp_target_autocomplete(interaction, ""))

        self.assertEqual(len(choices), 2)
        self.assertEqual(choices[1].name, "Alice")

    def test_store_user_not_in_members_ignored(self) -> None:
        guild = MagicMock(spec=discord.Guild)
        m1 = MagicMock(spec=discord.Member, id=1, display_name="Alice")
        m1.name = "Alice"
        guild.members = [m1]

        ch = MagicMock()
        ch.permissions_for.return_value.view_channel = True
        guild.get_channel_or_thread.return_value = ch

        # User 999 is in recent_chat but not in guild.members
        recent_chat.record(guild.id, 999, 10, 900.0, 1000.0)

        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = guild
        interaction.user.id = 99

        with patch("autocomplete.time.time", return_value=1000.0):
            import asyncio
            choices = asyncio.run(autocomplete.rp_target_autocomplete(interaction, ""))

        self.assertEqual(len(choices), 2)
        self.assertEqual(choices[1].name, "Alice")

    def test_labels_and_string_id_values(self) -> None:
        guild = MagicMock(spec=discord.Guild)
        m1 = MagicMock(spec=discord.Member, id=12345, display_name="Alice")
        m1.name = "alice_real"
        guild.members = [m1]

        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = guild
        interaction.user.id = 99

        with patch("autocomplete.time.time", return_value=1000.0):
            import asyncio
            choices = asyncio.run(autocomplete.rp_target_autocomplete(interaction, ""))

        self.assertEqual(choices[1].name, "Alice (@alice_real)")
        self.assertEqual(choices[1].value, "12345")


if __name__ == "__main__":
    unittest.main()
