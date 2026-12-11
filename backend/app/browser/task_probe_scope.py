"""Additional navigation scope for explicit manual task probes only."""

from urllib.parse import unquote, urlsplit

SCOPE_VERSION = "exact-public-document-v1"
EXCLUDED = frozenset(
    (
        "cart",
        "basket",
        "bag",
        "checkout",
        "account",
        "login",
        "log-in",
        "sign-in",
        "signin",
        "register",
        "order",
        "orders",
        "payment",
        "pay",
        "logout",
        "admin",
        "wp-admin",
        "wp-json",
        "add-to-cart",
        "wishlist",
        "remove",
        "delete",
        "unsubscribe",
    )
)


def exact_scope(url: str) -> dict[str, object]:
    """The service first checks membership in the site's existing scope.

    No query, fragment, credentials, redirects or host expansion. This is an
    extra scope restriction, not the existing public-destination validation.
    """
    if (
        not isinstance(url, str)
        or not 1 <= len(url) <= 2048
        or any(c.isspace() or not c.isprintable() or c in "?#@\\" for c in url)
    ):
        raise ValueError("Task probe requires an exact public HTTPS document")
    try:
        parts = urlsplit(url)
        path = unquote(parts.path or "/", errors="strict")
        segments = {s.lower().removesuffix(".html").removesuffix(".php") for s in path.split("/")}
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.port not in (None, 443)
            or any(c in path for c in "?#@\\%")
            or not path.isprintable()
            or any(s in (".", "..") for s in path.split("/"))
            or segments.intersection(EXCLUDED)
            or "%2f" in parts.path.lower()
        ):
            raise ValueError
    except (ValueError, UnicodeError):
        raise ValueError("Task probe requires a non-transaction public HTTPS document") from None
    return dict(
        allowed_host_patterns=[parts.hostname],
        follow_subdomains=False,
        included_path_prefixes=[parts.path or "/"],
        max_redirects=0,
        allow_private_networks=False,
    )


def verify_frozen(url: str, configuration: dict[str, object]) -> None:
    scope = exact_scope(url)
    if any(
        type(configuration.get(k)) is not type(v) or configuration.get(k) != v
        for k, v in scope.items()
    ):
        raise ValueError("Task probe does not have the frozen exact-document scope")
