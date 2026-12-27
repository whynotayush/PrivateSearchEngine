#!/usr/bin/env python3
"""Generate crisp multi-platform PNG/ICO/ICNS icons matching frontend/public/icon.svg."""

from __future__ import annotations

import struct
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent


def _draw_mark(size: int, *, rounded: bool = True, scale: float = 1.0) -> Image.Image:
    """Render the Private Search Engine shield + magnifier icon at 4x supersampling."""
    ss = 4
    canvas_size = size * ss
    img = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    bg_color = (29, 78, 216, 255)  # #1d4ed8
    fg_color = (255, 255, 255, 255)

    if rounded:
        radius = round(canvas_size * (16 / 64))
        draw.rounded_rectangle((0, 0, canvas_size - 1, canvas_size - 1), radius=radius, fill=bg_color)
    elif scale == 1.0:
        draw.rectangle((0, 0, canvas_size, canvas_size), fill=bg_color)

    # Coordinate helper mapped from 64x64 SVG viewBox centered with optional safe-zone scale.
    def pt(x: float, y: float) -> tuple[float, float]:
        cx = 32.0 + (x - 32.0) * scale
        cy = 32.0 + (y - 32.0) * scale
        return (cx / 64.0 * canvas_size, cy / 64.0 * canvas_size)

    def sw(w: float) -> int:
        return max(1, round(w * scale / 64.0 * canvas_size))

    # Shield outline approximating SVG path: M32 13L18 19v11c0 9.6 5.9 18.2 14 21 8.1-2.8 14-11.4 14-21V19L32 13z
    shield_pts = [pt(32, 13), pt(18, 19), pt(18, 30)]
    for i in range(1, 13):
        t = i / 12.0
        # Cubic Bezier left lower curve from (18,30) -> (32,51)
        x = (1 - t) ** 3 * 18 + 3 * (1 - t) ** 2 * t * 18 + 3 * (1 - t) * t**2 * 23.9 + t**3 * 32
        y = (1 - t) ** 3 * 30 + 3 * (1 - t) ** 2 * t * 39.6 + 3 * (1 - t) * t**2 * 48.2 + t**3 * 51
        shield_pts.append(pt(x, y))
    for i in range(1, 13):
        t = i / 12.0
        x = (1 - t) ** 3 * 32 + 3 * (1 - t) ** 2 * t * 40.1 + 3 * (1 - t) * t**2 * 46 + t**3 * 46
        y = (1 - t) ** 3 * 51 + 3 * (1 - t) ** 2 * t * 48.2 + 3 * (1 - t) * t**2 * 39.6 + t**3 * 30
        shield_pts.append(pt(x, y))
    shield_pts.append(pt(46, 19))
    draw.polygon(shield_pts, outline=fg_color)
    stroke_w = sw(3.5)
    for i in range(len(shield_pts)):
        p1 = shield_pts[i]
        p2 = shield_pts[(i + 1) % len(shield_pts)]
        draw.line((p1, p2), fill=fg_color, width=stroke_w)
        r = stroke_w / 2.0
        draw.ellipse((p1[0] - r, p1[1] - r, p1[0] + r, p1[1] + r), fill=fg_color)

    # Magnifying glass circle centered at (30, 30) radius 6.5
    c_x, c_y = pt(30, 30)
    rad = 6.5 * scale / 64.0 * canvas_size
    draw.ellipse(
        (c_x - rad, c_y - rad, c_x + rad, c_y + rad),
        outline=fg_color,
        width=sw(3.2),
    )

    # Magnifying glass handle from (35, 35) to (40.5, 40.5) with round caps
    h1 = pt(35, 35)
    h2 = pt(40.5, 40.5)
    hw = sw(3.2)
    draw.line((h1, h2), fill=fg_color, width=hw)
    hr = hw / 2.0
    for hx, hy in (h1, h2):
        draw.ellipse((hx - hr, hy - hr, hx + hr, hy + hr), fill=fg_color)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def _draw_foreground_transparent(size: int, scale: float = 0.66) -> Image.Image:
    """Transparent foreground layer for Android adaptive icons."""
    img = _draw_mark(size, rounded=False, scale=scale)
    # Remove background pixels (#1d4ed8) because rounded=False with scale!=1.0 keeps alpha=0!
    return img


