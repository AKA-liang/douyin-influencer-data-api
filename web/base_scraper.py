"""Lightweight base scraper: human-like behavior, login detection, lazy scrolling."""

from __future__ import annotations

import asyncio
import random
import re
from abc import ABC, abstractmethod
from typing import Any

from playwright.async_api import Page

from config.logging_config import logger
from config.settings import settings


class BaseScraper(ABC):
    def __init__(self, name: str):
        self.name = name

    async def random_delay(self, min_ms: int = None, max_ms: int = None) -> None:
        min_ms = min_ms or settings.min_action_delay_ms
        max_ms = max_ms or settings.max_action_delay_ms
        await asyncio.sleep(random.uniform(min_ms, max_ms) / 1000)

    async def human_scroll(self, page: Page, distance_px: int = 600) -> None:
        segment_count = random.randint(
            settings.scroll_segment_count_min,
            settings.scroll_segment_count_max,
        )
        for i in range(segment_count):
            distance = max(distance_px / segment_count + random.uniform(-50, 100), 50)
            await page.mouse.wheel(random.randint(300, 500), distance)
            if i < segment_count - 1:
                await asyncio.sleep(random.randint(200, 800) / 1000)

    async def human_click(self, page: Page, x: int, y: int, jitter_px: int = None) -> None:
        jitter = jitter_px or settings.tap_coordinate_jitter_px
        await page.mouse.move(x, y)
        await self.random_delay(50, 200)
        await page.mouse.click(
            x + random.randint(-jitter, jitter),
            y + random.randint(-jitter, jitter),
        )
        await self.random_delay(100, 500)

    async def human_type(self, page: Page, selector: str, text: str) -> None:
        locator = page.locator(selector)
        await locator.click()
        await self.random_delay(100, 300)
        for char in text:
            await locator.press(char, delay=random.randint(50, 200))

    async def check_logged_in(self, page: Page, login_url_pattern: str = "login") -> bool:
        url = page.url
        if login_url_pattern in url.lower() or "passport" in url.lower():
            logger.warning("Redirected to login page", scraper=self.name, url=url)
            return False
        return True

    async def safe_text(self, page: Page, selector: str, timeout_ms: int = 5000) -> str | None:
        try:
            locator = page.locator(selector).first
            await locator.wait_for(state="visible", timeout=timeout_ms)
            text = await locator.inner_text()
            return text.strip() if text else None
        except Exception:
            return None

    async def safe_attr(
        self,
        page: Page,
        selector: str,
        attr: str,
        timeout_ms: int = 5000,
    ) -> str | None:
        try:
            locator = page.locator(selector).first
            await locator.wait_for(state="visible", timeout=timeout_ms)
            return await locator.get_attribute(attr)
        except Exception:
            return None

    async def safe_number(self, page: Page, selector: str, timeout_ms: int = 5000) -> int | None:
        text = await self.safe_text(page, selector, timeout_ms)
        if text is None:
            return None
        return self._parse_number(text)

    @staticmethod
    def _parse_number(text: str) -> int | None:
        """Parse Chinese-number-style text like '123.5万' or '1.2亿' to integer."""
        if not text:
            return None
        cleaned = (
            text.replace(",", "")
            .replace("人", "")
            .replace("+", "")
            .replace("约", "")
            .strip()
        )
        match = re.search(r"-?\d+(?:\.\d+)?", cleaned)
        if not match:
            return None
        try:
            value = float(match.group(0))
        except ValueError:
            return None
        lower = cleaned.lower()
        if "亿" in cleaned:
            value *= 100_000_000
        elif "万" in cleaned or "w" in lower:
            value *= 10_000
        return int(value)

    @abstractmethod
    async def execute(self, page: Page | None, **kwargs) -> dict[str, Any]:
        ...
