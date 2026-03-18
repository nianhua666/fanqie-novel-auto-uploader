from __future__ import annotations

from dataclasses import asdict, dataclass, field


WRITER_ENTRY_DEFAULT = "https://fanqienovel.com/main/writer/"
BOOK_MANAGE_DEFAULT = "https://fanqienovel.com/main/writer/book-manage"


def split_selector_chain(raw: str) -> list[str]:
    return [item.strip() for item in raw.split("||") if item.strip()]


def merge_selector_chain(raw: str, required: list[str]) -> str:
    items = split_selector_chain(raw)
    for selector in required:
        if selector.strip() and selector not in items:
            items.append(selector)
    return "||".join(items)


@dataclass(slots=True)
class CleaningOptions:
    remove_sandwiched_blank_lines: bool = True
    collapse_multi_blank_lines: bool = True
    strip_trailing_spaces: bool = True


@dataclass(slots=True)
class AppConfig:
    novel_path: str = r"D:\AllDocument\Desktop\08_她逃婚那天，我失业了.txt"
    cleaned_output_path: str = ""
    writer_entry_url: str = WRITER_ENTRY_DEFAULT
    book_manage_url: str = BOOK_MANAGE_DEFAULT
    book_name: str = ""
    publish_url: str = (
        "https://fanqienovel.com/main/writer/7615867694440516632/"
        "publish/7617813445257216574?enter_from=newchapter_1"
    )
    use_navigation_workflow: bool = False
    force_create_chapter_entry: bool = True
    edge_profile_dir: str = ".runtime/edge-profile"
    progress_file: str = ".runtime/progress.json"
    start_chapter_index: int = 81
    manual_start_overrides_progress: bool = True
    login_wait_timeout_sec: int = 1800
    remaining_daily_chars: int = 50000
    schedule_interval_minutes: int = 5
    max_retries: int = 2
    min_delay_sec: float = 15.0
    max_delay_sec: float = 35.0
    action_delay_sec: float = 0.9
    success_wait_sec: float = 8.0
    post_entry_check_delay_sec: float = 5.0
    chapter_no_selectors: str = (
        "input[placeholder*='章']||"
        "input[placeholder*='章节']||"
        "input[aria-label*='章节']||"
        "input[type='number']"
    )
    title_selectors: str = (
        "input[placeholder*='标题']||"
        "input[placeholder*='章节']||"
        "textarea[placeholder*='标题']"
    )
    content_selectors: str = (
        "textarea[placeholder*='正文']||"
        "div[contenteditable='true']||"
        ".ProseMirror"
    )
    publish_button_selectors: str = (
        "button:has-text('发布')||"
        "button:has-text('提交')||"
        "button:has-text('保存并发布')||"
        "button.ant-btn-primary"
    )
    confirm_button_selectors: str = (
        "button:has-text('确认发布')||"
        "button:has-text('确认')||"
        "button:has-text('确定')||"
        "button:has-text('继续发布')"
    )
    next_step_button_selectors: str = (
        "button:has-text('下一步')||"
        "button:has-text('继续')||"
        "button.ant-btn-primary"
    )
    continue_prompt_selectors: str = (
        "button:has-text('继续')||"
        "button:has-text('去提交')||"
        "button:has-text('继续发布')||"
        "button:has-text('提交')||"
        "button:has-text('确定提交')"
    )
    risk_confirm_selectors: str = (
        "button:has-text('确定')||"
        "button:has-text('确认')||"
        "button:has-text('继续')"
    )
    publish_setting_confirm_selectors: str = (
        "button:has-text('确认发布')||"
        "button:has-text('确认')||"
        "button:has-text('提交')"
    )
    ai_no_selectors: str = (
        "label:has-text('否')||"
        "[role='radio']:has-text('否')||"
        "span:has-text('否')||"
        "div:has-text('否')"
    )
    schedule_toggle_selectors: str = (
        "label:has-text('定时发布') [role='switch']||"
        "[role='switch']||"
        "button[role='switch']"
    )
    schedule_date_selectors: str = (
        "input[placeholder*='日期']||"
        "input[placeholder*='YYYY']||"
        "input[aria-label*='日期']"
    )
    schedule_time_selectors: str = (
        "input[placeholder*='时间']||"
        "input[placeholder*='HH']||"
        "input[aria-label*='时间']"
    )
    create_chapter_selectors: str = (
        "button:has-text('创建章节')||"
        "a:has-text('创建章节')||"
        "button:has-text('新建章节')||"
        "a:has-text('新建章节')"
    )
    success_text_keywords: str = "发布成功||保存成功||提交成功||已保存到云端"
    error_text_keywords: str = (
        "发布失败||请求过于频繁||操作过于频繁||异常||"
        "超过当日上限||5万字||当日字数"
    )
    edited_prompt_keywords: str = "已编辑||继续编辑||草稿||未发布"
    edited_prompt_cancel_selectors: str = (
        "button:has-text('取消')||"
        "button:has-text('放弃')||"
        "button:has-text('关闭')||"
        "button:has-text('不用了')||"
        "button:has-text('重新创建')"
    )
    dry_run: bool = False
    clean_options: CleaningOptions = field(default_factory=CleaningOptions)

    def workflow_entry_url(self) -> str:
        """Return a stable workflow start URL for login and upload navigation."""
        return (
            self.book_manage_url.strip()
            or self.writer_entry_url.strip()
            or self.publish_url.strip()
        )

    @staticmethod
    def _normalize_writer_entry_url(raw: str) -> str:
        text = (raw or "").strip()
        if not text:
            return WRITER_ENTRY_DEFAULT

        lower_text = text.lower()
        if "enter_from=menu" in lower_text:
            return WRITER_ENTRY_DEFAULT
        return text

    @staticmethod
    def _normalize_book_manage_url(raw: str) -> str:
        text = (raw or "").strip()
        if not text:
            return BOOK_MANAGE_DEFAULT

        lower_text = text.lower()
        if "enter_from=menu" in lower_text:
            return BOOK_MANAGE_DEFAULT
        if "/main/writer/book-manage" in lower_text:
            return text
        if "/main/writer" in lower_text and "/publish/" not in lower_text and "/chapter-manage/" not in lower_text:
            return BOOK_MANAGE_DEFAULT
        return text

    def sanitize(self) -> None:
        self.writer_entry_url = self._normalize_writer_entry_url(self.writer_entry_url)
        self.book_manage_url = self._normalize_book_manage_url(self.book_manage_url)

        self.start_chapter_index = max(1, int(self.start_chapter_index))
        self.login_wait_timeout_sec = max(60, int(self.login_wait_timeout_sec))
        self.remaining_daily_chars = max(0, int(self.remaining_daily_chars))
        self.schedule_interval_minutes = max(1, int(self.schedule_interval_minutes))
        self.max_retries = max(0, int(self.max_retries))
        self.min_delay_sec = max(1.0, float(self.min_delay_sec))
        self.max_delay_sec = max(self.min_delay_sec, float(self.max_delay_sec))
        self.action_delay_sec = max(0.1, float(self.action_delay_sec))
        self.success_wait_sec = max(1.0, float(self.success_wait_sec))
        self.post_entry_check_delay_sec = max(0.0, float(self.post_entry_check_delay_sec))

        self.continue_prompt_selectors = merge_selector_chain(
            self.continue_prompt_selectors,
            [
                "button:has-text('提交')",
                "button:has-text('确定提交')",
                "button:has-text('继续发布')",
            ],
        )
        self.ai_no_selectors = merge_selector_chain(
            self.ai_no_selectors,
            ["label:has-text('否')", "[role='radio']:has-text('否')"],
        )

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(slots=True)
class Chapter:
    index: int
    title: str
    content: str
    source_line: int

    @property
    def char_count(self) -> int:
        return len(self.content.replace("\n", ""))
