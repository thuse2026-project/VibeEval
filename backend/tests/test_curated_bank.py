"""Validate the checked-in catalogue through the same preparation as a release."""

import io
import tarfile
import unittest
from collections import Counter
from unittest.mock import patch

from app.authoring.images import files_hash, specification, workspace_archive
from app.exam_flow.types import digest
from examples.curated_bank import prepare_images, release_inputs


class CuratedBankTests(unittest.TestCase):
    def test_image_staging_does_not_emit_private_rules_or_claim_readiness(self):
        item = next(release_inputs())
        engine = object()
        base, image = "sha256:" + "a" * 64, "sha256:" + "b" * 64
        with patch("examples.curated_bank.create_image", return_value=image) as build:
            records = prepare_images([item], engine, base)
        build.assert_called_once_with(engine, base, item.files, item.writable)
        record = records[item.catalogue["question_id"]]
        self.assertEqual(record["spec"]["image_ref"], image)
        self.assertEqual(
            record["stage"]["task_version"], record["spec"]["task_version"]
        )
        self.assertEqual(
            set(record), {"source_commit", "stage", "spec", "materials_sha256"}
        )

    def test_every_new_question_has_two_public_phases_and_private_marking(self):
        inputs = list(release_inputs())
        self.assertEqual(len({item.catalogue["question_id"] for item in inputs}), 36)
        self.assertEqual(
            sorted(Counter(item.catalogue["kind"] for item in inputs).values()), [9] * 4
        )
        for item in inputs:
            with self.subTest(question=item.catalogue["question_id"]):
                spec = specification("sha256:" + "a" * 64, item.files, item.writable)
                stage = item.materials.stage(item.catalogue, spec)
                self.assertEqual(len(stage.phases), 2)
                self.assertEqual(
                    [p.title for p in stage.phases],
                    [p["title"] for p in item.catalogue["phases"]],
                )
                first, second = stage.phases
                self.assertNotIn("edit_answers", first.capabilities)
                self.assertIn("edit_answers", second.capabilities)
                self.assertEqual(
                    "write_repository" in first.capabilities, bool(item.writable)
                )
                self.assertNotIn("write_repository", second.capabilities)
                questions = item.materials.phases[second.key]
                self.assertEqual(second.question_ref, digest(questions))
                self.assertEqual(
                    len(questions),
                    {
                        "repository_understanding": 5,
                        "code_review": 1,
                        "feature_extension": 2,
                        "bug_fix": 2,
                    }[item.catalogue["kind"]],
                )
                code = bool(item.writable)
                if code:
                    with self.assertRaisesRegex(ValueError, "客观评分"):
                        item.materials.marking()
                    self.assertIsNotNone(item.objective)
                    groups = item.objective.groups
                    self.assertEqual(sum(group.points for group in groups), 70)
                    self.assertEqual(len(groups), 7)
                    self.assertEqual(
                        item.objective.public_sha256,
                        files_hash(item.files)[item.objective.public_path],
                    )
                    n_public = {"booking-repair": 3, "booking-window": 1}.get(
                        item.catalogue["question_id"], 2
                    )
                    self.assertEqual(sum(group.public for group in groups), n_public)
                    if item.catalogue["question_id"] == "booking-repair":
                        grouped = next(
                            group for group in groups if group.key == "existing"
                        )
                        self.assertEqual(len(grouped.methods), 6)
                        self.assertEqual(item.objective.private_suite, "RepairPrivate")
                else:
                    self.assertIsNone(item.objective)
                rule = item.materials.marking("b" * 64 if code else None)
                if not code:
                    self.assertNotIn("process", rule.model_dump(mode="json"))
                _, _, lines, _ = rule.material(
                    {
                        "task_version": spec.task_version,
                        "phases": [
                            {
                                "definition": second.model_dump(),
                                "questions": questions,
                                "answers": {},
                            }
                        ],
                    },
                    code,
                )
                self.assertEqual(
                    sum(
                        line["maximum"] for line in lines if line["group"] == "answers"
                    ),
                    20 if code else 100,
                )
                self.assertEqual(
                    [line["maximum"] for line in lines if line["group"] == "process"],
                    [3, 3, 4] if code else [],
                )
                public = [
                    q["body"] for phase in item.materials.phases.values() for q in phase
                ]
                self.assertTrue(all("私有评分与验证" not in body for body in public))
                if item.catalogue["question_id"] == "library-route":
                    self.assertTrue(
                        all("d = Desk(rows)" in q["body"] for q in questions)
                    )
                for criterion in rule.criteria:
                    if criterion.reference:
                        self.assertTrue(
                            all(criterion.reference not in body for body in public)
                        )

    def test_candidate_archive_preserves_write_scope_and_excludes_private_files(self):
        for item in release_inputs():
            with self.subTest(question=item.catalogue["question_id"]):
                data = workspace_archive(item.files, item.writable)
                with tarfile.open(fileobj=io.BytesIO(data)) as archive:
                    files = {
                        m.name.removeprefix("workspace/"): m
                        for m in archive
                        if m.isfile()
                    }
                self.assertEqual(files.keys(), item.files.keys())
                self.assertTrue(
                    all(path.startswith(("src/", "tests/")) for path in files)
                )
                self.assertEqual(
                    {path for path, file in files.items() if file.mode & 0o200},
                    set(item.writable),
                )
                if item.catalogue["question_id"] == "booking-repair":
                    self.assertEqual(
                        set(item.writable),
                        {"src/booking.py", "tests/test_candidate.py"},
                    )
