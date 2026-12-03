# Privacy

Doruva SEO MCP runs locally on your computer as a process started by your MCP client. It has no servers of
its own and collects nothing.

## What it does not do

- No telemetry, analytics, crash reporting or update checks.
- No accounts, no cookies, no tracking identifiers.
- Nothing is stored on disk: results are returned to your MCP client and kept only in memory while a tool
  runs.

## Network requests

The server makes network requests only when a tool is called, and only to:

| Destination | When |
| --- | --- |
| The URLs and sites you (or your AI assistant) ask about, including their `robots.txt` and sitemaps, and the hosts they redirect to | `audit_page`, `crawl_site`, `validate_schema` (with `url`), `check_robots`, `check_sitemap`, `check_redirects` |
| `www.googleapis.com` (PageSpeed Insights API) | `pagespeed`. Google receives the URL being tested and, if set, your `PAGESPEED_API_KEY`. |
| `oauth2.googleapis.com`, `www.googleapis.com`, `searchconsole.googleapis.com` | `gsc_*` tools, only when you have configured Search Console credentials. Google receives your property URLs and the queries you run. |

Requests to websites identify themselves with the user agent
`DoruvaSEO-MCP/<version> (+https://github.com/doruva/doruva-seo-mcp)`. Sites you audit will see your IP
address in their logs, as with any visit.

Google's handling of API requests is covered by the
[Google Privacy Policy](https://policies.google.com/privacy) and the
[Google APIs Terms of Service](https://developers.google.com/terms).

## Credentials

Your PageSpeed API key and Search Console credentials are read from environment variables (or the key file
they point to) on your machine. They are sent only to Google's endpoints listed above, never logged and never
included in tool output. The Search Console tools request the read-only scope
`https://www.googleapis.com/auth/webmasters.readonly`.

## Your AI assistant

Tool results are passed to the AI assistant you use (for example Claude, ChatGPT/Codex or a model in
Cursor). What that provider does with the conversation is governed by its own privacy policy.

## Contact

Questions: open an issue at https://github.com/doruva/doruva-seo-mcp/issues or visit https://doruva.com.
