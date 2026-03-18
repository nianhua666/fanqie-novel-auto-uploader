from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path
from threading import Event

from PySide6.QtCore import QDate, QObject, Qt, QThread, Signal, Slot
from PySide6.QtGui import QColor, QFont, QTextCharFormat
from PySide6.QtWidgets import (
    QApplication,
    QCalendarWidget,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QDoubleSpinBox,
    QSplitter,
    QScrollArea,
    QToolBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..chapter_parser import parse_chapters
from ..browser_session import BrowserSession
from ..config_store import ConfigStore
from ..models import AppConfig, Chapter, CleaningOptions
from ..progress_store import ProgressStore
from ..selector_calibrator import calibrate_selectors
from ..text_cleaner import clean_novel_file
from ..uploader_engine import UploadEngine
from .styles import APP_STYLESHEET


PROJECT_ROOT = Path(__file__).resolve().parents[2]
APP_NAME = "FanqieUploader"
IS_FROZEN = bool(getattr(sys, "frozen", False))
APP_BASE_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else PROJECT_ROOT
LOCAL_APPDATA = Path(os.environ.get("LOCALAPPDATA", "") or (Path.home() / "AppData" / "Local"))
RUNTIME_DIR = (LOCAL_APPDATA / APP_NAME) if IS_FROZEN else (PROJECT_ROOT / ".runtime")
CONFIG_PATH = RUNTIME_DIR / "config.json"
ACCOUNTS_PATH = RUNTIME_DIR / "accounts.json"


class UploadWorker(QObject):
    log = Signal(str)
    progress = Signal(int, int, str)
    chapter_event = Signal(dict)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, config: AppConfig, chapters: list[Chapter]) -> None:
        super().__init__()
        self.config = config
        self.chapters = chapters
        self._stop_event = Event()

    def stop(self) -> None:
        self._stop_event.set()

    @Slot()
    def run(self) -> None:
        progress_store = ProgressStore(Path(self.config.progress_file))

        def log_fn(message: str) -> None:
            self.log.emit(message)

        def progress_fn(done: int, total: int, title: str) -> None:
            self.progress.emit(done, total, title)

        def chapter_event_fn(index: int, status: str, detail: str, progress_value: int) -> None:
            self.chapter_event.emit(
                {
                    "index": index,
                    "status": status,
                    "detail": detail,
                    "progress": progress_value,
                }
            )

        engine = UploadEngine(
            config=self.config,
            chapters=self.chapters,
            progress_store=progress_store,
            log=log_fn,
            on_progress=progress_fn,
            on_chapter_event=chapter_event_fn,
            stop_event=self._stop_event,
        )

        try:
            engine.run()
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()


class CalibrationWorker(QObject):
    log = Signal(str)
    completed = Signal(dict)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.config = config
        self._stop_event = Event()

    def stop(self) -> None:
        self._stop_event.set()

    @Slot()
    def run(self) -> None:
        try:
            result = calibrate_selectors(
                config=self.config,
                log=self.log.emit,
                stop_event=self._stop_event,
            )
            self.completed.emit(result.to_dict())
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()


class LoginWorker(QObject):
    log = Signal(str)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, profile_dir: str, entry_url: str) -> None:
        super().__init__()
        self.profile_dir = profile_dir
        self.entry_url = entry_url
        self._stop_event = Event()

    def stop(self) -> None:
        self._stop_event.set()

    @Slot()
    def run(self) -> None:
        target_url = self.entry_url.strip() or "https://fanqienovel.com/main/writer/"
        try:
            with BrowserSession(Path(self.profile_dir), logger=self.log.emit) as session:
                session.open_page(target_url)
                self.log.emit(
                    "账号登录窗口已打开，请在浏览器中完成登录。"
                    "登录完成后点击“结束登录窗口”。"
                )
                while not self._stop_event.is_set():
                    time.sleep(0.4)
                self.log.emit("已收到结束登录指令，正在关闭登录窗口。")
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()


