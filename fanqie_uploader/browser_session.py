from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright


class BrowserSession:
    def __init__(
        self,
        profile_dir: Path,
        logger: Callable[[str], None] | None = None,
    ) -> None:
        self.profile_dir = profile_dir
        self.logger = logger or (lambda _: None)
        self._playwright: Playwright | None = None
        self._context: BrowserContext | None = None

    def __enter__(self) -> "BrowserSession":
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._playwright = sync_playwright().start()

        launch_args = {
            "user_data_dir": str(self.profile_dir),
            "headless": False,
            "viewport": None,
            "args": ["--start-maximized"],
        }

        edge_channel_error: Exception | None = None
        edge_path_error: Exception | None = None

        try:
            self._context = self._playwright.chromium.launch_persistent_context(
                channel="msedge",
                **launch_args,
            )
            self.logger("已使用 Edge 通道启动浏览器。")
            return self
        except Exception as exc:
            edge_channel_error = exc

        edge_executable = self._find_edge_executable()
        if edge_executable:
            try:
                self._context = self._playwright.chromium.launch_persistent_context(
                    executable_path=edge_executable,
                    **launch_args,
                )
                self.logger(f"Edge 通道不可用，已通过可执行路径启动：{edge_executable}")
                return self
            except Exception as exc:
                edge_path_error = exc

        try:
            self._context = self._playwright.chromium.launch_persistent_context(
                **launch_args,
            )
            self.logger("Edge 启动失败，已回退到 Chromium 内核启动。")
            return self
        except Exception as chromium_error:
            raise RuntimeError(
                "浏览器启动失败："
                f"Edge 通道错误={edge_channel_error}; "
                f"Edge 可执行路径错误={edge_path_error}; "
                f"Chromium 回退错误={chromium_error}"
            ) from chromium_error

    def _find_edge_executable(self) -> str | None:
        candidates = [
            Path(os.environ.get("ProgramFiles", "")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles(x86)", ""))
            / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("LocalAppData", ""))
            / "Microsoft/Edge/Application/msedge.exe",
        ]

        for path in candidates:
            if str(path).strip() and path.exists():
                return str(path)
        return None

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._context:
            self._context.close()
            self._context = None

        if self._playwright:
            self._playwright.stop()
            self._playwright = None

    @property
    def context(self) -> BrowserContext:
        if not self._context:
            raise RuntimeError("浏览器上下文未初始化，请先进入 BrowserSession。")
        return self._context

    def open_page(self, url: str) -> Page:
        page = self.context.pages[0] if self.context.pages else self.context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=90_000)
        return page
