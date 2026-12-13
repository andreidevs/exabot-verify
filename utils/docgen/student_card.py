"""校园卡（学生证）渲染：CR80 横版 1011×638（85.6×54mm @300dpi）。

设计原则（针对 SheerID 的文档要求，而不是「看着像证件」）：
* 必须能读出三样东西——**全名**、**机构名/校标**、**当前学期或有效期日期**；
* 条码必须是**真实可解码**的 Code 39，印的是学号（随机竖条是硬破绽）；
* 品牌色、学号格式、邮箱域全部取自 `utils.university_registry`，
  与课表 / 学费回执 / 在读证明共用同一份数据源。

用法（CLI 会生成一张示例卡）：
    python utils/student_card.py --school iit --first Yuxuan --last Li \
        --sid A20371946 --program "Computer Science (B.S.)" \
        --term "Fall 2026" --valid "08/31/2027" --out card.png
"""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

try:
    from . import registry as ureg
    from .barcode import code39_image
except ImportError:                                   # 直接以脚本运行时的回退
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from . import registry as ureg
    from .barcode import code39_image

CARD_W, CARD_H = 1011, 638
INK = (33, 33, 36)
MUTED = (108, 112, 122)
RULE = (198, 201, 208)


def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    from . import fonts

    return fonts.load_named(name, size)


def render_student_card(*, university_key: str = "iit", first: str, last: str,
                        student_id: str, program: str = "", term: str = "",
                        valid_thru: str = "", status: str = "Active Student",
                        photo: str | None = None, seed: int | None = None) -> Image.Image:
    spec = ureg.get(university_key)
    brand = tuple(int(spec.primary.hex.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)) \
        if hasattr(spec.primary, "hex") else (200, 16, 46)

    img = Image.new("RGB", (CARD_W, CARD_H), (252, 252, 251))
    d = ImageDraw.Draw(img)

    # ── 顶部品牌条 ────────────────────────────────────────────────
    d.rectangle([0, 0, CARD_W, 132], fill=brand)
    d.text((40, 34), "illinois tech" if university_key == "iit" else spec.short_name.lower(),
           font=_font("arialbi.ttf", 52), fill=(255, 255, 255))
    d.text((42, 96), spec.legal_name.upper(), font=_font("arial.ttf", 15), fill=(255, 235, 238))
    tag = "ILLINOIS TECH ID" if university_key == "iit" else "STUDENT ID"
    d.text((CARD_W - 40, 40), tag, font=_font("arialbd.ttf", 19), fill=(255, 255, 255), anchor="ra")
    d.text((CARD_W - 40, 70), f"VALID {term.upper()}", font=_font("arial.ttf", 14),
           fill=(255, 226, 230), anchor="ra")

    # ── 照片位 ────────────────────────────────────────────────────
    box = (44, 172, 292, 468)
    if photo:
        try:
            ph = Image.open(photo).convert("RGB")
            ph = ph.resize((box[2] - box[0], box[3] - box[1]), Image.Resampling.LANCZOS)
            img.paste(ph, (box[0], box[1]))
        except Exception as exc:                       # 照片坏了不该让整卡失败
            print(f"[warn] 照片加载失败: {exc}")
            photo = None
    if not photo:
        d.rectangle(box, fill=(232, 234, 238), outline=RULE, width=2)
        d.text(((box[0] + box[2]) // 2, (box[1] + box[3]) // 2), "PHOTO",
               font=_font("arialbd.ttf", 22), fill=(150, 156, 166), anchor="mm")

    # ── 字段区 ────────────────────────────────────────────────────
    x = 336
    d.text((x, 176), "NAME", font=_font("arial.ttf", 14), fill=MUTED)
    d.text((x, 198), f"{first} {last}", font=_font("arialbd.ttf", 32), fill=INK)

    rows = [("CWID", student_id), ("PROGRAM", program or "Undeclared"),
            ("STATUS", status), ("VALID THRU", valid_thru or "—")]
    y = 258
    for label, value in rows:
        d.text((x, y), label, font=_font("arial.ttf", 14), fill=MUTED)
        d.text((x, y + 20), value, font=_font("arial.ttf", 24), fill=INK)
        d.line([x, y + 54, CARD_W - 44, y + 54], fill=(238, 240, 243), width=1)
        y += 60

    # ── 底部：真条码 + 学号 ───────────────────────────────────────
    d.line([44, 502, CARD_W - 44, 502], fill=RULE, width=2)
    try:
        bc = code39_image(student_id, module=2, height=62, quiet=8)
        img.paste(bc, (48, 514))
        d.text((48 + bc.width // 2, 592), student_id, font=_font("arial.ttf", 17),
               fill=INK, anchor="ma")
    except ValueError as exc:
        print(f"[warn] 条码渲染失败({exc})，跳过")

    d.text((CARD_W - 44, 516), "Property of Illinois Institute of Technology" if university_key == "iit"
           else f"Property of {spec.legal_name}", font=_font("arial.ttf", 12), fill=MUTED, anchor="ra")
    d.text((CARD_W - 44, 536), f"{spec.domain}  ·  {spec.portal_name}",
           font=_font("arial.ttf", 12), fill=MUTED, anchor="ra")
    d.text((CARD_W - 44, 560), "If found, please return to the Office of the Registrar.",
           font=_font("arial.ttf", 11), fill=MUTED, anchor="ra")
    return img


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--school", default="iit")
    ap.add_argument("--first", required=True)
    ap.add_argument("--last", required=True)
    ap.add_argument("--sid", required=True)
    ap.add_argument("--program", default="")
    ap.add_argument("--term", default="")
    ap.add_argument("--valid", default="")
    ap.add_argument("--photo", default=None)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    img = render_student_card(university_key=a.school, first=a.first, last=a.last,
                              student_id=a.sid, program=a.program, term=a.term,
                              valid_thru=a.valid, photo=a.photo)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    print("written:", out, img.size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
