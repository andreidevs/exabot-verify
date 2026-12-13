"""Locale-aware document package assembly for the SheerID verifier.

Bridges the verifier to the ported docgen generators: resolve a SheerID
organization to its regions config, build one consistent StudentInfo (dates,
IDs, email), and return the full document set chosen by locale. Mirrors the
SheerID FileUploadDescriptor constraints so every entry is upload-ready:
no path characters in names, supported MIME types, 1-10 MB.
"""
import logging
from typing import Dict, List, Optional, Tuple

from . import identity, regions, us_docs

logger = logging.getLogger(__name__)

Document = Tuple[bytes, str, str]

# Mirrors BaseSheerIDVerifier.SUPPORTED_UPLOAD_MIME_TYPES / MAX_UPLOAD_BYTES.
SUPPORTED_MIME_TYPES = ("image/png", "image/jpeg", "application/pdf")
MAX_UPLOAD_BYTES = 10_000_000


def _to_hex(color) -> str:
    """Normalize a regions color (RGB tuple) to the hex string identity expects."""
    if isinstance(color, str):
        return color
    if isinstance(color, (tuple, list)) and len(color) == 3:
        return "#{:02X}{:02X}{:02X}".format(*(int(c) for c in color))
    return "#003264"


def find_org(school_id=None, school_name: Optional[str] = None) -> Optional[Dict]:
    """Match a SheerID organization by numeric id, then by name or alias."""
    orgs = [org for region in regions.REGIONS.values() for org in region]
    if school_id is not None:
        try:
            sid = int(school_id)
        except (TypeError, ValueError):
            sid = None
        if sid is not None:
            for org in orgs:
                try:
                    if int(org.get("id", -1)) == sid:
                        return org
                except (TypeError, ValueError):
                    continue
    if school_name:
        needle = str(school_name).strip().lower()
        if needle:
            for org in orgs:
                name = str(org.get("name", "")).lower()
                if name and (name == needle or name in needle or needle in name):
                    return org
                for alias in org.get("aliases") or ():
                    if str(alias).lower() == needle:
                        return org
    return None


def build_package(
    first_name: str,
    last_name: str,
    birth_date: str,
    school_id=None,
    school_name: Optional[str] = None,
    email: Optional[str] = None,
) -> Tuple[List[Document], identity.StudentInfo]:
    """Build the full locale-aware document set plus the StudentInfo behind it.

    ``email`` overrides the generated address so every document agrees with
    the address submitted in the personal-information step.
    """
    org = find_org(school_id, school_name)
    if org is None:
        logger.warning(
            "No regions entry for school %s (%s); using generic US defaults",
            school_name, school_id,
        )
        org = {"name": school_name or "State University", "domain": "university.edu"}
    config = dict(org)
    for key in ("primary_color", "secondary_color"):
        if key in config:
            config[key] = _to_hex(config[key])

    info = identity.create_student_info(first_name, last_name, birth_date, config)
    if email:
        info.email = email

    raw = us_docs.generate_all_documents(info)
    documents: List[Document] = []
    seen = set()
    for content, file_name, mime_type in raw:
        if not isinstance(content, (bytes, bytearray)) or not content:
            continue
        if not file_name or "/" in file_name or "\\" in file_name:
            logger.warning("Skipping document with unusable name %r", file_name)
            continue
        if mime_type not in SUPPORTED_MIME_TYPES:
            logger.warning("Skipping %r with unsupported MIME %r", file_name, mime_type)
            continue
        if len(content) > MAX_UPLOAD_BYTES:
            logger.warning(
                "Skipping %r: %d bytes exceeds %d",
                file_name, len(content), MAX_UPLOAD_BYTES,
            )
            continue
        if file_name in seen:
            continue
        seen.add(file_name)
        documents.append((bytes(content), file_name, mime_type))
    if not documents:
        raise RuntimeError("Document package produced no uploadable files")
    return documents, info