import unittest

from fanqie_uploader.models import (
    BOOK_MANAGE_DEFAULT,
    WRITER_ENTRY_DEFAULT,
    AppConfig,
)


class ModelsConfigTestCase(unittest.TestCase):
    def test_sanitize_rewrites_menu_urls_to_writer_pages(self) -> None:
        config = AppConfig(
            writer_entry_url="https://fanqienovel.com/?enter_from=menu",
            book_manage_url="https://fanqienovel.com/?enter_from=menu",
        )

        config.sanitize()

        self.assertEqual(config.writer_entry_url, WRITER_ENTRY_DEFAULT)
        self.assertEqual(config.book_manage_url, BOOK_MANAGE_DEFAULT)

    def test_workflow_entry_url_prefers_book_manage(self) -> None:
        config = AppConfig(
            writer_entry_url=WRITER_ENTRY_DEFAULT,
            book_manage_url="",
            publish_url="https://fanqienovel.com/main/writer/123/publish/456",
        )

        config.sanitize()

        self.assertEqual(config.workflow_entry_url(), BOOK_MANAGE_DEFAULT)


if __name__ == "__main__":
    unittest.main()