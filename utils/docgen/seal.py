#!/usr/bin/env python3
"""Ink-accurate seal / stamp renderer for generated registrar documents.

Replaces the placeholder seal in ``one-verify-tool/main.py:455`` (``add_school_seal``)
and the Bootstrap-green ``.stamp`` CSS box in ``spotify|youtube|one|Boltnew|k12/
img_generator.py``.

What the old code got wrong, and what this module does instead:

    old add_school_seal                          this module
    ------------------------------------------   -------------------------------
    text drawn straight: draw.text((x,y-size//2)) arced along the ring per glyph
    star glyph "★" -> missing-glyph tofu box      real vector emblem / text
    school.split()[0] -> seal reads "UNIVERSITY"  full legal name, arced
    flat #960000, one alpha                       ink density field w/ edge pooling
    perfectly circular, 2px uniform stroke        stroke width jitter + relief squeeze
    sharp on a blurred page                       shares the page PSF

Reference for the ink model: FBI QSD, "Stamped Impression / Dry Seal Examinations"
(fbilabqsd.fbi.gov, doc-218-06) - "uneven ink coverage ... a result of the relief
of the printing area squeezing the ink out to the edge of the ink line".
Reproduced as the ``pool`` term: dilated(mask) - mask.

Public API
----------
render_institutional_seal(top, bottom=None, center=None, **kw) -> Image.Image (RGBA)
render_rubber_stamp(text, **kw)                              -> Image.Image (RGBA)
stamp_onto(page, overlay, xy, mode="ink")                    -> Image.Image (RGB)
apply_page_psf(page, sigma=None)                             -> Image.Image (RGB)
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

# ------------------------------------------------------------------ fonts ----
_BOLD_FONTS = [
    "arialbd.ttf", "Arial Bold.ttf", "impact.ttf", "Impact.ttf",
    "LiberationSans-Bold.ttf", "DejaVuSans-Bold.ttf",
    r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\impact.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
_CONDENSED_FONTS = [
    "arialn.ttf", "Arial Narrow.ttf", "impact.ttf", "Impact.ttf",
    r"C:\Windows\Fonts\arialn.ttf", r"C:\Windows\Fonts\impact.ttf",
] + _BOLD_FONTS

# 印章字体覆盖（CJK 印章用）：空串 = 默认拉丁字体
_FONT_OVERRIDE = ""


def _load_font(size: int, condensed: bool = False) -> ImageFont.FreeTypeFont:
    # CJK 印章（立命館/大学 之类）必须换字体，否则中文/日文全是 notdef 豆腐块。
    if _FONT_OVERRIDE:
        try:
            return ImageFont.truetype(_FONT_OVERRIDE, size)
        except OSError:
            pass
    from . import fonts

    return fonts.load("latin_bold", size)


def set_font(name: str) -> None:
    """覆盖印章字体（传 TrueType/OpenType 路径）。空串恢复默认拉丁字体。"""
    global _FONT_OVERRIDE
    _FONT_OVERRIDE = name or ""


_CJK_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\yumindb.ttf",     # Yu Mincho Demibold
    r"C:\Windows\Fonts\YuGothB.ttc",     # Yu Gothic Bold
    r"C:\Windows\Fonts\meiryo.ttc",
    r"C:\Windows\Fonts\msgothic.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
)


def use_cjk_font() -> str:
    """挑选并启用一个可渲染中日文的字体，返回所用路径（找不到则返回空串）。"""
    import os as _os

    for path in _CJK_FONT_CANDIDATES:
        if _os.path.exists(path):
            set_font(path)
            return path
    from . import fonts

    bundled = fonts.find_font_path("jp_bold")
    if bundled:
        set_font(bundled)
        return bundled
    set_font("")
    return ""


# ------------------------------------------------------------------ noise ----
def _value_noise(shape: tuple[int, int], cells: int, rng: np.random.Generator) -> np.ndarray:
    """Smooth 2-D value noise in [0,1] via bicubic upsampling of a coarse grid."""
    h, w = shape
    coarse = rng.random((max(2, cells), max(2, cells))).astype(np.float32)
    layer = Image.fromarray((coarse * 255).astype(np.uint8), "L")
    layer = layer.resize((w, h), Image.BICUBIC)
    return np.asarray(layer, dtype=np.float32) / 255.0


def _dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    """Grayscale max-filter dilation, 0..255 domain."""
    im = Image.fromarray((np.clip(mask, 0, 1) * 255).astype(np.uint8), "L")
    return np.asarray(im.filter(ImageFilter.MaxFilter(2 * radius + 1)),
                      dtype=np.float32) / 255.0


def _supersample_mask(draw_fn, size: tuple[int, int], ss: int) -> np.ndarray:
    """Render a draw callback at ss x resolution, return float mask in [0,1]."""
    w, h = size
    canvas = Image.new("L", (w * ss, h * ss), 0)
    draw_fn(ImageDraw.Draw(canvas), ss)
    canvas = canvas.resize((w, h), Image.LANCZOS)
    return np.asarray(canvas, dtype=np.float32) / 255.0


# ------------------------------------------------------------- ink physics ---
def _ink_alpha(mask: np.ndarray, wear: float, rng: np.random.Generator,
               pool: float = 0.55, starve: int = 6) -> np.ndarray:
    """Turn a geometric mask into an ink-density alpha map.

    Three physical terms, in the order they occur when a stamp meets paper:
      1. relief squeeze  - ink is pushed to the boundary of each inked area
      2. absorption      - paper picks up ink unevenly at two spatial scales
      3. starvation      - high spots on the rubber do not transfer at all
    """
    m = np.clip(mask, 0.0, 1.0)
    h, w = m.shape

    # 1. edge pooling: the rim of every stroke carries more pigment
    rim = np.clip(_dilate(m, 2) - m, 0.0, 1.0)
    rim_fine = np.clip(_dilate(m, 1) - m, 0.0, 1.0)
    density = m * (1.0 + pool * 0.9 * rim + pool * 0.5 * rim_fine)

    # 2. absorption: coarse blotching + fine grain
    blotch = _value_noise((h, w), 7, rng)
    grain = _value_noise((h, w), 64, rng)
    absorption = 1.0 - wear * (0.55 * (1.0 - blotch) + 0.25 * (1.0 - grain))
    density *= absorption

    # 3. starvation: a few high spots transfer almost nothing
    if starve and wear > 0:
        spots = Image.new("L", (w, h), 0)
        sd = ImageDraw.Draw(spots)
        for _ in range(starve):
            cx = rng.integers(0, w)
            cy = rng.integers(0, h)
            r = int(rng.integers(max(3, w // 40), max(5, w // 14)))
            sd.ellipse([cx - r, cy - int(r * 0.7), cx + r, cy + int(r * 0.7)],
                       fill=int(120 + rng.integers(0, 90)))
        blur = spots.filter(ImageFilter.GaussianBlur(max(1.5, w / 90)))
        hole = np.asarray(blur, dtype=np.float32) / 255.0
        density *= np.clip(1.0 - wear * 0.85 * hole, 0.0, 1.0)

    return np.clip(density, 0.0, 1.0)


def _edge_jitter(mask: np.ndarray, rng: np.random.Generator, amount: float) -> np.ndarray:
    """Perturb contour lines so circles are not mathematically perfect."""
    if amount <= 0:
        return mask
    h, w = mask.shape
    warp = (_value_noise((h, w), 5, rng) - 0.5) * 2.0 * amount
    warp += (_value_noise((h, w), 22, rng) - 0.5) * amount
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    shifted = Image.fromarray((np.clip(mask, 0, 1) * 255).astype(np.uint8), "L")
    dx = Image.fromarray(((warp * 1.2) * 128 + 128).astype(np.uint8), "L")
    dy = Image.fromarray(((np.roll(warp, 7, axis=1) * 1.2) * 128 + 128).astype(np.uint8), "L")
    # cheap displacement: blend two neighbours, weighted by the warp field
    sx = np.clip(xx + (np.asarray(dx, np.float32) - 128) / 128.0, 0, w - 1).astype(np.int32)
    sy = np.clip(yy + (np.asarray(dy, np.float32) - 128) / 128.0, 0, h - 1).astype(np.int32)
    a = np.asarray(shifted, dtype=np.float32) / 255.0
    return a[sy, sx]


# ---------------------------------------------------------------- arc text ---
def _arc_text_mask(size: int, text: str, radius: float, center: tuple[float, float],
                   span_deg: float, font_size: int, bottom: bool,
                   rng: np.random.Generator, ss: int = 3,
                   jitter_deg: float = 0.6, jitter_alpha: float = 0.18,
                   keep_span: bool = False) -> np.ndarray:
    """Per-glyph placement along a circular arc; each glyph gets its own tilt/skew."""
    w = h = int(size * ss)
    layer = Image.new("L", (w, h), 0)
    font = _load_font(int(font_size * ss), condensed=True)
    widths = [max(1.0, font.getlength(ch)) for ch in text]
    total = sum(widths)
    if total <= 0:
        return np.zeros((size, size), np.float32)

    # auto-fit: a real seal is engraved once, so the text always fits its arc.
    # 长校名（如 THE PENNSYLVANIA STATE UNIVERSITY，33 字符）不能铺满 ±86°：
    # 首尾字会顶到圆环的水平极值处，看起来像被裁掉/糊在环上。把可用弧压到
    # 145° 以内（首尾落在 ±72.5°），再把拟合系数收紧到 0.86 留出边距。
    fit_deg = min(span_deg, 145.0)
    arc_len = radius * ss * math.radians(fit_deg)
    if total > arc_len * 0.86:
        scale = (arc_len * 0.86) / total
        font_size = max(6, int(font_size * scale))
        font = _load_font(int(font_size * ss), condensed=True)
        widths = [max(1.0, font.getlength(ch)) for ch in text]
        total = sum(widths)
        span_deg = fit_deg
    elif total < arc_len * 0.55 and radius > 0 and not keep_span:
        # Short legends get a tighter band: "MIT" smeared over 104 degrees reads
        # as a spacing error, not as engraving.
        span_deg = max(20.0, math.degrees(total / float(radius * ss)) * 1.30)

    cx, cy = center[0] * ss, center[1] * ss
    r = radius * ss
    cursor = 0.0
    tmp = Image.new("L", (int(font_size * ss * 2), int(font_size * ss * 2)), 0)
    for ch, cw in zip(text, widths):
        if ch == " ":
            cursor += cw
            continue
        frac = (cursor + cw / 2.0) / total
        if bottom:
            phi = 180.0 + (0.5 - frac) * span_deg
            rot = -(phi + 180.0)
        else:
            phi = (frac - 0.5) * span_deg
            rot = -phi
        phi += rng.normal(0.0, jitter_deg)
        px = cx + r * math.sin(math.radians(phi))
        py = cy - r * math.cos(math.radians(phi))

        tile = Image.new("L", tmp.size, 0)
        ImageDraw.Draw(tile).text((tmp.size[0] / 2, tmp.size[1] / 2), ch,
                                  font=font, fill=255, anchor="mm")
        tile = tile.rotate(rot, resample=Image.BICUBIC, expand=False)
        # per-glyph density: no two characters press identically
        arr = np.asarray(tile, dtype=np.float32) / 255.0
        arr *= float(np.clip(1.0 - abs(rng.normal(0.0, jitter_alpha)), 0.35, 1.0))
        tile = Image.fromarray((arr * 255).astype(np.uint8), "L")
        layer.paste(tile, (int(px - tmp.size[0] / 2), int(py - tmp.size[1] / 2)),
                    tile)
        cursor += cw

    layer = layer.resize((size, size), Image.LANCZOS)
    return np.asarray(layer, dtype=np.float32) / 255.0


def _emblem_mask(size: int, draw_emblem, ss: int = 3) -> np.ndarray:
    return _supersample_mask(draw_emblem, (size, size), ss)


def _default_emblem(size: int, letter: str):
    """Neutral centre emblem: a small open ring plus the institution initial."""

    def _draw(d: ImageDraw.ImageDraw, ss: int):
        c = size * ss / 2.0
        r = size * ss * 0.115
        d.ellipse([c - r, c - r, c + r, c + r], outline=255, width=max(1, int(1.6 * ss)))
        text = (letter or "S").upper()
        fs = max(4, int(size * ss * 0.10))
        f = _load_font(fs, condensed=True)
        # A monogram is the whole legend, not its first letter: shrink to sit
        # inside the inner ring instead of clipping "MIT" down to "M".
        target = size * ss * 0.185
        try:
            w = float(f.getlength(text))
            if w > target > 0:
                f = _load_font(max(4, int(fs * target / w)), condensed=True)
        except Exception:
            pass
        d.text((c, c), text, font=f, fill=255, anchor="mm")

    return _draw


# ------------------------------------------------------------------ render ---
@dataclass
class SealSpec:
    top_text: str
    bottom_text: str = ""
    center_text: str = ""
    diameter: int = 260
    ink_rgb: tuple[int, int, int] = (158, 14, 28)
    opacity: float = 0.88
    wear: float = 0.32
    rotation: float | None = None
    ring: float = 0.024          # outer ring thickness / diameter
    gap: float = 0.105           # space between outer ring and inner ring
    kind: str = "ink"            # ink | embossed
    arc_top: float = 172.0
    arc_bottom: float = 104.0
    seed: int | None = None
    font_ratio: float = 0.075
    keep_span: bool = False      # True: 短文字也铺满指定弧（CJK 丸印用）
    extra: dict = field(default_factory=dict)


def _render_base(spec: SealSpec, rng: np.random.Generator) -> np.ndarray:
    d = spec.diameter
    ss = 3
    rim_inset = d * 0.02          # blank margin outside the engraved ring

    def _draw_geo(draw: ImageDraw.ImageDraw, s: int):
        c = d * s / 2.0
        r_out = (d * s / 2.0) - rim_inset * s
        # outer ring
        draw.ellipse([c - r_out, c - r_out, c + r_out, c + r_out],
                     outline=255, width=max(2, int(d * spec.ring * s)))
        # inner hairline
        r_in = r_out - d * s * spec.gap
        draw.ellipse([c - r_in, c - r_in, c + r_in, c + r_in],
                     outline=255, width=max(1, int(d * s * 0.008)))

    geo = _supersample_mask(_draw_geo, (d, d), ss)

    # text band centre: midway between the inner edge of the outer ring and the hairline
    r_band = (d / 2.0) - rim_inset - d * (spec.ring + spec.gap) / 2.0
    top = _arc_text_mask(d, spec.top_text, r_band, (d / 2.0, d / 2.0),
                         spec.arc_top, int(d * spec.font_ratio), False, rng,
                         keep_span=spec.keep_span)
    base = np.clip(geo + top, 0.0, 1.0)

    if spec.bottom_text:
        bottom = _arc_text_mask(d, spec.bottom_text, r_band,
                                (d / 2.0, d / 2.0), spec.arc_bottom,
                                int(d * spec.font_ratio * 0.80), True, rng,
                                keep_span=spec.keep_span)
        base = np.clip(base + bottom, 0.0, 1.0)

    if spec.center_text:
        em = _emblem_mask(d, _default_emblem(d, spec.center_text))
        base = np.clip(base + em, 0.0, 1.0)

    return _edge_jitter(base, rng, amount=0.006)


def render_institutional_seal(top_text: str, bottom_text: str = "",
                              center_text: str = "", **kw) -> Image.Image:
    """Render one circular institutional seal as an RGBA overlay.

    ``top_text`` is the institution name exactly as it appears on the seal
    (e.g. "UNIVERSITY OF CALIFORNIA", not the first word of the domain).
    """
    spec = SealSpec(top_text=top_text, bottom_text=bottom_text,
                    center_text=center_text, **kw)
    rng = np.random.default_rng(spec.seed if spec.seed is not None
                                else random.randint(0, 2**31 - 1))

    mask = _render_base(spec, rng)
    alpha = _ink_alpha(mask, spec.wear, rng,
                       pool=0.55 if spec.kind == "ink" else 0.15)

    d = spec.diameter
    rgb = np.zeros((d, d, 3), np.float32)
    a = np.zeros((d, d), np.float32)

    if spec.kind == "embossed":
        # dry seal: no pigment at all. Relief catches light from upper-left, so we
        # store a signed shading field in the red channel and composite in "emboss".
        gy, gx = np.gradient(mask.astype(np.float32))
        relief = np.clip(gx * 0.8 + gy * 0.8, -1.0, 1.0)      # + = lit, - = shadow
        rgb[..., 0] = (relief * 0.5 + 0.5) * 255.0
        rgb[..., 1] = 255.0 - np.abs(relief) * 255.0
        rgb[..., 2] = 255.0
        a = np.clip(np.abs(relief) * 2.2 + mask * 0.25, 0.0, 1.0) * spec.opacity
    else:
        ink = np.array(spec.ink_rgb, np.float32)
        rgb[..., 0], rgb[..., 1], rgb[..., 2] = ink
        a = alpha * spec.opacity

    overlay = np.dstack([rgb, a * 255.0]).astype(np.uint8)
    img = Image.fromarray(overlay, "RGBA")

    rot = spec.rotation if spec.rotation is not None else float(rng.uniform(-4.5, 4.5))
    if abs(rot) > 0.01:
        img = img.rotate(rot, resample=Image.BICUBIC, expand=False)

    # ink is a physical transfer: soften exactly like everything else on the sheet
    arr = np.asarray(img, dtype=np.float32)
    arr[..., 3] = np.asarray(img.split()[3].filter(ImageFilter.GaussianBlur(0.55)),
                             dtype=np.float32)
    arr[..., 3] *= 1.0
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGBA")


def render_rubber_stamp(text: str, width: int = 420, height: int = 120,
                        ink_rgb: tuple[int, int, int] = (170, 22, 40),
                        filled: bool = False, frame: bool = True,
                        opacity: float = 0.92, wear: float = 0.55,
                        seed: int | None = None) -> Image.Image:
    """Rectangular rubber stamp ("PAID IN FULL", "OFFICIAL", date stamps).

    Replaces the CSS ``.stamp`` box: that box had a 3px solid border, a Bootstrap
    success-green fill, uniform 32px bold text and a single rotate(-5deg) - a
    printed badge, not an impression. Here every glyph sits on its own baseline,
    letterspacing drifts, the frame is eroded under the same ink field, and the
    whole impression is rotated by a random 2-9 degrees.
    """
    rng = np.random.default_rng(seed if seed is not None else random.randint(0, 2**31 - 1))
    ss = 3
    W, H = width * ss, height * ss

    def _draw(d: ImageDraw.ImageDraw, s: int):
        if frame:
            inset = int(W * 0.045)
            d.rounded_rectangle([inset, inset * 1.4, W - inset, H - inset * 1.4],
                                radius=int(H * 0.10), outline=255,
                                width=max(2, int(H * 0.045)))
        # glyph-by-glyph placement with drift so the frame is not a typeset box
        n = len(text)
        f = _load_font(int(H * (0.42 if not filled else 0.40)), condensed=True)
        advance = [max(1.0, f.getlength(ch)) for ch in text]
        total = sum(advance)
        x = (W - total) / 2.0
        for ch, adv in zip(text, advance):
            dy = rng.normal(0.0, H * 0.0055)
            d.text((x, H / 2 + dy), ch, font=f, fill=255, anchor="lm")
            x += adv * (1.0 + rng.normal(0.0, 0.035))

    geo = _supersample_mask(_draw, (width, height), ss)
    alpha = _ink_alpha(geo, wear, rng, pool=0.75, starve=9)

    ink = np.array(ink_rgb, np.float32)
    rgb = np.zeros((height, width, 3), np.float32)
    rgb[..., 0], rgb[..., 1], rgb[..., 2] = ink
    a = alpha

    overlay = np.dstack([rgb, a * 255.0 * opacity]).astype(np.uint8)
    img = Image.fromarray(overlay, "RGBA")
    img = img.rotate(float(rng.uniform(2.0, 9.0) * (1 if rng.random() > 0.5 else -1)),
                     resample=Image.BICUBIC, expand=True)
    alpha_ch = img.split()[3].filter(ImageFilter.GaussianBlur(0.5))
    img.putalpha(alpha_ch)
    return img


# --------------------------------------------------------------- compositing --
def stamp_onto(page: Image.Image, overlay: Image.Image,
               xy: tuple[int, int], mode: str = "ink") -> Image.Image:
    """Composite a stamp onto a page.

    mode="ink"    pigment multiplies - paper texture and printing underneath stay visible
    mode="emboss" dry seal - no colour, only a lit/shadowed relief
    mode="alpha"  plain alpha over (screenshots, flat UI mockups)
    """
    base = page.convert("RGBA")
    if mode == "alpha":
        layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
        layer.paste(overlay, xy, overlay)
        return Image.alpha_composite(base, layer).convert("RGB")

    px, py = xy
    size = (base.size[0], base.size[1])
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    layer.paste(overlay, (px, py), overlay)
    a = np.asarray(layer, np.float32)          # 0..255 domain throughout
    b = np.asarray(base, np.float32)

    if mode == "emboss":
        relief = (a[..., 0] - 127.5) / 127.5    # +1 lit .. -1 shadow
        weight = (a[..., 3:4] / 255.0) * 0.95
        out = b[..., :3] + weight * (relief[..., None] * 42.0)
        return Image.fromarray((np.clip(out, 0, 255)).astype(np.uint8), "RGB")

    ink = a[..., :3]                            # already the ink colour
    alpha = (a[..., 3:4] / 255.0) * 0.94
    paper = b[..., :3]
    # pigment sits on the sheet and multiplies what is already printed there
    out_rgb = paper * (1.0 - alpha) + (paper * ink / 255.0) * alpha
    out_rgb = out_rgb * (1.0 - 0.16 * alpha) + (ink * 0.72) * (0.16 * alpha)
    return Image.fromarray((np.clip(out_rgb, 0, 255)).astype(np.uint8), "RGB")


def apply_page_psf(page: Image.Image, sigma: float | None = None) -> Image.Image:
    """One optical transfer function for the whole sheet.

    The old pipeline blurred the page and *then* drew a razor-sharp seal on top.
    Every element of a photographed sheet shares one PSF; a perfectly crisp seal
    on a soft page is the loudest possible signal that the two came from
    different sources.
    """
    if sigma is None:
        sigma = random.uniform(0.45, 0.9)
    return page.filter(ImageFilter.GaussianBlur(radius=sigma))


# -------------------------------------------------------------------- demo ---
if __name__ == "__main__":
    import sys
    from pathlib import Path

    out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    out.mkdir(parents=True, exist_ok=True)

    seal = render_institutional_seal(
        "UNIVERSITY OF CALIFORNIA", "OFFICE OF THE REGISTRAR", "B",
        diameter=280, seed=7)
    seal.save(out / "seal_ink.png")

    emb = render_institutional_seal("UNIVERSITY OF CALIFORNIA",
                                    "BERKELEY", "B", diameter=280,
                                    kind="embossed", seed=11)
    emb.save(out / "seal_embossed.png")

    rub = render_rubber_stamp("PAID IN FULL", seed=3)
    rub.save(out / "stamp_paid.png")

    # side-by-side against the old renderer, on the same paper
    from PIL import Image as I
    paper = I.new("RGB", (900, 380), (252, 251, 249))
    # paper fibre so the multiply blend has something to modulate
    tex = np.asarray(paper, np.float32)
    rng = np.random.default_rng(1)
    tex += rng.normal(0, 1.6, tex.shape)
    paper = I.fromarray(np.clip(tex, 0, 255).astype(np.uint8), "RGB")
    paper = stamp_onto(paper, seal, (40, 50))
    paper = stamp_onto(paper, emb, (330, 40), mode="emboss")
    paper = stamp_onto(paper, rub, (330, 240))
    paper = apply_page_psf(paper, 0.65)
    paper.save(out / "seal_preview.png")
    print(f"wrote 5 files to {out.resolve()}")
