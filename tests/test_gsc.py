"""Search Console client tests with mocked HTTP (no live credentials needed)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from doruva_seo_mcp import gsc


@pytest.fixture(scope="module")
def keypair() -> tuple[str, Any]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    return pem, key.public_key()


@pytest.fixture
def sa_file(tmp_path: Path, keypair: tuple[str, Any]) -> Path:
    data = {"type": "service_account", "project_id": "p", "private_key_id": "kid123", "private_key": keypair[0],
            "client_email": "seo-bot@p.iam.gserviceaccount.com", "token_uri": "https://oauth2.googleapis.com/token"}
    path = tmp_path / "sa.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class FakeGoogle:
    def __init__(self, public_key: Any = None) -> None:
        self.public_key = public_key
        self.calls: list[httpx.Request] = []
        self.token_requests = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        url = str(request.url)
        if url == "https://oauth2.googleapis.com/token":
            self.token_requests += 1
            form = parse_qs(request.content.decode())
            if form["grant_type"][0] == "refresh_token":
                assert form["refresh_token"] == ["r-token"]
            else:
                claims = jwt.decode(form["assertion"][0], self.public_key, algorithms=["RS256"],
                                    audience="https://oauth2.googleapis.com/token")
                assert claims["iss"] == "seo-bot@p.iam.gserviceaccount.com"
                assert claims["scope"] == gsc.SCOPE
                assert jwt.get_unverified_header(form["assertion"][0])["kid"] == "kid123"
            return httpx.Response(200, json={"access_token": "ya29.test", "expires_in": 3599})
        assert request.headers["authorization"] == "Bearer ya29.test"
        if url.endswith("/webmasters/v3/sites"):
            return httpx.Response(200, json={"siteEntry": [
                {"siteUrl": "sc-domain:example.com", "permissionLevel": "siteFullUser"},
                {"siteUrl": "https://www.example.com/", "permissionLevel": "siteRestrictedUser"}]})
        if url.endswith("/searchAnalytics/query"):
            body = json.loads(request.content)
            assert body["dimensions"] == ["query", "page"]
            assert body["rowLimit"] == 10
            assert body["dimensionFilterGroups"][0]["filters"][0] == {
                "dimension": "page", "operator": "contains", "expression": "/blog/"}
            assert "sites/sc-domain%3Aexample.com/" in url
            return httpx.Response(200, json={"rows": [
                {"keys": ["doruva seo", "https://example.com/blog/a"], "clicks": 12, "impressions": 340,
                 "ctr": 0.0352941, "position": 4.27}], "responseAggregationType": "byPage"})
        if "urlInspection" in url:
            return httpx.Response(200, json={"inspectionResult": {
                "inspectionResultLink": "https://search.google.com/search-console/inspect?x",
                "indexStatusResult": {"verdict": "PASS", "coverageState": "Submitted and indexed",
                                      "robotsTxtState": "ALLOWED", "indexingState": "INDEXING_ALLOWED",
                                      "pageFetchState": "SUCCESSFUL", "googleCanonical": "https://example.com/a",
                                      "userCanonical": "https://example.com/a/", "crawledAs": "MOBILE"},
                "mobileUsabilityResult": {"verdict": "PASS", "issues": []}}})
        if url.endswith("/sitemaps"):
            return httpx.Response(200, json={"sitemap": [{"path": "https://example.com/sitemap.xml",
                                                          "isSitemapsIndex": True, "errors": "0", "warnings": "2",
                                                          "contents": [{"type": "web", "submitted": "120"}]}]})
        return httpx.Response(404, json={"error": {"message": "not found"}})


def test_not_configured_message() -> None:
    assert gsc.load_credentials({}) is None
    assert gsc.get_client() is None
    msg = gsc.not_configured()
    assert msg["configured"] is False and "service account" in msg["setup"]


def test_bad_credentials_file(tmp_path: Path) -> None:
    with pytest.raises(gsc.GSCError):
        gsc.load_credentials({"DORUVA_GSC_CREDENTIALS": str(tmp_path / "missing.json")})
    bad = tmp_path / "bad.json"
    bad.write_text('{"type": "external_account"}')
    with pytest.raises(gsc.GSCError):
        gsc.load_credentials({"GOOGLE_APPLICATION_CREDENTIALS": str(bad)})


async def test_service_account_flow(sa_file: Path, keypair: tuple[str, Any]) -> None:
    creds = gsc.load_credentials({"DORUVA_GSC_CREDENTIALS": str(sa_file)})
    assert creds is not None and creds.kind == "service_account"
    fake = FakeGoogle(keypair[1])
    client = gsc.GSCClient(creds, transport=httpx.MockTransport(fake))

    sites = await client.list_sites()
    assert sites["count"] == 2 and sites["service_account"].startswith("seo-bot@")

    data = await client.search_analytics("sc-domain:example.com", "2025-01-01", "2025-01-28", ["query", "page"],
                                         row_limit=10, filters=[{"dimension": "page", "operator": "contains",
                                                                 "expression": "/blog/"}])
    row = data["rows"][0]
    assert row["query"] == "doruva seo" and row["ctr_percent"] == 3.53 and row["position"] == 4.3

    insp = await client.inspect_url("sc-domain:example.com", "https://example.com/a")
    assert insp["verdict"] == "PASS" and insp["canonical_conflict"] is True
    assert insp["mobile_usability"]["verdict"] == "PASS"

    sm = await client.sitemaps("sc-domain:example.com")
    assert sm["sitemaps"][0]["warnings"] == 2 and sm["sitemaps"][0]["is_index"] is True

    # The access token is cached between calls.
    assert fake.token_requests == 1


async def test_refresh_token_flow() -> None:
    creds = gsc.load_credentials({"DORUVA_GSC_CLIENT_ID": "id", "DORUVA_GSC_CLIENT_SECRET": "s",
                                  "DORUVA_GSC_REFRESH_TOKEN": "r-token"})
    assert creds is not None and creds.kind == "refresh_token"
    client = gsc.GSCClient(creds, transport=httpx.MockTransport(FakeGoogle()))
    assert (await client.list_sites())["count"] == 2


async def test_permission_error_hint(sa_file: Path) -> None:
    creds = gsc.load_credentials({"DORUVA_GSC_CREDENTIALS": str(sa_file)})
    assert creds is not None

    def handler(request: httpx.Request) -> httpx.Response:
        if "oauth2" in str(request.url):
            return httpx.Response(200, json={"access_token": "ya29.test", "expires_in": 3600})
        return httpx.Response(403, json={"error": {"code": 403, "message": "User does not have sufficient "
                                                   "permission for site 'https://x.com/'."}})

    client = gsc.GSCClient(creds, transport=httpx.MockTransport(handler))
    with pytest.raises(gsc.GSCError) as exc:
        await client.sitemaps("https://x.com/")
    assert "seo-bot@p.iam.gserviceaccount.com" in str(exc.value)


async def test_token_error_and_validation(sa_file: Path) -> None:
    creds = gsc.load_credentials({"DORUVA_GSC_CREDENTIALS": str(sa_file)})
    assert creds is not None
    client = gsc.GSCClient(creds, transport=httpx.MockTransport(
        lambda r: httpx.Response(400, json={"error": "invalid_grant", "error_description": "Invalid JWT"})))
    with pytest.raises(gsc.GSCError, match="Invalid JWT"):
        await client.list_sites()
    with pytest.raises(gsc.GSCError, match="YYYY-MM-DD"):
        await client.search_analytics("sc-domain:x", "2025/01/01", "2025-01-02", ["query"])
    with pytest.raises(gsc.GSCError, match="unknown dimension"):
        await client.search_analytics("sc-domain:x", "2025-01-01", "2025-01-02", ["keyword"])


async def test_server_tools_without_credentials() -> None:
    from doruva_seo_mcp import server

    res = await server.gsc_list_sites()
    assert res["configured"] is False
    res = await server.gsc_search_analytics("sc-domain:x", "2025-01-01", "2025-01-02")
    assert res["configured"] is False
