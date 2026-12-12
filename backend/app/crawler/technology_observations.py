"""Bounded passive technology clues from retained HTML and browser asset rows.

No acquisition or installation inference. Atlas's validated marker vocabulary is
reused here; the old Atlas reader remains a compatibility fallback until the
shared projection is validated on actual retained observations.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qsl, urljoin, urlsplit

VERSION = "technology-observations-v1"
CATALOG_VERSION = "artsen-wordpress-seed-v1"
MAX_HTML = 2_000_000
MAX_TAGS = 25_000
MAX_ROWS = 1_000
MAX_CLUES = 512
MAX_COMPONENTS = 64
SLUG = r"[A-Za-z0-9][A-Za-z0-9-]{0,79}"
VERSION_HINT = r"[0-9]{1,8}(?:\.[0-9]{1,8}){0,3}"
PATH = re.compile(rf"/(?:[A-Za-z0-9._-]+/)*wp-content/(plugins|themes|mu-plugins)/({SLUG})/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+")
BUNDLE = re.compile(r"/(?:[A-Za-z0-9._-]+/)*wp-content/litespeed/(?:css|js|cssjs)/[A-Za-z0-9._-]+\.(?:css|js)")
EXTENSIONS = {
    "script": {"js", "mjs"}, "stylesheet": {"css"},
    "image": {"png", "jpg", "jpeg", "gif", "webp", "avif", "svg", "ico"},
    "font": {"woff", "woff2", "ttf", "otf"},
}
INERT = {"template", "noscript", "script", "style", "iframe", "svg", "object", "textarea", "select", "xmp", "noembed", "noframes", "plaintext"}
SCRIPT_TYPES = {"", "module", "text/javascript", "application/javascript", "text/ecmascript", "application/ecmascript"}
GENERATORS = (
    ("platform/wordpress", re.compile(rf"WordPress(?: ({VERSION_HINT}))?", re.I)),
    ("plugins/woocommerce", re.compile(rf"WooCommerce(?: ({VERSION_HINT}))?", re.I)),
    ("plugins/google-site-kit", re.compile(rf"Site Kit by Google(?: ({VERSION_HINT}))?", re.I)),
    ("product/divi", re.compile(rf"Divi(?: (?:v\.?)?({VERSION_HINT}))?", re.I)),
)
# Existing Atlas product references (review dates retained); the two added
# sources were inspected on 2026-12-12. Identity is not installation proof.
DIRECTORY = {
    "plugins/woocommerce": ("WooCommerce", "Commerce"),
    "plugins/elementor": ("Elementor", "Page builder"),
    "plugins/contact-form-7": ("Contact Form 7", "Forms"),
    "plugins/wordpress-seo": ("Yoast SEO", "SEO"),
    "plugins/advanced-custom-fields": ("Advanced Custom Fields", "Structured content"),
    "plugins/wpforms-lite": ("WPForms", "Forms"),
    "plugins/wp-mail-smtp": ("WP Mail SMTP", "Email delivery"),
    "plugins/seo-by-rank-math": ("Rank Math SEO", "SEO"),
    "plugins/redirection": ("Redirection", "Redirect management"),
    "plugins/litespeed-cache": ("LiteSpeed Cache", "Caching and optimization"),
    "plugins/wordfence": ("Wordfence Security", "Security"),
    "plugins/beaver-builder-lite-version": ("Beaver Builder", "Page builder"),
    "themes/astra": ("Astra", "Theme"),
    "themes/storefront": ("Storefront", "Theme"),
    "themes/hello-elementor": ("Hello Elementor", "Theme"),
    "plugins/google-site-kit": ("Site Kit by Google", "Analytics and search integration"),
}
PUBLISHERS = {
    "platform/wordpress": ("WordPress", "CMS", "https://wordpress.org/about/"),
    "themes/Divi": ("Divi Theme", "Theme / page builder", "https://help.elegantthemes.com/en/articles/2326275-what-s-the-difference-between-the-divi-theme-and-the-divi-builder-plugin"),
    "plugins/gravityforms": ("Gravity Forms", "Forms", "https://docs.gravityforms.com/how-to-install-gravity-forms/"),
    "plugins/business-reviews-bundle": ("Business Reviews Bundle", "Review display", "https://richplugins.com/business-reviews-bundle-wordpress-plugin"),
    "signal/litespeed": ("LiteSpeed optimization output", "Generated asset family", "https://docs.litespeedtech.com/lscache/lscwp/ts-optimize/"),
}


def catalog(key: str) -> dict[str, Any]:
    if key in DIRECTORY:
        name, category = DIRECTORY[key]
        return dict(name=name, category=category, state="directory_identity_matched",
                    source=f"https://wordpress.org/{key}/",
                    checked_on="2026-12-12" if key.endswith("/google-site-kit") else "2026-12-11")
    if key in PUBLISHERS:
        name, category, source = PUBLISHERS[key]
        return dict(name=name, category=category,
                    state="asset_family_reference" if key.startswith("signal/") else "publisher_identity_matched",
                    source=source, checked_on="2026-12-12")
    return dict(name=key.split("/", 1)[1], category=None, state="unresolved_candidate", source=None)


def _origin(url: str) -> tuple[str, str | None, int]:
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username is not None:
        raise ValueError("Invalid observation origin")
    return p.scheme, p.hostname, p.port or (443 if p.scheme == "https" else 80)


def _asset(raw: str, doc: str, kind: str, *, relative: bool, cache_hint: bool) -> tuple[str, str, str | None] | None:
    """Return only structural identity, path hash, bounded cache hint (never raw query)."""
    if not isinstance(raw, str) or not 1 <= len(raw) <= 4096 or any(c.isspace() or not c.isprintable() or c in "@\\" for c in raw):
        return None
    try:
        original = urlsplit(raw)
        if (not relative and not original.scheme) or any(p in (".", "..") for p in original.path.split("/")):
            return None
        url = urljoin(doc, raw) if relative else raw
        p = urlsplit(url)
        if _origin(url) != _origin(doc) or p.path.count("/wp-content/") != 1:
            return None
        if p.path.rsplit(".", 1)[-1].lower() not in EXTENSIONS.get(kind, set()):
            return None
        match = PATH.fullmatch(p.path)
        key = "/".join(match.groups()) if match else "signal/litespeed" if BUNDLE.fullmatch(p.path) else None
        if key is None:
            return None
        versions = [v for k,v in parse_qsl(p.query, keep_blank_values=True, max_num_fields=64) if k == "ver"] if cache_hint else []
        version = versions[0] if len(versions) == 1 and re.fullmatch(VERSION_HINT, versions[0]) else None
        return key, hashlib.sha256(p.path.encode()).hexdigest(), version
    except (ValueError, UnicodeError):
        return None


class _HTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags = 0
        self.head = False
        self.head_seen = False
        self.body_seen = False
        self.base = False
        self.inert: list[str] = []
        self.limited = False
        self.declarations: list[tuple[str, dict[str, Any]]] = []
        self.assets: list[tuple[int, str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags += 1
        if self.tags > MAX_TAGS:
            raise ValueError("tag budget")
        if self.inert:
            if tag in INERT:
                self.inert.append(tag)
            return
        a = {k:v or "" for k,v in attrs[:64]}
        if len(a) != len(attrs):
            self.limited = True
            if tag == "base":
                self.base = True
        else:
            if tag == "head" and not self.head_seen and not self.body_seen:
                self.head = self.head_seen = True
            elif tag == "body" and not self.body_seen:
                self.body_seen = True
                self.head = False
                classes = a.get("class", "")
                if len(classes) <= 8192:
                    for token in classes.split():
                        for prefix in ("wp-theme-", "wp-child-theme-"):
                            if token.startswith(prefix) and re.fullmatch(SLUG, token[len(prefix):]):
                                self.declarations.append(("themes/"+token[len(prefix):], dict(channel="html", state="declared", rule=prefix.rstrip("-"), tag_index=self.tags)))
                else:
                    self.limited = True
            if tag == "base" and "href" in a:
                self.base = True
            if self.head and tag == "meta" and a.get("name", "").casefold() == "generator":
                value = a.get("content", "").strip()
                if len(value) <= 120:
                    for key, pattern in GENERATORS:
                        match = pattern.fullmatch(value)
                        if match:
                            self.declarations.append((key, dict(channel="html", state="declared", rule="generator", tag_index=self.tags, declared_version=match[1])))
                            break
            kind = ("script" if tag == "script" and a.get("type", "").split(";")[0].strip().lower() in SCRIPT_TYPES else
                    "stylesheet" if tag == "link" and "stylesheet" in a.get("rel", "").lower().split() else
                    "image" if tag == "img" else None)
            if kind and a.get("href" if kind == "stylesheet" else "src"):
                if len(self.assets) < MAX_CLUES:
                    self.assets.append((self.tags, kind, a["href" if kind == "stylesheet" else "src"]))
                else:
                    self.limited = True
        if tag in INERT:
            self.inert.append(tag)
        if len(self.declarations) > MAX_CLUES:
            raise ValueError("declaration budget")

    def handle_endtag(self, tag: str) -> None:
        if self.inert:
            if self.inert[-1] == tag:
                self.inert.pop()
            return
        if tag == "head":
            self.head = False

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)


def project(html: str, document_url: str, *, network: list[Mapping[str, Any]] | None = None,
            network_complete: bool = False) -> dict[str, Any]:
    """Caller binds source HTML and optional network to one eligible observation.

    Network completeness is supplied by the authoritative reader. Attempted or
    blocked asset paths are not served-resource observations.
    """
    _origin(document_url)
    if not isinstance(html, str) or not html.strip() or len(html.encode()) > MAX_HTML:
        raise ValueError("Retained HTML unavailable or oversized")
    if type(network_complete) is not bool or (network is None and network_complete):
        raise ValueError("Invalid network coverage")
    if network is not None and (not isinstance(network, list) or len(network) > MAX_ROWS):
        raise ValueError("Network evidence exceeds projection budget")
    parser = _HTML()
    try:
        parser.feed(html)
        parser.close()
    except (ValueError, AssertionError, RecursionError):
        parser.limited = True
    clues = list(parser.declarations)
    for index, kind, raw in parser.assets:
        hit = _asset(raw, document_url, kind, relative=not parser.base, cache_hint=True)
        if hit:
            key, path_hash, version = hit
            clues.append((key, dict(channel="html", state="referenced", rule="asset_path", tag_index=index,
                                    resource_type=kind, path_sha256=path_hash, asset_version_hint=version)))
    seen: set[int] = set()
    for row in network or []:
        ident, kind = row.get("id"), row.get("resource_type")
        if type(ident) is not int or ident <= 0 or ident in seen:
            raise ValueError("Invalid or repeated network row identity")
        seen.add(ident)
        if not isinstance(kind, str) or kind not in EXTENSIONS or row.get("method") != "GET":
            continue
        hit = _asset(row.get("redacted_url", ""), document_url, kind, relative=False, cache_hint=False)
        if not hit:
            continue
        status = row.get("response_status")
        state = ("blocked" if row.get("blocked_by_policy") is True else
                 "response_observed" if row.get("blocked_by_policy") is False and not row.get("failure_reason")
                 and type(status) is int and 200 <= status < 300 and status not in (204, 205, 206) else "attempted")
        key, path_hash, _ = hit
        clues.append((key, dict(channel="network", state=state, rule="asset_path", network_entry_id=ident,
                                resource_type=kind, path_sha256=path_hash, response_status=status if type(status) is int and 100<=status<=599 else None)))
    # Divi generator is ambiguous without a separate theme identity marker.
    theme = any(k == "themes/Divi" and c["state"] in ("declared", "referenced", "response_observed") for k,c in clues)
    groups: dict[str, list[dict[str, Any]]] = {}
    truncated = len(clues) > MAX_CLUES
    ambiguous_network = any(row.get("blocked_by_policy") is not False or row.get("failure_reason") for row in network or [])
    for key, clue in clues[:MAX_CLUES]:
        if key == "product/divi" and theme:
            key = "themes/Divi"
        if key not in groups and len(groups) >= MAX_COMPONENTS:
            truncated = True
            continue
        groups.setdefault(key, []).append(clue)
    return dict(version=VERSION, catalog_version=CATALOG_VERSION,
                input_sha256=hashlib.sha256(html.encode()).hexdigest(),
                coverage=dict(html="partial" if parser.limited or parser.inert or parser.base or truncated else "sampled",
                              network="not_supplied" if network is None else "sampled" if network_complete and not truncated and not ambiguous_network else "partial",
                              network_rows=len(seen), clue_budget_limited=truncated),
                technologies=[dict(identity=k, catalog=catalog(k), evidence=v) for k,v in sorted(groups.items())],
                meaning="Observed declarations, references and network outcomes; not verified installation, execution, origin hosting or absence.",
                projection_sha256=hashlib.sha256(json.dumps(groups,sort_keys=True,separators=(",",":")).encode()).hexdigest())
