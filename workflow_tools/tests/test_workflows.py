import json
import tempfile
import unittest
from pathlib import Path

from herm_workflows.catalog import Catalog


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.schema = {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "state": {"enum": ["draft", "done"]},
                "receipt": {"type": "string"},
            },
            "required": ["title"],
        }
        (self.root / "item.jsonc").write_text(
            "// test JSONC\n" + json.dumps(self.schema)
        )
        (self.root / "source.txt").write_text("first line\nDraft form")
        self.item = {
            "id": "draft",
            "title": "Review a draft",
            "purpose": "Prepare a delivery record",
            "keywords": ["receipt"],
            "schema": "item.jsonc",
            "sources": [{"path": "source.txt", "anchor": "Draft form"}],
            "steps": ["Review the result."],
            "example": {"title": "Example"},
            "checks": [
                {
                    "when": {"field": "state", "equals": ["done"]},
                    "fields": ["receipt"],
                    "message": "Record delivery evidence.",
                }
            ],
        }
        self.file = self.root / "catalog.json"
        self.write([self.item])

    def write(self, items):
        self.file.write_text(json.dumps({"project": "Example", "workflows": items}))

    def catalog(self):
        return Catalog(self.root, self.file)

    def test_search_and_verified_citation(self):
        cat = self.catalog()
        self.assertEqual(cat.search("receipt")[0]["id"], "draft")
        self.assertEqual(cat.search("banana"), [])
        self.assertEqual(cat.inspect("draft")["sources"], ["source.txt#L2"])
        self.assertEqual(cat.verify()["verified"], ["draft"])

    def test_validation_separates_rules_from_evidence_without_echoing_input(self):
        cat = self.catalog()
        invalid = cat.review(
            "draft", {"state": "private-example", "receipt": "private-example"}
        )
        self.assertFalse(invalid["valid"])
        self.assertNotIn("private-example", json.dumps(invalid))
        self.assertIn(
            "title",
            invalid["issues"][0].get("missing", [])
            + invalid["issues"][-1].get("missing", []),
        )
        warning = cat.review("draft", {"title": "Draft", "state": "done"})
        self.assertTrue(warning["valid"])
        self.assertEqual(warning["review_notes"], ["Record delivery evidence."])
        self.assertEqual(
            cat.review(
                "draft", {"title": "Draft", "state": "done", "receipt": "sample"}
            )["review_notes"],
            [],
        )

    def test_missing_anchor_duplicate_and_path_escape(self):
        self.write([self.item, self.item])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.catalog()
        self.write([{**self.item, "schema": "../escape.json"}])
        with self.assertRaisesRegex(ValueError, "relative"):
            self.catalog()
        (self.root / "source.txt").write_text("moved")
        self.write([self.item])
        with self.assertRaisesRegex(ValueError, "anchor"):
            self.catalog()

    def test_symlink_escape_and_invalid_fixture(self):
        with tempfile.TemporaryDirectory() as external:
            outside = Path(external) / "x"
            outside.write_text("{}")
            (self.root / "link").symlink_to(outside)
            self.write([{**self.item, "schema": "link"}])
            with self.assertRaisesRegex(ValueError, "Missing"):
                self.catalog()
        self.write([{**self.item, "example": {"state": "done"}}])
        with self.assertRaisesRegex(ValueError, "Example"):
            self.catalog().verify()
