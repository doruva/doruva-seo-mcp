"""Render the 1280x640 social preview banner (.github/assets/social-preview.png).

Usage: python make_banner.py --icon icon-256.png --fonts DIR [--out social-preview.png]
DIR must contain Geist.ttf and GeistMono.ttf (variable fonts).
"""

from __future__ import annotations

import argparse
import contextlib
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

W, H = 1280, 640
INK = (11, 15, 20)
GREEN = (22, 199, 132)
TEXT = (236, 241, 245)
MUTED = (146, 160, 173)
CARD = (17, 23, 30)
CARD_EDGE = (36, 46, 56)


def font(path: Path, size: int, weight: str = "Regular") -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(path), size)
    with contextlib.suppress(OSError, ValueError):
        f.set_variation_by_name(weight)
    return f


def glow(size: tuple[int, int], center: tuple[int, int], radius: int, color: tuple[int, int, int],
         strength: int) -> Image.Image:
    layer = Image.new("RGB", size, (0, 0, 0))
    d = ImageDraw.Draw(layer)
    cx, cy = center
    d.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=tuple(c * strength // 255 for c in color))
    return layer.filter(ImageFilter.GaussianBlur(radius // 2))


def icon_with_alpha(path: Path, size: int) -> Image.Image:
    """The brand icon is on white; turn white into transparency."""
    src = Image.open(path).convert("RGB").resize((size, size), Image.LANCZOS)
    out = Image.new("RGBA", src.size)
    px_in = src.load()
    px_out = out.load()
    for y in range(src.height):
        for x in range(src.width):
            r, g, b = px_in[x, y]
            a = min(255, int((255 - min(r, g, b)) * 2.4))
            if a == 0:
                px_out[x, y] = (0, 0, 0, 0)
                continue
            k = a / 255
            un = tuple(max(0, min(255, int((c - 255 * (1 - k)) / k))) for c in (r, g, b))
            px_out[x, y] = (*un, a)
    return out


def chip(d: ImageDraw.ImageDraw, x: int, y: int, label: str, f: ImageFont.FreeTypeFont, accent: bool) -> int:
    tw = int(d.textlength(label, font=f))
    w, h = tw + 36, 44
    fill = (16, 48, 38) if accent else (22, 29, 37)
    edge = GREEN if accent else CARD_EDGE
    d.rounded_rectangle((x, y, x + w, y + h), radius=22, fill=fill, outline=edge, width=2)
    d.text((x + 18, y + h // 2), label, font=f, fill=GREEN if accent else TEXT, anchor="lm")
    return x + w + 12


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--icon", required=True, type=Path)
    ap.add_argument("--fonts", required=True, type=Path)
    ap.add_argument("--out", type=Path, default=Path(__file__).with_name("social-preview.png"))
    args = ap.parse_args()
    sans = args.fonts / "Geist.ttf"
    mono = args.fonts / "GeistMono.ttf"

    img = Image.new("RGB", (W, H), INK)
    img = ImageChops.add(img, glow((W, H), (140, 90), 380, GREEN, 70))
    img = ImageChops.add(img, glow((W, H), (1120, 600), 420, GREEN, 55))

    # Faint grid for texture.
    grid = Image.new("RGB", (W, H), (0, 0, 0))
    gd = ImageDraw.Draw(grid)
    for x in range(0, W, 40):
        gd.line((x, 0, x, H), fill=(7, 9, 11))
    for y in range(0, H, 40):
        gd.line((0, y, W, y), fill=(7, 9, 11))
    img = ImageChops.add(img, grid)
    d = ImageDraw.Draw(img)

    # Brand mark and name.
    ic = icon_with_alpha(args.icon, 76)
    img.paste(ic, (72, 70), ic)
    d.text((164, 108), "Doruva", font=font(sans, 34, "SemiBold"), fill=TEXT, anchor="lm")

    # Title and tagline.
    d.text((72, 236), "Doruva SEO MCP", font=font(sans, 62, "Bold"), fill=TEXT, anchor="ls")
    tag = font(sans, 27, "Regular")
    d.text((72, 290), "SEO tools for AI assistants.", font=tag, fill=MUTED, anchor="ls")
    d.text((72, 328), "Audits, crawls, schema, robots.txt, sitemaps,", font=tag, fill=MUTED, anchor="ls")
    d.text((72, 366), "PageSpeed and Search Console over MCP.", font=tag, fill=MUTED, anchor="ls")

    cf = font(sans, 22, "Medium")
    x = 72
    for i, label in enumerate(["Free", "GPLv2", "MCP"]):
        x = chip(d, x, 410, label, cf, accent=(i == 2))
    d.text((72, 560), "uvx doruva-seo-mcp", font=font(mono, 24, "Medium"), fill=GREEN, anchor="ls")
    d.text((72, 592), "Claude · Codex · Cursor · VS Code", font=font(sans, 20, "Regular"), fill=MUTED,
           anchor="ls")

    # Terminal card with a tool call and its result.
    cx0, cy0, cx1, cy1 = 676, 72, 1216, 568
    shadow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(shadow).rounded_rectangle((cx0, cy0 + 14, cx1, cy1 + 14), radius=22, fill=150)
    shadow = shadow.filter(ImageFilter.GaussianBlur(22))
    img.paste(Image.new("RGB", (W, H), (0, 0, 0)), (0, 0), shadow)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((cx0, cy0, cx1, cy1), radius=20, fill=CARD, outline=CARD_EDGE, width=2)
    d.rounded_rectangle((cx0, cy0, cx1, cy0 + 50), radius=20, fill=(22, 29, 37))
    d.rectangle((cx0 + 2, cy0 + 30, cx1 - 2, cy0 + 50), fill=(22, 29, 37))
    d.line((cx0, cy0 + 50, cx1, cy0 + 50), fill=CARD_EDGE, width=2)
    for i, col in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        d.ellipse((cx0 + 22 + i * 24, cy0 + 18, cx0 + 36 + i * 24, cy0 + 32), fill=col)
    d.text(((cx0 + cx1) // 2, cy0 + 25), "doruva-seo · MCP", font=font(sans, 18, "Medium"), fill=MUTED,
           anchor="mm")

    m = font(mono, 20, "Regular")
    mb = font(mono, 20, "SemiBold")
    lx, ly, lh = cx0 + 28, cy0 + 82, 31
    d.text((lx, ly), "> audit_page", font=mb, fill=GREEN, anchor="ls")
    d.text((lx + int(d.textlength("> audit_page", font=mb)), ly), '("https://example.com/")', font=m,
           fill=TEXT, anchor="ls")
    rows = [
        ("status", "200 · 184 ms", TEXT),
        ("title", "54 chars · 498 px", TEXT),
        ("canonical", "self", TEXT),
        ("indexable", "yes", GREEN),
        ("h1", "1 · outline ok", TEXT),
        ("schema", "Organization, Article", TEXT),
    ]
    y = ly + lh + 12
    for key, val, col in rows:
        d.text((lx, y), key, font=m, fill=MUTED, anchor="ls")
        d.text((lx + 150, y), val, font=m, fill=col, anchor="ls")
        y += lh
    y += 10
    d.line((lx, y - 18, cx1 - 28, y - 18), fill=CARD_EDGE, width=1)
    issues = [
        ((255, 189, 46), "warning", "description_short"),
        ((255, 189, 46), "warning", "img_alt_missing (3)"),
        ((120, 170, 255), "notice", "twitter_card_missing"),
    ]
    for col, sev, code in issues:
        d.ellipse((lx, y - 14, lx + 10, y - 4), fill=col)
        d.text((lx + 22, y), sev, font=m, fill=col, anchor="ls")
        d.text((lx + 150, y), code, font=m, fill=TEXT, anchor="ls")
        y += lh
    y += 14
    d.text((lx, y), "> check_robots", font=mb, fill=GREEN, anchor="ls")
    d.text((lx + int(d.textlength("> check_robots", font=mb)), y), '("/wp-admin/")', font=m, fill=TEXT,
           anchor="ls")
    y += lh + 6
    d.text((lx, y), "allowed", font=m, fill=MUTED, anchor="ls")
    d.text((lx + 150, y), "no · Disallow: /wp-admin/", font=m, fill=(255, 120, 110), anchor="ls")

    img.save(args.out, optimize=True)
    print(f"wrote {args.out} ({img.size[0]}x{img.size[1]})")


if __name__ == "__main__":
    main()
