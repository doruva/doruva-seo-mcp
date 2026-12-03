from __future__ import annotations

import socket
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fixture_site import FixtureServer


@pytest.fixture(scope="session")
def site() -> Iterator[FixtureServer]:
    server = FixtureServer().start()
    yield server
    server.stop()


@pytest.fixture
def allow_private(monkeypatch: pytest.MonkeyPatch) -> None:
    """Integration tests talk to 127.0.0.1, which is blocked by default."""
    monkeypatch.setenv("DORUVA_SEO_ALLOW_PRIVATE", "1")


@pytest.fixture(autouse=True)
def _no_private_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DORUVA_SEO_ALLOW_PRIVATE", raising=False)
    for var in ("DORUVA_GSC_CREDENTIALS", "GOOGLE_APPLICATION_CREDENTIALS", "DORUVA_GSC_CLIENT_ID",
                "DORUVA_GSC_CLIENT_SECRET", "DORUVA_GSC_REFRESH_TOKEN", "PAGESPEED_API_KEY"):
        monkeypatch.delenv(var, raising=False)


_online: bool | None = None


def is_online() -> bool:
    global _online
    if _online is None:
        try:
            with socket.create_connection(("wordpress.org", 443), timeout=5):
                _online = True
        except OSError:
            _online = False
    return _online


@pytest.fixture
def online() -> None:
    if not is_online():
        pytest.skip("no internet connection")
