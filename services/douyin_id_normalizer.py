"""Douyin ID normalization — extract and classify user input.

Concepts:
- input_value: user's raw input, preserved exactly for audit
- lookup_key:  value to type into the Chanmama search box
- alias_type:  classification: sec_uid / short_id / short_link / search_term
- alias_value: normalized form used for lookup_aliases and daily_lookup_results
"""

from __future__ import annotations

import re

import httpx


def normalize(input_value: str) -> tuple[str, str, str, str]:
    """Normalize a user-provided Douyin identifier.

    Returns (input_value, lookup_key, alias_type, alias_value).
    """
    raw = input_value.strip()

    # Short link — follow redirect to get the real identifier
    if "v.douyin.com" in raw:
        resolved = _resolve_short_link(raw)
        if resolved:
            return (input_value, resolved, "short_link", resolved)
        # Can't resolve — use link as-is as lookup_key
        return (input_value, raw, "short_link", raw)

    # Full Douyin user URL — extract sec_uid or short_id
    if "douyin.com/user/" in raw:
        match = re.search(r"douyin\.com/user/([A-Za-z0-9_-]+)", raw)
        if match:
            uid = match.group(1)
            is_numeric = uid.isdigit()
            return (input_value, uid, "short_id" if is_numeric else "sec_uid", uid)

    # @nickname style
    if raw.startswith("@"):
        name = raw[1:].strip()
        if name.isdigit():
            return (input_value, name, "short_id", name)
        if _looks_like_custom_douyin_id(name):
            return (input_value, name, "id", name)
        return (input_value, name, "search_term", name)

    # Pure digits — short_id
    if raw.isdigit():
        return (input_value, raw, "short_id", raw)

    # Looks like sec_uid (alphanumeric, often mixed)
    if re.match(r"^[A-Za-z0-9_-]{10,}$", raw):
        return (input_value, raw, "sec_uid", raw)

    if _looks_like_custom_douyin_id(raw):
        return (input_value, raw, "id", raw)

    # Everything else — treat as search term / nickname
    return (input_value, raw, "search_term", raw)


def normalize_for_id(input_value: str) -> tuple[str, str, str, str]:
    """Normalize input for strict ID lookup."""
    original, lookup_key, alias_type, alias_value = normalize(input_value)
    if alias_type == "search_term":
        raw = input_value.strip().lstrip("@").strip()
        return (original, raw, "id", raw)
    return (original, lookup_key, alias_type, alias_value)


def normalize_for_nickname(input_value: str) -> tuple[str, str, str, str]:
    """Normalize input for nickname/search-term lookup."""
    raw = input_value.strip().lstrip("@").strip()
    return (input_value, raw, "search_term", raw)


def is_id_like(alias_type: str, alias_value: str) -> bool:
    """Return true when an input should first be attempted as a direct ID."""
    if alias_type in {"sec_uid", "short_id", "short_link", "id"}:
        return True
    return _looks_like_custom_douyin_id(alias_value or "") or bool(
        re.match(r"^[A-Za-z0-9_-]{6,}$", alias_value or "")
    )


def _looks_like_custom_douyin_id(value: str) -> bool:
    """Return true for ASCII custom handles that should be tried as IDs first."""
    text = (value or "").strip()
    if len(text) < 3 or len(text) > 80:
        return False
    if not re.fullmatch(r"[A-Za-z0-9._-]+", text):
        return False
    return bool(re.search(r"[0-9._-]", text))


def _resolve_short_link(url: str) -> str | None:
    """Follow a v.douyin.com short link to get the real douyin.com/user/xxx URL.

    Returns the extracted identifier or None.
    """
    try:
        client = httpx.Client(timeout=10, follow_redirects=True)
        response = client.get(url)
        final_url = str(response.url)
        if "douyin.com/user/" in final_url:
            match = re.search(r"douyin\.com/user/([A-Za-z0-9_-]+)", final_url)
            if match:
                return match.group(1)
        return None
    except Exception:
        return None
