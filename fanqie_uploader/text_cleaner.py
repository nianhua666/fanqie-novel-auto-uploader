from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .models import CleaningOptions


@dataclass(slots=True)
class CleaningStats:
    original_lines: int
    cleaned_lines: int
    removed_blank_lines: int
    removed_trailing_spaces: int


def read_text_with_fallback(path: Path) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="ignore")


def clean_novel_text(raw_text: str, options: CleaningOptions | None = None) -> tuple[str, CleaningStats]:
    options = options or CleaningOptions()
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")

    removed_trailing_spaces = 0
    stripped_lines: list[str] = []
    for line in lines:
        if options.strip_trailing_spaces:
            cleaned_line = line.rstrip(" \t\u3000")
            if cleaned_line != line:
                removed_trailing_spaces += 1
            stripped_lines.append(cleaned_line)
        else:
            stripped_lines.append(line)

    next_has_non_empty = [False] * len(stripped_lines)
    seen_non_empty_after = False
    for i in range(len(stripped_lines) - 1, -1, -1):
        next_has_non_empty[i] = seen_non_empty_after
        if stripped_lines[i].strip():
            seen_non_empty_after = True

    output: list[str] = []
    removed_blank_lines = 0
    seen_non_empty_before = False

    for i, line in enumerate(stripped_lines):
        is_blank = not line.strip()
        if not is_blank:
            output.append(line)
            seen_non_empty_before = True
            continue

        if (
            options.remove_sandwiched_blank_lines
            and seen_non_empty_before
            and next_has_non_empty[i]
        ):
            removed_blank_lines += 1
            continue

        if options.collapse_multi_blank_lines:
            if not output:
                removed_blank_lines += 1
                continue
            if output[-1] == "":
                removed_blank_lines += 1
                continue

        output.append("")

    while output and output[-1] == "":
        output.pop()

    cleaned_text = "\n".join(output)
    stats = CleaningStats(
        original_lines=len(lines),
        cleaned_lines=len(output),
        removed_blank_lines=removed_blank_lines,
        removed_trailing_spaces=removed_trailing_spaces,
    )
    return cleaned_text, stats


def clean_novel_file(
    input_path: Path,
    output_path: Path,
    options: CleaningOptions | None = None,
) -> CleaningStats:
    raw = read_text_with_fallback(input_path)
    cleaned_text, stats = clean_novel_text(raw, options=options)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(cleaned_text, encoding="utf-8")
    return stats