class LoginStatusWorker(QObject):
    log = Signal(str)
    completed = Signal(dict)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, profile_dir: str, entry_url: str) -> None:
        super().__init__()
        self.profile_dir = profile_dir
        self.entry_url = entry_url

    @Slot()
    def run(self) -> None:
        target_url = self.entry_url.strip() or "https://fanqienovel.com/main/writer/"
        try:
            with BrowserSession(Path(self.profile_dir), logger=self.log.emit) as session:
                page = session.open_page(target_url)
                time.sleep(1.5)
                snapshot = page.evaluate(
                    """
                    () => {
                        const bodyText = (document.body?.innerText || '').replace(/\\s+/g, ' ');
                        const compact = bodyText.slice(0, 3000);
                        return {
                            url: location.href || '',
                            hasWriterSignals:
                                compact.includes('作家专区') ||
                                compact.includes('作品管理') ||
                                compact.includes('章节管理') ||
                                compact.includes('新建章节') ||
                                compact.includes('创建章节'),
                            hasLoginSignals:
                                compact.includes('登录') ||
                                compact.includes('手机号') ||
                                compact.includes('验证码') ||
                                compact.includes('扫码登录'),
                        };
                    }
                    """
                )

            url = str(snapshot.get("url", ""))
            has_writer_signals = bool(snapshot.get("hasWriterSignals", False))
            has_login_signals = bool(snapshot.get("hasLoginSignals", False))

            url_lower = url.lower()
            redirected_login = any(
                token in url_lower
                for token in ["passport", "login", "signin", "auth"]
            )

            logged_in = (not redirected_login) and has_writer_signals and (not has_login_signals)
            if logged_in:
                reason = "已识别作家后台页面特征。"
            elif redirected_login or has_login_signals:
                reason = "检测到登录页特征，当前账号可能未登录。"
            else:
                reason = "未识别到明确登录状态，请手动打开登录窗口确认。"

            self.completed.emit(
                {
                    "logged_in": logged_in,
                    "url": url,
                    "reason": reason,
                }
            )
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("番茄小说章节自动上传器 - 低并发 GUI")
        self.resize(1460, 860)

        self._prepare_runtime_dir()
        self.config_store = ConfigStore(CONFIG_PATH)
        self.chapters: list[Chapter] = []

        self.worker_thread: QThread | None = None
        self.worker: UploadWorker | None = None
        self.calibration_thread: QThread | None = None
        self.calibration_worker: CalibrationWorker | None = None
        self.login_thread: QThread | None = None
        self.login_worker: LoginWorker | None = None
        self.login_check_thread: QThread | None = None
        self.login_check_worker: LoginStatusWorker | None = None

        self.is_uploading = False
        self.is_calibrating = False
        self.is_logging_in = False
        self.is_checking_login = False
        self.accounts: dict[str, str] = {}
        self.chapter_runtime_state: dict[int, dict] = {}
        self.chapter_row_map: dict[int, int] = {}
        self.chapter_by_index: dict[int, Chapter] = {}
        self.daily_uploaded_chars_by_date: dict[str, int] = {}
        self.daily_remaining_chars_by_date: dict[str, int] = {}
        self.daily_scheduled_slots_by_date: dict[str, int] = {}
        self._calendar_marked_dates: set[str] = set()
        self._daily_char_limit = 50000

        self._build_ui()
        self._log(f"运行模式：{'EXE' if IS_FROZEN else '源码'}，数据目录：{RUNTIME_DIR}")
        self._load_config_to_ui(self.config_store.load())
        self._init_account_presets()
        self._refresh_action_state()

    def _prepare_runtime_dir(self) -> None:
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)

        if not IS_FROZEN:
            return

        legacy_runtime = APP_BASE_DIR / ".runtime"
        if not legacy_runtime.exists():
            return

        try:
            if legacy_runtime.resolve() == RUNTIME_DIR.resolve():
                return
        except Exception:
            return

        file_candidates = ["config.json", "accounts.json", "progress.json"]
        for name in file_candidates:
            src = legacy_runtime / name
            dst = RUNTIME_DIR / name
            if src.exists() and (not dst.exists()):
                try:
                    shutil.copy2(src, dst)
                except Exception:
                    continue

        dir_candidates = ["edge-profile", "edge-profiles"]
        for name in dir_candidates:
            src_dir = legacy_runtime / name
            dst_dir = RUNTIME_DIR / name
            if src_dir.exists() and src_dir.is_dir() and (not dst_dir.exists()):
                try:
                    shutil.copytree(src_dir, dst_dir)
                except Exception:
                    continue

    def _build_ui(self) -> None:
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(14, 14, 14, 14)
        root_layout.setSpacing(10)

        title_label = QLabel("番茄作家助手自动上传控制台")
        title_label.setObjectName("TitleLabel")
        hint_label = QLabel(
            "单线程顺序上传，不做高并发；支持清洗、拆章、断点续传和失败重试。"
        )
        hint_label.setObjectName("HintLabel")
        root_layout.addWidget(title_label)
        root_layout.addWidget(hint_label)

        splitter = QSplitter(Qt.Horizontal)

        left_panel = QWidget()
        left_panel.setObjectName("Panel")
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(14, 14, 14, 14)
        left_layout.setSpacing(10)

        self.config_tabs = QTabWidget()

        basic_tab_scroll = QScrollArea()
        basic_tab_scroll.setWidgetResizable(True)
        basic_tab_root = QWidget()
        basic_layout = QVBoxLayout(basic_tab_root)
        basic_layout.setContentsMargins(2, 2, 2, 2)
        basic_layout.setSpacing(10)

        account_group = QGroupBox("账号与登录")
        account_form = QFormLayout(account_group)
        account_form.setSpacing(8)

        self.account_name_input = QLineEdit()
        self.account_name_input.setPlaceholderText("例如：主账号")
        self.account_combo = QComboBox()
        self.login_status_label = QLabel("登录状态：未启动")

        account_name_row = QHBoxLayout()
        account_name_row.addWidget(self.account_name_input)
        self.add_account_btn = QPushButton("添加账号")
        self.add_account_btn.setObjectName("SecondaryButton")
        self.add_account_btn.clicked.connect(self._add_account_preset)
        account_name_row.addWidget(self.add_account_btn)

        account_select_row = QHBoxLayout()
        account_select_row.addWidget(self.account_combo)
        self.apply_account_btn = QPushButton("切换账号")
        self.apply_account_btn.setObjectName("SecondaryButton")
        self.apply_account_btn.clicked.connect(self._apply_selected_account)
        account_select_row.addWidget(self.apply_account_btn)

        login_actions_row = QHBoxLayout()
        self.login_btn = QPushButton("账号登录")
        self.login_btn.setObjectName("SecondaryButton")
        self.login_btn.clicked.connect(self._start_login_session)
        self.stop_login_btn = QPushButton("结束登录窗口")
        self.stop_login_btn.setObjectName("DangerButton")
        self.stop_login_btn.clicked.connect(self._stop_login_session)
        login_actions_row.addWidget(self.login_btn)
        login_actions_row.addWidget(self.stop_login_btn)

        self.check_login_btn = QPushButton("检查登录状态")
        self.check_login_btn.setObjectName("SecondaryButton")
        self.check_login_btn.clicked.connect(self._check_login_status)

        account_form.addRow("账号名称", account_name_row)
        account_form.addRow("已保存账号", account_select_row)
        account_form.addRow("登录控制", login_actions_row)
        account_form.addRow("自动检测", self.check_login_btn)
        account_form.addRow("状态", self.login_status_label)

        io_group = QGroupBox("输入输出")
        io_form = QFormLayout(io_group)
        io_form.setSpacing(8)

        self.novel_path_input = QLineEdit()
        self.cleaned_output_input = QLineEdit()
        self.writer_entry_url_input = QLineEdit()
        self.book_manage_url_input = QLineEdit()
        self.book_name_input = QLineEdit()
        self.publish_url_input = QLineEdit()
        self.edge_profile_input = QLineEdit()
        self.progress_file_input = QLineEdit()

        novel_row = QHBoxLayout()
        novel_row.addWidget(self.novel_path_input)
        btn_novel = QPushButton("选择")
        btn_novel.clicked.connect(self._choose_novel_path)
        btn_novel.setObjectName("SecondaryButton")
        novel_row.addWidget(btn_novel)

        output_row = QHBoxLayout()
        output_row.addWidget(self.cleaned_output_input)
        btn_output = QPushButton("选择")
        btn_output.clicked.connect(self._choose_output_path)
        btn_output.setObjectName("SecondaryButton")
        output_row.addWidget(btn_output)

        profile_row = QHBoxLayout()
        profile_row.addWidget(self.edge_profile_input)
        btn_profile = QPushButton("选择")
        btn_profile.clicked.connect(self._choose_profile_path)
        btn_profile.setObjectName("SecondaryButton")
        profile_row.addWidget(btn_profile)

        progress_row = QHBoxLayout()
        progress_row.addWidget(self.progress_file_input)
        btn_progress = QPushButton("选择")
        btn_progress.clicked.connect(self._choose_progress_path)
        btn_progress.setObjectName("SecondaryButton")
        progress_row.addWidget(btn_progress)

        io_form.addRow("小说文件", novel_row)
        io_form.addRow("清洗输出", output_row)
        io_form.addRow("作者后台入口", self.writer_entry_url_input)
        io_form.addRow("作品管理页面", self.book_manage_url_input)
        io_form.addRow("小说名称(导航模式)", self.book_name_input)
        io_form.addRow("发布页面 URL", self.publish_url_input)
        io_form.addRow("Edge 用户目录", profile_row)
        io_form.addRow("进度文件", progress_row)

        basic_layout.addWidget(account_group)
        basic_layout.addWidget(io_group)
        basic_layout.addStretch(1)
        basic_tab_scroll.setWidget(basic_tab_root)
        self.config_tabs.addTab(basic_tab_scroll, "基础配置")

        upload_tab_scroll = QScrollArea()
        upload_tab_scroll.setWidgetResizable(True)
        upload_tab_root = QWidget()
        upload_layout = QVBoxLayout(upload_tab_root)
        upload_layout.setContentsMargins(2, 2, 2, 2)
        upload_layout.setSpacing(10)

        throttle_group = QGroupBox("上传节奏与重试")
        throttle_form = QFormLayout(throttle_group)
        throttle_form.setSpacing(8)

        self.start_chapter_spin = QSpinBox()
        self.start_chapter_spin.setRange(1, 99999)

        self.retry_spin = QSpinBox()
        self.retry_spin.setRange(0, 10)

        self.min_delay_spin = QDoubleSpinBox()
        self.min_delay_spin.setRange(1.0, 300.0)
        self.min_delay_spin.setDecimals(1)

        self.max_delay_spin = QDoubleSpinBox()
        self.max_delay_spin.setRange(1.0, 600.0)
        self.max_delay_spin.setDecimals(1)

        self.action_delay_spin = QDoubleSpinBox()
        self.action_delay_spin.setRange(0.1, 30.0)
        self.action_delay_spin.setDecimals(1)

        self.success_wait_spin = QDoubleSpinBox()
        self.success_wait_spin.setRange(1.0, 120.0)
        self.success_wait_spin.setDecimals(1)

        self.post_entry_check_delay_spin = QDoubleSpinBox()
        self.post_entry_check_delay_spin.setRange(0.0, 20.0)
        self.post_entry_check_delay_spin.setDecimals(1)

        self.login_wait_timeout_spin = QSpinBox()
        self.login_wait_timeout_spin.setRange(60, 7200)

        self.daily_quota_hint_label = QLabel(
            "日历配额模式：按日期自动维护剩余字数（默认 50000/天），不再手动输入当天剩余字数。"
        )
        self.daily_quota_hint_label.setWordWrap(True)

        self.schedule_interval_spin = QSpinBox()
        self.schedule_interval_spin.setRange(1, 120)

        self.manual_start_override_check = QCheckBox("手动起始章优先（忽略续传进度起点）")
        self.navigation_workflow_check = QCheckBox("启用导航工作流（作品管理 -> 创建章节）")
        self.force_create_entry_check = QCheckBox("强制从“创建章节”进入编辑页（推荐）")
        self.dry_run_check = QCheckBox("dry-run（不点击发布，只填充内容）")

        throttle_form.addRow("开始章节序号", self.start_chapter_spin)
        throttle_form.addRow("失败重试次数", self.retry_spin)
        throttle_form.addRow("章间最小等待(s)", self.min_delay_spin)
        throttle_form.addRow("章间最大等待(s)", self.max_delay_spin)
        throttle_form.addRow("动作间隔(s)", self.action_delay_spin)
        throttle_form.addRow("成功检测等待(s)", self.success_wait_spin)
        throttle_form.addRow("进页后提示检测延时(s)", self.post_entry_check_delay_spin)
        throttle_form.addRow("登录等待超时(s)", self.login_wait_timeout_spin)
        throttle_form.addRow("日历配额策略", self.daily_quota_hint_label)
        throttle_form.addRow("定时间隔(分钟)", self.schedule_interval_spin)
        throttle_form.addRow("起始章策略", self.manual_start_override_check)
        throttle_form.addRow("页面入口策略", self.navigation_workflow_check)
        throttle_form.addRow("进页策略", self.force_create_entry_check)
        throttle_form.addRow("执行模式", self.dry_run_check)

        self.chapter_no_selector_input = QLineEdit()
        self.title_selector_input = QLineEdit()
        self.content_selector_input = QLineEdit()
        self.next_step_selector_input = QLineEdit()
        self.continue_prompt_selector_input = QLineEdit()
        self.risk_confirm_selector_input = QLineEdit()
        self.publish_setting_confirm_selector_input = QLineEdit()
        self.ai_no_selector_input = QLineEdit()
        self.schedule_toggle_selector_input = QLineEdit()
        self.schedule_date_selector_input = QLineEdit()
        self.schedule_time_selector_input = QLineEdit()
        self.create_chapter_selector_input = QLineEdit()
        self.publish_selector_input = QLineEdit()
        self.confirm_selector_input = QLineEdit()
        self.success_text_input = QLineEdit()
        self.error_text_input = QLineEdit()
        self.edited_prompt_keywords_input = QLineEdit()
        self.edited_prompt_cancel_selector_input = QLineEdit()

        self.selector_toolbox = QToolBox()
        self.selector_toolbox.addItem(
            self._build_selector_form_widget(
                [
                    ("章节序号控件", self.chapter_no_selector_input),
                    ("标题控件", self.title_selector_input),
                    ("正文控件", self.content_selector_input),
                ]
            ),
            "编辑控件",
        )
        self.selector_toolbox.addItem(
            self._build_selector_form_widget(
                [
                    ("下一步按钮", self.next_step_selector_input),
                    ("发布提示提交/继续按钮", self.continue_prompt_selector_input),
                    ("风险检测确认按钮", self.risk_confirm_selector_input),
                    ("发布设置确认按钮", self.publish_setting_confirm_selector_input),
                    ("创建章节按钮", self.create_chapter_selector_input),
                    ("发布按钮", self.publish_selector_input),
                    ("确认发布按钮", self.confirm_selector_input),
                ]
            ),
            "发布流程",
        )
        self.selector_toolbox.addItem(
            self._build_selector_form_widget(
                [
                    ("是否使用AI-否", self.ai_no_selector_input),
                    ("定时发布开关", self.schedule_toggle_selector_input),
                    ("定时日期输入", self.schedule_date_selector_input),
                    ("定时时间输入", self.schedule_time_selector_input),
                ]
            ),
            "AI 与定时",
        )
        self.selector_toolbox.addItem(
            self._build_selector_form_widget(
                [
                    ("成功关键词", self.success_text_input),
                    ("失败关键词", self.error_text_input),
                    ("已编辑提示关键词", self.edited_prompt_keywords_input),
                    ("已编辑提示-取消按钮", self.edited_prompt_cancel_selector_input),
                ]
            ),
            "提示词",
        )

        clean_group = QGroupBox("文本清洗规则")
        clean_layout = QVBoxLayout(clean_group)
        self.remove_sandwiched_check = QCheckBox("移除两段文本之间多余空行（适配每两行多一空行）")
        self.collapse_blank_check = QCheckBox("连续空行压缩为 1 行")
        self.strip_trailing_check = QCheckBox("去除行尾空格")
        clean_layout.addWidget(self.remove_sandwiched_check)
        clean_layout.addWidget(self.collapse_blank_check)
        clean_layout.addWidget(self.strip_trailing_check)

        upload_layout.addWidget(throttle_group)
        upload_layout.addWidget(clean_group)
        upload_layout.addStretch(1)
        upload_tab_scroll.setWidget(upload_tab_root)
        self.config_tabs.addTab(upload_tab_scroll, "上传策略")

        selector_tab_scroll = QScrollArea()
        selector_tab_scroll.setWidgetResizable(True)
        selector_tab_root = QWidget()
        selector_layout = QVBoxLayout(selector_tab_root)
        selector_layout.setContentsMargins(2, 2, 2, 2)
        selector_layout.setSpacing(10)

        actions_layout = QHBoxLayout()
        self.clean_parse_btn = QPushButton("清洗并解析")
        self.calibrate_btn = QPushButton("自动校准选择器")
        self.start_btn = QPushButton("开始上传")
        self.stop_btn = QPushButton("停止任务")
        self.stop_btn.setObjectName("DangerButton")
        self.save_btn = QPushButton("保存设置")
        self.save_btn.setObjectName("SecondaryButton")

        self.clean_parse_btn.clicked.connect(self._clean_and_parse)
        self.calibrate_btn.clicked.connect(self._calibrate_selectors)
        self.start_btn.clicked.connect(self._start_upload)
        self.stop_btn.clicked.connect(self._stop_upload)
        self.save_btn.clicked.connect(self._save_config)

        selector_hint = QLabel(
            "选择器较多时请先点“账号登录”完成登录，再执行自动校准；"
            "多数情况下无需手动改这里。"
        )
        selector_hint.setObjectName("HintLabel")
        selector_layout.addWidget(selector_hint)
        selector_layout.addWidget(self.selector_toolbox)
        selector_layout.addStretch(1)
        selector_tab_scroll.setWidget(selector_tab_root)
        self.config_tabs.addTab(selector_tab_scroll, "高级选择器")

        actions_layout.addWidget(self.clean_parse_btn)
        actions_layout.addWidget(self.calibrate_btn)
        actions_layout.addWidget(self.start_btn)
        actions_layout.addWidget(self.stop_btn)
        actions_layout.addWidget(self.save_btn)

        left_layout.addWidget(self.config_tabs, 1)
        left_layout.addLayout(actions_layout)

        right_panel = QWidget()
        right_panel.setObjectName("Panel")
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(14, 14, 14, 14)
        right_layout.setSpacing(10)

        self.progress_label = QLabel("当前状态：未开始")
        self.progress_label.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold))
        right_layout.addWidget(self.progress_label)

        self.total_progress_bar = QProgressBar()
        self.total_progress_bar.setRange(0, 100)
        self.total_progress_bar.setValue(0)
        self.total_progress_bar.setFormat("总进度 %p%")
        right_layout.addWidget(self.total_progress_bar)

        daily_calendar_group = QGroupBox("每日上传字数日历")
        daily_calendar_layout = QVBoxLayout(daily_calendar_group)
        daily_calendar_layout.setSpacing(6)

        self.daily_upload_calendar = QCalendarWidget()
        self.daily_upload_calendar.setGridVisible(True)
        self.daily_upload_calendar.setVerticalHeaderFormat(
            QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader
        )
        self.daily_upload_calendar.selectionChanged.connect(self._on_daily_calendar_selection_changed)

        self.daily_calendar_summary_label = QLabel("请选择日期查看上传字数与剩余配额。")
        self.daily_calendar_summary_label.setWordWrap(True)
        self.daily_calendar_summary_label.setObjectName("HintLabel")

        self.refresh_daily_calendar_btn = QPushButton("刷新日历统计")
        self.refresh_daily_calendar_btn.setObjectName("SecondaryButton")
        self.refresh_daily_calendar_btn.clicked.connect(self._refresh_daily_upload_calendar)

        daily_calendar_layout.addWidget(self.daily_upload_calendar)
        daily_calendar_layout.addWidget(self.daily_calendar_summary_label)
        daily_calendar_layout.addWidget(self.refresh_daily_calendar_btn)
        right_layout.addWidget(daily_calendar_group, 1)

        self.chapter_table = QTableWidget(0, 7)
        self.chapter_table.setHorizontalHeaderLabels([
            "序号",
            "标题",
            "字数",
            "上传进度",
            "状态",
            "结果详情",
            "更新时间",
        ])
        self.chapter_table.setAlternatingRowColors(True)
        self.chapter_table.horizontalHeader().setStretchLastSection(False)
        self.chapter_table.setColumnWidth(0, 72)
        self.chapter_table.setColumnWidth(2, 76)
        self.chapter_table.setColumnWidth(3, 90)
        self.chapter_table.setColumnWidth(4, 90)
        self.chapter_table.setColumnWidth(6, 152)
        self.chapter_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.chapter_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.chapter_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.chapter_table.itemDoubleClicked.connect(self._on_chapter_table_double_clicked)
        right_layout.addWidget(self.chapter_table, 2)

        self.log_output = QPlainTextEdit()
        self.log_output.setReadOnly(True)
        right_layout.addWidget(self.log_output, 1)

        splitter.addWidget(left_panel)
        splitter.addWidget(right_panel)
        splitter.setSizes([700, 800])

        root_layout.addWidget(splitter)
        self.setCentralWidget(root)
        self.setStyleSheet(APP_STYLESHEET)

    def _build_selector_form_widget(self, rows: list[tuple[str, QWidget]]) -> QWidget:
        container = QWidget()
        form = QFormLayout(container)
        form.setSpacing(8)
        form.setContentsMargins(10, 10, 10, 10)
        for label, widget in rows:
            form.addRow(label, widget)
        return container

    def _init_account_presets(self) -> None:
        self.accounts = self._load_account_presets()

        current_profile = self.edge_profile_input.text().strip()
        if current_profile:
            try:
                current_resolved = Path(current_profile).expanduser().resolve()
            except Exception:
                current_resolved = None

            already_exists = False
            if current_resolved is not None:
                for value in self.accounts.values():
                    try:
                        candidate = Path(value).expanduser().resolve()
                    except Exception:
                        continue
                    if candidate == current_resolved:
                        already_exists = True
                        break

            if not already_exists:
                if current_resolved is not None:
                    self.accounts["当前配置"] = str(current_resolved)

        if not self.accounts:
            default_profile = str((RUNTIME_DIR / "edge-profile").resolve())
            self.accounts["默认账号"] = default_profile

        self._save_account_presets()
        self._refresh_account_combo()

    def _load_account_presets(self) -> dict[str, str]:
        if not ACCOUNTS_PATH.exists():
            return {}

        try:
            data = json.loads(ACCOUNTS_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}

        if not isinstance(data, dict):
            return {}

        output: dict[str, str] = {}
        for key, value in data.items():
            name = str(key).strip()
            profile = str(value).strip()
            if not name or not profile:
                continue
            output[name] = profile
        return output

    def _save_account_presets(self) -> None:
        ACCOUNTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        ACCOUNTS_PATH.write_text(
            json.dumps(self.accounts, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _refresh_account_combo(self, select_name: str = "") -> None:
        self.account_combo.clear()
        for name in sorted(self.accounts.keys()):
            self.account_combo.addItem(name)

        if not self.accounts:
            return

        if select_name and select_name in self.accounts:
            self.account_combo.setCurrentText(select_name)
            return

        current_profile = self.edge_profile_input.text().strip()
        if current_profile:
            try:
                current_resolved = Path(current_profile).expanduser().resolve()
            except Exception:
                current_resolved = None

            if current_resolved is not None:
                for name, profile in self.accounts.items():
                    try:
                        candidate = Path(profile).expanduser().resolve()
                    except Exception:
                        continue
                    if candidate == current_resolved:
                        self.account_combo.setCurrentText(name)
                        return

        self.account_combo.setCurrentIndex(0)

    def _normalize_account_name(self, raw: str) -> str:
        text = raw.strip()
        if not text:
            return ""
        normalized = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "_", text)
        normalized = normalized.strip("_")
        return normalized or "账号"

    def _suggest_account_profile_path(self, account_name: str) -> str:
        safe_name = self._normalize_account_name(account_name)
        return str((RUNTIME_DIR / "edge-profiles" / safe_name).resolve())

    def _add_account_preset(self) -> None:
        name = self.account_name_input.text().strip()
        if not name:
            QMessageBox.warning(self, "账号名称为空", "请先输入账号名称，再点击添加账号。")
            return

        profile = self.edge_profile_input.text().strip() or self._suggest_account_profile_path(name)
        try:
            profile = str(self._to_abs_path(profile))
        except Exception as exc:
            QMessageBox.warning(self, "账号路径错误", str(exc))
            return

        self.accounts[name] = profile
        self._save_account_presets()
        self._refresh_account_combo(select_name=name)
        self.edge_profile_input.setText(profile)
        self._log(f"账号已保存：{name} -> {profile}")

    def _apply_selected_account(self) -> None:
        name = self.account_combo.currentText().strip()
        if not name or name not in self.accounts:
            QMessageBox.information(self, "无可用账号", "请先添加账号。")
            return

        profile = self.accounts[name]
        self.account_name_input.setText(name)
        self.edge_profile_input.setText(profile)
        self._log(f"已切换账号：{name}，Edge 用户目录={profile}")

    def _load_config_to_ui(self, config: AppConfig) -> None:
        self.novel_path_input.setText(config.novel_path)
        self.cleaned_output_input.setText(config.cleaned_output_path)
        self.writer_entry_url_input.setText(config.writer_entry_url)
        self.book_manage_url_input.setText(config.book_manage_url)
        self.book_name_input.setText(config.book_name)
        self.publish_url_input.setText(config.publish_url)
        self.edge_profile_input.setText(config.edge_profile_dir)
        self.progress_file_input.setText(config.progress_file)

        self.start_chapter_spin.setValue(config.start_chapter_index)
        self.retry_spin.setValue(config.max_retries)
        self.min_delay_spin.setValue(config.min_delay_sec)
        self.max_delay_spin.setValue(config.max_delay_sec)
        self.action_delay_spin.setValue(config.action_delay_sec)
        self.success_wait_spin.setValue(config.success_wait_sec)
        self.post_entry_check_delay_spin.setValue(config.post_entry_check_delay_sec)
        self.login_wait_timeout_spin.setValue(config.login_wait_timeout_sec)
        self.schedule_interval_spin.setValue(config.schedule_interval_minutes)
        self.manual_start_override_check.setChecked(config.manual_start_overrides_progress)
        self.navigation_workflow_check.setChecked(config.use_navigation_workflow)
        self.force_create_entry_check.setChecked(config.force_create_chapter_entry)
        self.dry_run_check.setChecked(config.dry_run)

        self.chapter_no_selector_input.setText(config.chapter_no_selectors)
        self.title_selector_input.setText(config.title_selectors)
        self.content_selector_input.setText(config.content_selectors)
        self.next_step_selector_input.setText(config.next_step_button_selectors)
        self.continue_prompt_selector_input.setText(config.continue_prompt_selectors)
        self.risk_confirm_selector_input.setText(config.risk_confirm_selectors)
        self.publish_setting_confirm_selector_input.setText(config.publish_setting_confirm_selectors)
        self.ai_no_selector_input.setText(config.ai_no_selectors)
        self.schedule_toggle_selector_input.setText(config.schedule_toggle_selectors)
        self.schedule_date_selector_input.setText(config.schedule_date_selectors)
        self.schedule_time_selector_input.setText(config.schedule_time_selectors)
        self.create_chapter_selector_input.setText(config.create_chapter_selectors)
        self.publish_selector_input.setText(config.publish_button_selectors)
        self.confirm_selector_input.setText(config.confirm_button_selectors)
        self.success_text_input.setText(config.success_text_keywords)
        self.error_text_input.setText(config.error_text_keywords)
        self.edited_prompt_keywords_input.setText(config.edited_prompt_keywords)
        self.edited_prompt_cancel_selector_input.setText(config.edited_prompt_cancel_selectors)

        self.remove_sandwiched_check.setChecked(
            config.clean_options.remove_sandwiched_blank_lines
        )
        self.collapse_blank_check.setChecked(config.clean_options.collapse_multi_blank_lines)
        self.strip_trailing_check.setChecked(config.clean_options.strip_trailing_spaces)

        self._daily_char_limit = 50000
        self._refresh_daily_upload_calendar(config)

    def _collect_config_from_ui(self) -> AppConfig:
        config = AppConfig(
            novel_path=self.novel_path_input.text().strip(),
            cleaned_output_path=self.cleaned_output_input.text().strip(),
            writer_entry_url=self.writer_entry_url_input.text().strip(),
            book_manage_url=self.book_manage_url_input.text().strip(),
            book_name=self.book_name_input.text().strip(),
            publish_url=self.publish_url_input.text().strip(),
            use_navigation_workflow=self.navigation_workflow_check.isChecked(),
            force_create_chapter_entry=self.force_create_entry_check.isChecked(),
            edge_profile_dir=self.edge_profile_input.text().strip(),
            progress_file=self.progress_file_input.text().strip(),
            start_chapter_index=self.start_chapter_spin.value(),
            manual_start_overrides_progress=self.manual_start_override_check.isChecked(),
            login_wait_timeout_sec=self.login_wait_timeout_spin.value(),
            remaining_daily_chars=50000,
            schedule_interval_minutes=self.schedule_interval_spin.value(),
            max_retries=self.retry_spin.value(),
            min_delay_sec=self.min_delay_spin.value(),
            max_delay_sec=self.max_delay_spin.value(),
            action_delay_sec=self.action_delay_spin.value(),
            success_wait_sec=self.success_wait_spin.value(),
            post_entry_check_delay_sec=self.post_entry_check_delay_spin.value(),
            chapter_no_selectors=self.chapter_no_selector_input.text().strip(),
            title_selectors=self.title_selector_input.text().strip(),
            content_selectors=self.content_selector_input.text().strip(),
            next_step_button_selectors=self.next_step_selector_input.text().strip(),
            continue_prompt_selectors=self.continue_prompt_selector_input.text().strip(),
            risk_confirm_selectors=self.risk_confirm_selector_input.text().strip(),
            publish_setting_confirm_selectors=self.publish_setting_confirm_selector_input.text().strip(),
            ai_no_selectors=self.ai_no_selector_input.text().strip(),
            schedule_toggle_selectors=self.schedule_toggle_selector_input.text().strip(),
            schedule_date_selectors=self.schedule_date_selector_input.text().strip(),
            schedule_time_selectors=self.schedule_time_selector_input.text().strip(),
            create_chapter_selectors=self.create_chapter_selector_input.text().strip(),
            publish_button_selectors=self.publish_selector_input.text().strip(),
            confirm_button_selectors=self.confirm_selector_input.text().strip(),
            success_text_keywords=self.success_text_input.text().strip(),
            error_text_keywords=self.error_text_input.text().strip(),
            edited_prompt_keywords=self.edited_prompt_keywords_input.text().strip(),
            edited_prompt_cancel_selectors=self.edited_prompt_cancel_selector_input.text().strip(),
            dry_run=self.dry_run_check.isChecked(),
            clean_options=CleaningOptions(
                remove_sandwiched_blank_lines=self.remove_sandwiched_check.isChecked(),
                collapse_multi_blank_lines=self.collapse_blank_check.isChecked(),
                strip_trailing_spaces=self.strip_trailing_check.isChecked(),
            ),
        )

        if not config.edge_profile_dir:
            config.edge_profile_dir = str((RUNTIME_DIR / "edge-profile").resolve())
        if not config.progress_file:
            config.progress_file = str((RUNTIME_DIR / "progress.json").resolve())

        config.edge_profile_dir = self._normalize_runtime_hint(
            config.edge_profile_dir,
            RUNTIME_DIR / "edge-profile",
        )
        config.progress_file = self._normalize_runtime_hint(
            config.progress_file,
            RUNTIME_DIR / "progress.json",
        )

        config.edge_profile_dir = str(self._to_abs_path(config.edge_profile_dir))
        config.progress_file = str(self._to_abs_path(config.progress_file))

        if not config.cleaned_output_path and config.novel_path:
            novel_path = Path(config.novel_path)
            config.cleaned_output_path = str(
                novel_path.with_name(f"{novel_path.stem}_cleaned{novel_path.suffix}")
            )
            self.cleaned_output_input.setText(config.cleaned_output_path)

        if config.cleaned_output_path:
            config.cleaned_output_path = str(Path(config.cleaned_output_path).expanduser().resolve())

        if config.novel_path:
            config.novel_path = str(Path(config.novel_path).expanduser())

        config.sanitize()
        return config

    def _to_abs_path(self, raw: str) -> Path:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = (RUNTIME_DIR if IS_FROZEN else APP_BASE_DIR) / path
        return path.resolve()

    def _normalize_runtime_hint(self, raw: str, fallback: Path) -> str:
        text = raw.strip()
        if not text:
            return str(fallback.resolve())

        normalized = text.replace("\\", "/")
        if normalized.startswith(".runtime/"):
            suffix = normalized[len(".runtime/") :]
            return str((RUNTIME_DIR / suffix).resolve())

        return text

    def _save_config(self) -> None:
        try:
            config = self._collect_config_from_ui()
            self.config_store.save(config)
            self._log("配置已保存。")
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", str(exc))

    def _clean_and_parse(self) -> None:
        try:
            config = self._collect_config_from_ui()
            self.config_store.save(config)

            novel_path = Path(config.novel_path)
            output_path = Path(config.cleaned_output_path)
            if not novel_path.exists():
                raise FileNotFoundError(f"小说文件不存在：{novel_path}")

            stats = clean_novel_file(
                input_path=novel_path,
                output_path=output_path,
                options=config.clean_options,
            )
            cleaned_text = output_path.read_text(encoding="utf-8")
            self.chapters = parse_chapters(cleaned_text)
            self._refresh_chapter_table(config)
            self._refresh_daily_upload_calendar(config)
            self.total_progress_bar.setValue(0)

            self.progress_label.setText(
                f"当前状态：已解析 {len(self.chapters)} 章，可从第 {config.start_chapter_index} 章上传"
            )
            self._log(
                "清洗完成："
                f"原始行数={stats.original_lines}，"
                f"清洗后行数={stats.cleaned_lines}，"
                f"移除空行={stats.removed_blank_lines}。"
            )
            self._log(f"章节解析完成：共 {len(self.chapters)} 章。")
        except Exception as exc:
            QMessageBox.critical(self, "清洗/解析失败", str(exc))

    def _refresh_chapter_table(self, config: AppConfig) -> None:
        progress = ProgressStore(Path(config.progress_file)).load()
        status_map = progress.get("chapters", {})

        self.chapter_by_index = {chapter.index: chapter for chapter in self.chapters}
        self.chapter_row_map = {}
        self.chapter_runtime_state = {}

        self.chapter_table.setRowCount(len(self.chapters))
        for row, chapter in enumerate(self.chapters):
            status_info = status_map.get(str(chapter.index), {})
            status = str(status_info.get("status", "pending") or "pending")
            detail = str(status_info.get("message", "") or "")
            updated_at = str(status_info.get("updated_at", "") or "")

            progress_value = 100 if status == "success" else 0
            if status != "pending" or detail or updated_at:
                self.chapter_runtime_state[chapter.index] = {
                    "status": status,
                    "progress": progress_value,
                    "detail": detail,
                    "updated_at": updated_at,
                }

            self.chapter_row_map[chapter.index] = row
            self._update_chapter_row(chapter.index)

    def _start_upload(self) -> None:
        if self.worker_thread is not None:
            QMessageBox.information(self, "任务运行中", "上传任务已在运行。")
            return

        if self.calibration_thread is not None:
            QMessageBox.information(self, "任务运行中", "选择器校准正在运行，请等待结束。")
            return

        if self.login_thread is not None:
            QMessageBox.information(self, "任务运行中", "账号登录窗口正在运行，请先结束登录窗口。")
            return

        if self.login_check_thread is not None:
            QMessageBox.information(self, "任务运行中", "登录状态检测中，请稍后再校准。")
            return

        if self.login_check_thread is not None:
            QMessageBox.information(self, "任务运行中", "登录状态检测中，请稍后再启动上传。")
            return

        if not self.chapters:
            QMessageBox.warning(self, "未解析章节", "请先点击“清洗并解析”。")
            return

        config = self._collect_config_from_ui()
        self.config_store.save(config)

        self.worker = UploadWorker(config, self.chapters)
        self.worker_thread = QThread(self)
        self.worker.moveToThread(self.worker_thread)

        self.worker_thread.started.connect(self.worker.run)
        self.worker.log.connect(self._log)
        self.worker.progress.connect(self._on_worker_progress)
        self.worker.chapter_event.connect(self._on_chapter_event)
        self.worker.failed.connect(self._on_worker_failed)
        self.worker.finished.connect(self._on_worker_finished)

        self.worker_thread.start()
        self.is_uploading = True
        self.total_progress_bar.setValue(0)
        self.progress_label.setText("当前状态：上传进行中...")
        self._refresh_action_state()
        self._log("上传线程已启动。")

    def _calibrate_selectors(self) -> None:
        if self.worker_thread is not None:
            QMessageBox.information(self, "任务运行中", "上传任务运行中，无法同时校准。")
            return

        if self.login_thread is not None:
            QMessageBox.information(self, "任务运行中", "账号登录窗口正在运行，请先结束登录窗口。")
            return

        if self.calibration_thread is not None:
            QMessageBox.information(self, "任务运行中", "选择器校准任务已在运行。")
            return

        try:
            config = self._collect_config_from_ui()
            self.config_store.save(config)
        except Exception as exc:
            QMessageBox.critical(self, "配置错误", str(exc))
            return

        self.calibration_worker = CalibrationWorker(config)
        self.calibration_thread = QThread(self)
        self.calibration_worker.moveToThread(self.calibration_thread)

        self.calibration_thread.started.connect(self.calibration_worker.run)
        self.calibration_worker.log.connect(self._log)
        self.calibration_worker.completed.connect(self._on_calibration_completed)
        self.calibration_worker.failed.connect(self._on_calibration_failed)
        self.calibration_worker.finished.connect(self._on_calibration_finished)

        self.calibration_thread.start()
        self.is_calibrating = True
        self.progress_label.setText("当前状态：选择器校准中...")
        self._refresh_action_state()
        self._log("选择器自动校准已启动。")

    def _start_login_session(self) -> None:
        if self.worker_thread is not None:
            QMessageBox.information(self, "任务运行中", "上传任务运行中，请先停止上传。")
            return

        if self.calibration_thread is not None:
            QMessageBox.information(self, "任务运行中", "选择器校准运行中，请先等待结束。")
            return

        if self.login_thread is not None:
            QMessageBox.information(self, "任务运行中", "账号登录窗口已在运行。")
            return

        if self.login_check_thread is not None:
            QMessageBox.information(self, "任务运行中", "登录状态检测中，请稍后再打开登录窗口。")
            return

        try:
            config = self._collect_config_from_ui()
            self.config_store.save(config)
        except Exception as exc:
            QMessageBox.critical(self, "配置错误", str(exc))
            return

        entry_url = config.workflow_entry_url()
        self.login_worker = LoginWorker(
            profile_dir=config.edge_profile_dir,
            entry_url=entry_url,
        )
        self.login_thread = QThread(self)
        self.login_worker.moveToThread(self.login_thread)

        self.login_thread.started.connect(self.login_worker.run)
        self.login_worker.log.connect(self._log)
        self.login_worker.failed.connect(self._on_login_failed)
        self.login_worker.finished.connect(self._on_login_finished)

        self.login_thread.start()
        self.is_logging_in = True
        self.login_status_label.setText("登录状态：登录窗口运行中")
        self.progress_label.setText("当前状态：账号登录中...")
        self._refresh_action_state()
        self._log("账号登录窗口已启动。")

    def _stop_login_session(self) -> None:
        if self.login_worker is None:
            return
        self.login_worker.stop()
        self._log("已发送结束登录窗口请求。")

    def _check_login_status(self) -> None:
        if self.worker_thread is not None:
            QMessageBox.information(self, "任务运行中", "上传进行中，请稍后再检查登录状态。")
            return

        if self.calibration_thread is not None:
            QMessageBox.information(self, "任务运行中", "校准进行中，请稍后再检查登录状态。")
            return

        if self.login_thread is not None:
            QMessageBox.information(self, "任务运行中", "账号登录窗口运行中，请先结束登录窗口。")
            return

        if self.login_check_thread is not None:
            QMessageBox.information(self, "任务运行中", "登录状态检测已在运行。")
            return

        try:
            config = self._collect_config_from_ui()
            self.config_store.save(config)
        except Exception as exc:
            QMessageBox.critical(self, "配置错误", str(exc))
            return

        entry_url = config.workflow_entry_url()
        self.login_check_worker = LoginStatusWorker(
            profile_dir=config.edge_profile_dir,
            entry_url=entry_url,
        )
        self.login_check_thread = QThread(self)
        self.login_check_worker.moveToThread(self.login_check_thread)

        self.login_check_thread.started.connect(self.login_check_worker.run)
        self.login_check_worker.log.connect(self._log)
        self.login_check_worker.completed.connect(self._on_login_status_completed)
        self.login_check_worker.failed.connect(self._on_login_status_failed)
        self.login_check_worker.finished.connect(self._on_login_status_finished)

        self.login_check_thread.start()
        self.is_checking_login = True
        self.login_status_label.setText("登录状态：正在检测...")
        self.progress_label.setText("当前状态：检测账号登录状态...")
        self._refresh_action_state()
        self._log("已启动登录状态自动检测。")

    def _stop_upload(self) -> None:
        if self.worker is not None:
            self.worker.stop()
            self._log("已发送上传停止请求，将在当前步骤结束后中止。")
            return

        if self.calibration_worker is not None:
            self.calibration_worker.stop()
            self._log("已发送校准停止请求，将在当前步骤结束后中止。")
            return

        if self.login_worker is not None:
            self.login_worker.stop()
            self._log("已发送结束登录窗口请求。")
            return

        if self.login_check_thread is not None:
            self._log("登录状态检测正在执行，通常几秒内完成，请稍候。")

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if self.worker is not None:
            self.worker.stop()
        if self.calibration_worker is not None:
            self.calibration_worker.stop()
        if self.login_worker is not None:
            self.login_worker.stop()
        if self.login_check_thread is not None:
            self.login_check_thread.quit()
            self.login_check_thread.wait(1200)
        super().closeEvent(event)

    @Slot(int, int, str)
    def _on_worker_progress(self, done: int, total: int, title: str) -> None:
        self.progress_label.setText(f"当前状态：已完成 {done}/{total} - {title}")
        if total > 0:
            self.total_progress_bar.setValue(int(done * 100 / total))

    @Slot(str)
    def _on_worker_failed(self, message: str) -> None:
        matched = re.search(r"章节\s*(\d+)\s*上传失败[:：]\s*(.+)", message)
        if matched:
            chapter_index = int(matched.group(1))
            detail = matched.group(2).strip()
            self.chapter_runtime_state[chapter_index] = {
                "status": "failed",
                "progress": 100,
                "detail": detail,
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            self._update_chapter_row(chapter_index)

        self._log(f"上传失败：{message}")
        QMessageBox.warning(self, "上传失败", message)

    @Slot()
    def _on_worker_finished(self) -> None:
        self._log("上传线程已结束。")
        self.progress_label.setText("当前状态：任务结束")
        self.is_uploading = False
        self._refresh_action_state()

        try:
            config = self._collect_config_from_ui()
            self._sync_chapter_state_from_progress(config)
            for chapter in self.chapters:
                self._update_chapter_row(chapter.index)
            self._refresh_daily_upload_calendar(config)
        except Exception:
            pass

        if self.worker_thread:
            self.worker_thread.quit()
            self.worker_thread.wait(2000)
            self.worker_thread.deleteLater()
            self.worker_thread = None

        if self.worker:
            self.worker.deleteLater()
            self.worker = None

    @Slot(dict)
    def _on_calibration_completed(self, payload: dict) -> None:
        self.chapter_no_selector_input.setText(str(payload.get("chapter_no_selectors", "")))
        self.title_selector_input.setText(str(payload.get("title_selectors", "")))
        self.content_selector_input.setText(str(payload.get("content_selectors", "")))
        self.next_step_selector_input.setText(str(payload.get("next_step_button_selectors", "")))
        self.continue_prompt_selector_input.setText(str(payload.get("continue_prompt_selectors", "")))
        self.risk_confirm_selector_input.setText(str(payload.get("risk_confirm_selectors", "")))
        self.publish_setting_confirm_selector_input.setText(
            str(payload.get("publish_setting_confirm_selectors", ""))
        )
        self.ai_no_selector_input.setText(str(payload.get("ai_no_selectors", "")))
        self.schedule_toggle_selector_input.setText(str(payload.get("schedule_toggle_selectors", "")))
        self.schedule_date_selector_input.setText(str(payload.get("schedule_date_selectors", "")))
        self.schedule_time_selector_input.setText(str(payload.get("schedule_time_selectors", "")))
        self.create_chapter_selector_input.setText(str(payload.get("create_chapter_selectors", "")))
        self.publish_selector_input.setText(str(payload.get("publish_button_selectors", "")))
        self.confirm_selector_input.setText(str(payload.get("confirm_button_selectors", "")))
        self.success_text_input.setText(str(payload.get("success_text_keywords", "")))
        self.error_text_input.setText(str(payload.get("error_text_keywords", "")))

        try:
            self.config_store.save(self._collect_config_from_ui())
        except Exception as exc:
            self._log(f"自动保存校准结果失败：{exc}")

        template_path = str(payload.get("template_path", ""))
        self._log(
            "选择器校准完成："
            f"editable={payload.get('editable_count', 0)}，"
            f"buttons={payload.get('button_count', 0)}。"
        )
        if template_path:
            self._log(f"模板文件已生成：{template_path}")

    @Slot(str)
    def _on_calibration_failed(self, message: str) -> None:
        self._log(f"选择器校准失败：{message}")
        QMessageBox.warning(self, "选择器校准失败", message)

    @Slot()
    def _on_calibration_finished(self) -> None:
        self.is_calibrating = False
        self._refresh_action_state()

        if self.calibration_thread:
            self.calibration_thread.quit()
            self.calibration_thread.wait(2000)
            self.calibration_thread.deleteLater()
            self.calibration_thread = None

        if self.calibration_worker:
            self.calibration_worker.deleteLater()
            self.calibration_worker = None

        if not self.is_uploading and not self.is_logging_in and not self.is_checking_login:
            self.progress_label.setText("当前状态：任务结束")

    @Slot(str)
    def _on_login_failed(self, message: str) -> None:
        self._log(f"账号登录窗口异常：{message}")
        QMessageBox.warning(self, "账号登录失败", message)

    @Slot()
    def _on_login_finished(self) -> None:
        self.is_logging_in = False
        self.login_status_label.setText("登录状态：未运行")
        self._refresh_action_state()

        if self.login_thread:
            self.login_thread.quit()
            self.login_thread.wait(2000)
            self.login_thread.deleteLater()
            self.login_thread = None

        if self.login_worker:
            self.login_worker.deleteLater()
            self.login_worker = None

        if not self.is_uploading and not self.is_calibrating and not self.is_checking_login:
            self.progress_label.setText("当前状态：任务结束")
            self._log("账号登录窗口已关闭。")

    @Slot(dict)
    def _on_login_status_completed(self, payload: dict) -> None:
        logged_in = bool(payload.get("logged_in", False))
        url = str(payload.get("url", ""))
        reason = str(payload.get("reason", ""))

        state_text = "已登录" if logged_in else "未登录"
        self.login_status_label.setText(f"登录状态：{state_text}")
        self.progress_label.setText(f"当前状态：登录状态检测完成（{state_text}）")

        if url:
            self._log(f"登录检测 URL：{url}")
        if reason:
            self._log(f"登录检测结果：{reason}")

    @Slot(str)
    def _on_login_status_failed(self, message: str) -> None:
        self.login_status_label.setText("登录状态：检测失败")
        self._log(f"登录状态检测失败：{message}")
        QMessageBox.warning(self, "登录状态检测失败", message)

    @Slot()
    def _on_login_status_finished(self) -> None:
        self.is_checking_login = False
        self._refresh_action_state()

        if self.login_check_thread:
            self.login_check_thread.quit()
            self.login_check_thread.wait(2000)
            self.login_check_thread.deleteLater()
            self.login_check_thread = None

        if self.login_check_worker:
            self.login_check_worker.deleteLater()
            self.login_check_worker = None

        if not self.is_uploading and not self.is_calibrating and not self.is_logging_in:
            if self.progress_label.text().startswith("当前状态：检测账号登录状态"):
                self.progress_label.setText("当前状态：任务结束")

    @Slot(dict)
    def _on_chapter_event(self, payload: dict) -> None:
        try:
            index = int(payload.get("index", 0))
        except Exception:
            return

        if index <= 0:
            return

        status = str(payload.get("status", "uploading")).strip() or "uploading"
        detail = str(payload.get("detail", "")).strip()
        try:
            progress_value = int(payload.get("progress", 0))
        except Exception:
            progress_value = 0

        self.chapter_runtime_state[index] = {
            "status": status,
            "progress": max(0, min(100, progress_value)),
            "detail": detail,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._update_chapter_row(index)

        readable = self._map_status_text(status)
        if detail:
            self.progress_label.setText(
                f"当前状态：第 {index} 章 {readable}（{progress_value}%）- {detail}"
            )
        else:
            self.progress_label.setText(
                f"当前状态：第 {index} 章 {readable}（{progress_value}%）"
            )

        if status in {"success", "scheduled"}:
            self._refresh_daily_upload_calendar()

    def _map_status_text(self, status: str) -> str:
        mapping = {
            "pending": "待处理",
            "uploading": "上传中",
            "retrying": "重试中",
            "scheduled": "定时中",
            "success": "成功",
            "failed": "失败",
        }
        return mapping.get(status, status)

    def _resolve_row_state(self, chapter_index: int) -> tuple[str, int, str, str]:
        runtime = self.chapter_runtime_state.get(chapter_index, {})
        status = str(runtime.get("status", "pending") or "pending")

        progress_raw = runtime.get("progress", None)
        if progress_raw is None:
            progress_value = 100 if status in {"success", "failed"} else 0
        else:
            try:
                progress_value = int(progress_raw)
            except Exception:
                progress_value = 0

        detail = str(runtime.get("detail", "") or "")
        updated_at = str(runtime.get("updated_at", "") or "")

        return status, max(0, min(100, progress_value)), detail, updated_at

    def _update_chapter_row(self, chapter_index: int) -> None:
        row = self.chapter_row_map.get(chapter_index)
        chapter = self.chapter_by_index.get(chapter_index)
        if row is None or chapter is None:
            return

        status, progress_value, detail, updated_at = self._resolve_row_state(chapter_index)

        self.chapter_table.setItem(row, 0, QTableWidgetItem(str(chapter.index)))
        self.chapter_table.setItem(row, 1, QTableWidgetItem(chapter.title))
        self.chapter_table.setItem(row, 2, QTableWidgetItem(str(chapter.char_count)))
        self.chapter_table.setItem(row, 3, QTableWidgetItem(f"{progress_value}%"))
        self.chapter_table.setItem(row, 4, QTableWidgetItem(self._map_status_text(status)))
        self.chapter_table.setItem(row, 5, QTableWidgetItem(detail))
        self.chapter_table.setItem(row, 6, QTableWidgetItem(updated_at))

    @Slot(QTableWidgetItem)
    def _on_chapter_table_double_clicked(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return

        try:
            chapter_index = int(item.text().strip())
        except Exception:
            return

        chapter = self.chapter_by_index.get(chapter_index)
        if chapter is None:
            return

        status, progress_value, detail, updated_at = self._resolve_row_state(chapter_index)

        dialog = QDialog(self)
        dialog.setWindowTitle(f"第{chapter.index}章 - 内容预览")
        dialog.resize(980, 720)

        layout = QVBoxLayout(dialog)
        summary = QLabel(
            f"标题：{chapter.title}\n"
            f"字数：{chapter.char_count}    进度：{progress_value}%    "
            f"状态：{self._map_status_text(status)}\n"
            f"结果：{detail or '无'}    更新时间：{updated_at or '无'}"
        )
        summary.setWordWrap(True)

        content_view = QPlainTextEdit()
        content_view.setReadOnly(True)
        content_view.setPlainText(chapter.content)

        close_btn = QPushButton("关闭")
        close_btn.setObjectName("SecondaryButton")
        close_btn.clicked.connect(dialog.accept)

        action_row = QHBoxLayout()
        action_row.addStretch(1)
        action_row.addWidget(close_btn)

        layout.addWidget(summary)
        layout.addWidget(content_view, 1)
        layout.addLayout(action_row)

        dialog.exec()

    def _sync_chapter_state_from_progress(self, config: AppConfig) -> None:
        progress = ProgressStore(Path(config.progress_file)).load()
        status_map = progress.get("chapters", {})
        for chapter in self.chapters:
            info = status_map.get(str(chapter.index), {})
            status = str(info.get("status", "pending") or "pending")
            if status == "pending" and chapter.index not in self.chapter_runtime_state:
                continue

            self.chapter_runtime_state[chapter.index] = {
                "status": status,
                "progress": 100
                if status in {"success", "failed"}
                else self.chapter_runtime_state.get(chapter.index, {}).get("progress", 0),
                "detail": str(info.get("message", self.chapter_runtime_state.get(chapter.index, {}).get("detail", "")) or ""),
                "updated_at": str(info.get("updated_at", self.chapter_runtime_state.get(chapter.index, {}).get("updated_at", "")) or ""),
            }

    @Slot()
    def _refresh_daily_upload_calendar(self, *_args) -> None:
        try:
            config = self._collect_config_from_ui()
        except Exception:
            config = self.config_store.load()

        self._daily_char_limit = 50000
        progress = ProgressStore(Path(config.progress_file)).load()

        chapters_state = progress.get("chapters", {})
        uploaded_chars: dict[str, int] = {}
        if isinstance(chapters_state, dict):
            for raw_index, info in chapters_state.items():
                if not isinstance(info, dict):
                    continue
                status = str(info.get("status", "") or "")
                if status != "success":
                    continue

                updated_at = str(info.get("updated_at", "") or "")
                date_key = self._date_key_from_timestamp(updated_at)
                if not date_key:
                    continue

                char_count = 0
                try:
                    char_count = int(info.get("char_count", 0) or 0)
                except Exception:
                    char_count = 0

                if char_count <= 0:
                    try:
                        chapter_index = int(raw_index)
                        chapter = self.chapter_by_index.get(chapter_index)
                        if chapter:
                            char_count = chapter.char_count
                    except Exception:
                        char_count = 0

                if char_count <= 0:
                    continue

                uploaded_chars[date_key] = uploaded_chars.get(date_key, 0) + char_count

        daily_remaining_raw = progress.get("daily_remaining_chars", {})
        daily_remaining: dict[str, int] = {}
        if isinstance(daily_remaining_raw, dict):
            for date_key, value in daily_remaining_raw.items():
                if not isinstance(date_key, str):
                    continue
                try:
                    daily_remaining[date_key] = max(0, int(value))
                except Exception:
                    continue

        daily_slots_raw = progress.get("daily_schedule_slots", {})
        daily_slots: dict[str, int] = {}
        if isinstance(daily_slots_raw, dict):
            for date_key, value in daily_slots_raw.items():
                if not isinstance(date_key, str):
                    continue
                try:
                    daily_slots[date_key] = max(0, int(value))
                except Exception:
                    continue

        self.daily_uploaded_chars_by_date = uploaded_chars
        self.daily_remaining_chars_by_date = daily_remaining
        self.daily_scheduled_slots_by_date = daily_slots

        self._render_daily_calendar_marks()
        self._update_daily_calendar_summary()

    def _render_daily_calendar_marks(self) -> None:
        for date_key in self._calendar_marked_dates:
            qdate = QDate.fromString(date_key, "yyyy-MM-dd")
            if qdate.isValid():
                self.daily_upload_calendar.setDateTextFormat(qdate, QTextCharFormat())
        self._calendar_marked_dates.clear()

        marked_dates = set(self.daily_uploaded_chars_by_date.keys()) | set(self.daily_scheduled_slots_by_date.keys())
        for date_key in sorted(marked_dates):
            qdate = QDate.fromString(date_key, "yyyy-MM-dd")
            if not qdate.isValid():
                continue

            uploaded_chars = self.daily_uploaded_chars_by_date.get(date_key, 0)
            scheduled_slots = self.daily_scheduled_slots_by_date.get(date_key, 0)
            if uploaded_chars <= 0 and scheduled_slots <= 0:
                continue

            fmt = QTextCharFormat()
            if uploaded_chars > 0:
                fmt.setBackground(QColor("#fff2e8"))
                fmt.setForeground(QColor("#d46b08"))
                fmt.setFontWeight(QFont.Weight.DemiBold)
            else:
                fmt.setBackground(QColor("#e6f4ff"))
                fmt.setForeground(QColor("#1677ff"))

            self.daily_upload_calendar.setDateTextFormat(qdate, fmt)
            self._calendar_marked_dates.add(date_key)

    def _date_key_from_timestamp(self, timestamp_text: str) -> str:
        text = (timestamp_text or "").strip()
        if len(text) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", text):
            return text[:10]
        return ""

    @Slot()
    def _on_daily_calendar_selection_changed(self) -> None:
        self._update_daily_calendar_summary()

    def _update_daily_calendar_summary(self) -> None:
        selected_key = self.daily_upload_calendar.selectedDate().toString("yyyy-MM-dd")
        uploaded_chars = self.daily_uploaded_chars_by_date.get(selected_key, 0)
        remaining_chars = self.daily_remaining_chars_by_date.get(selected_key, self._daily_char_limit)
        scheduled_slots = self.daily_scheduled_slots_by_date.get(selected_key, 0)
        reserved_chars = max(0, self._daily_char_limit - remaining_chars)

        self.daily_calendar_summary_label.setText(
            f"日期：{selected_key}  |  "
            f"已上传字数：{uploaded_chars}  |  "
            f"已占用字数(含定时)：{reserved_chars}  |  "
            f"剩余字数：{remaining_chars}  |  "
            f"定时章节槽位：{scheduled_slots}"
        )

    def _refresh_action_state(self) -> None:
        busy_upload_or_calibration = self.is_uploading or self.is_calibrating
        busy_any = busy_upload_or_calibration or self.is_logging_in or self.is_checking_login

        self.clean_parse_btn.setEnabled(not busy_upload_or_calibration)
        self.calibrate_btn.setEnabled(not busy_any)
        self.start_btn.setEnabled(not busy_any)
        self.save_btn.setEnabled(not busy_any)
        self.stop_btn.setEnabled(busy_any)

        self.add_account_btn.setEnabled(not busy_any)
        self.apply_account_btn.setEnabled(not busy_any)
        self.login_btn.setEnabled(not busy_any)
        self.stop_login_btn.setEnabled(self.is_logging_in)
        self.check_login_btn.setEnabled(not busy_any)

    def _log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_output.appendPlainText(f"[{stamp}] {message}")

    def _choose_novel_path(self) -> None:
        default_dir = str(Path.home() / "Desktop")
        path, _ = QFileDialog.getOpenFileName(self, "选择小说文件", default_dir, "Text (*.txt)")
        if path:
            self.novel_path_input.setText(path)

    def _choose_output_path(self) -> None:
        default_dir = self.cleaned_output_input.text().strip() or str(Path.home() / "Desktop")
        path, _ = QFileDialog.getSaveFileName(self, "选择清洗输出文件", default_dir, "Text (*.txt)")
        if path:
            self.cleaned_output_input.setText(path)

    def _choose_profile_path(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择 Edge 用户目录", str(RUNTIME_DIR))
        if path:
            self.edge_profile_input.setText(path)
            self._refresh_account_combo()

    def _choose_progress_path(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "选择进度文件",
            str(RUNTIME_DIR / "progress.json"),
            "JSON (*.json)",
        )
        if path:
            self.progress_file_input.setText(path)


def main() -> int:
    app = QApplication([])
    window = MainWindow()
    window.show()
    return app.exec()
