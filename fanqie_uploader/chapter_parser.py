from __future__ import annotations

import re

from .models import Chapter


CHAPTER_TITLE_PATTERN = re.compile(
    r"^\s*第\s*([0-9零〇一二三四五六七八九十百千万两]+)\s*章(?:\s*[：:、\-]?\s*(.*))?$"
)


def parse_chapters(text: str) -> list[Chapter]:
    lines = text.split("\n")
    chapters: list[Chapter] = []

    current_title = ""
    current_source_line = 0
    buffer: list[str] = []
    chapter_index = 0

    for line_no, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        matched = CHAPTER_TITLE_PATTERN.match(line)

        if matched:
            if current_title:
                chapters.append(
                    Chapter(
                        index=chapter_index,
                        title=current_title,
                        content="\n".join(buffer).strip(),
                        source_line=current_source_line,
                    )
                )
                buffer = []

            chapter_index += 1
            current_title = line
            current_source_line = line_no
            continue

        if current_title:
            buffer.append(raw_line)

    if current_title:
        chapters.append(
            Chapter(
                index=chapter_index,
                title=current_title,
                content="\n".join(buffer).strip(),
                source_line=current_source_line,
            )
        )

    if not chapters:
        raise ValueError("未找到章节标题，请检查章节格式（如：第001章 xxx）。")

    return chapters
