# Installing Doruva SEO MCP (for AI agents)

Doruva SEO MCP is published on PyPI as `doruva-seo-mcp`. There is nothing to clone or build.

## Option 1: local server (recommended for agents)

Requires [uv](https://docs.astral.sh/uv/). Add this entry to the client's MCP settings:

```json
{
  "mcpServers": {
    "doruva-seo": {
      "command": "uvx",
      "args": ["doruva-seo-mcp"]
    }
  }
}
```

If `uvx` is not available, `pip install doruva-seo-mcp` and use `"command": "doruva-seo-mcp"` with no arguments.

Optional environment variables (add an `"env"` object to the entry):

- `PAGESPEED_API_KEY`: a Google API key with the PageSpeed Insights API enabled. Without it the `pagespeed` tool uses Google's shared anonymous quota.
- `DORUVA_GSC_CREDENTIALS` (or `GOOGLE_APPLICATION_CREDENTIALS`): path to a Google service account JSON key that has access to the Search Console property, for the four Search Console tools. The README explains the setup and the OAuth alternative.
- `DORUVA_SEO_ALLOW_PRIVATE=1`: allow checking localhost and private network sites (off by default).

## Option 2: hosted server, no install

Clients that support remote (Streamable HTTP) servers can use `https://mcp.doruva.com/seo` with no authentication. The hosted server offers the 7 public tools, with rate limits.

## Check that it works

Call `check_robots` with `{"url": "https://example.com"}`. It should return a JSON report with `"allowed": true`.
