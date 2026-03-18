import tempfile
import unittest
from pathlib import Path

from fanqie_uploader.progress_store import ProgressStore


class ProgressStoreTestCase(unittest.TestCase):
    def test_sync_last_uploaded_index_only_increases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = ProgressStore(Path(tmp_dir) / "progress.json")

            store.sync_last_uploaded_index(10, source="manage")
            state = store.load()
            self.assertEqual(state.get("last_uploaded_index"), 10)

            store.sync_last_uploaded_index(8, source="manage")
            state = store.load()
            self.assertEqual(state.get("last_uploaded_index"), 10)

            store.sync_last_uploaded_index(12, source="manage")
            state = store.load()
            self.assertEqual(state.get("last_uploaded_index"), 12)

    def test_daily_quota_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = ProgressStore(Path(tmp_dir) / "progress.json")
            store.save_daily_quota(
                {"2026-03-17": 1200, "2026-03-18": 800},
                {"2026-03-18": 2},
            )

            remaining, slots = store.load_daily_quota(daily_limit=2000)
            self.assertEqual(remaining.get("2026-03-17"), 1200)
            self.assertEqual(remaining.get("2026-03-18"), 800)
            self.assertEqual(slots.get("2026-03-18"), 2)


if __name__ == "__main__":
    unittest.main()