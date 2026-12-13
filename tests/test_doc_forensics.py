"""Tests for utils.doc_forensics: container sniffing, ink features, identity rules."""
import io
import unittest
from unittest import mock

from PIL import Image, ImageDraw

from utils import doc_forensics


def _card_png() -> bytes:
    """A rendered-card stand-in: white page, colored marks, dark text lines."""
    im = Image.new("RGB", (1200, 900), "white")
    d = ImageDraw.Draw(im)
    colors = ["#c41230", "#00539b", "#5b9227", "#ee7722", "#662c91", "#008b8b"]
    for i, color in enumerate(colors):
        d.rectangle([60 + i * 120, 60, 140 + i * 120, 120], fill=color)
    d.rectangle([60, 200, 500, 240], fill="#222222")
    d.rectangle([60, 280, 900, 300], fill="#333333")
    d.rectangle([60, 340, 700, 360], fill="#333333")
    d.ellipse([900, 500, 1100, 700], outline="#c41230", width=8)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _blank_png() -> bytes:
    im = Image.new("RGB", (1200, 900), "white")
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _tiny_png() -> bytes:
    im = Image.new("RGB", (100, 80), "white")
    ImageDraw.Draw(im).rectangle([10, 10, 90, 70], fill="black")
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _jpg_bytes(fmt_png: bytes) -> bytes:
    im = Image.open(io.BytesIO(fmt_png)).convert("RGB")
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


class SniffMagicTests(unittest.TestCase):
    def test_known_signatures(self):
        self.assertEqual(doc_forensics.sniff_magic(_card_png()), ("png", "image/png"))
        self.assertEqual(doc_forensics.sniff_magic(_jpg_bytes(_card_png()))[0], "jpg")
        self.assertEqual(doc_forensics.sniff_magic(b"%PDF-1.4\n")[0], "pdf")

    def test_unknown(self):
        self.assertEqual(doc_forensics.sniff_magic(b"hello")[0], "unknown")


class AnalyseTests(unittest.TestCase):
    def test_png_features_and_verdict(self):
        feat = doc_forensics.analyse(_card_png(), "student_card.png")
        self.assertTrue(feat["ext_magic_match"])
        self.assertEqual(feat["container"], "png")
        self.assertIn("IHDR", feat["png_chunks"])
        self.assertIn("IEND", feat["png_chunks"])
        self.assertFalse(feat["has_exif"])
        self.assertGreater(feat["ink_pixel_ratio"], doc_forensics.BLANK_INK_RATIO)
        self.assertGreaterEqual(
            feat["distinct_ink_colors"], doc_forensics.MIN_DISTINCT_INK_COLORS
        )

    def test_missing_filename_declares_nothing(self):
        feat = doc_forensics.analyse(_card_png())
        self.assertTrue(feat["ext_magic_match"])

    def test_extension_magic_mismatch(self):
        feat = doc_forensics.analyse(_jpg_bytes(_card_png()), "student_card.png")
        self.assertFalse(feat["ext_magic_match"])
        report = doc_forensics.inspect_student_card(
            _jpg_bytes(_card_png()), filename="student_card.png"
        )
        self.assertFalse(report["ok"])
        self.assertTrue(any("does not match" in e for e in report["errors"]))

    def test_jpg_container_features(self):
        feat = doc_forensics.analyse(_jpg_bytes(_card_png()), "card.jpg")
        self.assertEqual(feat["container"], "jpg")
        self.assertFalse(feat["has_exif"])

    def test_pdf_without_pypdf_degrades_gracefully(self):
        feat = doc_forensics.analyse(b"%PDF-1.4\ntrailer", "doc.pdf")
        self.assertEqual(feat["container"], "pdf")
        try:
            import pypdf  # noqa: F401
        except ImportError:
            self.assertIn("pypdf not installed", feat.get("error", ""))

    def test_garbage_bytes_do_not_crash(self):
        feat = doc_forensics.analyse(b"not a document at all", "student_card.png")
        self.assertEqual(feat["magic_ext"], "unknown")
        report = doc_forensics.inspect_student_card(b"not a document at all")
        self.assertFalse(report["ok"])


