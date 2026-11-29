from __future__ import annotations

import tempfile
import pathlib
import os
import unittest
import asqlite
import sqlite3

import migrations
import database
from database import init_connection, set_bot
from userdata import delete_user_data


class StubBot:
    def __init__(self, db_pool):
        self.db_pool = db_pool
        self.wait_until_ready = None


class TestUserData(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        database._guild_config_cache.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "userdata.db")
        schema_path = pathlib.Path(__file__).resolve().parent.parent / "rp_schema.sql"
        self.schema_sql = schema_path.read_text(encoding="utf-8")
        migrations.run_migrations(self.db_path, self.schema_sql)
        self.pool = await asqlite.create_pool(self.db_path, size=1, init=init_connection)
        self.stub_bot = StubBot(self.pool)
        set_bot(self.stub_bot)

    async def asyncTearDown(self):
        await self.pool.close()
        self.temp_dir.cleanup()
        database._guild_config_cache.clear()

    async def test_validation_errors(self):
        # ValueError for user_id <= 0 or no categories
        with self.assertRaises(ValueError):
            await delete_user_data(0, marriages=True)
        with self.assertRaises(ValueError):
            await delete_user_data(-5, marriages=True)
        with self.assertRaises(ValueError):
            await delete_user_data(10)

        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO marriages (spouse1_id, spouse2_id) VALUES (10, 20)")
            await conn.commit()
            cursor = await conn.execute("SELECT COUNT(*) FROM marriages")
            self.assertEqual((await cursor.fetchone())[0], 1)

        # Nothing changed when ValueError is raised
        with self.assertRaises(ValueError):
            await delete_user_data(0, marriages=True)

        async with self.pool.acquire() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM marriages")
            self.assertEqual((await cursor.fetchone())[0], 1)

    async def test_category_marriages_alone(self):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO marriages (spouse1_id, spouse2_id) VALUES (10, 20)")
            await conn.execute("INSERT INTO marriages (spouse1_id, spouse2_id) VALUES (30, 40)")
            await conn.execute("INSERT INTO children (child_id, parent_id) VALUES (10, 30)")
            await conn.execute("INSERT INTO rp_types (guild_id, type) VALUES (1, 'hug')")
            await conn.execute(
                "INSERT INTO roleplay_entries (user_id, guild_id, type, case_type, url, texts) VALUES (10, 1, 'hug', 'standard', 'u', 't')"
            )
            await conn.execute("INSERT INTO member_behavior (guild_id, user_id, joined_at) VALUES (1, 10, 100)")
            await conn.commit()

        await delete_user_data(10, marriages=True)

        async with self.pool.acquire() as conn:
            # Marriage for user 10 removed, other marriage (30, 40) untouched
            cursor = await conn.execute("SELECT spouse1_id, spouse2_id FROM marriages")
            rows = await cursor.fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(tuple(rows[0]), (30, 40))

            # Children, roleplay_entries, and member_behavior untouched for user 10
            cursor = await conn.execute("SELECT COUNT(*) FROM children WHERE child_id = 10 OR parent_id = 10")
            self.assertEqual((await cursor.fetchone())[0], 1)
            cursor = await conn.execute("SELECT user_id FROM roleplay_entries WHERE user_id = 10")
            self.assertEqual((await cursor.fetchone())[0], 10)
            cursor = await conn.execute("SELECT COUNT(*) FROM member_behavior WHERE user_id = 10")
            self.assertEqual((await cursor.fetchone())[0], 1)

    async def test_category_adoptions_alone(self):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO marriages (spouse1_id, spouse2_id) VALUES (10, 20)")
            await conn.execute("INSERT INTO children (child_id, parent_id) VALUES (10, 30)")
            await conn.execute("INSERT INTO children (child_id, parent_id) VALUES (50, 60)")
            await conn.execute("INSERT INTO member_behavior (guild_id, user_id, joined_at) VALUES (1, 10, 100)")
            await conn.commit()

        await delete_user_data(10, adoptions=True)

        async with self.pool.acquire() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM marriages")
            self.assertEqual((await cursor.fetchone())[0], 1)
            cursor = await conn.execute("SELECT child_id, parent_id FROM children")
            rows = await cursor.fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(tuple(rows[0]), (50, 60))
            cursor = await conn.execute("SELECT COUNT(*) FROM member_behavior WHERE user_id = 10")
            self.assertEqual((await cursor.fetchone())[0], 1)

    async def test_category_rp_attribution_alone(self):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO rp_types (guild_id, type) VALUES (1, 'hug')")
            await conn.execute(
                "INSERT INTO roleplay_entries (user_id, guild_id, type, case_type, url, texts, action_texts) VALUES (10, 1, 'hug', 'standard', 'http://url1', 'text1', 'action1')"
            )
            await conn.execute(
                "INSERT INTO roleplay_entries (user_id, guild_id, type, case_type, url, texts, action_texts) VALUES (20, 1, 'hug', 'standard', 'http://url2', 'text2', 'action2')"
            )
            await conn.execute("INSERT INTO member_behavior (guild_id, user_id, joined_at) VALUES (1, 10, 100)")
            await conn.commit()

        await delete_user_data(10, rp_attribution=True)

        async with self.pool.acquire() as conn:
            cursor = await conn.execute("SELECT user_id, url, texts, action_texts FROM roleplay_entries ORDER BY url")
            rows = await cursor.fetchall()
            self.assertEqual(len(rows), 2)
            # User 10 entry anonymized to user_id 0, keeping text/url/action_texts
            self.assertEqual(tuple(rows[0]), (0, 'http://url1', 'text1', 'action1'))
            # User 20 entry untouched
            self.assertEqual(tuple(rows[1]), (20, 'http://url2', 'text2', 'action2'))
            cursor = await conn.execute("SELECT COUNT(*) FROM member_behavior WHERE user_id = 10")
            self.assertEqual((await cursor.fetchone())[0], 1)

    async def test_all_three_categories(self):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO marriages (spouse1_id, spouse2_id) VALUES (10, 20)")
            await conn.execute("INSERT INTO children (child_id, parent_id) VALUES (30, 10)")
            await conn.execute("INSERT INTO rp_types (guild_id, type) VALUES (1, 'hug')")
            await conn.execute(
                "INSERT INTO roleplay_entries (user_id, guild_id, type, case_type, url, texts) VALUES (10, 1, 'hug', 'standard', 'u', 't')"
            )
            await conn.execute("INSERT INTO member_behavior (guild_id, user_id, joined_at) VALUES (1, 10, 100)")
            await conn.commit()

        await delete_user_data(10, marriages=True, adoptions=True, rp_attribution=True)

        async with self.pool.acquire() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM marriages")
            self.assertEqual((await cursor.fetchone())[0], 0)
            cursor = await conn.execute("SELECT COUNT(*) FROM children")
            self.assertEqual((await cursor.fetchone())[0], 0)
            cursor = await conn.execute("SELECT user_id FROM roleplay_entries")
            self.assertEqual((await cursor.fetchone())[0], 0)
            # member_behavior remains
            cursor = await conn.execute("SELECT COUNT(*) FROM member_behavior WHERE user_id = 10")
            self.assertEqual((await cursor.fetchone())[0], 1)

    async def test_atomicity_rollback(self):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO marriages (spouse1_id, spouse2_id) VALUES (10, 20)")
            await conn.execute("INSERT INTO rp_types (guild_id, type) VALUES (1, 'hug')")
            await conn.execute(
                "INSERT INTO roleplay_entries (user_id, guild_id, type, case_type, url, texts) VALUES (10, 1, 'hug', 'standard', 'u', 't')"
            )
            # Create a BEFORE UPDATE trigger on roleplay_entries that raises ABORT
            await conn.execute("""
                CREATE TRIGGER trg_abort_update BEFORE UPDATE ON roleplay_entries
                BEGIN
                    SELECT RAISE(ABORT, 'forced abort');
                END;
            """)
            await conn.commit()

        # Calling delete_user_data with marriages and rp_attribution should trigger abort and rollback marriage deletion
        with self.assertRaises(sqlite3.IntegrityError):
            await delete_user_data(10, marriages=True, rp_attribution=True)

        async with self.pool.acquire() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM marriages")
            self.assertEqual((await cursor.fetchone())[0], 1)

    async def test_marriage_removed_larger_id_spouse2(self):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO marriages (spouse1_id, spouse2_id) VALUES (10, 20)")
            await conn.execute("INSERT INTO marriages (spouse1_id, spouse2_id) VALUES (30, 40)")
            await conn.commit()

        await delete_user_data(20, marriages=True)

        async with self.pool.acquire() as conn:
            cursor = await conn.execute("SELECT spouse1_id, spouse2_id FROM marriages")
            rows = await cursor.fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(tuple(rows[0]), (30, 40))

    async def test_adoption_removed_parent_only(self):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO children (child_id, parent_id) VALUES (10, 30)")
            await conn.execute("INSERT INTO children (child_id, parent_id) VALUES (50, 60)")
            await conn.commit()

        await delete_user_data(30, adoptions=True)

        async with self.pool.acquire() as conn:
            cursor = await conn.execute("SELECT child_id, parent_id FROM children")
            rows = await cursor.fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(tuple(rows[0]), (50, 60))

    async def test_collision_fixtures_rp_attribution(self):
        # The content unique index is what makes anonymising collision-free
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO rp_types (guild_id, type) VALUES (1, 'hug')")
            await conn.execute(
                "INSERT INTO roleplay_entries (user_id, guild_id, type, case_type, url, texts, action_texts) VALUES (10, 1, 'hug', 'standard', 'http://urlA', 'tA', 'aA')"
            )
            with self.assertRaises(sqlite3.IntegrityError):
                await conn.execute(
                    "INSERT INTO roleplay_entries (user_id, guild_id, type, case_type, url, texts, action_texts) VALUES (11, 1, 'hug', 'standard', 'http://urlA', 'tA', 'aA')"
                )
            await conn.execute(
                "INSERT INTO roleplay_entries (user_id, guild_id, type, case_type, url, texts, action_texts) VALUES (0, 1, 'hug', 'standard', 'http://urlB', 'tB', 'aB')"
            )
            with self.assertRaises(sqlite3.IntegrityError):
                await conn.execute(
                    "INSERT INTO roleplay_entries (user_id, guild_id, type, case_type, url, texts, action_texts) VALUES (10, 1, 'hug', 'standard', 'http://urlB', 'tB', 'aB')"
                )
