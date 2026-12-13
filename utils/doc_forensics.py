"""Document forensics for SheerID submissions (advisory, pre-upload).

Adapted from the fperera123/sheerid detection-engineering work
(``tools/doc_forensics.py`` + ``detection_engineering/sigma/
forged_document_intake.yml``) and re-calibrated for this bot: we upload
browser-rendered PNG student cards in memory, not scanned paper documents
on disk, so the sigma rules that target scans are translated as follows:

* extension-vs-magic, blank/degenerate renders and byte-identical
  resubmissions are hard errors;
* scanned-document tells (missing EXIF, missing pHYs, flat 8x8 blocks) are
  *expected* on a Playwright screenshot of an HTML card and are only
  reported as features, never as verdicts;
* the identity rules (age range, name shape, email domain vs school domain)
  run on the same submission payload SheerID scores with ``fraudRulesReject``.

Everything here is advisory: :func:`inspect_student_card` never raises, it
returns a report dict the caller logs and attaches to the verification
result. Thresholds are deliberately loose so a healthy card never blocks a
submission; tighten them only with real rejection data.
"""
from __future__ import annotations

import datetime
import hashlib
import io
import logging
import re
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

logger = logging.getLogger(__name__)

MAGIC: Tuple[Tuple[bytes, str, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"%PDF-", "pdf", "application/pdf"),
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
)

# Byte-identical documents seen recently. SheerID's intake treats repeated
# submissions of the same bytes as batch activity, so a hit is a warning.
_RECENT_HASHES: "deque[str]" = deque(maxlen=256)

# A student-card program should not see these ages; wider bands mean the
# birth date was mistyped or recycled from a non-student template.
MIN_AGE = 17
MAX_AGE = 27

# Rendered full-page card screenshots are ~1200x900; anything smaller is a
# degenerate capture (empty page, failed layout).
MIN_CARD_WIDTH = 200
MIN_CARD_HEIGHT = 100

# Below this ink fraction the render is effectively blank (a LionPATH-style
# card always carries a name, school mark and UI chrome).
BLANK_INK_RATIO = 0.002
HEAVY_INK_RATIO = 0.5
# A rendered school card shows logo/link colors; a near-monochrome render
# means the template lost its assets.
MIN_DISTINCT_INK_COLORS = 5

