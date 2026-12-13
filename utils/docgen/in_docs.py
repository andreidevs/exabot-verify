"""Indian-university style verification documents (SHEERID_REGION=IN).

Why this module exists
----------------------
US 线的材料（TouchNet 学费回执、美式成绩单、STUDENT IDENTIFICATION CARD）套在
印度校上直接露馅：印度学校不发那种文件，学费是 INR 而不是 USD，学期是
Odd/Even Semester 而不是 FALL/SPRING，在读证明的标准名字是 **Bonafide
Certificate**，成绩单叫 **Grade Card / Marks Statement**，缴费凭据叫
**Fee Receipt**（带 UTR / 交易号 / 大写金额）。

所以 India 线和日本线一样：不套美国模板，用 reportlab + Pillow 直接画 4 份
本地化文件，全部 A4 @ 200dpi（学生证是 PNG 卡面）：

    student_id_card.png       学生证卡面（照片池里的同一张脸）
    enrollment_verification.pdf   BONAFIDE CERTIFICATE（在读证明）
    academic_transcript.pdf       GRADE CARD（成绩单，SGPA / CGPA / 10 分制）
    tuition_receipt.pdf           FEE RECEIPT（卢比金额 + 大写 + UTR + PAID 章）

和日本线共用扫描质感：轻噪点、极轻模糊、嵌入 Canon 扫描仪的 JPEG EXIF、
PDF 元数据写 iText —— 一致的手感，不引入新的「一眼合成」特征。
"""

from __future__ import annotations

import hashlib
import io
import os
import random
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

# 扫描质感与 PDF 封装和日本线完全一致，直接复用，避免两套实现漂移。
from .jp_docs import (  # noqa: F401
    A4_H,
    A4_PT,
    A4_W,
    _jpeg_with_exif,
    _light_scan,
    _pdf_from_jpeg,
)

DPI = 200

from . import fonts


def _font(size: int, bold: bool = False, serif: bool = False):
    if serif:
        family = "serif_bold" if bold else "serif_regular"
    else:
        family = "latin_bold" if bold else "latin_regular"
    return fonts.load(family, size)


def _text(draw, xy, text, size, bold=False, serif=False,
          fill=(20, 20, 20), anchor="la"):
    draw.text(xy, text, font=_font(size, bold, serif), fill=fill, anchor=anchor)


def _rule(draw, y, color=(206, 206, 212), width=2, x0=120, x1=A4_W - 120):
    draw.line([(x0, y), (x1, y)], fill=color, width=width)


# ------------------------------------------------------------- 校名判定 ---

def is_indian_document(school_name: str, school_domain: str = "") -> bool:
    """True when the documents should use the Indian layout/content。

    判定优先级：域名后缀 → 印度池里的校名。用 .in 太宽（.in 也有非高校），
    只认 .ac.in / .edu.in / .ernet.in / .res.in / .nic.in。
    """
    domain = (school_domain or "").lower().strip()
    if domain.endswith((".ac.in", ".edu.in", ".ernet.in", ".res.in", ".nic.in")):
        return True
    try:
        from . import regions as cfg

        for org in cfg.REGIONS.get("IN", []):
            if org.get("name") == school_name:
                return True
            if (org.get("domain") or "").lower() == domain and domain:
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _school_info(school_name: str) -> Dict[str, Any]:
    try:
        from . import regions as cfg

        for org in cfg.REGIONS.get("IN", []):
            if org.get("name") == school_name:
                return org
    except Exception:  # noqa: BLE001
        pass
    return {
        "name": school_name,
        "domain": "",
        "primary_color": (16, 40, 88),
        "portal_name": "Student Portal",
        "id_format": "9_digits",
    }


# 発行元の住所・電話。表に無い校は**その行ごと出さない**（捏造するより出さない）。
_IN_CONTACTS: Dict[str, Tuple[str, str]] = {
    "University of Delhi": ("North Campus, Delhi 110007, India", "+91 11 2700 6969"),
    "Indian Institute of Technology Bombay": ("Powai, Mumbai 400076, Maharashtra, India", "+91 22 2572 2545"),
    "Indian Institute of Technology Delhi": ("Hauz Khas, New Delhi 110016, India", "+91 11 2659 1000"),
    "Indian Institute of Technology Madras": ("IIT Post Office, Chennai 600036, Tamil Nadu, India", "+91 44 2257 8000"),
    "Indian Institute of Technology Kanpur": ("Kalyanpur, Kanpur 208016, Uttar Pradesh, India", "+91 512 259 0151"),
    "Indian Institute of Technology Kharagpur": ("Kharagpur 721302, West Bengal, India", "+91 3222 255 221"),
    "Indian Institute of Technology Roorkee": ("Roorkee 247667, Uttarakhand, India", "+91 1332 285 311"),
    "Indian Institute of Technology Guwahati": ("North Guwahati, Guwahati 781039, Assam, India", "+91 361 258 2000"),
    "University of Mumbai": ("Fort Campus, Mahatma Gandhi Road, Mumbai 400032, India", "+91 22 2270 8700"),
    "Anna University": ("Sardar Patel Road, Guindy, Chennai 600025, Tamil Nadu, India", "+91 44 2235 7000"),
    "Jadavpur University": ("188 Raja S. C. Mallick Road, Kolkata 700032, West Bengal, India", "+91 33 2414 6666"),
    "Savitribai Phule Pune University": ("Ganeshkhind, Pune 411007, Maharashtra, India", "+91 20 2560 1000"),
    "Birla Institute of Technology and Science, Pilani": ("Vidya Vihar, Pilani 333031, Rajasthan, India", "+91 1596 242 192"),
    "Vellore Institute of Technology": ("Katpadi, Vellore 632014, Tamil Nadu, India", "+91 416 220 2000"),
    "Manipal Academy of Higher Education": ("Madhav Nagar, Manipal 576104, Karnataka, India", "+91 820 292 3033"),
    "Banaras Hindu University": ("Varanasi 221005, Uttar Pradesh, India", "+91 542 236 8558"),
    "National Institute of Technology Tiruchirappalli": ("Tanjore Main Road, Tiruchirappalli 620015, Tamil Nadu, India", "+91 431 250 3000"),
    "SRM Institute of Science and Technology": ("Kattankulathur 603203, Chengalpattu, Tamil Nadu, India", "+91 44 2741 7000"),
    "Amity University": ("Sector 125, Noida 201313, Uttar Pradesh, India", "+91 120 244 5252"),
    "Osmania University": ("Amberpet, Hyderabad 500007, Telangana, India", "+91 40 2709 8009"),
}

