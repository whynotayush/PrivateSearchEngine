"""RFC 9309-aligned robots.txt parser with Crawl-delay and Sitemap support."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

_META_ROBOTS_TAG_RE = re.compile(
    r"<meta\b([^>]+)>",
    re.IGNORECASE,
)
_ATTR_RE = re.compile(
    r"""\b(name|content)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))""",
    re.IGNORECASE,
)


def parse_robots_directives(raw_values: list[str], user_agent: str) -> tuple[bool, bool]:
    """Parse X-Robots-Tag or meta-robots directives into (noindex, nofollow).

    Supports optional bot-prefix scoping (e.g. ``privatesearchbot: noindex``),
    comma-separated directives, ``none`` (= noindex, nofollow), and ``all``.
    """
    bot_token = _extract_product_token(user_agent)
    noindex = False
    nofollow = False
    for raw in raw_values:
        # Handle multiple header/tag values safely.
        segments = [seg.strip() for seg in raw.split(",") if seg.strip()]
        scoped_bot: str | None = None
        for seg in segments:
            token = seg
            if ":" in seg:
                prefix, _, rest = seg.partition(":")
                scoped_bot = _extract_product_token(prefix)
                token = rest.strip()
            if scoped_bot is not None and scoped_bot not in {bot_token, "*"}:
                continue
            directive = token.lower()
            if directive == "noindex":
                noindex = True
            elif directive == "nofollow":
                nofollow = True
            elif directive == "none":
                noindex = True
                nofollow = True
            elif directive == "index":
                noindex = False
            elif directive == "follow":
                nofollow = False
    return noindex, nofollow


def extract_meta_robots_directives(html: str, user_agent: str) -> tuple[bool, bool]:
    """Scan HTML head meta tags for robots/bot-specific noindex and nofollow directives."""
    bot_token = _extract_product_token(user_agent)
    raw_contents: list[str] = []
    # Only scan the initial document window to stay fast on large pages.
    head_end = html.lower().find("</head>")
    window = html[: head_end + 7] if head_end != -1 else html[:32_768]
    for match in _META_ROBOTS_TAG_RE.finditer(window):
        attrs: dict[str, str] = {}
        for attr_match in _ATTR_RE.finditer(match.group(1)):
            key = attr_match.group(1).lower()
            val = attr_match.group(2) or attr_match.group(3) or attr_match.group(4) or ""
            attrs[key] = val.strip()
        name = attrs.get("name", "").lower()
        content = attrs.get("content", "")
        if content and name in {"robots", bot_token}:
            raw_contents.append(content)
    if not raw_contents:
        return False, False
    return parse_robots_directives(raw_contents, user_agent)


def _matches_robots_pattern(pattern: str, path: str) -> bool:
    """Linear-time wildcard (*) and end-anchor ($) glob matcher per RFC 9309 (ReDoS-safe)."""
    has_end_anchor = pattern.endswith("$")
    pat = pattern[:-1] if has_end_anchor else pattern
    p_len = len(pat)
    s_len = len(path)
    p_idx = 0
    s_idx = 0
    star_idx = -1
    match_idx = 0

    while s_idx < s_len:
        if p_idx < p_len and pat[p_idx] == "*":
            star_idx = p_idx
            match_idx = s_idx
            p_idx += 1
        elif p_idx < p_len and pat[p_idx] == path[s_idx]:
            p_idx += 1
            s_idx += 1
        elif star_idx != -1:
            p_idx = star_idx + 1
            match_idx += 1
            s_idx = match_idx
        else:
            return False

        if not has_end_anchor and p_idx == p_len:
            return True

    while p_idx < p_len and pat[p_idx] == "*":
        p_idx += 1
    return p_idx == p_len


@dataclass(frozen=True, slots=True)
class RobotsRule:
    """Single Allow or Disallow path pattern."""

    pattern: str
    allow: bool

    @property
    def specificity(self) -> int:
        return len(self.pattern)


@dataclass(slots=True)
class RobotsPolicy:
    """Evaluated robots.txt rules for a target user-agent."""

    rules: list[RobotsRule] = field(default_factory=list)
    crawl_delay: float | None = None
    sitemaps: list[str] = field(default_factory=list)

    def can_fetch(self, url_or_path: str) -> bool:
        """Return True if path_and_query is allowed under the matched rules."""
        if not self.rules:
            return True

        parts = urlsplit(url_or_path)
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"

        matched: list[RobotsRule] = [
            rule for rule in self.rules if _matches_robots_pattern(rule.pattern, path)
        ]
        if not matched:
            return True

        # Longest match wins; Allow wins ties with equal length Disallow (RFC 9309).
        matched.sort(key=lambda r: (r.specificity, 1 if r.allow else 0), reverse=True)
        return matched[0].allow


def _extract_product_token(user_agent: str) -> str:
    token = user_agent.strip().split("/", 1)[0].split(" ", 1)[0].lower()
    return token or "*"


def parse_robots_txt(content: str, user_agent: str) -> RobotsPolicy:
    """Parse robots.txt content and select the most specific matching agent group."""
    cleaned_content = content.lstrip("\ufeff")
    bot_token = _extract_product_token(user_agent)
    groups: list[tuple[list[str], list[RobotsRule], float | None]] = []
    sitemaps: list[str] = []

    current_agents: list[str] = []
    current_rules: list[RobotsRule] = []
    current_delay: float | None = None
    seen_directive_after_agent = False

    def _flush_group() -> None:
        if current_agents:
            groups.append((list(current_agents), list(current_rules), current_delay))

    for raw_line in cleaned_content.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field_name, _, raw_value = line.partition(":")
        key = field_name.strip().lower()
        value = raw_value.strip()

        if key == "sitemap":
            if value and value.startswith(("http://", "https://")):
                sitemaps.append(value)
            continue

        if key == "user-agent":
            if seen_directive_after_agent:
                _flush_group()
                current_agents = []
                current_rules = []
                current_delay = None
                seen_directive_after_agent = False
            if value:
                current_agents.append(_extract_product_token(value))
            continue

        if not current_agents:
            continue

        seen_directive_after_agent = True
        if key in {"allow", "disallow"}:
            if value == "":
                # Empty Disallow or empty Allow produces no rule
                continue
            pattern = value if value.startswith("/") else f"/{value}"
            current_rules.append(
                RobotsRule(
                    pattern=pattern,
                    allow=(key == "allow"),
                )
            )
        elif key == "crawl-delay":
            try:
                parsed_delay = float(value)
                if parsed_delay >= 0:
                    current_delay = min(parsed_delay, 60.0)
            except ValueError:
                continue

    _flush_group()

    exact_rules: list[RobotsRule] = []
    exact_delay: float | None = None
    wildcard_rules: list[RobotsRule] = []
    wildcard_delay: float | None = None

    has_exact_match = False
    for agents, rules, delay in groups:
        if any(agent != "*" and agent == bot_token for agent in agents):
            has_exact_match = True
            exact_rules.extend(rules)
            if delay is not None:
                exact_delay = delay
        elif "*" in agents:
            wildcard_rules.extend(rules)
            if delay is not None:
                wildcard_delay = delay

    if has_exact_match:
        return RobotsPolicy(rules=exact_rules, crawl_delay=exact_delay, sitemaps=sitemaps)
    return RobotsPolicy(rules=wildcard_rules, crawl_delay=wildcard_delay, sitemaps=sitemaps)
