"""Sanitized regressions. No provider calls or examiner data."""

import json
import unittest
from copy import deepcopy
from unittest.mock import Mock, patch

from app.authoring import agent, dialogue, prompts, revisions
from app.authoring.corrections import Parts, question_parts
from app.authoring.jobs import Rejected
from app.exam_flow.types import digest
from app.grading.python_scenarios import Scenario

FILES = {"example.py": "def size(x):\n    return len(x)\n"}
TOOLS = [
    ["skill", agent.opencode.NAME],
    ["read", "source.json"],
    ["read", "repository/example.py"],
    *[
        ["read", f".agents/skills/{agent.opencode.NAME}/{p}"]
        for p in agent.KIT_FILES[1:4]
    ],
]


def trace(row, tools=None):
    return {
        "scope": "private",
        "session": "reader",
        "tools": tools if tools is not None else TOOLS,
        "result": json.dumps(row, ensure_ascii=False),
    }


def entry(i):
    return dict(
        evidence=dict(path="example.py", start=1, end=2),
        basis="返回列表长度",
        outputs=[dict(value=i)],
    )


class ResponseTests(unittest.TestCase):
    def test_bad_escapes_are_literal_only_in_known_review_prose(self):
        raw = r'{"q1":{"basis":"匹配 \d+","m2":"跳过 \s*","issues":{"m1":"缺少 \w"},"verdict":"需修订"}}'
        review = prompts.parse(raw, reviewing=True)
        self.assertEqual(review["q1"]["basis"], r"匹配 \d+")
        self.assertEqual(review["q1"]["m2"], r"跳过 \s*")
        self.assertEqual(review["q1"]["verdict"], "需修订")
        self.assertEqual(prompts.parse(raw[:-1], reviewing=True), review)
        with self.assertRaises(ValueError):
            prompts.parse(raw)
        for bad in [
            r'{"q1":{"basis":"\d","basis":"另一说法"}}',
            r'{"q1":{"verdict":"\s"}}',
            r'{"q1":{"r1":"\s"}}',
            r'{"q1":{"evidence":{"path":"\p"}}}',
            r'{"q1":{"outputs":[{"value":{"m1":"\s"}}]}}',
            r'{"q1":{"quote":"\d"}}',
            r'{"q1":{"\d":"编号"}}',
            r'{"q1":{"basis":"\ue000\d"}}',
            r'{"q1":{"basis":"\d 未闭合}}',
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                prompts.parse(bad, reviewing=True)

    def test_long_quote_is_checked_before_preview_and_never_extends_a_range(self):
        text = "\n".join(f"value_{i} = {i}" for i in range(81))
        files = {"a.py": text}
        span = "\n".join(text.splitlines()[1:52])
        for endpoints in ({}, dict(start=2, end=52)):
            ref = prompts.Quote(path="a.py", quote=span, **endpoints).locate(files)
            self.assertEqual((ref.start, ref.end), (2, 52))
            self.assertEqual(ref.verify(files), span)
            self.assertEqual(ref.quote, span[:300].strip())
            with self.assertRaises(ValueError):
                prompts.Quote(path="a.py", quote=span + "zzz", **endpoints).locate(
                    files
                )
        with self.assertRaises(ValueError):
            prompts.Quote(path="a.py", quote=span, start=2, end=51).locate(files)
        with self.assertRaises(ValueError):
            prompts.Quote(path="a.py", quote=text).locate(files)

    def test_discussion_explains_failed_recheck_instead_of_the_old_approval(self):
        from unittest.mock import patch

        draft = Mock(
            status="draft", revision=7, digest="this", task_id="task", item_key="q1"
        )
        db = Mock()
        last = db.scalar.return_value
        last.configure_mock(
            status="failed",
            revision=7,
            digest="this",
            action="validate",
            step="explanation",
            error_code="MATERIALS",
            checkpoint={"feedback": "复核第三问"},
        )
        with (
            patch.object(dialogue, "history", return_value=[]),
            patch.object(dialogue.records, "proof_for") as proof,
        ):
            info = dialogue.context(db, draft)
            self.assertIsNone(info["evidence"])
            self.assertEqual(info["interruption"]["feedback"], "复核第三问")
            proof.assert_not_called()
            last.digest = "old"
            self.assertIsNone(dialogue.context(db, draft)["interruption"])

    def setUp(self):
        self.checks = [
            Scenario(
                key=f"k{i}",
                name="不应向核验者泄露",
                steps=[dict(target="example.size", args=[list(range(i))])],
                expected=[{"value": i}],
            )
            for i in range(1, 8)
        ]
        self.rows = {f"case{i}": entry(i) for i in range(1, 8)}
        self.agent = agent.Agent(
            Mock(),
            None,
            agent.Inputs(
                {"scope": {"repository": "test", "version": "unit"}}, FILES, {}, {}, {}
            ),
        )
        self.prompt = prompts.predict_prompt(self.checks)

    def ask(self, *traces):
        self.agent.turn = Mock(side_effect=traces)
        return self.agent.ask(
            "blind",
            "blind",
            self.prompt,
            lambda v: prompts.blind_results(self.checks, FILES, v),
            lambda v: {r["citation"]["path"] for r in v.values()},
        )

    def test_long_valid_evidence_is_preserved_without_rewriting_or_truncation(self):
        for longest, over in [(865, 7), (375, 4), (368, 5)]:
            rows = deepcopy(self.rows)
            for i in range(1, over + 1):
                rows[f"case{i}"]["basis"] = "核" * (longest - i) + "验"
            actual, receipt = self.ask(trace(rows))
            self.assertEqual(len(actual["k1"]["basis"]), longest)
            self.assertEqual(actual["k1"]["basis"], rows["case1"]["basis"])
            self.assertEqual(receipt["output_hash"], digest(actual))
            self.assertEqual(self.agent.turn.call_count, 1)
        self.assertIn("1600", self.prompt)
        self.assertNotIn("不应向核验者泄露", self.prompt)

    def test_contradictory_explanation_is_scoped_and_a_doubt_is_final(self):
        checks = self.checks[:2]
        measured = {"k1": [dict(value=True)], "k2": [dict(value=2)]}
        predictions = {"k1": [dict(value=1)], "k2": [dict(value=3)]}
        prompt = prompts.reconcile_prompt(checks, predictions, measured)
        self.assertIn('"differences":[1]', prompt)
        self.assertNotIn("不应向核验者泄露", prompt)
        rows = {
            k: {**v, "basis": "数组内容与函数明确给出的行为相符", "verdict": "已解释"}
            for k, v in list(self.rows.items())[:2]
        }

        def validate(row):
            result = prompts.reconcile_results(checks, FILES, row)
            prompts.check_explanation(checks, result, measured)
            return result

        self.agent.turn = Mock(
            side_effect=[
                trace(rows),
                trace(
                    {"case1": {**rows["case1"], "verdict": "存疑", "outputs": []}}, []
                ),
            ]
        )
        result, _ = self.agent.ask("reconcile", "reconcile", prompt, validate)
        self.assertEqual(result["k1"]["verdict"], "存疑")
        self.assertEqual(result["k2"]["outputs"], measured["k2"])
        repair = self.agent.turn.call_args.args[2]
        self.assertIn("输出第 1 项", repair)
        self.assertIn("仅修正 case1", repair)
        self.assertNotIn("case2", repair)
        rows["case2"]["verdict"] = "存疑"
        self.agent.turn = Mock(side_effect=[trace(rows)])
        result, _ = self.agent.ask("reconcile", "reconcile", prompt, validate)
        self.assertEqual(self.agent.turn.call_count, 1)
        self.assertEqual(result["k2"]["verdict"], "存疑")

    def test_resolution_resume_binds_fresh_observations_and_both_readers(self):
        from app.authoring.validation import prior_resolution

        cases = self.checks[:1]
        measured = {"k1": [dict(value=1)]}
        prompt = prompts.reconcile_prompt(cases, {"k1": [dict(value=2)]}, measured)
        row = {
            **entry(1),
            "basis": "初次推演多计一项，实参列表只有一个元素",
            "verdict": "已解释",
        }
        findings = prompts.reconcile_results(cases, FILES, {"case1": row})
        receipt = dict(
            session_hash="second",
            input_hash=digest(prompt),
            output_hash=digest(findings),
            tools=TOOLS,
        )
        prior = dict(receipt=receipt, job="paused", image="image", findings=findings)
        blind = dict(session_hash="first", reused_from="paused")

        def lookup(data=prior, evidence=measured, reader=blind):
            return prior_resolution(
                cases, FILES, prompt, data, reader, "image", evidence
            )

        result, proof = lookup()
        self.assertEqual(result, findings)
        self.assertIsNone(
            prior_resolution(
                cases,
                FILES,
                prompt,
                prior,
                blind,
                "image",
                measured,
                model="deepseek-v4-pro",
            )
        )
        witness = {"k1": [{"step": 1, "lines": {"code.py": [4]}}]}
        with_evidence = prompts.reconcile_prompt(
            cases, {"k1": [dict(value=2)]}, measured, witness=witness
        )
        self.assertIn('"execution":' + prompts.json_text(witness["k1"]), with_evidence)
        self.assertIsNone(
            prior_resolution(
                cases, FILES, with_evidence, prior, blind, "image", measured
            )
        )
        self.assertEqual(proof["reused_from"], "paused")
        self.assertIsNone(lookup(evidence={"k1": [dict(value=False)]}))
        self.assertIsNone(lookup(reader={"session_hash": "first"}))
        for wrong in [
            {"job": "other"},
            {"image": "old"},
            {"receipt": {**receipt, "tools": []}},
            {"receipt": {**receipt, "input_hash": "different"}},
            {"receipt": {**receipt, "output_hash": "different"}},
            {"receipt": {**receipt, "session_hash": "first"}},
            {"findings": {"k1": {**findings["k1"], "verdict": "存疑"}}},
        ]:
            self.assertIsNone(lookup({**prior, **wrong}))

    def test_automatic_repair_reuses_only_verified_unchanged_preliminary_review(self):
        reviewer = self.agent
        reviewer.inputs.checkpoint["approved_brief"] = {"decision": {"id": "approved"}}
        reviewer.inputs.data["decision"] = dict(id="approved")
        result = dict(
            verdict="通过",
            conclusion="范围清楚",
            fields=["C1", "C2", "C4"],
            refs=["s"],
            issues=[],
        )
        receipt = dict(
            session_hash="reader",
            input_hash=digest("brief"),
            output_hash=digest(result),
            tools=TOOLS,
        )
        reviewer.inputs.data["preliminary"] = dict(
            **result, receipt=receipt, decision="approved"
        )
        reviewer.turn = Mock(side_effect=RuntimeError("fresh read"))

        def ask():
            return reviewer.ask(
                "preliminary",
                "preliminary",
                "brief",
                lambda row: prompts.review(
                    row, "repository_understanding", dict(s={}), "preliminary"
                ),
                lambda row: {"example.py"},
            )

        self.assertEqual(ask(), (result, receipt))
        reviewer.turn.assert_not_called()
        for name in ("input_hash", "output_hash", "tools", "session_hash"):
            reviewer.inputs.data["preliminary"]["receipt"] = {**receipt, name: ""}
            with self.assertRaisesRegex(RuntimeError, "fresh read"):
                ask()

    def test_only_bad_cases_replaced_and_whole_contract_checked(self):
        bad = deepcopy(self.rows)
        del bad["case2"]
        bad["case4"]["evidence"]["end"] = 3
        bad["case5"]["basis"] = "核" * 1601
        bad["case7"]["outputs"] = [{"raised": None}]
        patch = {k: self.rows[k] for k in ("case2", "case4", "case5", "case7")}
        result, receipt = self.ask(trace(bad), trace(patch, []))
        note = self.agent.turn.call_args.args[2]
        for key in patch:
            self.assertIn(key, note)
        self.assertNotIn("case1", note)
        self.assertEqual(len(result), 7)
        self.assertEqual(receipt["input_hash"], digest(self.prompt))
        self.assertEqual(receipt["tools"], TOOLS)
        self.assertEqual(result["k1"]["outputs"], [{"value": 1}])
        with self.assertRaises(Rejected):
            self.ask(trace(bad), trace(self.rows, []), trace(self.rows, []))

    def test_repairs_cannot_change_neighboring_material(self):
        old = {
            "questions": [{"title": "A", "checks": [1]}, {"title": "B", "checks": []}]
        }
        required = question_parts({2: "required"}, field="checks")
        fixed = required.apply(old, {"q2": [2]})
        self.assertEqual(fixed["questions"][0], old["questions"][0])
        self.assertEqual(fixed["questions"][1], dict(title="B", checks=[2]))
        self.assertFalse(old["questions"][1]["checks"])
        with self.assertRaises(ValueError):
            required.apply(old, {"q2": [2], "q1": [3]})
        self.assertIsInstance(required, Parts)

    def test_format_and_tool_gaps_are_requested_together_without_an_extra_round(self):
        def validate(row):
            if "verdict" not in row:
                raise ValueError("缺少 verdict")
            return row

        bad = trace({"issues": {"m1": "需要核实"}}, TOOLS[2:])
        fixed = {"verdict": "需修订", "issues": {"m1": "需要核实"}}
        for extra in (TOOLS[:2], TOOLS[:1], TOOLS[1:2], []):
            self.agent.turn = Mock(side_effect=[bad, trace(fixed, extra)])

            def ask():
                return self.agent.ask("audit4", "audit4", "review", validate)

            if len(extra) == 2:
                result, receipt = ask()
                self.assertEqual(result, fixed)
                self.assertCountEqual(receipt["tools"], TOOLS)
            else:
                with self.assertRaises(Rejected):
                    ask()
            self.assertEqual(self.agent.turn.call_count, 2)
            repair = self.agent.turn.call_args
            self.assertIn("verdict", repair.args[2])
            self.assertIn("skill 加载 " + agent.opencode.NAME, repair.args[2])
            self.assertIn("/job/source.json", repair.args[2])
            self.assertFalse(repair.kwargs.get("format_only"))
        with self.assertRaises(ValueError):
            agent.require_tools(
                [["skill", agent.opencode.NAME], *TOOLS[1:2], *TOOLS[3:]], iter(())
            )

    def test_read_repair_requires_real_tools_and_cannot_replace_answers(self):
        missing = trace(self.rows, TOOLS[:2])
        result, _ = self.ask(missing, trace({"read_complete": True}, TOOLS[2:]))
        self.assertEqual(len(result), 7)
        with self.assertRaises(Rejected):
            self.ask(
                missing,
                trace({"read_complete": True}, []),
                trace({"read_complete": True}, []),
            )

    def test_only_disjoint_numbered_records_are_accepted_as_lines(self):
        for kwargs in ({}, {"reconciliation": True}, {"reviewing": True}):
            self.assertEqual(
                prompts.parse('{"case2":{"x":false}}\n{"case1":{"x":1}}', **kwargs),
                {"case1": {"x": 1}, "case2": {"x": False}},
            )
            for extra in (
                '{"case1":{}}',
                '{"q2":{}}',
                "{}",
                '{"case3":{},"case2":{}}',
                "text",
                '{"case2":NaN}',
            ):
                with self.assertRaises(ValueError):
                    prompts.parse('{"case1":{}}\n' + extra, **kwargs)

    def test_only_the_outer_delimiter_of_complete_review_records_is_recoverable(self):
        row = {
            "q1": {"verdict": "一致"},
            "q2": {"verdict": "需修订", "issues": {"o1": "不同"}},
        }
        raw = json.dumps(row, ensure_ascii=False)
        self.assertEqual(prompts.parse(raw[:-1], reviewing=True), row)
        for invalid in (
            raw[:-2],
            raw[:-5],
            raw[:-1] + ",",
            raw + "尾注",
            "前言" + raw,
            '{"q1":{},"q1":{}',
            '{"q1":{},"other":{}',
            '{"verdict":"通过","issues":{}',
            '{"probe":{}',
            '{"q1":"text","q2":{}',
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                prompts.parse(invalid, reviewing=True)
        with self.assertRaises(ValueError):
            prompts.parse(raw[:-1])

    def test_reparse_never_discards_negative_or_disagreeing_reports(self):
        from app.authoring.opencode import MODEL
        from app.authoring.validation import prior_resolution

        cases = self.checks[:2]
        measured = {"k1": [dict(value=1)], "k2": [dict(value=2)]}
        row = {
            **entry(1),
            "basis": "实际运行的输出与源码调用完全一致",
            "verdict": "已解释",
        }

        def lines(change):
            return (
                json.dumps({"case1": {**row, **change}})
                + "\n"
                + json.dumps({"case2": {**row, "outputs": measured["k2"]}})
            )

        trace = dict(
            model=MODEL,
            role="reconcile",
            session="s",
            scope="a",
            request=digest("prompt"),
            tools=TOOLS,
            result=lines({}),
        )

        def read(change):
            prior = {
                "job": "job",
                "image": "i",
                "transcripts": [{**trace, **change}, trace],
            }
            return prior_resolution(
                cases,
                FILES,
                "prompt",
                prior,
                {"session_hash": "blind", "reused_from": "job"},
                "i",
                measured,
            )

        self.assertIn("reparsed", read({})[1])
        for change in (
            dict(model="other"),
            dict(session="other"),
            dict(request="invalid"),
            dict(tools=[]),
            dict(result=lines({"outputs": [dict(value=0)]})),
            dict(result=lines({"verdict": "存疑", "outputs": []})),
        ):
            self.assertIsNone(read(change))

    def test_duplicate_nonfinite_invalid_json_and_malformed_exceptions_rejected(self):
        literal = '{"body":"上行\n\t下行"}'
        self.assertEqual(prompts.parse(literal), {"body": "上行\n\t下行"})
        self.assertEqual(
            json.loads(prompts.json_text(prompts.parse(literal))),
            prompts.parse(literal),
        )
        with self.assertRaises(ValueError):
            prompts.parse('{"body":"\x01"}')
        for raw in (
            '{"a":{"same":1,"same":2}}',
            '{"x":NaN}',
            '{"x":1e500}',
            '{"x":"\\uDEAD"}',
            "{}{}",
        ):
            with self.assertRaises(ValueError):
                prompts.parse(raw)
        for invalid in (
            {"raised": 1},
            {"raised": "exception!"},
            {"value": 1, "raised": "Exception"},
            {},
        ):
            with self.assertRaisesRegex(Parts, "case2"):
                prompts.blind_results(
                    self.checks,
                    FILES,
                    {**self.rows, "case2": {**entry(2), "outputs": [invalid]}},
                )


class EvidenceTests(unittest.TestCase):
    def test_resume_uses_only_the_same_immutable_image_payload_and_permissions(self):
        from docker.errors import ImageNotFound

        from app.authoring import images

        image, base = ("sha256:" + c * 64 for c in "ab")
        engine = Mock()
        engine.images.get.return_value.id = image
        pin = images.image_binding(image, base, FILES, [])
        for token, runtime, content, edits in (
            (None, base, FILES, []),
            ({**pin, "image": base}, base, FILES, []),
            (pin, image, FILES, []),
            (pin, base, {"example.py": "new"}, []),
            (pin, base, FILES, ["example.py"]),
        ):
            self.assertIsNone(
                images.resumed_image(engine, token, runtime, content, edits)
            )
        engine.images.get.assert_not_called()
        self.assertEqual(images.resumed_image(engine, pin, base, FILES, []), image)
        engine.images.get.return_value.id = base
        with self.assertRaises(ValueError):
            images.resumed_image(engine, pin, base, FILES, [])
        engine.images.get.side_effect = ImageNotFound("pruned")
        self.assertIsNone(images.resumed_image(engine, pin, base, FILES, []))

    def setUp(self):
        from test_authoring_compiler import FILES as SOURCE
        from test_authoring_compiler import example

        from app.authoring.draft import Draft

        self.files = SOURCE
        raw = example()
        for i, q in enumerate(raw["questions"], 1):
            q["sample"] = f"计算得到 {i}"
            q["checks"] = [
                dict(
                    key=f"v{i}",
                    name="测试",
                    steps=[dict(target="maths.inc", args=[i])],
                    expected=[dict(value=i if i in (2, 4) else i + 1)],
                )
            ]
        self.doc = Draft.model_validate(raw)
        self.report = {
            "status": "completed",
            "checks": [
                dict(
                    key=q.checks[0].key,
                    plan=digest(q.checks[0].model_dump()),
                    actual=[dict(value=i + 1)],
                    matches=i not in (2, 4),
                )
                for i, q in enumerate(self.doc.questions, 1)
            ],
        }
        self.repeat = dict(status="completed", checks=self.report["checks"][1::2])
        self.data = {
            "kind": self.doc.kind,
            "decision": {"require_checks": True},
            "document": self.doc.model_dump(mode="json"),
            "variants": {},
        }

    def test_reject_before_paying_for_blind_read_and_recheck_every_mismatch(self):
        from unittest.mock import patch

        from app.authoring import validation

        reader = Mock()
        with (
            patch.object(
                validation.verification,
                "observations",
                side_effect=[self.report, self.repeat],
            ) as observe,
            self.assertRaises(Rejected) as result,
        ):
            validation.verify_behavior(reader, Mock(draft=self.doc), self.files)
        self.assertEqual(result.exception.code, "DISAGREEMENT")
        self.assertIn("第 2 问", result.exception.feedback)
        self.assertIn("第 4 问", result.exception.feedback)
        self.assertNotIn("独立推演", result.exception.feedback)
        reader.ask.assert_not_called()
        self.assertEqual([c.key for c in observe.call_args.args[0]], ["v2", "v4"])
        reader.lease.save.assert_any_call(before_blind=True)
        changed = deepcopy(self.repeat)
        changed["checks"][0]["actual"] = [dict(value=0)]
        with (
            patch.object(
                validation.verification,
                "observations",
                side_effect=[self.report, changed],
            ),
            self.assertRaises(Rejected) as result,
        ):
            validation.verify_behavior(reader, Mock(draft=self.doc), self.files)
        self.assertEqual(result.exception.code, "UNSTABLE_CHECK")
        reader.ask.assert_not_called()

    def test_disjoint_repairs_preserve_every_other_question(self):
        from app.authoring import verification

        issues = verification.revision_issues(
            self.doc, self.report, None, before_blind=True
        )
        self.assertEqual([i["question"] for i in issues], [2, 4])
        updates = {
            f"q{i}": dict(
                reference=f"加一得 {i+1}",
                sample=f"我算出 {i+1}",
                marks=self.data["document"]["questions"][i - 1]["marks"],
                use_observed=True,
            )
            for i in (2, 4)
        }

        def apply(changes):
            return prompts.measured_patches(
                self.data, self.files, [2, 4], deepcopy(changes), issues
            )[0]

        for wrong in (
            {"q2": updates["q2"]},
            {**updates, "q3": updates["q2"]},
            {**updates, "q4": {}},
            {**updates, "q4": {**updates["q4"], "title": "旁改"}},
        ):
            with self.assertRaises(ValueError):
                apply(wrong)
        result = apply(updates)
        for i, q in enumerate(result["questions"], 1):
            if i in (2, 4):
                self.assertEqual(q["checks"][0]["expected"], [{"value": i + 1}])
            else:
                self.assertEqual(q, self.data["document"]["questions"][i - 1])
        self.assertEqual(self.data["document"], self.doc.model_dump(mode="json"))
        with self.assertRaises(ValueError):
            verification.compare_independent(
                [q.checks[0] for q in self.doc.questions], self.report, None
            )

    def test_targeted_change_updates_index_and_uses_only_new_scoped_citations(self):
        old = self.data["document"]["questions"][1]
        marks = deepcopy(old["marks"])
        marks[0]["refs"] = ["r_new"]
        patch = dict(
            title="新场景",
            marks=marks,
            sources=dict(r_new=dict(path="maths.py", start=1, end=1)),
        )
        doc, _ = prompts.material(self.data, self.files, {}, 2, deepcopy(patch))
        self.assertIn("新场景", doc["fields"]["U2"]["value"])
        self.assertIn("r_new", doc["sources"])
        self.assertEqual(doc["questions"][2:], self.data["document"]["questions"][2:])
        for source in (
            self.data["document"]["sources"],
            {"r_ignored": patch["sources"]["r_new"]},
        ):
            with self.assertRaises(ValueError):
                prompts.material(
                    self.data, self.files, {}, 2, dict(title="测试", sources=source)
                )

    def test_explicit_single_question_cannot_turn_into_whole_draft_edit(self):
        doc = self.data["document"]
        change = dict(answer="建议", refs=["src"], change="调整")
        for text in (
            "只改第 2 问",
            "仅调整第二问",
            "单独更新 Q2",
            "第 2 问只调评分点",
            "只修改第 2 小问",
        ):
            for value in (None, 1):
                with self.assertRaisesRegex(ValueError, "限定"):
                    dialogue.validate({**change, "question": value}, doc, text)
            self.assertEqual(
                dialogue.validate({**change, "question": 2}, doc, text)["question"], 2
            )
        self.assertIsNone(dialogue.explicit_target("第 1 问和第 2 问"))
        self.assertIsNone(dialogue.explicit_target("仅改第三问，还是只改第 1 问？"))
        self.assertIsNone(dialogue.explicit_target("不只改第三问，还要改第一问"))
        self.assertIsNone(dialogue.explicit_target("只修改第 2 问和第 3 问"))
        self.assertIsNone(dialogue.explicit_target("只改第二问、第四问的标题"))

    def test_marks_only_preserves_examples_public_material_and_sample(self):
        from app.authoring import constraints, examples

        for text in (
            "只调整第 2 问的评分规则",
            "第二问只调评分点",
            "仅修改分值",
            "单独更新 Q2 的评分点",
        ):
            self.assertTrue(constraints.marks_only(text), text)
        self.assertFalse(
            constraints.marks_only("只改第二问，换个计价场景，也要修改评分点")
        )
        self.data["decision"].update(marks_only=True, question=2)
        self.data["proposal"] = {"outline": ["题"] * 5}
        self.assertEqual(examples.targets(self.data, dict(question=2)), [])
        before = self.data["document"]["questions"][1]
        revised = deepcopy(before["marks"])
        revised[0]["anchor"] = "说明计算的具体结果"
        doc, _ = prompts.material(self.data, self.files, {}, 2, {"marks": revised})
        self.assertEqual(doc["questions"][1], {**before, "marks": revised})
        for unexpected in (
            {"title": "另一个场景"},
            {"sample": "更换作答"},
            {"body": "新题面"},
        ):
            with self.assertRaisesRegex(ValueError, "本次只改评分点"):
                prompts.material(
                    self.data, self.files, {}, 2, {"marks": revised, **unexpected}
                )
        with self.assertRaisesRegex(ValueError, "本次只改评分点"):
            revisions.apply(self.data, self.files, {"q2": {"body": "新题面"}}, 2)

    def test_prediction_reuse_requires_the_exact_approved_grading_parent(self):
        prior = dict(self.data, skill="kit", scope={"files": ["maths.py"]})
        approved = deepcopy(prior)
        approved["decision"].update(marks_only=True, question=2)
        changed = deepcopy(approved)
        changed["document"]["questions"][1]["marks"][0]["anchor"] = "给出更新后的结论"
        self.assertTrue(agent.same_grading_inputs(prior, approved, changed))
        for mutation in (
            "body",
            "expected",
            "question",
            "source",
            "sibling",
            "permission",
            "skill",
        ):
            value = deepcopy(changed)
            questions = value["document"]["questions"]
            if mutation == "body":
                questions[1]["body"] = "另一情形"
            elif mutation == "expected":
                questions[1]["checks"][0]["expected"] = [dict(value=7)]
            elif mutation == "question":
                value["decision"]["question"] = 3
            elif mutation == "source":
                value["scope"]["files"].append("secret.py")
            elif mutation == "sibling":
                questions[0]["reference"] = "偷换解释"
            elif mutation == "permission":
                value["decision"]["marks_only"] = False
            else:
                value["skill"] = "other"
            with self.subTest(mutation=mutation):
                self.assertFalse(agent.same_grading_inputs(prior, approved, value))
        approved["document"]["title"] = "另一个版本"
        self.assertFalse(agent.same_grading_inputs(prior, approved, changed))

    def test_weight_allocation_keeps_the_existing_grading_contract(self):
        from app.authoring import constraints

        decision = self.data["decision"]
        decision.update(
            marks_only=True,
            question=2,
            amend=True,
            text="仅调整第 2 问的分值。理由 12 分，结果 8 分。",
        )
        self.assertTrue(constraints.weights_only(decision["text"]))
        self.assertTrue(constraints.weights_only("第二问只调权重"))
        self.assertFalse(constraints.weights_only("只修改第 2 问的评分标准"))
        self.assertFalse(constraints.weights_only("不只调整分值，还要改题面"))
        self.assertFalse(constraints.weights_only("只调第 3 问的分值和判分方式"))
        old = self.data["document"]["questions"][1]
        old["marks"][0].update(points=10, anchor="能写出计算结果")
        old["marks"].append(
            {**old["marks"][0], "key": "why", "anchor": "说明为什么递增"}
        )
        change = dict(weights=dict(why=12, result=8))
        doc, _ = prompts.material(self.data, self.files, {}, 2, change)
        expected = {
            **old,
            "marks": [
                {**old["marks"][0], "points": 8},
                {**old["marks"][1], "points": 12},
            ],
        }
        self.assertEqual(doc["questions"][1], expected)
        automatic, _ = revisions.apply(self.data, self.files, {"q2": change}, 2)
        self.assertEqual(automatic, doc)
        rewritten = deepcopy(expected["marks"])
        rewritten[1]["anchor"] = "另加一个额外要求"
        for proposal in [
            dict(weights=dict(why=12)),
            dict(weights=dict(why=12, other=8)),
            dict(weights=dict(why=19, result=True)),
            dict(weights=dict(why=12, result=9)),
            dict(weights=dict(why=8, result=12), reference="静默改答案"),
            dict(marks=rewritten),
            dict(marks=list(reversed(expected["marks"]))),
        ]:
            with self.subTest(proposal=proposal), self.assertRaises(ValueError):
                prompts.material(self.data, self.files, {}, 2, proposal)
        with self.assertRaises(ValueError):
            revisions.apply(self.data, self.files, {"q2": dict(marks=rewritten)}, 2)
        with self.assertRaises(ValueError):
            prompts.material(self.data, self.files, {}, 3, change)

    def test_editorial_patches_preserve_checked_examples_and_unchanged_siblings(self):
        data = self.data
        data.update(scope={"revision": 1}, skill="kit")
        original = deepcopy(data)
        self.assertTrue(
            revisions.applicable(data, {"verdict": "需核实"}, dict(cycle=2))
        )
        for state in [
            dict(cycle=1),
            dict(cycle=2, revision_issues=["other"]),
            dict(cycle=3, questions=[2]),
        ]:
            self.assertFalse(revisions.applicable(data, {"verdict": "需核实"}, state))
        changes = dict(
            sources={"r_add": dict(path="maths.py", start=2, end=2)},
            q2=dict(refs={"result": ["r_add"]}),
            q5=dict(reference="修订结论"),
        )
        result, variants = revisions.apply(data, self.files, changes, None)
        self.assertEqual(original, data)
        self.assertEqual(variants, {})
        questions = result["questions"]
        self.assertEqual(questions[1]["marks"][0]["refs"], ["r_add"])
        self.assertEqual(questions[4]["reference"], "修订结论")
        for index in (0, 2, 3):
            self.assertEqual(questions[index], data["document"]["questions"][index])
        revised = {**data, "document": result}
        self.assertTrue(agent.same_prediction_inputs(data, revised))
        for field in ("skill", "scope", "decision", "kind"):
            self.assertFalse(
                agent.same_prediction_inputs(data, {**revised, field: "different"})
            )
        result["questions"][0]["checks"][0]["expected"] = [dict(value=9)]
        self.assertFalse(agent.same_prediction_inputs(data, revised))
        for bad in (
            changes,
            {"first": "越界"},
            {"sources": changes["sources"]},
            {"q2": {"checks": []}},
            {"q2": {"refs": {"invalid": ["src"]}}},
            {"q2": {"examples": []}},
            {"q2": {"marks": [{"points": 20}]}},
            {"sources": {"src": {}}},
        ):
            with self.assertRaises(ValueError):
                revisions.apply(data, self.files, bad, 2)
        with self.assertRaises(ValueError):
            revisions.apply(data, self.files, {"fields": {"C1": {}}}, None)

    def test_promoted_outline_replaces_only_derived_summary_in_new_whole_edit(self):
        data = dict(
            self.data,
            proposal=dict(
                title="理解组合输入",
                summary="排除组合输入",
                static={"2": "静态"},
                outline=["入口", "组合输入", "限制", "回退", "边界"],
            ),
        )
        c2 = data["document"]["fields"]["C2"]
        c2.update(value="仓库理解 · 排除组合输入", source="考官", refs=[])
        doc = revisions.editable_document(data, None)
        self.assertIn("组合输入", doc["fields"]["C2"]["value"])
        self.assertNotIn("排除", doc["fields"]["C2"]["value"])
        self.assertEqual(c2["value"], "仓库理解 · 排除组合输入")
        self.assertEqual(revisions.editable_document(data, 1), data["document"])
        self.assertIsNone(
            prompts.verified_summary(dict(data, adjustment=dict(summary="只读写入")))
        )
        c2["value"] = "自己改过的说明"
        self.assertEqual(revisions.editable_document(data, None), data["document"])

    def test_review_requires_each_number_and_honors_retained_scope(self):
        data = self.data
        review = {
            "verdict": "需核实",
            "issues": ["第 1 问和第 2 问的依据需要核对", "第 3 问请给出确切结论"],
        }
        ctx = dict(
            data,
            scope=dict(
                repository="demo",
                version="one",
                files=list(self.files),
                writable=[],
                reference=None,
            ),
            proposal=dict(summary="逐问阅读代码", sources=data["document"]["sources"]),
            goal="理解代码",
            conversation=[],
        )
        prompt = revisions.request(ctx, review, None)
        self.assertIn('"required_updates":{"q1":[],"q2":[],"q3":[]}', prompt)
        self.assertIn('"operations":', prompt)
        self.assertIn("steps", data["document"]["questions"][0]["checks"][0])
        doubtful = {
            "verdict": "需核实",
            "issues": ["第 1 问，\x60q$\x60 也会匹配 \x60map\x60"],
        }
        warned = revisions.request(ctx, doubtful, None)
        self.assertIn('"review_cautions":[{"issue":1', warned)
        self.assertIn(doubtful["issues"][0], warned)
        self.assertIn('"required_updates":{"q1":[]}', warned)
        row = {"q2": {"reference": "更新第二问结论"}}
        with self.assertRaises(Parts) as failure:
            revisions.reviewed_patch(data, self.files, row, None, review)
        issue = failure.exception
        self.assertEqual(set(issue.paths), {"q1", "q3"})
        keep = {
            "keep": {
                "basis": "第一问依据给出了精确的输入与值，核实源码无误",
                "refs": ["src"],
            }
        }
        completed = issue.apply(
            row, {"q1": keep, "q3": {"reference": "更新第三问结论"}}
        )
        doc, _, response = revisions.reviewed_patch(
            data, self.files, completed, None, review
        )
        self.assertEqual(response["retained"], {"q1": keep["keep"]})
        self.assertEqual(response["issues"], review["issues"])
        self.assertEqual(doc["questions"][0], data["document"]["questions"][0])
        self.assertEqual(doc["questions"][1]["reference"], "更新第二问结论")
        self.assertEqual(doc["questions"][2]["reference"], "更新第三问结论")
        self.assertEqual(
            set(revisions.review_targets(data["document"], review, 2)), {"q2"}
        )
        with patch.object(
            prompts, "delivery_conflicts", return_value={"q2": "评分冲突"}
        ):
            targets = revisions.review_targets(
                data["document"], {"conflicts": {"q2": "说明冲突", "q3": "其他"}}, 2
            )
            self.assertEqual(targets, {"q2": ["说明冲突", "评分冲突"]})
        with self.assertRaises(Parts):
            revisions.reviewed_patch(
                data,
                self.files,
                {**completed, "q1": {"keep": {"basis": "太短", "refs": []}}},
                None,
                review,
            )
        self.assertTrue(
            revisions.applicable(data, review, dict(cycle=1, continue_review=True))
        )
        data["document"]["questions"][0][
            "body"
        ] = "请在当前终端实际运行以下操作，提供截图"
        with self.assertRaises(Parts) as denied:
            revisions.reviewed_patch(data, self.files, completed, None, review)
        self.assertEqual(set(denied.exception.paths), {"q1"})
        self.assertIn("无终端", str(denied.exception))

    def test_review_may_replace_an_input_only_with_its_own_answer_and_valid_checks(
        self,
    ):
        patch = dict(
            body="计算 inc(42)",
            sample="43",
            reference="结果为43",
            marks=self.data["document"]["questions"][2]["marks"],
            examples=[dict(name="加一", lines=["maths.inc(42) == 43"])],
        )
        result, _ = revisions.apply(self.data, self.files, dict(q3=patch), 3)
        actual = result["questions"][2]["checks"][0]
        self.assertEqual(actual["expected"], [dict(value=43)])
        self.assertEqual(actual["key"], "v3")
        patch["examples"][0]["lines"] = ["eval('42') == 42"]
        with self.assertRaises(Parts):
            revisions.apply(self.data, self.files, dict(q3=patch), 3)

    def test_report_all_independent_editorial_errors_in_one_response(self):
        old = self.data["document"]["questions"][3]
        marks = deepcopy(old["marks"])
        marks[0]["points"] = 0
        packet = dict(
            sources=dict(
                rx=dict(path="maths.py", start=1, end=3, quote="not a source line")
            ),
            q3=dict(checks=[dict(operations="print(1)")]),
            q4=dict(marks=marks),
        )
        with self.assertRaises(Parts) as raised:
            revisions.apply(self.data, self.files, packet, None)
        self.assertEqual(set(raised.exception.paths), {"sources", "q3", "q4"})
        self.assertIn("正整数", str(raised.exception))
        self.assertIn("examples", str(raised.exception))

    def test_superseded_inputs_get_only_the_missing_operations_not_new_prose(self):
        self.data["goal"] = "每问最多一个输入。"
        old = self.data["document"]["questions"][2]
        check = old["checks"][0]
        check["steps"].append(dict(target="maths.inc", args=[5]))
        check["expected"].append(dict(value=6))
        feedback = dict(issues=["第 3 问超出输入上限"], conflicts={"q3": "有多余输入"})
        patch = dict(
            q3=dict(
                body="计算 inc(3)",
                sample="4",
                reference="加一得到4",
                marks=old["marks"],
            )
        )
        with self.assertRaises(Parts) as raised:
            revisions.reviewed_patch(self.data, self.files, patch, 3, feedback)
        repair = raised.exception
        self.assertEqual(repair.paths, {"q3": ("q3", "examples")})
        with self.assertRaises(ValueError):
            repair.apply(patch, dict(q2=[]))
        actions = [dict(call="maths.inc(3)", expect=4)]
        bad = repair.apply(
            patch, dict(q3=actions + [dict(call="maths.inc(5)", expect=6)])
        )
        with self.assertRaises(ValueError):
            revisions.reviewed_patch(self.data, self.files, bad, 3, feedback)
        fixed = repair.apply(patch, dict(q3=actions))
        doc, _, _ = revisions.reviewed_patch(self.data, self.files, fixed, 3, feedback)
        self.assertEqual(doc["questions"][2]["body"], patch["q3"]["body"])
        self.assertEqual(doc["questions"][2]["checks"][0]["expected"], [dict(value=4)])
        self.assertEqual(len(check["steps"]), 2)

    def test_repair_keeps_previous_fields_but_revalidates_every_change(self):
        feedback = dict(issues=["第 2 问需改题干和试答"])
        patch = {
            "q2": {
                "body": "请比较两份输入",
                "sample": "\x60Foo\x60 中 \x60F\x60 后面不是小写字母",
            }
        }
        with self.assertRaises(Parts) as raised:
            revisions.reviewed_patch(self.data, self.files, patch, 2, feedback)
        repair = raised.exception
        supplement = repair.apply(patch, {"q2": {"sample": "首字母后面是小写字母。"}})
        doc, _, _ = revisions.reviewed_patch(
            self.data, self.files, supplement, 2, feedback
        )
        self.assertEqual(doc["questions"][1]["body"], patch["q2"]["body"])
        self.assertNotEqual(doc["questions"][1]["sample"], patch["q2"]["sample"])
        with self.assertRaises(ValueError):
            repair.apply(patch, {"q1": {"sample": "越界"}})
        changed = repair.apply(patch, {"q2": {"examples": [{"name": "新输入"}]}})
        self.assertNotIn("body", changed["q2"])
        with self.assertRaises(Parts):
            revisions.reviewed_patch(self.data, self.files, changed, 2, feedback)

    def test_new_citation_names_cannot_count_as_substantive_revisions(self):
        current = self.data["document"]
        same = deepcopy(current["sources"]["src"])
        duplicate = dict(sources=dict(r_old=same), q2=dict(refs={"result": ["r_old"]}))
        unchanged = deepcopy(self.data)
        with self.assertRaisesRegex(ValueError, "没有变更|没有实质变更"):
            revisions.reviewed_patch(
                self.data,
                self.files,
                duplicate,
                2,
                dict(issues=["第 2 问缺少计算所依据的语句"]),
            )
        other = dict(path="maths.py", start=2, end=2)
        patch = dict(
            sources=dict(r_old=same, r_new=other, r_copy=other),
            q2=dict(
                refs={"result": ["src", "r_old", "r_new", "r_copy"]},
                reference="修订后的说明",
            ),
        )
        result, _ = revisions.apply(self.data, self.files, patch, 2)
        self.assertEqual(self.data, unchanged)
        self.assertEqual(result["questions"][1]["marks"][0]["refs"], ["src", "r_copy"])
        self.assertEqual(set(result["sources"]), {"src", "r_copy"})
        self.assertEqual(result["questions"][0], current["questions"][0])
        with self.assertRaisesRegex(ValueError, "新增源码范围"):
            revisions.apply(
                self.data,
                self.files,
                dict(sources=duplicate["sources"], q2=dict(reference="新说明")),
                2,
            )
        invalid = deepcopy(patch)
        invalid["sources"]["r_copy"] = {**other, "quote": "not present"}
        with self.assertRaises(Parts):
            revisions.apply(self.data, self.files, invalid, 2)

    def test_echoed_operations_and_citation_alias_preserve_exact_meaning(self):
        original = self.data["document"]["questions"][1]
        echo = revisions.displayed_checks(self.doc.questions[1])
        patch = dict(
            sources={"extra1": dict(path="maths.py", start=2, end=2)},
            q2=dict(refs={"result": ["extra1"]}, checks=echo),
        )
        keep = deepcopy(patch)
        doc, _ = revisions.apply(self.data, self.files, patch, 2)
        self.assertEqual(doc["questions"][1]["checks"], original["checks"])
        self.assertEqual(doc["questions"][1]["marks"][0]["refs"], ["r_extra1"])
        self.assertEqual(doc["sources"]["r_extra1"]["start"], 2)
        self.assertEqual(patch, keep)
        for replacement in (
            dict(expected=[dict(value=True)]),
            dict(operations="改写调用"),
        ):
            changed = deepcopy(patch)
            changed["q2"]["checks"][0].update(replacement)
            with self.assertRaises(Parts):
                revisions.apply(self.data, self.files, changed, 2)
        for conflict in ("src", "r_extra1"):
            changed = deepcopy(patch)
            changed["sources"][conflict] = changed["sources"]["extra1"]
            with self.assertRaises(ValueError):
                revisions.apply(self.data, self.files, changed, 2)
        changed = deepcopy(patch)
        changed["q2"]["refs"]["result"].append("r_extra1")
        with self.assertRaises(ValueError):
            revisions.apply(self.data, self.files, changed, 2)

    def test_preserved_checks_cannot_silently_drop_a_listed_input_and_answer(self):
        old = dict(
            checks=[
                dict(
                    steps=[dict(target="a.fn", args=[v]) for v in ("Blue", "Red")],
                    expected=[{"value": "blue"}, {"value": "red"}],
                )
            ],
            body="比较 \x60Blue\x60、\x60Red\x60",
            reference="\x60blue\x60 和 \x60red\x60",
        )
        new = dict(body="只比较 \x60Blue\x60", reference="\x60blue\x60")
        self.assertIn("Red", revisions.missing_literals(old, new))
        self.assertIn("red", revisions.missing_literals(old, new))
        self.assertIsNone(
            revisions.missing_literals(
                old, dict(body="Blue 和 Red", reference="blue 和 red")
            )
        )

    def test_setup_and_encoding_failures_are_not_application_exceptions(self):
        from app.grading import python_scenarios as scenarios

        namespace = {}
        exec(scenarios.OBSERVE, namespace)
        observe = namespace["observe"]
        ref = {"$ref": "d"}
        self.assertEqual(
            observe(
                [
                    dict(target="dict", store="d"),
                    dict(target="setitem", args=[ref, "x", 3]),
                    dict(target="getitem", args=[ref, "x"]),
                    dict(target="delitem", args=[ref, "x"]),
                    dict(target="getitem", args=[ref, "x"]),
                    dict(target="len", args=[ref]),
                ]
            ),
            {
                "observations": [
                    {"value": None},
                    {"value": 3},
                    {"value": None},
                    {"raised": "KeyError"},
                    {"value": 0},
                ]
            },
        )
        self.assertEqual(
            observe([dict(target="missing_module.work")]),
            {"setup_error": "ModuleNotFoundError"},
        )
        self.assertEqual(
            observe([dict(target="dict", store="d"), dict(target="$d.keys")]),
            {"setup_error": "UnserializableValue"},
        )

    def test_each_observation_has_a_separate_guest_and_a_checked_response(self):
        from unittest.mock import patch

        from app.authoring import verification

        checks = [q.checks[0] for q in self.doc.questions]

        def run(*args, runner, **kwargs):
            ch = Mock()
            ch.call.return_value = {"observations": [{"value": 3}]}
            return runner(ch)

        with patch.object(verification.datasette, "evaluate", side_effect=run) as fake:
            report = verification.observations(checks, self.files, "image", "url")
            self.assertEqual(len(report["checks"]), 5)
            self.assertEqual(fake.call_count, 5)
        with (
            patch.object(
                verification.datasette,
                "evaluate",
                return_value={"setup_error": "KeyError"},
            ),
            self.assertRaises(verification.InvalidCheck),
        ):
            verification.observations(checks, self.files, "image", "url")
        with (
            patch.object(
                verification.datasette,
                "evaluate",
                return_value={"status": "infrastructure_failed"},
            ),
            self.assertRaises(ValueError) as failed,
        ):
            verification.observations(checks, self.files, "image", "url")
        self.assertNotIsInstance(failed.exception, verification.InvalidCheck)
