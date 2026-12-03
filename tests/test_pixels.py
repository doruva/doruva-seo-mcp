from __future__ import annotations

from doruva_seo_mcp.pixels import char_width, description_width, text_width, title_width


def test_known_widths() -> None:
    # Arial: 'W' is 944/1000 em, 'i' is 222/1000 em.
    assert text_width("W", 1000) == 944
    assert text_width("i", 1000) == 222
    assert title_width("") == 0
    assert title_width(None) == 0


def test_title_scale() -> None:
    # 10 x 'a' at 20px: 10 * 556 * 20 / 1000 = 111.2 -> 111
    assert title_width("a" * 10) == 111
    assert description_width("a" * 10) == round(10 * 556 * 14 / 1000)


def test_wide_letters_exceed_limit_sooner() -> None:
    assert title_width("W" * 40) > 580
    assert title_width("i" * 100) < 580


def test_accented_and_cjk() -> None:
    assert char_width("é") == char_width("e")
    assert char_width("Ş") == char_width("S")
    assert char_width("ı") == 278
    assert char_width("漢") == 1000
    assert char_width("́") == 0  # combining mark


def test_realistic_title() -> None:
    w = title_width("Blog Tool, Publishing Platform, and CMS | WordPress.org")
    assert 480 < w < 560
