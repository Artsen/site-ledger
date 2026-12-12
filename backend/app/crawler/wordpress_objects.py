"""Candidate WordPress object identities from retained HTML. No I/O or URL merging."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

VERSION = "wordpress-content-objects-v1"
MAX_BYTES = 2_000_000
MAX_TAGS = 25_000
MAX_RECORDS = 512
TOKEN = re.compile(r"[A-Za-z0-9_-]{1,100}")
NUMBER = r"[1-9][0-9]{0,17}"
INERT = frozenset(
    ("template", "script", "style", "noscript", "textarea", "iframe", "object", "svg", "select")
)


def _url(value: str) -> str:
    """Conservative public URL subset; omit unusual paths and all arbitrary query values."""
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9:/?&=._~-]{1,2048}", value):
        raise ValueError("Unsupported object reference URL")
    p = urlsplit(value)
    if p.scheme not in ("http", "https") or not p.hostname or p.username is not None:
        raise ValueError("Unsupported object reference URL")
    if p.port not in (None, 80, 443) or any(s in (".", "..") for s in p.path.split("/")):
        raise ValueError("Unsupported object reference URL")
    return value


def _origin(value: str) -> tuple[str, str | None, int]:
    p = urlsplit(value)
    return p.scheme, p.hostname, p.port or (443 if p.scheme == "https" else 80)


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags = 0
        self.head = False
        self.head_seen = False
        self.body = False
        self.body_seen = False
        self.base = False
        self.inert: list[str] = []
        self.gaps: set[str] = set()
        self.platform: list[str] = []
        self.records: list[dict[str, Any]] = []
        self.links: list[tuple[int, str, str]] = []

    def add(self, kind: str, value: int | str, basis: str) -> None:
        if len(self.records) >= MAX_RECORDS:
            self.gaps.add("record_budget")
            return
        self.records.append(dict(kind=kind, value=value, basis=basis, tag_index=self.tags))

    def numeric(self, raw: str, pattern: str, kind: str, basis: str) -> None:
        match = re.fullmatch(pattern + "(" + NUMBER + ")", raw)
        if match:
            self.add(kind, int(match[1]), basis)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags += 1
        if self.tags > MAX_TAGS:
            raise ValueError("tag_budget")
        if self.inert:
            if tag in INERT:
                self.inert.append(tag)
            return
        if tag in INERT:
            self.inert.append(tag)
            return
        a = {k: v or "" for k, v in attrs[:64]}
        if len(a) != len(attrs):
            self.gaps.add("ambiguous_attributes")
            if tag == "base":
                self.base = True
            return
        if tag == "head" and not self.head_seen and not self.body_seen:
            self.head = self.head_seen = True
        elif tag == "body":
            if self.body_seen:
                self.gaps.add("duplicate_body")
                return
            self.head = False
            self.body = self.body_seen = True
        if self.head and tag == "meta" and a.get("name", "").casefold() == "generator":
            if re.fullmatch(r"WordPress(?: [0-9.]{1,32})?", a.get("content", ""), re.I):
                self.platform.append("generator_declaration")
        if self.head and tag == "base" and "href" in a:
            self.base = True
        if self.head and tag == "link":
            rel = a.get("rel", "").lower().split()
            for kind in ("canonical", "shortlink", "alternate"):
                if kind in rel and (kind != "alternate" or a.get("type") == "application/json"):
                    if len(self.links) < 64:
                        self.links.append((self.tags, kind, a.get("href", "")))
                    else:
                        self.gaps.add("link_budget")
        if not self.body:
            return
        classes = a.get("class", "")
        if len(classes) > 8192:
            self.gaps.add("class_budget")
            return
        for token in classes.split():
            if tag == "body":
                self.numeric(token, "page-id-", "page", "body_class")
                self.numeric(token, "postid-", "post", "body_class")
                self.numeric(token, "parent-pageid-", "parent_page", "body_class")
                for prefix, kind in (("wp-theme-", "theme"), ("wp-child-theme-", "child_theme"),
                                     ("page-template-", "template")):
                    if token.startswith(prefix) and TOKEN.fullmatch(token[len(prefix):]):
                        self.add(kind, token[len(prefix):], "body_class")
                        if kind == "theme":
                            self.platform.append("theme_body_class")
                if ("single" in classes.split() and token.startswith("single-")
                        and not token.startswith("single-format-")
                        and TOKEN.fullmatch(token[len("single-"):])):
                    self.add("post_type", token[len("single-"):], "body_class")
            elif tag == "img":
                self.numeric(token, "wp-image-", "media", "image_class")
        if tag == "article":
            self.numeric(a.get("id", ""), "post-", "article_post", "article_id")
        elif tag == "li":
            self.numeric(a.get("id", ""), "menu-item-", "menu_item", "menu_id")
        elif tag == "form":
            self.numeric(a.get("id", ""), "gform_", "gravity_form", "form_id")
        if a.get("data-elementor-type") in ("wp-page", "wp-post", "header", "footer", "single", "archive"):
            self.numeric(a.get("data-elementor-id", ""), "", "elementor_document", "builder_attribute")

    def handle_endtag(self, tag: str) -> None:
        if self.inert:
            if self.inert[-1] == tag:
                self.inert.pop()
            return
        if tag == "head":
            self.head = False
        if tag == "body":
            self.body = False

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)


def extract(html: str, document_url: str) -> dict[str, Any]:
    """Project exact input text; object IDs remain candidates local to an observation."""
    doc = _url(document_url)
    if urlsplit(doc).query:
        raise ValueError("Object extraction requires a plain document URL")
    if not isinstance(html, str) or not html.strip() or len(html.encode()) > MAX_BYTES:
        raise ValueError("Unusable or oversized retained document")
    parser = _Parser()
    try:
        parser.feed(html)
        parser.close()
    except (ValueError, AssertionError, RecursionError):
        parser.gaps.add("parser_budget_or_error")
    if parser.inert or not parser.body_seen:
        parser.gaps.add("incomplete_structure")
    if not parser.platform:
        parser.records.clear()
    references = []
    if parser.platform:
        for index, kind, raw in parser.links:
            try:
                if parser.base and not urlsplit(raw).scheme:
                    raise ValueError("ambiguous base")
                if not raw or any(s in (".", "..") for s in urlsplit(raw).path.split("/")):
                    raise ValueError("ambiguous reference")
                url = _url(urljoin(doc, raw))
                p = urlsplit(url)
                if _origin(url) != _origin(doc):
                    raise ValueError("foreign reference")
                if kind == "canonical" and not p.query:
                    pass
                elif kind == "shortlink" and re.fullmatch(r"(?:p|page_id)=" + NUMBER, p.query):
                    pass
                elif kind == "alternate" and not p.query and re.fullmatch(
                    r"/(?:[A-Za-z0-9_-]+/)*wp-json/wp/v2/(?:pages|posts)/" + NUMBER + "/?", p.path
                ):
                    kind = "rest_representation"
                else:
                    raise ValueError("unsupported reference")
                references.append(dict(kind=kind, url=url, tag_index=index, collection_authorized=False))
            except ValueError:
                parser.gaps.add("reference_omitted")
    objects = {(r["kind"], r["value"]) for r in parser.records if r["kind"] in ("page", "post")}
    state = "candidate" if len(objects) == 1 else "ambiguous" if objects else "unknown"
    if "duplicate_body" in parser.gaps:
        state = "ambiguous" if objects else "unknown"
    return dict(
        version=VERSION, document_url=doc, input_sha256=hashlib.sha256(html.encode()).hexdigest(),
        coverage="partial" if parser.gaps else "sampled", gaps=sorted(parser.gaps),
        platform_clues=sorted(set(parser.platform)), primary_identity_state=state,
        primary_candidates=[dict(kind=k, value=v) for k,v in sorted(objects)],
        records=parser.records, references=references,
        meaning="Observed markup clues, not verified installation identity or URL equivalence.",
    )


def bind_snapshot(
    raw: bytes, *, expected_sha256: str, encoding: str, snapshot_id: int,
    scan_id: int, resource_id: int, site_id: int, site_root: str,
    requested_url: str, final_url: str, captured_at: str,
) -> dict[str, Any]:
    """Bind exact retained bytes to a scoped observation, without asserting CMS identity."""
    if any(type(i) is not int or i <= 0 for i in (snapshot_id, scan_id, resource_id, site_id)):
        raise ValueError("Invalid snapshot binding")
    stamp = datetime.fromisoformat(captured_at)
    if stamp.utcoffset() is None:
        raise ValueError("Snapshot requires an unambiguous capture time")
    root = _url(site_root)
    base = urlsplit(root).path.rstrip("/")
    if urlsplit(root).query:
        raise ValueError("Invalid site scope")
    for url in (requested_url, final_url):
        p = urlsplit(_url(url))
        if (_origin(url) != _origin(root) or p.query
                or (base and p.path.rstrip("/") != base and not p.path.startswith(base + "/"))):
            raise ValueError("Snapshot outside the selected site scope")
    if (not isinstance(raw, bytes) or len(raw) > MAX_BYTES
            or hashlib.sha256(raw).hexdigest() != expected_sha256):
        raise ValueError("Snapshot bytes differ from the retained digest or budget")
    try:
        html = raw.decode(encoding, errors="replace")
    except (LookupError, TypeError, UnicodeError) as exc:
        raise ValueError("Unsupported retained document encoding") from exc
    result = extract(html, final_url)
    if "\ufffd" in html:
        result["coverage"] = "partial"
        result["gaps"] = sorted(set(result["gaps"]) | {"decoding_replacement"})
    result["source"] = dict(snapshot_id=snapshot_id, scan_id=scan_id, resource_id=resource_id,
                            site_id=site_id, site_root_candidate=root, requested_url=requested_url,
                            captured_at=captured_at, raw_sha256=expected_sha256, encoding=encoding)
    return result
