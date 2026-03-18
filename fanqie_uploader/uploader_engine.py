from __future__ import annotations

import re
import random
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Callable

from playwright.sync_api import Locator, Page, TimeoutError as PlaywrightTimeoutError

from .browser_session import BrowserSession
from .models import AppConfig, Chapter, split_selector_chain
from .progress_store import ProgressStore


@dataclass(slots=True)
class PublishDecision:
    use_schedule: bool
    scheduled_at: datetime | None = None


class UploadEngine:
    def __init__(
        self,
        config: AppConfig,
        chapters: list[Chapter],
        progress_store: ProgressStore,
        log: Callable[[str], None],
        on_progress: Callable[[int, int, str], None],
        on_chapter_event: Callable[[int, str, str, int], None] | None = None,
        stop_event: Event | None = None,
    ) -> None:
        self.config = config
        self.chapters = chapters
        self.progress_store = progress_store
        self.log = log
        self.on_progress = on_progress
        self.on_chapter_event = on_chapter_event
        self.stop_event = stop_event or Event()
        self._daily_limit = 0
        self._daily_remaining_chars: dict[str, int] = {}
        self._daily_schedule_slots: dict[str, int] = {}
        self._schedule_floor_date = ""
        self._chapter_manage_url = ""
        self._new_pages_since_cleanup = 0

    def request_stop(self) -> None:
        self.stop_event.set()

    def run(self) -> None:
        self.config.sanitize()
        if not self.chapters:
            raise ValueError("没有可上传章节，请先执行清洗并解析。")

        self._new_pages_since_cleanup = 0
        self._initialize_daily_quota_state()

        progress_state = self.progress_store.load()
        last_uploaded = int(progress_state.get("last_uploaded_index", 0))

        if self.config.manual_start_overrides_progress:
            start_index = self.config.start_chapter_index
            if last_uploaded >= start_index:
                self.log(
                    "已启用手动起始章优先，"
                    f"忽略进度文件 last_uploaded_index={last_uploaded}，"
                    f"将从第 {start_index} 章开始。"
                )
        else:
            start_index = max(self.config.start_chapter_index, last_uploaded + 1)

        pending = [item for item in self.chapters if item.index >= start_index]
        if not pending:
            self.log("没有待上传章节：起始章节已超过当前解析结果。")
            return

        total = len(pending)
        self.log(f"待上传章节数：{total}，起始章节：{start_index}")

        with BrowserSession(Path(self.config.edge_profile_dir), logger=self.log) as session:
            if self.config.force_create_chapter_entry or self.config.use_navigation_workflow:
                entry_url = self.config.workflow_entry_url()
                self.log(
                    "已启用“创建章节入口优先”，将按“作家后台 -> 小说管理 -> 目标书籍 -> 创建章节”流程执行。"
                )
            else:
                entry_url = self.config.publish_url

            page = session.open_page(entry_url)
            self.log("浏览器已启动。若尚未登录，请先手动登录，程序会持续等待并自动继续。")

            done = 0
            for chapter in pending:
                self._ensure_not_stopped()

                page = self._safe_latest_page(page)
                self._sync_progress_from_manage_page(page, reason="上传前校验")
                if self._is_chapter_existing_in_manage_page(page, chapter.index):
                    self.log(
                        f"章节管理页已存在第 {chapter.index} 章，"
                        f"当前章节 {chapter.index} 将自动跳过。"
                    )
                    self.progress_store.mark_success(chapter.index, chapter.title, chapter.char_count)
                    self._emit_chapter_event(chapter, "success", "章节已存在，自动跳过", 100)
                    done += 1
                    self.on_progress(done, total, chapter.title)
                    continue

                self.log(f"开始处理：{chapter.title}")
                self._emit_chapter_event(chapter, "uploading", "准备上传", 5)

                decision = self._build_publish_decision(chapter)
                if decision.use_schedule and decision.scheduled_at:
                    self.log(
                        "当前章节将自动定时发布："
                        f"{decision.scheduled_at.strftime('%Y-%m-%d %H:%M')}"
                    )
                    self._emit_chapter_event(
                        chapter,
                        "scheduled",
                        f"计划定时：{decision.scheduled_at.strftime('%Y-%m-%d %H:%M')}",
                        10,
                    )

                try:
                    actual_decision, page = self._upload_with_retry(page, chapter, decision)
                except Exception as exc:
                    message = str(exc)
                    self.progress_store.mark_failed(chapter.index, chapter.title, message)
                    self._emit_chapter_event(chapter, "failed", message, 100)
                    raise RuntimeError(f"章节 {chapter.index} 上传失败：{message}") from exc

                self._post_publish_update(chapter, actual_decision)
                page = self._safe_latest_page(page)
                if self._is_manage_page(page):
                    self._chapter_manage_url = self._safe_page_url(page)
                    self._sync_progress_from_manage_page(page, reason="发布后校验")

                self.progress_store.mark_success(chapter.index, chapter.title, chapter.char_count)
                final_detail = "上传成功"
                if actual_decision.use_schedule and actual_decision.scheduled_at:
                    final_detail = (
                        "已转定时："
                        f"{actual_decision.scheduled_at.strftime('%Y-%m-%d %H:%M')}"
                    )
                self._emit_chapter_event(chapter, "success", final_detail, 100)
                done += 1
                self.on_progress(done, total, chapter.title)
                self.log(f"章节上传成功：{chapter.title}")

                if done < total:
                    delay_sec = random.uniform(
                        self.config.min_delay_sec,
                        self.config.max_delay_sec,
                    )
                    self.log(f"节流等待 {delay_sec:.1f}s（低并发防风控）")
                    page = self._throttle_wait_with_manage_sync(page, delay_sec)

    def _build_publish_decision(self, chapter: Chapter) -> PublishDecision:
        self._ensure_quota_initialized()

        if self._schedule_floor_date:
            schedule_at = self._find_schedule_datetime(
                chapter.char_count,
                not_before_date=self._schedule_floor_date,
            )
            return PublishDecision(use_schedule=True, scheduled_at=schedule_at)

        today_key = self._today_key()
        today_remaining = self._get_daily_remaining(today_key)
        if chapter.char_count <= today_remaining:
            return PublishDecision(use_schedule=False)

        schedule_at = self._find_schedule_datetime(chapter.char_count)
        self._schedule_floor_date = schedule_at.date().isoformat()
        return PublishDecision(use_schedule=True, scheduled_at=schedule_at)

    def _post_publish_update(self, chapter: Chapter, decision: PublishDecision) -> None:
        self._ensure_quota_initialized()
        if decision.use_schedule and decision.scheduled_at:
            date_key = decision.scheduled_at.date().isoformat()
            self._consume_daily_remaining(date_key, chapter.char_count)
            self._daily_schedule_slots[date_key] = self._daily_schedule_slots.get(date_key, 0) + 1
            if (not self._schedule_floor_date) or (date_key < self._schedule_floor_date):
                self._schedule_floor_date = date_key
            self._persist_daily_quota_state()
            return

        today_key = self._today_key()
        self._consume_daily_remaining(today_key, chapter.char_count)
        self._persist_daily_quota_state()

    def _initialize_daily_quota_state(self) -> None:
        self._daily_limit = max(0, int(self.config.remaining_daily_chars))
        daily_remaining, daily_slots = self.progress_store.load_daily_quota(self._daily_limit)

        self._daily_remaining_chars = {
            date_key: max(0, min(self._daily_limit, int(value)))
            for date_key, value in daily_remaining.items()
        }
        self._daily_schedule_slots = {
            date_key: max(0, int(value))
            for date_key, value in daily_slots.items()
        }

        today_key = self._today_key()
        if today_key in self._daily_remaining_chars:
            self._daily_remaining_chars[today_key] = min(
                self._daily_remaining_chars[today_key],
                self._daily_limit,
            )
        else:
            self._daily_remaining_chars[today_key] = self._daily_limit

        self._schedule_floor_date = self._derive_schedule_floor_date()
        if self._schedule_floor_date:
            self.log(
                f"检测到已有定时发布队列，将从 {self._schedule_floor_date} 起连续排队。"
            )

        self._persist_daily_quota_state()

    def _ensure_quota_initialized(self) -> None:
        if self._daily_remaining_chars:
            return
        self._initialize_daily_quota_state()

    def _persist_daily_quota_state(self) -> None:
        self.progress_store.save_daily_quota(
            self._daily_remaining_chars,
            self._daily_schedule_slots,
        )

    def _today_key(self) -> str:
        return datetime.now().date().isoformat()

    def _get_daily_remaining(self, date_key: str) -> int:
        if date_key not in self._daily_remaining_chars:
            self._daily_remaining_chars[date_key] = self._daily_limit
            self._persist_daily_quota_state()
        return max(0, min(self._daily_limit, int(self._daily_remaining_chars.get(date_key, self._daily_limit))))

    def _consume_daily_remaining(self, date_key: str, char_count: int) -> None:
        remaining = self._get_daily_remaining(date_key)
        self._daily_remaining_chars[date_key] = max(0, remaining - max(0, int(char_count)))

    def _derive_schedule_floor_date(self) -> str:
        today = datetime.now().date()
        candidates: list[datetime] = []

        for date_key, slot_count in self._daily_schedule_slots.items():
            if int(slot_count) <= 0:
                continue
            try:
                day = datetime.strptime(str(date_key), "%Y-%m-%d")
            except Exception:
                continue
            if day.date() >= today:
                candidates.append(day)

        if not candidates:
            return ""
        return min(candidates).date().isoformat()

    def _find_schedule_datetime(self, char_count: int, not_before_date: str = "") -> datetime:
        self._ensure_quota_initialized()
        today = datetime.now().date()
        base_day = today + timedelta(days=1)

        floor_text = (not_before_date or self._schedule_floor_date or "").strip()
        if floor_text:
            try:
                parsed_floor = datetime.strptime(floor_text, "%Y-%m-%d").date()
                if parsed_floor > base_day:
                    base_day = parsed_floor
            except Exception:
                pass

        safe_char_count = max(0, int(char_count))
        max_days = 365

        for offset in range(max_days):
            target_day = base_day + timedelta(days=offset)
            date_key = target_day.isoformat()
            remaining = self._get_daily_remaining(date_key)
            if safe_char_count > remaining:
                continue

            slot_index = self._daily_schedule_slots.get(date_key, 0)
            scheduled = datetime(target_day.year, target_day.month, target_day.day, 0, 0, 0)
            return scheduled + timedelta(minutes=slot_index * self.config.schedule_interval_minutes)

        raise RuntimeError("未来一年内未找到可用字数配额，无法安排定时发布。")

    def _emit_chapter_event(
        self,
        chapter: Chapter,
        status: str,
        detail: str,
        progress_value: int,
    ) -> None:
        if self.on_chapter_event is None:
            return

        try:
            bounded_progress = max(0, min(100, int(progress_value)))
        except Exception:
            bounded_progress = 0

        try:
            self.on_chapter_event(chapter.index, status, detail, bounded_progress)
        except Exception:
            # UI callback failure should not block upload flow.
            return

    def _upload_with_retry(
        self,
        page: Page,
        chapter: Chapter,
        decision: PublishDecision,
    ) -> tuple[PublishDecision, Page]:
        attempts = self.config.max_retries + 1
        last_error: Exception | None = None
        current_decision = decision
        current_page = page

        for attempt in range(1, attempts + 1):
            self._ensure_not_stopped()
            try:
                current_page = self._upload_single(current_page, chapter, current_decision)
                return current_decision, current_page
            except Exception as exc:
                last_error = exc

                if (not current_decision.use_schedule) and self._looks_like_daily_limit_error(str(exc)):
                    fallback_schedule = self._find_schedule_datetime(
                        chapter.char_count,
                        not_before_date=self._schedule_floor_date,
                    )
                    current_decision = PublishDecision(
                        use_schedule=True,
                        scheduled_at=fallback_schedule,
                    )
                    if not self._schedule_floor_date:
                        self._schedule_floor_date = fallback_schedule.date().isoformat()
                    self.log(
                        "检测到当日字数限制，已自动切换为定时发布："
                        f"{current_decision.scheduled_at.strftime('%Y-%m-%d %H:%M')}"
                    )
                    self._emit_chapter_event(
                        chapter,
                        "scheduled",
                        f"触发日限，改为定时：{current_decision.scheduled_at.strftime('%Y-%m-%d %H:%M')}",
                        20,
                    )
                    continue

                if attempt >= attempts:
                    break
                cooldown = min(
                    self.config.max_delay_sec,
                    self.config.min_delay_sec + attempt * 3,
                )
                self.log(
                    f"章节 {chapter.index} 第 {attempt} 次失败：{exc}，"
                    f"{cooldown:.1f}s 后重试。"
                )
                self._emit_chapter_event(
                    chapter,
                    "retrying",
                    f"第 {attempt} 次失败，{cooldown:.1f}s 后重试",
                    15,
                )
                self._sleep_interruptible(cooldown)
                current_page = self._safe_latest_page(current_page)

        raise RuntimeError(str(last_error) if last_error else "未知错误")

    def _upload_single(self, page: Page, chapter: Chapter, decision: PublishDecision) -> Page:
        self._emit_chapter_event(chapter, "uploading", "等待编辑器就绪", 12)
        page = self._ensure_editor_ready(page)
        self._handle_entry_prefill_prompt(page, chapter)
        self._clear_prefilled_fields(page, chapter)

        chapter_no, pure_title = self._split_chapter_title(chapter)

        chapter_no_locator, used_chapter_no_selector = self._find_optional_visible_locator(
            page,
            split_selector_chain(self.config.chapter_no_selectors),
            timeout_ms=1_500,
        )
        filled_chapter_no = False
        if chapter_no_locator:
            self.log(f"章节序号控件匹配：{used_chapter_no_selector}")
            self._set_field_value(chapter_no_locator, str(chapter_no))
            filled_chapter_no = True
            self._sleep_interruptible(self.config.action_delay_sec)

        title_locator, used_title_selector = self._find_visible_locator(
            page, split_selector_chain(self.config.title_selectors), "章节标题"
        )
        self.log(f"标题输入控件匹配：{used_title_selector}")

        title_value = pure_title if filled_chapter_no and pure_title else chapter.title
        self._set_field_value(title_locator, title_value)
        self._sleep_interruptible(self.config.action_delay_sec)
        self._emit_chapter_event(chapter, "uploading", "已填写标题", 32)

        content_locator, used_content_selector = self._find_visible_locator(
            page, split_selector_chain(self.config.content_selectors), "章节正文"
        )
        self.log(f"正文输入控件匹配：{used_content_selector}")
        self._set_field_value(content_locator, chapter.content)
        self._sleep_interruptible(self.config.action_delay_sec)
        self._emit_chapter_event(chapter, "uploading", "已填写正文", 52)

        if self.config.dry_run:
            self.log("当前为 dry-run 模式，已跳过发布按钮点击。")
            self._emit_chapter_event(chapter, "success", "dry-run 完成（未实际发布）", 100)
            return page

        next_step_locator, next_step_selector = self._find_visible_locator(
            page,
            split_selector_chain(self.config.next_step_button_selectors),
            "下一步按钮",
        )
        self.log(f"下一步按钮匹配：{next_step_selector}")
        next_step_locator.click(timeout=10_000)
        self._emit_chapter_event(chapter, "uploading", "已点击下一步", 68)

        self._sleep_interruptible(self.config.action_delay_sec)
        self._advance_to_publish_settings(page, chapter)
        self._handle_publish_settings(page, decision, chapter)
        self._emit_chapter_event(chapter, "uploading", "已处理发布设置", 85)

        self._click_optional_confirm_button(page)
        self._emit_chapter_event(chapter, "uploading", "等待发布反馈", 95)

        if not self._wait_for_publish_feedback(page):
            raise RuntimeError("点击发布后未检测到成功提示，请检查 success_text_keywords 配置。")

        page = self._safe_latest_page(page)
        if self._is_manage_page(page):
            self.log("检测到已返回章节管理页。")
        return page

    def _advance_to_publish_settings(self, page: Page, chapter: Chapter) -> None:
        deadline = time.time() + max(10.0, self.config.success_wait_sec + 6.0)
        while time.time() < deadline:
            self._ensure_not_stopped()

            if self._wait_until_text_visible(page, ["发布设置"], timeout_sec=0.8):
                return

            handled_any = False
            if self._handle_optional_publish_tip(page, strict=False):
                handled_any = True

            if self._handle_optional_risk_confirm(page):
                handled_any = True

            if self._wait_until_text_visible(page, ["发布设置"], timeout_sec=0.8):
                return

            if not handled_any:
                self._sleep_interruptible(0.35)

        raise RuntimeError("未能进入发布设置弹窗，请检查发布提示/风险检测选择器。")

    def _handle_entry_prefill_prompt(self, page: Page, chapter: Chapter) -> None:
        delay_sec = max(0.0, float(self.config.post_entry_check_delay_sec))
        if delay_sec > 0:
            self.log(f"进入编辑页后等待 {delay_sec:.1f}s，检测是否存在已编辑提示。")
            self._sleep_interruptible(delay_sec)

        keywords = split_selector_chain(self.config.edited_prompt_keywords)
        if not keywords:
            return

        detected_keyword = ""
        for keyword in keywords:
            locator = page.get_by_text(keyword).first
            if locator.count() > 0:
                detected_keyword = keyword
                break

        if not detected_keyword:
            return

        self._emit_chapter_event(chapter, "uploading", "检测到已编辑提示，准备取消并清空", 16)
        self.log(f"检测到已编辑相关提示：{detected_keyword}，准备点击取消并清空自动填充内容。")

        clicked = self._click_optional_locator(
            page,
            split_selector_chain(self.config.edited_prompt_cancel_selectors),
            timeout_ms=3_000,
        )
        if not clicked:
            self._click_optional_text(page, ["取消", "放弃", "关闭", "不用了"], timeout_ms=1_500)

        self._sleep_interruptible(self.config.action_delay_sec)

    def _clear_prefilled_fields(self, page: Page, chapter: Chapter) -> None:
        cleared_any = False

        chapter_no_locator, _ = self._find_optional_visible_locator(
            page,
            split_selector_chain(self.config.chapter_no_selectors),
            timeout_ms=1_200,
        )
        if chapter_no_locator:
            self._clear_field_value(chapter_no_locator)
            cleared_any = True

        title_locator, _ = self._find_optional_visible_locator(
            page,
            split_selector_chain(self.config.title_selectors),
            timeout_ms=1_200,
        )
        if title_locator:
            self._clear_field_value(title_locator)
            cleared_any = True

        content_locator, _ = self._find_optional_visible_locator(
            page,
            split_selector_chain(self.config.content_selectors),
            timeout_ms=1_200,
        )
        if content_locator:
            self._clear_field_value(content_locator)
            cleared_any = True

        if cleared_any:
            self._emit_chapter_event(chapter, "uploading", "已清空平台自动填入内容", 24)
            self.log("已清空页面内可能存在的自动填入内容，将重新填写目标章节内容。")

    def _split_chapter_title(self, chapter: Chapter) -> tuple[int, str]:
        matched = re.match(r"^\s*第\s*0*([0-9]+)\s*章\s*(.*)$", chapter.title)
        if not matched:
            return chapter.index, chapter.title

        number = int(matched.group(1)) if matched.group(1) else chapter.index
        title = matched.group(2).strip()
        return number, title

    def _ensure_editor_ready(self, page: Page) -> Page:
        deadline = time.time() + self.config.login_wait_timeout_sec
        last_log = 0.0
        last_nav = 0.0
        current_page = self._safe_latest_page(page)

        while time.time() < deadline:
            self._ensure_not_stopped()

            current_page = self._safe_latest_page(current_page)
            if self._is_manage_page(current_page):
                self._chapter_manage_url = self._safe_page_url(current_page)
                current_page = self._open_new_chapter_from_manage(current_page)

            title_locator, _ = self._find_optional_visible_locator(
                current_page,
                split_selector_chain(self.config.title_selectors),
                timeout_ms=800,
            )
            content_locator, _ = self._find_optional_visible_locator(
                current_page,
                split_selector_chain(self.config.content_selectors),
                timeout_ms=800,
            )
            if title_locator and content_locator:
                return current_page

            now = time.time()
            if now - last_nav > 12:
                current_page = self._navigate_to_publish_page(current_page)
                last_nav = now

            if now - last_log > 10:
                self.log("尚未检测到编辑器控件，若未登录请先登录并进入发布页，程序将自动继续。")
                current_url = self._safe_page_url(current_page)
                if current_url:
                    self.log(f"当前 URL：{current_url}")
                last_log = now

            self._sleep_interruptible(1.0)

        raise RuntimeError("等待登录或发布编辑器超时，请确认已登录并进入章节发布页面。")

    def _navigate_to_publish_page(self, page: Page) -> Page:
        if self.config.force_create_chapter_entry or self.config.use_navigation_workflow:
            return self._navigate_with_workflow(page)

        if self.config.publish_url:
            current_url = self._safe_page_url(page)
            if "/publish/" not in current_url:
                page.goto(self.config.publish_url, wait_until="domcontentloaded", timeout=90_000)
        return self._safe_latest_page(page)

    def _navigate_with_workflow(self, page: Page) -> Page:
        current = self._safe_latest_page(page)
        try:
            url = self._safe_page_url(current)
            if "/publish/" in url:
                return current

            if "/chapter-manage/" in url:
                self._chapter_manage_url = url
                return self._open_new_chapter_from_manage(current)

            if "enter_from=menu" in (url or "").lower():
                self.log("检测到已进入番茄首页，正在切换到作家后台小说管理页。")
                current.goto(self.config.workflow_entry_url(), wait_until="domcontentloaded", timeout=90_000)
                current = self._safe_latest_page(current)
                url = self._safe_page_url(current)
                if "/chapter-manage/" in url:
                    self._chapter_manage_url = url
                    return self._open_new_chapter_from_manage(current)
                if "/publish/" in url:
                    return current

            navigated = False
            if self._chapter_manage_url:
                if self._chapter_manage_url != url:
                    current.goto(self._chapter_manage_url, wait_until="domcontentloaded", timeout=90_000)
                    navigated = True
            elif self.config.book_manage_url:
                if "/main/writer/book-manage" not in (url or "").lower():
                    current.goto(self.config.book_manage_url, wait_until="domcontentloaded", timeout=90_000)
                    navigated = True
            elif self.config.writer_entry_url:
                if not self._is_book_portal_page(url):
                    current.goto(self.config.writer_entry_url, wait_until="domcontentloaded", timeout=90_000)
                    navigated = True

            if navigated:
                current = self._safe_latest_page(current)
                url = self._safe_page_url(current)

            if "enter_from=menu" in (url or "").lower():
                current.goto(self.config.workflow_entry_url(), wait_until="domcontentloaded", timeout=90_000)
                current = self._safe_latest_page(current)
                url = self._safe_page_url(current)

            if "/chapter-manage/" in url:
                self._chapter_manage_url = url
                return self._open_new_chapter_from_manage(current)

            if self._try_open_target_book_entry(current):
                current = self._safe_latest_page(current)
                url = self._safe_page_url(current)
                if "/chapter-manage/" in url:
                    self._chapter_manage_url = url
                    return self._open_new_chapter_from_manage(current)
                if "/publish/" in url:
                    return current
            elif self.config.book_name.strip() or self._extract_target_book_id():
                raise RuntimeError(
                    "未能定位到目标书籍入口，已停止执行以避免误点其它小说。"
                    "请检查 book_name 或 publish_url/book_manage_url 是否对应目标书籍。"
                )

            self._click_optional_text(current, ["作品管理"], timeout_ms=1_500)
            self._click_optional_text(current, ["小说"], timeout_ms=1_500)

            if self.config.book_name:
                self._click_optional_text(current, [self.config.book_name], timeout_ms=8_000)

            current = self._safe_latest_page(current)
            url = self._safe_page_url(current)
            if "/chapter-manage/" in url:
                self._chapter_manage_url = url
                return self._open_new_chapter_from_manage(current)

            if self._try_open_target_book_entry(current):
                current = self._safe_latest_page(current)
                url = self._safe_page_url(current)
                if "/chapter-manage/" in url:
                    self._chapter_manage_url = url
                    return self._open_new_chapter_from_manage(current)
                if "/publish/" in url:
                    return current
            elif self.config.book_name.strip() or self._extract_target_book_id():
                raise RuntimeError(
                    "已进入小说管理页但未找到目标书籍入口，已停止执行以避免误点其它小说。"
                )

            self._click_optional_locator(current, split_selector_chain(self.config.create_chapter_selectors), timeout_ms=3_000)
            current = self._safe_latest_page(current)
            if self._is_manage_page(current):
                self._chapter_manage_url = self._safe_page_url(current)
                return self._open_new_chapter_from_manage(current)

            current_url = self._safe_page_url(current)
            if (
                self.config.publish_url
                and "/publish/" not in current_url
                and (not self.config.force_create_chapter_entry)
            ):
                current.goto(self.config.publish_url, wait_until="domcontentloaded", timeout=90_000)
        except Exception as exc:
            self.log(f"导航流程未完成（将继续重试）：{exc}")
        return self._safe_latest_page(current)

    def _is_book_portal_page(self, url: str) -> bool:
        lower_url = (url or "").lower()
        if "/main/writer/book-manage" in lower_url:
            return True
        if "/main/writer" in lower_url and "/publish/" not in lower_url and "/chapter-manage/" not in lower_url:
            return True
        return False

    def _extract_target_book_id(self) -> str:
        candidates = [
            self._chapter_manage_url,
            self.config.book_manage_url,
            self.config.publish_url,
        ]
        patterns = [
            r"/main/writer/(\d+)/publish",
            r"/chapter-manage/(\d+)",
            r"/main/writer/chapter-manage/(\d+)",
        ]

        for item in candidates:
            text = (item or "").strip()
            if not text:
                continue
            for pattern in patterns:
                matched = re.search(pattern, text)
                if matched:
                    return matched.group(1)
        return ""

    def _try_open_target_book_entry(self, page: Page) -> bool:
        book_id = self._extract_target_book_id()
        if not book_id:
            return False

        selectors = [
            f"a[href*='chapter-manage/{book_id}']",
            f"a[href*='/main/writer/{book_id}/publish/']",
            f"a[href*='{book_id}'][href*='publish']",
            f"a[href*='{book_id}'][href*='chapter-manage']",
        ]

        before_url = self._safe_page_url(page)
        for selector in selectors:
            locator, used_selector = self._find_optional_visible_locator(page, [selector], timeout_ms=1_500)
            if not locator:
                continue
            self.log(f"命中目标小说入口控件：{used_selector}")
            try:
                locator.click(timeout=3_000)
                self._sleep_interruptible(self.config.action_delay_sec)
                current = self._safe_latest_page(page)
                after_url = self._safe_page_url(current)
                if after_url and after_url != before_url:
                    self.log(f"已进入目标小说流程页面：{after_url}")
                return True
            except Exception:
                continue

        return False

    def _open_new_chapter_from_manage(self, page: Page) -> Page:
        create_locator, used_selector = self._find_visible_locator(
            page,
            split_selector_chain(self.config.create_chapter_selectors),
            "新建章节按钮",
        )
        self.log(f"新建章节按钮匹配：{used_selector}")

        baseline_page = self._safe_latest_page(page)

        try:
            with page.context.expect_page(timeout=5_000) as page_event:
                create_locator.click(timeout=8_000)
            new_page = page_event.value
            new_page.wait_for_load_state("domcontentloaded", timeout=90_000)
            self._register_new_page(new_page)
            self.log("已打开新章节页面（新标签页）。")
            return new_page
        except PlaywrightTimeoutError:
            create_locator.click(timeout=8_000)
            self._sleep_interruptible(self.config.action_delay_sec)

            current_page = self._safe_latest_page(page)
            if "/publish/" in self._safe_page_url(current_page):
                self.log("新建章节在当前页面完成跳转。")
                return current_page

            if current_page is not baseline_page:
                self._register_new_page(current_page)
                self.log("检测到新页面，已自动切换。")
                return current_page
            return baseline_page

    def _register_new_page(self, page: Page) -> None:
        self._new_pages_since_cleanup += 1
        if self._new_pages_since_cleanup < 3:
            return

        latest = self._safe_latest_page(page)
        try:
            pages = [item for item in latest.context.pages if not item.is_closed()]
        except Exception:
            self._new_pages_since_cleanup = 0
            return

        closed = 0
        for item in pages:
            if item is latest:
                continue
            try:
                item.close()
                closed += 1
            except Exception:
                continue

        self._new_pages_since_cleanup = 0
        if closed > 0:
            self.log(f"新页面累计达到阈值，已自动关闭旧页面 {closed} 个以降低内存占用。")

    def _throttle_wait_with_manage_sync(self, page: Page, seconds: float) -> Page:
        end_time = time.time() + max(0.0, float(seconds))
        has_synced = False

        while time.time() < end_time:
            self._ensure_not_stopped()

            remaining = end_time - time.time()
            if (not has_synced) and remaining <= max(1.2, seconds * 0.6):
                latest_page = self._safe_latest_page(page)
                self._sync_progress_from_manage_page(latest_page, reason="节流等待校验")
                has_synced = True

            time.sleep(min(0.25, max(0.01, remaining)))

        latest_page = self._safe_latest_page(page)
        self._sync_progress_from_manage_page(latest_page, reason="节流结束校验")
        return latest_page

    def _sync_progress_from_manage_page(self, page: Page, reason: str) -> None:
        if not self._is_manage_page(page):
            return

        indices = self._extract_manage_visible_chapter_indices(page)
        if not indices:
            self.log("章节管理页同步进度：未解析到章节列表行，跳过本次同步。")
            return

        latest_index = max(indices)
        if latest_index <= 0:
            self.log("章节管理页同步进度：未解析到章节序号，跳过本次同步。")
            return

        local_last = self._get_last_uploaded_index()
        if latest_index > local_last:
            self.progress_store.sync_last_uploaded_index(latest_index, source=reason)
            self.log(
                f"章节管理页同步进度：检测到最新第 {latest_index} 章，"
                f"本地进度已从第 {local_last} 章更新。"
            )
            return

        self.log(
            f"章节管理页同步进度：页面可见章节最大第 {latest_index} 章，本地为第 {local_last} 章。"
        )

    def _is_chapter_existing_in_manage_page(self, page: Page, chapter_index: int) -> bool:
        if not self._is_manage_page(page):
            return False

        indices = self._extract_manage_visible_chapter_indices(page)
        return int(chapter_index) in indices

    def _extract_manage_visible_chapter_indices(self, page: Page) -> set[int]:
        if not self._is_manage_page(page):
            return set()

        try:
            row_texts = page.evaluate(
                """
                () => {
                    const selectors = [
                        '.arco-table-body table tbody tr',
                        '.arco-table tbody tr',
                        'table tbody tr',
                    ];

                    let rows = [];
                    for (const selector of selectors) {
                        const found = Array.from(document.querySelectorAll(selector));
                        if (found.length > rows.length) {
                            rows = found;
                        }
                    }

                    return rows.slice(0, 300).map((row) =>
                        (row.innerText || '').replace(/\\s+/g, ' ').trim()
                    ).filter(Boolean);
                }
                """
            )
        except Exception:
            return set()

        if not isinstance(row_texts, list):
            return set()

        return self._parse_manage_row_indices([str(item) for item in row_texts])

    def _parse_manage_row_indices(self, row_texts: list[str]) -> set[int]:
        status_tokens = ["已发布", "审核中", "待审核", "审核通过", "发布中"]
        indices: set[int] = set()
        for row_text in row_texts:
            text = (row_text or "").strip()
            if not text:
                continue
            if not any(token in text for token in status_tokens):
                continue

            matched = re.search(r"第\s*0*([0-9]{1,6})\s*章", text)
            if not matched:
                continue

            try:
                indices.add(int(matched.group(1)))
            except Exception:
                continue
        return indices

    def _extract_latest_manage_chapter_index(self, page: Page) -> int:
        indices = self._extract_manage_visible_chapter_indices(page)
        if not indices:
            return 0
        return max(indices)

    def _get_last_uploaded_index(self) -> int:
        try:
            state = self.progress_store.load()
            return max(0, int(state.get("last_uploaded_index", 0)))
        except Exception:
            return 0

    def _safe_latest_page(self, page: Page) -> Page:
        try:
            pages = [item for item in page.context.pages if not item.is_closed()]
            if not pages:
                return page
            return pages[-1]
        except Exception:
            return page

    def _safe_page_url(self, page: Page) -> str:
        try:
            return page.url or ""
        except Exception:
            return ""

    def _is_manage_page(self, page: Page) -> bool:
        return "/chapter-manage/" in self._safe_page_url(page)

    def _click_optional_text(self, page: Page, texts: list[str], timeout_ms: int) -> bool:
        for text in texts:
            if not text.strip():
                continue
            locator = page.get_by_text(text).first
            try:
                locator.wait_for(state="visible", timeout=timeout_ms)
                locator.click(timeout=timeout_ms)
                self._sleep_interruptible(self.config.action_delay_sec)
                return True
            except Exception:
                continue
        return False

    def _click_optional_locator(self, page: Page, selectors: list[str], timeout_ms: int) -> bool:
        locator, _ = self._find_optional_visible_locator(page, selectors, timeout_ms=timeout_ms)
        if not locator:
            return False
        try:
            locator.scroll_into_view_if_needed(timeout=min(timeout_ms, 1_500))
            locator.click(timeout=timeout_ms)
            self._sleep_interruptible(self.config.action_delay_sec)
            return True
        except Exception:
            try:
                locator.click(timeout=timeout_ms, force=True)
                self._sleep_interruptible(self.config.action_delay_sec)
                return True
            except Exception:
                return False

    def _handle_optional_publish_tip(self, page: Page, strict: bool = False) -> bool:
        hint_hit = self._wait_until_text_visible(page, ["发布提示", "检测到你"], timeout_sec=1.8)
        if not hint_hit:
            return False

        selectors = split_selector_chain(self.config.continue_prompt_selectors)
        clicked = self._click_optional_locator(page, selectors, timeout_ms=2_500)
        if not clicked:
            clicked = self._click_optional_text(
                page,
                ["提交", "确定提交", "继续发布", "去提交", "继续", "确定"],
                timeout_ms=1_500,
            )

        if clicked:
            self.log("已处理发布提示弹窗并点击提交。")
            return True

        if strict:
            raise RuntimeError("检测到发布提示弹窗，但未定位到“提交/继续”按钮。")

        self.log("检测到发布提示弹窗，但未能自动点击提交按钮，等待重试。")
        return False

    def _handle_optional_risk_confirm(self, page: Page) -> bool:
        has_risk_text = self._wait_until_text_visible(
            page,
            ["内容风险检测", "是否进行内容风险检测"],
            timeout_sec=1.8,
        )
        if not has_risk_text:
            return False

        selectors = split_selector_chain(self.config.risk_confirm_selectors)
        clicked = self._click_optional_locator(page, selectors, timeout_ms=2_500)
        if not clicked:
            clicked = self._click_optional_text(page, ["确定", "确认", "继续"], timeout_ms=1_200)

        if clicked:
            self.log("已处理内容风险检测确认。")
            return True

        self.log("检测到风险检测弹窗，但未定位到确认按钮，等待重试。")
        return False

    def _handle_publish_settings(self, page: Page, decision: PublishDecision, chapter: Chapter) -> None:
        settings_opened = self._wait_until_text_visible(page, ["发布设置"], timeout_sec=10)
        if not settings_opened:
            raise RuntimeError("未检测到发布设置弹窗，无法执行 AI/定时发布设置。")

        ai_clicked = self._click_optional_locator(
            page,
            split_selector_chain(self.config.ai_no_selectors),
            timeout_ms=2_000,
        )
        if not ai_clicked:
            ai_clicked = self._click_optional_text(page, ["否"], timeout_ms=1_300)

        if not ai_clicked:
            try:
                radio = page.get_by_role("radio", name="否").first
                radio.wait_for(state="visible", timeout=1_000)
                radio.click(timeout=1_800)
                ai_clicked = True
            except Exception:
                ai_clicked = False

        if ai_clicked:
            self._emit_chapter_event(chapter, "uploading", "已设置是否使用AI=否", 76)
        else:
            self.log("未明确定位到“是否使用AI=否”单选项，继续后续发布流程。")

        if decision.use_schedule and decision.scheduled_at:
            self._set_schedule_mode(page, decision.scheduled_at)
            self._emit_chapter_event(
                chapter,
                "scheduled",
                f"定时发布：{decision.scheduled_at.strftime('%Y-%m-%d %H:%M')}",
                80,
            )
        else:
            self._set_schedule_toggle(page, enabled=False)
            self._emit_chapter_event(chapter, "uploading", "定时发布已关闭（当日发布）", 80)

        confirm_selectors = split_selector_chain(self.config.publish_setting_confirm_selectors)
        locator, used_selector = self._find_optional_visible_locator(page, confirm_selectors, timeout_ms=3_500)
        if not locator:
            locator, used_selector = self._find_visible_locator(
                page,
                split_selector_chain(self.config.confirm_button_selectors),
                "发布设置确认按钮",
            )
        self.log(f"发布设置确认按钮匹配：{used_selector}")
        locator.click(timeout=8_000)
        self._sleep_interruptible(self.config.action_delay_sec)

    def _set_schedule_mode(self, page: Page, scheduled_at: datetime) -> None:
        self._set_schedule_toggle(page, enabled=True)

        date_text = scheduled_at.strftime("%Y-%m-%d")
        time_text = scheduled_at.strftime("%H:%M")

        max_picker_retry = 4
        last_error: Exception | None = None
        for attempt in range(1, max_picker_retry + 1):
            date_locator: Locator | None = None
            time_locator: Locator | None = None
            try:
                # 先完成日期选择，再处理时间，避免时间面板遮挡日期输入。
                date_locator, used_date_selector = self._find_optional_visible_locator(
                    page,
                    split_selector_chain(self.config.schedule_date_selectors),
                    timeout_ms=2_200,
                )
                if not date_locator:
                    raise RuntimeError("未定位到定时日期控件，请检查 schedule_date_selectors。")

                self.log(f"定时日期控件匹配：{used_date_selector}")
                self._set_field_value(date_locator, date_text)
                self._sleep_interruptible(self.config.action_delay_sec)

                self._commit_schedule_date_picker(page, date_locator, date_text)
                if not self._verify_schedule_field_value(date_locator, date_text, field_type="date"):
                    raise RuntimeError("日期面板确认后日期值不一致，请检查日期控件行为。")

                self.log("日期已确认，开始处理时间选择。")

                time_locator, used_time_selector = self._find_optional_visible_locator(
                    page,
                    split_selector_chain(self.config.schedule_time_selectors),
                    timeout_ms=2_200,
                )
                if not time_locator:
                    raise RuntimeError("未定位到定时时间控件，请检查 schedule_time_selectors。")

                self.log(f"定时时间控件匹配：{used_time_selector}")
                self._set_field_value(time_locator, time_text)
                self._sleep_interruptible(self.config.action_delay_sec)

                self._commit_schedule_time_picker(page, time_locator)
                if not self._verify_schedule_field_value(time_locator, time_text, field_type="time"):
                    raise RuntimeError("时间面板确认后时间值不一致，请检查时间控件行为。")

                self.log(f"已设置定时发布：{date_text} {time_text}")
                return
            except Exception as exc:
                last_error = exc
                debug_info = self._collect_schedule_picker_debug(page, date_locator, time_locator)
                self._record_autofix_event(
                    "schedule-picker",
                    f"attempt={attempt}/{max_picker_retry}; error={exc}; debug={debug_info}",
                )
                self.log(f"定时日期/时间第 {attempt} 次选择失败：{exc}")
                if attempt >= max_picker_retry:
                    break

                self._close_picker_popups(page)
                self._sleep_interruptible(min(1.2, 0.35 * attempt + self.config.action_delay_sec))

        raise RuntimeError(
            "定时日期/时间连续选择失败，请检查日期时间控件可交互状态。"
            f"最后错误：{last_error}"
        )

    def _set_schedule_toggle(self, page: Page, enabled: bool) -> None:
        toggle_locator, used_selector = self._find_optional_visible_locator(
            page,
            split_selector_chain(self.config.schedule_toggle_selectors),
            timeout_ms=2_000,
        )
        if not toggle_locator:
            self.log("未定位到定时开关控件，保持默认状态。")
            return

        try:
            aria_checked = (toggle_locator.get_attribute("aria-checked") or "").lower()
        except Exception:
            aria_checked = ""

        current_enabled = aria_checked == "true"
        if not aria_checked:
            try:
                class_name = (toggle_locator.get_attribute("class") or "").lower()
            except Exception:
                class_name = ""
            current_enabled = "checked" in class_name or "on" in class_name

        if current_enabled == enabled:
            return

        self.log(f"定时开关匹配：{used_selector}，目标状态：{'开' if enabled else '关'}")
        toggle_locator.click(timeout=3_000)
        self._sleep_interruptible(self.config.action_delay_sec)

    def _verify_schedule_field_value(self, locator: Locator, expected: str, field_type: str) -> bool:
        actual_raw = self._read_locator_value(locator)
        if field_type == "date":
            actual = self._normalize_date_value(actual_raw)
            target = self._normalize_date_value(expected)
        else:
            actual = self._normalize_time_value(actual_raw)
            target = self._normalize_time_value(expected)

        if not actual or not target:
            self.log(
                f"定时{field_type}核验失败：读取值='{actual_raw}'，期望='{expected}'。"
            )
            return False

        matched = actual == target
        if not matched:
            self.log(
                f"定时{field_type}核验不一致：实际='{actual}'，期望='{target}'。"
            )
        return matched

    def _commit_schedule_date_picker(self, page: Page, date_locator: Locator, target_date: str) -> None:
        normalized_target = self._normalize_date_value(target_date)
        if not normalized_target:
            raise RuntimeError(f"目标日期格式无效：{target_date}")

        target_day = int(normalized_target[-2:])
        day_text = str(target_day)
        picker_opened = self._ensure_picker_open(page, date_locator, picker_type="date")
        if not picker_opened:
            self.log("日期弹窗状态未明确识别，尝试直接命中目标日期单元。")
            self._record_autofix_event(
                "schedule-picker",
                "date-popup-unconfirmed; continue with direct day targeting",
            )

        self._sleep_interruptible(self.config.action_delay_sec)

        clicked = False
        try:
            clicked = bool(
                page.evaluate(
                    """
                    (targetDay) => {
                        const textOf = (el) => (el?.textContent || '').replace(/\\s+/g, ' ').trim();
                        const hasClass = (el, key) =>
                            (el?.className || '').toString().toLowerCase().includes(key);

                        const dispatchClick = (el) => {
                            if (!el) {
                                return false;
                            }
                            el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
                            el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
                            el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
                            return true;
                        };

                        const rootSelectors = [
                            '.arco-trigger-popup',
                            '.arco-picker-dropdown',
                            '.arco-picker-panel',
                            '.arco-picker-container',
                            "[class*='picker-popup']",
                            "[class*='picker-dropdown']",
                            "[class*='picker-panel']",
                            "[role='dialog']",
                            'body > div',
                        ];

                        const roots = [];
                        const seen = new Set();
                        for (const selector of rootSelectors) {
                            const found = Array.from(document.querySelectorAll(selector));
                            for (const item of found) {
                                if (seen.has(item)) {
                                    continue;
                                }
                                seen.add(item);
                                roots.push(item);
                            }
                        }

                        for (let i = roots.length - 1; i >= 0; i -= 1) {
                            const root = roots[i];
                            const allCells = Array.from(
                                root.querySelectorAll(
                                    '.arco-picker-cell, .arco-picker-cell-in-view, .arco-picker-cell-date, [class*="picker-cell"], [role="gridcell"], [data-day]'
                                )
                            );
                            const candidates = allCells.filter((cell) => {
                                const text = textOf(cell);
                                if (text !== targetDay) {
                                    return false;
                                }
                                const owner = hasClass(cell, 'arco-picker-cell') ? cell : cell.closest('.arco-picker-cell');
                                if (owner && hasClass(owner, 'disabled')) {
                                    return false;
                                }
                                return true;
                            });

                            const inViewCandidate = candidates.find((cell) => {
                                const owner = hasClass(cell, 'arco-picker-cell') ? cell : cell.closest('.arco-picker-cell');
                                return owner ? hasClass(owner, 'in-view') : false;
                            });
                            if (dispatchClick(inViewCandidate || candidates[0])) {
                                return true;
                            }

                            const selectedCells = Array.from(root.querySelectorAll('.arco-picker-cell-selected'));
                            for (const selectedCell of selectedCells) {
                                if (textOf(selectedCell) === targetDay) {
                                    if (dispatchClick(selectedCell)) {
                                        return true;
                                    }
                                }
                            }
                        }
                        return false;
                    }
                    """,
                    day_text,
                )
            )
        except Exception:
            clicked = False

        if not clicked:
            locator, _ = self._find_optional_visible_locator(
                page,
                [
                    f".arco-picker-cell-in-view:has-text('{day_text}')",
                    f".arco-picker-cell:has-text('{day_text}')",
                    f"[class*='picker-cell-in-view']:has-text('{day_text}')",
                    f"[class*='picker-cell']:has-text('{day_text}')",
                    f"[role='gridcell']:has-text('{day_text}')",
                    f"[data-day='{target_day}']",
                ],
                timeout_ms=1_500,
            )
            if locator:
                try:
                    locator.click(timeout=2_000)
                    clicked = True
                except Exception:
                    clicked = False

        if not clicked:
            raise RuntimeError("日期输入后未能点击日期面板中的目标日期单元。")

        self.log(f"已点击日期面板中的第 {day_text} 日。")
        self._sleep_interruptible(self.config.action_delay_sec)

        actual_date = self._normalize_date_value(self._read_locator_value(date_locator))
        if actual_date != normalized_target:
            raise RuntimeError(
                f"日期点击后未生效：目标={normalized_target}，实际={actual_date or '空'}"
            )

    def _commit_schedule_time_picker(self, page: Page, time_locator: Locator) -> None:
        picker_opened = self._ensure_picker_open(page, time_locator, picker_type="time")
        if not picker_opened:
            self.log("时间弹窗状态未明确识别，尝试直接命中“确定”按钮。")
            self._record_autofix_event(
                "schedule-picker",
                "time-popup-unconfirmed; continue with direct confirm targeting",
            )

        self._sleep_interruptible(self.config.action_delay_sec)

        clicked = False
        try:
            clicked = bool(
                page.evaluate(
                    """
                    () => {
                        const roots = Array.from(document.querySelectorAll('.arco-trigger-popup, .arco-picker-dropdown, .arco-picker-panel'));
                        for (let i = roots.length - 1; i >= 0; i -= 1) {
                            const root = roots[i];
                            const btn = Array.from(root.querySelectorAll('button')).find(
                                (item) => {
                                    const text = (item.textContent || '').trim();
                                    return text === '确定' || text === '确认';
                                }
                            );
                            if (btn) {
                                btn.dispatchEvent(new MouseEvent('click', { bubbles: true }));
                                return true;
                            }
                        }
                        return false;
                    }
                    """
                )
            )
        except Exception:
            clicked = False

        if not clicked:
            clicked = self._click_optional_locator(
                page,
                [
                    ".arco-trigger-popup button:has-text('确定')",
                    ".arco-picker-dropdown button:has-text('确定')",
                    ".arco-picker-panel button:has-text('确定')",
                    "[class*='picker'] button:has-text('确定')",
                    "[role='dialog'] button:has-text('确定')",
                    "button:has-text('确定')",
                ],
                timeout_ms=1_800,
            )

        if not clicked:
            raise RuntimeError("时间输入后未能点击时间面板中的“确定”按钮。")

        self.log("已点击时间面板“确定”按钮。")
        self._sleep_interruptible(self.config.action_delay_sec)

    def _close_picker_popups(self, page: Page) -> None:
        for _ in range(2):
            if not self._is_any_picker_popup_visible(page):
                return
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            self._sleep_interruptible(0.08)

        if self._is_any_picker_popup_visible(page):
            try:
                page.mouse.click(6, 6)
            except Exception:
                return
            self._sleep_interruptible(0.08)

    def _is_any_picker_popup_visible(self, page: Page) -> bool:
        try:
            return bool(
                page.evaluate(
                    """
                    () => {
                        const rootSelectors = [
                            '.arco-trigger-popup',
                            '.arco-picker-dropdown',
                            '.arco-picker-panel',
                            '.arco-picker-container',
                            "[class*='picker-popup']",
                            "[class*='picker-dropdown']",
                            "[class*='picker-panel']",
                            "[role='dialog']",
                            'body > div',
                        ];

                        const roots = [];
                        const seen = new Set();
                        for (const selector of rootSelectors) {
                            const found = Array.from(document.querySelectorAll(selector));
                            for (const item of found) {
                                if (seen.has(item)) {
                                    continue;
                                }
                                seen.add(item);
                                roots.push(item);
                            }
                        }
                        for (const root of roots) {
                            const style = window.getComputedStyle(root);
                            if (!style || style.visibility === 'hidden' || style.display === 'none') {
                                continue;
                            }
                            const rect = root.getBoundingClientRect();
                            if (rect.width > 0 && rect.height > 0) {
                                return true;
                            }
                        }
                        return false;
                    }
                    """
                )
            )
        except Exception:
            return False

    def _try_open_picker_by_icon(self, page: Page, picker_type: str) -> bool:
        if picker_type == "date":
            selectors = [
                ".arco-picker:has(input[placeholder*='日期']) .arco-picker-suffix",
                ".arco-picker-range:has(input[placeholder*='日期']) .arco-picker-suffix",
                ".arco-picker:has(input[placeholder*='日期']) button",
                "input[placeholder*='日期']",
            ]
        else:
            selectors = [
                ".arco-picker:has(input[placeholder*='时间']) .arco-picker-suffix",
                ".arco-picker-range:has(input[placeholder*='时间']) .arco-picker-suffix",
                ".arco-picker:has(input[placeholder*='时间']) button",
                "input[placeholder*='时间']",
            ]

        return self._click_optional_locator(page, selectors, timeout_ms=1_000)

    def _collect_schedule_picker_debug(
        self,
        page: Page,
        date_locator: Locator | None,
        time_locator: Locator | None,
    ) -> str:
        date_value = self._read_locator_value(date_locator) if date_locator else ""
        time_value = self._read_locator_value(time_locator) if time_locator else ""
        popup_snapshot: dict | str
        try:
            popup_snapshot = page.evaluate(
                """
                () => {
                    const rootSelectors = [
                        '.arco-trigger-popup',
                        '.arco-picker-dropdown',
                        '.arco-picker-panel',
                        '.arco-picker-container',
                        "[class*='picker-popup']",
                        "[class*='picker-dropdown']",
                        "[class*='picker-panel']",
                        "[role='dialog']",
                        'body > div',
                    ];

                    const roots = [];
                    const seen = new Set();
                    for (const selector of rootSelectors) {
                        const found = Array.from(document.querySelectorAll(selector));
                        for (const item of found) {
                            if (seen.has(item)) {
                                continue;
                            }
                            seen.add(item);
                            roots.push(item);
                        }
                    }
                    const visible = roots.filter((root) => {
                        const style = window.getComputedStyle(root);
                        if (!style || style.visibility === 'hidden' || style.display === 'none') {
                            return false;
                        }
                        const rect = root.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    });

                    const top = visible.length > 0 ? visible[visible.length - 1] : null;
                    return {
                        popupCount: roots.length,
                        visiblePopupCount: visible.length,
                        topHasDateCell: !!(
                            top && top.querySelector('.arco-picker-cell, .arco-picker-cell-in-view, [class*="picker-cell"], [role="gridcell"]')
                        ),
                        topHasTimePanel: !!(
                            top && top.querySelector('.arco-picker-time, .arco-picker-time-list, .arco-picker-time-column, [class*="time-list"], [class*="time-column"]')
                        ),
                        topText: (top?.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 120),
                    };
                }
                """
            )
        except Exception as exc:
            popup_snapshot = f"snapshot-error:{exc}"

        return f"date={date_value or '空'}; time={time_value or '空'}; popup={popup_snapshot}"

    def _record_autofix_event(self, category: str, message: str) -> None:
        try:
            progress_path = Path(self.config.progress_file).expanduser()
            if not progress_path.is_absolute():
                progress_path = Path.cwd() / progress_path
            log_path = progress_path.resolve().with_name("autofix.log")
            log_path.parent.mkdir(parents=True, exist_ok=True)

            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with log_path.open("a", encoding="utf-8") as fp:
                fp.write(f"[{stamp}] [{category}] {message}\n")
        except Exception:
            return

    def _ensure_picker_open(self, page: Page, locator: Locator, picker_type: str) -> bool:
        if self._is_picker_popup_visible(page, picker_type):
            return True

        if self._is_any_picker_popup_visible(page):
            self._close_picker_popups(page)
            if self._is_picker_popup_visible(page, picker_type):
                return True

        action_hint_opened = False
        attempts = [
            lambda: self._try_open_picker_by_icon(page, picker_type),
            lambda: locator.click(timeout=1_200, force=True),
            lambda: locator.dispatch_event("click"),
            lambda: locator.evaluate(
                """
                (el) => {
                    el.focus();
                    el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
                    el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
                    el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
                }
                """
            ),
            lambda: locator.click(timeout=1_200),
        ]

        for action in attempts:
            try:
                result = action()
                if isinstance(result, bool):
                    action_hint_opened = action_hint_opened or result
                else:
                    action_hint_opened = True
            except Exception:
                pass

            self._sleep_interruptible(0.12)
            if self._is_picker_popup_visible(page, picker_type):
                return True

        return action_hint_opened

    def _is_picker_popup_visible(self, page: Page, picker_type: str) -> bool:
        try:
            return bool(
                page.evaluate(
                    """
                    (kind) => {
                        const rootSelectors = [
                            '.arco-trigger-popup',
                            '.arco-picker-dropdown',
                            '.arco-picker-panel',
                            '.arco-picker-container',
                            "[class*='picker-popup']",
                            "[class*='picker-dropdown']",
                            "[class*='picker-panel']",
                            "[role='dialog']",
                            'body > div',
                        ];

                        const roots = [];
                        const seen = new Set();
                        for (const selector of rootSelectors) {
                            const found = Array.from(document.querySelectorAll(selector));
                            for (const item of found) {
                                if (seen.has(item)) {
                                    continue;
                                }
                                seen.add(item);
                                roots.push(item);
                            }
                        }

                        const isVisible = (el) => {
                            if (!el) {
                                return false;
                            }
                            const style = window.getComputedStyle(el);
                            if (!style || style.visibility === 'hidden' || style.display === 'none') {
                                return false;
                            }
                            const rect = el.getBoundingClientRect();
                            return rect.width > 0 && rect.height > 0;
                        };

                        for (let i = roots.length - 1; i >= 0; i -= 1) {
                            const root = roots[i];
                            if (!isVisible(root)) {
                                continue;
                            }

                            if (kind === 'date') {
                                const hasDateCells = !!root.querySelector(
                                    '.arco-picker-cell, .arco-picker-cell-in-view, .arco-picker-panel-date, [class*="picker-cell"], [role="gridcell"]'
                                );
                                const text = (root.textContent || '').replace(/\\s+/g, ' ').trim();
                                const hasDateText = /\\d{4}\\s*年\\s*\\d{1,2}\\s*月/.test(text) || text.includes('今天');
                                if (hasDateCells || hasDateText) {
                                    return true;
                                }
                            } else {
                                const hasTimePanel = root.querySelector(
                                    '.arco-picker-time, .arco-picker-time-list, .arco-picker-time-column, [class*="time-list"], [class*="time-column"]'
                                );
                                if (hasTimePanel) {
                                    return true;
                                }

                                const hasConfirm = Array.from(root.querySelectorAll('button')).some((btn) => {
                                    const text = (btn.textContent || '').trim();
                                    return text === '确定' || text === '确认';
                                });
                                if (hasConfirm) {
                                    return true;
                                }
                            }
                        }

                        return false;
                    }
                    """,
                    picker_type,
                )
            )
        except Exception:
            return False

    def _read_locator_value(self, locator: Locator) -> str:
        try:
            value = locator.input_value(timeout=1_500)
            if value is not None:
                text = value.strip()
                if text:
                    return text
        except Exception:
            pass

        try:
            value = locator.evaluate(
                """
                (el) => {
                    const fromValue = (el.value || '').trim();
                    if (fromValue) {
                        return fromValue;
                    }
                    const attrValue = (el.getAttribute('value') || '').trim();
                    if (attrValue) {
                        return attrValue;
                    }
                    return (el.textContent || '').trim();
                }
                """
            )
            if isinstance(value, str):
                return value.strip()
        except Exception:
            return ""

        return ""

    def _normalize_date_value(self, text: str) -> str:
        raw = (text or "").strip()
        if not raw:
            return ""

        matched = re.search(r"(\d{4})\D?(\d{1,2})\D?(\d{1,2})", raw)
        if not matched:
            return ""

        year = int(matched.group(1))
        month = int(matched.group(2))
        day = int(matched.group(3))
        if month < 1 or month > 12 or day < 1 or day > 31:
            return ""
        return f"{year:04d}-{month:02d}-{day:02d}"

    def _normalize_time_value(self, text: str) -> str:
        raw = (text or "").strip()
        if not raw:
            return ""

        matched = re.search(r"(\d{1,2})\s*:\s*(\d{2})", raw)
        if not matched:
            return ""

        hour = int(matched.group(1))
        minute = int(matched.group(2))
        if hour < 0 or hour > 23 or minute < 0 or minute > 59:
            return ""
        return f"{hour:02d}:{minute:02d}"

    def _wait_until_text_visible(self, page: Page, texts: list[str], timeout_sec: float) -> bool:
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            self._ensure_not_stopped()
            for text in texts:
                if not text.strip():
                    continue
                locator = page.get_by_text(text).first
                if locator.count() > 0:
                    return True
            self._sleep_interruptible(0.3)
        return False

    def _looks_like_daily_limit_error(self, message: str) -> bool:
        text = message.lower()
        signs = ["5万", "当日", "上限", "字数", "定时发布", "today"]
        return any(item in text for item in signs)

    def _click_optional_confirm_button(self, page: Page) -> None:
        selectors = split_selector_chain(self.config.confirm_button_selectors)
        if not selectors:
            return

        locator, used_selector = self._find_optional_visible_locator(page, selectors, timeout_ms=1_500)
        if not locator:
            return

        try:
            self.log(f"检测到确认发布弹窗，已点击：{used_selector}")
            locator.click(timeout=3_000)
            self._sleep_interruptible(self.config.action_delay_sec)
        except Exception:
            return

    def _find_optional_visible_locator(
        self,
        page: Page,
        selectors: list[str],
        timeout_ms: int,
    ) -> tuple[Locator | None, str]:
        if not selectors:
            return None, ""

        for selector in selectors:
            try:
                candidates = page.locator(selector)
                count = candidates.count()
            except Exception:
                continue

            if count <= 0:
                continue

            limit = min(count, 8)
            per_timeout = max(250, min(timeout_ms, 1_200))
            for index in range(limit):
                locator = candidates.nth(index)
                try:
                    locator.wait_for(state="visible", timeout=per_timeout)
                    return locator, f"{selector} [#{index}]"
                except Exception:
                    continue
        return None, ""

    def _find_visible_locator(
        self,
        page: Page,
        selectors: list[str],
        label: str,
    ) -> tuple[Locator, str]:
        if not selectors:
            raise RuntimeError(f"{label}选择器为空，请在 GUI 中配置。")

        locator, used_selector = self._find_optional_visible_locator(page, selectors, timeout_ms=3_000)
        if locator:
            return locator, used_selector

        debug_dump = self._collect_selector_debug_dump(page)
        raise RuntimeError(
            f"未找到可见的{label}控件。\n页面控件探测（用于配置选择器）：\n{debug_dump}"
        )

    def _set_field_value(self, locator: Locator, value: str) -> None:
        self._ensure_not_stopped()
        text = value.strip()
        if not text:
            raise ValueError("章节内容为空，已终止上传。")

        try:
            locator.click(timeout=5_000)
            locator.fill(text, timeout=8_000)
            return
        except Exception:
            pass

        locator.evaluate(
            """
            (el, fieldValue) => {
                const emit = (name) => el.dispatchEvent(new Event(name, { bubbles: true }));

                if (el.isContentEditable) {
                    el.focus();
                    if (document.getSelection) {
                        const range = document.createRange();
                        range.selectNodeContents(el);
                        const sel = document.getSelection();
                        if (sel) {
                            sel.removeAllRanges();
                            sel.addRange(range);
                        }
                    }
                    document.execCommand('insertText', false, fieldValue);
                    emit('input');
                    emit('change');
                    return;
                }

                el.value = fieldValue;
                emit('input');
                emit('change');
            }
            """,
            text,
        )

    def _clear_field_value(self, locator: Locator) -> None:
        self._ensure_not_stopped()
        try:
            locator.click(timeout=4_000)
            locator.fill("", timeout=6_000)
            return
        except Exception:
            pass

        locator.evaluate(
            """
            (el) => {
                const emit = (name) => el.dispatchEvent(new Event(name, { bubbles: true }));

                if (el.isContentEditable) {
                    el.innerHTML = '';
                    el.textContent = '';
                    emit('input');
                    emit('change');
                    return;
                }

                if ('value' in el) {
                    el.value = '';
                    emit('input');
                    emit('change');
                }
            }
            """
        )

    def _wait_for_publish_feedback(self, page: Page) -> bool:
        success_keywords = split_selector_chain(self.config.success_text_keywords)
        error_keywords = split_selector_chain(self.config.error_text_keywords)
        deadline = time.time() + self.config.success_wait_sec

        while time.time() < deadline:
            self._ensure_not_stopped()
            page = self._safe_latest_page(page)

            if self._is_manage_page(page):
                return True

            for keyword in error_keywords:
                if not keyword:
                    continue
                if page.get_by_text(keyword).count() > 0:
                    raise RuntimeError(f"页面提示错误：{keyword}")

            for keyword in success_keywords:
                if not keyword:
                    continue
                locator = page.get_by_text(keyword).first
                if locator.count() > 0:
                    return True

            self._sleep_interruptible(0.4)

        if self._is_manage_page(page):
            return True

        self.log("未捕获明确成功提示，且未检测到错误提示，按无错误继续。")
        return True

    def _ensure_not_stopped(self) -> None:
        if self.stop_event.is_set():
            raise RuntimeError("任务已被用户中止。")

    def _sleep_interruptible(self, seconds: float) -> None:
        end_time = time.time() + seconds
        while time.time() < end_time:
            self._ensure_not_stopped()
            time.sleep(min(0.25, end_time - time.time()))

    def _collect_selector_debug_dump(self, page: Page) -> str:
        try:
            snapshot = page.evaluate(
                """
                () => {
                    const trim = (text) => (text || '').replace(/\\s+/g, ' ').trim();
                    const inputs = Array.from(
                        document.querySelectorAll('input, textarea, [contenteditable="true"]')
                    ).slice(0, 20).map((el, idx) => ({
                        idx,
                        tag: el.tagName.toLowerCase(),
                        id: el.id || '',
                        cls: trim(el.className || ''),
                        name: el.getAttribute('name') || '',
                        placeholder: el.getAttribute('placeholder') || '',
                    }));

                    const buttons = Array.from(
                        document.querySelectorAll('button, [role="button"]')
                    ).slice(0, 20).map((el, idx) => ({
                        idx,
                        tag: el.tagName.toLowerCase(),
                        id: el.id || '',
                        cls: trim(el.className || ''),
                        text: trim(el.textContent || ''),
                    }));

                    return { inputs, buttons };
                }
                """
            )
        except Exception as exc:
            return f"控件探测失败：{exc}"

        input_lines = ["[可编辑控件]"]
        for item in snapshot.get("inputs", []):
            input_lines.append(
                "- "
                f"#{item.get('idx')} "
                f"tag={item.get('tag')} "
                f"id={item.get('id')} "
                f"name={item.get('name')} "
                f"placeholder={item.get('placeholder')} "
                f"class={item.get('cls')}"
            )

        button_lines = ["[按钮控件]"]
        for item in snapshot.get("buttons", []):
            button_lines.append(
                "- "
                f"#{item.get('idx')} "
                f"tag={item.get('tag')} "
                f"id={item.get('id')} "
                f"text={item.get('text')} "
                f"class={item.get('cls')}"
            )

        return "\n".join(input_lines + button_lines)
