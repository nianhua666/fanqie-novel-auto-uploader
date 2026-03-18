import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from fanqie_uploader.models import AppConfig, Chapter
from fanqie_uploader.progress_store import ProgressStore
from fanqie_uploader.uploader_engine import UploadEngine


class UploaderEngineLogicTestCase(unittest.TestCase):
    def _build_engine(self, config: AppConfig, chapter: Chapter) -> UploadEngine:
        with tempfile.TemporaryDirectory() as tmp_dir:
            progress_path = Path(tmp_dir) / "progress.json"
            store = ProgressStore(progress_path)
            # Keep store object alive by binding tmp dir path into config.
            config.progress_file = str(progress_path)
            engine = UploadEngine(
                config=config,
                chapters=[chapter],
                progress_store=store,
                log=lambda _: None,
                on_progress=lambda *_: None,
            )
            return engine

    def test_split_chapter_title_prefers_number_and_pure_title(self) -> None:
        config = AppConfig()
        chapter = Chapter(index=81, title="第081章 我看见手机上是八点十三", content="x", source_line=1)
        engine = self._build_engine(config, chapter)

        chapter_no, pure_title = engine._split_chapter_title(chapter)
        self.assertEqual(chapter_no, 81)
        self.assertEqual(pure_title, "我看见手机上是八点十三")

    def test_build_publish_decision_switches_to_schedule_when_limit_insufficient(self) -> None:
        config = AppConfig(remaining_daily_chars=1000, schedule_interval_minutes=5)
        chapter = Chapter(index=81, title="第081章 标题", content="这是正文内容" * 50, source_line=1)
        engine = self._build_engine(config, chapter)
        engine._initialize_daily_quota_state()
        today_key = datetime.now().date().isoformat()
        engine._daily_remaining_chars[today_key] = 10

        decision = engine._build_publish_decision(chapter)
        self.assertTrue(decision.use_schedule)
        self.assertIsNotNone(decision.scheduled_at)

    def test_build_publish_decision_rolls_to_following_day_when_tomorrow_quota_insufficient(self) -> None:
        config = AppConfig(remaining_daily_chars=2000, schedule_interval_minutes=5)
        chapter = Chapter(index=82, title="第082章 标题", content="这是一段正文" * 120, source_line=1)
        engine = self._build_engine(config, chapter)

        engine._initialize_daily_quota_state()
        today = datetime.now().date()
        today_key = today.isoformat()
        tomorrow_key = (today + timedelta(days=1)).isoformat()
        day_after_key = (today + timedelta(days=2)).isoformat()

        engine._daily_remaining_chars[today_key] = 10
        engine._daily_remaining_chars[tomorrow_key] = 100
        engine._daily_remaining_chars[day_after_key] = 2000

        decision = engine._build_publish_decision(chapter)
        self.assertTrue(decision.use_schedule)
        self.assertIsNotNone(decision.scheduled_at)
        assert decision.scheduled_at is not None
        self.assertEqual(decision.scheduled_at.date().isoformat(), day_after_key)

    def test_schedule_floor_keeps_subsequent_chapters_from_falling_back_to_today(self) -> None:
        config = AppConfig(remaining_daily_chars=50000, schedule_interval_minutes=5)
        chapter = Chapter(index=83, title="第083章 标题", content="这是一段正文" * 300, source_line=1)
        engine = self._build_engine(config, chapter)

        engine._initialize_daily_quota_state()
        today = datetime.now().date()
        today_key = today.isoformat()
        tomorrow_key = (today + timedelta(days=1)).isoformat()

        engine._daily_remaining_chars[today_key] = 1500
        engine._daily_remaining_chars[tomorrow_key] = 50000
        engine._daily_schedule_slots[tomorrow_key] = 1
        engine._schedule_floor_date = tomorrow_key

        small_chapter = Chapter(index=84, title="第084章 标题", content="字" * 1500, source_line=1)
        decision = engine._build_publish_decision(small_chapter)
        self.assertTrue(decision.use_schedule)
        self.assertIsNotNone(decision.scheduled_at)
        assert decision.scheduled_at is not None
        self.assertEqual(decision.scheduled_at.date().isoformat(), tomorrow_key)

    def test_parse_manage_row_indices_requires_publish_status(self) -> None:
        config = AppConfig()
        chapter = Chapter(index=1, title="第001章 标题", content="x", source_line=1)
        engine = self._build_engine(config, chapter)

        rows = [
            "第114章 她没给我一分钱 1500 0 已发布 2026-03-17 03:08",
            "第115章 她把我家那本脏账也拆开了 1700 0 审核中 2026-03-17 13:45",
            "当前编辑章节 第116章 预览中",  # 无发布状态，不能用于“已存在”判定
        ]

        indices = engine._parse_manage_row_indices(rows)
        self.assertIn(114, indices)
        self.assertIn(115, indices)
        self.assertNotIn(116, indices)


if __name__ == "__main__":
    unittest.main()
