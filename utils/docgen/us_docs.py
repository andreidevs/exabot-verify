"""Student Document Image Generators

Generates multiple types of student verification documents with:
- Consistent student information via StudentInfo class
- University-specific styling (colors, ID formats)
- Dynamic semester/date information
- Realistic visual effects

Document Types:
1. Tuition Receipt (PDF) - Highest success rate
2. Academic Transcript (PNG)
3. Student ID Card (PNG)
"""

import random
import sys
import os
import textwrap
from datetime import datetime, timedelta
from io import BytesIO
from typing import List, Tuple
from pathlib import Path
import hashlib

# Add parent directory for utils imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps
except ImportError:
    raise RuntimeError("Pillow required: pip install Pillow")

from .identity import StudentInfo

from . import fonts


def _cjk_font_path():
    """Prefer the bundled Noto Sans JP so CJK never renders as tofu on servers."""
    return fonts.find_font_path("jp_regular")


def _load_font(name: str, size: int):
    cjk = _cjk_font_path()
    if cjk:
        return fonts.load("jp_regular", size)
    return fonts.load_named(name, size)
from .name_generator import get_random_courses, get_document_date, generate_realistic_gpa
from .image_effects import apply_advanced_realism

# Optional student photo pool for ID cards: data/photos/*.jpg|jpeg|png
PHOTO_DIR = Path(__file__).resolve().parent.parent / "data" / "photos"
PHOTO_EXTS = {".jpg", ".jpeg", ".png"}


def _image_to_pdf(img: Image.Image) -> bytes:
    """Convert PIL Image to PDF bytes"""
    buf = BytesIO()
    if img.mode in ('RGBA', 'LA', 'P'):
        rgb_img = Image.new('RGB', img.size, (255, 255, 255))
        if img.mode == 'P':
            img = img.convert('RGBA')
        rgb_img.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
        img = rgb_img
    elif img.mode != 'RGB':
        img = img.convert('RGB')
    img.save(buf, format='PDF', resolution=100.0)
    return buf.getvalue()


def _photo_pool() -> List[Path]:
    """List candidate student photos from data/photos/ (jpg/jpeg/png)."""
    try:
        if not PHOTO_DIR.is_dir():
            return []
        return sorted(
            p for p in PHOTO_DIR.iterdir()
            if p.is_file() and p.suffix.lower() in PHOTO_EXTS
        )
    except Exception:
        return []


def _draw_photo_box(
    img: Image.Image,
    box: Tuple[int, int, int, int],
    seed: str,
) -> None:
    """Fill the ID-card photo slot.

    Picks a stable photo from data/photos/ (seeded by the student identity so
    the same student always gets the same face); falls back to a neutral
    silhouette avatar when the pool is empty or the photo cannot be read.
    """
    x0, y0, x1, y1 = box
    size = (x1 - x0, y1 - y0)
    pool = _photo_pool()

    if pool:
        digest = hashlib.md5(seed.encode("utf-8", "ignore")).digest()
        path = pool[digest[0] % len(pool)]
        try:
            photo = ImageOps.fit(Image.open(path).convert("RGB"), size, Image.LANCZOS)
            img.paste(photo, (x0, y0))
        except Exception as e:
            print(f"Warning: could not use photo {path}: {e}")
            pool = []

    if not pool:
        # Neutral silhouette avatar instead of a blank "PHOTO" placeholder
        layer = Image.new("RGB", size, (228, 231, 238))
        d = ImageDraw.Draw(layer)
        w, h = size
        cx = w // 2
        head_r = int(w * 0.21)
        d.ellipse(
            [cx - head_r, int(h * 0.16), cx + head_r, int(h * 0.16) + head_r * 2],
            fill=(168, 173, 182),
        )
        d.ellipse(
            [cx - int(w * 0.40), int(h * 0.60), cx + int(w * 0.40), int(h * 0.60) + int(h * 0.75)],
            fill=(168, 173, 182),
        )
        img.paste(layer, (x0, y0))

    ImageDraw.Draw(img).rectangle(box, outline=(100, 100, 100), width=2)


def _english_school_name(school_name: str) -> str:
    """返回学校英文名（配置里通常把英文名放在 aliases），用于材料双语显示。"""
    target = (school_name or "").strip()
    if not target:
        return ""
    if target.isascii():
        return target
    try:
        from .regions import REGIONS

        for pool in REGIONS.values():
            for org in pool:
                if org.get("name") == target:
                    for alias in org.get("aliases") or []:
                        if str(alias).isascii():
                            return str(alias)
    except Exception:  # noqa: BLE001
        pass
    return ""


