"""照片池：data/photos/ 下的学生照片，按身份稳定选图。

为什么要有这个模块：照片池原本只有机器人侧（`handlers/photo_commands.py` 上传、
`onestudent/img_generator.py` 贴到日本学生证）会用，管理后台的「生成材料」直接
绕过了它 —— 用户在 /photos 页面上传了照片，生成的 PDF/PNG 里依然没有照片，
因为 `admin_web/app.py::_render_one()` 压根没把照片传下去。

统一入口后，后台、机器人、各条文档线都用同一份「哪个学生贴哪张脸」的规则：
seed 相同 → 选到同一张照片，所以同一份材料里的学生证和在读证明不会出现两张脸。

接口：
    list_photos()                  -> list[Path]
    pick_photo(seed)               -> Path | None
    photo_data_uri(seed, size)     -> str            （PNG data URI，失败返回 ""）
"""
from __future__ import annotations

import base64
import hashlib
from io import BytesIO
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
PHOTO_DIR = BASE_DIR / "data" / "photos"
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def list_photos() -> list[Path]:
    """照片池里的候选照片，按文件名排序（顺序稳定，seeded 选图才可复现）。"""
    try:
        if not PHOTO_DIR.is_dir():
            return []
        return sorted(
            p for p in PHOTO_DIR.iterdir()
            if p.is_file()
            and p.suffix.lower() in PHOTO_EXTS
            and not p.name.startswith(".")          # 跳过 macOS ._xxx 之类的垃圾
        )
    except Exception:                                # noqa: BLE001
        return []


def pick_photo(seed: str = "") -> "Path | None":
    """按 seed 稳定挑一张照片；池子为空返回 None。

    不重试、不随机：同一 seed 在任何进程里、任何时间都必须选出同一张图，
    否则同一订单的两份材料会各贴一张脸。
    """
    pool = list_photos()
    if not pool:
        return None
    digest = hashlib.md5(str(seed or "").encode("utf-8", "ignore")).digest()
    return pool[digest[0] % len(pool)]


def photo_data_uri(seed: str = "", size=(360, 450), path=None) -> str:
    """照片裁成 size 后的 PNG data URI（模板里直接 <img src=...>）。

    返回 "" 表示没有照片或读不出来 —— 模板必须能容忍空串（跳过 <img>），
    不能因为照片池空着就整份文档生成失败。
    """
    src = Path(path) if path else pick_photo(seed)
    if not src:
        return ""
    try:
        from PIL import Image, ImageOps
        img = ImageOps.fit(Image.open(src).convert("RGB"), size, Image.LANCZOS)
        buf = BytesIO()
        img.save(buf, "PNG", optimize=True)
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception as exc:                         # noqa: BLE001
        print(f"Warning: 照片不可用 {src}: {exc}")
        return ""


def photo_file_inline_bytes(seed: str = "", size=(360, 450)) -> "bytes | None":
    """PIL 直接贴图用（学生证这类位图文档）需要的原始字节。"""
    src = pick_photo(seed)
    if not src:
        return None
    try:
        return src.read_bytes()
    except Exception:                                # noqa: BLE001
        return None
