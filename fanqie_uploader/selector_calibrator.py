from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from threading import Event
from typing import Callable

from playwright.sync_api import Page

from .browser_session import BrowserSession
from .models import AppConfig


@dataclass(slots=True)
class SelectorCalibrationResult:
    chapter_no_selectors: str
    title_selectors: str
    content_selectors: str
    next_step_button_selectors: str
    continue_prompt_selectors: str
    risk_confirm_selectors: str
    publish_setting_confirm_selectors: str
    ai_no_selectors: str
    schedule_toggle_selectors: str
    schedule_date_selectors: str
    schedule_time_selectors: str
    create_chapter_selectors: str
    publish_button_selectors: str
    confirm_button_selectors: str
    success_text_keywords: str
    error_text_keywords: str
    template_path: str
    editable_count: int
    button_count: int

    def to_dict(self) -> dict:
        return asdict(self)


def calibrate_selectors(
    config: AppConfig,
    log: Callable[[str], None],
    stop_event: Event | None = None,
) -> SelectorCalibrationResult:
    stop_event = stop_event or Event()
    config.sanitize()

    with BrowserSession(Path(config.edge_profile_dir), logger=log) as session:
        page = session.open_page(config.publish_url)
        log(
            "已打开目标页面。若尚未登录，请先在该 Edge 窗口手动登录并进入发布编辑页，"
            "程序会持续等待并自动继续校准。"
        )
        snapshot = _wait_for_editor_snapshot(
            page,
            stop_event=stop_event,
            log=log,
            timeout_sec=config.login_wait_timeout_sec,
        )

    bundle = derive_selector_bundle(snapshot, config)

    runtime_dir = Path(config.progress_file).resolve().parent
    runtime_dir.mkdir(parents=True, exist_ok=True)
    template_path = runtime_dir / "selector_template.fanqie.json"
    _write_template_file(template_path, config.publish_url, bundle, snapshot)

    return SelectorCalibrationResult(
        chapter_no_selectors=bundle["chapter_no_selectors"],
        title_selectors=bundle["title_selectors"],
        content_selectors=bundle["content_selectors"],
        next_step_button_selectors=bundle["next_step_button_selectors"],
        continue_prompt_selectors=bundle["continue_prompt_selectors"],
        risk_confirm_selectors=bundle["risk_confirm_selectors"],
        publish_setting_confirm_selectors=bundle["publish_setting_confirm_selectors"],
        ai_no_selectors=bundle["ai_no_selectors"],
        schedule_toggle_selectors=bundle["schedule_toggle_selectors"],
        schedule_date_selectors=bundle["schedule_date_selectors"],
        schedule_time_selectors=bundle["schedule_time_selectors"],
        create_chapter_selectors=bundle["create_chapter_selectors"],
        publish_button_selectors=bundle["publish_button_selectors"],
        confirm_button_selectors=bundle["confirm_button_selectors"],
        success_text_keywords=bundle["success_text_keywords"],
        error_text_keywords=bundle["error_text_keywords"],
        template_path=str(template_path),
        editable_count=len(snapshot.get("editables", [])),
        button_count=len(snapshot.get("buttons", [])),
    )


