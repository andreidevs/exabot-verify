"""Procedural pen signatures.

A registrar letter without a signature glyph is a stronger tell than any pixel
statistic: the "signature block" in these documents was a bare rule with a typed
name under it. Real letters carry a wet-ink or scanned signature, and the seal is
stamped *over* it.

The output is a supersampled polyline bundle - not a font render - so the stroke
width breathes, the pen lifts between name parts, and the baseline drifts the way
a hand does. Everything is seeded, so a given name always signs the same way and
the same name on two documents looks like the same person.
"""

from __future__ import annotations

import math
import random
from typing import Iterable, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFilter

Point = Tuple[float, float]

#: Ink colours real signatures land on: ballpoint blue-black, rollerball black,
#: and a faded blue that has been sitting in a scanner feeder for a decade.
INK_BALLPOINT = (26, 28, 52)
INK_BLACK = (24, 24, 26)
INK_FADED = (54, 62, 96)


def _name_parts(name: str) -> list[str]:
    cleaned = "".join(ch for ch in name if ch.isalpha() or ch in " -'.")
    parts = [p for p in cleaned.replace("-", " ").split() if p]
    # Honorifics and suffixes are not signed as their own stroke.
    drop = {"dr", "dr.", "mr", "mr.", "ms", "ms.", "mrs", "mrs.", "prof", "prof.",
            "jr", "jr.", "sr", "sr.", "ii", "iii", "phd", "ph.d."}
    kept = [p for p in parts if p.lower() not in drop]
    return kept or parts or ["X"]


def _loop(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float,
          width: int, ink) -> None:
    draw.ellipse([cx - r, cy - r * 0.62, cx + r, cy + r * 0.62],
                 outline=ink, width=width)


def _stroke(draw: ImageDraw.ImageDraw, pts: Sequence[Point], width: int, ink) -> None:
    if len(pts) > 1:
        draw.line(list(pts), fill=ink, width=width, joint="curve")


def render_signature(name: str, width: int = 340, height: int = 130,
                     ink: Sequence[int] = INK_BALLPOINT, seed: int | None = None,
                     slant: float = -0.16, ss: int = 3) -> Image.Image:
    """Draw a handwritten-looking signature for *name* on a transparent canvas."""
    rng = random.Random(seed if seed is not None else abs(hash(name)) % 65536)
    W, H = width * ss, height * ss
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    parts = _name_parts(name)
    ink_rgba = (ink[0], ink[1], ink[2], 255)
    base = H * 0.58
    margin_x = W * 0.06
    slot = (W - 2 * margin_x) / max(1, len(parts))

    for idx, part in enumerate(parts):
        x0 = margin_x + idx * slot
        x1 = x0 + slot * rng.uniform(0.72, 0.94)
        # First letter is a tall capital with a looped stem.
        # First letter is a tall capital with a looped stem. cap_h is kept well
        # under the slot width - a signature reads as handwriting only while the
        # x-height stays small relative to the word length.
        cap_h = slot * rng.uniform(0.20, 0.28)
        pen = max(2, int(ss * rng.uniform(2.0, 2.8)))
        n = max(14, int((x1 - x0) / (2.0 * ss)))
        pts: list[Point] = []
        for i in range(n):
            t = i / (n - 1)
            x = x0 + (x1 - x0) * t
            # cursive body: two harmonics + slow baseline drift
            y = (base
                 - cap_h * math.exp(-((t - 0.06) ** 2) / 0.012)          # capital swell
                 + cap_h * 0.26 * math.sin(t * math.tau * rng.uniform(1.6, 2.6) + idx)
                 + cap_h * 0.10 * math.sin(t * math.tau * 5.1 + idx * 2.0)
                 + cap_h * 0.12 * (t - 0.5)                               # drift
                 + rng.uniform(-0.5, 0.5) * ss)
            x += slant * (base - y)                                       # sheared to the right
            pts.append((x, y))
        _stroke(draw, pts, pen, ink_rgba)

        # Loops: the scribble that makes cursive read as cursive.
        for _ in range(rng.randint(0, 2)):
            t = rng.uniform(0.18, 0.88)
            cx = x0 + (x1 - x0) * t + slant * cap_h * 0.5
            cy = base - cap_h * rng.uniform(0.05, 0.38)
            _loop(draw, cx, cy, cap_h * rng.uniform(0.14, 0.26), pen, ink_rgba)

        # Letter crossings - short vertical ticks inside the word body.
        for k in range(rng.randint(1, 3)):
            t = (k + rng.random()) / 4.0
            x = x0 + (x1 - x0) * t + slant * cap_h * 0.5
            top = base - cap_h * rng.uniform(0.45, 0.70)
            _stroke(draw, [(x, top), (x + rng.uniform(-1, 1) * ss, base + cap_h * 0.06)],
                    max(1, pen - 1), ink_rgba)

    # Trailing swash under the last name.
    last_x = margin_x + (len(parts) - 1) * slot + slot * 0.55
    swash = [(last_x + i * 3.0 * ss,
              base + (H * 0.10) * math.sin(i / 5.0) + i * 0.5 * ss)
             for i in range(int(rng.uniform(8, 16)))]
    _stroke(draw, swash, max(2, int(ss * 2.4)), ink_rgba)

    canvas = canvas.resize((width, height), Image.LANCZOS)
    # Ink sits slightly into the paper: a faint bleed, never a hard vector edge.
    bleed = canvas.filter(ImageFilter.GaussianBlur(0.6))
    alpha = bleed.getchannel("A").point(lambda v: int(v * 0.55))
    bleed.putalpha(alpha)
    return Image.alpha_composite(canvas, bleed)


def place_signature(page: Image.Image, name: str, xy: Tuple[int, int],
                    box: Tuple[int, int] = (340, 130),
                    ink: Sequence[int] = INK_BALLPOINT,
                    rotation: float | None = None,
                    seed: int | None = None) -> Image.Image:
    """Composite a signature onto *page* so its top-left sits at *xy*."""
    sig = render_signature(name, box[0], box[1], ink, seed=seed)
    rot = rotation if rotation is not None else random.Random(seed).uniform(-3.0, 2.0)
    if abs(rot) > 0.01:
        sig = sig.rotate(rot, resample=Image.BICUBIC, expand=False)
    page.alpha_composite(sig, dest=xy) if page.mode == "RGBA" else page.paste(
        sig, xy, sig)
    return page
