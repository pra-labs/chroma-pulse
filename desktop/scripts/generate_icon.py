#!/usr/bin/env python3
"""Generate macOS app icon (.png, .icns) and menu bar tray template icons for Chroma Pulse."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT_DIR = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT_DIR / "assets"

BG_COLOR = (10, 10, 12, 255)  # #0A0A0C
STOP_CYAN = (38, 214, 255)    # #26D6FF
STOP_MAGENTA = (255, 38, 126) # #FF267E
STOP_AMBER = (255, 174, 38)   # #FFAE26


def _lerp_color(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def _create_neon_gradient(size: int) -> Image.Image:
    """Create a diagonal 3-stop neon gradient (#26D6FF -> #FF267E -> #FFAE26)."""
    base = Image.new("RGB", (256, 256))
    pixels = base.load()
    for y in range(256):
        for x in range(256):
            t = (x + y) / 510.0
            if t < 0.5:
                pixels[x, y] = _lerp_color(STOP_CYAN, STOP_MAGENTA, t * 2.0)
            else:
                pixels[x, y] = _lerp_color(STOP_MAGENTA, STOP_AMBER, (t - 0.5) * 2.0)
    return base.resize((size, size), Image.Resampling.BICUBIC).convert("RGBA")


def _create_squircle_mask(size: int, radius_ratio: float = 0.225) -> Image.Image:
    """Create a smooth anti-aliased rounded-rectangle alpha mask."""
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    radius = int(round(size * radius_ratio))
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    return mask


def generate_app_icon(output_path: Path, target_size: int = 1024) -> None:
    """Render the 1024x1024 macOS squircle icon."""
    ss = target_size * 2  # 2x supersampling for crisp anti-aliasing
    cx = cy = ss / 2.0

    # Deep obsidian background
    canvas = Image.new("RGBA", (ss, ss), BG_COLOR)
    gradient = _create_neon_gradient(ss)

    # Soft radial inner glow
    glow_mask = Image.new("L", (ss, ss), 0)
    glow_draw = ImageDraw.Draw(glow_mask)
    glow_radius = int(ss * 0.34)
    glow_draw.ellipse(
        (cx - glow_radius, cy - glow_radius, cx + glow_radius, cy + glow_radius),
        fill=95,
    )
    glow_mask = glow_mask.filter(ImageFilter.GaussianBlur(radius=ss * 0.11))
    glow_layer = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    glow_layer.paste(gradient, (0, 0), glow_mask)
    canvas = Image.alpha_composite(canvas, glow_layer)

    # Ring + central kinetic audio waveform mask
    shape_mask = Image.new("L", (ss, ss), 0)
    draw = ImageDraw.Draw(shape_mask)

    ring_radius = ss * 0.325
    ring_width = int(round(ss * 0.044))
    draw.ellipse(
        (cx - ring_radius, cy - ring_radius, cx + ring_radius, cy + ring_radius),
        outline=255,
        width=ring_width,
    )

    # 5-bar kinetic audio waveform centered inside the ring
    bar_heights = [0.14, 0.28, 0.40, 0.24, 0.16]
    bar_width = ss * 0.038
    bar_gap = ss * 0.030
    total_w = len(bar_heights) * bar_width + (len(bar_heights) - 1) * bar_gap
    start_x = cx - total_w / 2.0

    for i, h_ratio in enumerate(bar_heights):
        bh = ss * h_ratio
        x0 = start_x + i * (bar_width + bar_gap)
        x1 = x0 + bar_width
        y0 = cy - bh / 2.0
        y1 = cy + bh / 2.0
        draw.rounded_rectangle((x0, y0, x1, y1), radius=bar_width / 2.0, fill=255)

    # Neon outer/inner bloom around the ring and waveform
    neon_bloom_mask = shape_mask.filter(ImageFilter.GaussianBlur(radius=ss * 0.028))
    bloom_alpha = neon_bloom_mask.point(lambda p: int(p * 0.55))
    bloom_layer = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    bloom_layer.paste(gradient, (0, 0), bloom_alpha)
    canvas = Image.alpha_composite(canvas, bloom_layer)

    # Crisp foreground gradient ring + waveform
    fg_layer = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    fg_layer.paste(gradient, (0, 0), shape_mask)
    canvas = Image.alpha_composite(canvas, fg_layer)

    # Subtle obsidian inner rim highlight
    rim_mask = Image.new("L", (ss, ss), 0)
    rim_draw = ImageDraw.Draw(rim_mask)
    rim_radius = int(round(ss * 0.225))
    rim_draw.rounded_rectangle(
        (1, 1, ss - 2, ss - 2),
        radius=rim_radius,
        outline=28,
        width=max(2, int(ss * 0.003)),
    )
    rim_layer = Image.new("RGBA", (ss, ss), (255, 255, 255, 0))
    rim_layer.putalpha(rim_mask)
    canvas = Image.alpha_composite(canvas, rim_layer)

    # Apply macOS squircle alpha mask (~22.5% corner radius)
    squircle_mask = _create_squircle_mask(ss, radius_ratio=0.225)
    final_alpha = ImageChops.multiply(canvas.getchannel("A"), squircle_mask)
    canvas.putalpha(final_alpha)

    icon = canvas.resize((target_size, target_size), Image.Resampling.LANCZOS)
    icon.save(output_path, format="PNG")


def generate_icns(png_path: Path, icns_path: Path) -> None:
    """Convert icon.png into an .iconset and build icon.icns via iconutil."""
    iconset_dir = png_path.parent / "icon.iconset"
    if iconset_dir.exists():
        shutil.rmtree(iconset_dir)
    iconset_dir.mkdir(parents=True, exist_ok=True)

    specs = [
        ("icon_16x16.png", 16),
        ("icon_16x16@2x.png", 32),
        ("icon_32x32.png", 32),
        ("icon_32x32@2x.png", 64),
        ("icon_128x128.png", 128),
        ("icon_128x128@2x.png", 256),
        ("icon_256x256.png", 256),
        ("icon_256x256@2x.png", 512),
        ("icon_512x512.png", 512),
        ("icon_512x512@2x.png", 1024),
    ]

    with Image.open(png_path) as src:
        src_rgba = src.convert("RGBA")
        for filename, px in specs:
            resized = src_rgba.resize((px, px), Image.Resampling.LANCZOS)
            resized.save(iconset_dir / filename, format="PNG")

    try:
        subprocess.run(
            ["iconutil", "-c", "icns", str(iconset_dir), "-o", str(icns_path)],
            check=True,
        )
    finally:
        if iconset_dir.exists():
            shutil.rmtree(iconset_dir)


def generate_tray_template(output_path: Path, target_size: int) -> None:
    """Render a crisp monochrome black-on-transparent macOS tray template icon."""
    ss = target_size * 4  # 4x supersampling for clean menu bar edges
    cx = cy = ss / 2.0

    mask = Image.new("L", (ss, ss), 0)
    draw = ImageDraw.Draw(mask)

    # Outer ring with ~14% padding
    ring_radius = ss * 0.36
    ring_width = max(1, int(round(ss * 0.085)))
    draw.ellipse(
        (cx - ring_radius, cy - ring_radius, cx + ring_radius, cy + ring_radius),
        outline=255,
        width=ring_width,
    )

    # 3-bar pulse waveform centered inside the ring
    bar_heights = [0.22, 0.40, 0.26]
    bar_width = ss * 0.085
    bar_gap = ss * 0.065
    total_w = len(bar_heights) * bar_width + (len(bar_heights) - 1) * bar_gap
    start_x = cx - total_w / 2.0

    for i, h_ratio in enumerate(bar_heights):
        bh = ss * h_ratio
        x0 = start_x + i * (bar_width + bar_gap)
        x1 = x0 + bar_width
        y0 = cy - bh / 2.0
        y1 = cy + bh / 2.0
        draw.rounded_rectangle((x0, y0, x1, y1), radius=bar_width / 2.0, fill=255)

    img = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    img.putalpha(mask)
    tray_icon = img.resize((target_size, target_size), Image.Resampling.LANCZOS)
    tray_icon.save(output_path, format="PNG")


def main() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    icon_png = ASSETS_DIR / "icon.png"
    icon_icns = ASSETS_DIR / "icon.icns"
    tray_1x = ASSETS_DIR / "trayTemplate.png"
    tray_2x = ASSETS_DIR / "trayTemplate@2x.png"

    generate_app_icon(icon_png, target_size=1024)
    generate_icns(icon_png, icon_icns)
    generate_tray_template(tray_1x, target_size=22)
    generate_tray_template(tray_2x, target_size=44)

    for path in (icon_png, icon_icns, tray_1x, tray_2x):
        size_bytes = path.stat().st_size
        print(f"Generated {path} ({size_bytes} bytes)")


if __name__ == "__main__":
    main()