def derive_selector_bundle(snapshot: dict, config: AppConfig) -> dict[str, str]:
    editables = snapshot.get("editables", [])
    buttons = snapshot.get("buttons", [])

    chapter_no_selectors = _derive_chapter_no_selectors(editables)
    title_selectors = _derive_title_selectors(editables)
    content_selectors = _derive_content_selectors(editables)
    next_step_button_selectors = _derive_button_selectors_by_keywords(
        buttons,
        ["下一步", "继续"],
        ["button:has-text('下一步')", "button:has-text('继续')"],
    )
    continue_prompt_selectors = _derive_button_selectors_by_keywords(
        buttons,
        ["继续", "去提交", "继续发布", "提交", "确定提交"],
        [
            "button:has-text('继续')",
            "button:has-text('去提交')",
            "button:has-text('继续发布')",
            "button:has-text('提交')",
            "button:has-text('确定提交')",
        ],
    )
    risk_confirm_selectors = _derive_button_selectors_by_keywords(
        buttons,
        ["确定", "确认"],
        ["button:has-text('确定')", "button:has-text('确认')"],
    )
    publish_setting_confirm_selectors = _derive_button_selectors_by_keywords(
        buttons,
        ["确认发布", "提交", "确认"],
        ["button:has-text('确认发布')", "button:has-text('提交')", "button:has-text('确认')"],
    )
    create_chapter_selectors = _derive_button_selectors_by_keywords(
        buttons,
        ["创建章节", "新建章节"],
        [
            "button:has-text('创建章节')",
            "a:has-text('创建章节')",
            "button:has-text('新建章节')",
            "a:has-text('新建章节')",
        ],
    )

    publish_button_selectors = _derive_publish_button_selectors(buttons)
    confirm_button_selectors = _derive_confirm_button_selectors(buttons)

    return {
        "chapter_no_selectors": _join_or_fallback(chapter_no_selectors, config.chapter_no_selectors),
        "title_selectors": _join_or_fallback(title_selectors, config.title_selectors),
        "content_selectors": _join_or_fallback(content_selectors, config.content_selectors),
        "next_step_button_selectors": _join_or_fallback(
            next_step_button_selectors,
            config.next_step_button_selectors,
        ),
        "continue_prompt_selectors": _join_or_fallback(
            continue_prompt_selectors,
            config.continue_prompt_selectors,
        ),
        "risk_confirm_selectors": _join_or_fallback(
            risk_confirm_selectors,
            config.risk_confirm_selectors,
        ),
        "publish_setting_confirm_selectors": _join_or_fallback(
            publish_setting_confirm_selectors,
            config.publish_setting_confirm_selectors,
        ),
        "ai_no_selectors": _join_or_fallback(
            [
                "label:has-text('否')",
                "[role='radio']:has-text('否')",
                "span:has-text('否')",
                "div:has-text('否')",
            ],
            config.ai_no_selectors,
        ),
        "schedule_toggle_selectors": config.schedule_toggle_selectors,
        "schedule_date_selectors": config.schedule_date_selectors,
        "schedule_time_selectors": config.schedule_time_selectors,
        "create_chapter_selectors": _join_or_fallback(
            create_chapter_selectors,
            config.create_chapter_selectors,
        ),
        "publish_button_selectors": _join_or_fallback(
            publish_button_selectors,
            config.publish_button_selectors,
        ),
        "confirm_button_selectors": _join_or_fallback(
            confirm_button_selectors,
            config.confirm_button_selectors,
        ),
        "success_text_keywords": config.success_text_keywords,
        "error_text_keywords": config.error_text_keywords,
    }


def _join_or_fallback(items: list[str], fallback: str) -> str:
    deduped = _dedupe_keep_order(items)
    if deduped:
        return "||".join(deduped[:6])
    return fallback


def _derive_title_selectors(editables: list[dict]) -> list[str]:
    ranked = sorted(editables, key=_title_score, reverse=True)
    output: list[str] = []
    for item in ranked[:6]:
        output.extend(_build_editable_selectors(item))
    output.extend(
        [
            "input[placeholder*='标题']",
            "input[placeholder*='章节']",
            "textarea[placeholder*='标题']",
        ]
    )
    return output


def _derive_chapter_no_selectors(editables: list[dict]) -> list[str]:
    ranked = sorted(editables, key=_chapter_no_score, reverse=True)
    output: list[str] = []
    for item in ranked[:6]:
        output.extend(_build_editable_selectors(item))
    output.extend(
        [
            "input[placeholder*='章']",
            "input[placeholder*='章节']",
            "input[aria-label*='章节']",
            "input[type='number']",
        ]
    )
    return output


