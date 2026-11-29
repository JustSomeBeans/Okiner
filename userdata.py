"""
Module for deleting or anonymizing user data across various tables.

Activity data (member_behavior) is deliberately excluded from user data deletion
requests for security and auditing purposes (it is removed automatically when a member
leaves the guild or the bot is removed).
Roleplay entries (roleplay_entries) are only anonymized (user_id set to 0), never deleted.
"""

from __future__ import annotations

# =============================================================================
# userdata.py — User data deletion and anonymization functions
# -----------------------------------------------------------------------------
# Imported by:  tests/test_userdata.py        → delete_user_data
#               the /deletemydata cog (to be added in task B2)
# Imports from: database.py                   → execute_batch
# =============================================================================

import database


async def delete_user_data(
    user_id: int,
    *,
    marriages: bool = False,
    adoptions: bool = False,
    rp_attribution: bool = False,
) -> None:
    """Delete or anonymize specified user data categories."""
    if user_id <= 0:
        raise ValueError("user_id must be a positive integer.")
    if not (marriages or adoptions or rp_attribution):
        raise ValueError("At least one data category must be selected.")

    statements: list[tuple[str, list[tuple]]] = []
    if marriages:
        statements.append(
            (
                "DELETE FROM marriages WHERE spouse1_id = ? OR spouse2_id = ?",
                [(user_id, user_id)],
            )
        )
    if adoptions:
        statements.append(
            (
                "DELETE FROM children WHERE child_id = ? OR parent_id = ?",
                [(user_id, user_id)],
            )
        )
    if rp_attribution:
        statements.append(
            (
                "UPDATE roleplay_entries SET user_id = 0 WHERE user_id = ?",
                [(user_id,)],
            )
        )

    await database.execute_batch(statements)
