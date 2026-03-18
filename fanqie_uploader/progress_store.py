from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path


class ProgressStore:
    def __init__(self, progress_path: Path) -> None:
        self.progress_path = progress_path

    @staticmethod
    def _default_state() -> dict:
        return {
            "last_uploaded_index": 0,
            "chapters": {},
            "daily_remaining_chars": {},
            "daily_schedule_slots": {},
            "updated_at": "",
        }

    def load(self) -> dict:
        if not self.progress_path.exists():
            return self._default_state()

        content = self.progress_path.read_text(encoding="utf-8")
        if not content.strip():
            return self._default_state()

        data = json.loads(content)
        if "chapters" not in data or not isinstance(data["chapters"], dict):
            data["chapters"] = {}
        if "daily_remaining_chars" not in data or not isinstance(data["daily_remaining_chars"], dict):
            data["daily_remaining_chars"] = {}
        if "daily_schedule_slots" not in data or not isinstance(data["daily_schedule_slots"], dict):
            data["daily_schedule_slots"] = {}
        data.setdefault("last_uploaded_index", 0)
        data.setdefault("updated_at", "")
        return data

    def save(self, state: dict) -> None:
        state["updated_at"] = datetime.now().isoformat(timespec="seconds")
        self.progress_path.parent.mkdir(parents=True, exist_ok=True)
        self.progress_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def mark_success(self, index: int, title: str, char_count: int = 0) -> None:
        state = self.load()
        chapters = state.setdefault("chapters", {})
        chapters[str(index)] = {
            "status": "success",
            "title": title,
            "char_count": max(0, int(char_count)),
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        state["last_uploaded_index"] = max(state.get("last_uploaded_index", 0), index)
        self.save(state)

    def mark_failed(self, index: int, title: str, message: str) -> None:
        state = self.load()
        chapters = state.setdefault("chapters", {})
        chapters[str(index)] = {
            "status": "failed",
            "title": title,
            "message": message,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        self.save(state)

    def sync_last_uploaded_index(self, index: int, source: str) -> None:
        safe_index = max(0, int(index))
        state = self.load()
        current_index = int(state.get("last_uploaded_index", 0))
        if safe_index <= current_index:
            return

        state["last_uploaded_index"] = safe_index
        state["remote_sync"] = {
            "source": source,
            "index": safe_index,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        self.save(state)

    def load_daily_quota(self, daily_limit: int) -> tuple[dict[str, int], dict[str, int]]:
        state = self.load()
        safe_limit = max(0, int(daily_limit))

        raw_remaining = state.get("daily_remaining_chars", {})
        daily_remaining: dict[str, int] = {}
        if isinstance(raw_remaining, dict):
            for date_key, value in raw_remaining.items():
                if not isinstance(date_key, str):
                    continue
                try:
                    amount = int(value)
                except Exception:
                    continue
                daily_remaining[date_key] = max(0, min(safe_limit, amount))

        raw_slots = state.get("daily_schedule_slots", {})
        daily_slots: dict[str, int] = {}
        if isinstance(raw_slots, dict):
            for date_key, value in raw_slots.items():
                if not isinstance(date_key, str):
                    continue
                try:
                    slot = int(value)
                except Exception:
                    continue
                daily_slots[date_key] = max(0, slot)

        return daily_remaining, daily_slots

    def save_daily_quota(self, daily_remaining: dict[str, int], daily_slots: dict[str, int]) -> None:
        state = self.load()
        state["daily_remaining_chars"] = {
            str(date_key): max(0, int(value))
            for date_key, value in daily_remaining.items()
        }
        state["daily_schedule_slots"] = {
            str(date_key): max(0, int(value))
            for date_key, value in daily_slots.items()
        }
        self.save(state)