# 学费档次：印度 IIT / 私立工科分校一学期学费十几万卢比，州立大学只有几万。
_IN_TUITION_HIGH = (
    "Indian Institute of Technology Bombay",
    "Indian Institute of Technology Delhi",
    "Indian Institute of Technology Madras",
    "Indian Institute of Technology Kanpur",
    "Indian Institute of Technology Kharagpur",
    "Indian Institute of Technology Roorkee",
    "Indian Institute of Technology Guwahati",
    "Birla Institute of Technology and Science, Pilani",
    "Vellore Institute of Technology",
    "SRM Institute of Science and Technology",
    "Amity University",
    "Manipal Academy of Higher Education",
)

# 印度院校的专业不是随机长的：IIT/NIT 只开工程，IIM 只有管理，DU 系是文商科，
# 药学院/设计学院各有各的学位。按校名分流，避免出现「IIT Bombay 的 B.Com. 商科」。
_PROGRAM_SETS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    "engineering": (
        ("B.Tech.", "Computer Science and Engineering"),
        ("B.Tech.", "Electronics and Communication Engineering"),
        ("B.Tech.", "Mechanical Engineering"),
        ("B.Tech.", "Chemical Engineering"),
        ("B.Tech.", "Information Technology"),
        ("B.Tech.", "Civil Engineering"),
    ),
    "management": (
        ("MBA", "Business Administration"),
        ("PGP", "Management"),
        ("B.Com.", "Commerce"),
    ),
    "commerce": (
        ("B.Com.", "Commerce"),
        ("B.Com. (Hons)", "Accounting and Finance"),
        ("B.A. (Hons)", "Economics"),
        ("B.Sc.", "Statistics"),
    ),
    "pharmacy": (
        ("B.Pharm.", "Pharmacy"),
        ("B.Sc.", "Biotechnology"),
    ),
    "design": (
        ("B.Des.", "Communication Design"),
        ("B.Arch.", "Architecture"),
    ),
}


def _program_key(school_name: str) -> str:
    """按校名判断院校类型（顺序敏感：先管理/药学，再工程，最后文商科）。"""
    n = (school_name or "").lower()
    if "management" in n or n.startswith("iim"):
        return "management"
    if "pharmacy" in n:
        return "pharmacy"
    if "design" in n or "architecture" in n:
        return "design"
    if any(k in n for k in ("institute of technology", "technology", "engineering",
                            "bits", "vit ", "srm", "manipal", "amity")):
        return "engineering"
    return "commerce"


def _program(student_info) -> Tuple[str, str]:
    school = getattr(student_info, "school_name", "") or ""
    pool = _PROGRAM_SETS[_program_key(school)]
    return pool[_seed(student_info) % len(pool)]


def _seed(student_info) -> int:
    raw = f"{getattr(student_info, 'student_id', '')}|{getattr(student_info, 'school_name', '')}"
    return int(hashlib.md5(raw.encode("utf-8")).hexdigest()[:8], 16)


def _issue_contact(school_name: str) -> Tuple[str, str]:
    return _IN_CONTACTS.get(school_name or "", ("", ""))


def _full_name(student_info) -> str:
    """印度证件用「名 姓」英语顺序（AADHAR / bonafide 都是这样），全大写更常见。"""
    first = (getattr(student_info, "first_name", "") or "").strip()
    last = (getattr(student_info, "last_name", "") or "").strip()
    if first or last:
        return f"{first} {last}".strip()
    return (getattr(student_info, "full_name", "") or "").strip()


def _name_upper(student_info) -> str:
    return " ".join(_full_name(student_info).split()).upper()


def _date_text(value: Optional[datetime] = None) -> str:
    """印度官方文件用 DD/MM/YYYY。"""
    value = value or datetime.now()
    return f"{value.day:02d}/{value.month:02d}/{value.year}"


def _dob_text(birth_date: str) -> str:
    try:
        return _date_text(datetime.strptime(birth_date, "%Y-%m-%d"))
    except Exception:  # noqa: BLE001
        return birth_date or "-"


def _academic_year_text(student_info) -> str:
    """印度式学年：2026-27。"""
    ay = (getattr(student_info, "academic_year", "") or "").strip()
    if ay and "-" in ay:
        start, end = ay.split("-", 1)
        if start.isdigit() and len(start) == 4:
            return f"{start}-{end[-2:] if len(end) > 2 else end}"
    year = getattr(student_info, "year", 0) or datetime.now().year
    if year < 2000:
        year = datetime.now().year
    return f"{year}-{(year + 1) % 100:02d}"


def _session(student_info) -> Tuple[str, str, str]:
    """(学期序号, 学期名, 期间)。

    印度学年 7 月开、6 月收：SPRING/SUMMER → 偶数学期（1–6 月），其余 → 奇数学期。
    """
    semester = (getattr(student_info, "semester", "") or "FALL").upper()
    year = getattr(student_info, "year", 0) or datetime.now().year
    if year < 2000:
        year = datetime.now().year
    if semester in ("SPRING", "SUMMER"):
        return "Even Semester", f"January {year} - June {year}", "even"
    return "Odd Semester", f"July {year} - December {year}", "odd"