def _term_dates(student_info: StudentInfo) -> str:
    """当前学期的大致起止日期（满足 SheerID『当前学期/学年日期』的要求）。"""
    season = (student_info.semester or "").upper()
    try:
        year = int(student_info.year)
    except Exception:  # noqa: BLE001
        return ""
    if "SPRING" in season:
        return f"January 12, {year} - May 8, {year}"
    if "SUMMER" in season:
        return f"May 18, {year} - August 7, {year}"
    return f"August 24, {year} - December 18, {year}"


def _school_display(student_info: StudentInfo) -> str:
    """日文/中文校名 + 英文名的双语显示。"""
    english = _english_school_name(student_info.school_name)
    if english and english.upper() != student_info.school_name.upper():
        return f"{student_info.school_name} ({english})"
    return student_info.school_name


def generate_tuition_receipt(student_info: StudentInfo) -> bytes:
    """
    Generate tuition fee receipt/invoice - HIGHEST SUCCESS RATE document
    
    Uses university-specific colors from StudentInfo
    Returns PDF bytes
    """
    w, h = 850, 1100
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    
    # Get colors from StudentInfo
    primary_color = student_info.primary_color
    secondary_color = student_info.secondary_color
    
    today = datetime.now()
    invoice_date = (today - timedelta(days=3)).strftime("%B %d, %Y")
    due_date = (today + timedelta(days=30)).strftime("%B %d, %Y")
    invoice_num = f"INV-{student_info.year}{random.randint(100000, 999999)}"
    
    try:
        font_header = _load_font("arial.ttf", 28)
        font_title = _load_font("arial.ttf", 20)
        font_text = _load_font("arial.ttf", 14)
        font_bold = _load_font("arialbd.ttf", 14)
        font_small = _load_font("arial.ttf", 11)
        font_large_bold = _load_font("arialbd.ttf", 24)
    except:
        font_header = font_title = font_text = font_bold = font_small = font_large_bold = ImageFont.load_default()
    
    # Header with school name - university colors
    draw.rectangle([(0, 0), (w, 100)], fill=primary_color)
    draw.text((w//2, 35), student_info.school_name.upper(), fill=(255, 255, 255), font=font_header, anchor="mm")
    draw.text((w//2, 70), f"STUDENT ACCOUNTS - {student_info.portal_name.upper()}", fill=(200, 220, 255), font=font_title, anchor="mm")
    
    # Invoice title
    y = 130
    draw.text((w//2, y), "TUITION FEE STATEMENT", fill=primary_color, font=font_large_bold, anchor="mm")
    
    # Invoice info section
    y = 180
    draw.text((50, y), f"Invoice Number: {invoice_num}", fill=(0, 0, 0), font=font_bold)
    draw.text((w-50, y), f"Invoice Date: {invoice_date}", fill=(0, 0, 0), font=font_text, anchor="rm")
    y += 25
    draw.text((w-50, y), f"Due Date: {due_date}", fill=(150, 0, 0), font=font_bold, anchor="rm")
    
    # Student info box - CONSISTENT student_id from StudentInfo
    y += 40
    draw.rectangle([(50, y), (w-50, y+120)], outline=(200, 200, 200), width=1)
    draw.rectangle([(50, y), (w-50, y+30)], fill=(240, 245, 255))
    draw.text((w//2, y+15), "STUDENT INFORMATION", fill=primary_color, font=font_bold, anchor="mm")
    
    y += 45
    draw.text((70, y), f"Student Name: {student_info.full_name}", fill=(0, 0, 0), font=font_text)
    y += 22
    draw.text((70, y), f"Student ID: {student_info.student_id}", fill=(0, 0, 0), font=font_text)
    draw.text((400, y), f"Date of Birth: {student_info.birth_date}", fill=(0, 0, 0), font=font_text)
    y += 22
    draw.text((70, y), f"Academic Year: {student_info.academic_year}", fill=(0, 0, 0), font=font_text)
    draw.text((400, y), f"Term: {student_info.semester} {student_info.year}", fill=(0, 100, 0), font=font_bold)
    
    # Charges section
    y += 60
    draw.text((50, y), "CHARGES", fill=primary_color, font=font_bold)
    y += 25
    
    # Table header
    draw.rectangle([(50, y), (w-50, y+25)], fill=(245, 245, 250))
    draw.text((60, y+5), "Description", font=font_bold, fill=(0, 0, 0))
    draw.text((w-150, y+5), "Amount", font=font_bold, fill=(0, 0, 0))
    y += 30
    
    # Charges rows
    tuition = random.randint(8000, 25000)
    fees = random.randint(500, 2000)
    tech_fee = random.randint(100, 500)
    total = tuition + fees + tech_fee
    
    charges = [
        (f"Tuition - {student_info.semester} {student_info.year} (Full-Time)", f"${tuition:,.2f}"),
        ("Student Activity Fee", f"${fees:,.2f}"),
        ("Technology Fee", f"${tech_fee:,.2f}"),
    ]
    
    for desc, amount in charges:
        draw.text((60, y), desc, font=font_text, fill=(0, 0, 0))
        draw.text((w-150, y), amount, font=font_text, fill=(0, 0, 0))
        y += 25
    
    # Total line
    y += 10
    draw.line([(50, y), (w-50, y)], fill=(0, 0, 0), width=2)
    y += 15
    draw.text((60, y), "TOTAL DUE", font=font_bold, fill=(0, 0, 0))
    draw.text((w-150, y), f"${total:,.2f}", font=font_bold, fill=(0, 0, 0))
    
    # Payment status - mostly PAID
    y += 50
    draw.rectangle([(50, y), (w-50, y+40)], fill=(230, 250, 230), outline=(0, 150, 0), width=2)
    check_x = w // 2 - 118
    draw.line([(check_x, y + 22), (check_x + 10, y + 31), (check_x + 27, y + 12)], fill=(0, 120, 0), width=4)
    draw.text((w//2 + 14, y + 20), "PAID IN FULL", fill=(0, 120, 0), font=font_large_bold, anchor="mm")
    pay_date = (today - timedelta(days=1)).strftime("%B %d, %Y")
    y += 50
    draw.text((w//2, y), f"Payment received on {pay_date}", fill=(0, 100, 0), font=font_text, anchor="mm")
    
    # Enrollment confirmation
    y += 40
    draw.rectangle([(50, y), (w-50, y+70)], fill=(240, 250, 240), outline=(0, 100, 0), width=1)
    draw.text((w//2, y+16), "ENROLLMENT STATUS: CURRENTLY ENROLLED", fill=(0, 100, 0), font=font_bold, anchor="mm")
    draw.text((w//2, y+38), f"{student_info.semester} SEMESTER {student_info.year}", fill=(0, 80, 0), font=font_text, anchor="mm")
    draw.text((w//2, y+57), f"Term Dates: {_term_dates(student_info)}", fill=(0, 80, 0), font=font_text, anchor="mm")
    
    # Footer
    draw.line([(50, h-100), (w-50, h-100)], fill=(200, 200, 200), width=1)
    draw.text((w//2, h-75), f"This statement is an official document of {_school_display(student_info)}", fill=(100, 100, 100), font=font_small, anchor="mm")
    draw.text((w//2, h-55), f"Issued: {today.strftime('%B %d, %Y')} | Academic Year {student_info.academic_year}", fill=(100, 100, 100), font=font_small, anchor="mm")
    draw.text((w//2, h-35), f"Questions? Contact {student_info.portal_name}", fill=(100, 100, 100), font=font_small, anchor="mm")
    
    return _image_to_pdf(img)


def generate_academic_transcript(student_info: StudentInfo) -> bytes:
    """
    Generate academic transcript document with university-specific styling
    Returns PNG bytes
    """
    w, h = 850, 1100
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    
    primary_color = student_info.primary_color
    today = datetime.now().strftime("%Y-%m-%d")
    
    try:
        font_header = _load_font("arial.ttf", 32)
        font_title = _load_font("arial.ttf", 24)
        font_text = _load_font("arial.ttf", 16)
        font_bold = _load_font("arialbd.ttf", 16)
        font_small = _load_font("arial.ttf", 12)
    except:
        font_header = font_title = font_text = font_bold = font_small = ImageFont.load_default()
    
    # Header with school colors
    draw.rectangle([(0, 0), (w, 120)], fill=(245, 245, 250))
    draw.text((w//2, 40), student_info.school_name.upper(), fill=primary_color, font=font_header, anchor="mm")
    draw.text((w//2, 80), "OFFICIAL ACADEMIC TRANSCRIPT", fill=(50, 50, 80), font=font_title, anchor="mm")
    draw.line([(50, 115), (w-50, 115)], fill=primary_color, width=3)
    
    # Document Info
    y = 135
    draw.text((w-50, y), f"Document Date: {today}", fill=(0, 100, 0), font=font_bold, anchor="rm")
    y += 25
    draw.text((w-50, y), f"Academic Year: {student_info.academic_year}", fill=(0, 0, 0), font=font_text, anchor="rm")
    
    # Student Info - CONSISTENT from StudentInfo
    y = 170
    draw.text((50, y), f"Student Name: {student_info.full_name}", fill=(0, 0, 0), font=font_bold)
    y += 30
    draw.text((50, y), f"Student ID: {student_info.student_id}", fill=(0, 0, 0), font=font_text)
    draw.text((w-300, y), f"Date of Birth: {student_info.birth_date}", fill=(0, 0, 0), font=font_text)
    y += 52
    
    # Current Enrollment Status
    draw.rectangle([(50, y), (w-50, y+72)], fill=(230, 245, 230), outline=(0, 100, 0), width=2)
    draw.text((w//2, y+15), "ENROLLMENT STATUS: CURRENTLY ENROLLED", fill=(0, 100, 0), font=font_bold, anchor="mm")
    draw.text((w//2, y+38), f"{student_info.semester} SEMESTER {student_info.year}", fill=(0, 80, 0), font=font_bold, anchor="mm")
    draw.text((w//2, y+58), f"Term Dates: {_term_dates(student_info)}", fill=(0, 80, 0), font=font_text, anchor="mm")
    y += 100
    
    # Current semester courses
    draw.text((50, y), f"{student_info.semester} {student_info.year} - Course Schedule", font=font_bold, fill=primary_color)
    y += 30
    
    courses = get_random_courses(5)
    
    # Table header
    draw.rectangle([(50, y), (w-50, y+25)], fill=(240, 240, 250))
    draw.text((60, y+5), "Course Code", font=font_bold, fill=(0, 0, 0))
    draw.text((200, y+5), "Course Title", font=font_bold, fill=(0, 0, 0))
    draw.text((550, y+5), "Credits", font=font_bold, fill=(0, 0, 0))
    draw.text((650, y+5), "Status", font=font_bold, fill=(0, 0, 0))
    y += 30
    
    total_credits = 0
    for code, title, instructor in courses:
        credits = random.choice(["3.0", "3.0", "4.0"])
        total_credits += float(credits)
        
        draw.text((60, y), code, font=font_text, fill=(0, 0, 0))
        draw.text((200, y), title, font=font_text, fill=(0, 0, 0))
        draw.text((550, y), credits, font=font_text, fill=(0, 0, 0))
        draw.text((650, y), "In Progress", font=font_text, fill=(0, 100, 0))
        y += 28
    
    y += 10
    draw.line([(50, y), (w-50, y)], fill=(0, 0, 0), width=1)
    y += 20
    
    # Summary
    gpa = generate_realistic_gpa()
    draw.text((50, y), f"Total Credits This Semester: {total_credits}", font=font_text, fill=(0, 0, 0))
    draw.text((400, y), f"Cumulative GPA: {gpa}", font=font_bold, fill=(0, 0, 0))
    y += 25
    draw.text((50, y), "Academic Standing: Good Standing", font=font_text, fill=(0, 100, 0))
    
    # Footer
    draw.line([(50, h-100), (w-50, h-100)], fill=(200, 200, 200), width=1)
    draw.text((w//2, h-70), f"Office of the Registrar · {_school_display(student_info)}", fill=(100, 100, 100), font=font_small, anchor="mm")
    draw.text((w//2, h-50), f"Issued {today} · Academic Year {student_info.academic_year}", fill=(100, 100, 100), font=font_small, anchor="mm")
    draw.text((w//2, h-30), "Authentication inquiries may be directed to the Office of the Registrar.", fill=(150, 150, 150), font=font_small, anchor="mm")
    
    # Apply realism effects
    buf = BytesIO()
    img.save(buf, format="PNG")
    return apply_advanced_realism(buf.getvalue())


def generate_student_id_card(student_info: StudentInfo) -> bytes:
    """
    Generate student ID card with university-specific styling
    Returns PNG bytes
    """
    w, h = 650, 420
    bg_color = (random.randint(248, 255), random.randint(248, 255), random.randint(248, 255))
    img = Image.new("RGB", (w, h), bg_color)
    draw = ImageDraw.Draw(img)
    
    primary_color = student_info.primary_color
    
    try:
        font_lg = _load_font("arial.ttf", 24)
        font_md = _load_font("arial.ttf", 16)
        font_sm = _load_font("arial.ttf", 12)
        font_bold = _load_font("arialbd.ttf", 18)
        font_name = _load_font("arialbd.ttf", 22)
    except:
        font_lg = font_md = font_sm = font_bold = font_name = ImageFont.load_default()
    
    # Header with university color
    draw.rectangle([(0, 0), (w, 75)], fill=primary_color)
    draw.text((w//2, 25), student_info.school_name.upper(), fill=(255, 255, 255), font=font_lg, anchor="mm")
    draw.text((w//2, 55), "STUDENT IDENTIFICATION CARD", fill=(200, 220, 255), font=font_sm, anchor="mm")
    
    # Academic year badge
    draw.rectangle([(w-130, 85), (w-10, 115)], fill=(0, 100, 0), outline=(0, 80, 0))
    draw.text((w-70, 100), f"AY {student_info.academic_year}", fill=(255, 255, 255), font=font_sm, anchor="mm")
    
    # Photo slot: data/photos/*.jpg when available, otherwise a silhouette avatar
    _draw_photo_box(img, (25, 95, 155, 260), f"{student_info.full_name}|{student_info.student_id}")
    
    # Student Info - CONSISTENT from StudentInfo
    x_info = 175
    y = 100
    draw.text((x_info, y), student_info.full_name, fill=(0, 0, 0), font=font_name)
    y += 35
    
    # Info labels with CONSISTENT student_id
    labels = [
        ("Student ID:", student_info.student_id),
        ("Status:", "Active Student"),
        ("Issue Date:", student_info.issue_date),
        ("Expiration:", student_info.expiry_date),
    ]
    
    for label, value in labels:
        draw.text((x_info, y), label, fill=(80, 80, 80), font=font_sm)
        draw.text((x_info + 85, y), value, fill=(0, 0, 0), font=font_md)
        y += 28
    
    # Semester indicator
    y += 5
    draw.rectangle([(x_info, y), (x_info + 180, y + 25)], fill=(240, 250, 240), outline=(0, 100, 0))
    draw.text((x_info + 90, y + 12), f"{student_info.semester} {student_info.year}", fill=(0, 100, 0), font=font_bold, anchor="mm")
    
    # Barcode strip
    draw.rectangle([(0, 340), (w, 400)], fill=(255, 255, 255))
    barcode_start = 80
    for i in range(35):
        x = barcode_start + i * 14
        bar_width = random.choice([3, 5, 7])
        if random.random() > 0.25:
            draw.rectangle([(x, 350), (x + bar_width, 390)], fill=(0, 0, 0))
    
    # Card number with CONSISTENT student_id
    english_name = _english_school_name(student_info.school_name)
    if english_name and english_name.upper() != student_info.school_name.upper():
        draw.text((20, 408), english_name, fill=(120, 120, 120), font=font_sm, anchor="lm")
    draw.text((w//2, 408), f"Card ID: {student_info.student_id[-6:]}", fill=(120, 120, 120), font=font_sm, anchor="mm")
    
    # Apply effects
    buf = BytesIO()
    img.save(buf, format="PNG")
    return apply_advanced_realism(buf.getvalue())


def generate_enrollment_letter(student_info: StudentInfo) -> bytes:
    """生成『在读证明 / Verification of Enrollment』(PDF)。

    直接覆盖 SheerID 文档审核的三条硬性要求：全名、学校全称（含英文名）、
    当前学期/学年与日期（学期起止 + 签发日期在 90 天内）。
    """
    w, h = 850, 1100
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    primary = student_info.primary_color
    today = datetime.now()

    font_school = _load_font("arial.ttf", 26)
    font_sub = _load_font("arial.ttf", 14)
    font_title = _load_font("arialbd.ttf", 22)
    font_text = _load_font("arial.ttf", 15)
    font_bold = _load_font("arialbd.ttf", 15)
    font_small = _load_font("arial.ttf", 12)

    # Letterhead
    draw.rectangle([(0, 0), (w, 108)], fill=primary)
    draw.text((w // 2, 42), _school_display(student_info).upper(), fill=(255, 255, 255), font=font_school, anchor="mm")
    draw.text((w // 2, 82), f"OFFICE OF THE REGISTRAR · {student_info.portal_name}", fill=(214, 226, 245), font=font_sub, anchor="mm")

    # Title + issue date
    draw.text((w // 2, 165), "VERIFICATION OF ENROLLMENT", fill=primary, font=font_title, anchor="mm")
    draw.line([(60, 190), (w - 60, 190)], fill=primary, width=2)
    draw.text((w - 60, 215), f"Date Issued: {today:%B %d, %Y}", fill=(0, 0, 0), font=font_text, anchor="rm")

    # Salutation + body
    y = 250
    draw.text((60, y), "To Whom It May Concern:", fill=(0, 0, 0), font=font_bold)
    y += 34
    body = (
        f"This letter certifies that {student_info.full_name} (Student ID: {student_info.student_id}; "
        f"Date of Birth: {student_info.birth_date}) is currently enrolled as a full-time student at "
        f"{_school_display(student_info)} for the {student_info.semester} {student_info.year} term "
        f"(Term Dates: {_term_dates(student_info)}) of the {student_info.academic_year} academic year."
    )
    for line in textwrap.wrap(body, width=86):
        draw.text((60, y), line, fill=(0, 0, 0), font=font_text)
        y += 26

    # Enrollment details table
    y += 20
    rows = [
        ("Student Name", student_info.full_name),
        ("Student ID", student_info.student_id),
        ("Institution", _school_display(student_info)),
        ("Enrollment Status", "Currently Enrolled (Full-Time)"),
        ("Academic Year", student_info.academic_year),
        ("Current Term", f"{student_info.semester} {student_info.year}"),
        ("Term Dates", _term_dates(student_info)),
        ("Date Issued", f"{today:%B %d, %Y}"),
    ]
    box_top = y
    draw.rectangle([(60, box_top), (w - 60, box_top + 30)], fill=(240, 245, 255))
    draw.text((w // 2, box_top + 15), "ENROLLMENT DETAILS", fill=primary, font=font_bold, anchor="mm")
    y += 40
    for label, value in rows:
        draw.text((80, y), f"{label}:", fill=(80, 80, 80), font=font_text)
        draw.text((300, y), value, fill=(0, 0, 0), font=font_text)
        y += 27
    draw.rectangle([(60, box_top), (w - 60, y + 4)], outline=(200, 200, 200), width=1)

    # Closing statement
    y += 40
    closing = (
        "This verification is issued at the student's request to confirm current enrollment status "
        "for the purpose of establishing eligibility for student offers and benefits."
    )
    for line in textwrap.wrap(closing, width=86):
        draw.text((60, y), line, fill=(0, 0, 0), font=font_text)
        y += 26

    # Signature block
    y = 880
    draw.line([(60, y), (280, y)], fill=(0, 0, 0), width=1)
    draw.text((60, y + 10), "Registrar's Office", fill=(0, 0, 0), font=font_bold)
    draw.text((60, y + 34), _school_display(student_info), fill=(0, 0, 0), font=font_text)
    draw.text((60, y + 58), f"Office of the Registrar · {student_info.school_domain}", fill=(110, 110, 110), font=font_small)

    # Footer
    draw.line([(60, h - 90), (w - 60, h - 90)], fill=(200, 200, 200), width=1)
    draw.text((w // 2, h - 66), f"Official enrollment verification issued by {_school_display(student_info)}", fill=(110, 110, 110), font=font_small, anchor="mm")
    draw.text((w // 2, h - 46), f"Issued {today:%B %d, %Y} · Valid for the {student_info.academic_year} academic year", fill=(110, 110, 110), font=font_small, anchor="mm")

    buf = BytesIO()
    img.save(buf, format="PNG")
    realistic = Image.open(BytesIO(apply_advanced_realism(buf.getvalue())))
    return _image_to_pdf(realistic)


def generate_all_documents(student_info: StudentInfo) -> List[Tuple[bytes, str, str]]:
    """
    Generate ALL verification documents with consistent student info
    
    Args:
        student_info: StudentInfo instance with all student data
    
    Returns:
        List of tuples: (doc_bytes, filename, mime_type)
    """
    # Japanese universities need JP-localized documents (JPY, 前期/後期, 在学証明書).
    # US-style docs for a Japanese school were flagged as DOCUMENT_LIKELY_FRAUD by SheerID.
    try:
        from .jp_docs import generate_jp_documents, is_japanese_document

        if is_japanese_document(student_info.school_name, getattr(student_info, "school_domain", "")):
            return generate_jp_documents(student_info)
    except Exception as _jp_error:  # noqa: BLE001
        print(f"Warning: JP document generation failed, falling back to US set: {_jp_error}")

    # Indian universities need IN-localized documents (INR, Odd/Even Semester,
    # Bonafide Certificate, Grade Card, Fee Receipt). US-style docs (TouchNet
    # receipt / FALL 2026 / USD) for an Indian school are the same tell that got
    # the JP set rejected.
    try:
        from .in_docs import generate_in_documents, is_indian_document

        if is_indian_document(student_info.school_name, getattr(student_info, "school_domain", "")):
            return generate_in_documents(student_info)
    except Exception as _in_error:  # noqa: BLE001
        print(f"Warning: IN document generation failed, falling back to US set: {_in_error}")

    documents = []
    
    # 1. Tuition Receipt (PDF) - HIGHEST SUCCESS RATE, upload first
    receipt_bytes = generate_tuition_receipt(student_info)
    documents.append((receipt_bytes, "tuition_receipt.pdf", "application/pdf"))
    
    # 2. Academic Transcript (PNG)
    transcript_bytes = generate_academic_transcript(student_info)
    documents.append((transcript_bytes, "academic_transcript.png", "image/png"))
    
    # 3. Student ID Card (PNG)
    id_card_bytes = generate_student_id_card(student_info)
    documents.append((id_card_bytes, "student_id_card.png", "image/png"))

    # 4. Enrollment Verification Letter (PDF) - 直接覆盖审核要求：全名/校名/学期起止/签发日期
    letter_bytes = generate_enrollment_letter(student_info)
    documents.append((letter_bytes, "enrollment_verification.pdf", "application/pdf"))

    return documents


# Legacy function for backward compatibility
def generate_student_document(first_name: str, last_name: str, school_name: str, birth_date: str, doc_type: str = None) -> tuple:
    """
    Generate student verification document (LEGACY - kept for compatibility)
    
    For new code, use generate_all_documents() with StudentInfo instead.
    """
    from .identity import StudentInfo
    
    # Create a basic StudentInfo
    student_info = StudentInfo(
        first_name=first_name,
        last_name=last_name,
        birth_date=birth_date,
        school_name=school_name,
        school_domain="university.edu",
    )
    
    # Select document type if not specified
    if doc_type is None:
        roll = random.random()
        if roll < 0.5:
            doc_type = "tuition_receipt"
        elif roll < 0.8:
            doc_type = "transcript"
        else:
            doc_type = "id_card"
    
    # Generate document
    if doc_type == "tuition_receipt":
        doc_bytes = generate_tuition_receipt(student_info)
        filename = "tuition_receipt.pdf"
    elif doc_type == "transcript":
        doc_bytes = generate_academic_transcript(student_info)
        filename = "academic_transcript.png"
    else:
        doc_bytes = generate_student_id_card(student_info)
        filename = "student_id.png"
    
    return doc_bytes, filename, doc_type


if __name__ == '__main__':
    # Test code
    from .identity import StudentInfo
    
    print("Testing student document generation with StudentInfo...")
    
    student_info = StudentInfo(
        first_name="James",
        last_name="Smith",
        birth_date="2002-05-15",
        school_name="Massachusetts Institute of Technology",
        school_domain="mit.edu",
        primary_color=(163, 31, 52),
        portal_name="MIT Atlas",
        id_format="9_digits",
    )
    
    print(f"Student: {student_info.full_name}")
    print(f"ID: {student_info.student_id}")
    print(f"Email: {student_info.email}")
    
    documents = generate_all_documents(student_info)
    for doc_bytes, filename, mime_type in documents:
        print(f"  ✓ {filename}: {len(doc_bytes)/1024:.1f} KB ({mime_type})")
