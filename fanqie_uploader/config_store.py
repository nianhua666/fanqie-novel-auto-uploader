from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path

from .models import AppConfig, CleaningOptions


class ConfigStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> AppConfig:
        if not self.path.exists():
            return AppConfig()

        raw = self.path.read_text(encoding="utf-8")
        if not raw.strip():
            return AppConfig()

        data = json.loads(raw)
        config = AppConfig()
        valid_keys = {item.name for item in fields(AppConfig)}

        for key, value in data.items():
            if key not in valid_keys:
                continue
            if key == "clean_options" and isinstance(value, dict):
                config.clean_options = CleaningOptions(
                    remove_sandwiched_blank_lines=bool(
                        value.get("remove_sandwiched_blank_lines", True)
                    ),
                    collapse_multi_blank_lines=bool(
                        value.get("collapse_multi_blank_lines", True)
                    ),
                    strip_trailing_spaces=bool(value.get("strip_trailing_spaces", True)),
                )
                continue
            setattr(config, key, value)

        config.sanitize()
        return config

    def save(self, config: AppConfig) -> None:
        config.sanitize()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(config.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
