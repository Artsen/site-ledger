"""Bounded exclusion classifier for public assessment requests (no I/O).

Run this on the raw URL before normalization or query dropping. A permitted
URL is not proof that a server-side GET is free of side effects.
"""

import re
from urllib.parse import unquote, unquote_plus, urljoin, urlsplit

LEGACY_VERSION = "public-assessment-static-v1"
VERSION = "public-assessment-static-v2"
SUPPORTED_VERSIONS = (LEGACY_VERSION, VERSION)
_ACCOUNT = frozenset(
    [
        "account",
        "my-account",
        "myaccount",
        "login",
        "log-in",
        "signin",
        "sign-in",
        "logout",
        "log-out",
        "signout",
        "sign-out",
        "register",
        "signup",
        "sign-up",
        "lost-password",
        "reset-password",
        "password-reset",
    ]
)
_COMMERCE = frozenset(
    [
        "cart",
        "basket",
        "bag",
        "checkout",
        "order",
        "orders",
        "payment",
        "pay",
        "add-to-cart",
        "remove-from-cart",
        "wishlist",
    ]
)
_ACTION = frozenset(["admin", "wp-admin", "wp-json", "delete", "remove", "unsubscribe"])
_ACTION_KEYS = frozenset(
    [
        "action",
        "add-to-cart",
        "remove-from-cart",
        "remove-item",
        "undo-item",
        "apply-coupon",
        "remove-coupon",
        "wc-ajax",
        "wc-api",
        "logout",
        "unsubscribe",
        "delete",
    ]
)
_ACCOUNT_V2 = _ACCOUNT | {"wp-login", "wp-signup", "wp-activate"}
_ACTION_V2 = _ACTION | {"admin-ajax", "admin-post"}
_ACTION_KEYS_V2 = _ACTION_KEYS | {"rest-route", "wc-store-api"}
_BAD_PERCENT = re.compile(r"%(?![a-fA-F0-9]{2})")


def _segment(value: str) -> str:
    return (
        value.casefold()
        .replace("_", "-")
        .removesuffix(".php")
        .removesuffix(".html")
        .removesuffix(".htm")
    )


def _ambiguous(value: str) -> bool:
    return any(not c.isprintable() or c in "\\%" for c in value)


def _query_key(value: str, policy: str) -> str:
    if policy == VERSION:
        # PHP-like parsers normalize dots/spaces and bracketed array keys.
        # Match the base action key, not the value or arbitrary substrings.
        value = re.sub(r"[. ]", "-", value.strip().split("[", 1)[0].rstrip())
    return _segment(value.strip())


def exclusion(raw_url: str, base_url: str | None = None, *, policy: str = VERSION) -> str | None:
    """Return a fixed reason code; never return raw URL or query values."""
    if policy not in SUPPORTED_VERSIONS:
        raise ValueError("Unsupported public assessment policy")
    if (
        not isinstance(raw_url, str)
        or len(raw_url) > 8192
        or any(not c.isprintable() or c.isspace() or c == "\\" for c in raw_url)
    ):
        return "assessment_ambiguous_url"
    try:
        parts = urlsplit(urljoin(base_url, raw_url) if base_url else raw_url)
        if (
            parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.username is not None
        ):
            return "assessment_ambiguous_url"
        # Reading port also checks malformed ports.
        _ = parts.port
        if _BAD_PERCENT.search(parts.path):
            return "assessment_ambiguous_url"
        path = unquote(parts.path, errors="strict")
        if _ambiguous(path) or any(c in "?#" for c in path):
            return "assessment_ambiguous_url"
        segments = [_segment(s.split(";", 1)[0]) for s in path.split("/")]
        if any(s in (".", "..") for s in segments):
            return "assessment_ambiguous_url"
        if set(segments) & (_ACCOUNT_V2 if policy == VERSION else _ACCOUNT):
            return "assessment_account_path"
        if set(segments) & _COMMERCE:
            return "assessment_commerce_path"
        if set(segments) & (_ACTION_V2 if policy == VERSION else _ACTION):
            return "assessment_action_path"
        for part in re.split(r"[&;]", parts.query):
            key = part.partition("=")[0]
            if _BAD_PERCENT.search(key):
                return "assessment_ambiguous_url"
            decoded = unquote_plus(key, errors="strict")
            if _ambiguous(decoded) or any(c in "&;=#?" for c in decoded):
                return "assessment_ambiguous_url"
            if _query_key(decoded, policy) in (
                _ACTION_KEYS_V2 if policy == VERSION else _ACTION_KEYS
            ):
                return "assessment_action_query"
    except (ValueError, UnicodeError):
        return "assessment_ambiguous_url"
    return None
