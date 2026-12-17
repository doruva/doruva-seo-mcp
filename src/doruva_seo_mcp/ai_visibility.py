"""AI visibility: can AI assistants and answer engines read, understand and cite a site?

Checks, for the origin of a URL:

* robots.txt access for known AI crawlers, split into *answer* crawlers (fetch
  pages to answer a user or show them in AI search, usually with a link) and
  *training* crawlers (collect content for model training);
* /llms.txt (https://llmstxt.org): reachable, Markdown title, number of links;
* the page itself: an Organization or Person entity with sameAs profiles in
  JSON-LD, and snippet controls (nosnippet / max-snippet:0) in meta robots or
  X-Robots-Tag that keep text out of AI answers.

The crawler lists match the Doruva SEO WordPress plugin (1.1).
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from . import config, robots
from .fetcher import fetch
from .htmlparse import extract_jsonld
from .schema import as_list, schema_nodes, type_names

ANSWER_BOTS = ["OAI-SearchBot", "ChatGPT-User", "Claude-SearchBot", "Claude-User", "PerplexityBot",
               "Perplexity-User", "MistralAI-User"]
TRAINING_BOTS = ["GPTBot", "ClaudeBot", "Google-Extended", "Applebot-Extended", "CCBot", "Meta-ExternalAgent",
                 "Bytespider", "cohere-training-data-crawler", "Amazonbot"]
SEARCH_BOTS = ["Googlebot", "Bingbot"]
ENTITY_TYPES = {"Organization", "Corporation", "LocalBusiness", "OnlineStore", "NGO", "EducationalOrganization",
                "NewsMediaOrganization", "Person", "ProfessionalService", "Store"}
MAX_LLMS_BYTES = 512 * 1024
_LINK = re.compile(r"^\s*[-*]\s*\[[^\]]+\]\((https?://[^)\s]+)\)", re.M)


def crawler_access(status: int | None, text: str | None, path: str = "/") -> dict[str, Any]:
    """Decide robots.txt access for every known AI and search crawler (pure)."""
    def verdicts(bots: list[str]) -> list[dict[str, Any]]:
        out = []
        for bot in bots:
            d = robots.decide(status, text, path, bot)
            out.append({"user_agent": bot, "allowed": d["allowed"], "matched_group": d["matched_group"],
                        "matched_rule": d["matched_rule"]})
        return out

    answer = verdicts(ANSWER_BOTS)
    training = verdicts(TRAINING_BOTS)
    search = verdicts(SEARCH_BOTS)
    blocked_answer = [v["user_agent"] for v in answer if not v["allowed"]]
    blocked_training = [v["user_agent"] for v in training if not v["allowed"]]
    if blocked_answer and len(blocked_answer) == len(answer):
        policy = "blocks_all_ai"
    elif blocked_answer:
        policy = "blocks_some_ai_search"
    elif blocked_training and len(blocked_training) == len(training):
        policy = "blocks_training_only"
    elif blocked_training:
        policy = "blocks_some_training"
    else:
        policy = "allows_all"
    return {
        "policy": policy,
        "answer_crawlers": answer,
        "training_crawlers": training,
        "search_crawlers": search,
        "blocked_answer_crawlers": blocked_answer,
        "blocked_training_crawlers": blocked_training,
    }


def analyse_llms(status: int | None, content_type: str, text: str | None) -> dict[str, Any]:
    """Assess a fetched /llms.txt (pure)."""
    out: dict[str, Any] = {"status": status, "content_type": content_type or None, "present": False,
                           "title": None, "summary": None, "sections": [], "links": 0, "bytes": 0}
    if status is None or not 200 <= status < 300 or text is None:
        return out
    body = text.lstrip("﻿")
    stripped = body.lstrip()
    if stripped[:1] == "<":
        # A soft-404 or HTML page served at /llms.txt.
        out["problem"] = "The URL returns HTML, not a Markdown file."
        return out
    out["present"] = True
    out["bytes"] = len(body.encode("utf-8"))
    m = re.search(r"^#\s+(.+)$", body, re.M)
    out["title"] = m.group(1).strip()[:200] if m else None
    m = re.search(r"^>\s*(.+)$", body, re.M)
    out["summary"] = m.group(1).strip()[:300] if m else None
    out["sections"] = [s.strip()[:120] for s in re.findall(r"^##\s+(.+)$", body, re.M)][:50]
    out["links"] = len(_LINK.findall(body))
    if not out["title"] or not stripped.startswith("#"):
        out["problem"] = "The file should start with a '# Title' line (llmstxt.org)."
    return out


def entity_info(html: str) -> dict[str, Any]:
    """Organization / Person entities and their sameAs profiles in JSON-LD (pure)."""
    entities = []
    for block in extract_jsonld(html):
        try:
            data = json.loads(block)
        except (ValueError, TypeError):
            continue
        for node in schema_nodes(data):
            types = set(type_names(node))
            if types & ENTITY_TYPES:
                same_as = [s for s in as_list(node.get("sameAs")) if isinstance(s, str) and s.startswith("http")]
                entities.append({"types": sorted(types), "name": node.get("name") if isinstance(node.get("name"), str)
                                 else None, "same_as": same_as[:50]})
    best = max((len(e["same_as"]) for e in entities), default=0)
    return {"entities": entities[:10], "max_same_as": best}


def snippet_controls(meta_robots: list[str], x_robots: list[str]) -> dict[str, Any]:
    """nosnippet / max-snippet:0 stop text from being shown in AI answers and AI Overviews (pure)."""
    directives = [d.strip().lower() for v in meta_robots + x_robots for d in v.split(",") if d.strip()]
    nosnippet = "nosnippet" in directives or "none" in directives
    max_zero = any(re.fullmatch(r"max-snippet\s*:\s*0", d) for d in directives)
    return {"directives": directives[:30], "nosnippet": nosnippet, "max_snippet_zero": max_zero,
            "noindex": "noindex" in directives or "none" in directives}


def _meta_robots(html: str) -> list[str]:
    out = []
    for m in re.finditer(r"<meta\b[^>]*>", html[:400_000], re.I):
        tag = m.group(0)
        name = re.search(r"""name\s*=\s*["']?([^"'\s>]+)""", tag, re.I)
        if name and name.group(1).lower() in ("robots", "googlebot"):
            content = re.search(r"""content\s*=\s*["']([^"']*)["']""", tag, re.I)
            if content:
                out.append(content.group(1))
    return out


def score(access: dict[str, Any], llms: dict[str, Any], entity: dict[str, Any], snippets: dict[str, Any],
          ) -> tuple[int, list[dict[str, str]]]:
    """0-100 score and recommendations, most important first."""
    issues: list[dict[str, str]] = []
    points = 0
    if not access["blocked_answer_crawlers"]:
        points += 40
    else:
        issues.append({"severity": "error", "code": "ai_search_blocked",
                       "message": "robots.txt blocks AI search/answer crawlers: "
                       + ", ".join(access["blocked_answer_crawlers"]) + ".",
                       "fix": "Remove the Disallow rules for these user agents (or block only training crawlers "
                       "such as GPTBot and Google-Extended) so pages can be shown and cited in AI answers."})
    if not (snippets["nosnippet"] or snippets["max_snippet_zero"] or snippets["noindex"]):
        points += 20
    else:
        issues.append({"severity": "error", "code": "snippets_blocked",
                       "message": "The page uses noindex, nosnippet or max-snippet:0.",
                       "fix": "These directives keep the page text out of search snippets and AI answers. "
                       "Remove them unless that is intended."})
    if llms["present"] and not llms.get("problem"):
        points += 20
    elif llms["present"]:
        points += 10
        issues.append({"severity": "warning", "code": "llms_txt_format", "message": llms["problem"],
                       "fix": "Start with '# Site name', a '> one-line summary' and '## Section' lists of "
                       "'- [Title](url): description' links."})
    else:
        issues.append({"severity": "warning", "code": "llms_txt_missing",
                       "message": "No /llms.txt found.",
                       "fix": "Publish a short Markdown overview at /llms.txt (llmstxt.org) listing your most "
                       "important pages. On WordPress the free Doruva SEO plugin generates it."})
    if entity["max_same_as"] >= 2:
        points += 20
    elif entity["entities"]:
        points += 10
        issues.append({"severity": "warning", "code": "entity_profiles_few",
                       "message": "The Organization/Person entity lists fewer than two sameAs profiles.",
                       "fix": "Add official profiles (LinkedIn, X, YouTube, GitHub, Wikipedia…) to sameAs so "
                       "AI assistants recognise who is behind the site."})
    else:
        issues.append({"severity": "warning", "code": "entity_missing",
                       "message": "No Organization or Person entity in the page's JSON-LD.",
                       "fix": "Add Organization (or Person) structured data with name, url, logo and sameAs "
                       "profiles, ideally on every page."})
    if access["blocked_training_crawlers"] and not access["blocked_answer_crawlers"]:
        issues.append({"severity": "info", "code": "training_blocked",
                       "message": "AI training crawlers are blocked while AI search crawlers are allowed.",
                       "fix": "No action needed if you want to opt out of model training but stay visible "
                       "in AI answers."})
    return points, issues


async def check(url: str, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """Full AI visibility report for a URL and its site."""
    status, text, robots_url = await robots.fetch_robots(url, client=client)
    access = crawler_access(status, text, robots.path_of(url))
    access["robots_url"] = robots_url
    access["robots_status"] = status

    origin = httpx.URL(url)
    llms_url = str(origin.copy_with(path="/llms.txt", query=None, fragment=None))
    res = await fetch(llms_url, client=client, max_bytes=MAX_LLMS_BYTES,
                      headers={"Accept": "text/markdown,text/plain;q=0.9,*/*;q=0.5"})
    llms = analyse_llms(res.status, res.content_type,
                        res.text() if res.status and 200 <= res.status < 300 else None)
    llms["url"] = llms_url

    page = await fetch(url, client=client, max_bytes=config.MAX_HTML_BYTES)
    html = page.text() if page.ok and page.is_html else ""
    entity = entity_info(html) if html else {"entities": [], "max_same_as": 0}
    snippets = snippet_controls(_meta_robots(html) if html else [], page.headers.get_list("x-robots-tag"))

    points, issues = score(access, llms, entity, snippets)
    return {
        "url": url,
        "final_url": page.final_url,
        "status": page.status,
        "score": points,
        "crawlers": access,
        "llms_txt": llms,
        "entity": entity,
        "snippet_controls": snippets,
        "issues": issues,
        "limitations": "Checks robots.txt rules, /llms.txt and this page's HTML. It cannot see firewall or CDN "
                       "rules (for example Cloudflare's AI crawler blocking) that reject AI user agents before "
                       "robots.txt is read.",
    }
