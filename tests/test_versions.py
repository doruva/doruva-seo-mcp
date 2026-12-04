"""Every file that carries the release version must agree, or CI (uv sync --locked) and publishing fail."""

import json
import re
from pathlib import Path

from doruva_seo_mcp import __version__

ROOT = Path(__file__).resolve().parent.parent


def test_versions_match():
    pyproject = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(1)
    lock = re.search(r'name = "doruva-seo-mcp"\nversion = "([^"]+)"', (ROOT / "uv.lock").read_text(encoding="utf-8"))
    server = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / "mcpb" / "manifest.json").read_text(encoding="utf-8"))
    mcpb_pin = (ROOT / "mcpb" / "pyproject.toml").read_text(encoding="utf-8")

    assert lock, "doruva-seo-mcp missing from uv.lock"
    found = {
        "pyproject.toml": pyproject,
        "uv.lock (run `uv lock`)": lock.group(1),
        "server.json": server["version"],
        "server.json packages": server["packages"][0]["version"],
        "mcpb/manifest.json": manifest["version"],
    }
    assert all(v == __version__ for v in found.values()), f"__version__ is {__version__}: {found}"
    assert f"doruva-seo-mcp=={__version__}" in mcpb_pin, "mcpb/pyproject.toml pins another version"