def _derive_content_selectors(editables: list[dict]) -> list[str]:
    ranked = sorted(editables, key=_content_score, reverse=True)
    output: list[str] = []
    for item in ranked[:6]:
        output.extend(_build_editable_selectors(item))
    output.extend(
        [
            "textarea[placeholder*='正文']",
            "textarea[placeholder*='内容']",
            "div[contenteditable='true']",
            ".ProseMirror",
        ]
    )
    return output


def _derive_publish_button_selectors(buttons: list[dict]) -> list[str]:
    ranked = sorted(buttons, key=_publish_button_score, reverse=True)
    output: list[str] = []
    for item in ranked[:8]:
        output.extend(_build_button_selectors(item))
    output.extend(
        [
            "button:has-text('发布')",
            "button:has-text('提交')",
            "button:has-text('保存并发布')",
            "button.ant-btn-primary",
        ]
    )
    return output


def _derive_confirm_button_selectors(buttons: list[dict]) -> list[str]:
    ranked = sorted(buttons, key=_confirm_button_score, reverse=True)
    output: list[str] = []
    for item in ranked[:8]:
        output.extend(_build_button_selectors(item))
    output.extend(
        [
            "button:has-text('确认发布')",
            "button:has-text('确认')",
            "button:has-text('确定')",
            "button:has-text('继续发布')",
        ]
    )
    return output


def _title_score(item: dict) -> int:
    hint_text = _normalized_hint(item)
    score = 0
    score += _contains_weight(hint_text, ["标题", "章节", "章名", "title", "chapter"])
    if item.get("tag") == "input":
        score += 8
    if item.get("tag") == "textarea":
        score += 3
    if item.get("is_contenteditable"):
        score -= 6
    score += _top_position_bonus(item)
    return score


def _content_score(item: dict) -> int:
    hint_text = _normalized_hint(item)
    score = 0
    score += _contains_weight(hint_text, ["正文", "内容", "文章", "content", "article"])
    if item.get("tag") == "textarea":
        score += 10
    if item.get("is_contenteditable"):
        score += 8
    if item.get("tag") == "input":
        score -= 5
    score += _top_position_bonus(item)
    return score


def _publish_button_score(item: dict) -> int:
    text = _normalized_button_text(item)
    score = 0
    score += _contains_weight(text, ["发布", "提交", "保存并发布", "publish", "submit"])
    if item.get("tag") == "button":
        score += 2
    score += _top_position_bonus(item)
    return score


def _confirm_button_score(item: dict) -> int:
    text = _normalized_button_text(item)
    score = 0
    score += _contains_weight(text, ["确认", "确定", "继续发布", "继续", "confirm"])
    if item.get("tag") == "button":
        score += 2
    score += _top_position_bonus(item)
    return score


def _chapter_no_score(item: dict) -> int:
    hint_text = _normalized_hint(item)
    score = 0
    score += _contains_weight(hint_text, ["章", "章节", "chapter", "number"])
    if item.get("tag") == "input":
        score += 8
    if item.get("tag") == "textarea":
        score -= 3
    if item.get("is_contenteditable"):
        score -= 5
    score += _top_position_bonus(item)
    return score


def _derive_button_selectors_by_keywords(
    buttons: list[dict],
    keywords: list[str],
    fallback: list[str],
) -> list[str]:
    output: list[str] = []
    for item in buttons:
        text = _normalized_button_text(item)
        if any(keyword.lower() in text for keyword in keywords):
            output.extend(_build_button_selectors(item))
    output.extend(fallback)
    return output


def _top_position_bonus(item: dict) -> int:
    try:
        top = float(item.get("rect_top", 9999))
    except (TypeError, ValueError):
        return 0
    if top < 280:
        return 5
    if top < 520:
        return 2
    return 0


def _contains_weight(text: str, keywords: list[str]) -> int:
    score = 0
    for keyword in keywords:
        if keyword and keyword in text:
            score += 8
    return score


def _normalized_hint(item: dict) -> str:
    parts = [
        str(item.get("placeholder", "")),
        str(item.get("name", "")),
        str(item.get("aria_label", "")),
        str(item.get("label_text", "")),
        str(item.get("class_name", "")),
        str(item.get("id", "")),
    ]
    return " ".join(parts).lower()


