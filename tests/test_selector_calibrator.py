import unittest

from fanqie_uploader.models import AppConfig
from fanqie_uploader.selector_calibrator import derive_selector_bundle


class SelectorCalibratorTestCase(unittest.TestCase):
    def test_derive_selector_bundle_returns_publish_related_selectors(self) -> None:
        config = AppConfig()
        snapshot = {
            "editables": [
                {
                    "tag": "input",
                    "id": "chapter-title",
                    "name": "title",
                    "placeholder": "请输入章节标题",
                    "aria_label": "",
                    "class_name": "ant-input",
                    "label_text": "章节标题",
                    "is_contenteditable": False,
                    "rect_top": 120,
                    "css_path": "div.editor > input.ant-input",
                },
                {
                    "tag": "textarea",
                    "id": "chapter-content",
                    "name": "content",
                    "placeholder": "请输入正文内容",
                    "aria_label": "",
                    "class_name": "ant-input",
                    "label_text": "正文",
                    "is_contenteditable": False,
                    "rect_top": 260,
                    "css_path": "div.editor > textarea.ant-input",
                },
            ],
            "buttons": [
                {
                    "tag": "button",
                    "id": "publish-btn",
                    "text": "发布",
                    "aria_label": "",
                    "class_name": "ant-btn ant-btn-primary",
                    "rect_top": 620,
                    "css_path": "div.actions > button.ant-btn-primary",
                },
                {
                    "tag": "button",
                    "id": "confirm-btn",
                    "text": "确认发布",
                    "aria_label": "",
                    "class_name": "ant-btn ant-btn-primary",
                    "rect_top": 330,
                    "css_path": "div.modal button.ant-btn-primary",
                },
            ],
        }

        bundle = derive_selector_bundle(snapshot, config)

        self.assertIn("chapter-title", bundle["title_selectors"])
        self.assertIn("正文", bundle["content_selectors"])
        self.assertIn("发布", bundle["publish_button_selectors"])
        self.assertIn("确认", bundle["confirm_button_selectors"])


if __name__ == "__main__":
    unittest.main()