def _study_year(student_info) -> int:
    """入学年 = 生年 + 18，学年 = 当前学年 - 入学年 + 1，夹在 1..4。"""
    birth = getattr(student_info, "birth_date", "") or ""
    try:
        birth_year = datetime.strptime(birth, "%Y-%m-%d").year
    except Exception:  # noqa: BLE001
        return 2
    entry = birth_year + 18
    now = datetime.now()
    academic_start = now.year if now.month >= 7 else now.year - 1
    return max(1, min(4, academic_start - entry + 1))


def _semester_no(student_info) -> int:
    """1..8：三年级奇数期 = 5。"""
    study = _study_year(student_info)
    return study * 2 - 1 if _session(student_info)[2] == "odd" else study * 2


# ---------------------------------------------------------- INR 与印章 ---

def _inr(amount: int) -> str:
    """印度分组：1,45,000（最后三位一组，其余两位一组）。"""
    s = str(int(round(amount)))
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts) + "," + tail


_ONES = ("", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
         "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
         "Seventeen", "Eighteen", "Nineteen")
_TENS = ("", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety")


def _words_2(n: int) -> str:
    if n < 20:
        return _ONES[n]
    return (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else "")).strip()


def _words_3(n: int) -> str:
    out = []
    if n >= 100:
        out.append(_ONES[n // 100] + " Hundred")
        n %= 100
    if n:
        out.append(_words_2(n))
    return " ".join(out)


def _rupees_words(amount: int) -> str:
    """卢比大写：印度计数制（Crore / Lakh / Thousand）。"""
    n = int(round(amount))
    if n <= 0:
        return "Rupees Zero Only"
    crore, n = divmod(n, 10 ** 7)
    lakh, n = divmod(n, 10 ** 5)
    thousand, n = divmod(n, 1000)
    parts: List[str] = []
    if crore:
        parts.append(_words_3(crore) + " Crore")
    if lakh:
        parts.append(_words_3(lakh) + " Lakh")
    if thousand:
        parts.append(_words_3(thousand) + " Thousand")
    if n:
        parts.append(_words_3(n))
    return "Rupees " + " ".join(parts) + " Only"


def _seal(draw, center, radius: int, top: str, bottom: str,
          color=(22, 40, 92), image=None, mode: str = "ink"):
    """圆形机构印章。印度高校多为蓝色/黑色钢印或蓝墨圆章，不是朱红丸印。"""
    cx, cy = center
    if image is not None:
        try:
            from . import seal as _sealmod

            overlay = _sealmod.render_institutional_seal(
                top_text=top, bottom_text=bottom, center_text="",
                diameter=int(radius * 2), ink_rgb=tuple(color),
                seed=abs(hash((top, bottom))) % 65536,
                gap=0.145, font_ratio=0.075, arc_bottom=104.0, keep_span=False,
                wear=0.13, opacity=0.97, ring=0.036,
            )
            stamped = _sealmod.stamp_onto(
                image.convert("RGB"), overlay,
                (int(cx - radius), int(cy - radius)), mode=mode)
            image.paste(stamped.convert(image.mode), (0, 0))
            return
        except Exception:  # noqa: BLE001
            pass
    for offset, width in ((0, 7), (-16, 3)):
        draw.ellipse(
            [cx - radius + offset, cy - radius + offset,
             cx + radius - offset, cy + radius - offset],
            outline=color, width=width)
    _text(draw, (cx, cy - 20), top, 30, bold=True, fill=color, anchor="mm")
    if bottom:
        _text(draw, (cx, cy + 26), bottom, 22, bold=True, fill=color, anchor="mm")


_SEAL_SHORT: Dict[str, str] = {
    "Indian Institute of Technology Bombay": "IIT BOMBAY",
    "Indian Institute of Technology Delhi": "IIT DELHI",
    "Indian Institute of Technology Madras": "IIT MADRAS",
    "Indian Institute of Technology Kanpur": "IIT KANPUR",
    "Indian Institute of Technology Kharagpur": "IIT KHARAGPUR",
    "Indian Institute of Technology Roorkee": "IIT ROORKEE",
    "Indian Institute of Technology Guwahati": "IIT GUWAHATI",
    "University of Delhi": "UNIVERSITY OF DELHI",
    "University of Mumbai": "UNIV. OF MUMBAI",
    "Anna University": "ANNA UNIVERSITY",
    "Jadavpur University": "JADAVPUR UNIVERSITY",
    "Savitribai Phule Pune University": "SPPU PUNE",
    "Birla Institute of Technology and Science, Pilani": "BITS PILANI",
    "Vellore Institute of Technology": "VIT VELLORE",
    "Manipal Academy of Higher Education": "MAHE MANIPAL",
    "Banaras Hindu University": "BHU VARANASI",
    "National Institute of Technology Tiruchirappalli": "NIT TIRUCHY",
    "SRM Institute of Science and Technology": "SRM CHENNAI",
    "Amity University": "AMITY UNIVERSITY",
    "Osmania University": "OSMANIA UNIVERSITY",
}

_SEAL_DROP = {"OF", "THE", "AND", "FOR"}
_SEAL_GENERIC = {"UNIVERSITY", "COLLEGE", "SCHOOL", "EDUCATION",
                 "TECHNOLOGY", "SCIENCE", "SCIENCES", "ACADEMY", "HIGHER"}


def _seal_words(school_name: str) -> Tuple[str, str]:
    """印章环上文字：校名主体 + INDIA。

    环上的字沿圆弧排，圆越小能放的字越少；长校名直接压上去会互相叠住。
    因此先用印度高校的常用缩写表，再退化为「首字母缩写 + 末词」。
    """
    full = " ".join((school_name or "UNIVERSITY").split())
    short = _SEAL_SHORT.get(full)
    if not short:
        name = full.upper()
        if len(name) <= 24:
            short = name
        else:
            words = [w for w in name.split() if w not in _SEAL_DROP]
            initials = "".join(w[0] for w in words)
            distinctive = [w for w in words if w not in _SEAL_GENERIC]
            tail = distinctive[-1] if distinctive else (words[-1] if words else name)
            short = f"{initials} {tail}" if len(tail) <= 12 and initials != tail else initials
    return short[:26].rstrip(), "INDIA"


def _paid_stamp(image, center, seed: int = 0):
    """PAID 橡皮章（红），盖在应收总额下方。"""
    try:
        from . import seal as _sealmod

        stamp = _sealmod.render_rubber_stamp(
            "PAID", width=300, height=96, ink_rgb=(178, 30, 40), filled=False,
            frame=True, opacity=0.9, wear=0.45, seed=seed or 7)
        image.paste(stamp, (int(center[0]), int(center[1])), stamp)
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------ 学生证 ---

def generate_in_student_card(student_info, photo: Optional[str] = None) -> bytes:
    """学生证卡面 (PNG 1200x760)。"""
    W, H = 1200, 760
    info = _school_info(getattr(student_info, "school_name", ""))
    school = info.get("name", "University")
    primary = tuple(info.get("primary_color") or (16, 40, 88))
    accent = tuple(info.get("secondary_color") or (222, 150, 30))
    sid = getattr(student_info, "student_id", "") or ""
    name = _name_upper(student_info)
    programme, branch = _program(student_info)
    rng = random.Random(_seed(student_info))
    session_name, session_dates, _odd = _session(student_info)
    sem = _semester_no(student_info)
    valid_thru = f"31/07/{datetime.now().year + 1}"

    img = Image.new("RGB", (W, H), (252, 252, 253))
    draw = ImageDraw.Draw(img)

    draw.rectangle([(0, 0), (W, 168)], fill=primary)
    draw.rectangle([(0, 168), (W, 176)], fill=accent)
    _text(draw, (56, 40), school, 46, bold=True, fill=(255, 255, 255))
    _text(draw, (58, 108), "STUDENT IDENTITY CARD", 24, fill=(226, 232, 244))
    _text(draw, (W - 56, 46), f"SESSION {_academic_year_text(student_info)}", 22,
          fill=(214, 222, 240), anchor="ra")
    _text(draw, (W - 56, 96), "STUDENT", 40, bold=True, fill=(255, 255, 255), anchor="ra")

    photo_box = (64, 214, 304, 514)
    draw.rectangle(photo_box, fill=(240, 243, 248), outline=(206, 212, 222), width=2)
    try:
        from ..photo_pool import pick_photo
        from PIL import ImageOps

        path = photo or pick_photo(f"{sid}|{name}")
        if path is not None:
            ph = Image.open(path).convert("RGB")
            ph = ImageOps.fit(ph, (photo_box[2] - photo_box[0] - 4,
                                   photo_box[3] - photo_box[1] - 4))
            img.paste(ph, (photo_box[0] + 2, photo_box[1] + 2))
    except Exception:  # noqa: BLE001
        pass

    x_label, x_value = 348, 520
    rows = [
        ("Name", name, 40, True),
        ("Enrolment No.", sid, 40, True),
        ("Programme", f"{programme} {branch}", 26, False),
        ("Semester", f"{session_name} (Semester {sem})", 26, False),
        ("Valid Upto", valid_thru, 26, False),
        ("Blood Group", rng.choice(["O+", "A+", "B+", "AB+", "O-"]), 24, False),
    ]
    y = 214
    for label, value, size, bold in rows:
        _text(draw, (x_label, y + (6 if size > 30 else 8)), label, 20, fill=(120, 126, 138))
        _text(draw, (x_value, y), value, size, bold=bold, fill=(22, 24, 30))
        y += size + 24
        if label in ("Name", "Enrolment No."):
            draw.line([(x_label, y - 12), (W - 64, y - 12)], fill=(226, 230, 238), width=2)

    draw.rectangle([(64, 588), (W - 64, 688)], fill=(255, 255, 255),
                   outline=(224, 228, 236), width=1)
    bx = 96
    while bx < W - 130:
        bw = rng.choice([3, 4, 5, 7])
        if rng.random() > 0.32:
            draw.rectangle([(bx, 602), (bx + bw, 674)], fill=(18, 18, 22))
        bx += bw + rng.choice([3, 4, 6])
    _text(draw, (W // 2, 710), " ".join(sid[i:i + 2] for i in range(0, len(sid), 2)), 24,
          fill=(60, 64, 72), anchor="ma")
    _text(draw, (64, 710), "Registrar's Office", 20, fill=(120, 126, 138))
    # 证卡是平面设计稿（不是扫描件），印章走 alpha 叠加才不会被压暗成灰环
    _seal(draw, (W - 182, 466), 84, *_seal_words(school), image=img, mode="alpha")
    draw.rectangle([(0, 0), (W - 1, H - 1)], outline=(208, 214, 224), width=3)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# --------------------------------------------------- 页面骨架（PDF 三件） ---

def _page_base() -> Tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (A4_W, A4_H), (255, 255, 255))
    return img, ImageDraw.Draw(img)


def _header(draw, student_info, doc_no: str, issued: str, subtitle: str = ""):
    info = _school_info(getattr(student_info, "school_name", ""))
    school = info.get("name", "")
    primary = tuple(info.get("primary_color") or (16, 40, 88))
    _text(draw, (A4_W // 2, 132), school.upper(), 40, bold=True, serif=True,
          fill=primary, anchor="ma")
    addr, tel = _issue_contact(school)
    y = 196
    if addr:
        _text(draw, (A4_W // 2, y), addr, 22, fill=(70, 74, 84), anchor="ma")
        y += 38
    if tel:
        _text(draw, (A4_W // 2, y),
              f"Phone: {tel}  |  Website: {info.get('domain', '')}", 20,
              fill=(90, 94, 104), anchor="ma")
        y += 38
    if subtitle:
        _text(draw, (A4_W // 2, y), subtitle, 22, fill=(90, 94, 104), anchor="ma")
        y += 34
    _rule(draw, y + 14, color=(150, 158, 178), width=3)
    _text(draw, (120, y + 30), f"Ref. No.: {doc_no}", 22, fill=(60, 62, 68))
    _text(draw, (A4_W - 120, y + 30), f"Date: {issued}", 22, fill=(60, 62, 68), anchor="ra")
    return y + 74


def _footer(draw, student_info, en_name: str, note: str):
    _rule(draw, A4_H - 132, color=(210, 210, 216), width=1)
    _text(draw, (A4_W // 2, A4_H - 96),
          f"This is a system-generated document issued by {en_name}. {note}",
          19, fill=(120, 122, 130), anchor="ma")


def _rows(draw, y: int, rows: List[Tuple[str, str]], size: int = 28,
          label_x: int = 140, value_x: int = 600) -> int:
    for label, value in rows:
        _text(draw, (label_x, y), label, 23, fill=(74, 78, 88))
        _text(draw, (value_x, y - 2), value, size, fill=(20, 22, 28))
        _rule(draw, y + 34, color=(228, 228, 234), width=1)
        y += 76
    return y


# -------------------------------------------------- BONAFIDE（在读证明） ---

def generate_in_bonafide(student_info) -> bytes:
    """BONAFIDE CERTIFICATE / CERTIFICATE OF ENROLMENT (A4 PDF)。"""
    info = _school_info(getattr(student_info, "school_name", ""))
    school = info.get("name", "University")
    now = datetime.now()
    doc_no = f"{''.join(w[0] for w in school.split()[:3]).upper()}/BON/{now.year}/{random.randint(1000, 9999)}"
    session_name, session_dates, _odd = _session(student_info)
    ay = _academic_year_text(student_info)
    programme, branch = _program(student_info)
    sem = _semester_no(student_info)
    name = _name_upper(student_info)

    img, draw = _page_base()
    y = _header(draw, student_info, doc_no, _date_text(now),
                subtitle="Office of the Dean of Student Welfare")

    _text(draw, (A4_W // 2, y + 80), "BONAFIDE  CERTIFICATE", 62, bold=True,
          serif=True, anchor="mm")
    _text(draw, (A4_W // 2, y + 148), "CERTIFICATE  OF  ENROLMENT", 24,
          fill=(80, 86, 100), anchor="mm")

    body_y = y + 240
    _text(draw, (140, body_y),
          "This is to certify that", 28, serif=True, fill=(26, 28, 34))
    _text(draw, (140, body_y + 62), name, 40, bold=True, serif=True, fill=(18, 20, 26))
    _rule(draw, body_y + 116, color=(90, 94, 104), width=2, x0=140, x1=780)
    _text(draw, (140, body_y + 128), "(Name of the Student)", 20, fill=(120, 122, 130))

    lines = [
        f"bearing Enrolment No. {getattr(student_info, 'student_id', '')}, is a bona fide student of",
        f"{school}, and is presently enrolled in Semester {sem} of the {programme}",
        f"programme in {branch} for the academic session {ay}.",
        "",
        f"The current semester ({session_name}) runs from {session_dates}. The student is a",
        "full-time, regular student of this University and is not in receipt of any",
        "scholarship other than those sanctioned by the University.",
        "",
        "This certificate is issued on the request of the student for educational and",
        "verification purposes and is valid for ninety (90) days from the date of issue.",
    ]
    ty = body_y + 200
    for line in lines:
        if line:
            _text(draw, (140, ty), line, 27, serif=True, fill=(30, 32, 38))
        ty += 48

    # 身份明细表（奖学金审核方要核对的字段）
    det_y = ty + 40
    det = [
        ("Date of Birth", _dob_text(getattr(student_info, "birth_date", ""))),
        ("Programme", f"{programme} {branch}"),
        ("Current Semester", f"Semester {sem} ({session_name})"),
        ("Academic Session", ay),
        ("Enrolment Status", "Regular / Full-time"),
    ]
    for label, value in det:
        _text(draw, (140, det_y), label, 22, fill=(74, 78, 88))
        _text(draw, (600, det_y - 2), value, 25, fill=(20, 22, 28))
        _rule(draw, det_y + 32, color=(230, 230, 236), width=1)
        det_y += 62

    base_y = min(det_y + 120, A4_H - 430)
    _text(draw, (140, base_y), "For and on behalf of", 22, fill=(90, 94, 104))
    _text(draw, (140, base_y + 40), school.upper(), 28, bold=True, serif=True, fill=(24, 26, 32))
    _text(draw, (140, base_y + 96), "Registrar / Dean of Student Welfare", 24, fill=(60, 64, 74))
    _text(draw, (140, base_y + 152), f"Issued on {_date_text(now)} · Valid for 90 days", 20,
          fill=(104, 108, 118))
    _seal(draw, (A4_W - 280, base_y + 96), 118, *_seal_words(school), image=img)

    _footer(draw, student_info, school, "Enquiries: registrar office.")

    jpeg = _jpeg_with_exif(_light_scan(img, seed=random.randint(1, 10 ** 6)), now)
    return _pdf_from_jpeg(jpeg, "Bonafide Certificate", school, now)


# ----------------------------------------------- GRADE CARD（成绩单） ---

_IN_SUBJECTS: Tuple[Tuple[str, str, int], ...] = (
    ("CS201", "Data Structures and Algorithms", 4),
    ("CS202", "Digital Logic and Computer Organization", 4),
    ("CS203", "Discrete Mathematics", 3),
    ("CS204", "Object Oriented Programming", 3),
    ("CS205", "Operating Systems", 4),
    ("CS206", "Database Management Systems", 4),
    ("CS207", "Computer Networks", 4),
    ("CS208", "Theory of Computation", 4),
    ("CS209", "Software Engineering", 3),
    ("EC201", "Signals and Systems", 3),
    ("MA201", "Probability and Statistics", 3),
    ("HS201", "Technical Communication", 2),
    ("CS210", "Design and Analysis of Algorithms", 4),
    ("CS211", "Artificial Intelligence", 3),
)

# 非 CS 专业不能考 CS2xx 的卷子：按学位/分支给出各自的科目池。
_IN_SUBJECT_POOLS: Dict[str, Tuple[Tuple[str, str, int], ...]] = {
    "EC": (
        ("EC201", "Signals and Systems", 3),
        ("EC202", "Digital Circuits and Systems", 4),
        ("EC203", "Analog Communication", 4),
        ("EC204", "Electromagnetic Theory", 3),
        ("EC205", "Microprocessors and Microcontrollers", 4),
        ("EC206", "VLSI Design", 3),
        ("EC207", "Digital Signal Processing", 4),
        ("MA201", "Probability and Statistics", 3),
        ("HS201", "Technical Communication", 2),
    ),
    "ME": (
        ("ME201", "Thermodynamics", 4),
        ("ME202", "Strength of Materials", 4),
        ("ME203", "Fluid Mechanics", 4),
        ("ME204", "Theory of Machines", 3),
        ("ME205", "Manufacturing Processes", 3),
        ("ME206", "Heat and Mass Transfer", 4),
        ("ME207", "Machine Drawing", 2),
        ("HS201", "Technical Communication", 2),
    ),
    "CH": (
        ("CH201", "Chemical Process Calculations", 4),
        ("CH202", "Fluid and Particle Mechanics", 4),
        ("CH203", "Organic Chemistry", 3),
        ("CH204", "Heat Transfer Operations", 4),
        ("CH205", "Mass Transfer Operations", 4),
        ("CH206", "Process Instrumentation", 3),
        ("CH207", "Chemical Reaction Engineering", 4),
        ("HS201", "Technical Communication", 2),
    ),
    "IT": (
        ("IT201", "Data Structures", 4),
        ("IT202", "Computer Organization", 4),
        ("IT203", "Web Technologies", 3),
        ("IT204", "Database Systems", 4),
        ("IT205", "Computer Networks", 4),
        ("IT206", "Software Testing and Quality Assurance", 3),
        ("IT207", "Cloud and Distributed Systems", 4),
        ("MA201", "Probability and Statistics", 3),
        ("HS201", "Technical Communication", 2),
    ),
    "CE": (
        ("CE201", "Surveying and Geomatics", 4),
        ("CE202", "Structural Analysis", 4),
        ("CE203", "Geotechnical Engineering", 4),
        ("CE204", "Hydraulics and Water Resources", 4),
        ("CE205", "Transportation Engineering", 3),
        ("CE206", "Concrete Technology", 3),
        ("CE207", "Environmental Engineering", 3),
        ("HS201", "Technical Communication", 2),
    ),
    "MGT": (
        ("MGT201", "Managerial Economics", 3),
        ("MGT202", "Financial Accounting", 3),
        ("MGT203", "Marketing Management", 3),
        ("MGT204", "Organisational Behaviour", 3),
        ("MGT205", "Operations Management", 3),
        ("MGT206", "Business Statistics", 3),
        ("MGT207", "Corporate Strategy", 3),
        ("MGT208", "Business Communication", 2),
    ),
    "COM": (
        ("COM201", "Financial Accounting", 4),
        ("COM202", "Business Law", 3),
        ("COM203", "Corporate Accounting", 4),
        ("COM204", "Income Tax Law and Practice", 4),
        ("COM205", "Cost and Management Accounting", 4),
        ("COM206", "Business Statistics", 3),
        ("ECO201", "Microeconomic Theory", 4),
        ("ECO202", "Macroeconomic Theory", 4),
        ("ECO203", "Indian Economy", 3),
        ("STA201", "Statistical Methods", 3),
        ("ENG201", "English Literature and Composition", 2),
    ),
    "PHA": (
        ("PHA201", "Pharmaceutical Chemistry", 4),
        ("PHA202", "Pharmacognosy", 3),
        ("PHA203", "Pharmaceutics", 4),
        ("PHA204", "Pharmacology", 4),
        ("PHA205", "Pharmaceutical Analysis", 3),
        ("PHA206", "Biochemistry", 3),
        ("PHA207", "Human Anatomy and Physiology", 4),
    ),
    "DES": (
        ("DES201", "Design Fundamentals", 4),
        ("DES202", "Visual Communication", 4),
        ("DES203", "Typography and Layout", 3),
        ("DES204", "Design History and Theory", 3),
        ("DES205", "Interaction Design", 4),
        ("DES206", "Studio Practice", 6),
        ("DES207", "Material and Production Studies", 3),
    ),
}

# 学位 + 方向 → 课程代码前缀（B.Tech CSE 的卷子是 CS2xx，MBA 是 MGT2xx）
_BRANCH_PREFIX = (
    ("computer science", "CS"),
    ("information technology", "IT"),
    ("electronics", "EC"),
    ("electrical", "EC"),
    ("mechanical", "ME"),
    ("chemical", "CH"),
    ("civil", "CE"),
)


def _subject_pool(programme: str, branch: str) -> Tuple[Tuple[str, str, int], ...]:
    prog = (programme or "").lower()
    br = (branch or "").lower()
    if prog.startswith(("mba", "pgp")):
        return _IN_SUBJECT_POOLS["MGT"]
    if prog.startswith("b.pharm"):
        return _IN_SUBJECT_POOLS["PHA"]
    if prog.startswith(("b.des", "b.arch")):
        return _IN_SUBJECT_POOLS["DES"]
    if prog.startswith("b.com"):
        return _IN_SUBJECT_POOLS["COM"]
    if prog.startswith(("b.a", "b.sc")):
        # B.A.(Hons) Economics / B.Sc. Statistics 都是文商科的卷子
        return _IN_SUBJECT_POOLS["COM"]
    for key, prefix in _BRANCH_PREFIX:
        if key in br:
            return _IN_SUBJECTS if prefix == "CS" else _IN_SUBJECT_POOLS[prefix]
    return _IN_SUBJECTS

_IN_GRADES: Tuple[Tuple[str, int], ...] = (
    ("O", 10), ("A+", 9), ("A", 9), ("A", 8), ("B+", 7), ("B", 6),
)


def _grade_rows(student_info, rows: int = 7, programme: str = "", branch: str = ""):
    """按学籍号 + 学期决定性选题与评分（同一份材料每次渲染都一致）。"""
    rng = random.Random(_seed(student_info) ^ (_semester_no(student_info) * 7919))
    pool = _subject_pool(programme, branch)
    picked = rng.sample(pool, min(rows, len(pool)))
    out = []
    for code, title, credits in picked:
        grade, points = rng.choice(_IN_GRADES)
        out.append((code, title, credits, grade, points))
    return out


def generate_in_marksheet(student_info) -> bytes:
    """GRADE CARD / CONSOLIDATED MARKS STATEMENT (A4 PDF)。"""
    info = _school_info(getattr(student_info, "school_name", ""))
    school = info.get("name", "University")
    now = datetime.now()
    doc_no = f"EXAM/{now.year}/{random.randint(100000, 999999)}"
    session_name, _session_dates, _odd = _session(student_info)
    ay = _academic_year_text(student_info)
    programme, branch = _program(student_info)
    sem = _semester_no(student_info)

    img, draw = _page_base()
    y = _header(draw, student_info, doc_no, _date_text(now),
                subtitle="Examination Branch · Statement of Marks")

    _text(draw, (A4_W // 2, y + 76), "GRADE  CARD", 58, bold=True, serif=True,
          anchor="mm")
    _text(draw, (A4_W // 2, y + 140), f"{session_name.upper()}  ·  SEMESTER {sem}  ·  SESSION {ay}",
          24, fill=(80, 86, 100), anchor="mm")

    sy = y + 196
    left = [
        ("Name", _name_upper(student_info)),
        ("Enrolment No.", getattr(student_info, "student_id", "")),
        ("Programme", f"{programme} {branch}"),
    ]
    right = [
        ("Semester", str(sem)),
        ("Date of Birth", _dob_text(getattr(student_info, "birth_date", ""))),
        ("Session", ay),
    ]
    for i, ((l1, v1), (l2, v2)) in enumerate(zip(left, right)):
        _text(draw, (140, sy), l1, 21, fill=(74, 78, 88))
        _text(draw, (330, sy - 2), v1, 25, bold=(i == 0), fill=(20, 22, 28))
        _text(draw, (900, sy), l2, 21, fill=(74, 78, 88))
        _text(draw, (1080, sy - 2), v2, 25, fill=(20, 22, 28))
        sy += 62

    # 表头
    header_y = sy + 30
    draw.rectangle([(120, header_y - 12), (A4_W - 120, header_y + 44)], fill=(232, 236, 244))
    cols = (("Course Code", 150), ("Course Title", 400), ("Credits", 1000),
            ("Grade", 1160), ("Points", 1330))
    for label, x in cols:
        _text(draw, (x, header_y), label, 22, bold=True, fill=(28, 34, 52))
    _rule(draw, header_y + 48, color=(120, 128, 148), width=2)

    rows = _grade_rows(student_info, programme=programme, branch=branch)
    ty = header_y + 74
    total_credits = 0
    total_points = 0
    for code, title, credits, grade, points in rows:
        _text(draw, (150, ty), code, 24, fill=(24, 26, 32))
        _text(draw, (400, ty), title, 24, fill=(24, 26, 32))
        _text(draw, (1000, ty), str(credits), 24, fill=(24, 26, 32))
        _text(draw, (1160, ty), grade, 24, bold=True, fill=(24, 26, 32))
        _text(draw, (1330, ty), str(points), 24, fill=(24, 26, 32))
        total_credits += credits
        total_points += credits * points
        _rule(draw, ty + 40, color=(232, 232, 238), width=1)
        ty += 66

    sgpa = round(total_points / max(total_credits, 1), 2)
    cgpa = round(max(0.0, min(10.0, sgpa - random.uniform(0.05, 0.45))), 2)
    _rule(draw, ty + 6, color=(90, 96, 112), width=2)
    ty += 40
    summary = [
        ("Total Credits Registered", str(total_credits)),
        ("Total Grade Points", str(total_points)),
        ("SGPA", f"{sgpa:.2f} / 10.00"),
        ("CGPA (cumulative)", f"{cgpa:.2f} / 10.00"),
        ("Result", "PASS"),
    ]
    for label, value in summary:
        _text(draw, (700, ty), label, 23, fill=(74, 78, 88))
        _text(draw, (1120, ty - 2), value, 26, bold=(label in ("Result", "SGPA")),
              fill=(20, 22, 28))
        ty += 56

    _text(draw, (140, ty + 30),
          "Grades: O = Outstanding (10), A+ = Excellent (9), A = Very Good (8), "
          "B+ = Good (7), B = Above Average (6).",
          20, fill=(96, 100, 110))
    _text(draw, (140, ty + 74),
          "This grade card is provisional. Marks are subject to moderation by the "
          "Examination Committee.",
          20, fill=(96, 100, 110))

    base_y = min(ty + 250, A4_H - 390)
    _text(draw, (140, base_y), "Controller of Examinations", 24, fill=(60, 64, 74))
    _text(draw, (140, base_y + 40), school.upper(), 24, bold=True, fill=(26, 28, 34))
    _text(draw, (140, base_y + 96), f"Issued on {_date_text(now)}", 20, fill=(104, 108, 118))
    _seal(draw, (A4_W - 280, base_y + 60), 112, *_seal_words(school), image=img)
    _footer(draw, student_info, school, "Verify at the Examination Branch with the reference number.")

    jpeg = _jpeg_with_exif(_light_scan(img, seed=random.randint(1, 10 ** 6)), now)
    return _pdf_from_jpeg(jpeg, "Grade Card", school, now)


# ------------------------------------------------- FEE RECEIPT（缴费单） ---

def generate_in_fee_receipt(student_info) -> bytes:
    """FEE RECEIPT (A4 PDF)：INR 金额、印度分组、大写金额、UTR、PAID 章。"""
    info = _school_info(getattr(student_info, "school_name", ""))
    school = info.get("name", "University")
    now = datetime.now()
    receipt_no = f"FEE/{now.year}/{random.randint(100000, 999999)}"
    rng = random.Random(_seed(student_info) ^ 0x5EED)
    utr = "".join(str(rng.randint(0, 9)) for _ in range(12))
    session_name, _dates, _odd = _session(student_info)
    ay = _academic_year_text(student_info)
    programme, branch = _program(student_info)
    sem = _semester_no(student_info)
    high = school in _IN_TUITION_HIGH

    tuition = rng.choice([137000, 142000, 128000, 95000]) if high else rng.choice([42000, 28000, 36000])
    items = [
        ("Tuition Fee", tuition),
        ("Examination Fee", 3200 if high else 1200),
        ("Laboratory / Studio Fee", 8000 if high else 2500),
        ("Library and Digital Resources", 1500),
        ("Student Welfare Fund", 900),
        ("Alumni / Development Fee", 600 if high else 300),
    ]
    total = sum(amount for _label, amount in items)

    img, draw = _page_base()
    y = _header(draw, student_info, receipt_no, _date_text(now),
                subtitle="Accounts and Finance Section")

    _text(draw, (A4_W // 2, y + 74), "FEE  RECEIPT", 58, bold=True, serif=True,
          anchor="mm")
    _text(draw, (A4_W // 2, y + 138), "OFFICIAL RECEIPT FOR FEES PAID", 24,
          fill=(80, 86, 100), anchor="mm")

    sy = y + 192
    left = [
        ("Received From", _name_upper(student_info)),
        ("Enrolment No.", getattr(student_info, "student_id", "")),
        ("Programme", f"{programme} {branch}"),
        ("Semester", f"{session_name} — Semester {sem}"),
    ]
    right = [
        ("Receipt No.", receipt_no),
        ("Payment Date", _date_text(now - timedelta(days=rng.randint(2, 9)))),
        ("Mode of Payment", rng.choice(["UPI", "NEFT", "Net Banking", "Demand Draft"])),
        ("Transaction / UTR", utr),
    ]
    for (l1, v1), (l2, v2) in zip(left, right):
        _text(draw, (140, sy), l1, 21, fill=(74, 78, 88))
        _text(draw, (430, sy - 2), v1, 25, bold=(l1 in ("Received From", "Enrolment No.")),
              fill=(20, 22, 28))
        _text(draw, (960, sy), l2, 21, fill=(74, 78, 88))
        _text(draw, (1200, sy - 2), v2, 25, fill=(20, 22, 28))
        sy += 62

    table_y = sy + 36
    draw.rectangle([(120, table_y - 12), (A4_W - 120, table_y + 44)], fill=(232, 236, 244))
    _text(draw, (150, table_y), "Particulars", 23, bold=True, fill=(28, 34, 52))
    _text(draw, (1300, table_y), "Amount (INR)", 23, bold=True, fill=(28, 34, 52), anchor="ra")
    _rule(draw, table_y + 48, color=(120, 128, 148), width=2)

    ty = table_y + 78
    for label, amount in items:
        _text(draw, (150, ty), label, 26, fill=(24, 26, 32))
        _text(draw, (1330, ty), _inr(amount), 26, fill=(24, 26, 32), anchor="ra")
        _rule(draw, ty + 44, color=(234, 234, 240), width=1)
        ty += 70

    _rule(draw, ty + 4, color=(90, 96, 112), width=2)
    ty += 26
    draw.rectangle([(120, ty - 6), (A4_W - 120, ty + 66)], fill=(246, 248, 252))
    _text(draw, (150, ty + 10), "TOTAL AMOUNT PAID", 30, bold=True, fill=(20, 26, 44))
    _text(draw, (1330, ty + 6), f"₹ {_inr(total)}", 34, bold=True, fill=(20, 26, 44),
          anchor="ra")
    ty += 108

    _text(draw, (140, ty), "Amount in words:", 23, fill=(74, 78, 88))
    _text(draw, (140, ty + 42), _rupees_words(total), 27, bold=True, serif=True,
          fill=(24, 26, 32))
    _text(draw, (140, ty + 100), f"For the academic session {ay} ({session_name}).", 22,
          fill=(96, 100, 110))

    base_y = min(ty + 250, A4_H - 400)
    _text(draw, (140, base_y), "Accounts Officer", 24, fill=(60, 64, 74))
    _text(draw, (140, base_y + 40), school.upper(), 24, bold=True, fill=(26, 28, 34))
    _text(draw, (140, base_y + 96),
          "This receipt is valid only when the transaction reference is traced in the "
          "University accounts.", 20, fill=(104, 108, 118))
    _seal(draw, (A4_W - 300, base_y + 20), 104, *_seal_words(school), image=img)
    _paid_stamp(img, (A4_W - 470, base_y + 118), seed=rng.randint(1, 9999))

    _footer(draw, student_info, school, "Retain this receipt for future reference.")

    jpeg = _jpeg_with_exif(_light_scan(img, seed=random.randint(1, 10 ** 6)), now)
    return _pdf_from_jpeg(jpeg, "Fee Receipt", school, now)


# --------------------------------------------------------------- 入口 ---

def generate_in_documents(student_info) -> List[Tuple[bytes, str, str]]:
    """印度线全套 4 件：(bytes, filename, mime)。"""
    return [
        (generate_in_student_card(student_info), "student_id_card.png", "image/png"),
        (generate_in_bonafide(student_info), "enrollment_verification.pdf", "application/pdf"),
        (generate_in_marksheet(student_info), "academic_transcript.pdf", "application/pdf"),
        (generate_in_fee_receipt(student_info), "tuition_receipt.pdf", "application/pdf"),
    ]
