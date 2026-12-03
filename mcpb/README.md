# Claude Desktop extension (MCPB)

This folder is the source of `doruva-seo-mcp-<version>.mcpb`, a one-click Claude Desktop extension.

- `manifest.json`: MCPB manifest (v0.4, `uv` server type). Claude Desktop installs the dependencies with uv.
- `pyproject.toml`: depends on the published `doruva-seo-mcp` package, pinned to the same version.
- `src/server.py`: entry point. Unset optional settings are cleared before the server starts.

Build: zip `manifest.json`, `pyproject.toml`, `icon.png` and `src/server.py` into `dist/doruva-seo-mcp-<version>.mcpb`
(or run `npx @anthropic-ai/mcpb pack mcpb`). When releasing a new version, update the version in
`manifest.json` and `pyproject.toml` here too.
