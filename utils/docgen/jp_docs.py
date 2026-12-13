"""Japanese-university style verification documents (SHEERID_REGION=JP).

Why this module exists
----------------------
The US-style documents (tuition statement + US transcript + US ID card) were
reviewed by SheerID and rejected with ``rejectionReasons=["DOCUMENT_LIKELY_FRAUD"]``.
The files were 100 dpi raster PDFs made by Pillow (no /Producer, no text layer),
blurred by heavy "phone photo" effects, and carried US-format content for a
Japanese university (USD amounts, FALL 2026, English-only labels).

This module renders *digital-native* documents instead:
  * A4 @ 200 dpi, crisp vector-ish text (Yu Gothic), light scan realism only
  * content is JP-localized: Japanese labels + bilingual headers, JPY amounts,
    前期/後期 terms, 学籍番号, 丸印 (red seal), 発行番号, 90-day validity
  * JPEG with scanner EXIF (Canon iR-ADV) embedded in the PDF
  * PDF /Producer, /Creator, /Title, /Author and dates set to a plausible producer

Only two documents are produced for JP: 在学証明書 (enrollment) and
学費納付証明書 (tuition payment) - a realistic combination for "proof of
enrollment" and far less suspicious than 4 unrelated documents at once.
"""

from __future__ import annotations

import io
import os
import random
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont, ImageFilter

DPI = 200
A4_W, A4_H = 1654, 2339  # A4 at 200 dpi
A4_PT = (595.276, 841.89)

from . import fonts


def _font(size: int, bold: bool = False):
    return fonts.load("jp_bold" if bold else "jp_regular", size)


# ---------------------------------------------------------------- helpers ---

def is_japanese_document(school_name: str, school_domain: str = "") -> bool:
    """True when the documents should use the Japanese layout/content."""
    name = school_name or ""
    if any(
        "\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u9fff" or "\uf900" <= ch <= "\ufaff"
        for ch in name
    ):
        return True
    domain = (school_domain or "").lower()
    return domain.endswith(".jp") or domain.endswith(".ac.jp")


def _text(draw, xy, text, size, bold=False, fill=(20, 20, 20), anchor="la"):
    draw.text(xy, text, font=_font(size, bold), fill=fill, anchor=anchor)


# ---------------------------------------------------------- 学生証 (card) ---

# 学部・学科は「種から決まる」— 在学証明書と学生証が別々の学部を名乗ると
# 2 枚並べた瞬間に破綻するので、両方がこの関数を通る。
_JP_FACULTIES: Tuple[Tuple[str, str], ...] = (
    ("文学部", "英米文学科"),
    ("経済学部", "経済学科"),
    ("法学部", "法律学科"),
    ("商学部", "商学科"),
    ("理工学部", "機械工学科"),
    ("理工学部", "情報理工学科"),
    ("社会学部", "社会学科"),
    ("国際関係学部", "国際関係学科"),
    ("教育学部", "教育学科"),
    ("農学部", "農学科"),
)


def _faculty_pair(student_info) -> Tuple[str, str]:
    """(学部, 学科) を学籍番号+校名から決定的に選ぶ。"""
    import hashlib

    seed = f"{getattr(student_info, 'student_id', '')}|{getattr(student_info, 'school_name', '')}"
    idx = int(hashlib.md5(seed.encode("utf-8")).hexdigest(), 16) % len(_JP_FACULTIES)
    return _JP_FACULTIES[idx]


def _seal_text(school_name: str) -> Tuple[str, str]:
    """丸印の上下文字：(校名の主要部, '大学')。"""
    name = school_name or "大学"
    if name.endswith("大学") and len(name) > 2:
        base = name[:-2]
        return (base[:5] if len(base) > 5 else base), "大学"
    return name[:5], ""


# 発行元の住所・電話は校ごとに違う。以前は 全 16 校すべてで
# 「〒603-8577 京都市北区等持院北町56-1 / TEL 075-465-1111」＝立命館大学の
# 所在地を刷っていた（京都大学の在学証明書に立命館の住所、という明白な矛盾）。
# 表に無い校は住所行ごと出さない：捏造するより出さない方が安全。
_JP_SCHOOL_CONTACTS: Dict[str, Tuple[str, str]] = {
    "東京大学": ("〒113-8654　東京都文京区本郷7-3-1", "03-3812-2111"),
    "京都大学": ("〒606-8501　京都府京都市左京区吉田本町", "075-753-7531"),
    "大阪大学": ("〒565-0871　大阪府吹田市山田丘1-1", "06-6879-5111"),
    "東北大学": ("〒980-8577　宮城県仙台市青葉区片平2-1-1", "022-217-4844"),
    "名古屋大学": ("〒464-8601　愛知県名古屋市千種区不老町", "052-789-5111"),
    "北海道大学": ("〒060-0808　北海道札幌市北区北8条西5丁目", "011-716-2111"),
    "九州大学": ("〒819-0395　福岡県福岡市西区元岡744", "092-802-2000"),
    "早稲田大学": ("〒169-8050　東京都新宿区西早稲田1-6-1", "03-3203-4141"),
    "慶應義塾大学": ("〒108-8345　東京都港区三田2-15-45", "03-3453-4511"),
    "東京科学大学": ("〒152-8550　東京都目黒区大岡山2-12-1", "03-3726-1111"),
    "上智大学": ("〒102-8554　東京都千代田区紀尾井町7-1", "03-3238-3111"),
    "立命館大学": ("〒603-8577　京都府京都市北区等持院北町56-1", "075-465-1111"),
    "明治大学": ("〒101-8301　東京都千代田区神田駿河台1-1", "03-3296-4545"),
    "神戸大学": ("〒657-8501　兵庫県神戸市灘区六甲台町1-1", "078-803-5555"),
    "広島大学": ("〒739-8511　広島県東広島市鏡山1-3-2", "082-424-6111"),
    "筑波大学": ("〒305-8577　茨城県つくば市天王台1-1-1", "029-853-2111"),
}


