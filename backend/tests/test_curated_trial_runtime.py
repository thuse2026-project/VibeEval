"""Opt-in protocol checks for staged public-bank images, never promotion.

Run with the same disposable database pair and runsc engine as
test_authoring_trial_runtime, plus VIBEEVAL_CURATED_TRIAL_MANIFEST.
Only the external model and sample text are fixtures. Never export a proof.
"""

import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import test_authoring_trial_runtime as runtime

from app.authoring import compiler, images, trial
from app.authoring.draft import Finding
from app.authoring.jobs import Rejected
from app.exam_flow.types import digest
from app.grading import four_worker
from examples.curated_bank import (
    reference_files,
    release_inputs,
    scoring_materials,
    staged_record,
)


def fixture(item, record):
    entry = item.catalogue
    image = record["spec"]["image_ref"]
    if record != staged_record(item, image):
        raise ValueError("staged materials changed")
    spec = images.specification(image, item.files, item.writable)
    marking, objective = scoring_materials(item, image)
    kind = entry["kind"]
    stage = item.materials.stage(entry, spec)
    first, second = stage.phases
    phases = item.materials.phases
    questions = []
    for prompt in phases[second.key]:
        parts = [c for c in marking.criteria if c.answer_id == prompt["id"]]
        if kind == "code_review":
            findings = []
            for part in parts:
                if part.key.endswith(".location"):
                    findings.append(
                        Finding(
                            location=part.reference.splitlines()[0],
                            trigger="协议测试输入",
                            actual="实际输出",
                            expected="规定输出",
                            cause="测试报告根因",
                        )
                    )
            questions.append(SimpleNamespace(findings=findings))
        else:
            sample = "。".join(c.reference or c.label for c in parts)
            questions.append(SimpleNamespace(sample=sample))
    draft = SimpleNamespace(
        kind=kind,
        title=entry["title"],
        coding=bool(objective),
        first=phases[first.key][0]["body"],
        questions=questions,
    )
    contrast = None
    changes = {}
    if objective:
        reference = reference_files(item)
        changes = {
            p: reference[p] for p in item.writable if item.files[p] != reference[p]
        }
    else:
        target = marking.criteria[0]
        marker = "协议测试错误对照"
        mistake = marker
        if kind == "code_review":
            mistake = [finding.model_dump() for finding in questions[0].findings]
            mistake[0]["location"] = marker
        contrast = dict(
            profile="standard",
            criterion=target.key,
            answer_id=target.answer_id,
            maximum=target.maximum,
            mistake=mistake,
            probe=dict(question="q1", mark="m1", mistake=marker),
        )
    meta = SimpleNamespace(
        title=entry["title"],
        kind=kind,
        repository="vibeeval",
        source_version=entry["source_commit"],
    )
    release = dict(
        format="test-only-curated",
        record=record,
        worker=compiler.worker_contract(bool(objective)),
    )
    candidate = compiler.Candidate(
        draft,
        meta.repository,
        meta.source_version,
        spec,
        stage,
        phases,
        marking,
        objective,
        release,
    )
    return candidate, meta, digest(release), changes, contrast


@unittest.skipUnless(
    os.getenv("VIBEEVAL_RUN_AUTHORING_TRIAL_TESTS") == "1"
    and os.getenv("VIBEEVAL_CURATED_TRIAL_MANIFEST"),
    "requires staged images, isolated trial PostgreSQL and runsc",
)
class CuratedRuntimeTests(unittest.TestCase):
    setUp = runtime.TrialRuntimeTests.setUp

    def test_staged_questions(self):
        records = json.loads(
            Path(os.environ["VIBEEVAL_CURATED_TRIAL_MANIFEST"]).read_bytes()
        )
        items = {item.catalogue["question_id"]: item for item in release_inputs()}
        self.assertEqual(len(items), 36)
        self.assertEqual(records.keys(), items.keys())
        selected = os.getenv("VIBEEVAL_CURATED_TRIAL_KEYS")
        for key in selected.split(",") if selected else items:
            with self.subTest(question=key):
                item = items[key]
                candidate, meta, checksum, changes, contrast = fixture(
                    item, records[key]
                )
                grader = runtime.FixtureGrader(contrast)
                with patch.object(four_worker.LLMClient, "complete", grader.complete):
                    try:
                        _, receipt = trial.run(
                            self.lease,
                            candidate,
                            meta,
                            checksum,
                            item.files,
                            changes,
                            contrast,
                        )
                    except Rejected as exc:
                        self.fail(f"{key}: {exc.feedback}")
                rows = receipt["trials"]
                self.assertEqual(
                    [t["sample"] for t in rows],
                    ["reference"] if changes else ["reference", "mistake"],
                )
                self.assertTrue(
                    all(t["locked"] and t["worker_completed"] for t in rows)
                )
                if changes:
                    self.assertEqual(rows[0]["objective"], 70)
                    self.assertEqual(rows[0]["public_tests"], [1, 0])
                print(f"{key}: isolated protocol and locked publication OK", flush=True)
