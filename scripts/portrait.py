#!/usr/bin/env python3
r"""
portrait.py - turn a photo into a terminal-style text portrait. Needs only Pillow and numpy.

Usage:  python portrait.py IMAGE --crop x0,y0,x1,y1 --cols N [options]
The portrait is printed to stdout; --txt and --png also save it.

Pipeline (every step can be tuned or switched off from the command line):
  1. load, apply EXIF orientation, crop to --crop (pixels, or fractions 0-1 of width/height)
  2. --bg remove (default): cut the person out of a busy backdrop. Seeds are dark pixels
     (hair) and warm, saturated pixels (skin, an orange flag); they are closed, hole-filled
     (the bottom edge counts as "inside", so a white shirt enclosed by the seeds is kept) and
     only the blob crossing the middle of the crop is kept. Background cells become blank, so
     the figure reads cleanly on a dark card. --mask lets you supply your own white-on-black
     mask; --bg keep skips the cut-out; --bg flat puts one flat tone (--bg-level, optional
     --vignette) behind the subject instead; --debug-mask shows what was kept.
  3. greyscale (--grey luma, or red for the black-and-white "red filter" look) -> median
     --smooth -> levels stretch on the subject's own 1st/99th percentiles -> CLAHE
     (contrast-limited adaptive histogram equalisation, subject pixels only; --clahe, --tiles)
     -> --detail (local contrast at the scale of a few characters: eyes, brows, mouth) ->
     --gamma -> optional --rim (a thin bright band inside the silhouette so dark hair keeps
     its outline on a dark card)
  4. area-resample to the character grid. Terminal cells are about twice as tall as wide, so
     rows = cols * (crop_h / crop_w) * char_aspect (0.5 by default). Use about 0.42 for a
     GitHub code block (line height 1.45) or whatever your SVG's advance / line height is.
  5. map to characters (--mode):
       shape      structure-aware ASCII (after Alex Harri's "ASCII characters are not
                  pixels"): each cell is sampled as a 2 x 4 grid of sub-cells (--sub) and gets
                  the character whose own ink pattern is nearest, so outlines come out as
                  / \ | _ ( ) instead of a blurred tone. --flat T sends cells whose sub-cells
                  differ by less than T to a plain density ramp, which keeps skin and cloth
                  calm. --charset quiet (punctuation only) | symbols | full | your own.
       ascii      density ramp (--ramp short " .:-=+*#%@" | medium | long | your own).
                  By default the ramp is calibrated: characters are sorted by the ink they
                  really have in the rendering font and quantised against those measured
                  levels (in Consolas "-" has less ink than ":", "+" more than "*", and the
                  ramp jumps from 0.34 at "+" to 0.67 at "#"). --no-calibrate gives the classic
                  evenly spaced mapping.
       blocks     shade blocks " ░▒▓█" with Floyd-Steinberg error diffusion
       halfblock  "▀▄█", 1 x 2 dots per cell, 1-bit dithered
       braille    U+2800-U+28FF, 2 x 4 dots per cell, 1-bit Atkinson dithering: the most
                  photographic. Text needs a font with braille glyphs (Consolas has none, so
                  browsers fall back to another font); --svg draws the dots itself.
     --tone-gamma maps brightness to ink (coverage = value ** tone_gamma); defaults per mode.
     For a dark background bright pixels get dense characters and a space (U+2800 in braille)
     is reserved for the background. --invert flips this for dark text on a light background.

Examples, on the head-and-shoulders crop kept in this repo (scripts/data/portrait-source.png,
205 x 244 px, cut from the photo behind the GitHub avatar):
  python scripts/portrait.py scripts/data/portrait-source.png --cols 44 --mode braille --rim 0.6
  python scripts/portrait.py scripts/data/portrait-source.png --cols 56 --mode shape --flat 0.35
  python scripts/portrait.py scripts/data/portrait-source.png --cols 48 --ramp short --png out.png
  python scripts/portrait.py scripts/data/portrait-source.png --cols 44 --mode braille --rim 0.6 \
      --txt face.txt --svg face.svg     (the SVG draws braille as real dots, font-independent)
The card uses the braille mode; scripts/make_assets.py runs it with the exact settings.
"""
from __future__ import annotations

import argparse
import sys
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

# Ramps run from "no ink" to "most ink". On a dark background that means dark -> bright.
RAMPS = {
    # classic 10-level ramp
    "short": " .:-=+*#%@",
    # jp2a's default ramp, de-duplicated
    "medium": " .',;:clodxkO0KXNWM",
    # Paul Bourke's 70-level ramp, reversed, without the backtick (so a line can never start a
    # Markdown code fence)
    "long": " .'^\",:;Il!i><~+_-?][}{1)(|\\/tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$",
    # shade blocks
    "blocks": " \u2591\u2592\u2593\u2588",
}

# Character sets for --mode shape (structure-aware matching). Backticks are never used, so a
# portrait can sit inside a Markdown code fence.
SHAPE_SETS = {
    # punctuation only: reads as a drawing rather than as text
    "quiet": " .,:;'\"-_=+*^~!|/\\()<>#%@&",
    # adds brackets, braces and a few round letters and digits
    "symbols": " .,:;'\"-_=+*^~!|/\\()[]{}<>?#%@&oO08",
    # every printable ASCII character except the backtick
    "full": "".join(chr(c) for c in range(32, 127) if chr(c) != "`"),
}

# per-mode defaults for options left unset on the command line
MODE_DEFAULTS = {
    "ascii": dict(tone_gamma=0.6, floor=0.0),
    "shape": dict(tone_gamma=0.8, floor=0.0),
    "blocks": dict(tone_gamma=1.3, floor=0.0),
    "halfblock": dict(tone_gamma=1.2, floor=0.2),
    "braille": dict(tone_gamma=1.2, floor=0.2),   # floor keeps a sparse texture in dark hair
}