def _normalized_button_text(item: dict) -> str:
    parts = [
        str(item.get("text", "")),
        str(item.get("aria_label", "")),
        str(item.get("class_name", "")),
        str(item.get("id", "")),
    ]
    return " ".join(parts).lower()


def _build_editable_selectors(item: dict) -> list[str]:
    selectors: list[str] = []
    tag = str(item.get("tag", "")).lower() or "input"

    _append_id_selector(selectors, str(item.get("id", "")))

    name = str(item.get("name", "")).strip()
    if name and tag in {"input", "textarea"}:
        selectors.append(f"{tag}[name='{_escape_for_selector(name)}']")

    placeholder = str(item.get("placeholder", "")).strip()
    if placeholder and tag in {"input", "textarea"}:
        short_placeholder = placeholder[:14]
        selectors.append(f"{tag}[placeholder*='{_escape_for_selector(short_placeholder)}']")

    aria_label = str(item.get("aria_label", "")).strip()
    if aria_label and tag in {"input", "textarea"}:
        selectors.append(f"{tag}[aria-label*='{_escape_for_selector(aria_label[:14])}']")

    if bool(item.get("is_contenteditable")):
        selectors.append("div[contenteditable='true']")

    css_path = str(item.get("css_path", "")).strip()
    if css_path:
        selectors.append(css_path)

    cls = _extract_first_css_class(str(item.get("class_name", "")))
    if cls:
        selectors.append(f"{tag}.{cls}")

    return selectors


def _build_button_selectors(item: dict) -> list[str]:
    selectors: list[str] = []
    tag = str(item.get("tag", "")).lower() or "button"

    _append_id_selector(selectors, str(item.get("id", "")))

    text = str(item.get("text", "")).strip()
    if text:
        short_text = _escape_for_selector(text[:20])
        selectors.append(f"button:has-text('{short_text}')")
        if tag != "button":
            selectors.append(f"{tag}:has-text('{short_text}')")
            selectors.append(f"[role='button']:has-text('{short_text}')")

    css_path = str(item.get("css_path", "")).strip()
    if css_path:
        selectors.append(css_path)

    cls = _extract_first_css_class(str(item.get("class_name", "")))
    if cls:
        selectors.append(f"button.{cls}")

    return selectors


def _append_id_selector(selectors: list[str], raw_id: str) -> None:
    item_id = raw_id.strip()
    if not item_id:
        return

    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_\-]*", item_id):
        selectors.append(f"#{item_id}")
    else:
        selectors.append(f"*[id='{_escape_for_selector(item_id)}']")


def _extract_first_css_class(raw_class: str) -> str:
    for token in raw_class.split():
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_\-]*", token):
            return token
    return ""


