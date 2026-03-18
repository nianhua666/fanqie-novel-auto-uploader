import unittest

from fanqie_uploader.chapter_parser import parse_chapters
from fanqie_uploader.models import CleaningOptions
from fanqie_uploader.text_cleaner import clean_novel_text


class CleanerAndParserTestCase(unittest.TestCase):
    def test_clean_novel_text_removes_sandwiched_blank_lines(self) -> None:
        raw = "第一行\n\n第二行\n\n第三行\n"
        cleaned, stats = clean_novel_text(
            raw,
            options=CleaningOptions(
                remove_sandwiched_blank_lines=True,
                collapse_multi_blank_lines=True,
                strip_trailing_spaces=True,
            ),
        )
        self.assertEqual(cleaned, "第一行\n第二行\n第三行")
        self.assertEqual(stats.removed_blank_lines, 2)

    def test_parse_chapters_with_chinese_pattern(self) -> None:
        text = "第001章 开始\n内容A\n第002章 继续\n内容B"
        chapters = parse_chapters(text)

        self.assertEqual(len(chapters), 2)
        self.assertEqual(chapters[0].title, "第001章 开始")
        self.assertEqual(chapters[0].content, "内容A")
        self.assertEqual(chapters[1].title, "第002章 继续")
        self.assertEqual(chapters[1].content, "内容B")


if __name__ == "__main__":
    unittest.main()
