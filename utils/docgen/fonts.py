"""Cross-platform font resolution for generated documents.

The upstream generators assumed Windows font directories (``C:\\Windows\\Fonts``).
Documents must render identically on the bot server (Linux), on macOS dev
machines, and on Windows, so every family resolves through this module:

* JP families prefer the bundled ``fonts/NotoSansJP.ttf`` variable font so a
  generated 在学証明書 looks the same everywhere and never falls back to a
  tofu box on a server without CJK fonts (OFL licensed, safe to bundle).
* Latin families prefer authentic system faces (Arial/Helvetica/DejaVu) and
  fall back to the bundled Noto Sans JP, whose Latin glyphs are proportional
  and acceptable for receipts and letters.
* Variable fonts get their weight axis set explicitly; the bundled Noto Sans JP
  defaults to Thin, which is far too light for official documents.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any, List, Optional

from PIL import ImageFont

_HERE = os.path.dirname(os.path.abspath(__file__))
_BUNDLED_DIR = os.path.join(_HERE, "fonts")

_JP_VARIABLE = "NotoSansJP.ttf"

_SEARCH_DIRS: List[str] = [
    _BUNDLED_DIR,
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
    "/System/Library/Fonts",
    "/System/Library/Fonts/Supplemental",
    "/Library/Fonts",
    os.path.expanduser("~/Library/Fonts"),
    "/usr/share/fonts/truetype/dejavu",
    "/usr/share/fonts/truetype/liberation",
    "/usr/share/fonts/truetype/noto",
    "/usr/share/fonts",
    "/usr/local/share/fonts",
]

_CANDIDATES = {
    "jp_regular": (
        _JP_VARIABLE,
        "NotoSansJP-Regular.otf",
        "YuGothM.ttc",
        "YuGothR.ttc",
        "meiryo.ttc",
        "msgothic.ttc",
        "NotoSansCJKjp-Regular.otf",
        "Hiragino Sans GB.ttc",
    ),
    "jp_bold": (
        _JP_VARIABLE,
        "NotoSansJP-Bold.otf",
        "YuGothB.ttc",
        "YuGothM.ttc",
        "meiryo.ttc",
        "msgothic.ttc",
        "NotoSansCJKjp-Bold.otf",
        "Hiragino Sans GB.ttc",
    ),
    "latin_regular": (
        "arial.ttf",
        "segoeui.ttf",
        "calibri.ttf",
        "verdana.ttf",
        "Arial.ttf",
        "Helvetica.ttc",
        "HelveticaNeue.ttc",
        "DejaVuSans.ttf",
        "LiberationSans-Regular.ttf",
        _JP_VARIABLE,
    ),
    "latin_bold": (
        "arialbd.ttf",
        "segoeuib.ttf",
        "calibrib.ttf",
        "verdanab.ttf",
        "Arial Bold.ttf",
        "Helvetica.ttc",
        "HelveticaNeue.ttc",
        "DejaVuSans-Bold.ttf",
        "LiberationSans-Bold.ttf",
        _JP_VARIABLE,
    ),
    "serif_regular": (
        "times.ttf",
        "georgia.ttf",
        "constan.ttf",
        "Times New Roman.ttf",
        "Georgia.ttf",
        "DejaVuSerif.ttf",
        "LiberationSerif-Regular.ttf",
        _JP_VARIABLE,
    ),
    "serif_bold": (
        "timesbd.ttf",
        "georgiab.ttf",
        "constanb.ttf",
        "Times New Roman Bold.ttf",
        "Georgia Bold.ttf",
        "DejaVuSerif-Bold.ttf",
        "LiberationSerif-Bold.ttf",
        _JP_VARIABLE,
    ),
}

# Weight-axis values applied when the resolved file is a variable font.
_VAR_WEIGHTS = {
    "jp_regular": 400,
    "jp_bold": 700,
    "latin_regular": 400,
    "latin_bold": 700,
    "serif_regular": 400,
    "serif_bold": 700,
}


def bundled_path(filename: str) -> Optional[str]:
    path = os.path.join(_BUNDLED_DIR, filename)
    return path if os.path.exists(path) else None


def find_font_path(family: str) -> Optional[str]:
    for name in _CANDIDATES.get(family, ()):
        for directory in _SEARCH_DIRS:
            path = os.path.join(directory, name)
            if os.path.exists(path):
                return path
    return None


def load_named(name: str, size: int) -> ImageFont.FreeTypeFont:
    """Load a font by exact filename from any search directory.

    Preserves the upstream ``_font(name, size)`` behaviour (callers pass real
    font file names such as ``arialbd.ttf``) while working on every platform.
    Falls back to the family resolver, then to PIL's default bitmap font.
    """
    for directory in _SEARCH_DIRS:
        path = os.path.join(directory, name)
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:  # noqa: BLE001
                break
    for family in ("latin_bold", "latin_regular", "jp_bold", "jp_regular"):
        path = find_font_path(family)
        if path:
            try:
                return _apply_weight(ImageFont.truetype(path, size), family)
            except Exception:  # noqa: BLE001
                continue
    return ImageFont.load_default()


def _apply_weight(font: Any, family: str) -> Any:
    weight = _VAR_WEIGHTS.get(family)
    if weight is None:
        return font
    try:
        axes = font.get_variation_axes()
    except Exception:  # noqa: BLE001
        return font
    if not axes:
        return font
    try:
        font.set_variation_by_axes([weight])
    except Exception:  # noqa: BLE001
        pass
    return font


@lru_cache(maxsize=256)
def load(family: str, size: int) -> ImageFont.FreeTypeFont:
    """Cached family font load: ``load("jp_bold", 30)`` and similar."""
    path = find_font_path(family)
    if path:
        try:
            return _apply_weight(ImageFont.truetype(path, size), family)
        except Exception:  # noqa: BLE001
            pass
    return ImageFont.load_default()