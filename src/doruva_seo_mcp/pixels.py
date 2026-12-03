"""Approximate rendered width of snippet text in Arial.

Google truncates titles and descriptions by pixel width, not by character
count. The table holds Arial advance widths in 1/1000 em, so the estimate is
close for Latin text and rough for everything else.
"""

from __future__ import annotations

import unicodedata

TITLE_FONT_PX = 20
DESC_FONT_PX = 14
TITLE_MAX_PX = 580
DESC_MAX_PX = 920

_ARIAL = {
    " ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667, "'": 191, "(": 333, ")": 333,
    "*": 389, "+": 584, ",": 278, "-": 333, ".": 278, "/": 278, ":": 278, ";": 278, "<": 584, "=": 584,
    ">": 584, "?": 556, "@": 1015, "[": 278, "\\": 278, "]": 278, "^": 469, "_": 556, "`": 333, "{": 334,
    "|": 260, "}": 334, "~": 584,
    "A": 667, "B": 667, "C": 722, "D": 722, "E": 667, "F": 611, "G": 778, "H": 722, "I": 278, "J": 500,
    "K": 667, "L": 556, "M": 833, "N": 722, "O": 778, "P": 667, "Q": 778, "R": 722, "S": 667, "T": 611,
    "U": 722, "V": 667, "W": 944, "X": 667, "Y": 667, "Z": 611,
    "a": 556, "b": 556, "c": 500, "d": 556, "e": 556, "f": 278, "g": 556, "h": 556, "i": 222, "j": 222,
    "k": 500, "l": 222, "m": 833, "n": 556, "o": 556, "p": 556, "q": 556, "r": 333, "s": 500, "t": 278,
    "u": 556, "v": 500, "w": 722, "x": 500, "y": 500, "z": 500,
    # Common punctuation outside ASCII.
    "–": 556, "—": 1000, "‘": 222, "’": 222, "“": 333, "”": 333,
    "•": 350, "…": 1000, " ": 278, "·": 278, "«": 556, "»": 556,
    "€": 556, "£": 556, "©": 737, "®": 737, "™": 1000, "ß": 611,
    "ı": 278, "æ": 889, "Æ": 1000, "ø": 611, "Ø": 778, "œ": 944, "Œ": 1000,
}
for _d in "0123456789":
    _ARIAL[_d] = 556

_DEFAULT = 556


def char_width(ch: str) -> int:
    """Advance width of one character in 1/1000 em."""
    w = _ARIAL.get(ch)
    if w is not None:
        return w
    cat = unicodedata.category(ch)
    if cat in ("Mn", "Me", "Cf"):
        return 0
    # Accented Latin letters take the width of their base letter.
    base = unicodedata.normalize("NFD", ch)[0]
    if base != ch and base in _ARIAL:
        return _ARIAL[base]
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 1000
    return _DEFAULT


def text_width(text: str | None, font_px: int) -> int:
    """Estimated width of ``text`` in pixels at ``font_px`` Arial."""
    if not text:
        return 0
    return round(sum(char_width(c) for c in text) * font_px / 1000)


def title_width(text: str | None) -> int:
    return text_width(text, TITLE_FONT_PX)


def description_width(text: str | None) -> int:
    return text_width(text, DESC_FONT_PX)
