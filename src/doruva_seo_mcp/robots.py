"""robots.txt parsing and matching.

Follows RFC 9309 and Google's documented behaviour (ported from the Doruva
SEO Inspector extension):

* A crawler obeys the group(s) whose user-agent token matches it most
  specifically; groups with the same token are merged. If none matches, the
  ``*`` group applies.
* Within the chosen rules the longest matching path wins. When an Allow and
  a Disallow rule match with the same length, Allow wins.
* ``*`` matches any sequence of characters and ``$`` anchors the end.
* An empty Disallow value matches nothing.
* A 4xx robots.txt means "no restrictions"; a 5xx, 429 or unreachable
  robots.txt means "disallow everything" for the time being.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

from . import config
from .fetcher import fetch

MAX_RULES = 5000
_ESCAPE = re.compile(r"%[0-9a-fA-F]{2}")


@dataclass
class Rule:
    type: str  # "allow" or "disallow"
    path: str
    line: int

    def as_dict(self) -> dict[str, Any]:
        return {"type": self.type, "path": self.path, "line": self.line}


@dataclass
class Group:
    agents: list[str] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    crawl_delay: float | None = None


@dataclass
class ParsedRobots:
    groups: list[Group]
    sitemaps: list[str]
    invalid_lines: int


def product_token(user_agent: str) -> str:
    """Reduce a user-agent string to its product token: 'Googlebot/2.1 (...)' -> 'googlebot'."""
    ua = (user_agent or "*").strip()
    return re.split(r"[/\s]", ua, maxsplit=1)[0].lower() or "*"


def parse_robots(text: str) -> ParsedRobots:
    groups: list[Group] = []
    sitemaps: list[str] = []
    current: Group | None = None
    last_was_agent = False
    invalid = 0
    rule_count = 0
    text = (text or "").lstrip("﻿")
    for i, raw in enumerate(re.split(r"\r\n|\r|\n", text)):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        idx = line.find(":")
        if idx < 1:
            invalid += 1
            continue
        key = line[:idx].strip().lower()
        value = line[idx + 1 :].strip()
        if key in ("user-agent", "useragent", "user agent"):
            if current is None or not last_was_agent:
                current = Group()
                groups.append(current)
            token = re.split(r"[/\s]", value, maxsplit=1)[0].lower() if value else ""
            if token:
                current.agents.append(token)
            last_was_agent = True
        elif key in ("allow", "disallow"):
            last_was_agent = False
            if current is None:
                invalid += 1
                continue
            if rule_count < MAX_RULES:
                current.rules.append(Rule(key, value, i + 1))
            rule_count += 1
        elif key in ("sitemap", "site-map"):
            if value:
                sitemaps.append(value)
        elif key in ("crawl-delay", "host", "clean-param"):
            last_was_agent = False
            if key == "crawl-delay" and current is not None:
                try:
                    current.crawl_delay = float(value)
                except ValueError:
                    invalid += 1
        else:
            invalid += 1
    return ParsedRobots(groups, sitemaps, invalid)


def rules_for(parsed: ParsedRobots, agent: str) -> tuple[str | None, list[Rule], float | None]:
    """Return (matched token, rules, crawl-delay) for a crawler product token."""
    want = (agent or "*").lower()
    best: str | None = None
    for g in parsed.groups:
        for a in g.agents:
            if a == "*":
                continue
            # Exact token, or the longest token the crawler name extends with
            # a dash (googlebot-news obeys "googlebot" without its own group).
            if (want == a or (want.startswith(a) and want[len(a) : len(a) + 1] == "-")) and (
                best is None or len(a) > len(best)
            ):
                best = a
    token = best or "*"
    rules: list[Rule] = []
    matched = False
    delay: float | None = None
    for g in parsed.groups:
        if token in g.agents:
            matched = True
            rules.extend(g.rules)
            if g.crawl_delay is not None:
                delay = g.crawl_delay if delay is None else max(delay, g.crawl_delay)
    return (token if matched else None), rules, delay


def _normalise_path(p: str) -> str:
    out = []
    for ch in p:
        code = ord(ch)
        if code > 0x7E or code < 0x21:
            out.append(quote(ch, safe=""))
        else:
            out.append(ch)
    return _ESCAPE.sub(lambda m: m.group(0).upper(), "".join(out))


def match_pattern(pattern: str, path: str) -> int:
    """Return the pattern length used for precedence, or -1 when it does not match."""
    if not pattern:
        return -1
    pat = _normalise_path(pattern)
    target = _normalise_path(path)
    anchored = pat.endswith("$")
    body = pat[:-1] if anchored else pat
    parts = body.split("*")
    if len(parts) == 1:
        if anchored:
            return len(pat) if target == body else -1
        return len(pat) if target.startswith(body) else -1
    if not target.startswith(parts[0]):
        return -1
    pos = len(parts[0])
    for part in parts[1:-1]:
        found = target.find(part, pos)
        if found == -1:
            return -1
        pos = found + len(part)
    last = parts[-1]
    if anchored:
        if not target.endswith(last) or len(target) - len(last) < pos:
            return -1
    elif target.find(last, pos) == -1:
        return -1
    return len(pat)


def evaluate(rules: list[Rule], path: str) -> tuple[bool, Rule | None]:
    """Evaluate a path (pathname + query) against a rule list."""
    best: Rule | None = None
    best_len = -1
    for r in rules:
        if not r.path:
            continue
        n = match_pattern(r.path, path)
        if n < 0:
            continue
        if n > best_len or (n == best_len and r.type == "allow" and best is not None and best.type != "allow"):
            best, best_len = r, n
    return (best is None or best.type == "allow"), best


def path_of(url: str) -> str:
    u = httpx.URL(url)
    path = u.raw_path.decode("ascii", "replace") or "/"
    return path


def robots_url_for(url: str) -> str:
    u = httpx.URL(url)
    return str(u.copy_with(path="/robots.txt", query=None, fragment=None))


def decide(status: int | None, text: str | None, path: str, user_agent: str) -> dict[str, Any]:
    """Pure decision function, given the robots.txt fetch outcome."""
    token = product_token(user_agent)
    out: dict[str, Any] = {
        "user_agent": user_agent,
        "product_token": token,
        "allowed": True,
        "state": "ok",
        "matched_group": None,
        "matched_rule": None,
        "crawl_delay": None,
        "sitemaps": [],
        "invalid_lines": 0,
        "group_count": 0,
        "rule_count": 0,
    }
    if status is None:
        out.update(allowed=False, state="unreachable",
                   explanation="robots.txt could not be fetched; Google treats this like a server error "
                   "and stops crawling for now.")
        return out
    if status == 429:
        out.update(allowed=False, state="rate-limited",
                   explanation="robots.txt returned 429; Google treats this like a server error (disallow-all "
                   "for now).")
        return out
    if 400 <= status < 500:
        out.update(state="missing", explanation=f"robots.txt returned {status}; crawlers treat this as allow-all.")
        return out
    if status >= 500:
        out.update(allowed=False, state="server-error",
                   explanation=f"robots.txt returned {status}; Google treats this as disallow-all for now.")
        return out
    if not 200 <= status < 300:
        out.update(state="unexpected-status",
                   explanation=f"robots.txt ended with status {status}; treated as allow-all.")
        return out
    parsed = parse_robots(text or "")
    matched, rules, delay = rules_for(parsed, token)
    allowed, rule = evaluate(rules, path)
    out.update(
        allowed=allowed,
        matched_group=matched,
        matched_rule=rule.as_dict() if rule else None,
        crawl_delay=delay,
        sitemaps=parsed.sitemaps[:50],
        invalid_lines=parsed.invalid_lines,
        group_count=len(parsed.groups),
        rule_count=len(rules),
    )
    if rule is None:
        out["explanation"] = "No rule matches this path, so it is allowed."
    else:
        out["explanation"] = f"'{rule.type.capitalize()}: {rule.path}' (line {rule.line}) is the longest match."
    return out


async def fetch_robots(url: str, client: httpx.AsyncClient | None = None) -> tuple[int | None, str | None, str]:
    """Fetch robots.txt for the origin of ``url``. Returns (status, text, robots_url)."""
    robots_url = robots_url_for(url)
    res = await fetch(robots_url, client=client, max_bytes=config.MAX_ROBOTS_BYTES,
                      headers={"Accept": "text/plain,*/*;q=0.5"})
    if res.error and res.status is None:
        return None, None, robots_url
    if res.error_type in ("too_many_redirects", "loop"):
        # Google: too many redirects is treated as a 404.
        return 404, None, robots_url
    return res.status, res.text() if res.status and 200 <= res.status < 300 else None, robots_url


async def check(url: str, user_agent: str = "Googlebot", client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    status, text, robots_url = await fetch_robots(url, client=client)
    result = decide(status, text, path_of(url), user_agent)
    result["url"] = url
    result["robots_url"] = robots_url
    result["robots_status"] = status
    return result
