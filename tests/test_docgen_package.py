"""Tests for utils.docgen.package and multi-document forensics."""
import io
import unittest

from PIL import Image

from utils import doc_forensics
from utils.docgen import package as doc_package


class FindOrgTests(unittest.TestCase):
    def test_by_id(self):
        org = doc_package.find_org(school_id="2565")
        self.assertEqual(org["name"], "Pennsylvania State University-Main Campus")
        self.assertEqual(org["domain"], "psu.edu")

    def test_jp_by_id(self):
        org = doc_package.find_org(school_id=900001)
        self.assertEqual(org["domain"], "u-tokyo.ac.jp")

    def test_in_by_id(self):
        org = doc_package.find_org(school_id="800001")
        self.assertEqual(org["domain"], "iitb.ac.in")

    def test_by_name(self):
        org = doc_package.find_org(school_name="University of California, Los Angeles")
        self.assertEqual(org["id"], 3499)

    def test_unknown_returns_none(self):
        self.assertIsNone(
            doc_package.find_org(school_id=999999, school_name="Nowhere University")
        )


class BuildPackageTests(unittest.TestCase):
    def _build(self, school_id=None, school_name=None):
        return doc_package.build_package(
            "Haruto", "Sato", "2003-04-15",
            school_id=school_id, school_name=school_name,
            email="hsato123@school.edu",
        )

    def test_us_package(self):
        documents, info = self._build(school_id="2565")
        self.assertGreaterEqual(len(documents), 2)
        for content, file_name, mime in documents:
            self.assertIsInstance(content, bytes)
            self.assertNotIn("/", file_name)
            self.assertIn(mime, doc_package.SUPPORTED_MIME_TYPES)
            self.assertLessEqual(len(content), doc_package.MAX_UPLOAD_BYTES)
        names = [name for _, name, _ in documents]
        self.assertEqual(len(names), len(set(names)))

    def test_email_override(self):
        _, info = self._build(school_id="2565")
        self.assertEqual(info.email, "hsato123@school.edu")

    def test_color_normalization(self):
        _, info = self._build(school_id="2565")
        self.assertEqual(info.primary_color, (4, 30, 66))

    def test_jp_package(self):
        documents, info = self._build(school_id="900001")
        self.assertEqual(info.school_domain, "u-tokyo.ac.jp")
        self.assertTrue(any(mime == "application/pdf" for _, _, mime in documents))

    def test_in_package(self):
        _, info = self._build(school_id="800001")
        self.assertEqual(info.school_domain, "iitb.ac.in")

    def test_unknown_school_uses_generic_defaults(self):
        _, info = self._build()
        self.assertEqual(info.school_name, "State University")
        self.assertEqual(info.school_domain, "university.edu")


class PackageForensicsTests(unittest.TestCase):
    def test_inspect_package_reports_per_document(self):
        documents, _ = doc_package.build_package(
            "Haruto", "Sato", "2003-04-15", school_id="2565"
        )
        report = doc_forensics.inspect_package(
            documents,
            identity={
                "first_name": "Haruto", "last_name": "Sato",
                "email": "hsato995@psu.edu", "birth_date": "2003-04-15",
                "school_domain": "psu.edu",
            },
        )
        self.assertEqual(set(report["features"]), {name for _, name, _ in documents})
        self.assertEqual(report["ok"], not report["errors"])

    def test_identical_documents_flagged(self):
        im = Image.new("RGB", (400, 300), "white")
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        blob = buf.getvalue()
        report = doc_forensics.inspect_package(
            [(blob, "card.png", "image/png"), (blob, "copy.png", "image/png")]
        )
        self.assertFalse(report["ok"])
        self.assertTrue(any("byte-identical" in err for err in report["errors"]))


if __name__ == "__main__":
    unittest.main()