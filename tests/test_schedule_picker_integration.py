import tempfile
import unittest
from pathlib import Path

from fanqie_uploader.models import AppConfig, Chapter
from fanqie_uploader.progress_store import ProgressStore
from fanqie_uploader.uploader_engine import UploadEngine


class SchedulePickerIntegrationTestCase(unittest.TestCase):
    def _build_engine(self) -> UploadEngine:
        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)

        progress_path = Path(tmp_dir.name) / "progress.json"
        config = AppConfig(progress_file=str(progress_path))
        chapter = Chapter(index=1, title="第001章 标题", content="x", source_line=1)
        store = ProgressStore(progress_path)
        return UploadEngine(
            config=config,
            chapters=[chapter],
            progress_store=store,
            log=lambda *_: None,
            on_progress=lambda *_: None,
        )

    def test_commit_date_time_with_generic_dialog_popup(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:
            self.skipTest(f"playwright unavailable: {exc}")

        engine = self._build_engine()

        html = """
        <!doctype html>
        <html>
        <head>
          <meta charset="utf-8" />
          <style>
            body { font-family: sans-serif; }
            .arco-picker { display: inline-flex; align-items: center; gap: 6px; margin: 10px 0; }
            .arco-picker-suffix { cursor: pointer; padding: 2px 6px; background: #eee; border-radius: 4px; }
            .custom-popup {
              position: absolute;
              top: 70px;
              left: 20px;
              background: #fff;
              border: 1px solid #ddd;
              border-radius: 8px;
              padding: 8px;
              min-width: 220px;
              z-index: 9999;
              display: none;
            }
            .date-grid { display: grid; grid-template-columns: repeat(7, 1fr); gap: 4px; }
            .day { text-align: center; padding: 4px 0; border: 1px solid #ddd; border-radius: 4px; }
            .day.in-view { background: #fff7e6; }
          </style>
        </head>
        <body>
          <div class="arco-picker" id="date-picker">
            <input id="date-input" placeholder="请选择日期" value="2026-03-17" />
            <span id="date-suffix" class="arco-picker-suffix">📅</span>
          </div>

          <div class="arco-picker" id="time-picker">
            <input id="time-input" placeholder="请选择时间" value="00:00" />
            <span id="time-suffix" class="arco-picker-suffix">🕒</span>
          </div>

          <div id="date-popup" role="dialog" class="custom-popup">
            <div>2026年 3月</div>
            <div class="date-grid">
              <div class="day in-view" data-day="17">17</div>
              <div class="day in-view" data-day="18">18</div>
              <div class="day in-view" data-day="19">19</div>
            </div>
            <div style="margin-top:8px;">今天</div>
          </div>

          <div id="time-popup" role="dialog" class="custom-popup" style="top: 150px; left: 20px;">
            <div>时间选择</div>
            <div>17:00</div>
            <button id="time-confirm">确定</button>
          </div>

          <script>
            window.__dateConfirmed = false;
            window.__timeConfirmed = false;

            const dateInput = document.getElementById('date-input');
            const timeInput = document.getElementById('time-input');
            const datePopup = document.getElementById('date-popup');
            const timePopup = document.getElementById('time-popup');

            const hideAll = () => {
              datePopup.style.display = 'none';
              timePopup.style.display = 'none';
            };

            document.getElementById('date-suffix').addEventListener('click', () => {
              hideAll();
              datePopup.style.display = 'block';
            });

            document.getElementById('time-suffix').addEventListener('click', () => {
              hideAll();
              timePopup.style.display = 'block';
            });

            datePopup.querySelectorAll('[data-day]').forEach((el) => {
              el.addEventListener('click', () => {
                const day = String(el.getAttribute('data-day') || '').padStart(2, '0');
                dateInput.value = `2026-03-${day}`;
                window.__dateConfirmed = true;
                datePopup.style.display = 'none';
              });
            });

            document.getElementById('time-confirm').addEventListener('click', () => {
              window.__timeConfirmed = true;
              timePopup.style.display = 'none';
            });
          </script>
        </body>
        </html>
        """

        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(headless=True)
            except Exception as exc:
                self.skipTest(f"playwright browser unavailable: {exc}")

            page = browser.new_page()
            page.set_content(html, wait_until="domcontentloaded")

            date_locator = page.locator("input[placeholder*='日期']").first
            time_locator = page.locator("input[placeholder*='时间']").first

            engine._set_field_value(date_locator, "2026-03-18")
            engine._commit_schedule_date_picker(page, date_locator, "2026-03-18")
            self.assertEqual(page.locator("#date-input").input_value(), "2026-03-18")
            self.assertTrue(bool(page.evaluate("() => window.__dateConfirmed")))

            engine._set_field_value(time_locator, "17:00")
            engine._commit_schedule_time_picker(page, time_locator)
            self.assertEqual(page.locator("#time-input").input_value(), "17:00")
            self.assertTrue(bool(page.evaluate("() => window.__timeConfirmed")))

            browser.close()


if __name__ == "__main__":
    unittest.main()