from __future__ import annotations

import asyncio
import inspect
import os
import pathlib
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import asqlite
import discord

import database
import migrations
from cogs.privacy import DeleteConfirmView, DeleteDataModal, Privacy, _send_failure_notice
from database import init_connection, set_bot


class StubBot:
    def __init__(self, db_pool):
        self.db_pool = db_pool
        self.wait_until_ready = None


def _http_error(status: int = 500) -> discord.HTTPException:
    return discord.HTTPException(MagicMock(status=status, reason="err"), "boom")


class TestPrivacyCog(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        database._guild_config_cache.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "privacy.db")
        schema_path = pathlib.Path(__file__).resolve().parent.parent / "rp_schema.sql"
        migrations.run_migrations(self.db_path, schema_path.read_text(encoding="utf-8"))
        self.pool = await asqlite.create_pool(self.db_path, size=1, init=init_connection)
        set_bot(StubBot(self.pool))
        self.cog = Privacy(StubBot(self.pool))

    async def asyncTearDown(self):
        await self.pool.close()
        self.temp_dir.cleanup()
        database._guild_config_cache.clear()

    # ----- helpers -------------------------------------------------------

    def _click(self, user_id: int = 123):
        interaction = MagicMock(spec=discord.Interaction)
        interaction.user.id = user_id
        interaction.response = MagicMock()
        interaction.response.defer = AsyncMock()
        interaction.response.send_message = AsyncMock()
        interaction.response.edit_message = AsyncMock()
        interaction.response.is_done = MagicMock(return_value=True)
        interaction.followup = MagicMock()
        interaction.followup.send = AsyncMock()
        interaction.edit_original_response = AsyncMock()
        return interaction

    async def _armed_view(self, user_id: int = 123, **flags):
        flags.setdefault("marriages", True)
        view = DeleteConfirmView(
            user_id,
            marriages=flags.get("marriages", False),
            adoptions=flags.get("adoptions", False),
            rp_attribution=flags.get("rp_attribution", False),
        )
        await asyncio.sleep(0.05)
        return view

    async def _seed_and_run(self, **flags):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO marriages (spouse1_id, spouse2_id) VALUES (123, 999)")
            await conn.execute("INSERT INTO children (child_id, parent_id) VALUES (123, 456)")
            await conn.execute("INSERT INTO rp_types (guild_id, type) VALUES (1, 'hug')")
            await conn.execute(
                "INSERT INTO roleplay_entries (user_id, guild_id, type, case_type, url, texts) "
                "VALUES (123, 1, 'hug', 'standard', 'u', 't')"
            )
            await conn.commit()
        with patch("cogs.privacy.DELETE_CONFIRM_DELAY_SECONDS", 0.01):
            view = DeleteConfirmView(
                123,
                marriages=flags.get("marriages", False),
                adoptions=flags.get("adoptions", False),
                rp_attribution=flags.get("rp_attribution", False),
            )
            await asyncio.sleep(0.05)
            await view.delete_permanent.callback(self._click())
            view.stop()
        async with self.pool.acquire() as conn:
            cur = await conn.execute("SELECT COUNT(*) FROM marriages")
            marriages = (await cur.fetchone())[0]
            cur = await conn.execute("SELECT COUNT(*) FROM children")
            children = (await cur.fetchone())[0]
            cur = await conn.execute("SELECT user_id FROM roleplay_entries")
            rp = [row[0] for row in await cur.fetchall()]
        return marriages, children, rp

    # ----- modal and command ---------------------------------------------

    async def test_modal_limits_and_structure(self):
        modal = DeleteDataModal()
        self.assertLessEqual(len(modal.title), 45)
        self.assertLessEqual(len(modal.text_display.content), 4000)
        self.assertLessEqual(len(modal.label.text), 45)
        self.assertIsNotNone(modal.label.description)
        self.assertLessEqual(len(modal.label.description), 100)

        group = modal.group
        self.assertEqual(group.min_values, 1)
        self.assertEqual(group.max_values, 3)
        self.assertTrue(group.required)

        options = group.options
        self.assertEqual(len(options), 3)
        self.assertEqual({o.value for o in options}, {"marriages", "adoptions", "rp_attribution"})
        for opt in options:
            self.assertLessEqual(len(opt.label), 100)
            self.assertLessEqual(len(opt.value), 100)
            if opt.description:
                self.assertLessEqual(len(opt.description), 100)
            self.assertFalse(opt.default)

    async def test_command_sends_modal_and_writes_nothing(self):
        interaction = MagicMock(spec=discord.Interaction)
        interaction.response = MagicMock()
        interaction.response.send_modal = AsyncMock()
        with patch("cogs.privacy.delete_user_data", new_callable=AsyncMock) as mock_delete:
            await self.cog.deletemydata.callback(self.cog, interaction)
        interaction.response.send_modal.assert_awaited_once()
        self.assertIsInstance(interaction.response.send_modal.call_args[0][0], DeleteDataModal)
        mock_delete.assert_not_awaited()

    async def test_empty_submit_gives_nothing_selected(self):
        modal = DeleteDataModal()
        modal.group._values = []
        interaction = MagicMock(spec=discord.Interaction)
        interaction.response = MagicMock()
        interaction.response.send_message = AsyncMock()
        await modal.on_submit(interaction)
        interaction.response.send_message.assert_awaited_once()
        self.assertIn("Nothing was selected", interaction.response.send_message.call_args.args[0])
        self.assertNotIn("view", interaction.response.send_message.call_args.kwargs)

    async def test_unknown_values_are_ignored(self):
        modal = DeleteDataModal()
        modal.group._values = ["member_behavior", "everything"]
        interaction = MagicMock(spec=discord.Interaction)
        interaction.response = MagicMock()
        interaction.response.send_message = AsyncMock()
        await modal.on_submit(interaction)
        self.assertIn("Nothing was selected", interaction.response.send_message.call_args.args[0])

    async def test_submit_with_selection_and_arming(self):
        with patch("cogs.privacy.DELETE_CONFIRM_DELAY_SECONDS", 0.01):
            modal = DeleteDataModal()
            modal.group._values = ["marriages", "adoptions"]
            interaction = self._click(user_id=123)
            interaction.original_response = AsyncMock(return_value=MagicMock(edit=AsyncMock()))

            await modal.on_submit(interaction)
            interaction.response.send_message.assert_awaited_once()
            self.assertTrue(interaction.response.send_message.call_args.kwargs.get("ephemeral"))
            view = interaction.response.send_message.call_args.kwargs["view"]
            self.assertIsInstance(view, DeleteConfirmView)
            self.assertTrue(view.delete_permanent.disabled)

            await asyncio.sleep(0.05)
            self.assertFalse(view.delete_permanent.disabled)
            view.stop()

    async def test_confirm_text_partner_mention(self):
        for chosen, expect_partner in ((["marriages"], True), (["adoptions"], False)):
            modal = DeleteDataModal()
            modal.group._values = chosen
            interaction = self._click()
            interaction.original_response = AsyncMock(return_value=MagicMock())
            await modal.on_submit(interaction)
            content = interaction.response.send_message.call_args.args[0]
            self.assertEqual("partner" in content, expect_partner)
            interaction.response.send_message.call_args.kwargs["view"].stop()

    # ----- confirmation view ---------------------------------------------

    async def test_delete_before_arming_refused(self):
        with patch("cogs.privacy.DELETE_CONFIRM_DELAY_SECONDS", 5.0), \
             patch("cogs.privacy.delete_user_data", new_callable=AsyncMock) as mock_delete:
            view = DeleteConfirmView(123, marriages=True, adoptions=False, rp_attribution=False)
            interaction = self._click()
            await view.delete_permanent.callback(interaction)
            interaction.response.send_message.assert_awaited_once()
            self.assertIn("Please wait a moment", interaction.response.send_message.call_args.args[0])
            mock_delete.assert_not_awaited()
            interaction.response.defer.assert_not_awaited()
            view.stop()

    async def test_arming_waits_for_the_delay(self):
        with patch("cogs.privacy.DELETE_CONFIRM_DELAY_SECONDS", 0.2):
            view = DeleteConfirmView(123, marriages=True, adoptions=False, rp_attribution=False)
            await asyncio.sleep(0.05)
            self.assertFalse(view._armed)
            self.assertTrue(view.delete_permanent.disabled)
            await asyncio.sleep(0.25)
            self.assertTrue(view._armed)
            self.assertFalse(view.delete_permanent.disabled)
            view.stop()

    async def test_arming_edits_the_message_so_the_button_unlocks(self):
        with patch("cogs.privacy.DELETE_CONFIRM_DELAY_SECONDS", 0.01):
            view = DeleteConfirmView(123, marriages=True, adoptions=False, rp_attribution=False)
            view.message = MagicMock(spec=discord.Message)
            view.message.edit = AsyncMock()
            await asyncio.sleep(0.05)
            view.message.edit.assert_awaited_once()
            self.assertIs(view.message.edit.call_args.kwargs["view"], view)
            view.stop()

    async def test_delete_after_arming_removes_chosen(self):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO marriages (spouse1_id, spouse2_id) VALUES (123, 999)")
            await conn.execute("INSERT INTO marriages (spouse1_id, spouse2_id) VALUES (789, 888)")
            await conn.execute("INSERT INTO children (child_id, parent_id) VALUES (123, 456)")
            await conn.execute("INSERT INTO member_behavior (guild_id, user_id, joined_at) VALUES (1, 123, 100)")
            await conn.commit()

        with patch("cogs.privacy.DELETE_CONFIRM_DELAY_SECONDS", 0.01):
            view = DeleteConfirmView(123, marriages=True, adoptions=True, rp_attribution=False)
            await asyncio.sleep(0.05)
            interaction = self._click()
            await view.delete_permanent.callback(interaction)
            interaction.response.defer.assert_awaited_once()
            interaction.edit_original_response.assert_awaited_once()
            self.assertIn("Done", interaction.edit_original_response.call_args.kwargs["content"])
            self.assertTrue(view.is_finished())

        async with self.pool.acquire() as conn:
            cur = await conn.execute("SELECT spouse1_id, spouse2_id FROM marriages")
            rows = await cur.fetchall()
            self.assertEqual([tuple(r) for r in rows], [(789, 888)])
            cur = await conn.execute("SELECT COUNT(*) FROM children WHERE child_id = 123 OR parent_id = 123")
            self.assertEqual((await cur.fetchone())[0], 0)
            cur = await conn.execute("SELECT COUNT(*) FROM member_behavior WHERE user_id = 123")
            self.assertEqual((await cur.fetchone())[0], 1)

    async def test_only_marriages_chosen(self):
        self.assertEqual(await self._seed_and_run(marriages=True), (0, 1, [123]))

    async def test_only_adoptions_chosen(self):
        self.assertEqual(await self._seed_and_run(adoptions=True), (1, 0, [123]))

    async def test_only_rp_attribution_chosen(self):
        self.assertEqual(await self._seed_and_run(rp_attribution=True), (1, 1, [0]))

    async def test_double_click_calls_delete_once(self):
        with patch("cogs.privacy.DELETE_CONFIRM_DELAY_SECONDS", 0.01), \
             patch("cogs.privacy.delete_user_data", new_callable=AsyncMock) as mock_delete:
            view = await self._armed_view()
            await view.delete_permanent.callback(self._click())
            second = self._click()
            await view.delete_permanent.callback(second)
            mock_delete.assert_awaited_once()
            second.response.send_message.assert_awaited_once()
            self.assertIn("Already working", second.response.send_message.call_args.args[0])
            view.stop()

    async def test_concurrent_clicks_delete_once(self):
        async def slow(*args, **kwargs):
            await asyncio.sleep(0.01)

        with patch("cogs.privacy.DELETE_CONFIRM_DELAY_SECONDS", 0.01), \
             patch("cogs.privacy.delete_user_data", new_callable=AsyncMock) as mock_delete:
            view = await self._armed_view()
            first, second = self._click(), self._click()
            first.response.defer = AsyncMock(side_effect=slow)
            second.response.defer = AsyncMock(side_effect=slow)
            await asyncio.gather(
                view.delete_permanent.callback(first),
                view.delete_permanent.callback(second),
            )
            mock_delete.assert_awaited_once()
            view.stop()

    async def test_delete_failure_resets_and_retries(self):
        user_id = 987654321
        with patch("cogs.privacy.DELETE_CONFIRM_DELAY_SECONDS", 0.01), \
             patch("cogs.privacy.delete_user_data", new_callable=AsyncMock, side_effect=Exception("DB error")) as mock_delete:
            view = await self._armed_view(user_id=user_id)
            interaction = self._click(user_id=user_id)
            with self.assertLogs(level="ERROR") as logs:
                await view.delete_permanent.callback(interaction)
            self.assertFalse(any(str(user_id) in line for line in logs.output))
            interaction.followup.send.assert_awaited_once()
            text = interaction.followup.send.call_args.args[0]
            self.assertIn("Nothing was deleted", text)
            self.assertNotIn("Done", text)
            interaction.edit_original_response.assert_not_awaited()
            self.assertFalse(view._locked)

            mock_delete.side_effect = None
            retry = self._click(user_id=user_id)
            await view.delete_permanent.callback(retry)
            self.assertEqual(mock_delete.await_count, 2)
            retry.edit_original_response.assert_awaited_once()
            view.stop()

    async def test_success_not_reported_as_failure_when_edit_fails(self):
        with patch("cogs.privacy.DELETE_CONFIRM_DELAY_SECONDS", 0.01), \
             patch("cogs.privacy.delete_user_data", new_callable=AsyncMock) as mock_delete:
            view = await self._armed_view()
            interaction = self._click()
            interaction.edit_original_response = AsyncMock(side_effect=_http_error())
            with self.assertLogs(level="WARNING"):
                await view.delete_permanent.callback(interaction)
            mock_delete.assert_awaited_once()
            interaction.followup.send.assert_not_awaited()
            interaction.response.send_message.assert_not_awaited()
            self.assertTrue(view.is_finished())

    async def test_defer_failure_unlocks_and_deletes_nothing(self):
        with patch("cogs.privacy.DELETE_CONFIRM_DELAY_SECONDS", 0.01), \
             patch("cogs.privacy.delete_user_data", new_callable=AsyncMock) as mock_delete:
            view = await self._armed_view()
            interaction = self._click()
            interaction.response.defer = AsyncMock(side_effect=_http_error(404))
            with self.assertRaises(discord.HTTPException):
                await view.delete_permanent.callback(interaction)
            mock_delete.assert_not_awaited()
            self.assertFalse(view._locked)
            view.stop()

    async def test_interaction_check_rejects_non_owner(self):
        view = DeleteConfirmView(123, marriages=True, adoptions=False, rp_attribution=False)
        interaction = self._click(user_id=999)
        self.assertFalse(await view.interaction_check(interaction))
        interaction.response.send_message.assert_awaited_once()
        self.assertIn("Only the person", interaction.response.send_message.call_args.args[0])
        self.assertTrue(await view.interaction_check(self._click(user_id=123)))
        view.stop()

    async def test_cancel_deletes_nothing(self):
        with patch("cogs.privacy.DELETE_CONFIRM_DELAY_SECONDS", 0.01), \
             patch("cogs.privacy.delete_user_data", new_callable=AsyncMock) as mock_delete:
            view = DeleteConfirmView(123, marriages=True, adoptions=False, rp_attribution=False)
            interaction = self._click()
            await view.cancel_button.callback(interaction)
            interaction.response.edit_message.assert_awaited_once()
            self.assertIn("Cancelled", interaction.response.edit_message.call_args.kwargs["content"])
            self.assertTrue(view.is_finished())
            mock_delete.assert_not_awaited()

    async def test_cancel_refused_while_deleting(self):
        view = DeleteConfirmView(123, marriages=True, adoptions=False, rp_attribution=False)
        view._locked = True
        interaction = self._click()
        await view.cancel_button.callback(interaction)
        interaction.response.edit_message.assert_not_awaited()
        interaction.response.send_message.assert_awaited_once()
        self.assertFalse(view.is_finished())
        view._locked = False
        view.stop()

    async def test_timeout_disables_buttons_and_deletes_nothing(self):
        with patch("cogs.privacy.DELETE_CONFIRM_DELAY_SECONDS", 5.0), \
             patch("cogs.privacy.delete_user_data", new_callable=AsyncMock) as mock_delete:
            view = DeleteConfirmView(123, marriages=True, adoptions=False, rp_attribution=False)
            view.message = MagicMock(spec=discord.Message)
            view.message.edit = AsyncMock()
            await view.on_timeout()
            view.message.edit.assert_awaited_once()
            self.assertIn("Timed out", view.message.edit.call_args.kwargs["content"])
            for item in view.children:
                self.assertTrue(item.disabled)
            await asyncio.sleep(0)
            self.assertTrue(view._arm_task.done())
            mock_delete.assert_not_awaited()

    # ----- error handling ------------------------------------------------

    async def test_on_error_handlers_reply_and_never_raise(self):
        modal = DeleteDataModal()
        view = DeleteConfirmView(123, marriages=True, adoptions=False, rp_attribution=False)
        interaction = self._click()
        interaction.response.is_done = MagicMock(return_value=False)

        with self.assertLogs(level="ERROR"):
            await modal.on_error(interaction, Exception("test"))
        interaction.response.send_message.assert_awaited_once()
        self.assertIn("Nothing was deleted", interaction.response.send_message.call_args.args[0])

        interaction.response.send_message.reset_mock()
        with self.assertLogs(level="ERROR"):
            await view.on_error(interaction, Exception("test"), view.cancel_button)
        interaction.response.send_message.assert_awaited_once()
        view.stop()

    async def test_error_handler_signatures_match_library(self):
        self.assertEqual(
            len(inspect.signature(DeleteConfirmView.on_error).parameters),
            len(inspect.signature(discord.ui.View.on_error).parameters),
        )
        self.assertEqual(
            len(inspect.signature(DeleteDataModal.on_error).parameters),
            len(inspect.signature(discord.ui.Modal.on_error).parameters),
        )

    async def test_failure_notice_never_raises(self):
        interaction = self._click()
        interaction.response.is_done = MagicMock(return_value=False)
        interaction.response.send_message = AsyncMock(side_effect=_http_error(404))
        with self.assertLogs(level="WARNING"):
            await _send_failure_notice(interaction)

        interaction.response.is_done = MagicMock(return_value=True)
        interaction.followup.send = AsyncMock(side_effect=_http_error(404))
        with self.assertLogs(level="WARNING"):
            await _send_failure_notice(interaction)


if __name__ == "__main__":
    unittest.main()
