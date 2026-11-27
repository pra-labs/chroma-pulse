"""Album artwork caching and vivid RGBIC color palette extraction."""

from __future__ import annotations

import asyncio
import colorsys
import hashlib
import io
import logging
import os
import re
import urllib.request
from pathlib import Path
from typing import Optional

from PIL import Image

logger = logging.getLogger(__name__)

_env_cache_dir = os.environ.get("CHROMA_CACHE_DIR", "").strip()
CACHE_DIR = (
    Path(_env_cache_dir) / "art"
    if _env_cache_dir
    else Path(__file__).resolve().parent / ".cache" / "art"
)
DEFAULT_PALETTE: list[tuple[int, int, int]] = [
    (255, 64, 129),
    (64, 196, 255),
    (179, 136, 255),
    (255, 171, 64),
]


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    """Convert an (r, g, b) tuple to uppercase #RRGGBB hex."""
    r, g, b = (max(0, min(255, int(c))) for c in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def boost_color(
    rgb: tuple[int, int, int],
    min_saturation: float = 0.85,
    value: float = 1.0,
) -> tuple[int, int, int]:
    """Boost color saturation in HSV space for vivid RGBIC LED output."""
    r, g, b = (max(0, min(255, c)) / 255.0 for c in rgb)
    h, s, _ = colorsys.rgb_to_hsv(r, g, b)
    boosted_s = max(s, max(0.0, min(1.0, min_saturation)))
    boosted_v = max(0.0, min(1.0, value))
    nr, ng, nb = colorsys.hsv_to_rgb(h, boosted_s, boosted_v)
    return (int(round(nr * 255)), int(round(ng * 255)), int(round(nb * 255)))


def hue_shifted_accent(
    rgb: tuple[int, int, int],
    shift_deg: float = 52.0,
) -> tuple[int, int, int]:
    """Return a vivid hue-shifted (+45 to +60 deg in HSV) accent color."""
    r, g, b = (max(0, min(255, int(c))) / 255.0 for c in rgb)
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    shifted_h = (h + (shift_deg / 360.0)) % 1.0
    vivid_s = max(s, 0.85)
    vivid_v = max(v, 0.90)
    nr, ng, nb = colorsys.hsv_to_rgb(shifted_h, vivid_s, vivid_v)
    return (int(round(nr * 255)), int(round(ng * 255)), int(round(nb * 255)))


def format_swatch(rgb: tuple[int, int, int]) -> dict:
    """Format an RGB tuple into the API swatch payload."""
    clamped = (max(0, min(255, int(rgb[0]))), max(0, min(255, int(rgb[1]))), max(0, min(255, int(rgb[2]))))
    return {"hex": rgb_to_hex(clamped), "rgb": list(clamped)}


def _is_usable_pixel(r: int, g: int, b: int) -> bool:
    """Filter out near-black, pure white, and low-saturation grays."""
    h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    _ = h
    if v < 0.14:
        return False
    if v > 0.92 and s < 0.15:
        return False
    if s < 0.18:
        return False
    return True


def _color_distance_sq(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> int:
    """Squared Euclidean distance in RGB space."""
    return (c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2


def _extract_raw_swatches(image_bytes: bytes) -> list[tuple[int, int, int]]:
    """Extract 4 unboosted representative swatches (Primary Dominant + 3 accents)."""
    with Image.open(io.BytesIO(image_bytes)) as img:
        rgb_img = img.convert("RGB")
        rgb_img.thumbnail((96, 96), Image.Resampling.LANCZOS)
        pixels = list(rgb_img.getdata())

    filtered = [px for px in pixels if _is_usable_pixel(*px)]

    # Monochrome / low-contrast fallback: relax saturation/value gates.
    if len(filtered) < max(16, len(pixels) // 40):
        relaxed = [
            px
            for px in pixels
            if 25 < max(px) and min(px) < 235
        ]
        filtered = relaxed if len(relaxed) >= 8 else pixels

    if not filtered:
        return list(DEFAULT_PALETTE)

    # Quantize filtered pixels via Pillow median-cut into up to 16 clusters.
    sample_img = Image.new("RGB", (len(filtered), 1))
    sample_img.putdata(filtered)
    quantized = sample_img.quantize(colors=16, method=Image.Quantize.MEDIANCUT)
    palette_data = quantized.getpalette() or []
    counts = quantized.getcolors(maxcolors=16) or []

    clusters: list[tuple[int, tuple[int, int, int]]] = []
    for count, idx in counts:
        base = idx * 3
        if base + 2 < len(palette_data):
            rgb = (palette_data[base], palette_data[base + 1], palette_data[base + 2])
            clusters.append((count, rgb))

    clusters.sort(key=lambda item: item[0], reverse=True)
    if not clusters:
        return list(DEFAULT_PALETTE)

    # Primary dominant is the most frequent filtered cluster.
    chosen: list[tuple[int, int, int]] = [clusters[0][1]]
    remaining = [rgb for _, rgb in clusters[1:]]

    # Greedily select 3 secondary accents balancing frequency and color separation.
    while len(chosen) < 4 and remaining:
        min_sep_sq = 9000 if len(chosen) == 1 else 3600
        eligible = [
            (i, candidate)
            for i, candidate in enumerate(remaining)
            if min(_color_distance_sq(candidate, c) for c in chosen) >= min_sep_sq
        ]
        pool = eligible if eligible else list(enumerate(remaining))
        best_idx = pool[0][0]
        best_score = -1.0
        for i, candidate in pool:
            min_dist = min(_color_distance_sq(candidate, c) for c in chosen)
            # Favor distinct hues while still respecting earlier (more frequent) clusters.
            freq_weight = 1.0 / (1.0 + i * 0.35)
            score = min_dist * freq_weight
            if score > best_score:
                best_score = score
                best_idx = i
        chosen.append(remaining.pop(best_idx))

    # Ensure monochrome or <2-distinct-color covers still yield a vivid secondary accent.
    if len(chosen) >= 2:
        _, s0, _ = colorsys.rgb_to_hsv(*(c / 255.0 for c in chosen[0]))
        _, s1, _ = colorsys.rgb_to_hsv(*(c / 255.0 for c in chosen[1]))
        is_monochrome = s0 < 0.15 and s1 < 0.15
        too_close = _color_distance_sq(chosen[0], chosen[1]) < 2400
        if is_monochrome or too_close:
            chosen[1] = hue_shifted_accent(chosen[0])

    # Pad to 4 swatches if the cover was nearly a single solid color.
    while len(chosen) < 4:
        chosen.append(hue_shifted_accent(chosen[0], shift_deg=52.0 * len(chosen)))

    return chosen[:4]


class ColorEngine:
    """Downloads, caches, and extracts vivid 4-swatch palettes from album art."""

    def __init__(self, cache_dir: Path = CACHE_DIR) -> None:
        self._cache_dir = cache_dir
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._raw_palette_cache: dict[str, list[tuple[int, int, int]]] = {}
        self._image_bytes_cache: dict[str, bytes] = {}

    @staticmethod
    def _cache_key(track_id: str) -> str:
        safe = re.sub(r"[^a-zA-Z0-9._-]", "_", track_id)
        if len(safe) > 80:
            safe = hashlib.sha256(track_id.encode("utf-8")).hexdigest()[:32]
        return safe

    def _disk_path(self, track_id: str) -> Path:
        return self._cache_dir / f"{self._cache_key(track_id)}.jpg"

    def get_cached_artwork_path(self, track_id: str) -> Optional[Path]:
        """Return the cached artwork file path for a track_id if it exists on disk."""
        if not track_id:
            return None
        jpg_path = self._disk_path(track_id)
        if jpg_path.exists():
            return jpg_path
        legacy_path = self._cache_dir / f"{self._cache_key(track_id)}.img"
        if legacy_path.exists():
            return legacy_path
        return None

    def _download_sync(self, url: str) -> bytes:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "chroma-pulse/1.0"},
        )
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            return resp.read()

    async def _save_image_bytes(self, track_id: str, data: bytes) -> None:
        self._image_bytes_cache[track_id] = data
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(self._disk_path(track_id).write_bytes, data)

    async def _get_image_bytes(self, track_id: str, artwork_url: Optional[str]) -> Optional[bytes]:
        if track_id in self._image_bytes_cache:
            return self._image_bytes_cache[track_id]

        existing = self.get_cached_artwork_path(track_id)
        if existing is not None:
            data = await asyncio.to_thread(existing.read_bytes)
            self._image_bytes_cache[track_id] = data
            return data

        if not artwork_url:
            return None

        data = await asyncio.to_thread(self._download_sync, artwork_url)
        await self._save_image_bytes(track_id, data)
        return data

    async def get_palette(
        self,
        track_id: Optional[str],
        artwork_url: Optional[str] = None,
        min_saturation: float = 0.85,
        artwork_data: Optional[bytes] = None,
    ) -> list[dict]:
        """Return 4 boosted {hex, rgb} swatches for the given track."""
        cache_key = (
            hashlib.sha256(f"{track_id}|{artwork_url}".encode("utf-8")).hexdigest()[:24]
            if (track_id and artwork_url)
            else track_id
        )
        if not cache_key:
            raw_swatches = list(DEFAULT_PALETTE)
        elif artwork_data:
            try:
                await self._save_image_bytes(cache_key, artwork_data)
                if cache_key in self._raw_palette_cache:
                    raw_swatches = self._raw_palette_cache[cache_key]
                else:
                    raw_swatches = await asyncio.to_thread(_extract_raw_swatches, artwork_data)
                    self._raw_palette_cache[cache_key] = raw_swatches
            except Exception as exc:
                logger.warning("Failed to extract palette from artwork_data for %s: %s", cache_key, exc)
                raw_swatches = list(DEFAULT_PALETTE)
        elif cache_key in self._raw_palette_cache:
            raw_swatches = self._raw_palette_cache[cache_key]
        else:
            try:
                image_bytes = await self._get_image_bytes(cache_key, artwork_url)
                if image_bytes:
                    raw_swatches = await asyncio.to_thread(_extract_raw_swatches, image_bytes)
                    self._raw_palette_cache[cache_key] = raw_swatches
                else:
                    raw_swatches = list(DEFAULT_PALETTE)
            except Exception as exc:
                logger.warning("Failed to extract palette for %s: %s", cache_key, exc)
                raw_swatches = list(DEFAULT_PALETTE)

        return [
            format_swatch(boost_color(rgb, min_saturation=min_saturation, value=1.0))
            for rgb in raw_swatches
        ]
