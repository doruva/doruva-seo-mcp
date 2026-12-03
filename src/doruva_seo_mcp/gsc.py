"""Google Search Console API (read-only).

Credentials, checked in this order:

1. DORUVA_GSC_CREDENTIALS or GOOGLE_APPLICATION_CREDENTIALS: path to a
   service account JSON key (or the JSON itself). An "authorized_user" file
   from ``gcloud auth application-default login`` also works.
2. DORUVA_GSC_CLIENT_ID + DORUVA_GSC_CLIENT_SECRET + DORUVA_GSC_REFRESH_TOKEN
   for an OAuth refresh token.

The service account's e-mail must be added as a user of the Search Console
property, otherwise the API answers 403.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
import jwt

from . import config

SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
TOKEN_URI = "https://oauth2.googleapis.com/token"
WEBMASTERS = "https://www.googleapis.com/webmasters/v3"
INSPECT_URL = "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect"

DIMENSIONS = {"query", "page", "country", "device", "date", "searchAppearance"}
OPERATORS = {"equals", "notEquals", "contains", "notContains", "includingRegex", "excludingRegex"}
SEARCH_TYPES = {"web", "image", "video", "news", "discover", "googleNews"}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

SETUP_MESSAGE = (
    "Google Search Console is not configured. To enable the gsc_* tools:\n"
    "1. In Google Cloud Console create a project, enable the 'Google Search Console API', and create a "
    "service account with a JSON key.\n"
    "2. In Search Console open Settings > Users and permissions for each property and add the service "
    "account e-mail (…@….iam.gserviceaccount.com) as a user (Restricted is enough).\n"
    "3. Set DORUVA_GSC_CREDENTIALS (or GOOGLE_APPLICATION_CREDENTIALS) to the JSON key path in your MCP "
    "client's env settings and restart the client.\n"
    "Alternatively set DORUVA_GSC_CLIENT_ID, DORUVA_GSC_CLIENT_SECRET and DORUVA_GSC_REFRESH_TOKEN."
)


class GSCError(Exception):
    pass


@dataclass
class Credentials:
    kind: str  # "service_account" or "refresh_token"
    data: dict[str, Any]
    source: str

    @property
    def identity(self) -> str | None:
        return self.data.get("client_email") if self.kind == "service_account" else None


def load_credentials(env: dict[str, str] | None = None) -> Credentials | None:
    env = dict(os.environ) if env is None else env
    for var in ("DORUVA_GSC_CREDENTIALS", "GOOGLE_APPLICATION_CREDENTIALS"):
        value = (env.get(var) or "").strip()
        if not value:
            continue
        if value.startswith("{"):
            raw = value
            source = f"{var} (inline JSON)"
        else:
            path = os.path.expanduser(value)
            try:
                with open(path, encoding="utf-8") as fh:
                    raw = fh.read(1024 * 1024)
            except OSError as exc:
                raise GSCError(f"{var} points to '{value}', which cannot be read: {exc.strerror}") from exc
            source = f"{var} ({path})"
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise GSCError(f"{var} is not valid JSON") from exc
        t = data.get("type")
        if t == "service_account":
            if not data.get("client_email") or not data.get("private_key"):
                raise GSCError(f"{var}: service account JSON lacks client_email or private_key")
            return Credentials("service_account", data, source)
        if t == "authorized_user":
            return Credentials("refresh_token", data, source)
        raise GSCError(f"{var}: unsupported credential type '{t}' (use a service account key)")
    cid = env.get("DORUVA_GSC_CLIENT_ID")
    secret = env.get("DORUVA_GSC_CLIENT_SECRET")
    refresh = env.get("DORUVA_GSC_REFRESH_TOKEN")
    if cid and secret and refresh:
        return Credentials("refresh_token", {"client_id": cid, "client_secret": secret, "refresh_token": refresh},
                           "DORUVA_GSC_CLIENT_ID/SECRET/REFRESH_TOKEN")
    return None


def make_assertion(creds: Credentials, now: int | None = None) -> str:
    """Signed JWT for the OAuth 2.0 service account flow (RFC 7523)."""
    now = int(now if now is not None else time.time())
    claims = {
        "iss": creds.data["client_email"],
        "scope": SCOPE,
        "aud": creds.data.get("token_uri") or TOKEN_URI,
        "iat": now,
        "exp": now + 3600,
    }
    headers = {"kid": creds.data["private_key_id"]} if creds.data.get("private_key_id") else None
    return jwt.encode(claims, creds.data["private_key"], algorithm="RS256", headers=headers)


class GSCClient:
    def __init__(self, creds: Credentials, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.creds = creds
        self._transport = transport
        self._token: str | None = None
        self._expires = 0.0

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self._transport, timeout=httpx.Timeout(60.0, connect=15.0),
                                 headers={"User-Agent": config.USER_AGENT})

    async def token(self, client: httpx.AsyncClient) -> str:
        if self._token and time.time() < self._expires - 60:
            return self._token
        if self.creds.kind == "service_account":
            uri = self.creds.data.get("token_uri") or TOKEN_URI
            form = {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": make_assertion(self.creds)}
        else:
            uri = self.creds.data.get("token_uri") or TOKEN_URI
            form = {"grant_type": "refresh_token", "client_id": self.creds.data["client_id"],
                    "client_secret": self.creds.data["client_secret"],
                    "refresh_token": self.creds.data["refresh_token"]}
        if not uri.startswith("https://"):
            raise GSCError("token_uri must be an https URL")
        resp = await client.post(uri, data=form)
        if resp.status_code != 200:
            try:
                detail = resp.json()
                msg = detail.get("error_description") or detail.get("error") or resp.text[:200]
            except ValueError:
                msg = resp.text[:200]
            raise GSCError(f"could not obtain an access token ({resp.status_code}): {msg}")
        data = resp.json()
        self._token = data["access_token"]
        self._expires = time.time() + float(data.get("expires_in", 3600))
        return self._token

    async def request(self, method: str, url: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        async with self._client() as client:
            tok = await self.token(client)
            resp = await client.request(method, url, json=body, headers={"Authorization": f"Bearer {tok}"})
        if resp.status_code == 200:
            return resp.json() if resp.content else {}
        try:
            err = resp.json().get("error", {})
            msg = err.get("message") or resp.text[:300]
        except ValueError:
            msg = resp.text[:300]
        hint = ""
        if resp.status_code == 403:
            who = self.creds.identity
            hint = (f" Add {who} as a user of this property in Search Console (Settings > Users and permissions),"
                    " and check that the Search Console API is enabled for the Cloud project." if who else
                    " Check that this Google account has access to the property.")
        elif resp.status_code == 404:
            hint = (" Check the site_url format: 'https://www.example.com/' for URL-prefix properties or "
                    "'sc-domain:example.com' for domain properties.")
        elif resp.status_code == 429:
            hint = " Search Console API quota exceeded; try again later."
        raise GSCError(f"Search Console API returned {resp.status_code}: {msg}.{hint}")

    async def list_sites(self) -> dict[str, Any]:
        data = await self.request("GET", f"{WEBMASTERS}/sites")
        sites = [{"site_url": s.get("siteUrl"), "permission": s.get("permissionLevel")}
                 for s in data.get("siteEntry", [])]
        return {"sites": sites, "count": len(sites), "credentials": self.creds.source,
                "service_account": self.creds.identity}

    async def search_analytics(self, site_url: str, start_date: str, end_date: str, dimensions: list[str],
                               row_limit: int = 100, filters: list[dict[str, str]] | None = None,
                               search_type: str = "web", start_row: int = 0) -> dict[str, Any]:
        for d in (start_date, end_date):
            if not _DATE.match(d or ""):
                raise GSCError(f"dates must be YYYY-MM-DD, got '{d}'")
        if start_date > end_date:
            raise GSCError("start_date is after end_date")
        dims = list(dimensions or ["query"])
        bad = [d for d in dims if d not in DIMENSIONS]
        if bad:
            raise GSCError(f"unknown dimension(s) {bad}; use {sorted(DIMENSIONS)}")
        if search_type not in SEARCH_TYPES:
            raise GSCError(f"search_type must be one of {sorted(SEARCH_TYPES)}")
        body: dict[str, Any] = {
            "startDate": start_date,
            "endDate": end_date,
            "dimensions": dims,
            "rowLimit": max(1, min(int(row_limit), 25000)),
            "startRow": max(0, int(start_row)),
            "type": search_type,
        }
        if filters:
            group = []
            for f in filters:
                dim = f.get("dimension")
                op = f.get("operator", "equals")
                expr = f.get("expression")
                if dim not in DIMENSIONS or op not in OPERATORS or not expr:
                    raise GSCError(f"invalid filter {f}; need dimension, operator ({sorted(OPERATORS)}), expression")
                group.append({"dimension": dim, "operator": op, "expression": expr})
            body["dimensionFilterGroups"] = [{"groupType": "and", "filters": group}]
        data = await self.request("POST", f"{WEBMASTERS}/sites/{quote(site_url, safe='')}/searchAnalytics/query",
                                  body)
        rows = []
        totals = {"clicks": 0.0, "impressions": 0.0}
        for r in data.get("rows", []):
            row = dict(zip(dims, r.get("keys", [])))
            row.update({
                "clicks": r.get("clicks", 0),
                "impressions": r.get("impressions", 0),
                "ctr_percent": round(float(r.get("ctr", 0)) * 100, 2),
                "position": round(float(r.get("position", 0)), 1),
            })
            totals["clicks"] += row["clicks"]
            totals["impressions"] += row["impressions"]
            rows.append(row)
        return {
            "site_url": site_url,
            "start_date": start_date,
            "end_date": end_date,
            "dimensions": dims,
            "search_type": search_type,
            "row_count": len(rows),
            "totals_of_returned_rows": totals,
            "rows": rows,
            "response_aggregation": data.get("responseAggregationType"),
            "note": "Search Console data lags by about 2-3 days; anonymised queries are omitted from rows.",
        }

    async def inspect_url(self, site_url: str, url: str, language: str = "en-US") -> dict[str, Any]:
        data = await self.request("POST", INSPECT_URL,
                                  {"inspectionUrl": url, "siteUrl": site_url, "languageCode": language})
        res = data.get("inspectionResult", {})
        idx = res.get("indexStatusResult", {})
        out: dict[str, Any] = {
            "url": url,
            "site_url": site_url,
            "inspection_link": res.get("inspectionResultLink"),
            "verdict": idx.get("verdict"),
            "coverage_state": idx.get("coverageState"),
            "indexing_state": idx.get("indexingState"),
            "robots_txt_state": idx.get("robotsTxtState"),
            "page_fetch_state": idx.get("pageFetchState"),
            "last_crawl_time": idx.get("lastCrawlTime"),
            "crawled_as": idx.get("crawledAs"),
            "google_canonical": idx.get("googleCanonical"),
            "user_canonical": idx.get("userCanonical"),
            "sitemaps": idx.get("sitemap", []),
            "referring_urls": idx.get("referringUrls", []),
        }
        if idx.get("googleCanonical") and idx.get("userCanonical") and idx["googleCanonical"] != idx["userCanonical"]:
            out["canonical_conflict"] = True
        if "mobileUsabilityResult" in res:
            mu = res["mobileUsabilityResult"]
            out["mobile_usability"] = {"verdict": mu.get("verdict"), "issues": mu.get("issues", [])}
        if "richResultsResult" in res:
            rr = res["richResultsResult"]
            out["rich_results"] = {
                "verdict": rr.get("verdict"),
                "detected": [{"type": d.get("richResultType"),
                              "issues": [i for it in d.get("items", []) for i in it.get("issues", [])]}
                             for d in rr.get("detectedItems", [])],
            }
        if "ampResult" in res:
            out["amp"] = {"verdict": res["ampResult"].get("verdict")}
        return out

    async def sitemaps(self, site_url: str) -> dict[str, Any]:
        data = await self.request("GET", f"{WEBMASTERS}/sites/{quote(site_url, safe='')}/sitemaps")
        items = []
        for s in data.get("sitemap", []):
            items.append({
                "path": s.get("path"),
                "type": s.get("type"),
                "is_index": s.get("isSitemapsIndex"),
                "is_pending": s.get("isPending"),
                "last_submitted": s.get("lastSubmitted"),
                "last_downloaded": s.get("lastDownloaded"),
                "errors": int(s.get("errors", 0) or 0),
                "warnings": int(s.get("warnings", 0) or 0),
                "contents": [{"type": c.get("type"), "submitted": c.get("submitted")} for c in s.get("contents", [])],
            })
        return {"site_url": site_url, "count": len(items), "sitemaps": items}


_client_cache: GSCClient | None = None


def get_client(transport: httpx.AsyncBaseTransport | None = None) -> GSCClient | None:
    """Return a client for the configured credentials, or None if not configured."""
    global _client_cache
    creds = load_credentials()
    if creds is None:
        return None
    if transport is not None:
        return GSCClient(creds, transport)
    if _client_cache is None or _client_cache.creds.data != creds.data:
        _client_cache = GSCClient(creds)
    return _client_cache


def not_configured() -> dict[str, Any]:
    return {"configured": False, "error": "Search Console credentials are not configured.", "setup": SETUP_MESSAGE}