class InspectStudentCardTests(unittest.TestCase):
    def setUp(self):
        doc_forensics._RECENT_HASHES.clear()

    def test_healthy_card_passes(self):
        report = doc_forensics.inspect_student_card(_card_png())
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["warnings"], [])

    def test_blank_card_is_error(self):
        report = doc_forensics.inspect_student_card(_blank_png())
        self.assertFalse(report["ok"])
        self.assertTrue(any("blank" in e for e in report["errors"]))

    def test_degenerate_size_is_error(self):
        report = doc_forensics.inspect_student_card(_tiny_png())
        self.assertFalse(report["ok"])
        self.assertTrue(any("degenerate" in e for e in report["errors"]))

    def test_duplicate_bytes_warn_on_second_inspection(self):
        blob = _card_png()
        first = doc_forensics.inspect_student_card(blob)
        second = doc_forensics.inspect_student_card(blob)
        self.assertEqual(first["warnings"], [])
        self.assertTrue(
            any("byte-identical" in w for w in second["warnings"]), second["warnings"]
        )
        self.assertTrue(second["ok"])  # warnings never block

    def test_identity_warnings_merge_but_do_not_block(self):
        report = doc_forensics.inspect_student_card(
            _card_png(),
            identity={"birth_date": "1980-01-01", "school_domain": "psu.edu"},
        )
        self.assertTrue(report["ok"])
        self.assertTrue(
            any("student range" in w for w in report["warnings"]), report["warnings"]
        )


class IdentityConsistencyTests(unittest.TestCase):
    VALID = {
        "first_name": "John",
        "last_name": "Smith",
        "email": "john.123@psu.edu",
        "birth_date": "2004-05-05",
        "school_domain": "psu.edu",
    }

    def test_valid_identity_has_no_warnings(self):
        self.assertEqual(doc_forensics.check_identity_consistency(self.VALID), [])

    def test_age_out_of_range(self):
        bad = dict(self.VALID, birth_date="1980-01-01")
        warnings = doc_forensics.check_identity_consistency(bad)
        self.assertTrue(any("student range" in w for w in warnings), warnings)

    def test_malformed_birth_date(self):
        bad = dict(self.VALID, birth_date="2004-13-45")
        warnings = doc_forensics.check_identity_consistency(bad)
        self.assertTrue(any("not ISO" in w for w in warnings), warnings)

    def test_bad_name_characters(self):
        bad = dict(self.VALID, last_name="J0hn!")
        warnings = doc_forensics.check_identity_consistency(bad)
        self.assertTrue(any("unexpected characters" in w for w in warnings), warnings)

    def test_email_domain_mismatch(self):
        bad = dict(self.VALID, email="john@harvard.edu")
        warnings = doc_forensics.check_identity_consistency(bad)
        self.assertTrue(any("does not match" in w for w in warnings), warnings)

    def test_off_domain_email_is_expected_for_inboxes(self):
        inbox = dict(self.VALID, email="abc123@mailinator.example", school_domain=None)
        self.assertEqual(doc_forensics.check_identity_consistency(inbox), [])

    def test_invalid_email(self):
        bad = dict(self.VALID, email="not-an-email")
        warnings = doc_forensics.check_identity_consistency(bad)
        self.assertTrue(any("not a valid address" in w for w in warnings), warnings)

    def test_empty_name(self):
        bad = dict(self.VALID, first_name=" ")
        warnings = doc_forensics.check_identity_consistency(bad)
        self.assertTrue(any("is empty" in w for w in warnings), warnings)


class LogReportTests(unittest.TestCase):
    def test_returns_report_unchanged_and_logs(self):
        report = {"ok": False, "errors": ["boom"], "warnings": ["meh"], "features": {}}
        log = mock.Mock()
        out = doc_forensics.log_report(report, log)
        self.assertIs(out, report)
        self.assertEqual(log.error.call_count, 1)
        self.assertEqual(log.warning.call_count, 1)


if __name__ == "__main__":
    unittest.main()