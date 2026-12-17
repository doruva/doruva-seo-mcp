# Privacy

Last updated: 3 December 2026

Doruva SEO MCP can be used in two ways:

- **Local:** the server runs on your computer as a process started by your MCP client. It has no servers of
  its own and collects nothing. Everything below except "Hosted server" applies.
- **Hosted:** Doruva runs the same server at `https://mcp.doruva.com/seo` so it can be added to Claude and
  other clients as a remote connector. See [Hosted server](#hosted-server).

## What it does not do

- No telemetry, analytics, crash reporting or update checks.
- No accounts, no cookies, no tracking identifiers.
- Nothing is stored on disk: results are returned to your MCP client and kept only in memory while a tool
  runs.

## Network requests

The server makes network requests only when a tool is called, and only to:

| Destination | When |
| --- | --- |
| The URLs and sites you (or your AI assistant) ask about, including their `robots.txt` and sitemaps, and the hosts they redirect to | `audit_page`, `crawl_site`, `validate_schema` (with `url`), `check_robots`, `check_sitemap`, `check_redirects`, `check_ai_visibility` (also fetches `/llms.txt`) |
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

## Hosted server

The hosted server at `https://mcp.doruva.com/seo` is operated by Doruva and reached through Cloudflare.

- **What it processes:** the tool calls your MCP client sends, which contain the URLs you ask about and tool
  options. It fetches those public pages (and their robots.txt, sitemaps and redirect targets) and returns the
  results to your client. Only the public, read-only tools are available; the Search Console tools are not
  offered on the hosted server, and private or local network addresses are always refused.
- **What it stores:** nothing. Requests, URLs and results are not written to disk or logged. To enforce
  fair-use rate limits the server keeps, in memory only, the times of recent calls per client IP address for
  at most one hour; this data is lost when the server restarts and is never shared. Error logs, if any,
  contain technical messages only and are rotated within days.
- **Who else receives data:** Cloudflare, Inc. carries the traffic between your client and the server
  ([Cloudflare privacy policy](https://www.cloudflare.com/privacypolicy/)). Websites you audit see requests
  from Doruva's server with the user agent above. The `pagespeed` tool sends the URL being tested to Google
  using Doruva's API key ([Google Privacy Policy](https://policies.google.com/privacy)).
- **No accounts, no tracking, no selling or sharing** of data, and no use of your data for advertising or
  model training.
- **Retention:** none beyond the in-memory rate-limit window described above.
- **Children:** the service is intended for website owners and professionals, not for children under 16.

## Changes

Material changes to this policy are recorded in this file's history on GitHub and in the
[changelog](CHANGELOG.md).

## Contact

Doruva, Istanbul, Türkiye. Email: bilgi@doruva.com. Issues: https://github.com/doruva/doruva-seo-mcp/issues.
Website: https://doruva.com.
