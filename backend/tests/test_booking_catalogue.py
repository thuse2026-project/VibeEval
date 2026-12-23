import unittest
from collections import Counter
from pathlib import Path

from app.admin.authoring_bank import FixedPaperCatalogue, ImportedQuestionBank


class BookingCatalogueTest(unittest.TestCase):
    def test_only_first_phase_is_visible(self):
        base = FixedPaperCatalogue([], {}, {})
        bank = ImportedQuestionBank(base)
        items = bank.list_versions(None, "examiner", "public", "validating")
        self.assertEqual(len(items), 36)
        self.assertEqual(len({item["question_id"] for item in items}), 36)
        self.assertEqual(
            Counter(item["kind"] for item in items),
            {
                "repository_understanding": 9,
                "code_review": 9,
                "feature_extension": 9,
                "bug_fix": 9,
            },
        )
        self.assertEqual(len(base.versions), 36)
        self.assertFalse(bank.list_versions(None, "examiner", "public", "ready"))
        root = Path(__file__).resolve().parents[2] / "maintainer"
        for item in items:
            key = item["question_id"]
            version = item["question_version_id"]
            detail, stage = bank.visible_detail(None, "examiner", key, version)
            self.assertIsNone(stage)
            group = "booking-r2" if key.startswith("booking-") else "campus-r2"
            source = (root / group / key / "QUESTION.md").read_text(encoding="utf-8")
            self.assertIn(item["source_commit"], source)
            first = source.split("## 阶段一公开材料")[1].split("## 阶段二公开材料")[0]
            self.assertEqual(
                detail["questions"], [{"title": item["title"], "body": first.strip()}]
            )
            self.assertEqual(len(detail["phases"]), 2)
            self.assertEqual(set(detail) - set(item), {"questions", "phases"})