FONT_CANDIDATES = [
    "C:/Windows/Fonts/consola.ttf",
    "C:/Windows/Fonts/DejaVuSansMono.ttf",
    "C:/Windows/Fonts/LiberationMono-Regular.ttf",
    "/System/Library/Fonts/SFNSMono.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
]

GREY_MIX = {
    "luma": (0.299, 0.587, 0.114),
    # mostly red: skin reads lighter and smoother (the red-filter trick from black-and-white
    # photography) and blue reflections on glasses go dark
    "red": (0.75, 0.25, 0.0),
}

BRAILLE_BITS = [(0, 0, 0x01), (0, 1, 0x02), (0, 2, 0x04), (1, 0, 0x08),
                (1, 1, 0x10), (1, 2, 0x20), (0, 3, 0x40), (1, 3, 0x80)]  # (dx, dy, bit)


# --------------------------------------------------------------------------- image helpers
def load_image(path: str) -> Image.Image:
    with Image.open(path) as im:
        return ImageOps.exif_transpose(im).convert("RGB")


def parse_box(text: str | None, size: tuple[int, int]) -> tuple[int, int, int, int]:
    w, h = size
    if not text:
        return 0, 0, w, h
    vals = [float(v) for v in text.replace(" ", "").split(",")]
    if len(vals) != 4:
        raise SystemExit("--crop needs four numbers: x0,y0,x1,y1")
    if all(0 <= v <= 1 for v in vals):  # fractions of the image
        vals = [vals[0] * w, vals[1] * h, vals[2] * w, vals[3] * h]
    x0, y0, x1, y1 = (int(round(v)) for v in vals)
    x0, x1 = max(0, min(x0, x1)), min(w, max(x0, x1))
    y0, y1 = max(0, min(y0, y1)), min(h, max(y0, y1))
    if x1 - x0 < 4 or y1 - y0 < 4:
        raise SystemExit("crop box is empty")
    return x0, y0, x1, y1


def gaussian_blur(a: np.ndarray, sigma: float) -> np.ndarray:
    """Separable Gaussian blur of a float array (edge-padded)."""
    if sigma <= 0:
        return a.astype(np.float32)
    r = max(1, int(3 * sigma + 0.5))
    x = np.arange(-r, r + 1, dtype=np.float32)
    k = np.exp(-0.5 * (x / sigma) ** 2)
    k /= k.sum()
    p = np.pad(a.astype(np.float32), ((r, r), (0, 0)), mode="edge")
    out = np.zeros(a.shape, np.float32)
    for i in range(2 * r + 1):
        out += k[i] * p[i:i + a.shape[0]]
    p = np.pad(out, ((0, 0), (r, r)), mode="edge")
    out = np.zeros(a.shape, np.float32)
    for i in range(2 * r + 1):
        out += k[i] * p[:, i:i + a.shape[1]]
    return out


