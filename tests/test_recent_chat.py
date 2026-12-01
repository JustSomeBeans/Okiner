from __future__ import annotations

import unittest

import recent_chat

TTL = recent_chat.TTL_SECONDS
INTERVAL = recent_chat.PURGE_INTERVAL_SECONDS
CAP = recent_chat.MAX_USERS_PER_GUILD


class TestRecentChat(unittest.TestCase):
    def setUp(self):
        recent_chat.clear()

    def tearDown(self):
        recent_chat.clear()

    def test_record_then_snapshot(self):
        recent_chat.record(1, 10, 100, 1000.0, 1000.0)
        self.assertEqual(recent_chat.snapshot(1, 1000.0), {10: (1000.0, 100)})

    def test_snapshot_of_unknown_guild_is_empty(self):
        self.assertEqual(recent_chat.snapshot(404, 1000.0), {})

    def test_stores_the_message_time_not_the_clock(self):
        recent_chat.record(1, 10, 100, 900.0, 1000.0)
        self.assertEqual(recent_chat.snapshot(1, 1000.0)[10], (900.0, 100))

    def test_order_is_least_to_most_recent_and_repeat_chatter_moves_up(self):
        recent_chat.record(1, 10, 100, 1000.0, 1000.0)
        recent_chat.record(1, 20, 200, 1001.0, 1001.0)
        recent_chat.record(1, 10, 150, 1002.0, 1002.0)
        snap = recent_chat.snapshot(1, 1002.0)
        self.assertEqual(list(snap), [20, 10])
        self.assertEqual(snap[10], (1002.0, 150))

    def test_out_of_order_message_does_not_overwrite_a_newer_one(self):
        recent_chat.record(1, 10, 100, 1005.0, 1005.0)
        recent_chat.record(1, 10, 200, 1000.0, 1005.0)
        self.assertEqual(recent_chat.snapshot(1, 1005.0)[10], (1005.0, 100))

    def test_cap_per_guild_evicts_the_least_recent_first(self):
        for i in range(CAP + 50):
            recent_chat.record(1, i, 100, float(i), float(i))
        snap = recent_chat.snapshot(1, float(CAP + 50))
        self.assertEqual(len(snap), CAP)
        self.assertNotIn(0, snap)
        self.assertNotIn(49, snap)
        self.assertIn(50, snap)
        self.assertIn(CAP + 49, snap)

    def test_a_repeat_chatter_survives_eviction(self):
        recent_chat.record(1, 0, 100, 0.0, 0.0)
        for i in range(1, CAP):
            recent_chat.record(1, i, 100, float(i), float(i))
        recent_chat.record(1, 0, 100, float(CAP), float(CAP))      # user 0 chats again
        recent_chat.record(1, 9999, 100, float(CAP + 1), float(CAP + 1))  # overflow by one
        snap = recent_chat.snapshot(1, float(CAP + 1))
        self.assertIn(0, snap)
        self.assertNotIn(1, snap)
        self.assertEqual(len(snap), CAP)

    def test_a_busy_guild_cannot_evict_a_quiet_guilds_entries(self):
        # the quiet guild chats FIRST (oldest timestamps), then another guild floods
        for user, ts in ((7, 100.0), (8, 101.0), (9, 102.0)):
            recent_chat.record(2, user, 200, ts, ts)
        for i in range(1000):
            recent_chat.record(1, i, 100, 1000.0 + i, 1000.0 + i)
        self.assertEqual(set(recent_chat.snapshot(2, 2000.0)), {7, 8, 9})
        self.assertEqual(len(recent_chat.snapshot(1, 2000.0)), CAP)

    def test_guilds_are_independent_for_the_same_user(self):
        recent_chat.record(1, 10, 100, 1000.0, 1000.0)
        recent_chat.record(2, 10, 200, 1001.0, 1001.0)
        self.assertEqual(recent_chat.snapshot(1, 1001.0), {10: (1000.0, 100)})
        self.assertEqual(recent_chat.snapshot(2, 1001.0), {10: (1001.0, 200)})

    def test_ttl_boundary_exactly_ttl_is_kept_and_one_second_more_is_dropped(self):
        now = 100000.0
        recent_chat.record(1, 10, 100, now - TTL, now)
        recent_chat.record(1, 20, 200, now - TTL - 1, now)
        snap = recent_chat.snapshot(1, now)
        self.assertIn(10, snap)
        self.assertNotIn(20, snap)
        self.assertNotIn(20, recent_chat._store.get(1, {}))

    def test_a_guild_whose_entries_all_expired_is_removed(self):
        now = 100000.0
        recent_chat.record(1, 10, 100, now - TTL - 5, 1000.0)  # early clock: no automatic purge
        self.assertIn(1, recent_chat._store)
        self.assertEqual(recent_chat.snapshot(1, now), {})
        self.assertNotIn(1, recent_chat._store)

    def test_snapshot_returns_a_copy(self):
        recent_chat.record(1, 10, 100, 1000.0, 1000.0)
        snap = recent_chat.snapshot(1, 1000.0)
        snap[10] = (999.0, 999)
        snap[11] = (1.0, 1)
        self.assertEqual(recent_chat.snapshot(1, 1000.0), {10: (1000.0, 100)})

    def test_purge_removes_only_expired_entries_drops_empty_guilds_and_counts(self):
        now = 100000.0
        early = 1000.0  # below PURGE_INTERVAL_SECONDS: recording must not auto-purge
        recent_chat.record(1, 10, 100, now - TTL - 10, early)
        recent_chat.record(1, 11, 100, now - TTL - 5, early)
        recent_chat.record(1, 12, 100, now, early)            # fresh
        recent_chat.record(1, 13, 100, now - TTL, early)      # exactly TTL: kept
        recent_chat.record(2, 20, 200, now - TTL - 1, early)  # guild 2 only has an expired entry
        self.assertEqual(recent_chat.purge(now), 3)
        self.assertEqual(set(recent_chat._store[1]), {12, 13})
        self.assertNotIn(2, recent_chat._store)

    def test_automatic_purge_runs_only_after_the_interval(self):
        recent_chat.purge(2000.0)  # purge clock = 2000
        recent_chat.record(1, 10, 100, 2500.0 - TTL - 100, 2500.0)   # delta 500: no auto purge
        self.assertIn(10, recent_chat._store.get(1, {}))
        recent_chat.record(1, 11, 100, 3500.0, 3500.0)               # delta 1500: no auto purge
        self.assertIn(10, recent_chat._store.get(1, {}))
        recent_chat.record(1, 12, 100, 2000.0 + INTERVAL, 2000.0 + INTERVAL)  # delta exactly 1800
        self.assertNotIn(10, recent_chat._store.get(1, {}))

    def test_forget_user_and_forget_guild(self):
        recent_chat.record(1, 10, 100, 1000.0, 1000.0)
        recent_chat.record(1, 20, 200, 1000.0, 1000.0)
        recent_chat.forget_user(1, 999)    # absent user
        recent_chat.forget_user(999, 10)   # absent guild
        recent_chat.forget_guild(999)      # absent guild
        recent_chat.forget_user(1, 10)
        self.assertEqual(set(recent_chat.snapshot(1, 1000.0)), {20})
        recent_chat.forget_guild(1)
        self.assertNotIn(1, recent_chat._store)

    def test_forgetting_the_last_user_removes_the_guild(self):
        recent_chat.record(1, 10, 100, 1000.0, 1000.0)
        recent_chat.forget_user(1, 10)
        self.assertNotIn(1, recent_chat._store)

    def test_clear_resets_the_entries_and_the_purge_clock(self):
        recent_chat.record(1, 10, 100, 1000.0, 1000.0)
        recent_chat.purge(5000.0)
        self.assertEqual(recent_chat._last_purge, 5000.0)
        recent_chat.clear()
        self.assertEqual(recent_chat._store, {})
        self.assertEqual(recent_chat._last_purge, 0.0)


if __name__ == "__main__":
    unittest.main()
