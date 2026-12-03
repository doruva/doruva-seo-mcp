"""Entry point for the Doruva SEO Claude Desktop extension.

The server itself is the doruva-seo-mcp package from PyPI; this file only
cleans up optional settings that were left empty in the extension settings.
"""
import os

for _name in ("PAGESPEED_API_KEY", "DORUVA_GSC_CREDENTIALS", "DORUVA_SEO_ALLOW_PRIVATE"):
    _value = os.environ.get(_name, "").strip()
    # An optional field the user did not fill in may arrive empty or as the
    # unexpanded placeholder; treat both as "not set".
    if not _value or _value.startswith("${") or _value.lower() in ("false", "0", "undefined", "null"):
        os.environ.pop(_name, None)

from doruva_seo_mcp.server import main  # noqa: E402

if __name__ == "__main__":
    main()
