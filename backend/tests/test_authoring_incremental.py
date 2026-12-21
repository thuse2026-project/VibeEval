"""Synthetic review bindings. No calls to a provider or a live studio."""

from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from test_authoring_compiler import FILES
from test_authoring_facts import material

from app.authoring import agent, compact, delivery, examples, incremental, prompts
from app.authoring.opencode import MODEL
from app.authoring.skill import skill_digest
from app.exam_flow.types import digest


class IncrementalTests(TestCase):
    def setUp(self):
        self.doc, self.behavior, *_ = material()
        prompts.align_index(self.doc)
        self.data = dict(
            kind=self.doc.kind,
            skill=skill_digest(),
            goal="推演数值",
            scope=dict(repository="exercise", version="1"),
            proposal=dict(id="p", outline=list("abcde"), sources={}),
            decision=dict(id="p", text="确认"),
            conversation=[],
            plan_receipt=dict(session_hash="planner"),
            author_receipt=dict(session_hash="writer"),
            review_policy="material-v1",
            preliminary=dict(receipt=None),
        )
        self.inputs = agent.Inputs(self.data, FILES, {}, {}, {})
        self.reviewer = SimpleNamespace(
            inputs=self.inputs,
            effort="none",
            lease=Mock(revision=4),
            source=self.inputs.source,
            ask=Mock(side_effect=self.audit),
        )
        self.asked = []

    def audit(self, step, role, prompt, validate, refs):
        import json

        packet = json.loads(prompt.splitlines()[-1])
        units = packet["questions"]
        options = packet.get("segments", {})
        selected = min(options or units)
        self.asked.append(sorted(units))
        evidence = {
            k: next(iter(u["observations"] or u["marks"]))
            + " 通过该输入验证增量计算后的实际结果"
            for k, u in units.items()
            if u.get("requirement")
        }
        result = validate(
            dict(
                **({"coverage": evidence} if evidence else {}),
                checked=[int(k[1:]) for k in units],
                issues=[],
                probe=dict(
                    question=selected,
                    **({"segment": min(options[selected])} if options else {}),
                    mark="m1",
                    equivalent="因为输入递增一次，所以结果加一。",
                    mistake="输入保持原值，没有任何运算。",
                    basis="否认了实现中明确的递增行为。",
                ),
            )
        )
        actual, attachment = delivery.prepare(self.inputs, step, prompt)
        self.assertTrue(attachment)
        return result, dict(
            model=MODEL,
            effort="none",
            session_hash="auditor",
            input_hash=digest(actual),
            output_hash=digest(result),
            delivery=attachment,
            tools=[],
        )

    def inspect(self, prior=None):
        proof, table, review, receipt = incremental.inspect(
            self.reviewer, self.doc, self.behavior, "image", prior
        )
        public = dict(
            revision=self.reviewer.lease.revision,
            verification=table,
            review=review,
            reviewer=receipt["session_hash"],
            behavior=self.behavior,
            phases=prompts.timing(self.doc.kind),
            image="image",
        )
        ev = dict(
            checks=proof, public=public, review_receipt=receipt, behavior=self.behavior
        )
        incremental.verify(self.inputs, self.doc, ev)
        self.reviewer.lease.revision += 1
        return ev

    def test_delivery_line_numbers_match_source_and_legacy_proofs_replay(self):
        self.inputs.files = {"code.py": "one\r\ntwo\r\n"}
        request = prompts.header("主命题")
        prompt, attachment = delivery.prepare(self.inputs, "plan", request)
        self.assertEqual(attachment["mode"], "inline-v2")
        self.assertIn(r'1: one\n2: two"', prompt)
        self.assertNotIn("3: ", prompt.split('"repository":{', 1)[1].split("}", 1)[0])
        self.inputs.files = FILES
        ev = self.inspect()
        batch = ev["checks"]["batches"][0]
        original, delivery_v1 = delivery.prepare(
            self.inputs, "final", incremental.request(batch["packet"]), legacy=True
        )
        batch["receipt"].update(input_hash=digest(original), delivery=delivery_v1)
        incremental.verify(self.inputs, self.doc, ev)
        batch["receipt"]["delivery"]["mode"] = "inline-v2"
        with self.assertRaises(ValueError):
            incremental.verify(self.inputs, self.doc, ev)

    def test_numbered_scope_is_reviewed_locally_with_real_evidence(self):
        self.data["question_requirements"] = {"q2": {"topic": "第二问考查增量的计算"}}
        full = self.inspect()
        sheet = full["public"]["verification"]["questions"]["q2"]
        self.assertIn("实际结果", sheet["alignment"])
        packet = full["checks"]["batches"][0]["packet"]
        for supplied in (
            {},
            {"q2": "o99 一条没有实测支持的推断"},
            {"q3": "m1 这条不属于指定的题号"},
        ):
            with self.assertRaises(ValueError):
                incremental.coverage(packet, [], supplied)
        self.assertFalse(
            incremental.coverage(packet, [{"question": 2, "severity": "major"}], {})
        )
        self.data["question_requirements"]["q2"]["updates"] = ["也要核对零输入"]
        local = self.inspect(full)
        self.assertEqual(self.asked[-1], ["q2"])
        self.assertEqual(
            local["public"]["verification"]["reused"], ["q1", "q3", "q4", "q5"]
        )
        forged = deepcopy(local)
        forged["checks"]["batches"][-1]["result"]["coverage"]["q2"] = (
            "o999 冒用其他证据"
        )
        with self.assertRaises(ValueError):
            incremental.verify(self.inputs, self.doc, forged)

    def test_one_edit_two_replays_and_forgery(self):
        full = self.inspect()
        self.assertEqual(self.asked, [list("q" + str(n) for n in range(1, 6))])
        self.data["conversation"].append(
            dict(role="examiner", question=2, text="明确判分边界")
        )
        self.doc.questions[1].marks[0].anchor += "。等效表述也接受。"
        delta = self.inspect(full)
        self.assertEqual(self.asked[-1], ["q2"])
        self.assertEqual(
            delta["public"]["verification"]["reused"], ["q1", "q3", "q4", "q5"]
        )
        same = self.inspect(delta)
        self.assertEqual(len(self.asked), 2)
        probe = same["checks"]["result"]["probe"]
        sample = self.doc.questions[1].sample
        self.assertEqual(sample.count(probe["before"]), 1)
        self.assertNotEqual(sample, probe["before"])
        contrast = compact.probe_for(self.doc, probe)
        self.assertEqual(
            contrast["mistake"], sample.replace(probe["before"], probe["mistake"])
        )
        self.assertFalse(incremental.needs_contrast_refresh(same))
        for key in ("input_hash", "output_hash", "delivery", "model"):
            forged = deepcopy(delta)
            forged["checks"]["batches"][0]["receipt"][key] = "changed"
            with self.assertRaises(ValueError):
                incremental.verify(self.inputs, self.doc, forged)
        self.doc.first += "范围改变。"
        self.inspect(same)
        self.assertEqual(len(self.asked[-1]), 5)

    def test_dependency_and_source_changes_invalidate(self):
        self.doc.questions[2].body += "沿用上一问的输入。"
        full = self.inspect()
        self.doc.questions[1].sample += "按同一方式作答。"
        self.inspect(full)
        self.assertEqual(len(self.asked[-1]), 5)
        self.inputs.files = {**FILES, "more.py": "pass"}
        with self.assertRaises(ValueError):
            incremental.verify(self.inputs, self.doc, full)

    def test_only_actual_material_may_be_a_blocker(self):
        packet = incremental.grid(self.inputs, self.doc, self.behavior, "image")
        issue = dict(
            question=2,
            category="fact",
            severity="major",
            description="错例",
            quote="完全不存在",
            evidence="与实测第二步结果冲突",
            suggestion="修复",
        )
        row = dict(checked=list(range(1, 6)), issues=[issue])
        with self.assertRaises(ValueError):
            incremental.parse(self.doc, packet, row)
        issue["quote"] = self.doc.questions[1].body
        self.assertEqual(incremental.parse(self.doc, packet, row)["verdict"], "需核实")

    def test_merge_and_explicit_allocation(self):
        old = [
            dict(key="a", points=8, anchor="甲", refs=["s"]),
            dict(key="b", points=12, anchor="乙", refs=["s"]),
        ]
        p = dict(mark_changes=dict(a=dict(anchor="丙")))
        prompts.merge_marks(old, p)
        self.assertEqual(p["marks"], [{**old[0], "anchor": "丙"}, old[1]])
        for changes in (
            {"c": {"points": 1}},
            {"a": {"points": 2}},
            {"a": {"key": "b"}},
            {"a": {"points": True}},
        ):
            with self.assertRaises(ValueError):
                prompts.merge_marks(old, dict(mark_changes=changes))

    def test_json_object_order_is_not_execution_order(self):
        files = {
            "long_module.py": "def foo():\n    return 1\n",
            "z.py": "def bar():\n    return 2\n",
        }

        def index(paths):
            visits = [dict(step=2, lines={p: [2] for p in paths})]
            behavior = dict(results=dict(checks=[dict(key="sample", visits=visits)]))
            return compact.execution_index(files, behavior, canonical=True)

        self.assertEqual(index(files), index(reversed(files)))
        self.assertEqual(len(index(files)["sample"]["2"]), 2)

    def test_environment_hypothesis_cannot_require_a_decision(self):
        packet = incremental.grid(self.inputs, self.doc, self.behavior, "image")
        issue = dict(
            question=2,
            category="fact",
            severity="decision",
            description="运行条件",
            quote=self.doc.questions[1].body,
            evidence="假设还有未知安装依赖",
            suggestion="询问考官",
        )
        with self.assertRaisesRegex(ValueError, "decision"):
            incremental.parse(
                self.doc, packet, dict(checked=list(range(1, 6)), issues=[issue])
            )

    def test_bare_probe_and_fallback(self):
        code = "from maths import inc\nprint(inc(2))"
        case = examples.cases(self.data, FILES, 1, code, designing=True)[0]
        self.assertFalse(hasattr(case, "expected"))
        for invalid in ("import os\nprint(os.getcwd())", "print(3)"):
            with self.assertRaises(ValueError):
                examples.cases(self.data, FILES, 1, invalid, designing=True)
        with self.assertRaises(ValueError):
            examples.cases(self.data, FILES, 1, code)
        self.inputs.files = {"large.py": "x" * 40000}
        prompt = prompts.header("独立审核员")
        self.assertEqual(delivery.prepare(self.inputs, "final", prompt), (prompt, None))
