from __future__ import annotations

import asyncio
import os
import secrets
import socket
import subprocess
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import AsyncIterator, Optional
from urllib.parse import urlparse, urlunparse

import httpx
import redis.asyncio as aioredis
from playwright.async_api import Browser, BrowserContext, Page, async_playwright

try:
    from playwright_stealth import Stealth
except ImportError:
    Stealth = None

from config.logging_config import logger
from config.settings import settings
from web.session import BrowserSession


BROWSER_LOCK_KEY = "browser:lock:douyin"
BROWSER_LOCK_TTL_SECONDS = 30
BROWSER_LOCK_RENEW_SECONDS = 10
BROWSER_LOCK_WAIT_SECONDS = 60

RELEASE_LOCK_SCRIPT = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""

RENEW_LOCK_SCRIPT = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("expire", KEYS[1], ARGV[2])
else
    return 0
end
"""


class BrowserManager:
    """Playwright browser lifecycle with optional persistent CDP browser support.

    - Remote CDP connects to the Docker browser service and keeps its profile alive.
    - Local CDP launches/reuses host Chrome with a persistent profile for development.
    - Launch mode keeps the original transient Playwright browser behavior.
    """

    def __init__(self):
        self._playwright = None
        self._browser: Optional[Browser] = None
        self._chrome_proc: Optional[subprocess.Popen] = None
        self._remote_cdp = False
        self._lock_token: Optional[str] = None
        self._lock_client = None
        self._lock_renew_task: Optional[asyncio.Task] = None
        self._session_lock = asyncio.Lock()

    async def start(self) -> None:
        if self._browser and self._playwright:
            return

        self._playwright = await async_playwright().start()

        if settings.browser_use_cdp:
            if settings.browser_cdp_url:
                self._remote_cdp = True
                self._browser = await self._connect_remote_cdp(settings.browser_cdp_url)
            else:
                self._remote_cdp = False
                self._browser = await self._connect_local_cdp()
        else:
            self._remote_cdp = False
            self._browser = await self._launch_transient_browser()

        logger.info(
            "Browser started",
            cdp=settings.browser_use_cdp,
            remote_cdp=self._remote_cdp,
            cdp_url=settings.browser_cdp_url or "",
        )

    async def _launch_transient_browser(self) -> Browser:
        launch_args = [
            "--disable-blink-features=AutomationControlled",
            "--disable-features=IsolateOrigins,site-per-process",
            "--no-sandbox",
        ]
        try:
            return await self._playwright.chromium.launch(
                headless=settings.browser_headless,
                slow_mo=settings.browser_slow_mo,
                args=launch_args,
            )
        except Exception as exc:
            chrome_exe = Path(settings.browser_chrome_exe)
            if not chrome_exe.exists():
                raise
            logger.warning(
                "Bundled Chromium unavailable; falling back to local Chrome",
                chrome_exe=str(chrome_exe),
                error=str(exc),
            )
            return await self._playwright.chromium.launch(
                executable_path=str(chrome_exe),
                headless=settings.browser_headless,
                slow_mo=settings.browser_slow_mo,
                args=launch_args,
            )

    async def _connect_remote_cdp(self, url: str) -> Browser:
        endpoint = url.rstrip("/")
        last_error: Exception | None = None
        for attempt in range(20):
            await asyncio.sleep(1)
            try:
                cdp_endpoint = await self._resolve_remote_cdp_endpoint(endpoint)
                browser = await self._playwright.chromium.connect_over_cdp(cdp_endpoint)
                logger.info("Remote CDP connected", url=endpoint, cdp_endpoint=cdp_endpoint)
                return browser
            except Exception as exc:
                last_error = exc
                if attempt == 19:
                    break
        raise RuntimeError(f"Failed to connect to remote CDP at {endpoint}") from last_error

    async def _resolve_remote_cdp_endpoint(self, endpoint: str) -> str:
        """Rewrite container-local websocket URLs into Playwright-reachable URLs."""
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(f"{endpoint}/json/version")
                response.raise_for_status()
                websocket_url = response.json().get("webSocketDebuggerUrl")
        except Exception as exc:
            logger.debug("Remote CDP version probe failed; using HTTP endpoint", error=str(exc))
            return endpoint

        if not websocket_url:
            return endpoint

        parsed_ws = urlparse(websocket_url)
        parsed_endpoint = urlparse(endpoint)
        if parsed_ws.hostname in {"localhost", "127.0.0.1", "::1"} and parsed_endpoint.netloc:
            return urlunparse(parsed_ws._replace(netloc=parsed_endpoint.netloc))
        return websocket_url

    async def _connect_local_cdp(self) -> Browser:
        port = settings.browser_cdp_port
        profile_dir = settings.project_root / settings.browser_chrome_profile_dir
        profile_dir.mkdir(parents=True, exist_ok=True)

        self._chrome_proc = await self._ensure_chrome(port, profile_dir)

        last_error: Exception | None = None
        for attempt in range(20):
            await asyncio.sleep(1)
            try:
                browser = await self._playwright.chromium.connect_over_cdp(
                    f"http://127.0.0.1:{port}"
                )
                logger.info("CDP connected", port=port, profile=str(profile_dir))
                return browser
            except Exception as exc:
                last_error = exc
                if attempt == 19:
                    break
        raise RuntimeError(f"Failed to connect to Chrome CDP on port {port}") from last_error

    async def _ensure_chrome(self, port: int, profile_dir: Path):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(1)
        running = sock.connect_ex(("127.0.0.1", port)) == 0
        sock.close()
        if running:
            return None

        exe = settings.browser_chrome_exe
        if not os.path.isfile(exe):
            raise FileNotFoundError(f"Chrome not found at {exe}")

        proc = subprocess.Popen(
            [
                exe,
                f"--remote-debugging-port={port}",
                f"--user-data-dir={profile_dir}",
                "--start-maximized",
                "--no-first-run",
                "--no-default-browser-check",
                "--no-sandbox",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        logger.info("Chrome launched for CDP", exe=exe, port=port)
        return proc

    async def stop(self) -> None:
        await self._release_lock()

        if self._playwright:
            if self._remote_cdp:
                self._browser = None
            elif self._browser:
                with suppress(Exception):
                    await self._browser.close()
                self._browser = None

            with suppress(Exception):
                await self._playwright.stop()
            self._playwright = None

        logger.info(
            "Browser stopped",
            remote_cdp=self._remote_cdp,
            chrome_left_running=settings.browser_use_cdp,
        )
        self._remote_cdp = False

    def _lock_enabled(self) -> bool:
        return settings.browser_use_cdp and bool(settings.browser_cdp_url)

    async def _acquire_lock(self, timeout: int = BROWSER_LOCK_WAIT_SECONDS) -> bool:
        if not self._lock_enabled():
            return True

        self._lock_token = secrets.token_hex(16)
        self._lock_client = aioredis.from_url(settings.redis_url, decode_responses=True)

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            ok = await self._lock_client.set(
                BROWSER_LOCK_KEY,
                self._lock_token,
                nx=True,
                ex=BROWSER_LOCK_TTL_SECONDS,
            )
            if ok:
                self._lock_renew_task = asyncio.create_task(self._renew_lock())
                return True
            await asyncio.sleep(0.5)

        await self._close_lock_client()
        self._lock_token = None
        return False

    async def _renew_lock(self) -> None:
        while self._lock_token and self._lock_client:
            await asyncio.sleep(BROWSER_LOCK_RENEW_SECONDS)
            try:
                result = await self._lock_client.eval(
                    RENEW_LOCK_SCRIPT,
                    1,
                    BROWSER_LOCK_KEY,
                    self._lock_token,
                    BROWSER_LOCK_TTL_SECONDS,
                )
                if result != 1:
                    logger.warning("Browser lock renewal lost")
                    break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Browser lock renewal failed", error=str(exc))
                break

    async def _release_lock(self) -> None:
        if not self._lock_enabled() or not self._lock_token:
            return

        if self._lock_renew_task:
            self._lock_renew_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._lock_renew_task
            self._lock_renew_task = None

        try:
            if self._lock_client:
                await self._lock_client.eval(
                    RELEASE_LOCK_SCRIPT,
                    1,
                    BROWSER_LOCK_KEY,
                    self._lock_token,
                )
        finally:
            await self._close_lock_client()
            self._lock_token = None

    async def _close_lock_client(self) -> None:
        if self._lock_client:
            with suppress(Exception):
                await self._lock_client.aclose()
            self._lock_client = None

    @asynccontextmanager
    async def new_context(
        self, session: Optional[BrowserSession] = None
    ) -> AsyncIterator[BrowserContext]:
        if not self._browser:
            raise RuntimeError("BrowserManager.start() must be called before new_context()")

        if settings.browser_use_cdp:
            context = (
                self._browser.contexts[0]
                if self._browser.contexts
                else await self._browser.new_context(
                    viewport={
                        "width": settings.browser_viewport_width,
                        "height": settings.browser_viewport_height,
                    },
                    locale="zh-CN",
                    timezone_id="Asia/Shanghai",
                )
            )
            yield context
            return

        context_kwargs = {
            "viewport": {
                "width": settings.browser_viewport_width,
                "height": settings.browser_viewport_height,
            },
            "locale": "zh-CN",
            "timezone_id": "Asia/Shanghai",
        }

        async with self._session_lock:
            if session and session.storage_state_file.exists():
                context_kwargs["storage_state"] = session.load_storage_state()
                logger.info("Session restored", name=session.name)

        context = await self._browser.new_context(**context_kwargs)
        try:
            yield context
        finally:
            await context.close()

    @asynccontextmanager
    async def new_page(
        self, session: Optional[BrowserSession] = None, stealth: bool = True
    ) -> AsyncIterator[Page]:
        lock_acquired = await self._acquire_lock()
        if not lock_acquired:
            raise RuntimeError("Browser lock timeout; another task is using the browser")

        page: Optional[Page] = None
        close_page = False
        try:
            async with self.new_context(session) as context:
                if self._remote_cdp:
                    page = await context.new_page()
                    close_page = True
                elif settings.browser_use_cdp:
                    page = context.pages[0] if context.pages else await context.new_page()
                    close_page = False
                else:
                    page = await context.new_page()
                    close_page = True

                if stealth and Stealth is not None:
                    await Stealth().apply_stealth_async(page)

                try:
                    yield page
                finally:
                    if close_page and page:
                        with suppress(Exception):
                            await page.close()
        finally:
            await self._release_lock()

    async def save_session(self, page: Page, session: BrowserSession) -> None:
        async with self._session_lock:
            state = await page.context.storage_state()
            session.save_storage_state(state)


browser_manager = BrowserManager()
