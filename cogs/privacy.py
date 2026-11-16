"""
Privacy cog for handling user data deletion requests (/deletemydata).
"""

from __future__ import annotations

# =============================================================================
# cogs/privacy.py — /deletemydata: checkbox modal and two-step confirmation
# -----------------------------------------------------------------------------
# Imported by:  bot.py              → load_extension("cogs.privacy")
#               tests/test_privacy_cog.py → Privacy, DeleteDataModal,
#                                           DeleteConfirmView
# Imports from: userdata.py         → delete_user_data
#               discord             → discord.ui.Modal, View, CheckboxGroup, Label
#               discord.app_commands → app_commands.command
#               discord.ext.commands → commands.Cog
# =============================================================================

import asyncio
import logging
import discord
from discord import app_commands
from discord.ext import commands

from userdata import delete_user_data

DELETE_CONFIRM_DELAY_SECONDS = 5
FAILURE_TEXT = "Something went wrong. Nothing was deleted."
VALID_CATEGORIES = frozenset({"marriages", "adoptions", "rp_attribution"})


async def _send_failure_notice(interaction: discord.Interaction) -> None:
    """Tell the user nothing was deleted. Never raises."""
    try:
        if not interaction.response.is_done():
            await interaction.response.send_message(FAILURE_TEXT, ephemeral=True)
        else:
            await interaction.followup.send(FAILURE_TEXT, ephemeral=True)
    except discord.HTTPException:
        logging.warning("Could not send the failure notice")


class DeleteConfirmView(discord.ui.View):
    """Second confirmation shown after the modal; the delete button unlocks after a short delay."""

    def __init__(
        self,
        user_id: int,
        marriages: bool,
        adoptions: bool,
        rp_attribution: bool,
    ) -> None:
        super().__init__(timeout=60)
        self.message: discord.Message | None = None
        self.user_id = user_id
        self.marriages = marriages
        self.adoptions = adoptions
        self.rp_attribution = rp_attribution
        self._locked = False
        self._armed = False
        self.delete_permanent.disabled = True
        self._arm_task = asyncio.create_task(self._arm_timer())

    async def _arm_timer(self) -> None:
        try:
            await asyncio.sleep(DELETE_CONFIRM_DELAY_SECONDS)
            self._armed = True
            self.delete_permanent.disabled = False
            if self.message is not None:
                await self.message.edit(view=self)
        except (discord.NotFound, discord.HTTPException):
            pass

    def _stop_arm_timer(self) -> None:
        if not self._arm_task.done():
            self._arm_task.cancel()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                "Only the person who used the command can confirm.",
                ephemeral=True,
            )
            return False
        return True

    async def on_timeout(self) -> None:
        self._stop_arm_timer()
        for item in self.children:
            if hasattr(item, "disabled"):
                item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(content="Timed out. Nothing was deleted.", view=self)
            except (discord.NotFound, discord.HTTPException):
                pass

    @discord.ui.button(label="Delete permanently", style=discord.ButtonStyle.danger, disabled=True)
    async def delete_permanent(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if self._locked:
            await interaction.response.send_message("Already working on it.", ephemeral=True)
            return
        # The delay is enforced here, not only by the disabled button: a crafted
        # interaction can reach this callback while the button looks disabled.
        if not self._armed:
            await interaction.response.send_message(
                "Please wait a moment before confirming.",
                ephemeral=True,
            )
            return
        # Lock before the first await so a second click cannot start a second delete.
        self._locked = True
        self._stop_arm_timer()

        # Acknowledge first: the delete can wait on the database, and an
        # interaction that is not acknowledged within 3 seconds expires.
        try:
            await interaction.response.defer()
        except Exception:
            self._locked = False
            raise

        try:
            await delete_user_data(
                self.user_id,
                marriages=self.marriages,
                adoptions=self.adoptions,
                rp_attribution=self.rp_attribution,
            )
        except Exception:
            self._locked = False
            logging.exception("Failed to delete user data")
            await _send_failure_notice(interaction)
            return

        self.stop()
        try:
            await interaction.edit_original_response(
                content="Done. Your selected data was removed (where any existed).",
                view=None,
            )
        except discord.HTTPException:
            logging.warning("Could not update the confirmation message after deleting user data")

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if self._locked:
            await interaction.response.send_message("Already working on it.", ephemeral=True)
            return
        self._stop_arm_timer()
        self.stop()
        try:
            await interaction.response.edit_message(
                content="Cancelled. Nothing was deleted.",
                view=None,
            )
        except discord.HTTPException:
            pass

    async def on_error(
        self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item
    ) -> None:
        logging.error("Delete-data view error", exc_info=error)
        await _send_failure_notice(interaction)


class DeleteDataModal(discord.ui.Modal):
    """Modal to pick which categories of personal data to remove."""

    def __init__(self) -> None:
        super().__init__(title="Delete my data")
        self.text_display = discord.ui.TextDisplay(
            "This removes records tied to YOUR account and cannot be undone. "
            "Message-activity counts are not covered here: they are removed when you "
            "leave a server. For any other request, contact the operator (see the privacy policy)."
        )
        self.group = discord.ui.CheckboxGroup(
            custom_id="privacy_delete_group",
            required=True,
            min_values=1,
            max_values=3,
            options=[
                discord.CheckboxGroupOption(
                    label="Marriages",
                    value="marriages",
                    description="Marriage record",
                ),
                discord.CheckboxGroupOption(
                    label="Adoptions",
                    value="adoptions",
                    description="Adoption records, as parent or child",
                ),
                discord.CheckboxGroupOption(
                    label="RP attribution",
                    value="rp_attribution",
                    description="Remove my ID from RP entries I added; the entries stay",
                ),
            ],
        )
        self.label = discord.ui.Label(
            text="Select data categories to delete:",
            description="Choose between 1 and 3 categories to remove or anonymize",
            component=self.group,
        )
        self.add_item(self.text_display)
        self.add_item(self.label)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        chosen = {value for value in self.group.values if value in VALID_CATEGORIES}
        if not chosen:
            await interaction.response.send_message(
                "Nothing was selected, so nothing was deleted.",
                ephemeral=True,
            )
            return

        marriages = "marriages" in chosen
        adoptions = "adoptions" in chosen
        rp_attribution = "rp_attribution" in chosen

        lines = ["You have requested deletion of the following data:"]
        if marriages:
            lines.append("• Marriages: This also ends the marriage for your partner.")
        if adoptions:
            lines.append("• Adoptions: This detaches you from your parent and your children, which changes their family trees.")
        if rp_attribution:
            lines.append("• RP attribution: Entries and images stay; only the record of who added them is removed.")
        lines.append("This can't be undone.")

        view = DeleteConfirmView(interaction.user.id, marriages, adoptions, rp_attribution)
        await interaction.response.send_message("\n".join(lines), view=view, ephemeral=True)
        view.message = await interaction.original_response()

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logging.error("Delete-data modal error", exc_info=error)
        await _send_failure_notice(interaction)


class Privacy(commands.Cog):
    """Privacy and data deletion commands."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="deletemydata", description="Delete or anonymize your personal data")
    async def deletemydata(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(DeleteDataModal())


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Privacy(bot))
