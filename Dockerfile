# Doruva SEO MCP container image.
#   docker run -i --rm ghcr.io/doruva/doruva-seo-mcp                    # stdio, for MCP clients
#   docker run -p 8000:8000 ghcr.io/doruva/doruva-seo-mcp --http        # hosted mode on /mcp
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

LABEL org.opencontainers.image.title="Doruva SEO MCP" \
      org.opencontainers.image.description="MCP server with SEO tools: page audits, crawls, schema, robots.txt, sitemaps, redirects, PageSpeed and Search Console." \
      org.opencontainers.image.source="https://github.com/doruva/doruva-seo-mcp" \
      org.opencontainers.image.url="https://doruva.com" \
      org.opencontainers.image.vendor="Doruva" \
      org.opencontainers.image.licenses="GPL-2.0-or-later"

COPY pyproject.toml README.md LICENSE /src/
COPY src /src/src
RUN pip install /src && rm -rf /src && useradd --create-home --uid 10001 app

USER app
WORKDIR /home/app
EXPOSE 8000
ENTRYPOINT ["doruva-seo-mcp"]