def masked_blur(a: np.ndarray, mask: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian blur that only averages pixels inside mask (normalised convolution)."""
    m = mask.astype(np.float32)
    num = gaussian_blur(a * m, sigma)
    den = gaussian_blur(m, sigma)
    return np.where(den > 1e-4, num / np.maximum(den, 1e-4), a).astype(np.float32)


def label(mask: np.ndarray) -> np.ndarray:
    """8-connected component labels (0 = background) via run-length union-find."""
    hgt, wid = mask.shape
    parent: list[int] = []

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    runs: list[tuple[int, int, int]] = []
    padded = np.zeros((hgt, wid + 2), np.int8)
    padded[:, 1:-1] = mask
    edges = np.diff(padded, axis=1)
    prev: list[tuple[int, int, int]] = []
    for y in range(hgt):
        starts = np.flatnonzero(edges[y] == 1).tolist()
        ends = (np.flatnonzero(edges[y] == -1) - 1).tolist()
        cur, j = [], 0
        for s, e in zip(starts, ends):
            rid = len(parent)
            parent.append(rid)
            runs.append((y, s, e))
            while j < len(prev) and prev[j][1] < s - 1:
                j += 1
            k = j
            while k < len(prev) and prev[k][0] <= e + 1:
                ra, rb = find(rid), find(prev[k][2])
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
                k += 1
            cur.append((s, e, rid))
        prev = cur
    lab = np.zeros((hgt, wid), np.int32)
    for rid, (y, s, e) in enumerate(runs):
        lab[y, s:e + 1] = find(rid) + 1
    return lab


def _morph(mask: np.ndarray, size: int, op: str) -> np.ndarray:
    if size < 3:
        return mask
    size = size | 1
    im = Image.fromarray(mask.astype(np.uint8) * 255)
    f = ImageFilter.MaxFilter(size) if op == "dilate" else ImageFilter.MinFilter(size)
    return np.asarray(im.filter(f)) > 127


def _fill_holes(mask: np.ndarray, bottom_inside: bool = True) -> np.ndarray:
    """Fill regions not reachable from the top/left/right edges (and the bottom edge too
    unless bottom_inside, in which case anything closed off by the bottom counts)."""
    m = mask
    if bottom_inside:
        m = np.vstack([mask, np.ones((1, mask.shape[1]), bool)])
    free = ~m
    lab = label(free)
    border = [lab[0, :], lab[:, 0], lab[:, -1]] + ([] if bottom_inside else [lab[-1, :]])
    outside = np.unique(np.concatenate(border))
    filled = m | (free & ~np.isin(lab, outside[outside > 0]))
    return filled[:-1] if bottom_inside else filled


def subject_mask(rgb: Image.Image, dark_v: float = 0.30, warm_hue=(5.0, 28.0),
                 warm_s: float = 0.33, close_frac: float = 0.03) -> np.ndarray:
    """Automatic cut-out for a person in front of a light, low-saturation backdrop.
    Seeds: large dark areas (hair; thin dark lettering is opened away) and warm, saturated
    pixels (skin, an orange flag). The warm test is strict enough to skip the faint warm cast
    of the person's own shadow on the wall. Works on a copy at most 320 px across."""
    w, h = rgb.size
    k = min(1.0, 320.0 / max(w, h))
    small = rgb.resize((max(8, round(w * k)), max(8, round(h * k))), Image.LANCZOS)
    hsv = np.asarray(small.convert("HSV"), dtype=np.float32) / 255.0
    hue, sat, val = hsv[..., 0] * 360.0, hsv[..., 1], hsv[..., 2]
    sw, sh = small.size
    o = max(3, int(0.022 * max(sw, sh)) | 1)
    dark = _morph(_morph(val < dark_v, o, "erode"), o, "dilate")   # hair, not lettering
    warm = (hue >= warm_hue[0]) & (hue <= warm_hue[1]) & (sat >= warm_s) & (val >= 0.12)
    seed = dark | warm
    r = max(3, int(close_frac * max(sw, sh)) | 1)
    m = _morph(_morph(seed, r, "dilate"), r, "erode")          # close small gaps
    m = _fill_holes(m, bottom_inside=True)                     # shirt, headphones, eyes
    lab = label(m)                                             # keep the middle blob(s)
    centre = np.zeros_like(m)
    centre[int(0.15 * sh):int(0.9 * sh), int(0.42 * sw):int(0.58 * sw)] = True
    keep = np.unique(lab[centre & m])
    m = np.isin(lab, keep[keep > 0])
    m = _morph(_morph(m, 3, "erode"), 3, "dilate")              # drop thin spurs
    soft = Image.fromarray(m.astype(np.uint8) * 255).filter(ImageFilter.GaussianBlur(1.2))
    soft = soft.resize((w, h), Image.BILINEAR)
    return np.asarray(soft, dtype=np.float32) / 255.0 > 0.5


def clahe(img: np.ndarray, mask: np.ndarray | None, tiles: int = 2, clip: float = 1.5,
          nbins: int = 256) -> np.ndarray:
    """CLAHE on a float image in [0, 1]; histograms use only pixels inside `mask`."""
    hgt, wid = img.shape
    if mask is None:
        mask = np.ones_like(img, bool)
    q = np.clip(np.round(img * (nbins - 1)), 0, nbins - 1).astype(np.int64)

    def lut_from(vals: np.ndarray) -> np.ndarray:
        hist = np.bincount(vals, minlength=nbins).astype(np.float64)
        limit = max(1.0, clip * vals.size / nbins)
        excess = np.maximum(hist - limit, 0).sum()
        hist = np.minimum(hist, limit) + excess / nbins
        cdf = np.cumsum(hist)
        return cdf / cdf[-1]

    global_lut = lut_from(q[mask]) if mask.any() else np.linspace(0, 1, nbins)
    ty = tx = max(1, tiles)
    ys = np.linspace(0, hgt, ty + 1).astype(int)
    xs = np.linspace(0, wid, tx + 1).astype(int)
    luts = np.empty((ty, tx, nbins))
    min_px = 0.15 * (hgt / ty) * (wid / tx)
    for i in range(ty):
        for j in range(tx):
            sl = (slice(ys[i], ys[i + 1]), slice(xs[j], xs[j + 1]))
            vals = q[sl][mask[sl]]
            luts[i, j] = lut_from(vals) if vals.size >= min_px else global_lut
    cy = (ys[:-1] + ys[1:]) / 2.0
    cx = (xs[:-1] + xs[1:]) / 2.0
    fy = np.interp(np.arange(hgt), cy, np.arange(ty))
    fx = np.interp(np.arange(wid), cx, np.arange(tx))
    y0 = np.floor(fy).astype(int)
    x0 = np.floor(fx).astype(int)
    y1 = np.minimum(y0 + 1, ty - 1)
    x1 = np.minimum(x0 + 1, tx - 1)
    wy = (fy - y0)[:, None]
    wx = (fx - x0)[None, :]
    a = luts[y0[:, None], x0[None, :], q]
    b = luts[y0[:, None], x1[None, :], q]
    c = luts[y1[:, None], x0[None, :], q]
    d = luts[y1[:, None], x1[None, :], q]
    return ((a * (1 - wx) + b * wx) * (1 - wy) + (c * (1 - wx) + d * wx) * wy).astype(np.float32)


def area_resample(values: np.ndarray, weight: np.ndarray, size: tuple[int, int]):
    """Weighted area average onto a (w, h) grid. Returns (mean value, weight coverage)."""
    def rs(a: np.ndarray) -> np.ndarray:
        return np.asarray(Image.fromarray(a.astype(np.float32), mode="F").resize(size, Image.BOX))
    num = rs(values * weight)
    den = rs(weight)
    mean = np.where(den > 1e-6, num / np.maximum(den, 1e-6), 0.0)
    return mean.astype(np.float32), den.astype(np.float32)


def unsharp(grid: np.ndarray, inside: np.ndarray, amount: float) -> np.ndarray:
    """Unsharp mask on the character grid, using only subject cells for the blur."""
    if amount <= 0:
        return grid
    k = np.array([[1, 2, 1], [2, 4, 2], [1, 2, 1]], np.float32)
    w = inside.astype(np.float32)
    gp = np.pad(grid * w, 1, mode="edge")
    wp = np.pad(w, 1, mode="edge")
    num = np.zeros_like(grid)
    den = np.zeros_like(grid)
    hgt, wid = grid.shape
    for dy in range(3):
        for dx in range(3):
            num += k[dy, dx] * gp[dy:dy + hgt, dx:dx + wid]
            den += k[dy, dx] * wp[dy:dy + hgt, dx:dx + wid]
    blur = np.where(den > 0, num / np.maximum(den, 1e-6), grid)
    return np.clip(grid + amount * (grid - blur), 0, 1)


def diffuse(values: np.ndarray, inside: np.ndarray, levels, kind: str) -> np.ndarray:
    """Quantise values in [0,1] to the nearest of `levels` (an int n for n evenly spaced levels,
    or an ascending array of level values) with optional error diffusion. Returns level
    indices; cells outside the subject are left at -1 and never receive error."""
    lv = np.linspace(0.0, 1.0, levels) if np.isscalar(levels) else np.asarray(levels, np.float64)
    hgt, wid = values.shape
    v = values.astype(np.float64).copy()
    out = np.full((hgt, wid), -1, np.int64)
    if kind == "atkinson":
        taps = [(0, 1, 1 / 8), (0, 2, 1 / 8), (1, -1, 1 / 8), (1, 0, 1 / 8), (1, 1, 1 / 8), (2, 0, 1 / 8)]
    elif kind == "fs":
        taps = [(0, 1, 7 / 16), (1, -1, 3 / 16), (1, 0, 5 / 16), (1, 1, 1 / 16)]
    else:
        taps = []
    mids = (lv[1:] + lv[:-1]) / 2.0
    for y in range(hgt):
        for x in range(wid):
            if not inside[y, x]:
                continue
            q = int(np.searchsorted(mids, v[y, x]))
            out[y, x] = q
            err = v[y, x] - lv[q]
            for dy, dx, f in taps:
                yy, xx = y + dy, x + dx
                if 0 <= yy < hgt and 0 <= xx < wid and inside[yy, xx]:
                    v[yy, xx] += err * f
    return out


# --------------------------------------------------------------------------- fonts
def _font(path: str | None, size: int):
    for p in ([path] if path else []) + FONT_CANDIDATES:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default()


@lru_cache(maxsize=16)
def glyph_coverage(chars: str, font_path: str | None, char_aspect: float) -> tuple[str, np.ndarray]:
    """Ink coverage of each distinct character of `chars` in a terminal cell, drawn exactly as
    render_image draws it, normalised so the inkiest one is 1. A space is always first."""
    font = _font(font_path, 64)
    cw = max(8, round(font.getlength("M"))) if hasattr(font, "getlength") else 32
    chh = max(16, round(cw / char_aspect))
    allc = " " + "".join(c for c in dict.fromkeys(chars) if c != " ")
    cov = []
    for c in allc:
        im = Image.new("L", (cw, chh), 0)
        ImageDraw.Draw(im).text((cw / 2, chh / 2), c, font=font, fill=255, anchor="mm")
        cov.append(float(np.asarray(im, np.float32).mean()) / 255.0)
    cov = np.asarray(cov, np.float64)
    return allc, cov / max(1e-6, float(cov.max()))


@lru_cache(maxsize=16)
def glyph_shapes(chars: str, font_path: str | None, char_aspect: float, nx: int, ny: int):
    """Shape vectors: the ink of each distinct character of `chars` in an nx x ny grid of
    sub-cells, drawn exactly as render_image draws it. Each sub-cell is scaled so that its
    inkiest character reads 1. A space is always first."""
    font = _font(font_path, 96)
    cw = max(8, round(font.getlength("M"))) if hasattr(font, "getlength") else 48
    chh = max(16, round(cw / char_aspect))
    xs = np.linspace(0, cw, nx + 1).round().astype(int)
    ys = np.linspace(0, chh, ny + 1).round().astype(int)
    allc = " " + "".join(c for c in dict.fromkeys(chars) if c != " ")
    vecs = []
    for c in allc:
        im = Image.new("L", (cw, chh), 0)
        ImageDraw.Draw(im).text((cw / 2, chh / 2), c, font=font, fill=255, anchor="mm")
        a = np.asarray(im, np.float32) / 255.0
        vecs.append([a[ys[j]:ys[j + 1], xs[i]:xs[i + 1]].mean() for j in range(ny) for i in range(nx)])
    vecs = np.asarray(vecs, np.float64)
    return allc, vecs / np.maximum(vecs.max(axis=0, keepdims=True), 1e-6)


# --------------------------------------------------------------------------- core
def preprocess(img: Image.Image, box, cols: int, bg: str = "remove", mask_img: Image.Image | None = None,
               grey_mix="luma", smooth: int = 5, clahe_clip: float = 1.5, tiles: int = 2,
               detail: float = 1.0, gamma: float = 1.0, rim: float = 0.0, rim_width: float = 0.25,
               bg_level: float = 0.3, vignette: float = 0.0, debug_mask: str | None = None):
    """Crop, cut out and tone-map. Returns (grey float image in [0,1], subject mask)."""
    crop = img.crop(box)
    cw, ch = crop.size
    # working resolution: about 12 pixels per output column (never below the source)
    k = (12 * cols) / cw
    work = crop.resize((round(cw * k), round(ch * k)), Image.LANCZOS) if k > 1 else crop

    if mask_img is not None:
        m = mask_img.convert("L").crop(box).resize(work.size, Image.BILINEAR)
        mask = np.asarray(m) > 127
    elif bg in ("remove", "dim", "flat"):
        mask = subject_mask(work)
    else:
        mask = np.ones((work.size[1], work.size[0]), bool)
    if debug_mask:
        over = np.asarray(work, dtype=np.float32).copy()
        over[~mask] = over[~mask] * 0.25 + np.array([0, 90, 160]) * 0.75
        Image.fromarray(over.astype(np.uint8)).save(debug_mask)

    wts = GREY_MIX.get(grey_mix) if isinstance(grey_mix, str) else grey_mix
    rgbf = np.asarray(work, dtype=np.float32) / 255.0
    grey = (rgbf * np.asarray(wts, np.float32)).sum(axis=2) / float(sum(wts))
    if smooth and smooth >= 3:  # median: flattens skin texture and cloth folds, keeps edges
        gi = Image.fromarray(np.clip(grey * 255, 0, 255).astype(np.uint8))
        grey = np.asarray(gi.filter(ImageFilter.MedianFilter(int(smooth) | 1)), np.float32) / 255.0
    stats_px = grey[mask] if mask.any() else grey.ravel()
    lo, hi = np.percentile(stats_px, [1, 99])
    g = np.clip((grey - lo) / max(hi - lo, 1e-3), 0, 1)
    if clahe_clip > 0:
        g = clahe(g, mask, tiles=tiles, clip=clahe_clip)
    if detail > 0:  # local contrast at the scale of a few characters (eyes, brows, mouth)
        px_per_col = work.size[0] / cols
        blur = masked_blur(g, mask, 1.5 * px_per_col)
        g = np.clip(g + detail * (g - blur), 0, 1)
    if gamma != 1.0:
        g = np.power(g, gamma)
    if rim > 0 and mask.any() and not mask.all():
        # rim light: a soft bright band just inside the silhouette, so dark hair still has an
        # outline on a dark card. The mask is edge-padded first, so crop borders get no rim.
        r = max(1, int(round(rim_width * work.size[0] / cols)))
        padded = np.pad(mask, r + 1, mode="edge")
        inner = _morph(padded, 2 * r + 1, "erode")[r + 1:-(r + 1), r + 1:-(r + 1)]
        band = gaussian_blur((mask & ~inner).astype(np.float32), r * 0.5)
        g = np.where(mask, np.maximum(g, rim * np.clip(band * 1.5, 0, 1)), g)
    if bg == "dim":
        g = np.where(mask, g, g * 0.35)
    elif bg == "flat":
        # replace the backdrop with one flat tone, so dark hair keeps its silhouette against it;
        # vignette > 0 fades that backdrop out towards the corners (an oval "cameo" frame)
        hh, ww = g.shape
        soft = gaussian_blur(mask.astype(np.float32), 0.15 * ww / cols)
        level = np.full_like(g, bg_level)
        if vignette > 0:
            yy, xx = np.mgrid[0:hh, 0:ww].astype(np.float32)
            r = np.sqrt(((xx - ww / 2) / (ww / 2)) ** 2 + ((yy - hh * 0.45) / (hh * 0.55)) ** 2)
            level *= np.clip((1.0 - r) / max(vignette, 1e-3) + 0.5, 0, 1)
        g = g * soft + level * (1 - soft)
    return g.astype(np.float32), mask


def build_portrait(img: Image.Image, box, cols: int, mode: str = "ascii", ramp: str = "short",
                   bg: str = "remove", mask_img: Image.Image | None = None, grey_mix="luma",
                   smooth: int = 5, clahe_clip: float = 1.5, tiles: int = 2, detail: float = 1.0,
                   gamma: float = 1.0, rim: float = 0.0, rim_width: float = 0.25,
                   bg_level: float = 0.3, vignette: float = 0.0, sharpen: float = 0.5,
                   tone_gamma: float | None = None, floor: float | None = None,
                   calibrate: bool = True, char_aspect: float = 0.5, invert: bool = False,
                   charset: str = "quiet", sub: tuple[int, int] = (2, 4), contrast: float = 1.0,
                   tone_weight: float = 0.0, flat: float = 0.0, flat_ramp: str = " .:-=+*#%@",
                   dither: str | None = None, blank_braille: bool = True, font_path: str | None = None,
                   debug_mask: str | None = None, debug_grey: str | None = None) -> list[str]:
    """Return the portrait as a list of text lines (trailing spaces kept)."""
    g, mask = preprocess(img, box, cols, bg=bg, mask_img=mask_img, grey_mix=grey_mix, smooth=smooth,
                         clahe_clip=clahe_clip, tiles=tiles, detail=detail, gamma=gamma, rim=rim,
                         rim_width=rim_width, bg_level=bg_level, vignette=vignette, debug_mask=debug_mask)
    ch, cw = g.shape
    rows = max(1, round(cols * (ch / cw) * char_aspect))
    cutout = bg == "remove"
    if debug_grey:
        shown = np.where(mask, g, 0.0) if cutout else g
        Image.fromarray((np.clip(1 - shown if invert else shown, 0, 1) * 255).astype(np.uint8)).save(debug_grey)
    d = MODE_DEFAULTS[mode]
    tone_gamma = d["tone_gamma"] if tone_gamma is None else tone_gamma
    floor = d["floor"] if floor is None else floor

    lines: list[str] = []
    if mode == "shape":
        # Structure-aware ASCII (after Alex Harri, "ASCII characters are not pixels"):
        # sample each cell as an nx x ny grid of sub-cells and pick the character whose own
        # ink pattern is nearest, so edges get "/", "|", "_" or "(" instead of a blurred tone.
        nx, ny = sub
        wts = mask.astype(np.float32) if cutout else np.ones_like(g)
        mean, cover = area_resample(g, wts, (cols * nx, rows * ny))
        mean = unsharp(mean, cover >= 0.5, sharpen)
        ink = (1.0 - mean) if invert else mean
        if floor > 0:
            ink = floor + (1 - floor) * ink
        ink = np.power(np.clip(ink, 0, 1), tone_gamma)
        if cutout:
            ink = ink * cover                    # the backdrop contributes no ink
        vec = ink.reshape(rows, ny, cols, nx).transpose(0, 2, 1, 3).reshape(rows, cols, ny * nx)
        if contrast != 1.0:                      # exaggerate the pattern inside each cell
            vmax = vec.max(axis=2, keepdims=True)
            vec = np.where(vmax > 1e-6, vmax * np.power(vec / np.maximum(vmax, 1e-6), contrast), 0.0)
        allc, shapes = glyph_shapes(SHAPE_SETS.get(charset, charset), font_path, char_aspect, nx, ny)
        dist = ((vec[:, :, None, :] - shapes[None, None]) ** 2).sum(axis=3)
        if tone_weight > 0:                      # also keep each cell's overall ink honest
            dist += tone_weight * nx * ny * (vec.mean(axis=2)[..., None] - shapes.mean(axis=1)[None, None]) ** 2
        idx = dist.argmin(axis=2)
        if flat > 0:                             # even cells: plain density ramp, edges keep shapes
            ramp_ix = np.array([allc.index(c) for c in flat_ramp if c in allc] or [0])
            tone = np.abs(vec.mean(axis=2)[..., None] - shapes[ramp_ix].mean(axis=1)[None, None])
            even = (vec.max(axis=2) - vec.min(axis=2)) < flat
            idx = np.where(even, ramp_ix[tone.argmin(axis=2)], idx)
        cell_cover = cover.reshape(rows, ny, cols, nx).mean(axis=(1, 3)) if cutout else np.ones((rows, cols))
        for y in range(rows):
            lines.append("".join(allc[idx[y, x]] if cell_cover[y, x] >= 0.35 else " " for x in range(cols)))
        return lines

    gw, gh = {"braille": (2 * cols, 4 * rows), "halfblock": (cols, 2 * rows)}.get(mode, (cols, rows))
    if cutout:
        grid, cover = area_resample(g, mask.astype(np.float32), (gw, gh))
        inside = cover >= 0.5
    else:
        grid, _ = area_resample(g, np.ones_like(g), (gw, gh))
        inside = np.ones_like(grid, bool)
    grid = unsharp(grid, inside, sharpen)
    if invert:
        grid = 1.0 - grid
    if floor > 0:
        grid = floor + (1 - floor) * grid
    if tone_gamma != 1.0:
        grid = np.power(np.clip(grid, 0, 1), tone_gamma)

    if mode in ("ascii", "blocks"):
        chars = RAMPS["blocks"] if mode == "blocks" else RAMPS.get(ramp, ramp)
        if calibrate and mode == "ascii":            # order and space the ramp by measured ink
            allc, cov = glyph_coverage(chars, font_path, char_aspect)
            order = np.argsort(cov, kind="stable")
            chars = "".join(allc[i] for i in order)
            levels = cov[order]
        else:
            levels = np.linspace(0.0, 1.0, len(chars))
        first = 1 if cutout else 0                   # a space is kept for the background
        sub_levels = levels[first:]
        if not (calibrate and mode == "ascii"):
            sub_levels = np.linspace(0.0, 1.0, len(sub_levels))
        kind = dither if dither is not None else ("fs" if mode == "blocks" else "none")
        q = diffuse(grid, inside, sub_levels, kind) + first
        q[~inside] = 0
        for y in range(gh):
            lines.append("".join(chars[int(i)] for i in q[y]))
        return lines

    kind = dither if dither is not None else "atkinson"
    bits = diffuse(grid, inside, 2, kind) == 1
    if mode == "halfblock":
        table = {(0, 0): " ", (1, 0): "\u2580", (0, 1): "\u2584", (1, 1): "\u2588"}
        for y in range(rows):
            lines.append("".join(table[(int(bits[2 * y, x]), int(bits[2 * y + 1, x]))]
                                 for x in range(cols)))
        return lines
    for y in range(rows):  # braille, 2 x 4 dots per cell
        row = []
        for x in range(cols):
            code = 0
            for dx, dy, wbit in BRAILLE_BITS:
                if bits[4 * y + dy, 2 * x + dx]:
                    code |= wbit
            row.append(chr(0x2800 + code) if (code or blank_braille) else " ")
        lines.append("".join(row))
    return lines


# --------------------------------------------------------------------------- rendering
def render_image(lines: list[str], font_path: str | None = None, font_size: int = 18,
                 char_aspect: float = 0.5, fg=(230, 237, 243), bgc=(13, 17, 23), margin: int = 2,
                 title: str | None = None, font_glyphs: bool = False) -> Image.Image:
    """Draw the text on a fixed cell grid, as a terminal does, so the aspect ratio is exact.
    ASCII comes from the monospace font. Block elements and braille are drawn geometrically,
    as several terminals do and as to_svg does (Consolas has no braille glyphs at all), unless
    font_glyphs is set: then every character comes from the font (pick one that really has
    braille glyphs, to preview a terminal or code block that draws them from a font)."""
    font = _font(font_path, font_size)
    cell_w = round(font.getlength("M")) if hasattr(font, "getlength") else 8
    cell_h = round(cell_w / char_aspect)
    cols = max((len(l) for l in lines), default=1)
    top = cell_h * 2 if title else 0
    width = (cols + 2 * margin) * cell_w
    if title:
        small = _font(font_path, max(10, round(font_size * 0.8)))
        width = max(width, round(small.getlength(title)) + 2 * margin * cell_w)
    height = (len(lines) + 2 * margin) * cell_h + top
    im = Image.new("RGB", (width, height), bgc)
    dr = ImageDraw.Draw(im)
    if title:
        dr.text((margin * cell_w, cell_h * 1.2), title, font=small, fill=(139, 148, 158), anchor="lm")
    shade = {"\u2591": 0.25, "\u2592": 0.5, "\u2593": 0.75}

    def mix(a: float):
        return tuple(int(bgc[i] + (fg[i] - bgc[i]) * a) for i in range(3))

    dot_r = max(1.0, cell_w * 0.17)
    for r, line in enumerate(lines):
        y0 = top + (r + margin) * cell_h
        for c, ch in enumerate(line):
            if ch == " " or ch == "\u2800":
                continue
            x0 = (c + margin) * cell_w
            o = ord(ch)
            if font_glyphs:
                dr.text((x0 + cell_w / 2, y0 + cell_h / 2), ch, font=font, fill=fg, anchor="mm")
            elif ch == "\u2588":
                dr.rectangle([x0, y0, x0 + cell_w - 1, y0 + cell_h - 1], fill=fg)
            elif ch == "\u2580":
                dr.rectangle([x0, y0, x0 + cell_w - 1, y0 + cell_h // 2 - 1], fill=fg)
            elif ch == "\u2584":
                dr.rectangle([x0, y0 + cell_h // 2, x0 + cell_w - 1, y0 + cell_h - 1], fill=fg)
            elif ch in shade:
                dr.rectangle([x0, y0, x0 + cell_w - 1, y0 + cell_h - 1], fill=mix(shade[ch]))
            elif 0x2800 <= o <= 0x28FF:
                bits = o - 0x2800
                for dx, dy, wbit in BRAILLE_BITS:
                    if bits & wbit:
                        cx = x0 + (dx + 0.5) * cell_w / 2
                        cy = y0 + (dy + 0.5) * cell_h / 4
                        dr.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r], fill=fg)
            else:
                dr.text((x0 + cell_w / 2, y0 + cell_h / 2), ch, font=font, fill=fg, anchor="mm")
    return im


def render_png(lines: list[str], path: str, **kw) -> None:
    render_image(lines, **kw).save(path)


def to_svg(lines: list[str], cell_w: float = 8.0, char_aspect: float = 0.5, fg: str = "#e6edf3",
           bg: str | None = None) -> str:
    """Font-independent SVG of the portrait, sized cols*cell_w wide. Braille cells become dots
    (zero-length round-capped strokes in one path), block elements become rectangles and
    other characters become <text> lines stretched to the exact grid width with textLength,
    so the layout holds whatever monospace font the viewer has."""
    from xml.sax.saxutils import escape
    cell_h = cell_w / char_aspect
    cols = max((len(l) for l in lines), default=1)
    width, height = cols * cell_w, len(lines) * cell_h

    def n(v: float) -> str:
        return f"{v:.2f}".rstrip("0").rstrip(".")

    dots: list[str] = []
    rects: dict[float, list[str]] = {}
    texts: list[str] = []
    shade = {"█": (1.0, 0.0, 1.0), "▀": (1.0, 0.0, 0.5), "▄": (1.0, 0.5, 1.0),
             "░": (0.25, 0.0, 1.0), "▒": (0.5, 0.0, 1.0), "▓": (0.75, 0.0, 1.0)}
    for r, line in enumerate(lines):
        y0 = r * cell_h
        plain = []
        for c, ch in enumerate(line):
            x0, o = c * cell_w, ord(ch)
            if 0x2800 <= o <= 0x28FF:
                for dx, dy, wbit in BRAILLE_BITS:
                    if (o - 0x2800) & wbit:
                        dots.append(f"M{n(x0 + (dx + 0.5) * cell_w / 2)} {n(y0 + (dy + 0.5) * cell_h / 4)}h0")
                plain.append(" ")
            elif ch in shade:
                a, t, b = shade[ch]
                rects.setdefault(a, []).append(
                    f"M{n(x0)} {n(y0 + t * cell_h)}h{n(cell_w)}v{n((b - t) * cell_h)}h{n(-cell_w)}z")
                plain.append(" ")
            else:
                plain.append(ch)
        s = "".join(plain).rstrip()
        if s.strip():  # spaces become no-break spaces: SVG-as-image collapses ordinary ones
            texts.append(f'<text x="0" y="{n(y0 + cell_h * 0.72)}" textLength="{n(len(s) * cell_w)}" '
                         f'lengthAdjust="spacingAndGlyphs">{escape(s).replace(" ", chr(0xA0))}</text>')
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{n(width)}" height="{n(height)}" '
           f'viewBox="0 0 {n(width)} {n(height)}">']
    if bg:
        out.append(f'<rect width="100%" height="100%" fill="{bg}"/>')
    if dots:
        out.append(f'<path fill="none" stroke="{fg}" stroke-width="{n(cell_w * 0.36)}" '
                   f'stroke-linecap="round" d="{"".join(dots)}"/>')
    for a, ds in sorted(rects.items()):
        out.append(f'<path fill="{fg}" fill-opacity="{n(a)}" d="{"".join(ds)}"/>')
    if texts:
        out.append(f'<g fill="{fg}" font-family="Consolas,\'SF Mono\',Menlo,\'Liberation Mono\',monospace" '
                   f'font-size="{n(cell_w / 0.55)}">')
        out.extend(texts)
        out.append("</g>")
    out.append("</svg>")
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    try:  # braille / block output (and this help text) need UTF-8 even when piped on Windows
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image")
    ap.add_argument("--crop", help="x0,y0,x1,y1 in pixels (or fractions 0-1) of the oriented image")
    ap.add_argument("--cols", type=int, default=48, help="output width in characters")
    ap.add_argument("--mode", choices=sorted(MODE_DEFAULTS), default="ascii")
    ap.add_argument("--ramp", default="short",
                    help="ascii mode: short | medium | long, or your own characters from least to most ink")
    ap.add_argument("--no-calibrate", action="store_true",
                    help="ascii mode: evenly spaced ramp levels instead of measured ink coverage")
    ap.add_argument("--charset", default="quiet",
                    help="shape mode: quiet | symbols | full, or your own characters")
    ap.add_argument("--sub", default="2x4", help="shape mode: sub-cells sampled per character, COLSxROWS")
    ap.add_argument("--contrast", type=float, default=1.0,
                    help="shape mode: >1 exaggerates the light/dark pattern inside each cell")
    ap.add_argument("--tone-weight", type=float, default=0.0,
                    help="shape mode: extra weight on matching each cell's overall brightness")
    ap.add_argument("--flat", type=float, default=0.0,
                    help="shape mode: cells whose sub-cells differ by less than this use --flat-ramp")
    ap.add_argument("--flat-ramp", default=" .:-=+*#%@", help="shape mode: ramp for even cells")
    ap.add_argument("--bg", choices=["remove", "keep", "dim", "flat"], default="remove",
                    help="remove: blank backdrop; keep; dim; flat: one flat tone behind the subject")
    ap.add_argument("--bg-level", type=float, default=0.3, help="--bg flat: backdrop brightness 0-1")
    ap.add_argument("--vignette", type=float, default=0.0, help="--bg flat: fade the backdrop out (0 = off)")
    ap.add_argument("--mask", help="optional white-on-black subject mask, same size as the image")
    ap.add_argument("--grey", choices=sorted(GREY_MIX), default="luma", help="greyscale conversion")
    ap.add_argument("--smooth", type=int, default=5, help="median filter size before tone mapping (0 = off)")
    ap.add_argument("--clahe", type=float, default=1.5, help="CLAHE clip limit, 0 to switch off")
    ap.add_argument("--tiles", type=int, default=2, help="CLAHE tiles per side")
    ap.add_argument("--detail", type=float, default=1.0, help="local contrast boost at feature scale (0 = off)")
    ap.add_argument("--gamma", type=float, default=1.0, help="tone curve before the grid: <1 brightens")
    ap.add_argument("--rim", type=float, default=0.0, help="rim light strength 0-1 (0 = off)")
    ap.add_argument("--rim-width", type=float, default=0.25, help="rim width in character columns")
    ap.add_argument("--sharpen", type=float, default=0.5, help="unsharp amount on the grid, 0 = off")
    ap.add_argument("--tone-gamma", type=float, default=None,
                    help="ink = value ** tone_gamma (default ascii 0.6, shape 0.8, blocks 1.3, dots 1.2)")
    ap.add_argument("--floor", type=float, default=None,
                    help="minimum brightness of subject cells (default 0, or 0.2 for dot modes)")
    ap.add_argument("--char-aspect", type=float, default=0.5,
                    help="cell width / height (0.5 = twice as tall; about 0.42 in a GitHub code block)")
    ap.add_argument("--invert", action="store_true", help="dark text on a light background")
    ap.add_argument("--dither", choices=["none", "fs", "atkinson"], default=None)
    ap.add_argument("--space-blank", action="store_true",
                    help="braille: use a normal space for empty cells instead of U+2800")
    ap.add_argument("--keep-trailing", action="store_true", help="do not strip trailing spaces")
    ap.add_argument("--txt", help="also write the text to this file (UTF-8)")
    ap.add_argument("--png", help="also render it, monospace on a dark background, to this PNG")
    ap.add_argument("--svg", help="also write a font-independent SVG (braille as real dots) to this file")
    ap.add_argument("--svg-cell", type=float, default=8.0, help="SVG cell width in px (height = width / aspect)")
    ap.add_argument("--font", help="TTF used for ramp calibration and the PNG (default Consolas)")
    ap.add_argument("--font-size", type=int, default=18, help="PNG font size in pixels")
    ap.add_argument("--title", help="caption printed above the PNG rendering")
    ap.add_argument("--font-glyphs", action="store_true",
                    help="PNG: draw braille and blocks with the font's own glyphs instead of geometry")
    ap.add_argument("--debug-mask", help="save the cut-out overlay to this PNG")
    ap.add_argument("--debug-grey", help="save the tone-mapped greyscale the characters are fitted to")
    a = ap.parse_args(argv)

    try:
        sub = tuple(int(v) for v in a.sub.lower().split("x"))
        assert len(sub) == 2 and min(sub) >= 1
    except (ValueError, AssertionError):
        raise SystemExit("--sub needs COLSxROWS, for example 2x4")
    img = load_image(a.image)
    box = parse_box(a.crop, img.size)
    mask_img = load_image(a.mask) if a.mask else None
    lines = build_portrait(img, box, a.cols, mode=a.mode, ramp=a.ramp, bg=a.bg, mask_img=mask_img,
                           grey_mix=a.grey, smooth=a.smooth, clahe_clip=a.clahe, tiles=a.tiles,
                           detail=a.detail, gamma=a.gamma, rim=a.rim, rim_width=a.rim_width,
                           bg_level=a.bg_level, vignette=a.vignette,
                           sharpen=a.sharpen, tone_gamma=a.tone_gamma, floor=a.floor,
                           calibrate=not a.no_calibrate, char_aspect=a.char_aspect, invert=a.invert,
                           charset=a.charset, sub=sub, contrast=a.contrast, tone_weight=a.tone_weight,
                           flat=a.flat, flat_ramp=a.flat_ramp,
                           dither=a.dither, blank_braille=not a.space_blank, font_path=a.font,
                           debug_mask=a.debug_mask, debug_grey=a.debug_grey)
    if not a.keep_trailing:
        lines = [l.rstrip() for l in lines]
    text = "\n".join(lines)
    print(text)
    if a.txt:
        with open(a.txt, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text + "\n")
    fg, bgc = ((13, 17, 23), (246, 248, 250)) if a.invert else ((230, 237, 243), (13, 17, 23))
    if a.png:
        render_png(lines, a.png, font_path=a.font, font_size=a.font_size, char_aspect=a.char_aspect,
                   fg=fg, bgc=bgc, title=a.title, font_glyphs=a.font_glyphs)
    if a.svg:
        with open(a.svg, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(to_svg(lines, cell_w=a.svg_cell, char_aspect=a.char_aspect,
                            fg="#%02x%02x%02x" % fg, bg="#%02x%02x%02x" % bgc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
