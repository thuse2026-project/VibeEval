"""Local contracts for authoring. These tests do not provide trial receipts."""

import copy
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from zipfile import ZipFile

from app.admin.authoring_package import read_package
from app.authoring import compiler, images, verification
from app.authoring.draft import Draft, required
from app.exam_flow.types import digest
from app.grading import objective
from app.grading import python_scenarios as scoring
from app.grading.paper_rules import PaperRule

IMAGE = "sha256:" + "3" * 64
COMMIT = "1" * 40
TASK = "author_" + "a" * 32
FILES = {"maths.py": "def inc(x):\n    return x + 1\n", "README.md": "Example\n"}
CASES = [
    dict(
        key="basic",
        name="整数",
        max=25,
        steps=[{"target": "maths.inc", "args": [1]}],
        expected=[{"value": 2}],
        public=True,
        core=True,
    ),
    dict(
        key="negative",
        name="负数",
        max=35,
        steps=[{"target": "maths.inc", "args": [-558]}],
        expected=[{"value": -557}],
        public=False,
    ),
    dict(
        key="original",
        name="保留原行为",
        max=10,
        steps=[{"target": "maths.inc", "args": [0]}],
        expected=[{"value": 1}],
        public=False,
        regression=True,
    ),
]


def example(kind="repository_understanding"):
    coding = kind in ("feature_extension", "bug_fix")
    review = kind == "code_review"
    count, points = (2, 10) if coding else (1, 100) if review else (5, 20)
    return dict(
        title="整数契约",
        kind=kind,
        first="请从 maths.py 开始阅读。",
        fields={
            k: {"value": k + " 的独立说明", "source": "源码", "refs": ["src"]}
            for k in required(kind)
        },
        sources={
            "src": {"path": "maths.py", "start": 1, "end": 2, "quote": "return x + 1"}
        },
        questions=[
            dict(
                title="推演 " + str(i),
                body=f"输入 {i} 时会发生什么？",
                reference=f"预期结果是 {i+1}。",
                marks=[
                    dict(
                        key="result",
                        points=points,
                        anchor="能够根据更新语句说明偏移量",
                        refs=["src"],
                    )
                ],
            )
            for i in range(count)
        ],
        tests=(
            dict(criteria=copy.deepcopy(CASES), cap_basis="自拟试题按观测分值计分")
            if coding
            else None
        ),
    )


def compile_data(data, files=FILES):
    draft = Draft.model_validate(data)
    if draft.coding:
        files = {**files, scoring.PUBLIC_PATH: scoring.public_script(draft.tests)}
    spec = images.specification(IMAGE, files, ["maths.py"] if draft.coding else [])
    return compiler.compile_draft(
        draft,
        "org/project",
        COMMIT,
        spec,
        files,
        control_hashes=(
            {"partial": "a" * 64, "reference": "b" * 64} if draft.coding else {}
        ),
    )


