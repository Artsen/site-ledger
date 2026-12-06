import pytest

from app.crawler.robots_rules import RobotsRules


def test_specific_user_agent_merges_groups_without_global_or_shorter_rules() -> None:
    rules = RobotsRules.from_text(
        """User-agent: *
Disallow: /
User-agent: Website
Disallow: /shorter
User-agent: WEBSITESCANNER
Disallow: /private
User-agent: WebsiteScanner
Disallow: /admin
Allow: /private/public
"""
    )
    for path in ("/", "/shorter", "/private/public"):
        assert rules.allowed("https://example.test" + path, "WebsiteScanner/0.1")
    for path in ("/private", "/admin"):
        assert not rules.allowed("https://example.test" + path, "WebsiteScanner/0.1")
    assert not rules.allowed("https://example.test/", "OtherBot/1")


def test_user_agent_never_selects_names_in_comments_or_urls() -> None:
    rules = RobotsRules.from_text("User-agent: OtherBot\nDisallow: /\n")
    assert rules.allowed(
        "https://example.test/",
        "WebsiteScanner/0.1 (+https://otherbot.example; compatible; OtherBot/9)",
    )


def test_empty_specific_group_overrides_wildcard_and_unknown_records_keep_group() -> None:
    rules = RobotsRules.from_text(
        """Disallow: /orphan
User-agent: *
Disallow: /
User-agent: OtherBot
Sitemap: https://example.test/sitemap.xml

User-agent: WebsiteScanner
Disallow: /private
Crawl-delay: 15
Allow: /private/public
User-agent: UnrestrictedBot
"""
    )
    assert rules.allowed("https://example.test/", "UnrestrictedBot/1")
    assert not rules.allowed("https://example.test/private", "OtherBot/1")
    assert not rules.allowed("https://example.test/private", "WebsiteScanner/0.1")
    assert rules.allowed("https://example.test/private/public", "WebsiteScanner/0.1")


def test_empty_directive_ends_group_even_though_it_adds_no_rule() -> None:
    rules = RobotsRules.from_text(
        "User-agent: OpenBot\nDisallow:\nUser-agent: ClosedBot\nDisallow: /\n"
    )
    assert rules.allowed("https://example.test/", "OpenBot/1")
    assert not rules.allowed("https://example.test/", "ClosedBot/1")


def test_rule_selection_uses_longest_match_then_allow_independent_of_order() -> None:
    pairs = [
        "Disallow: /",
        "Allow: /work",
        "Disallow: /work/private",
        "Allow: /work/private/public",
        "Allow: /same",
        "Disallow: /same",
    ]
    for ordered in (pairs, list(reversed(pairs))):
        rules = RobotsRules.from_text("User-agent: *\n" + "\n".join(ordered))
        assert not rules.allowed("https://example.test/", "WebsiteScanner/0.1")
        assert rules.allowed("https://example.test/work", "WebsiteScanner/0.1")
        assert not rules.allowed("https://example.test/work/private/data", "WebsiteScanner/0.1")
        assert rules.allowed("https://example.test/work/private/public", "WebsiteScanner/0.1")
        assert rules.allowed("https://example.test/same", "WebsiteScanner/0.1")


@pytest.mark.parametrize(
    ("pattern", "path", "blocked"),
    [
        ("/admin", "/administrator", True),
        ("/admin", "/Admin", False),
        ("/admin$", "/admin", True),
        ("/admin$", "/administrator", False),
        ("/admin$", "/admin?x=1", False),
        ("/admin$", "/admin?", False),
        ("/admin$", "/admin#client-only", True),
        ("/*.pdf$", "/docs/file.pdf", True),
        ("/*.pdf$", "/docs/file.pdf?download=1", False),
        ("*.gif$", "/docs/image.gif", True),
        ("/ab*cd", "/abcd", True),
        ("/ab*cd", "/abXXcdYY", True),
        ("/a*b*c$", "/a-b-c-b-c", True),
        ("/a*b*c$", "/a-c-b", False),
        ("/a**b*", "/ab", True),
        ("/a*$", "/a/anything", True),
        ("/search?secret=", "/search?secret=123", True),
        ("/search?secret=", "/search?public=123", False),
    ],
)
def test_path_wildcards_anchors_queries_and_case(pattern: str, path: str, blocked: bool) -> None:
    rules = RobotsRules.from_text(f"User-agent: *\nDisallow: {pattern}\n")
    assert rules.allowed("https://example.test" + path, "WebsiteScanner/0.1") is not blocked