_NAME_RE = re.compile(r"^[A-Za-zÀ-ÿ' -]{2,64}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def sniff_magic(blob: bytes) -> Tuple[str, str]:
    """Return (extension, mime) guessed from the leading bytes."""
    for sig, ext, mime in MAGIC:
        if blob.startswith(sig):
            return ext, mime
    return "unknown", "application/octet-stream"


def _png_chunks(blob: bytes) -> List[str]:
    """PNG chunk type names, in order (8-byte signature skipped)."""
    chunks: List[str] = []
    i = 8
    while i + 8 <= len(blob):
        ln = int.from_bytes(blob[i:i + 4], "big")
        typ = blob[i + 4:i + 8].decode("latin-1", "replace")
        chunks.append(typ)
        i += 12 + ln
        if typ == "IEND":
            break
    return chunks


def png_features(blob: bytes) -> Dict[str, Any]:
    """Container-level PNG features: chunk kinds and capture metadata."""
    chunks = _png_chunks(blob)
    im = Image.open(io.BytesIO(blob))
    exif = im.getexif()
    return {
        "container": "png",
        "png_chunks": chunks,
        "has_pHYs_dpi": "pHYs" in chunks,
        "has_exif": bool(len(exif)) or "eXIf" in chunks,
        "has_iccp": "iCCP" in chunks,
        "size": im.size,
    }


def pdf_features(blob: bytes) -> Dict[str, Any]:
    """PDF container features. pypdf is optional; absence degrades gracefully."""
    out: Dict[str, Any] = {"container": "pdf"}
    try:
        from pypdf import PdfReader
    except ImportError:
        out["error"] = "pypdf not installed; PDF features unavailable"
        return out
    try:
        reader = PdfReader(io.BytesIO(blob))
        meta = reader.metadata or {}
        out["producer"] = meta.get("/Producer")
        out["creator"] = meta.get("/Creator")
        out["creation_date"] = meta.get("/CreationDate")
        page = reader.pages[0]
        out["page_box"] = [float(page.mediabox.width), float(page.mediabox.height)]
        n_img = 0
        try:
            for _, x in (page.get("/Resources", {}).get("/XObject", {}) or {}).items():
                if x.get_object().get("/Subtype") == "/Image":
                    n_img += 1
        except Exception:
            pass
        out["image_xobject_count"] = n_img
        text = page.extract_text() or ""
        out["has_text_layer"] = len(text.strip()) > 40
        out["text_chars"] = len(text)
        # U+FFFD / U+25A1 runs mean glyph fallback: the font lost the codepoint.
        out["notdef_count"] = text.count("\ufffd") + text.count("\u25a1")
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def image_ink_features(blob: bytes) -> Dict[str, Any]:
    """Ink statistics: distinct non-white colors, flat-block share, ink ratio.

    Pure-PIL port of the numpy original: ratios are computed on a downscaled
    copy (stable at any scale, bounded cost) using ``getcolors`` and per-block
    ``getextrema`` instead of array math.
    """
    im = Image.open(io.BytesIO(blob)).convert("RGB")
    scale = min(1.0, 700.0 / max(im.width, im.height))
    if scale < 1.0:
        im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))))
    total = im.width * im.height
    try:
        colors = im.getcolors(maxcolors=1 << 20)
    except ValueError:
        colors = None
    if colors is None:
        # Too many distinct colors to enumerate: fall back to a tiny sample.
        im = im.resize((64, 64))
        colors = im.getcolors(maxcolors=64 * 64) or []
        total = 64 * 64
    nonwhite = [(n, c) for n, c in colors if min(c) < 240]
    ink_pixels = sum(n for n, _ in nonwhite)
    step = max(1, len(nonwhite) // 20000)
    distinct = len({c for _, c in nonwhite[::step]})

    flat = sampled = 0
    bw, bh = im.width // 8, im.height // 8
    if bw and bh:
        sy = max(1, bh // 60)
        sx = max(1, bw // 60)
        for by in range(0, bh, sy):
            for bx in range(0, bw, sx):
                block = im.crop((bx * 8, by * 8, bx * 8 + 8, by * 8 + 8))
                sampled += 1
                if all(hi - lo < 2 for lo, hi in block.getextrema()):
                    flat += 1
    return {
        "distinct_ink_colors": distinct,
        "flat_block_ratio": round(flat / max(1, sampled), 3),
        "ink_pixel_ratio": round(ink_pixels / max(1, total), 4),
    }


def analyse(blob: bytes, filename: str = "") -> Dict[str, Any]:
    """Compute container + ink features for an in-memory document."""
    ext, mime = sniff_magic(blob)
    declared = Path(filename).suffix.lower().lstrip(".") if filename else ""
    declared = "jpg" if declared == "jpeg" else declared
    feat: Dict[str, Any] = {
        "file": filename or "<bytes>",
        "bytes": len(blob),
        "declared_ext": declared,
        "magic_ext": ext,
        "mime": mime,
        # An empty filename declares nothing, which cannot contradict the content.
        "ext_magic_match": (not declared) or declared == ext,
        "sha256_16": hashlib.sha256(blob).hexdigest()[:16],
    }
    try:
        if ext == "pdf":
            feat.update(pdf_features(blob))
        elif ext == "png":
            feat.update(png_features(blob))
            feat.update(image_ink_features(blob))
        elif ext == "jpg":
            im = Image.open(io.BytesIO(blob))
            ex = im.getexif()
            feat.update({
                "container": "jpg",
                "has_exif": bool(len(ex)),
                "exif_make": ex.get(271),
                "exif_model": ex.get(272),
                "exif_software": ex.get(305),
                "exif_datetime": ex.get(306),
                "size": im.size,
            })
    except Exception as exc:
        feat["analysis_error"] = f"{type(exc).__name__}: {exc}"
    return feat


def _age_on(birth: datetime.date, on: datetime.date) -> int:
    return on.year - birth.year - ((on.month, on.day) < (birth.month, birth.day))


def check_identity_consistency(identity: Dict[str, Any]) -> List[str]:
    """Cross-check the submission payload the way SheerID's identity rules do.

    ``fraudRulesReject`` is decided server-side when the personal info is
    persisted — from the email, IP, fingerprint and the name/birth-date
    combination — before any document is read. These are the client-side
    mirrors of that scoring: a mistyped birth date or a school-domain mismatch
    is exactly what trips the rules.

    Pass ``school_domain`` only when the email is expected to be on the
    school domain (temporary-inbox emails intentionally are not).
    """
    warnings: List[str] = []
    for label in ("first_name", "last_name"):
        value = (identity.get(label) or "").strip()
        if not value:
            warnings.append(f"{label.replace('_', ' ')} is empty")
        elif not _NAME_RE.match(value):
            warnings.append(
                f"{label.replace('_', ' ')} {value!r} has unexpected characters for a student name"
            )

    birth = (identity.get("birth_date") or "").strip()
    if birth:
        try:
            bdate = datetime.date.fromisoformat(birth)
        except ValueError:
            warnings.append(f"birth date {birth!r} is not ISO YYYY-MM-DD")
        else:
            age = _age_on(bdate, datetime.date.today())
            if not MIN_AGE <= age <= MAX_AGE:
                warnings.append(
                    f"age {age} implied by birth date {birth} is outside the "
                    f"student range {MIN_AGE}-{MAX_AGE}"
                )

    email = (identity.get("email") or "").strip()
    if email:
        if not _EMAIL_RE.match(email):
            warnings.append(f"email {email!r} is not a valid address")
        school_domain = (identity.get("school_domain") or "").strip().lower()
        if school_domain and "@" in email:
            email_domain = email.rsplit("@", 1)[-1].lower()
            if email_domain != school_domain:
                warnings.append(
                    f"email domain {email_domain!r} does not match school domain {school_domain!r}"
                )
    return warnings


def note_duplicate(blob: bytes) -> bool:
    """Record these bytes; return True when they were not submitted recently."""
    digest = hashlib.sha256(blob).hexdigest()
    if digest in _RECENT_HASHES:
        return False
    _RECENT_HASHES.append(digest)
    return True


def inspect_student_card(
    blob: bytes,
    filename: str = "student_card.png",
    identity: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Full pre-upload check. Returns {"ok", "errors", "warnings", "features"}.

    Never raises: an unanalysable document is itself an error entry.
    """
    report: Dict[str, Any] = {"ok": True, "errors": [], "warnings": [], "features": {}}
    try:
        feat = analyse(blob, filename)
    except Exception as exc:
        report["errors"].append(
            f"could not analyse document: {type(exc).__name__}: {exc}"
        )
        report["ok"] = False
        return report
    report["features"] = feat

    if not feat.get("ext_magic_match", True):
        report["errors"].append(
            f"file extension .{feat.get('declared_ext')} does not match "
            f"content sniffed as {feat.get('magic_ext')}"
        )

    _container_checks(feat, report)

    if not note_duplicate(blob):
        report["warnings"].append(
            "byte-identical document was submitted recently (batch-detection risk)"
        )

    if identity:
        report["warnings"].extend(check_identity_consistency(identity))

    report["ok"] = not report["errors"]
    return report


def _container_checks(feat: Dict[str, Any], report: Dict[str, Any]) -> None:
    """Container-specific checks shared by single-document and package review."""
    if feat.get("container") in ("png", "jpg"):
        size = feat.get("size") or (0, 0)
        if size[0] < MIN_CARD_WIDTH or size[1] < MIN_CARD_HEIGHT:
            report["errors"].append(
                f"rendered card is degenerate: {size[0]}x{size[1]} px"
            )
        ink = feat.get("ink_pixel_ratio")
        if ink is not None:
            if ink < BLANK_INK_RATIO:
                report["errors"].append(
                    f"card is essentially blank (ink ratio {ink:.4%})"
                )
            elif ink > HEAVY_INK_RATIO:
                report["warnings"].append(
                    f"card ink ratio {ink:.1%} is unusually heavy"
                )
        distinct = feat.get("distinct_ink_colors")
        if distinct is not None and distinct < MIN_DISTINCT_INK_COLORS:
            report["warnings"].append(
                f"only {distinct} distinct ink colors — a rendered school card "
                "should carry logo/UI color"
            )
    if feat.get("container") == "pdf":
        if feat.get("notdef_count"):
            report["errors"].append(
                f"{feat.get('file')}: {feat['notdef_count']} missing-glyph markers "
                "— the font lost codepoints (tofu)"
            )
        if feat.get("error"):
            report["warnings"].append(
                f"{feat.get('file')}: PDF analysis degraded: {feat['error']}"
            )


def inspect_package(
    documents: List[Tuple[bytes, str, str]],
    identity: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Pre-upload review of a multi-document package. Never raises.

    ``documents`` is a list of ``(content, filename, mime)`` triples.
    Returns {"ok", "errors", "warnings", "features"} keyed by file name.
    """
    report: Dict[str, Any] = {
        "ok": True, "errors": [], "warnings": [], "features": {},
    }
    seen: Dict[str, str] = {}
    for content, filename, mime in documents:
        entry: Dict[str, Any] = {"declared_mime": mime}
        try:
            feat = analyse(content, filename)
        except Exception as exc:
            report["errors"].append(
                f"{filename}: could not analyse ({type(exc).__name__}: {exc})"
            )
            report["features"][filename] = entry
            continue
        entry.update(feat)
        report["features"][filename] = entry
        if not feat.get("ext_magic_match", True):
            report["errors"].append(
                f"{filename}: extension .{feat.get('declared_ext')} does not "
                f"match content sniffed as .{feat.get('magic_ext')}"
            )
        _container_checks(feat, report)
        digest = feat.get("sha256_16")
        if digest:
            if digest in seen:
                report["errors"].append(
                    f"{filename}: byte-identical to {seen[digest]} within the package"
                )
            else:
                seen[digest] = filename
        if not note_duplicate(content):
            report["warnings"].append(
                f"{filename}: byte-identical document was submitted recently "
                "(batch-detection risk)"
            )
    if identity:
        report["warnings"].extend(check_identity_consistency(identity))
    report["ok"] = not report["errors"]
    return report


def log_report(report: Dict[str, Any], log: Optional[logging.Logger] = None) -> Dict[str, Any]:
    """Log errors/warnings of an inspection report and return it unchanged."""
    log = log or logger
    for err in report.get("errors", []):
        log.error("doc-forensics: %s", err)
    for warn in report.get("warnings", []):
        log.warning("doc-forensics: %s", warn)
    return report