class PublicRunnerTests(unittest.TestCase):
    def test_observe_mutation_on_same_container(self):
        namespace = {}
        exec(scoring.OBSERVE, namespace)
        observe = namespace["observe"]
        ref = {"$ref": "scores"}
        steps = [
            dict(target="dict", args=[{"a": 1}], store="scores"),
            dict(target="$scores.update", args=[{"b": 2}]),
            dict(target="getitem", args=[ref, "b"]),
            dict(target="type_name", args=[ref]),
            dict(target="hashable", args=[ref]),
            dict(target="getitem", args=[ref, "missing"]),
        ]
        expected = [
            {"value": None},
            {"value": 2},
            {"value": "dict"},
            {"value": False},
            {"raised": "KeyError"},
        ]
        case = scoring.Scenario(
            key="updates", name="原地变化", steps=steps, expected=expected
        )
        case.check_modules(FILES)
        self.assertEqual(observe(steps), {"observations": expected})

    def test_discovery_and_direct_entrypoint_collect_real_examples(self):
        plan = Draft.model_validate(example("feature_extension")).tests
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            module = root / scoring.PUBLIC_PATH
            module.parent.mkdir()
            module.write_text(scoring.public_script(plan), encoding="utf8")
            for correct in (False, True):
                (root / "maths.py").write_text(
                    FILES["maths.py"] if correct else "def inc(x): return x",
                    encoding="utf8",
                )
                for args in (
                    [scoring.PUBLIC_PATH, "-v"],
                    [
                        "-m",
                        "unittest",
                        "discover",
                        "-s",
                        "tests",
                        "-p",
                        "test_public.py",
                        "-v",
                    ],
                ):
                    with self.subTest(args=args, correct=correct):
                        result = subprocess.run(
                            [sys.executable, "-E", "-B", *args],
                            cwd=tmp,
                            timeout=10,
                            capture_output=True,
                        )
                        self.assertIn(b"Ran 1 test", result.stderr)
                        self.assertEqual(result.returncode, 0 if correct else 1)

    def test_frozen_driver_versions_dispatch_only_from_trusted_registry(self):
        plan = Draft.model_validate(example("feature_extension")).tests
        digests = [
            "2d300887e6dac1c422411008be5c3989145e0b54b1d773edd872c98c9e799eae",
            "6194d53c8b026605b0fbc23c5d70e3345a881b42d59394042500f86cb39f8e45",
            "242acd0fc97e8d302e896f809985d20cdb67ce497d81d9ddfd839682323f9de0",
            "1778c256c007a7b19e2322b40c438bdfd50ee9b10ac71683eaefd72a3bdf59a0",
        ]
        for previous, seal in zip(scoring._PREVIOUS, digests, strict=True):
            for script in (
                scoring.public_script(plan, previous),
                scoring._discovery_module(plan, previous),
            ):
                baseline = {**FILES, scoring.PUBLIC_PATH: script}
                args = (plan, baseline, ["maths.py"], IMAGE, "archive")
                with self.assertRaises(ValueError):
                    scoring.build(*args)
                rule = scoring.build(*args, archived=True)
                self.assertEqual(rule["driver_sha256"], seal)
                self.assertTrue(scoring.matches(rule, rule["fingerprint"]))
                with patch.object(scoring.datasette, "evaluate") as evaluate:
                    scoring.evaluate(list(baseline), rule, IMAGE, "unused")
                    self.assertEqual(
                        hashlib.sha256(
                            evaluate.call_args.kwargs["worker"].encode()
                        ).hexdigest(),
                        seal,
                    )
                rule["driver_sha256"] = "0" * 64
                self.assertFalse(scoring.matches(rule, rule["fingerprint"]))
                with self.assertRaises(ValueError):
                    scoring.driver_for(plan, script + "# changed", True)


