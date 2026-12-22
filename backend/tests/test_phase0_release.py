"""Offline checks for the trial archive. No service calls or private fixtures."""

import unittest
from uuid import uuid4

import phase0_exam_probe as probe
from phase0_release import candidate, canonical, trial_binder

from app.admin.authoring_package import read_package
from app.admin.paper_binding import PaperBindingError
from app.exam_flow.types import PhaseDefinition, StageDefinition, digest
from app.stage_resources.types import ResourceSpec


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.document = probe.MANUAL.read_text(encoding="utf-8")
        self.phases, self.rule = probe.prepare(self.document)
        self.stage = StageDefinition(
            key="reading",
            title="测试",
            task_version="v1",
            resource_ref="source",
            submission_kind="text",
            phases=(
                PhaseDefinition(
                    key="explore",
                    title="探索",
                    duration_seconds=1200,
                    capabilities={
                        "read_repository",
                        "read_notes",
                        "edit_notes",
                        "use_agent",
                    },
                ),
                PhaseDefinition(
                    key="answer",
                    title="答题",
                    duration_seconds=900,
                    question_ref="bank",
                    capabilities={"read_repository", "read_notes", "edit_answers"},
                ),
            ),
        )
        self.spec = ResourceSpec(
            task_version="v1",
            image_ref="sha256:" + "a" * 64,
            files=("example.py",),
            file_sha256={"example.py": "b" * 64},
        )

    def freeze(self):
        return canonical(
            candidate(
                self.document.encode(), self.stage, self.spec, self.phases, self.rule
            )
        )

    def test_reproducible_version_and_immutable_external_inputs(self):
        def pack():
            return probe.package(
                "author_" + uuid4().hex, probe.MANUAL, release=self.freeze()
            )

        raw = pack()
        meta, sha = read_package(raw)
        self.assertEqual(sha, read_package(pack())[1])
        self.spec = self.spec.model_copy(update={"image_ref": "sha256:" + "c" * 64})
        self.assertNotEqual(sha, read_package(pack())[1])
        bind = trial_binder(raw, self.stage, self.spec, self.phases, self.rule)
        with self.assertRaisesRegex(PaperBindingError, "MATERIAL_MISMATCH"):
            bind(None, None, meta, sha, raw)
        old = read_package(pack())[1]
        self.spec.file_sha256["example.py"] = "d" * 64
        self.assertNotEqual(old, read_package(pack())[1])

    def test_review_schema_is_bound_to_the_report_phase(self):
        source = probe.MANUAL.with_name("review.md")
        self.document = source.read_text(encoding="utf-8")
        self.phases, self.rule = probe.prepare(self.document)
        self.stage = self.stage.model_copy(
            update={
                "phases": (
                    PhaseDefinition(
                        key="inspect",
                        title="阅读",
                        duration_seconds=1200,
                        capabilities={"read_repository"},
                    ),
                    PhaseDefinition(
                        key="review",
                        title="报告",
                        duration_seconds=600,
                        question_ref="bank",
                        capabilities={"read_repository", "edit_answers"},
                    ),
                )
            }
        )
        raw = probe.package(
            "author_" + uuid4().hex, source, release=self.freeze(), kind="code_review"
        )
        self.assertEqual(read_package(raw)[0].kind, "code_review")
        self.assertEqual(
            {c.key: c.maximum for c in self.rule.criteria},
            {"R1.location": 20, "R1.trigger": 30, "R1.behavior": 30, "R1.cause": 20},
        )
        report = self.phases["review"][0]
        self.assertEqual(report["id"], "findings")
        self.assertEqual(report["answer_schema"]["type"], "object")
        self.phases["inspect"][0]["answer_schema"] = report["answer_schema"]
        with self.assertRaisesRegex(ValueError, "schema"):
            self.freeze()
        self.phases["inspect"][0]["answer_schema"] = {}
        self.phases["inspect"][0]["body"] = "R1.location | 20 | 私有"
        with self.assertRaisesRegex(ValueError, "private"):
            self.freeze()

    def test_reject_private_and_early_content(self):
        body = self.phases["answer"][0]["body"]
        for leak in (
            "评分依据：不得公开",
            "Q1.1 | 10 | 私有",
            self.rule.criteria[0].label,
            body,
        ):
            with self.subTest(leak=leak), self.assertRaisesRegex(ValueError, "private"):
                self.phases["explore"][0]["body"] = leak
                self.freeze()

    def test_reject_new_prompt_with_stale_rule_or_schema(self):
        self.phases["answer"][0]["body"] += "修订"
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            self.freeze()
        self.phases["answer"][0]["answer_schema"] = {
            "type": "string",
            "maxLength": 20000,
        }
        self.rule = self.rule.model_copy(
            update={"questions_sha256": digest(self.phases["answer"])}
        )
        with self.assertRaisesRegex(ValueError, "schema"):
            self.freeze()

    def test_reject_swapped_points_even_when_total_is_100(self):
        rows = list(self.rule.criteria)
        rows[0] = rows[0].model_copy(update={"maximum": 9})
        rows[-1] = rows[-1].model_copy(update={"maximum": 11})
        self.rule = self.rule.model_copy(update={"criteria": tuple(rows)})
        with self.assertRaisesRegex(ValueError, "unbalanced"):
            self.freeze()

    def test_reject_incomplete_snapshot_or_changed_privileges(self):
        spec = self.spec
        self.spec = spec.model_copy(update={"file_sha256": {}})
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            self.freeze()
        self.spec = spec
        reading, answer = self.stage.phases
        answer = answer.model_copy(
            update={"capabilities": answer.capabilities | {"use_agent"}}
        )
        self.stage = self.stage.model_copy(update={"phases": (reading, answer)})
        with self.assertRaisesRegex(ValueError, "permissions"):
            self.freeze()
