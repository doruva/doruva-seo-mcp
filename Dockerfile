# Runs the published doruva-seo-mcp package over stdio.
# Used by MCP catalogues such as Glama to inspect the server.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN pip install "doruva-seo-mcp==1.0.0" \
    && useradd --create-home --uid 10001 app

USER app
WORKDIR /home/app

ENTRYPOINT ["doruva-seo-mcp"]