class CompilerTests(unittest.TestCase):
    def test_execution_literals_survive_documents_and_editor_round_trips(self):
        from app.authoring import prompts, records

        payload = {"x": "  ", " x ": ["  start", "end  ", {"\t": "a\nb\n"}]}
        step = dict(target="maths.inc", args=["  a  ", payload], kwargs={"name": "\t "})
        expected = [{"value": payload}]
        for kind in (
            "repository_understanding",
            "code_review",
            "feature_extension",
            "bug_fix",
        ):
            with self.subTest(kind=kind):
                raw = example(kind)
                raw["title"] = "  human title  "
                if raw["tests"]:
                    raw["tests"]["criteria"][0].update(steps=[step], expected=expected)
                else:
                    raw["questions"][0]["checks"] = [
                        dict(
                            key="literal",
                            name="原始数据",
                            steps=[step],
                            expected=expected,
                        )
                    ]
                original = Draft.model_validate(raw)
                edit = records.Change.model_validate_json(
                    json.dumps(
                        {
                            "revision": 2,
                            "request_key": "roundtrip_literal_values",
                            "document": original.model_dump(mode="json"),
                        }
                    )
                )
                for doc in (original, edit.document):
                    self.assertEqual(doc.title, "human title")
                    case = (
                        doc.tests.criteria[0]
                        if doc.coding
                        else doc.questions[0].checks[0]
                    )
                    self.assertEqual(case.steps[0].args, step["args"])
                    self.assertEqual(case.steps[0].kwargs, step["kwargs"])
                    self.assertEqual(case.expected, expected)
        prediction = dict(
            outputs=expected,
            basis="直接返回对象并保留原值与已有空白。",
            evidence={"path": "maths.py", "line": 1},
        )
        self.assertEqual(
            prompts.Prediction.model_validate(prediction).outputs, expected
        )
        self.assertEqual(
            prompts.Reconciliation.model_validate(
                {**prediction, "verdict": "已解释"}
            ).outputs,
            expected,
        )

    def test_profiles_matching_and_reproducible(self):
        for kind, first, second, total in [
            ("repository_understanding", "explore", "answer", 2100),
            ("code_review", "inspect", "review", 1800),
            ("feature_extension", "coding", "interview", 3600),
            ("bug_fix", "coding", "interview", 3000),
        ]:
            with self.subTest(kind=kind):
                c = compile_data(example(kind))
                self.assertEqual(list(c.phases), [first, second])
                self.assertEqual(sum(p.duration_seconds for p in c.stage.phases), total)
                for p in c.stage.phases:
                    self.assertEqual(p.question_ref, digest(c.phases[p.key]))
                self.assertNotIn("预期结果", str(c.phases))
                self.assertNotIn("发生什么", str(c.phases[first]))
                self.assertEqual(c.rule.questions_sha256, digest(c.phases[second]))
                self.assertEqual(
                    c.rule.criteria[0].reference, c.draft.questions[0].reference
                )
                content = {
                    "task_version": c.spec.task_version,
                    "phases": [
                        dict(
                            definition=p.model_dump(),
                            questions=c.phases[p.key],
                            answers={},
                        )
                        for p in c.stage.phases
                    ],
                }
                self.assertEqual(
                    bool(c.rule.material(content, c.draft.coding)[3]), c.draft.coding
                )
                raw = compiler.pack(c, TASK, "q1", "仅打包检查")
                self.assertEqual(raw, compiler.pack(c, TASK, "q1", "仅打包检查"))
                meta, checksum = read_package(raw)
                self.assertEqual(meta.kind, kind)
                self.assertEqual(
                    checksum,
                    read_package(compiler.pack(c, TASK, "q2", "仅打包检查"))[1],
                )
                with ZipFile(io.BytesIO(raw)) as z:
                    self.assertEqual(
                        set(z.namelist()),
                        {
                            "QUESTION.md",
                            "manifest.json",
                            "materials/vibeeval-release.json",
                        },
                    )
                    release = json.loads(z.read("materials/vibeeval-release.json"))
                    self.assertEqual(release["marking_sha256"], c.rule.fingerprint)
                    self.assertNotIn("baseline", release)
                    self.assertEqual(
                        release["source"]["files"]["maths.py"],
                        hashlib.sha256(FILES["maths.py"].encode()).hexdigest(),
                    )

    def test_template_sections_cannot_be_reopened_by_markdown_fragments(self):
        data = example()
        data["first"] = (
            "## 阶段一公开材料\n请阅读\n~~~py\n## 阶段和提交\n~~~\n  ## 分组"
        )
        data["questions"][0]["body"] = (
            "# 说明\n## 阶段二公开材料\n" + data["questions"][0]["body"]
        )
        data["questions"][0]["reference"] += "\n## 审核记录\n复核"
        compiled = compile_data(data)
        raw = compiler.pack(compiled, TASK, "q1", "## 审核记录\n独立复核")
        read_package(raw)
        with ZipFile(io.BytesIO(raw)) as z:
            document = z.read("QUESTION.md").decode()
        self.assertIn("~~~py\n## 阶段和提交\n~~~", document)
        self.assertEqual(document.count("\n## 阶段一公开材料\n"), 1)
        self.assertEqual(document.count("\n## 审核记录\n"), 1)
        self.assertEqual(compiled.draft.first, data["first"])
        with self.assertRaises(ValueError):
            compiler.fragment("~~~\nread")

    def test_legacy_rule_hash_unchanged_and_anchor_revision_bound(self):
        c = compile_data(example())
        legacy = c.rule.model_dump(mode="json")
        for m in legacy["criteria"]:
            m.pop("reference")
        self.assertEqual(PaperRule.model_validate(legacy).fingerprint, digest(legacy))
        changed = example()
        changed["questions"][0]["reference"] = "补充可接受解法"
        newer = compile_data(changed)
        self.assertEqual(c.phases, newer.phases)
        self.assertNotEqual(c.rule.fingerprint, newer.rule.fingerprint)
        self.assertNotEqual(
            read_package(compiler.pack(c, TASK, "q1", "检查"))[1],
            read_package(compiler.pack(newer, TASK, "q1", "检查"))[1],
        )

    def test_missing_evidence_leaks_points_and_overrides_rejected(self):
        for change in [
            lambda d: d["fields"].pop("C3"),
            lambda d: d["sources"]["src"].update(end=1),
            lambda d: d["sources"]["src"].update(path="../maths.py"),
            lambda d: d["sources"]["src"].update(quote="invented"),
            lambda d: d["questions"][0]["marks"][0].update(refs=["wrong"]),
            lambda d: d["questions"][0]["marks"][0].update(points=19),
            lambda d: d.update(first=d["questions"][0]["body"]),
            lambda d: d.update(first=d["questions"][0]["reference"]),
            lambda d: d.update(first="私有评分"),
            lambda d: d.update(verified=True),
            lambda d: d.update(image=IMAGE),
            lambda d: d["questions"].pop(),
        ]:
            data = example()
            change(data)
            with self.assertRaises(ValueError):
                compile_data(data)
        with self.assertRaises(ValueError):
            compiler.pack(compile_data(example()), TASK, "q1", " ")

    def test_image_tar_readonly_writable_and_no_links(self):
        raw = images.workspace_archive(FILES, ["maths.py"])
        with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
            self.assertEqual(archive.getmember("workspace/maths.py").uid, 1000)
            self.assertEqual(archive.getmember("workspace/README.md").mode, 0o444)
            self.assertTrue(all(m.isdir() or m.isfile() for m in archive.getmembers()))
        for name in (
            "../a",
            "a/../b",
            "a//b",
            "a\\b",
            "a.vibeeval-save",
            "maths.py/b",
            "MATHS.py",
            "/root",
        ):
            with self.assertRaises(ValueError):
                images.workspace_archive({**FILES, name: "x"}, [])


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.compiled = compile_data(example("feature_extension"))
        self.rule = self.compiled.objective

    def test_graded_by_host_only_private_values_not_in_guest(self):
        messages = []

        def observe(op, app, **payload):
            messages.append((op, app, payload))
            x = payload["steps"][0]["args"][0]
            return {"observations": [{"value": x + 1}]}

        report = scoring.compare(Mock(call=observe), self.rule)
        self.assertEqual(report["score"], 70)
        for _, _, message in messages:
            self.assertEqual(list(message), ["steps"])
            self.assertNotIn("-557", str(message))
        public = self.rule["baseline"][scoring.PUBLIC_PATH]
        self.assertNotIn("-55", public)
        self.assertNotIn("negative", public)
        for malicious in (
            {"score": 70},
            {"observations": []},
            {"observations": [{"value": 2, "score": 70}]},
            [2],
        ):
            with self.assertRaises(ValueError):
                scoring.compare(Mock(call=Mock(return_value=malicious)), self.rule)
        with patch("app.grading.datasette.docker", create=True):
            with self.assertRaises(ValueError):
                scoring.evaluate([], self.rule, IMAGE, "unused")

    def test_inputs_and_archive_must_match(self):
        c = self.compiled
        spec = c.spec.model_dump(mode="json")
        stage = {
            **c.stage.model_dump(mode="json"),
            "public_test_profile": scoring.PROFILE,
        }

        def matches(rule, spec=spec, stage=stage):
            return objective.matches_archived_rule(
                rule, c.rule.objective_sha256, stage=stage, spec=spec
            )

        self.assertTrue(matches(c.objective))
        self.assertFalse(matches(c.objective, {**spec, "file_sha256": {}}))
        self.assertFalse(
            matches(c.objective, stage={**stage, "public_test_profile": None})
        )
        for key, val in (
            ("profile", "unknown"),
            ("images", []),
            ("baseline", {}),
            ("criteria", []),
            ("driver_sha256", "c" * 64),
        ):
            self.assertFalse(matches({**self.rule, key: val}))
        for change in (
            {"target": "os.system"},
            {"target": "$missing.get"},
            {"target": "maths.__dict__"},
            {"kwargs": {"x": {"$ref": "future"}}},
        ):
            data = example("bug_fix")
            data["tests"]["criteria"][0]["steps"][0].update(change)
            with self.assertRaises(ValueError):
                compile_data(data)

    def test_controls_require_actual_distinctions_and_consistent_totals(self):
        def result(keys):
            channel = Mock(
                call=Mock(
                    side_effect=[
                        (
                            {"observations": c["expected"]}
                            if c["key"] in keys
                            else {"setup_error": "ImportError"}
                        )
                        for c in CASES
                    ]
                )
            )
            return scoring.compare(channel, self.rule)

        valid = [
            result({"original"}),
            result({"original", "basic"}),
            result({"basic", "negative", "original"}),
        ]
        plan = self.compiled.draft.tests
        scoring.controls(plan, valid)
        for invalid in (
            [valid[0]] * 3,
            valid[::-1],
            [{**valid[0], "score": 70}, *valid[1:]],
            [{"status": "infrastructure_failed"}, *valid[1:]],
            [result(set()), *valid[1:]],
        ):
            with self.assertRaises(ValueError):
                scoring.controls(plan, invalid)

    def test_conflicts_separate_blind_error_from_incorrect_draft_without_exposing_guesses(
        self,
    ):
        data = example()
        for i in range(2):
            data["questions"][i]["checks"] = [
                dict(
                    key="calc" + str(i),
                    name="输出",
                    steps=[dict(target="maths.inc", args=[i])],
                    expected=[dict(value=i + 1)],
                )
            ]
        doc = Draft.model_validate(data)
        cases = [q.checks[0] for q in doc.questions[:2]]
        report = dict(
            status="completed",
            checks=[
                dict(
                    key=c.key,
                    plan=digest(c.model_dump()),
                    actual=[dict(value=v)],
                    matches=i == 1,
                )
                for i, (c, v) in enumerate(zip(cases, [True, 2], strict=True))
            ],
        )
        blind = {c.key: [dict(value="incorrect private guess")] for c in cases}
        issues = verification.revision_issues(doc, report, blind)
        self.assertEqual(
            [(v["question"], v["revise"]) for v in issues], [(1, True), (2, False)]
        )
        self.assertIn("预期 1，实测 true", issues[0]["message"])
        self.assertEqual(
            verification.repair_values(issues, 1), {cases[0].key: [{"value": True}]}
        )
        self.assertFalse(verification.repair_values(issues, 2))
        self.assertFalse(verification.repair_values(issues, None))
        self.assertNotIn("incorrect private guess", str(issues))
        with self.assertRaises(ValueError):
            verification.compare_independent(cases, report, blind)
        candidate = doc.model_dump(mode="json")
        verification.require_correction(candidate, issues, 2)
        candidate["questions"][0]["checks"][0]["key"] = "renamed"
        with self.assertRaises(ValueError):
            verification.require_correction(candidate, issues, None)
        candidate["questions"][0]["checks"][0]["expected"] = [{"value": True}]
        verification.require_correction(candidate, issues, None)
        candidate["questions"][1]["checks"] = []
        with self.assertRaises(ValueError):
            verification.require_correction(candidate, issues, None)
        secret = "ghp_" + "p" * 40
        report["checks"][0]["actual"] = [dict(value=secret)]
        self.assertNotIn(secret, str(verification.revision_issues(doc, report, blind)))
        self.assertFalse(
            verification.repair_values(
                verification.revision_issues(doc, report, blind), 1
            )
        )
        report["checks"][0]["plan"] = "tampered"
        with self.assertRaises(ValueError):
            verification.revision_issues(doc, report, blind)

    def test_disagreeing_or_missing_blind_answer_never_accepted(self):
        check = scoring.Scenario(
            key="simple",
            name="加一",
            steps=[dict(target="maths.inc", args=[1])],
            expected=[{"value": 2}],
        )
        row = {
            "key": "simple",
            "actual": [{"value": 2}],
            "matches": True,
            "plan": digest(check.model_dump()),
        }
        report = {"status": "completed", "checks": [row]}
        correct = {"simple": [{"value": 2}]}
        verification.compare_independent([check], report, correct)
        for wrong in ({}, {"simple": [{"value": True}]}, {"simple": [{"value": 3}]}):
            with self.assertRaises(ValueError):
                verification.compare_independent([check], report, wrong)
        row["actual"] = [{"value": 0}]
        with self.assertRaises(ValueError):
            verification.compare_independent([check], report, correct)