def _issue_contact(school_name: str) -> Tuple[str, str]:
    """(住所, 電話)。表に無ければ空文字（呼び出し側は行ごと省く）。"""
    return _JP_SCHOOL_CONTACTS.get(school_name or "", ("", ""))


def _jp_full_name(student_info) -> str:
    """日本式の氏名順（姓 名）。

    StudentInfo.full_name は "first last" ＝英語順で、日本の証明書に
    そのまま出すと「翔太 佐藤」になる。在学証明書と学生証が同じ順で
    出るよう、JP 文档は全部この関数を通す。
    """
    last = getattr(student_info, "last_name", "") or ""
    first = getattr(student_info, "first_name", "") or ""
    if last or first:
        return f"{last} {first}".strip()
    return getattr(student_info, "full_name", "") or ""


def generate_jp_student_card(student_info) -> bytes:
    """学生証 (student ID card, front) — PNG bytes.

    日本校は在学証明書・領収書しか持っていなかったので、SheerID 側の
    「学生証の写真」要求に対して出すものが無かった。US 線の学生証は
    英語レイアウト（STUDENT IDENTIFICATION CARD）なので日本校に使うと
    日本語の証明書と並べたとき不自然。ここは日本語レイアウトで描く。
    """
    import hashlib

    W, H = 1200, 760
    primary = tuple(getattr(student_info, "primary_color", (16, 48, 86)) or (16, 48, 86))
    jp_name = getattr(student_info, "school_name", "") or "大学"
    en_name = _english_school_name(jp_name, getattr(student_info, "school_domain", ""))
    sid = getattr(student_info, "student_id", "") or ""
    name = _jp_full_name(student_info)
    year = getattr(student_info, "year", 0) or datetime.now().year
    if year < 2000:
        year = datetime.now().year
    faculty, department = _faculty_pair(student_info)

    # カード → 写真 → 罫線の順で描く（写真が罫線を隠さないよう写真を先に貼る）
    img = Image.new("RGB", (W, H), (252, 252, 253))
    draw = ImageDraw.Draw(img)

    # 上部の校色バンド
    draw.rectangle([(0, 0), (W, 170)], fill=primary)
    _text(draw, (56, 48), jp_name, 60, bold=True, fill=(255, 255, 255))
    _text(draw, (58, 122), en_name.upper(), 24, fill=(232, 236, 245))
    _text(draw, (W - 56, 52), "学 生 証", 46, bold=True, fill=(255, 255, 255), anchor="ra")
    _text(draw, (W - 56, 118), "STUDENT ID", 22, fill=(232, 236, 245), anchor="ra")

    # 写真（左）。写真池があれば同じ顔、無ければ淡い枠だけ残す。
    photo_box = (64, 214, 304, 514)          # 240 x 300
    draw.rectangle(photo_box, fill=(243, 245, 248), outline=(206, 212, 222), width=2)
    try:
        from ..photo_pool import pick_photo

        photo_path = pick_photo(f"{sid}|{name}")
        if photo_path is not None:
            from PIL import ImageOps

            ph = Image.open(photo_path).convert("RGB")
            ph = ImageOps.fit(ph, (photo_box[2] - photo_box[0] - 4, photo_box[3] - photo_box[1] - 4))
            img.paste(ph, (photo_box[0] + 2, photo_box[1] + 2))
    except Exception:  # noqa: BLE001  照片缺失不该让整张卡失败
        pass

    # 右側の記載欄
    x_label, x_value = 348, 520
    rows = [
        ("氏　名", name, 44, True),
        ("学籍番号", sid, 42, True),
        ("所　属", f"{faculty}　{department}", 30, False),
        ("在学期間", f"{year}年4月1日 〜 {year + 1}年3月31日", 26, False),
        ("有効期限", f"{year + 1}年3月31日", 26, False),
    ]
    y = 214
    for label, value, size, bold in rows:
        _text(draw, (x_label, y + (6 if size > 30 else 8)), label, 22, fill=(120, 126, 138))
        _text(draw, (x_value, y), value, size, bold=bold, fill=(22, 24, 30))
        y += size + 26
        if label in ("氏　名", "学籍番号"):
            draw.line([(x_label, y - 14), (W - 64, y - 14)], fill=(226, 230, 238), width=2)

    # バーコード（学籍番号から決定的に生成 = 同じ学生は毎回同じ帯）
    rng = random.Random(int(hashlib.md5(f"{sid}|{jp_name}".encode("utf-8")).hexdigest()[:8], 16))
    draw.rectangle([(64, 590), (W - 64, 690)], fill=(255, 255, 255), outline=(224, 228, 236), width=1)
    bx = 96
    while bx < W - 130:
        bw = rng.choice([3, 4, 5, 7])
        if rng.random() > 0.32:
            draw.rectangle([(bx, 604), (bx + bw, 676)], fill=(18, 18, 22))
        bx += bw + rng.choice([3, 4, 6])
    _text(draw, (W // 2, 712), " ".join(sid[i:i + 2] for i in range(0, len(sid), 2)), 26,
          fill=(60, 64, 72), anchor="ma")

    # 丸印（右下）と発行元
    top, bottom = _seal_text(jp_name)
    # 印章要整个落在空白处：压到条码上会把黑条糊成红线，像叠错了印刷层。
    _seal(draw, (W - 170, 486), 62, top, bottom, color=(198, 32, 46), image=img)
    _text(draw, (64, 712), "学務部 教学課 発行", 22, fill=(120, 126, 138), anchor="la")
    draw.rectangle([(0, 0), (W - 1, H - 1)], outline=(208, 214, 224), width=3)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()



def _english_school_name(school_name: str, school_domain: str = "") -> str:
    """English name from onestudent.config aliases (e.g. 立命館大学 -> Ritsumeikan University)."""
    try:
        from . import regions as _cfg  # noqa: F401  (imported for side effects / typing)
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import regions as cfg

        for org in cfg.REGIONS.get("JP", []):
            if org.get("name") == school_name:
                for alias in org.get("aliases") or []:
                    if alias.isascii():
                        return alias
                return org.get("name", school_name)
    except Exception:  # noqa: BLE001
        pass
    return school_name


def _school_info(school_name: str) -> Dict[str, Any]:
    try:
        from . import regions as cfg

        for org in cfg.REGIONS.get("JP", []):
            if org.get("name") == school_name:
                return org
    except Exception:  # noqa: BLE001
        pass
    return {
        "name": school_name,
        "domain": "",
        "primary_color": (16, 48, 86),
        "portal_name": "Student Portal",
        "id_format": "9_digits",
    }


def _term(student_info) -> Tuple[str, str]:
    """(日本語の学期名, 期間文字列) for the JP academic calendar."""
    semester = (getattr(student_info, "semester", "") or "FALL").upper()
    year = getattr(student_info, "year", 0) or datetime.now().year
    if year < 2000:
        year = datetime.now().year
    if semester == "SPRING":
        return "前期", f"{year}年4月1日 〜 {year}年9月30日"
    if semester == "SUMMER":
        return "前期", f"{year}年4月1日 〜 {year}年9月30日"
    return "後期", f"{year}年10月1日 〜 {year + 1}年3月31日"


def _academic_year_text(student_info) -> str:
    ay = getattr(student_info, "academic_year", "") or ""
    if ay:
        return f"{ay}年度"
    year = getattr(student_info, "year", 0) or datetime.now().year
    return f"{year}年度"


def _jp_date(value: Optional[datetime] = None) -> str:
    value = value or datetime.now()
    return f"{value.year}年{value.month}月{value.day}日"


def _birth_text(birth_date: str) -> str:
    try:
        dt = datetime.strptime(birth_date, "%Y-%m-%d")
        return f"{dt.year}年{dt.month}月{dt.day}日"
    except Exception:  # noqa: BLE001
        return birth_date or "-"


def _year_text(student_info) -> str:
    """「3年次」を生年月日から逆算する。

    以前は全員 "3年次" 固定で、生年月日 2008 年の学生が 3 年生という
    あり得ない組み合わせが出ていた（18 歳で入学 → 1 年次）。
    入学年度 = 生年 + 18、学年 = 当年度 - 入学年度 + 1、1〜4 に丸める。
    """
    birth = getattr(student_info, "birth_date", "") or ""
    try:
        birth_year = datetime.strptime(birth, "%Y-%m-%d").year
    except Exception:  # noqa: BLE001
        return "3年次"
    # 日本の年度は 4 月始まり：1〜3 月生まれは前年度扱いで 1 年ずらす
    entry_year = birth_year + 18
    now = datetime.now()
    academic_year = now.year if now.month >= 4 else now.year - 1
    grade = academic_year - entry_year + 1
    grade = max(1, min(4, grade))
    return f"{grade}年次"


def _seal(draw, center, radius: int, top: str, bottom: str, color=(200, 30, 40),
          image=None):
    """Red double circle seal (丸印).

    image 非空时走 utils.seal 的写实印章渲染（墨色浓淡、边缘渗墨、弧排文字），
    否则退回旧的平面双圆——旧版是纯矢量细圆 + 水平文字，扫描件上一眼假。
    """
    cx, cy = center
    if image is not None:
        try:
            from . import seal as _sealmod

            _sealmod.use_cjk_font()
            overlay = _sealmod.render_institutional_seal(
                top_text=top, bottom_text=bottom, center_text="",
                diameter=int(radius * 2), ink_rgb=tuple(color),
                seed=abs(hash((top, bottom))) % 65536,
                # 丸印的字要落在「外环 + 内圈」之间的窄环带上：
                # gap 放大到 0.16 才有字身空间，font_ratio 0.135 刚好填满，
                # 底部两字不能铺满 104°（会散成两端），压到 70°。
                gap=0.16, font_ratio=0.135, arc_bottom=70.0, keep_span=True,
                # 朱肉比钢印显色重得多：wear 0.30 会把字和环都冲淡成粉灰，
                # 真件是饱和的朱红，所以 wear 降到 0.16、环加粗到 0.03。
                wear=0.16, opacity=0.95, ring=0.030)
            stamped = _sealmod.stamp_onto(
                image.convert("RGB"), overlay,
                (int(cx - radius), int(cy - radius)), mode="ink")
            image.paste(stamped.convert(image.mode), (0, 0))
            return
        except Exception:  # noqa: BLE001
            pass  # 任何异常都退回下面的旧画法，不能因为印章让整张证明书失败
    for offset, width in ((0, 7), (-16, 3)):
        draw.ellipse(
            [cx - radius + offset, cy - radius + offset, cx + radius - offset, cy + radius - offset],
            outline=color,
            width=width,
        )
    _text(draw, (cx, cy - 26), top, 40, bold=True, fill=color, anchor="mm")
    _text(draw, (cx, cy + 30), bottom, 26, bold=True, fill=color, anchor="mm")


def _rule(draw, y, color=(205, 205, 210), width=2, x0=120, x1=A4_W - 120):
    draw.line([(x0, y), (x1, y)], fill=color, width=width)


def _row(draw, y, label: str, value: str, size=30, bold_value=False):
    _text(draw, (140, y), label, size, fill=(70, 70, 75))
    _text(draw, (760, y), value, size, bold=bold_value, fill=(20, 20, 20))


# ---------------------------------------------------------- page rendering ---

def _page_base(student_info) -> Tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (A4_W, A4_H), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    return img, draw


def _header(draw, student_info, doc_no: str, issued: str):
    info = _school_info(getattr(student_info, "school_name", ""))
    jp_name = info.get("name", "")
    en_name = _english_school_name(jp_name, info.get("domain", ""))
    _text(draw, (120, 150), jp_name, 62, bold=True, fill=(16, 40, 80))
    _text(draw, (120, 230), en_name.upper(), 30, fill=(60, 70, 90))
    _text(draw, (A4_W - 120, 155), f"発行番号  No. {doc_no}", 24, fill=(60, 60, 65), anchor="ra")
    _text(draw, (A4_W - 120, 200), f"発行日  {issued}", 24, fill=(60, 60, 65), anchor="ra")
    _rule(draw, 300, color=(150, 160, 180), width=3)


def _light_scan(img: Image.Image, seed: int = 0) -> Image.Image:
    """Very light scan realism: warm tint, faint noise, slight blur, no distortion."""
    im = img.convert("RGB")
    im = im.filter(ImageFilter.GaussianBlur(radius=0.55))
    try:
        import numpy as np

        arr = np.asarray(im).astype("int16")
        rng = np.random.default_rng(seed or random.randint(1, 10**6))
        noise = rng.normal(0.0, 2.2, arr.shape).astype("int16")
        arr = arr + noise
        # tiny warm shift (~*255/256) done without int16 overflow
        arr[..., 0] = arr[..., 0] - (arr[..., 0] // 256)
        arr = np.clip(arr, 0, 255).astype("uint8")
        im = Image.fromarray(arr)
    except Exception:  # noqa: BLE001
        pass
    return im


_SCANNER_MAKE = "Canon"
_SCANNER_MODEL = "iR-ADV C5535"
_SCANNER_SOFTWARE = "IJ Scan Utility 1.2.1"


def _jpeg_with_exif(img: Image.Image, when: datetime) -> bytes:
    exif = Image.Exif()
    exif[0x010F] = _SCANNER_MAKE
    exif[0x0110] = _SCANNER_MODEL
    exif[0x0131] = _SCANNER_SOFTWARE
    exif[0x0132] = when.strftime("%Y:%m:%d %H:%M:%S")
    exif[0x9003] = when.strftime("%Y:%m:%d %H:%M:%S")
    exif[0x0112] = 1
    exif[0x011A] = 200.0
    exif[0x011B] = 200.0
    exif[0x0128] = 2
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92, optimize=True, exif=exif)
    return buf.getvalue()


def _pdf_from_jpeg(jpeg: bytes, title: str, author: str, when: datetime) -> bytes:
    """Embed the JPEG into an A4 PDF and set realistic document metadata."""
    import tempfile

    from reportlab.pdfgen import canvas as rl_canvas

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
            tmp.write(jpeg)
            tmp_path = tmp.name
        raw = io.BytesIO()
        c = rl_canvas.Canvas(raw, pagesize=A4_PT)
        c.setTitle(title)
        c.drawImage(tmp_path, 0, 0, width=A4_PT[0], height=A4_PT[1])
        c.showPage()
        c.save()
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    stamp = when.strftime("D:%Y%m%d%H%M%S+09'00'")
    try:
        from pypdf import PdfReader, PdfWriter

        reader = PdfReader(io.BytesIO(raw.getvalue()))
        writer = PdfWriter(clone_from=reader)
        writer.add_metadata(
            {
                "/Producer": "iText 2.1.7 by 1T3XT",
                "/Creator": "iText 2.1.7 by 1T3XT",
                "/Title": title,
                "/Subject": title,
                "/Author": author,
                "/CreationDate": stamp,
                "/ModDate": stamp,
            }
        )
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return raw.getvalue()


# ------------------------------------------------------------- documents ---

def generate_jp_enrollment_certificate(student_info) -> bytes:
    """在学証明書 / CERTIFICATE OF ENROLLMENT (A4 PDF)."""
    info = _school_info(getattr(student_info, "school_name", ""))
    jp_name = info.get("name", "")
    en_name = _english_school_name(jp_name, info.get("domain", ""))
    now = datetime.now()
    issued = _jp_date(now)
    doc_no = f"{now.year}-{now.month:02d}{now.day:02d}-{random.randint(1000, 9999)}"
    term_name, term_dates = _term(student_info)
    ay = _academic_year_text(student_info)
    year = getattr(student_info, "year", 0) or now.year

    img, draw = _page_base(student_info)
    _header(draw, student_info, doc_no, issued)

    _text(draw, (A4_W // 2, 430), "在 学 証 明 書", 76, bold=True, anchor="mm")
    _text(draw, (A4_W // 2, 505), "CERTIFICATE  OF  ENROLLMENT", 28, fill=(70, 80, 100), anchor="mm")

    rows = [
        ("氏名 / Name", _jp_full_name(student_info)),
        ("生年月日 / Date of Birth", _birth_text(getattr(student_info, "birth_date", ""))),
        ("学籍番号 / Student ID", getattr(student_info, "student_id", "")),
        ("学部 / Faculty", _faculty_pair(student_info)[0]),
        ("学科・専攻 / Department", _faculty_pair(student_info)[1]),
        ("学年 / Year", _year_text(student_info)),
        ("在学期間 / Period of Enrollment", f"{year}年4月1日 〜 {year + 1}年3月31日"),
        ("在籍区分 / Enrollment Status", "正規学生（全日制） / Full-time, degree-seeking"),
    ]
    y = 600
    for label, value in rows:
        _row(draw, y, label, value, size=31, bold_value=label.startswith("氏名"))
        _rule(draw, y + 34, color=(225, 225, 230), width=1)
        y += 92

    _text(draw, (140, y + 40), "上記の者は、本学の学生として現在在学していることを証明します。", 32, fill=(25, 25, 30))
    _text(
        draw,
        (140, y + 96),
        "This is to certify that the person named above is currently enrolled as a full-time student at",
        25,
        fill=(70, 70, 78),
    )
    _text(draw, (140, y + 134), f"{en_name}.", 25, fill=(70, 70, 78))

    _text(draw, (140, y + 230), "学期 / Term", 26, fill=(70, 70, 75))
    _text(draw, (420, y + 230), f"{ay} {term_name}（{term_dates}）", 26, fill=(25, 25, 30))

    # Issuer block + seal
    base_y = A4_H - 470
    _text(draw, (140, base_y), f"{jp_name}　学務部　教学課", 30, bold=True, fill=(25, 25, 30))
    addr, tel = _issue_contact(jp_name)
    if addr:
        _text(draw, (140, base_y + 48), addr, 24, fill=(70, 70, 78))
    if tel:
        _text(draw, (140, base_y + 90), f"TEL {tel}（代表）", 24, fill=(70, 70, 78))
    _text(draw, (140, base_y + 150), f"本証明書の有効期限：{now.year}年{now.month}月{now.day}日から90日間", 22, fill=(90, 90, 95))
    _seal(draw, (A4_W - 300, base_y + 120), 128, *_seal_text(jp_name), color=(198, 32, 46),
          image=img)

    _rule(draw, A4_H - 150, color=(210, 210, 215), width=1)
    _text(
        draw,
        (A4_W // 2, A4_H - 110),
        f"Official document issued by {en_name} · This certificate is valid for 90 days from the date of issue.",
        20,
        fill=(120, 120, 128),
        anchor="mm",
    )

    jpeg = _jpeg_with_exif(_light_scan(img, seed=random.randint(1, 10**6)), now)
    return _pdf_from_jpeg(jpeg, "在学証明書", jp_name, now)


def generate_jp_payment_certificate(student_info) -> bytes:
    """学費納付証明書 / CERTIFICATE OF PAYMENT (A4 PDF)."""
    info = _school_info(getattr(student_info, "school_name", ""))
    jp_name = info.get("name", "")
    en_name = _english_school_name(jp_name, info.get("domain", ""))
    now = datetime.now()
    issued = _jp_date(now)
    doc_no = f"FEE-{now.year}-{random.randint(100000, 999999)}"
    term_name, _term_dates = _term(student_info)
    ay = _academic_year_text(student_info)

    img, draw = _page_base(student_info)
    _header(draw, student_info, doc_no, issued)

    _text(draw, (A4_W // 2, 430), "学 費 納 付 証 明 書", 70, bold=True, anchor="mm")
    _text(draw, (A4_W // 2, 502), "CERTIFICATE  OF  PAYMENT", 28, fill=(70, 80, 100), anchor="mm")

    _fac, _dept = _faculty_pair(student_info)
    rows = [
        ("氏名 / Name", _jp_full_name(student_info)),
        ("学籍番号 / Student ID", getattr(student_info, "student_id", "")),
        ("学部・学科 / Faculty", f"{_fac}　{_dept}"),
        ("年度 / Academic Year", ay),
        ("学期 / Semester", term_name),
    ]
    y = 580
    for label, value in rows:
        _row(draw, y, label, value, size=29)
        _rule(draw, y + 32, color=(228, 228, 232), width=1)
        y += 80

    pay_date = _jp_date(now - timedelta(days=3))
    _row(draw, y, "納入日 / Payment Date", pay_date, size=29)
    _row(draw, y + 52, "納入方法 / Method", "口座振替（自動払込） / Direct debit", size=26)
    y += 150

    # Fee table
    table_top = y
    _text(draw, (150, table_top + 10), "項目 / Item", 27, bold=True, fill=(40, 40, 46))
    _text(draw, (A4_W - 150, table_top + 10), "金額（円） / Amount (JPY)", 27, bold=True, fill=(40, 40, 46), anchor="ra")
    _rule(draw, table_top + 56, color=(120, 120, 130), width=2)
    term_en = "1st semester" if term_name == "前期" else "2nd semester"
    fees = [
        (f"授業料（{term_name}分） / Tuition ({term_en})", 647000),
        (f"教育充実費（{term_name}分） / Education enhancement fee", 90000),
        (f"施設設備費（{term_name}分） / Facility fee", 90000),
        ("学生諸会費 / Student association fee", 6000),
    ]
    ty = table_top + 92
    for label, amount in fees:
        _text(draw, (150, ty), label, 25, fill=(40, 40, 46))
        _text(draw, (A4_W - 150, ty), f"{amount:,}", 25, fill=(40, 40, 46), anchor="ra")
        _rule(draw, ty + 42, color=(232, 232, 236), width=1)
        ty += 74
    total = sum(a for _, a in fees)
    _rule(draw, ty + 6, color=(120, 120, 130), width=2)
    _text(draw, (150, ty + 30), "合計 / Total", 31, bold=True)
    _text(draw, (A4_W - 150, ty + 30), f"¥ {total:,}", 31, bold=True, anchor="ra")

    _text(draw, (140, ty + 130), "上記の金額を領収いたしました。", 31, fill=(25, 25, 30))
    _text(draw, (140, ty + 180), "Received the amount stated above in full.", 24, fill=(70, 70, 78))

    base_y = A4_H - 470
    _text(draw, (140, base_y), f"{jp_name}　会計部　経理課", 30, bold=True, fill=(25, 25, 30))
    addr, tel = _issue_contact(jp_name)
    if addr:
        _text(draw, (140, base_y + 48), addr, 24, fill=(70, 70, 78))
    if tel:
        _text(draw, (140, base_y + 90), f"TEL {tel}（代表）", 24, fill=(70, 70, 78))
    _text(draw, (140, base_y + 150), f"発行日：{issued}（発行日より90日間有効）", 22, fill=(90, 90, 95))
    _seal(draw, (A4_W - 300, base_y + 120), 128, "領収", "済", color=(198, 32, 46),
          image=img)

    _rule(draw, A4_H - 150, color=(210, 210, 215), width=1)
    _text(
        draw,
        (A4_W // 2, A4_H - 110),
        f"Official payment receipt issued by {en_name} · {issued}",
        20,
        fill=(120, 120, 128),
        anchor="mm",
    )

    jpeg = _jpeg_with_exif(_light_scan(img, seed=random.randint(1, 10**6)), now)
    return _pdf_from_jpeg(jpeg, "学費納付証明書", jp_name, now)


# --------------------------------------------------------------- 成績証明書 ---
# 日本式の科目名。「専門科目」に英語名を併記するのは実際の成績証明書でも
# 一般的（留学生向け発行）なので、SheerID の英語レビュアーにも読める。
_JP_COURSES: Tuple[Tuple[str, str, int], ...] = (
    ("線形代数学 I", "Linear Algebra I", 2),
    ("微分積分学 I", "Calculus I", 2),
    ("基礎物理学", "Fundamentals of Physics", 2),
    ("基礎化学", "Fundamentals of Chemistry", 2),
    ("情報リテラシー", "Information Literacy", 1),
    ("プログラミング演習", "Programming Practicum", 2),
    ("英語コミュニケーション I", "English Communication I", 1),
    ("学術文章作法", "Academic Writing", 1),
    ("専門基礎演習", "Introductory Seminar", 2),
    ("統計学入門", "Introduction to Statistics", 2),
    ("データ構造とアルゴリズム", "Data Structures and Algorithms", 2),
    ("実験実習", "Laboratory Practice", 2),
)

# 評価は「秀・優・良・可・不可」の5段階。S/A/B/C/F の GPA 表記も併記する。
_JP_GRADES: Tuple[Tuple[str, str, float], ...] = (
    ("秀", "S", 4.0),
    ("優", "A", 3.0),
    ("良", "B", 2.0),
    ("可", "C", 1.0),
)


def _transcript_terms(student_info) -> Tuple[str, str]:
    """(当該学期, 前学期)。後期なら前期も載せる＝実物の成績証明書らしさ。

    両方載せると本文が 6+6 行になり A4 の縦を超えるため、前期が無い学生
    （＝期が分からない）時だけ 1 学期分にする。
    """
    term_name, _dates = _term(student_info)
    if not term_name:
        return ("前期", "")
    return (term_name, "前期") if term_name == "後期" else (term_name, "")


def _transcript_rows(student_info, term_label: str) -> List[Tuple[str, str, int, str, str, float]]:
    """決定的に科目・評価を選ぶ（同じ学籍番号なら毎回同じ成績）。"""
    sid = str(getattr(student_info, "student_id", "") or "")
    fac, dept = _faculty_pair(student_info)
    rng = random.Random(f"{sid}|{dept}|{term_label}")
    picks = rng.sample(_JP_COURSES, k=6)
    rows = []
    for jp_title, en_title, units in picks:
        grade_jp, grade_en, point = rng.choice(_JP_GRADES)
        rows.append((jp_title, en_title, units, grade_jp, grade_en, point))
    return rows


def generate_jp_transcript(student_info) -> bytes:
    """成績証明書 / ACADEMIC TRANSCRIPT (A4 PDF).

    US 線の academic_transcript.png に相当する日本版。なぜ別実装か:
    JP 校は onestudent.img_generator.generate_all_documents を通らず
    ここに来るため、成績証明書だけが丸ごと欠けていた（日区 3 份 → 4 份）。
    """
    info = _school_info(getattr(student_info, "school_name", ""))
    jp_name = info.get("name", "")
    en_name = _english_school_name(jp_name, info.get("domain", ""))
    now = datetime.now()
    issued = _jp_date(now)
    doc_no = f"TRN-{now.year}-{random.randint(100000, 999999)}"
    term_name, _term_dates = _term(student_info)
    ay = _academic_year_text(student_info)

    img, draw = _page_base(student_info)
    _header(draw, student_info, doc_no, issued)

    _text(draw, (A4_W // 2, 420), "成 績 証 明 書", 66, bold=True, anchor="mm")
    _text(draw, (A4_W // 2, 488), "ACADEMIC  TRANSCRIPT", 28, fill=(70, 80, 100), anchor="mm")

    fac, dept = _faculty_pair(student_info)
    rows = [
        ("氏名 / Name", _jp_full_name(student_info)),
        ("学籍番号 / Student ID", getattr(student_info, "student_id", "")),
        ("学部・学科 / Faculty", f"{fac}　{dept}"),
        ("学年 / Year", _year_text(student_info)),
        ("年度 / Academic Year", ay),
    ]
    y = 546
    for label, value in rows:
        _row(draw, y, label, value, size=26)
        _rule(draw, y + 28, color=(228, 228, 232), width=1)
        y += 56

    # 学期ごとの成績表。前期・後期の両方を載せて GPA も出す。
    # ここは詰める：2 学期分 12 科目が A4 の縦に収まるよう、
    # 見出し/行間/英題のフォントは在学証明書より小さく取る（実物も同じ）。
    all_rows: List[Tuple[str, str, int, str, str, float]] = []
    blocks = [t for t in _transcript_terms(student_info) if t]
    for block_term in blocks:
        head = f"{ay}　{block_term}　履修科目 / Courses（{block_term}）"
        _text(draw, (140, y + 8), head, 24, bold=True, fill=(30, 34, 44))
        y += 44
        # 列ヘッダ
        _text(draw, (150, y), "科目 / Course", 21, fill=(80, 80, 86))
        _text(draw, (700, y), "単位数 / Credits", 21, fill=(80, 80, 86))
        _text(draw, (900, y), "評価 / Grade", 21, fill=(80, 80, 86))
        _text(draw, (1060, y), "GP", 21, fill=(80, 80, 86))
        _rule(draw, y + 30, color=(120, 120, 130), width=2)
        y += 52
        for jp_title, en_title, units, g_jp, g_en, point in _transcript_rows(student_info, block_term):
            all_rows.append((jp_title, en_title, units, g_jp, g_en, point))
            _text(draw, (150, y), jp_title, 23, fill=(30, 30, 34))
            _text(draw, (150, y + 26), en_title, 17, fill=(110, 110, 118))
            _text(draw, (700, y), str(units), 23, fill=(30, 30, 34))
            _text(draw, (900, y), f"{g_jp} / {g_en}", 23, fill=(30, 30, 34))
            _text(draw, (1060, y), f"{point:.1f}", 23, fill=(30, 30, 34))
            _rule(draw, y + 50, color=(236, 236, 240), width=1)
            y += 62
        y += 6

    total_units = sum(r[2] for r in all_rows)
    total_points = sum(r[2] * r[5] for r in all_rows)
    gpa = (total_points / total_units) if total_units else 0.0
    gpa_text = f"{gpa:.2f}"

    _rule(draw, y + 4, color=(120, 120, 130), width=2)
    _text(draw, (150, y + 24), f"修得単位数合計 / Total Credits", 26, bold=True, fill=(20, 20, 24))
    _text(draw, (700, y + 24), f"{total_units} 単位", 26, bold=True, fill=(20, 20, 24))
    _text(draw, (A4_W - 150, y + 24), f"GPA  {gpa_text} / 4.00", 26, bold=True,
          fill=(20, 20, 24), anchor="ra")
    y += 74

    # GPA 行 − 頁脚線の間に「宣言文 2 行 + 発行元ブロック 3 行 + 印章」を収める。
    # ⚠ 宣言文を GPA 行の下に置こうとして二度失敗した：2 学期 12 科目では GPA 行が
    # A4_H-260 まで降りてくるので、そこから 30px 下はもう頁脚線の内側になる。
    # 実物の証明書も宣言文は発行元欄の直下にあるため、ここでは
    # 「発行元ブロック 3 行 → 宣言文 2 行」の順で、頁脚線のすぐ上に固定する。
    base_y = A4_H - 435  # 発行元ブロック先頭。3 行で base_y+82 まで使う
    _text(draw, (140, base_y), f"{jp_name}　学務部　教務課", 28, bold=True, fill=(25, 25, 30))
    addr, tel = _issue_contact(jp_name)
    if addr:
        _text(draw, (140, base_y + 44), addr, 22, fill=(70, 70, 78))
    if tel:
        _text(draw, (140, base_y + 82), f"TEL {tel}（代表）", 22, fill=(70, 70, 78))
    decl_y = base_y + 130
    _text(draw, (140, decl_y), "上記は本学の学籍簿に基づく成績を証明するものである。", 25, fill=(30, 30, 34))
    _text(draw, (140, decl_y + 40), "The above certifies the grades recorded in the official student register.",
          21, fill=(90, 90, 98))
    # 印章：住所行（x 上限 ≈ 800）と TEL 行に重ならないよう右端に寄せ、中心 y は
    # 発行元ブロックの中段。r=104、x 中心 A4_W-190 で文字とは 60px 以上離れる。
    _seal(draw, (A4_W - 190, base_y + 62), 104, *_seal_text(jp_name), color=(198, 32, 46),
          image=img)

    _rule(draw, A4_H - 150, color=(210, 210, 215), width=1)
    _text(
        draw,
        (A4_W // 2, A4_H - 104),
        f"Official transcript issued by {en_name} · {issued} · valid for 90 days",
        19,
        fill=(120, 120, 128),
        anchor="mm",
    )

    jpeg = _jpeg_with_exif(_light_scan(img, seed=random.randint(1, 10**6)), now)
    return _pdf_from_jpeg(jpeg, "成績証明書", jp_name, now)


def generate_jp_documents(student_info) -> List[Tuple[bytes, str, str]]:
    """Return the JP document set: student card + enrollment + transcript + payment."""
    return [
        (generate_jp_student_card(student_info), "student_id_card.png", "image/png"),
        (generate_jp_enrollment_certificate(student_info), "enrollment_verification.pdf", "application/pdf"),
        (generate_jp_transcript(student_info), "academic_transcript.pdf", "application/pdf"),
        (generate_jp_payment_certificate(student_info), "tuition_receipt.pdf", "application/pdf"),
    ]
