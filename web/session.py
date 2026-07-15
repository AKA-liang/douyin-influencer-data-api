from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from config.logging_config import logger
from config.settings import settings


@dataclass
class BrowserSession:
    name: str
    storage_state_file: Path
    created_at: float = field(default_factory=time.time)
    last_used_at: float = field(default_factory=time.time)
    is_logged_in: bool = False

    @classmethod
    def create(cls, name: str) -> "BrowserSession":
        session_dir = settings.session_dir / name
        session_dir.mkdir(parents=True, exist_ok=True)
        return cls(
            name=name,
            storage_state_file=session_dir / "storage_state.json",
        )

    def load_storage_state(self) -> Optional[dict]:
        if self.storage_state_file.exists():
            with open(self.storage_state_file) as f:
                return json.load(f)
        return None

    def save_storage_state(self, state: dict) -> None:
        with open(self.storage_state_file, "w") as f:
            json.dump(state, f, default=str)
        self.last_used_at = time.time()
        self.is_logged_in = True
        logger.info("Session saved", name=self.name)

    def check_health(self) -> bool:
        age_hours = (time.time() - self.last_used_at) / 3600
        if age_hours > settings.session_max_age_hours:
            logger.info("Session expired", name=self.name, age_hours=round(age_hours, 1))
            return False
        if not self.storage_state_file.exists():
            return False
        return True

    def invalidate(self) -> None:
        self.is_logged_in = False
        if self.storage_state_file.exists():
            self.storage_state_file.unlink()
        logger.info("Session invalidated", name=self.name)
