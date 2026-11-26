#!/usr/bin/python3
"""Render Quorate's favicons and app icons from the SVG marks with Chrome (Playwright), so they match the SVGs.

  python3 src/brand/tools/render-icons.py

Writes src/brand/icons/:
  quorate-<size>.png, quorate-dod-<size>.png            the mark alone, transparent (16 ... 512)
  quorate-app-<size>.png, quorate-dod-app-<size>.png    the mark on a rounded tile (app / touch icons)
  quorate.ico, quorate-dod.ico                          16, 32 and 48 px PNGs in one .ico
  quorate-lockup*.png                                   mark + wordmark, 640 px wide (Cockpit login badge)
Dev tool only; needs python3 with playwright and /usr/bin/google-chrome.
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BRAND = Path(__file__).resolve().parents[1]
OUT = BRAND / "icons"
SIZES = [16, 24, 32, 48, 64, 96, 128, 180, 192, 256, 384, 512]
TILE = {
    "quorate": ("#0B0E14", "#1C2333"),     # consumer-dark bg -> surface_2
    "quorate-dod": ("#0E1113", "#1E2327"),  # dod-dark bg -> surface_2
}


def mark_html(svg: str, size: int, tile: tuple[str, str] | None) -> str:
    inner = svg
    if tile is None:
        # small sizes: drop the padding so the mark fills the square (viewBox 64, ring spans ~6..58)
        box = "4 4 56 56" if size <= 32 else "0 0 64 64"
        inner = svg.replace('viewBox="0 0 64 64"', f'viewBox="{box}"')
        return (f"<html><body style='margin:0;background:transparent'>"
                f"<div style='width:{size}px;height:{size}px'>{inner.replace('<svg ', f'<svg width={size} height={size} ')}</div>"
                f"</body></html>")
    a, b = tile
    pad = round(size * 0.17)
    radius = round(size * 0.225)
    m = size - 2 * pad
    inner = svg.replace("<svg ", f"<svg width={m} height={m} ")
    return (f"<html><body style='margin:0;background:transparent'>"
            f"<div style='width:{size}px;height:{size}px;border-radius:{radius}px;display:grid;place-items:center;"
            f"background:radial-gradient(120% 120% at 20% 10%, {b} 0%, {a} 70%);"
            f"box-shadow: inset 0 0 0 {max(1, size // 128)}px rgba(255,255,255,.08)'>{inner}</div>"
            f"</body></html>")


def optimize(png: bytes) -> bytes:
    """Re-save losslessly with zlib optimisation (Pillow, when present)."""
    try:
        import io
        from PIL import Image
    except ImportError:
        return png
    out = io.BytesIO()
    Image.open(io.BytesIO(png)).save(out, "PNG", optimize=True)
    return min(png, out.getvalue(), key=len)


def ico(pngs: list[tuple[int, bytes]]) -> bytes:
    header = struct.pack("<HHH", 0, 1, len(pngs))
    entries, data = b"", b""
    offset = 6 + 16 * len(pngs)
    for size, png in pngs:
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    return header + entries + data


def main() -> int:
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/google-chrome")
        page = browser.new_page(device_scale_factor=1)
        for name, svg_file in (("quorate", "quorate-mark.svg"), ("quorate-dod", "quorate-mark-dod.svg")):
            svg = (BRAND / svg_file).read_text()
            small = {}
            for size in SIZES:
                for kind, tile in (("", None), ("-app", TILE[name])):
                    page.set_viewport_size({"width": size, "height": size})
                    page.set_content(mark_html(svg, size, tile))
                    png = optimize(page.screenshot(omit_background=True,
                                                    clip={"x": 0, "y": 0, "width": size, "height": size}))
                    (OUT / f"{name}{kind}-{size}.png").write_bytes(png)
                    if not kind and size in (16, 32, 48):
                        small[size] = png
            (OUT / f"{name}.ico").write_bytes(ico(sorted(small.items())))
        # lockups (mark + wordmark) for the Cockpit login page, 2x for sharp screens
        for lockup in ("quorate-lockup", "quorate-lockup-dod", "quorate-lockup-ink", "quorate-lockup-dod-ink"):
            svg = (BRAND / f"{lockup}.svg").read_text()
            vb = [float(x) for x in svg.split('viewBox="', 1)[1].split('"', 1)[0].split()]
            h = round(640 * vb[3] / vb[2])
            page.set_viewport_size({"width": 640, "height": h})
            page.set_content("<html><body style='margin:0;background:transparent'>"
                             + svg.replace("<svg ", f"<svg width=640 height={h} ") + "</body></html>")
            png = optimize(page.screenshot(omit_background=True, clip={"x": 0, "y": 0, "width": 640, "height": h}))
            (OUT / f"{lockup}.png").write_bytes(png)
        browser.close()
    print(f"wrote {len(list(OUT.iterdir()))} files to {OUT.relative_to(BRAND.parents[1])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
