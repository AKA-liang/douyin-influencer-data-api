"""Normalize the identifier forms accepted by both retained APIs."""

from __future__ import annotations

import re

import httpx

USER_URL_RE = re.compile(r"douyin\.com/user/([A-Za-z0-9_-]+)", re.IGNORECASE)
SHORT_URL_RE = re.compile(r"https?://v\.douyin\.com/[A-Za-z0-9_-]+/?", re.IGNORECASE)


def normalize_for_id(input_value: str) -> tuple[str, str, str, str]:
    """Return ``(raw, lookup_key, alias_type, alias_value)`` for strict lookup.

    No case folding or punctuation rewriting is performed: downstream identity
    checks compare the normalized lookup key exactly and case-sensitively.
    """
    raw = input_value.strip()

    short_url = _extract_short_url(raw)
    if short_url:
        resolved = _resolve_short_link(short_url)
        lookup_key = resolved or short_url
        return input_value, lookup_key, "short_link", lookup_key

    user_match = USER_URL_RE.search(raw)
    if user_match:
        lookup_key = user_match.group(1)
        alias_type = "short_id" if lookup_key.isdigit() else "sec_uid"
        return input_value, lookup_key, alias_type, lookup_key

    lookup_key = raw[1:].strip() if raw.startswith("@") else raw
    if lookup_key.isdigit():
        alias_type = "short_id"
    elif lookup_key.startswith("MS4wLjAB"):
        alias_type = "sec_uid"
    else:
        alias_type = "id"
    return input_value, lookup_key, alias_type, lookup_key


def _extract_short_url(value: str) -> str | None:
    match = SHORT_URL_RE.search(value)
    return match.group(0) if match else None


def _resolve_short_link(url: str) -> str | None:
    """Follow a Douyin short link and extract its exact profile identifier."""
    try:
        with httpx.Client(timeout=10.0, follow_redirects=True) as client:
            response = client.get(url)
            response.raise_for_status()
        match = USER_URL_RE.search(str(response.url))
        return match.group(1) if match else None
    except (httpx.HTTPError, ValueError):
        return None
