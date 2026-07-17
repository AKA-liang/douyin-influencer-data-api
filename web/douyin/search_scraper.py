"""Douyin web search fallback scraper.

This scraper validates whether an input Douyin ID appears in Douyin's own
logged-in web search results. It intentionally returns only identity/profile
basics and never fabricates commerce data.
"""

from __future__ import annotations

import asyncio
import re
from contextlib import suppress
from datetime import datetime
from typing import Any
from urllib.parse import quote, urlparse

from playwright.async_api import Page, Response

from config.logging_config import logger
from config.settings import settings
from web.base_scraper import BaseScraper

DOUYIN_BASE = "https://www.douyin.com"
SEARCH_PATH = f"{DOUYIN_BASE}/search"
MAX_CANDIDATES = 10


class DouyinProfileSearchScraper(BaseScraper):
    def __init__(self):
        super().__init__(name="douyin_profile_search")
        self._network_candidates: list[dict[str, Any]] = []
        self._response_tasks: list[asyncio.Task] = []

    async def execute(self, page: Page | None, **kwargs: Any) -> dict[str, Any]:
        if page is None:
            raise RuntimeError("browser_unavailable: page is required")
        lookup_key = str(kwargs.get("lookup_key") or "").strip()
        if not lookup_key:
            return self._not_found("empty_lookup_key")
        return await self.execute_strict_by_id(page, lookup_key)

    async def _collect_search_candidates(
        self, page: Page, lookup_key: str
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        self._network_candidates = []
        self._response_tasks = []

        page.on("response", self._handle_response)

        try:
            await self._goto_search(page, lookup_key)
            await self._wait_for_search_result_or_challenge(page)

            if await self._detect_captcha(page):
                await self._save_debug_screenshot(page, "douyin_captcha")
                raise RuntimeError("captcha_required: Douyin captcha or verification detected")
            if await self._detect_not_logged_in(page):
                await self._save_debug_screenshot(page, "douyin_not_logged_in")
                raise RuntimeError("not_logged_in: Douyin web session is not logged in")

            await self._drain_response_tasks()
            dom_candidates = await self._extract_dom_candidates(page)
            dom_candidates = self._dedupe_candidates(dom_candidates)
            network_candidates = self._dedupe_candidates(self._network_candidates)
            candidates = dom_candidates or network_candidates
            return (
                [self._format_candidate(c, lookup_key) for c in candidates[:MAX_CANDIDATES]],
                {
                    "search_url": page.url,
                    "candidate_count": len(candidates),
                    "visible_candidate_count": len(dom_candidates),
                    "network_candidate_count": len(network_candidates),
                },
            )
        finally:
            with suppress(Exception):
                page.remove_listener("response", self._handle_response)

    async def execute_strict_by_id(self, page: Page, lookup_key: str) -> dict[str, Any]:
        """Only succeed when a returned identity field exactly matches the input."""
        candidates, raw_data = await self._collect_search_candidates(page, lookup_key)
        if not candidates:
            return self._not_found("douyin_search_no_candidates", raw_data=raw_data)

        exact_candidate = next(
            (
                candidate
                for candidate in candidates
                if self._candidate_matches_exact_id(candidate, lookup_key)
            ),
            None,
        )
        if exact_candidate is None:
            return self._not_found(
                "douyin_search_strict_id_mismatch",
                raw_data={
                    **raw_data,
                    "rejected_candidates": candidates,
                },
            )

        data = self._profile_data(lookup_key, exact_candidate, {})
        verification = self._verification_result(lookup_key, exact_candidate)
        data["verification"] = verification
        return {
            "status": "succeeded",
            "source": "douyin_search",
            "data": data,
            "candidates": None,
            "raw_data": {
                **raw_data,
                "strict_match": exact_candidate,
            },
            "resolved_as": "id",
            "resolution_path": "douyin_search_strict_id_hit",
            "error_code": None,
            "error_detail": None,
        }

    async def _goto_search(self, page: Page, lookup_key: str) -> None:
        encoded = quote(lookup_key, safe="")
        urls = [
            f"{SEARCH_PATH}/{encoded}?type=user",
            f"{SEARCH_PATH}/{encoded}?source=switch_tab&type=user",
        ]
        last_error: Exception | None = None
        for url in urls:
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=45_000)
                await self.random_delay(2500, 4500)
                with suppress(Exception):
                    await page.wait_for_load_state("networkidle", timeout=8000)
                return
            except Exception as exc:
                last_error = exc
                logger.info("Douyin search navigation failed", url=url, error=str(exc))
        raise RuntimeError(f"upstream_unreachable: Douyin search navigation failed: {last_error}")

    async def _wait_for_search_result_or_challenge(self, page: Page) -> None:
        with suppress(Exception):
            await page.wait_for_function(
                """() => {
                    const text = (document.body?.innerText || document.body?.textContent || '')
                        .replace(/\\s+/g, ' ');
                    const hasUserCard = /\\u6296\\u97f3\\u53f7[:\\uff1a]/.test(text);
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        const style = window.getComputedStyle(el);
                        return rect.width > 20
                            && rect.height > 20
                            && style.display !== 'none'
                            && style.visibility !== 'hidden'
                            && style.opacity !== '0';
                    };
                    const hasCaptcha = Array.from(document.querySelectorAll(
                        '[id*="captcha" i], [class*="captcha" i], [class*="secsdk-captcha" i], '
                        + '[id*="captcha_container" i], iframe[src*="captcha" i], iframe[src*="verify" i]'
                    )).some(visible);
                    return hasUserCard || hasCaptcha;
                }""",
                timeout=12_000,
            )

    def _handle_response(self, response: Response) -> None:
        url = response.url.lower()
        if not any(token in url for token in ("search", "aweme", "user", "douyin")):
            return
        self._response_tasks.append(asyncio.create_task(self._capture_response_candidates(response)))

    async def _capture_response_candidates(self, response: Response) -> None:
        try:
            content_type = (response.headers.get("content-type") or "").lower()
            if "json" not in content_type and "application/octet-stream" not in content_type:
                return
            payload = await response.json()
        except Exception:
            return

        candidates = self._extract_candidates_from_payload(payload)
        if candidates:
            self._network_candidates.extend(candidates)

    async def _drain_response_tasks(self) -> None:
        if not self._response_tasks:
            return
        tasks = list(self._response_tasks)
        self._response_tasks.clear()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _extract_dom_candidates(self, page: Page) -> list[dict[str, Any]]:
        try:
            items = await page.evaluate(
                """() => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        const style = window.getComputedStyle(el);
                        return rect.width > 20 && rect.height > 20
                            && style.display !== 'none'
                            && style.visibility !== 'hidden'
                            && style.opacity !== '0';
                    };
                    const textOf = (el) => (el.innerText || el.textContent || '')
                        .replace(/\\s+/g, ' ')
                        .trim();
                    const extractDisplayDouyinId = (card) => {
                        const idNode = Array.from(card.querySelectorAll('span, div, p'))
                            .find((el) => /^\\u6296\\u97f3\\u53f7[:\\uff1a]/.test(textOf(el)) && textOf(el).length < 160);
                        if (!idNode) {
                            const match = textOf(card).match(/\\u6296\\u97f3\\u53f7[:\\uff1a]\\s*(@?[A-Za-z0-9._-]{3,80})/);
                            return match ? match[1].replace(/^@/, '') : '';
                        }
                        const nested = Array.from(idNode.querySelectorAll('span'))
                            .map(textOf)
                            .find((text) => /^@?[A-Za-z0-9._-]{3,80}$/.test(text));
                        if (nested) {
                            return nested.replace(/^@/, '');
                        }
                        return textOf(idNode)
                            .replace(/^\\u6296\\u97f3\\u53f7[:\\uff1a]\\s*/, '')
                            .replace(/(?:\\d+(?:\\.\\d+)?(?:\\u4e07|\\u4ebf|w|W)?)(?:\\u83b7\\u8d5e|\\u7c89\\u4e1d).*$/, '')
                            .trim()
                            .replace(/^@/, '');
                    };
                    const idRegex = /\\u6296\\u97f3\\u53f7[:\\uff1a]\\s*(@?[A-Za-z0-9._-]{3,80})/;
                    const cardNodes = Array.from(document.querySelectorAll('div, li, article'))
                        .filter(visible)
                        .filter((el) => {
                            const text = textOf(el);
                            return idRegex.test(text)
                                && text.length >= 12
                                && text.length <= 900
                                && (el.querySelector('img') || el.querySelector('button'));
                        });
                    const leafCards = cardNodes.filter((el) => {
                        return !cardNodes.some((other) => {
                            if (other === el || !el.contains(other)) {
                                return false;
                            }
                            return textOf(other).length < textOf(el).length;
                        });
                    });
                    const anchors = Array.from(document.querySelectorAll('a[href*="/user/"]'))
                        .filter(visible)
                        .map((a) => {
                            let node = a;
                            for (let i = 0; i < 6 && node; i += 1, node = node.parentElement) {
                                if (leafCards.includes(node)) {
                                    return { href: a.href || '', anchor: a, card: node };
                                }
                            }
                            return null;
                        })
                        .filter(Boolean);
                    const seen = new Set();
                    return [...leafCards.map((card) => ({ href: '', anchor: card, card })), ...anchors]
                        .map((item) => {
                            const idMatch = textOf(item.card).match(idRegex);
                            const key = idMatch ? idMatch[1] : (item.href || textOf(item.card).slice(0, 200));
                            if (!key || seen.has(key)) {
                                return null;
                            }
                            seen.add(key);
                            return item;
                        })
                        .filter(Boolean)
                        .slice(0, 60)
                        .map((item) => {
                        const a = item.anchor;
                        const card = item.card;
                        const img = card.querySelector('img') || a.querySelector('img');
                        return {
                            href: item.href || '',
                            anchor_text: textOf(a).slice(0, 500),
                            text: textOf(card).slice(0, 1500),
                            display_douyin_id: extractDisplayDouyinId(card),
                            avatar_url: img ? (img.currentSrc || img.src || '') : '',
                            position: Array.from(document.body.querySelectorAll('*')).indexOf(card)
                        };
                    });
                }"""
            )
        except Exception as exc:
            logger.info("Douyin DOM candidate extraction failed", error=str(exc))
            return []

        candidates = []
        for item in items or []:
            if isinstance(item, dict):
                candidate = self._candidate_from_dom_item(item)
                if candidate:
                    candidates.append(candidate)
        return candidates

    async def _extract_profile(self, page: Page, candidate: dict[str, Any]) -> dict[str, Any]:
        profile_url = candidate.get("profile_url")
        if profile_url:
            try:
                await page.goto(profile_url, wait_until="domcontentloaded", timeout=45_000)
                await self.random_delay(2500, 4500)
                with suppress(Exception):
                    await page.wait_for_load_state("networkidle", timeout=8000)
                if await self._detect_captcha(page):
                    await self._save_debug_screenshot(page, "douyin_captcha")
                    raise RuntimeError("captcha_required: Douyin captcha or verification detected")
                if await self._detect_not_logged_in(page):
                    await self._save_debug_screenshot(page, "douyin_not_logged_in")
                    raise RuntimeError("not_logged_in: Douyin web session is not logged in")
            except RuntimeError:
                raise
            except Exception as exc:
                logger.info("Douyin profile navigation failed; using search card", error=str(exc))

        try:
            payload = await page.evaluate(
                """() => {
                    const meta = (name) => {
                        const el = document.querySelector(`meta[property="${name}"], meta[name="${name}"]`);
                        return el ? el.getAttribute('content') || '' : '';
                    };
                    const img = document.querySelector('img[src*="avatar"], img[class*="avatar"], img');
                    return {
                        url: location.href,
                        title: document.title || '',
                        description: meta('description') || meta('og:description'),
                        og_title: meta('og:title'),
                        text: (document.body?.innerText || '').replace(/\\s+/g, ' ').slice(0, 4000),
                        avatar_url: img ? (img.currentSrc || img.src || '') : ''
                    };
                }"""
            )
        except Exception:
            payload = {}
        return payload if isinstance(payload, dict) else {}

    async def _detect_not_logged_in(self, page: Page) -> bool:
        url = page.url.lower()
        if any(token in url for token in ("login", "passport", "sso")):
            return True
        text = ""
        try:
            text = await page.locator("body").inner_text(timeout=3000)
        except Exception:
            return False
        compact = re.sub(r"\s+", "", text)
        strong_indicators = ("登录后即可搜索更多精彩视频", "一键登录", "登录其他账号")
        if any(indicator in compact for indicator in strong_indicators):
            return True
        indicators = ("扫码登录", "请登录", "验证码登录", "密码登录")
        return any(indicator in compact for indicator in indicators)

    async def _detect_captcha(self, page: Page) -> bool:
        try:
            return bool(
                await page.evaluate(
                    """() => {
                        const visible = (el) => {
                            const rect = el.getBoundingClientRect();
                            const style = window.getComputedStyle(el);
                            return rect.width > 20
                                && rect.height > 20
                                && style.display !== 'none'
                                && style.visibility !== 'hidden'
                                && style.opacity !== '0';
                        };

                        const captchaNodes = Array.from(document.querySelectorAll(
                            '[id*="captcha" i], [class*="captcha" i], [class*="secsdk-captcha" i], '
                            + '[id*="captcha_container" i], iframe[src*="captcha" i], iframe[src*="verify" i]'
                        ));
                        if (captchaNodes.some(visible)) {
                            return true;
                        }

                        const modalNodes = Array.from(document.querySelectorAll(
                            '[role="dialog"], [aria-modal="true"], [class*="modal" i], [class*="dialog" i], '
                            + '[class*="verify" i], [class*="captcha" i]'
                        )).filter(visible);
                        const captchaText = /(\\u9a8c\\u8bc1\\u7801|\\u5b89\\u5168\\u9a8c\\u8bc1|\\u62d6\\u52a8\\u6ed1\\u5757|\\u6ed1\\u5757|\\u9a8c\\u8bc1\\u8eab\\u4efd)/;
                        return modalNodes.some((el) => captchaText.test(el.innerText || el.textContent || ''));
                    }"""
                )
            )
        except Exception:
            return False

    async def _save_debug_screenshot(self, page: Page, prefix: str) -> None:
        try:
            settings.screenshot_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = settings.screenshot_dir / f"{prefix}_{timestamp}.png"
            await page.screenshot(path=str(path), full_page=True)
            logger.warning("Douyin debug screenshot saved", path=str(path), prefix=prefix)
        except Exception as exc:
            logger.warning("Could not save Douyin debug screenshot", error=str(exc), prefix=prefix)

    def _extract_candidates_from_payload(self, payload: Any) -> list[dict[str, Any]]:
        candidates: list[dict[str, Any]] = []

        def walk(value: Any) -> None:
            if isinstance(value, list):
                for item in value:
                    walk(item)
                return
            if not isinstance(value, dict):
                return

            for key in ("user", "author", "user_info", "author_info"):
                nested = value.get(key)
                if isinstance(nested, dict):
                    candidate = self._candidate_from_api_obj(nested)
                    if candidate:
                        candidates.append(candidate)

            candidate = self._candidate_from_api_obj(value)
            if candidate:
                candidates.append(candidate)

            for child in value.values():
                if isinstance(child, (dict, list)):
                    walk(child)

        walk(payload)
        return candidates

    def _candidate_from_api_obj(self, obj: dict[str, Any]) -> dict[str, Any] | None:
        nickname = self._first_text(obj.get("nickname"), obj.get("name"), obj.get("author_name"))
        unique_id = self._first_text(obj.get("unique_id"), obj.get("display_id"), obj.get("douyin_id"))
        short_id = self._first_text(obj.get("short_id"))
        sec_uid = self._first_text(obj.get("sec_uid"), obj.get("secUid"))
        uid = self._first_text(obj.get("uid"), obj.get("user_id"), obj.get("id"))

        if not any((unique_id, short_id, sec_uid)):
            return None
        user_signals = (
            nickname,
            obj.get("avatar_thumb"),
            obj.get("avatar_medium"),
            obj.get("avatar_url"),
            obj.get("signature"),
            obj.get("follower_count"),
            obj.get("fans_count"),
            obj.get("aweme_count"),
            obj.get("video_count"),
            obj.get("enterprise_verify_reason"),
        )
        if not any(value is not None and value != "" for value in user_signals):
            return None

        avatar_url = self._avatar_from_value(obj.get("avatar_thumb") or obj.get("avatar_medium") or obj.get("avatar_url"))
        profile_url = f"{DOUYIN_BASE}/user/{sec_uid}" if sec_uid else None
        canonical_id = self._first_text(unique_id, short_id, sec_uid)
        return {
            "candidate_id": sec_uid or unique_id or short_id or uid,
            "nickname": nickname,
            "avatar_url": avatar_url,
            "canonical_douyin_id": canonical_id,
            "douyin_id": canonical_id,
            "unique_id": unique_id,
            "short_id": short_id,
            "sec_uid": sec_uid,
            "profile_url": profile_url,
            "fans_count": self._as_int(obj.get("follower_count") or obj.get("fans_count")),
            "following_count": self._as_int(obj.get("following_count")),
            "total_likes_received": self._as_int(obj.get("total_favorited") or obj.get("total_likes")),
            "total_videos": self._as_int(obj.get("aweme_count") or obj.get("video_count")),
            "bio": self._first_text(obj.get("signature"), obj.get("desc"), obj.get("bio")),
            "verified": self._to_bool(obj.get("enterprise_verify_reason") or obj.get("is_star") or obj.get("is_verified")),
            "raw_source": "network",
        }

    def _candidate_from_dom_item(self, item: dict[str, Any]) -> dict[str, Any] | None:
        href = self._clean_text(item.get("href"))
        text = self._clean_text(item.get("text")) or self._clean_text(item.get("anchor_text"))
        if not href and not text:
            return None

        sec_uid = self._sec_uid_from_url(href)
        unique_id = self._clean_text(item.get("display_douyin_id")) or self._extract_douyin_id_from_text(text)
        nickname = self._nickname_from_text(text, item.get("anchor_text"))
        fans_count = self._metric_from_text(text, ("粉丝", "fans", "Fans"))
        canonical_id = self._first_text(unique_id, sec_uid)
        return {
            "candidate_id": sec_uid or unique_id or href,
            "nickname": nickname,
            "avatar_url": self._clean_text(item.get("avatar_url")),
            "canonical_douyin_id": canonical_id,
            "douyin_id": canonical_id,
            "unique_id": unique_id,
            "short_id": unique_id if unique_id and unique_id.isdigit() else None,
            "sec_uid": sec_uid,
            "profile_url": href or (f"{DOUYIN_BASE}/user/{sec_uid}" if sec_uid else None),
            "fans_count": fans_count,
            "bio": self._bio_from_text(text),
            "raw_text": text[:800] if text else None,
            "raw_source": "dom",
        }

    def _profile_data(
        self,
        lookup_key: str,
        candidate: dict[str, Any],
        profile: dict[str, Any],
    ) -> dict[str, Any]:
        profile_text = self._clean_text(profile.get("text"))
        profile_id = self._extract_douyin_id_from_text(profile_text or "")
        canonical_id = self._first_text(
            candidate.get("unique_id"),
            candidate.get("short_id"),
            candidate.get("canonical_douyin_id"),
            profile_id,
            lookup_key,
        )
        nickname = self._first_text(
            candidate.get("nickname"),
            self._nickname_from_text(profile_text or "", profile.get("og_title") or profile.get("title")),
        )
        return {
            "canonical_douyin_id": canonical_id,
            "douyin_id": canonical_id,
            "nickname": nickname,
            "avatar_url": self._first_text(candidate.get("avatar_url"), profile.get("avatar_url")),
            "bio": self._first_text(candidate.get("bio"), self._bio_from_text(profile_text or "")),
            "fans_count": self._first_int(
                candidate.get("fans_count"),
                self._metric_from_text(profile_text or "", ("粉丝", "fans", "Fans")),
            ),
            "following_count": self._first_int(
                candidate.get("following_count"),
                self._metric_from_text(profile_text or "", ("关注", "following", "Following")),
            ),
            "total_likes_received": self._first_int(
                candidate.get("total_likes_received"),
                self._metric_from_text(profile_text or "", ("获赞", "喜欢", "likes", "Likes")),
            ),
            "total_videos": self._first_int(
                candidate.get("total_videos"),
                self._metric_from_text(profile_text or "", ("作品", "视频", "videos", "Videos")),
            ),
            "verified": self._first_value(candidate.get("verified"), self._text_has_verified(profile_text or "")),
            "profile_url": self._first_text(profile.get("url"), candidate.get("profile_url")),
            "sales_volume_text": None,
            "_meta": {
                "provider": "douyin_web_search",
                "selection_policy": "first_visible_user_result",
                "verification_policy": "strict_case_sensitive_symbol",
                "source_confidence": 0.7 if candidate.get("raw_source") == "dom" else 0.55,
            },
        }

    def _verification_result(self, lookup_key: str, candidate: dict[str, Any]) -> dict[str, Any]:
        input_id = self._exact_lookup(lookup_key)
        candidate_id = self._first_text(
            candidate.get("unique_id"),
            candidate.get("short_id"),
            candidate.get("sec_uid"),
            candidate.get("canonical_douyin_id"),
            candidate.get("douyin_id"),
        )
        candidate_exact = self._exact_lookup(candidate_id)
        checked_values = {
            field: self._clean_text(candidate.get(field))
            for field in (
                "unique_id",
                "short_id",
                "sec_uid",
                "canonical_douyin_id",
                "douyin_id",
            )
            if self._clean_text(candidate.get(field))
        }
        is_exact_match = any(
            self._exact_lookup(value) == input_id for value in checked_values.values()
        )
        return {
            "result": "correct" if is_exact_match else "error",
            "is_exact_match": is_exact_match,
            "input_douyin_id": input_id,
            "returned_douyin_id": candidate_exact,
            "checked_fields": checked_values,
            "match_policy": "strict_case_sensitive_symbol",
            "message": (
                "first_result_douyin_id_matches_input"
                if is_exact_match
                else "first_result_douyin_id_does_not_match_input"
            ),
        }

    def _format_candidate(self, item: dict[str, Any], lookup_key: str) -> dict[str, Any]:
        lookup_norm = self._norm_lookup(lookup_key)
        nickname_norm = self._norm_lookup(item.get("nickname"))
        score = 100 if self._candidate_matches_exact_id(item, lookup_key) else 0
        if lookup_norm and nickname_norm and (
            lookup_norm == nickname_norm
            or lookup_norm in nickname_norm
            or nickname_norm in lookup_norm
        ):
            score += 30
        return {
            "candidate_id": self._clean_text(item.get("candidate_id")),
            "nickname": self._clean_text(item.get("nickname")),
            "avatar_url": self._clean_text(item.get("avatar_url")),
            "canonical_douyin_id": self._clean_text(item.get("canonical_douyin_id")),
            "fans_count": self._first_int(item.get("fans_count")),
            "bio": self._clean_text(item.get("bio")),
            "category_tags": [],
            "score": score,
            "profile_url": self._clean_text(item.get("profile_url")),
            "unique_id": self._clean_text(item.get("unique_id")),
            "short_id": self._clean_text(item.get("short_id")),
            "sec_uid": self._clean_text(item.get("sec_uid")),
        }

    def _candidate_matches_id(self, item: dict[str, Any], target: str) -> bool:
        if not target:
            return False
        for field in ("unique_id", "short_id", "sec_uid", "canonical_douyin_id", "douyin_id"):
            if self._norm_lookup(item.get(field)) == target:
                return True
        return False

    def _candidate_matches_exact_id(self, item: dict[str, Any], lookup_key: str) -> bool:
        target = self._exact_lookup(lookup_key)
        if not target:
            return False
        for field in (
            "unique_id",
            "short_id",
            "sec_uid",
            "canonical_douyin_id",
            "douyin_id",
        ):
            if self._exact_lookup(item.get(field)) == target:
                return True
        return False

    def _dedupe_candidates(self, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        result: list[dict[str, Any]] = []
        for item in candidates:
            key = self._first_text(item.get("sec_uid"), item.get("unique_id"), item.get("short_id"), item.get("candidate_id"))
            if not key:
                continue
            norm = self._norm_lookup(key)
            if norm in seen:
                continue
            seen.add(norm)
            result.append(item)
        return result

    def _not_found(
        self,
        detail: str,
        raw_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "status": "not_found",
            "source": "douyin_search",
            "data": None,
            "candidates": None,
            "raw_data": raw_data or {},
            "resolved_as": None,
            "resolution_path": "douyin_search_not_found",
            "error_code": "not_found",
            "error_detail": detail,
        }

    @staticmethod
    def _sec_uid_from_url(url: str | None) -> str | None:
        if not url:
            return None
        try:
            path = urlparse(url).path
        except Exception:
            return None
        match = re.search(r"/user/([^/?#]+)", path)
        return match.group(1) if match else None

    @staticmethod
    def _extract_douyin_id_from_text(text: str) -> str | None:
        if not text:
            return None
        patterns = [
            r"抖音号[:：\s]*(@?[A-Za-z0-9._-]{3,80})",
            r"Douyin\s*ID[:：\s]*(@?[A-Za-z0-9._-]{3,80})",
            r"ID[:：\s]*(@?[A-Za-z0-9._-]{3,80})",
        ]
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                return DouyinProfileSearchScraper._clean_douyin_id_token(match.group(1))
        return None

    @staticmethod
    def _clean_douyin_id_token(value: str | None) -> str | None:
        if not value:
            return None
        token = value.strip().lstrip("@")
        token = re.sub(r"(?:\d+(?:\.\d+)?(?:万|亿|w|W)?)(?:获赞|粉丝).*$", "", token)
        token = token.strip()
        return token or None

    def _nickname_from_text(self, text: str, fallback: Any = None) -> str | None:
        fallback_text = self._clean_text(fallback)
        if fallback_text:
            fallback_text = re.sub(r"[-_]?抖音.*$", "", fallback_text).strip()
            fallback_text = fallback_text.replace("关注", " ")
            fallback_text = self._clean_text(fallback_text)
            if fallback_text:
                return fallback_text.split()[0][:100]
        compact_text = self._clean_text(text) or ""
        if "抖音号" in compact_text:
            prefix = re.split(r"抖音号[:：]", compact_text, maxsplit=1)[0]
            prefix = prefix.replace("关注", " ")
            prefix = re.sub(r"(认证徽章|店铺账号|私密账号|商家认证账号|优质[^ ]*创作者)", " ", prefix)
            prefix = self._clean_text(prefix)
            if prefix:
                parts = [part for part in re.split(r"\s+", prefix) if part and part not in {"关注"}]
                if parts:
                    return parts[0][:100]
        for part in re.split(r"[\n|｜]", text or ""):
            part = self._clean_text(part)
            if not part:
                continue
            if any(token in part for token in ("抖音号", "粉丝", "关注", "获赞", "作品", "登录")):
                continue
            return part[:100]
        return None

    def _bio_from_text(self, text: str) -> str | None:
        if not text:
            return None
        match = re.search(r"(?:简介|签名)[:：\s]*([^。；;\n]{2,200})", text)
        if match:
            return self._clean_text(match.group(1))
        return None

    def _metric_from_text(self, text: str, labels: tuple[str, ...]) -> int | None:
        if not text:
            return None
        for label in labels:
            patterns = [
                rf"([\d,.]+(?:万|亿|w|W)?)\s*{re.escape(label)}",
                rf"{re.escape(label)}\s*([\d,.]+(?:万|亿|w|W)?)",
            ]
            for pattern in patterns:
                match = re.search(pattern, text, re.IGNORECASE)
                if match:
                    value = self._parse_number(match.group(1))
                    if value is not None:
                        return value
        return None

    @staticmethod
    def _text_has_verified(text: str) -> bool | None:
        if not text:
            return None
        if any(token in text for token in ("已认证", "企业认证", "个人认证", "官方认证")):
            return True
        return None

    @staticmethod
    def _parse_number(text: str | None) -> int | None:
        if not text:
            return None
        cleaned = text.replace(",", "").strip()
        match = re.search(r"\d+(?:\.\d+)?", cleaned)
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

    def _as_int(self, value: Any) -> int | None:
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            return int(value)
        if isinstance(value, str):
            return self._parse_number(value)
        return None

    def _avatar_from_value(self, value: Any) -> str | None:
        if isinstance(value, str):
            return self._clean_text(value)
        if isinstance(value, dict):
            urls = value.get("url_list") or value.get("urls")
            if isinstance(urls, list) and urls:
                return self._clean_text(urls[0])
            return self._clean_text(value.get("uri") or value.get("url"))
        return None

    @staticmethod
    def _to_bool(value: Any) -> bool | None:
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            return bool(value.strip())
        return None

    @staticmethod
    def _clean_text(value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @classmethod
    def _first_text(cls, *values: Any) -> str | None:
        for value in values:
            text = cls._clean_text(value)
            if text and text != "0":
                return text
        return None

    @staticmethod
    def _first_value(*values: Any) -> Any:
        for value in values:
            if value is not None:
                return value
        return None

    def _first_int(self, *values: Any) -> int | None:
        for value in values:
            converted = self._as_int(value)
            if converted is not None:
                return converted
        return None

    @staticmethod
    def _norm_lookup(value: Any) -> str:
        return str(value or "").strip().lstrip("@").lower()

    @staticmethod
    def _exact_lookup(value: Any) -> str:
        return str(value or "").strip().lstrip("@")