def _escape_for_selector(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _dedupe_keep_order(items: list[str]) -> list[str]:
    output: list[str] = []
    seen: set[str] = set()
    for raw in items:
        item = raw.strip()
        if not item:
            continue
        if item in seen:
            continue
        seen.add(item)
        output.append(item)
    return output


def _wait_for_editor_snapshot(
    page: Page,
    stop_event: Event,
    log: Callable[[str], None],
    timeout_sec: int = 180,
) -> dict:
    deadline = time.time() + timeout_sec
    warned = False
    last_tip_time = 0.0

    while time.time() < deadline:
        _raise_if_stopped(stop_event)
        snapshot = _capture_page_snapshot(page)

        editables = snapshot.get("editables", [])
        buttons = snapshot.get("buttons", [])

        if editables and buttons:
            log(
                f"检测到页面控件：可编辑={len(editables)}，按钮={len(buttons)}，"
                "开始生成选择器模板。"
            )
            return snapshot

        if not warned:
            log("未检测到完整编辑器控件，正在等待页面加载或登录完成...")
            warned = True

        now = time.time()
        if now - last_tip_time > 15:
            current_url = ""
            try:
                current_url = page.url
            except Exception:
                current_url = ""
            if current_url:
                log(f"当前页面：{current_url}")
            log("若页面停留在登录态，请完成登录并返回发布编辑页面，程序会自动继续。")
            last_tip_time = now

        time.sleep(1.0)

    raise RuntimeError(
        "校准超时：未检测到足够的编辑器控件。请确认已进入章节发布编辑页后重试。"
    )


def _raise_if_stopped(stop_event: Event) -> None:
    if stop_event.is_set():
        raise RuntimeError("选择器校准已被用户中止。")


def _capture_page_snapshot(page: Page) -> dict:
    return page.evaluate(
        """
        () => {
            const normalize = (text) => (text || '').replace(/\\s+/g, ' ').trim();
            const isVisible = (el) => {
                if (!el) return false;
                const rect = el.getBoundingClientRect();
                const style = window.getComputedStyle(el);
                return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
            };

            const cssPath = (el) => {
                if (!el || !(el instanceof Element)) return '';
                const parts = [];
                let node = el;
                while (node && node.nodeType === 1 && parts.length < 8) {
                    let part = node.tagName.toLowerCase();
                    if (node.id) {
                        part += '#' + node.id;
                        parts.unshift(part);
                        break;
                    }

                    const className = normalize(node.className || '');
                    if (className) {
                        const cls = className.split(' ')[0];
                        if (cls) {
                            part += '.' + cls;
                        }
                    }

                    const parent = node.parentElement;
                    if (parent) {
                        const siblings = Array.from(parent.children).filter((child) => child.tagName === node.tagName);
                        if (siblings.length > 1) {
                            const pos = siblings.indexOf(node) + 1;
                            part += `:nth-of-type(${pos})`;
                        }
                    }

                    parts.unshift(part);
                    node = parent;
                }
                return parts.join(' > ');
            };

            const resolveLabel = (el) => {
                if (!el) return '';
                if (el.id) {
                    const linked = document.querySelector(`label[for="${el.id}"]`);
                    if (linked) return normalize(linked.textContent);
                }
                const parentLabel = el.closest('label');
                if (parentLabel) return normalize(parentLabel.textContent);
                return '';
            };

            const editables = Array.from(
                document.querySelectorAll('input, textarea, [contenteditable="true"]')
            )
            .filter((el) => isVisible(el))
            .slice(0, 60)
            .map((el) => {
                const rect = el.getBoundingClientRect();
                return {
                    tag: (el.tagName || '').toLowerCase(),
                    id: el.id || '',
                    name: el.getAttribute('name') || '',
                    placeholder: el.getAttribute('placeholder') || '',
                    aria_label: el.getAttribute('aria-label') || '',
                    class_name: normalize(el.className || ''),
                    label_text: resolveLabel(el),
                    is_contenteditable: !!el.isContentEditable,
                    rect_top: Math.round(rect.top),
                    css_path: cssPath(el),
                };
            });

            const buttons = Array.from(
                document.querySelectorAll('button, [role="button"], .ant-btn')
            )
            .filter((el) => isVisible(el))
            .slice(0, 80)
            .map((el) => {
                const rect = el.getBoundingClientRect();
                return {
                    tag: (el.tagName || '').toLowerCase(),
                    id: el.id || '',
                    text: normalize(el.textContent || ''),
                    aria_label: el.getAttribute('aria-label') || '',
                    class_name: normalize(el.className || ''),
                    rect_top: Math.round(rect.top),
                    css_path: cssPath(el),
                };
            });

            return { editables, buttons };
        }
        """
    )


def _write_template_file(path: Path, publish_url: str, bundle: dict, snapshot: dict) -> None:
    data = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "publish_url": publish_url,
        "selectors": bundle,
        "snapshot_preview": {
            "editables": snapshot.get("editables", [])[:12],
            "buttons": snapshot.get("buttons", [])[:12],
        },
        "notes": [
            "可将 selectors 对应值直接填回 GUI。",
            "如果页面改版，可重新执行自动校准。",
        ],
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