def _write_icns(path: Path, png_by_type: dict[bytes, bytes]) -> None:
    """Write a standards-compliant macOS ICNS container holding PNG icon chunks."""
    chunks = bytearray()
    for ostype, data in png_by_type.items():
        chunks.extend(ostype)
        chunks.extend(struct.pack(">I", 8 + len(data)))
        chunks.extend(data)
    total = 8 + len(chunks)
    path.write_bytes(b"icns" + struct.pack(">I", total) + bytes(chunks))


def _png_bytes(img: Image.Image) -> bytes:
    import io

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def main() -> None:
    # 1. PWA icons
    pub = ROOT / "frontend" / "public"
    pub.mkdir(parents=True, exist_ok=True)
    icon_192 = _draw_mark(192, rounded=True, scale=1.0)
    icon_512 = _draw_mark(512, rounded=True, scale=1.0)
    icon_maskable_512 = _draw_mark(512, rounded=False, scale=0.72)
    # Fill solid blue behind maskable icon (since scale != 1.0 leaves alpha=0 background)
    mask_bg = Image.new("RGBA", (512, 512), (29, 78, 216, 255))
    mask_bg.alpha_composite(icon_maskable_512)
    icon_192.save(pub / "icon-192.png", format="PNG", optimize=True)
    icon_512.save(pub / "icon-512.png", format="PNG", optimize=True)
    mask_bg.save(pub / "icon-maskable-512.png", format="PNG", optimize=True)

    # 2. Tauri v2 desktop icons
    tauri_icons = ROOT / "src-tauri" / "icons"
    tauri_icons.mkdir(parents=True, exist_ok=True)
    icon_32 = _draw_mark(32, rounded=True, scale=1.0)
    icon_128 = _draw_mark(128, rounded=True, scale=1.0)
    icon_256 = _draw_mark(256, rounded=True, scale=1.0)
    icon_1024 = _draw_mark(1024, rounded=True, scale=1.0)
    icon_32.save(tauri_icons / "32x32.png", format="PNG", optimize=True)
    icon_128.save(tauri_icons / "128x128.png", format="PNG", optimize=True)
    icon_256.save(tauri_icons / "128x128@2x.png", format="PNG", optimize=True)
    icon_512.save(tauri_icons / "icon.png", format="PNG", optimize=True)

    # Windows multi-size ICO
    icon_256.save(
        tauri_icons / "icon.ico",
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    # macOS ICNS (PNG payloads supported since macOS 10.7+)
    _write_icns(
        tauri_icons / "icon.icns",
        {
            b"ic07": _png_bytes(icon_128),
            b"ic08": _png_bytes(icon_256),
            b"ic09": _png_bytes(icon_512),
            b"ic10": _png_bytes(icon_1024),
        },
    )

    # 3. Android launcher icons (adaptive foreground + legacy density fallbacks)
    res_dir = ROOT / "android" / "app" / "src" / "main" / "res"
    drawable_dir = res_dir / "drawable-nodpi"
    drawable_dir.mkdir(parents=True, exist_ok=True)
    fg_432 = _draw_foreground_transparent(432, scale=0.68)
    fg_432.save(drawable_dir / "ic_launcher_foreground.png", format="PNG", optimize=True)

    densities = {
        "mipmap-mdpi": 48,
        "mipmap-hdpi": 72,
        "mipmap-xhdpi": 96,
        "mipmap-xxhdpi": 144,
        "mipmap-xxxhdpi": 192,
    }
    for folder, px in densities.items():
        d = res_dir / folder
        d.mkdir(parents=True, exist_ok=True)
        legacy = _draw_mark(px, rounded=True, scale=1.0)
        legacy.save(d / "ic_launcher.png", format="PNG", optimize=True)

        # Round icon mask
        round_img = _draw_mark(px, rounded=False, scale=0.78)
        bg = Image.new("RGBA", (px, px), (0, 0, 0, 0))
        mask = Image.new("L", (px, px), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, px - 1, px - 1), fill=255)
        circle = Image.new("RGBA", (px, px), (29, 78, 216, 255))
        circle.alpha_composite(round_img)
        bg.paste(circle, (0, 0), mask)
        bg.save(d / "ic_launcher_round.png", format="PNG", optimize=True)

    print("ICONS_GENERATED_OK")


if __name__ == "__main__":
    main()