@pytest.mark.parametrize(
    ("pattern", "path", "blocked"),
    [
        ("/caf\u00e9", "/caf%C3%A9", True),
        ("/caf%c3%a9", "/caf\u00e9", True),
        ("/foo/%62%61%7A", "/foo/baz", True),
        ("/foo/baz", "/foo/%62%61%7a", True),
        ("/foo%2Fbar", "/foo/bar", False),
        ("/foo/bar", "/foo%2fbar", False),
        ("/foo%2Fbar", "/foo%2fbar", True),
        ("/search%3Fsecret", "/search?secret", False),
        ("/literal%2A", "/literal*", True),
        ("/literal%2A", "/literal-anything", False),
        ("/literal%24", "/literal$", True),
        ("/literal%24", "/literal", False),
        ("/literal%23", "/literal%23", True),
        ("/literal%23", "/literal#fragment", False),
    ],
)
def test_percent_encoding_preserves_reserved_separators(
    pattern: str, path: str, blocked: bool
) -> None:
    rules = RobotsRules.from_text(f"User-agent: *\nDisallow: {pattern}\n")
    assert rules.allowed("https://example.test" + path, "WebsiteScanner/0.1") is not blocked


def test_comments_bom_line_endings_and_malformed_lines_do_not_erase_valid_rules() -> None:
    rules = RobotsRules.from_text(
        "\ufeffUsEr-AgEnT: *\r\n"
        "This is not a rule\r"
        "  dIsAlLoW : /private  # hidden paths\n"
        "Disallow: /ignored\x00control\n"
        "Disallow: https://example.test/wrong-form\n"
        "Allow: /private/public\n"
    )
    assert not rules.allowed("https://example.test/private/record", "WebsiteScanner/0.1")
    assert rules.allowed("https://example.test/private/public", "WebsiteScanner/0.1")
    assert rules.allowed("https://example.test/wrong-form", "WebsiteScanner/0.1")


def test_robots_document_itself_is_implicitly_allowed() -> None:
    rules = RobotsRules.from_text("User-agent: *\nDisallow: /\n")
    assert rules.allowed("https://example.test/robots.txt", "WebsiteScanner/0.1")
    assert not rules.allowed("https://example.test/Robots.txt", "WebsiteScanner/0.1")
    assert not rules.allowed("https://example.test/robots.txt/private", "WebsiteScanner/0.1")


def test_unicode_path_separators_are_octets_not_robots_record_separators() -> None:
    rules = RobotsRules.from_text("User-agent: *\nDisallow: /private\u2028record\n")
    assert not rules.allowed("https://example.test/private%E2%80%A8record", "WebsiteScanner/0.1")
    assert rules.allowed("https://example.test/private", "WebsiteScanner/0.1")


def test_wildcard_and_anchored_rule_specificity_use_the_full_normalized_pattern() -> None:
    rules = RobotsRules.from_text(
        "User-agent: *\nAllow: /page\nDisallow: /*.htm\nDisallow: /*.ph\n"
    )
    assert not rules.allowed("https://example.test/page.htm", "WebsiteScanner/0.1")
    assert rules.allowed("https://example.test/page.php5", "WebsiteScanner/0.1")


def test_many_ambiguous_wildcards_do_not_use_exponential_backtracking() -> None:
    pattern = "/" + "a*" * 300 + "never$"
    rules = RobotsRules.from_text(f"User-agent: *\nDisallow: {pattern}\n")
    assert rules.allowed("https://example.test/" + "a" * 2000, "WebsiteScanner/0.1")


def test_parseable_rule_after_500_kib_is_not_silently_ignored_by_parser() -> None:
    padding = "# ignored\n" * 52_000
    rules = RobotsRules.from_text(padding + "User-agent: *\nDisallow: /private\n")
    assert not rules.allowed("https://example.test/private", "WebsiteScanner/0.1")
