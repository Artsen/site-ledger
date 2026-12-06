"""Pure robots.txt group and path matching for bounded static collection.

The caller owns fetching, UTF-8 decoding, response-size limits, and cache lifetime.
Unknown records (including Crawl-delay and Sitemap) have no rule semantics here.
User-agent selection uses the first HTTP product name, before its version, and
the longest case-insensitive matching robots product token. Matching groups at
that specificity are combined; the wildcard group is only a fallback.

Path matching follows RFC 9309's Allow/Disallow, wildcard, end-anchor, and
percent-encoding rules. Literal segment searches avoid regular expressions built
from attacker-controlled rules and their potentially exponential backtracking.
"""

from dataclasses import dataclass
from string import ascii_letters, digits, hexdigits
from urllib.parse import urlsplit

_PRODUCT_CHARACTERS = frozenset(ascii_letters + "_-")
_UNRESERVED = frozenset(ascii_letters + digits + "-._~")


def _canonical_path(value: str) -> str:
    """Compare UTF-8 and equivalent unreserved escapes without decoding separators."""
    result: list[str] = []
    index = 0
    while index < len(value):
        character = value[index]
        if (
            character == "%"
            and index + 2 < len(value)
            and value[index + 1] in hexdigits
            and value[index + 2] in hexdigits
        ):
            octet = int(value[index + 1 : index + 3], 16)
            decoded = chr(octet)
            result.append(decoded if decoded in _UNRESERVED else f"%{octet:02X}")
            index += 3
            continue
        if ord(character) <= 32 or ord(character) >= 127 or character in "%*$":
            result.extend(f"%{octet:02X}" for octet in character.encode("utf-8"))
        else:
            result.append(character)
        index += 1
    return "".join(result)


@dataclass(frozen=True)
class _Rule:
    allow: bool
    segments: tuple[str, ...]
    end_anchor: bool
    specificity: int

    @classmethod
    def from_pattern(cls, pattern: str, *, allow: bool) -> "_Rule | None":
        # A leading wildcard is accepted as in RFC 9309 section 5.1's *.gif$.
        if not pattern or pattern[0] not in "/*":
            return None
        if any(ord(character) < 32 or ord(character) == 127 for character in pattern):
            return None
        end_anchor = pattern.endswith("$")
        body = pattern[:-1] if end_anchor else pattern
        segments = tuple(_canonical_path(segment) for segment in body.split("*"))
        specificity = sum(map(len, segments)) + len(segments) - 1 + int(end_anchor)
        return cls(allow, segments, end_anchor, specificity)

    def matches(self, path: str) -> bool:
        first, *remaining = self.segments
        if not path.startswith(first):
            return False
        if not remaining:
            return not self.end_anchor or len(path) == len(first)

        position = len(first)
        for segment in remaining[:-1]:
            found = path.find(segment, position)
            if found < 0:
                return False
            position = found + len(segment)

        last = remaining[-1]
        if self.end_anchor:
            # The final wildcard may consume any remainder, including none.
            return len(path) - len(last) >= position and path.endswith(last)
        return path.find(last, position) >= 0


@dataclass(frozen=True)
class _Group:
    agents: tuple[str, ...]
    rules: tuple[_Rule, ...]


@dataclass(frozen=True)
class RobotsRules:
    groups: tuple[_Group, ...]

    @classmethod
    def from_text(cls, text: str) -> "RobotsRules":
        groups: list[_Group] = []
        agents: list[str] = []
        rules: list[_Rule] = []
        rules_started = False
        lines = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
        for raw_line in lines:
            line = raw_line.split("#", 1)[0].strip(" \t")
            field, separator, value = line.partition(":")
            if not separator:
                continue
            field = field.strip(" \t").lower()
            value = value.strip(" \t")
            if field == "user-agent":
                if rules_started:
                    if agents:
                        groups.append(_Group(tuple(agents), tuple(rules)))
                    agents, rules, rules_started = [], [], False
                if value == "*" or (
                    value and all(character in _PRODUCT_CHARACTERS for character in value)
                ):
                    agents.append(value.lower())
            elif field in {"allow", "disallow"} and agents:
                # Empty or malformed rules still end the user-agent header sequence.
                rules_started = True
                rule = _Rule.from_pattern(value, allow=field == "allow")
                if rule is not None:
                    rules.append(rule)
        if agents:
            groups.append(_Group(tuple(agents), tuple(rules)))
        return cls(tuple(groups))

    def allowed(self, url: str, user_agent: str) -> bool:
        parsed = urlsplit(url)
        path = _canonical_path(parsed.path or "/")
        has_query = "?" in url.split("#", 1)[0]
        if path == "/robots.txt" and not has_query:
            return True
        if has_query:
            path += "?" + _canonical_path(parsed.query)

        # A URL or a comment later in the header must not select another crawler's group.
        first_product = user_agent.strip().split(maxsplit=1)
        product = first_product[0].split("/", 1)[0].lower() if first_product else ""
        selected: list[_Group] = []
        best_specificity = -1
        for group in self.groups:
            specificity = max(
                (len(agent) for agent in group.agents if agent != "*" and agent in product),
                default=0 if "*" in group.agents else -1,
            )
            if specificity > best_specificity:
                best_specificity, selected = specificity, [group]
            elif specificity == best_specificity and specificity >= 0:
                selected.append(group)

        decision = (0, True)
        for group in selected:
            for rule in group.rules:
                if rule.matches(path):
                    decision = max(decision, (rule.specificity, rule.allow))
        return decision[1]
