"""Regression tests for the PostgreSQL research writer and W readiness."""
import unittest
from unittest.mock import Mock, MagicMock

from shadow_research_pg import ResearchSnapshotStore

DAY = "2026-12-16"
V48 = {"V48": ('{"x":1}', DAY)}
V487 = {"V487": ('{"x":2}', DAY)}


def connection(*, fail_commit=False):
    conn = MagicMock()
    if fail_commit:
        conn.commit.side_effect = OSError("test database unavailable")
    return conn


class ResearchStorageHealthTest(unittest.TestCase):
    def setUp(self):
        self.store = ResearchSnapshotStore(dsn="fake")
        self.store._worker = Mock()
        self.store._worker.is_alive.return_value = True

    def test_requires_proven_durable_save(self):
        self.assertFalse(self.store.status()["entry_ready"])
        self.store._connect = Mock(return_value=connection())
        self.assertTrue(self.store._save_batch(V48))
        self.assertTrue(self.store.status()["entry_ready"])
        self.store._worker.is_alive.return_value = False
        self.assertFalse(self.store.status()["entry_ready"])

    def test_fresh_connection_for_each_batch(self):
        first, second = connection(), connection()
        self.store._connect = Mock(side_effect=[first, second])
        self.assertTrue(self.store._save_batch(V48))
        self.assertTrue(self.store._save_batch(V487))
        self.assertEqual(self.store._connect.call_count, 2)
        first.close.assert_called_once()
        second.close.assert_called_once()
        self.assertEqual(self.store.status()["saved_batches"], 2)

    def test_failed_commit_blocks_until_same_kind_committed(self):
        good1, failure, good2, retry = (
            connection(), connection(fail_commit=True), connection(), connection()
        )
        self.store._connect = Mock(side_effect=[good1, failure, good2, retry])
        self.assertTrue(self.store._save_batch(V48))
        self.assertFalse(self.store._save_batch(V487))
        self.assertFalse(self.store.status()["entry_ready"])
        self.assertEqual(self.store.status()["failed_save_kinds"], ["V487"])
        self.assertEqual(self.store._pending, V487)
        failure.close.assert_called_once()
        self.assertTrue(self.store._save_batch(V48))
        self.assertFalse(self.store.status()["entry_ready"])
        self.assertTrue(self.store._save_batch(V487))
        status = self.store.status()
        self.assertTrue(status["entry_ready"])
        self.assertEqual(status["errors"], 1)
        self.assertEqual(status["last_error_type"], "SAVE:OSError")
        self.assertEqual(status["failed_save_kinds"], [])

    def test_unrelated_fatal_error_not_cleared(self):
        self.store._error(ValueError("failed restore"), "RESTORE")
        self.store._connect = Mock(return_value=connection())
        self.assertTrue(self.store._save_batch(V48))
        self.assertFalse(self.store.status()["entry_ready"])
        self.assertTrue(self.store.status()["fatal_error"])

    def test_serialization_error_not_cleared(self):
        self.assertFalse(self.store.archive("V48", {"bad": object()}))
        self.store._connect = Mock(return_value=connection())
        self.assertTrue(self.store._save_batch(V48))
        self.assertFalse(self.store.status()["entry_ready"])

    def test_retry_does_not_replace_newer_pending_snapshot(self):
        newer = {"V48": ('{"x":3}', DAY)}
        self.store._pending = newer.copy()
        self.store._connect = Mock(side_effect=OSError("test lost connection"))
        self.assertFalse(self.store._save_batch(V48))
        self.assertEqual(self.store._pending, newer)
        self.assertFalse(self.store.status()["entry_ready"])

    def test_unconfigured_store_stays_locked(self):
        store = ResearchSnapshotStore(dsn="")
        self.assertFalse(store.status()["entry_ready"])

if __name__ == "__main__":
    unittest.main()
