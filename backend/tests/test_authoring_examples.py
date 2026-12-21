"""Local doubles for pre-draft contracts, distinct from an actual runsc trial."""

import unittest
from copy import deepcopy
from unittest.mock import Mock, patch

from app.authoring import agent, constraints, examples, prompts, verification
from app.authoring.corrections import Parts
from app.authoring.opencode import RunError
from app.exam_flow.types import digest


class PreparedTests(unittest.TestCase):
    def test_public_probe_semantics_do_not_hint_at_a_hidden_exception(self):
        program = "from items import item\nprint(item({}))\nprint(item({'key': 1}))"
        original = "请写出两次结果。\n```python\n" + program + "\n```"
        for outcome in ({"raised": "KeyError"}, {"value": 0}):
            checks = [{"python": program, "expected": [outcome, {"value": 1}]}]
            part = dict(body=original)
            examples.describe_observations(part, checks)
            examples.describe_observations(part, checks)
            self.assertEqual(
                part["body"], examples.OBSERVATION_NOTE + "\n\n" + original
            )
            for body in (original.replace("1", "7"), "只讨论源码", "```py\nitem(\n```"):
                part = dict(body=body)
                examples.describe_observations(part, checks)
                self.assertEqual(part["body"], body)

    def setUp(self):
        files = {"items.py": "def item(x): return x['key']"}
        scope = dict(
            repository="repo",
            files=list(files),
            version="v",
            writable=[],
            reference=None,
        )
        data = dict(
            goal="理解",
            kind="repository_understanding",
            scope=scope,
            document=None,
            conversation=[],
            proposal=dict(
                sources=dict(s1=dict(path="items.py")), outline=list("甲乙丙丁戊")
            ),
            decision=dict(check_questions=[1, 2]),
        )
        self.agent = agent.Agent(Mock(), Mock(), agent.Inputs(data, files, {}, {}, {}))
        self.agent.cfg.base = "base"
        self.agent.cfg.sandbox.images.get.return_value.id = "image"
        self.row = dict(
            q1=dict(
                name="读取",
                steps=[
                    dict(target="dict", args=[dict(key=4)], store="obj"),
                    dict(
                        target="items.item",
                        args=[{"$ref": "obj"}],
                        expect=dict(value=4),
                    ),
                ],
            ),
            q2=dict(
                name="读取",
                steps=[
                    dict(target="items.item", args=[dict(key=9)], expect=dict(value=4))
                ],
            ),
        )
        self.data = data

    def prepare(self, rows, values):
        def ask(step, role, prompt, validate, refs):
            self.assertIn('"q2"', prompt)
            result = validate(deepcopy(rows))
            self.assertEqual(refs(result), {"items.py"})
            return result, dict(output_hash=digest(result), session_hash="examples")

        def run(group, *args, **kwargs):
            case = group[0]
            actual = next(seq)
            return dict(
                status="completed",
                checks=[
                    dict(
                        key=case.key,
                        plan=digest(case.model_dump()),
                        actual=actual,
                        matches=case.expected == actual,
                    )
                ],
            )

        seq = iter(values)
        with (
            patch.object(self.agent, "ask", side_effect=ask),
            patch.object(examples.images, "create_image", return_value="image"),
            patch.object(verification, "observations", side_effect=run),
        ):
            return examples.prepare(self.agent, [1, 2])

    def test_reverting_inspected_program_restores_its_own_line_map(self):
        from app.authoring import native

        self.data["probe_protocol"] = "python-v2"

        def measure(case, *args, trace, **kwargs):
            trace[case.key] = [dict(line=len(case.python.splitlines()), steps=[2])]
            return native.PythonCase.model_validate(
                {**case.model_dump(), "expected": [dict(value=1)]}
            )

        def ask(step, role, prompt, validate, refs):
            first = dict(q1=dict(python="import items\nprint(items.item({'key':1}))"))
            validate(first)
            validate(
                dict(q1=dict(python="import items\na=items.item({'key':1})\nprint(a)"))
            )
            result = validate(first)
            return result, dict(output_hash=digest(result), session_hash="examples")

        with (
            patch.object(self.agent, "ask", side_effect=ask),
            patch.object(examples.images, "create_image", return_value="image"),
            patch.object(verification, "measure_probe", side_effect=measure) as run,
        ):
            prepared = examples.prepare(self.agent, [1])
        self.assertEqual(run.call_count, 2)
        self.assertEqual(prepared["origins"]["q1_case1"][0]["line"], 2)

    def test_isolation_and_precise_reference_diagnostics(self):
        self.assertEqual(examples.targets(self.data, {}), [1, 2])
        self.assertEqual(examples.targets(self.data, dict(question=2)), [2])
        self.assertEqual(examples.targets(self.data, dict(question=3)), [])
        self.assertEqual(examples.targets(self.data, dict(cycle=2)), [])
        row = deepcopy(self.row)
        row["q2"]["steps"][0]["args"] = [{"$ref": "obj"}]
        with self.assertRaisesRegex(Parts, r"q2.*第 1 步.*\$ref obj.*未定义") as issue:
            self.prepare(row, [[dict(value=4)]])
        self.assertEqual(list(issue.exception.paths), ["q2"])
        with self.assertRaises(Parts):
            self.prepare({"q1": self.row["q1"]}, [[dict(value=4)]])
        with self.assertRaises(ValueError):
            self.prepare({**self.row, "q3": {}}, [])

    def test_conflicting_literal_requires_the_affected_answer_set_only(self):
        row = deepcopy(self.row)
        row["q2"]["steps"][0]["expect"] = {"value": "OldOutput"}
        prepared = self.prepare(
            row, [[dict(value=x)] for x in (4, "newOutput", "newOutput")]
        )
        prompt = prompts.draft_prompt(self.data, None, prepared=prepared)
        self.assertNotIn("OldOutput", prompt)
        self.assertIn("newOutput", prompt)
        draft = dict(
            questions=[
                {"title": "保留"},
                {
                    "reference": "newOutput 是输入。结果为 OldOutput。",
                    "sample": "结果是 OldOutput",
                    "marks": [{"anchor": "说明是 newOutputs"}],
                },
            ]
        )
        with self.assertRaises(Parts) as problem:
            examples.attach(deepcopy(draft), prepared, None)
        patch = {
            "accept_measured": ["q2_case1"],
            "q2_reference": "结果是 newOutput，不能写成 OldOutput",
            "q2_sample": "结果为 newOutput",
            "q2_marks": [{"anchor": "说明 newOutput 的来源"}],
        }
        self.assertEqual(set(problem.exception.paths), set(patch))
        with self.assertRaises(ValueError):
            problem.exception.apply(draft, {**patch, "q1": {}})
        edited = problem.exception.apply(draft, patch)
        examples.attach(edited, prepared, None)
        self.assertEqual(edited["questions"][0]["title"], "保留")
        self.assertEqual(
            edited["questions"][1]["checks"][0]["expected"], [{"value": "newOutput"}]
        )
        self.assertEqual(
            prepared["cases"]["q2"][0]["expected"], [{"value": "OldOutput"}]
        )
        for question in edited["questions"]:
            question.pop("checks")
        edited["questions"][1]["marks"] = [{"anchor": "得出 OldOutput"}]
        edited["accept_measured"] = ["q2_case1"]
        with self.assertRaisesRegex(Parts, "q2_marks"):
            examples.attach(edited, prepared, None)

    def test_repeat_and_author_acknowledgement_do_not_certify_a_draft(self):
        seq = [[dict(value=x)] for x in (4, 9, 9)]
        prepared = self.prepare(self.row, seq)
        self.data["decision"]["require_checks"] = True
        prompt = prompts.draft_prompt(self.data, None, prepared=prepared)
        self.assertIn("本轮不得返回 checks", prompt)
        self.assertNotIn("每问必须有针对该问的非空 checks", prompt)
        self.assertEqual(prepared["repeat"], {"q2_case1": seq[1]})
        self.assertNotIn("planned", examples.packet(prepared)["q2"][0])
        self.assertIn('"accept_measured":["q2_case1"]', prompt)
        self.assertEqual(examples.packet(prepared)["q2"][0]["rechecked"], [1])
        self.assertEqual(
            examples.packet(prepared)["q2"][0]["measured"], [dict(value=9)]
        )
        for accept in ([], ["q1_case1"], ["q2_case1", "q2_case1"], [1, "q2_case1"]):
            with self.assertRaises(Parts) as caught:
                examples.attach(
                    dict(questions=[{}, {}], accept_measured=accept), prepared, None
                )
            self.assertEqual(list(caught.exception.paths), ["accept_measured"])
        draft = dict(questions=[{}, {}], accept_measured=["q2_case1"])
        examples.attach(draft, prepared, None)
        self.assertEqual(
            draft["questions"][1]["checks"][0]["expected"], [dict(value=9)]
        )
        self.assertEqual(prepared["cases"]["q2"][0]["expected"], [dict(value=4)])
        doc = Mock(
            questions=[
                Mock(checks=[examples.scenario(r["checks"][0])])
                for r in draft["questions"]
            ]
        )
        self.assertTrue(examples.matches(prepared, doc, self.agent))
        doc.questions[0].checks[0].expected = [dict(value=2)]
        self.assertFalse(examples.matches(prepared, doc, self.agent))
        with self.assertRaises(RunError):
            self.prepare(self.row, [[dict(value=x)] for x in (4, 9, 10)])

    def test_single_question_envelope_is_lossless_and_does_not_expand_scope(self):
        q = dict(title="替换")
        for row in (q, {"q3": q}, {"questions": [q]}):
            self.assertEqual(prompts.question_patch(row, 3), q)
        for row in (
            {"q2": q},
            {"questions": [q, q]},
            {"questions": [q], "title": "整题"},
        ):
            self.assertIs(prompts.question_patch(row, 3), row)
        self.data["document"] = {"sources": {"r1": {"path": "notice.txt"}}}
        manifest = prompts.read_manifest(self.data, previous=True)
        self.assertIn("/job/repository/notice.txt", manifest)
        self.assertIn("/job/repository/items.py", manifest)
        self.assertNotIn("notice.txt", prompts.read_manifest(self.data))

    def test_paired_calls_keep_literal_values_separate_from_expressions(self):
        files = {"items.py": "def item(x): return x['key']"}

        def parse(lines):
            return examples.cases(self.data, files, 1, dict(name="商品", lines=lines))[
                0
            ]

        expected = dict(valid=True, items=["a'b", False, None], escaped="1\\2")
        case = parse(
            [
                "cfg = {'key': 3}",
                ["items.item(cfg)", 3],
                ["items.item({'key': 'abc'})", expected],
            ]
        )
        self.assertEqual(case.expected, [dict(value=3), dict(value=expected)])
        self.assertEqual(case.steps[1].args, [{"$ref": "cfg"}])
        self.assertEqual(
            parse([["items.item({'key': 4})", 4]]),
            parse(["items.item({'key': 4}) == 4"]),
        )
        for bad in (
            ["a = items.item(2)", 2],
            ["items.item(2) == 2", True],
            ["items.item(2)"],
            ["unknown", 1],
            ["os.system('echo')", 1],
            ["items.item(2)", {"$ref": "x"}],
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse([bad])

    def test_misgrouped_questions_are_split_before_any_probe(self):
        with self.assertRaisesRegex(Parts, "多问不能合到一个编号下") as exc:
            self.prepare({"q1": list(self.row.values())}, [])
        self.assertEqual(set(exc.exception.paths), {"q1", "q2"})
        self.agent.lease.step.assert_not_called()
        replacement = exc.exception.apply({"q1": list(self.row.values())}, self.row)
        self.assertEqual(replacement, self.row)
        self.assertIn("顶层并列写出 q1、q2", examples.request(self.data, [1, 2]))

    def test_partial_example_patch_accumulates_without_overwriting_saved_rows(self):
        error = examples.ExampleParts(
            {"q2": "缺少", "q3": "缺少"}, {"q2": ("q2",), "q3": ("q3",)}
        )
        previous = {"q1": self.row["q1"]}
        partial = error.apply(previous, {"q2": self.row["q2"]})
        self.assertEqual(partial, self.row)
        self.assertEqual(set(previous), {"q1"})
        self.assertIn("一次交齐全部编号", error.instruction())
        self.assertIn('"q3"', error.instruction())
        self.assertNotIn('"q1"', error.instruction())
        for wrong in ({"q1": []}, {"q4": []}, {}):
            with self.assertRaises(ValueError):
                error.apply(previous, wrong)

    def test_unambiguous_operation_arrays_preserve_each_prediction(self):
        operations = [
            {"call": "{'key': 3}", "let": "box"},
            {"call": "items.item(box)", "expect": 7},
        ]

        def parse(row):
            return examples.cases(self.data, self.agent.inputs.files, 1, row)

        self.assertEqual(parse(operations), parse({"steps": operations}))
        self.assertEqual(parse(operations), parse({"lines": operations}))
        self.assertEqual(parse(operations)[0].expected, [{"value": 7}])
        for invalid in (
            {"steps": operations, "expected": [3]},
            [*operations, self.row["q1"]],
        ):
            with self.assertRaises(ValueError):
                parse(invalid)

    def test_resume_only_requests_missing_examples_and_reprobes_saved_operations(self):
        with self.assertRaises(Parts) as failure:
            self.prepare({"q1": self.row["q1"]}, [[{"value": 4}]])
        self.assertIn("python", failure.exception.instruction())
        self.assertIn("expected", failure.exception.instruction())
        saved = self.agent.lease.save.call_args.kwargs["partial_examples"]
        self.assertEqual(set(saved["rows"]), {"q1"})
        self.agent.inputs.checkpoint["prior_partial_examples"] = saved
        with self.assertRaisesRegex(ValueError, "仅提交指定编号"):
            self.prepare(self.row, [])
        prepared = self.prepare(
            {"q2": self.row["q2"]},
            [[{"value": 5}], [{"value": 5}], [{"value": 9}], [{"value": 9}]],
        )
        self.assertEqual(prepared["actual"]["q1_case1"], [{"value": 5}])
        self.assertEqual(prepared["cases"]["q1"][0]["expected"], [{"value": 4}])
        self.data["goal"] = "改变考点"
        with self.assertRaisesRegex(Parts, "缺少本问"):
            self.prepare({"q2": self.row["q2"]}, [[{"value": 4}]])

    def test_disappearing_contrast_is_returned_to_the_designer_before_drafting(self):
        row = deepcopy(self.row)
        row["q2"] = dict(
            name="对照",
            lines=[
                "items.item({'key': 8}) == 8",
                "items.item({'key': 8}) == 7",
            ],
        )
        first = [dict(value=4)]
        same = [dict(value=8), dict(value=8)]
        with self.assertRaisesRegex(Parts, "预判不同，实测却相同") as exc:
            self.prepare(row, [first, same, same])
        self.assertEqual(exc.exception.paths, {"q2": ("q2",)})
        rejected = self.agent.lease.save.call_args.kwargs["disproved_example"]
        self.assertEqual(rejected["actual"], rejected["repeat"])
        self.assertEqual(rejected["cases"][0]["expected"][1], dict(value=7))
        row["q2"]["lines"][1] = "items.item({'key': 7}) == 7"
        fixed = self.prepare(row, [first, [dict(value=8), dict(value=7)]])
        self.assertEqual(fixed["repeat"], {})

    def test_scoped_edit_keeps_verbatim_limits_and_rejects_a_different_input(self):
        plan = self.data["proposal"]
        plan.update(summary="目标", suggestion="原建议")
        message = "只改这一问，用四条订单组成的列表。结论 6 分，原因 14 分。"
        self.data["decision"].update(
            amend=True, question=2, text=message, suggestion="三四条"
        )
        self.assertEqual(
            prompts.scoped_adjustment(self.data)["outline"],
            ["甲", message, "丙", "丁", "戊"],
        )
        rules = prompts.context(self.data)["exact_requirements"]
        self.assertEqual(rules["mark_points"], [6, 14])
        self.assertEqual(rules["input_list_length"], 4)
        self.assertEqual(rules["original"], message)

        def parse(values):
            return examples.cases(
                self.data,
                self.agent.inputs.files,
                2,
                dict(
                    name="查询",
                    lines=[
                        f"data = {{'key': {values}}}",
                        "result = items.item(data)",
                        f"result == {values}",
                    ],
                ),
            )

        with self.assertRaisesRegex(ValueError, "长度为 4"):
            parse([5, 6, 7])
        cases = parse([5, 6, 7, 8])
        self.assertEqual(list(constraints.input_sizes(cases)), [4])
        edited = Mock(
            checks=cases,
            marks=[Mock(points=14), Mock(points=6)],
            body="```python\ninput = [5,6]\n```",
        )
        doc = Mock(questions=[Mock(), edited])
        with self.assertRaisesRegex(ValueError, "题面示例"):
            constraints.check_document(self.data, doc)
        edited.body = "```python\ninput = [5,6,7,8]\n```"
        constraints.check_document(self.data, doc)
        edited.marks = [Mock(points=10), Mock(points=10)]
        with self.assertRaisesRegex(ValueError, "评分点"):
            constraints.check_document(self.data, doc)

    def test_directives_limit_distinct_inputs_across_operations_before_execution(self):
        self.data["conversation"] = [
            dict(role="examiner", text="每问最多两种输入。"),
            dict(role="agent", text="每问最多五种输入。"),
            dict(role="examiner", text="第二问至多 3 种输入。", question=2),
        ]
        observations = [
            {"call": f"items.item('{v}')", "expect": 1} for v in ["sun", "moon", "star"]
        ]
        self.assertEqual(
            prompts.context(self.data)["max_distinct_inputs"],
            dict(q1=2, q2=3, q3=2, q4=2, q5=2),
        )
        with self.assertRaisesRegex(ValueError, "第 1 问.*至多 2"):
            examples.cases(self.data, self.agent.inputs.files, 1, observations)
        allowed = examples.cases(self.data, self.agent.inputs.files, 2, observations)
        # Splitting a design into scenarios cannot evade the cap; a manually
        # edited draft must also satisfy it before verification and admission.
        with self.assertRaisesRegex(ValueError, "至多 2"):
            constraints.check_document(
                self.data, Mock(questions=[Mock(checks=allowed)])
            )
        repeated = [
            observations[0],
            observations[1],
            dict(call="items.item('sun', mode=2)", expect=2),
        ]
        examples.cases(self.data, self.agent.inputs.files, 1, repeated)
        with self.assertRaisesRegex(ValueError, "至多 2"):
            constraints.check_examples(
                self.data,
                1,
                [
                    *examples.cases(
                        self.data, self.agent.inputs.files, 1, observations[:2]
                    ),
                    *examples.cases(
                        self.data, self.agent.inputs.files, 1, observations[2:]
                    ),
                ],
            )

    def test_explicit_caps_ignore_suggestions_and_yield_to_changed_instructions(self):
        for goal in (
            "每问最多两个输出",
            "每问最多三种输入？",
            "建议每问最多两种写法",
            "每问最多两种输入，最后一问除外",
            "每问最多两个输入文件",
            "第 1 问至少两种写法",
            "业务共两种输入",
        ):
            self.assertEqual(
                constraints.input_limits(dict(self.data, goal=goal)), {}, goal
            )
        self.data["goal"] = "每个小问最多 2 种写法。"
        self.data["conversation"] = [
            dict(role="examiner", question=2, text="不限输入数量"),
            dict(role="examiner", question=5, text="每问最多三种输入"),
            dict(role="examiner", text="每问最多一种输入", acknowledgement=True),
        ]
        self.assertEqual(constraints.input_limits(self.data), {1: 2, 3: 2, 4: 2, 5: 3})
        self.data["decision"].update(amend=True, question=3, text="取消输入数量限制")
        self.assertNotIn(3, constraints.input_limits(self.data))
        self.assertEqual(
            constraints.input_limits(dict(self.data, kind="code_review")), {}
        )

    def test_ambiguous_numbers_are_left_to_independent_review(self):
        self.assertIsNone(prompts.scoped_adjustment(self.data))
        for text in [
            "给一个列表用来读第 2 项",
            "至少两个对象组成的数组",
            "两个或三个值组成的列表",
            "长度为2的列表，长度为3的列表",
            "阅读五分钟，得分 20 分",
        ]:
            self.data["decision"].update(amend=True, question=2, text=text)
            self.assertEqual(constraints.for_question(self.data, 2), {}, text)
        self.assertEqual(constraints.lengths("长度为 12 的数组"), {12})
        self.assertEqual(constraints.lengths("列表中只有两行"), {2})
        self.assertEqual(list(constraints.code_sizes("```py\n# no lists\n[```")), [])

    def test_human_constraints_replace_old_question_suggestions(self):
        self.data["conversation"] = [
            dict(role="examiner", text="第一问只读值。第二问聚焦写入；其余不变")
        ]
        rendered = prompts.adjustment_prompt(self.data)
        self.assertIn("第一问只读值", rendered)
        self.assertNotIn('"甲"', rendered)
        self.assertIn('"丙"', rendered)
        self.assertEqual(self.data["proposal"]["outline"], list("甲乙丙丁戊"))

    def test_relative_change_keeps_original_operation_until_a_new_plan(self):
        data = self.data
        data["proposal"]["id"] = "approved"
        topics = ["从包裹标签读取重量", "用索引查询寄件人", "丙", "丁", "戊"]
        data["amendment_outline"] = topics
        text = "保留这五问。第一问补充零重量的输入。"
        data["conversation"] = [
            dict(
                role="examiner",
                text=text,
                proposal_id="approved",
                previous_topics=topics,
            )
        ]
        self.assertIn(topics[0], prompts.adjustment_prompt(data))
        data["adjustment"] = dict(outline=list("一二三四五"))
        first = examples.request(data, [1])
        self.assertIn(topics[0], first)
        self.assertNotIn(topics[1], first)
        self.assertIn(text, first)
        data.pop("amendment_outline")
        data["decision"]["question"] = 2
        self.assertNotIn("outline_before_change", prompts.adjustment_prompt(data))
        data["proposal"]["id"] = "replanned"
        self.assertEqual(constraints.amendment_basis(data), {})
        self.assertNotIn(topics[0], examples.request(data, [1]))

    def test_single_entry_can_resolve_an_old_placeholder_without_guessing(self):
        files = {"shop/__init__.py": "def total(x): return x"}
        row = dict(name="订单数量", lines=["module.total(3) == 3"])
        result = examples.cases(self.data, files, 1, row)
        self.assertEqual(result[0].steps[0].target, "shop.total")
        self.assertEqual(row["lines"], ["module.total(3) == 3"])
        for other in (
            {"shop.py": "def another(x): return x"},
            {**files, "alt.py": "def total(x): return x"},
        ):
            with self.assertRaisesRegex(ValueError, "实际定义"):
                examples.cases(self.data, other, 1, row)
        real = examples.cases(
            self.data, {**files, "module.py": "def total(x): return x"}, 1, row
        )
        self.assertEqual(real[0].steps[0].target, "module.total")
        with self.assertRaisesRegex(ValueError, "price 未赋值.*price_old"):
            examples.cases(
                self.data,
                files,
                1,
                dict(name="未赋值", lines=["price_old = shop.total(3)", "price == 3"]),
            )
        prompt = examples.request(self.data, [1])
        self.assertNotIn("module.", prompt)
        self.assertIn("唯一可用的仓库模块为 items", prompt)
        self.assertIn("Python 3.12", prompt)

    def test_verification_option_is_not_a_topic_edit_even_after_old_acknowledgement(
        self,
    ):
        data = self.data
        original = "核对 cart_total 对组合订单的返回结果"
        data["proposal"].update(static={"2": "只读推断"}, check_questions=[1, 3, 4, 5])
        data["proposal"]["outline"][1] = original
        data["decision"].update(require_checks=True, check_questions=[1, 3, 4, 5])
        msg = "请保留方案的考点，为原定静态审阅的第 2 问也设计可运行的例子，在固定源码上逐问实测。"
        data["conversation"] = [
            dict(role="agent", text="提议"),
            dict(role="examiner", text=msg),
            dict(role="reviewer", text="需要核实"),
            dict(role="examiner", text="采用当前建议", acknowledgement=True),
        ]
        data["adjustment"] = dict(outline=list("甲误丙丁戊"), summary="无关内容")
        saved = deepcopy(data)
        context = prompts.context(data)
        self.assertEqual(context["proposal"]["outline"][1], original)
        self.assertEqual(context["proposal"]["static"], {})
        self.assertEqual(context["decision"]["check_questions"], [1, 2, 3, 4, 5])
        for text in (
            prompts.adjustment_prompt(data),
            prompts.review_prompt(data, "preliminary"),
            examples.request(data, [2]),
            prompts.draft_prompt(data, None),
        ):
            self.assertIn(original, text)
            self.assertNotIn("无关内容", text)
        self.assertEqual(data, saved)
        files = {"shop.py": "def cart_total(x): return x\ndef lookup(x): return x"}
        with self.assertRaisesRegex(ValueError, "cart_total"):
            examples.cases(
                data, files, 2, dict(name="查询", lines=["shop.lookup(3) == 3"])
            )
        examples.cases(
            data, files, 2, dict(name="合并", lines=["shop.cart_total(3) == 3"])
        )
        data["conversation"][1]["text"] += "\n改成查商品即可"
        self.assertFalse(prompts.legacy_check_request(data))
        self.assertEqual(prompts.active_plan(data)["outline"][1], "误")
        self.assertIn(original, prompts.review_prompt(data, "preliminary"))
        examples.cases(data, files, 2, dict(name="查询", lines=["shop.lookup(3) == 3"]))

    def test_scoped_plan_review_distinguishes_old_material_from_the_delivery(self):
        data = self.data
        self.assertIn("第一阶段可以创建、编辑笔记", prompts.draft_prompt(data, None))
        data["document"] = dict(
            title="订单",
            questions=[dict(title=t, body="旧稿原始内容") for t in "甲乙丙丁戊"],
        )
        data["decision"].update(
            amend=True, question=2, text="只改第 2 问，改为采购场景"
        )
        raw = prompts.review_prompt(data, "preliminary", question=2)
        self.assertIn("previous_question_for_reference_only", raw)
        self.assertIn("旧稿原始内容", raw)
        data["decision"]["suggestion"] = "用两次采购替换原订单"
        saved = deepcopy(data)
        raw = prompts.review_prompt(data, "preliminary", question=2)
        for phrase in (
            "当前尚未改稿",
            "previous_outline",
            "用两次采购替换原订单",
            "只改第 2 问，改为采购场景",
        ):
            self.assertIn(phrase, raw)
        self.assertNotIn("旧稿原始内容", raw)
        self.assertEqual(data, saved)

    def test_scalar_inputs_must_each_be_exercised_even_for_equal_outputs(self):
        data = self.data
        files = {"text.py": "def normalize(x): return x.lower()"}
        one = dict(name="规范化", lines=[["text.normalize('NAME')", "name"]])
        topic = "给定两个来源的用户名，写出规范化后的结果。"
        data["proposal"]["outline"][0] = topic
        with self.assertRaisesRegex(ValueError, "2 个输入"):
            examples.cases(data, files, 1, one)
        both = dict(
            name="比较", lines=[*one["lines"], ["text.normalize('Name')", "name"]]
        )
        examples.cases(data, files, 1, both)
        examples.cases(
            data,
            files,
            1,
            dict(name="批量", lines=[["text.normalize(['A', 'B'])", ["a", "b"]]]),
        )
        for other in (
            "给定两个用户名，任选其一",
            "比较两个方法",
            "给定两个字符串，分隔后一起处理",
        ):
            data["proposal"]["outline"][0] = other
            examples.cases(data, files, 1, one)

    def test_coverage_guard_does_not_guess_an_entry_for_an_ambiguous_topic(self):
        files = {"shop.py": "def read_cart(x): pass\ndef write_cart(x): pass"}
        for title in (
            "不调用 read_cart",
            "分析 read_cart 内部实现",
            "调用 read_cart 或 write_cart",
            "比较 read_cart 与 write_cart 的结果",
            "验证常规订单结果",
        ):
            constraints.check_entry(1, title, files, [])
        constraints.check_entry(
            1, "查看 read_cart 结果", {**files, "other.py": files["shop.py"]}, []
        )

    def test_post_draft_corrections_use_live_body_instead_of_discarded_examples(self):
        data = self.data
        data["decision"].update(id="approved", review_changes=True)
        data["conversation"].append(dict(role="examiner", text="仅保留两次查库"))
        data["amendment_outline"] = ["按门店查库", *list("乙丙丁戊")]
        data["adjustment"] = dict(
            outline=["陈旧的第三次查库", *list("乙丙丁戊")], summary="陈旧的第三次查库"
        )
        data["document"] = dict(
            title="库存",
            questions=[dict(title=k, body="按门店查询两次") for k in "甲乙丙丁戊"],
        )
        before = deepcopy(data)
        for doubts in (None, ["核对操作次数"]):
            request = prompts.review_prompt(data, "preliminary", doubts=doubts)
            for expected in (
                "current_questions",
                "按门店查询两次",
                "仅保留两次查库",
                "按门店查库",
            ):
                self.assertIn(expected, request)
            self.assertNotIn("陈旧的第三次查库", request)
            self.assertNotIn("整题重写", request)
        self.assertEqual(data, before)

    def test_review_sees_what_changed_and_clarifies_the_examples(self):
        data = self.data
        data["decision"].update(id="approved", amend=True, text="只保留后一项")
        data["amendment_outline"] = ["扩容或插入", *list("乙丙丁戊")]
        data["adjustment"] = dict(outline=["错误地保留了扩容", *list("乙丙丁戊")])
        request = prompts.review_prompt(data, "preliminary")
        for text in (
            "扩容或插入",
            "错误地保留了扩容",
            "只保留后一项",
            "original_outline",
        ):
            self.assertIn(text, request)
        data["preliminary"] = dict(
            verdict="通过", decision="approved", conclusion="按原意保留插入"
        )
        self.assertIn("按原意保留插入", examples.request(data, [1]))
        data["preliminary"]["decision"] = "earlier"
        self.assertNotIn("按原意保留插入", examples.request(data, [1]))
        data["decision"]["question"] = 1
        self.assertNotIn("扩容或插入", prompts.review_prompt(data, "preliminary"))

    def test_repair_only_the_missing_or_invalid_source_table(self):
        data = self.data
        data["scope"]["selected_hash"] = "x"
        plan = dict(
            kind=data["kind"],
            title="读取",
            summary="读取参数",
            suggestion="查值",
            audience="初学者",
            difficulty="入门",
            outline=list("甲乙丙丁戊"),
        )
        sources = dict(s1=dict(path="items.py", start=1, end=1))
        files = self.agent.inputs.files
        for row in (
            plan,
            {**plan, "sources": {}},
            {**plan, "sources": {"s1": dict(path="missing", start=1, end=2)}},
        ):
            with self.subTest(row=row), self.assertRaises(Parts) as fault:
                prompts.plan(data, files, row, online=True)
            self.assertEqual(fault.exception.paths, {"sources": ("sources",)})
            with self.assertRaises(ValueError):
                fault.exception.apply(
                    row, dict(sources=sources, outline=list("甲乙丙丁戊"))
                )
            patched = fault.exception.apply(row, dict(sources=sources))
            proposal = prompts.plan(data, files, patched, online=True)
            self.assertEqual(proposal["outline"], plan["outline"])
            self.assertEqual(proposal["sources"]["s1"]["quote"], files["items.py"])
        with self.assertRaises(ValueError) as extra:
            prompts.plan(data, files, dict(**plan, bypass=True), online=True)
        self.assertNotIsInstance(extra.exception, Parts)

    def test_plan_repair_accepts_only_unambiguous_evidence(self):
        data = self.data
        data["scope"]["selected_hash"] = "x"
        files = {"lib.py": "first\nsecond\n"}
        first = dict(path="lib.py", start=1, end=1)
        fixed = dict(path="lib.py", start=2, end=2)
        row = dict(
            kind=data["kind"],
            title="阅读",
            summary="目标",
            suggestion="建议",
            audience="初学者",
            difficulty="入门",
            outline=list("甲乙丙丁戊"),
            sources={"a": first, "b": dict(fixed, end=3)},
        )
        with self.assertRaisesRegex(Parts, "全文件 2 行") as fault:
            prompts.plan(data, files, row, online=True)
        for correction in (
            {"b": fixed},
            {"a": first, "b": fixed},
            {"sources": {"b": fixed}},
        ):
            result = prompts.plan(
                data, files, fault.exception.apply(row, correction), online=True
            )
            self.assertEqual(result["sources"]["b"]["quote"], "second")
            self.assertEqual(result["sources"]["a"]["quote"], "first")
        for correction in (
            {"b": dict(fixed, end=3)},
            {"a": fixed, "b": fixed},
            {"b": fixed, "c": fixed},
            {"sources": {"b": fixed}, "outline": []},
            {"b": dict(fixed, quote="injected")},
            {"b": dict(fixed, path="unknown")},
        ):
            with self.subTest(correction=correction), self.assertRaises(ValueError):
                prompts.plan(
                    data, files, fault.exception.apply(row, correction), online=True
                )
        self.assertEqual(row["sources"]["b"]["end"], 3)

    def test_explicit_execution_cannot_turn_into_a_static_exception(self):
        text = "五问都请你在固定源码上跑一遍。"
        for message in (
            text,
            "每一问都需要真实的可执行验证用例",
            "全部小问都要实际执行",
            "逐问实测",
        ):
            self.assertTrue(constraints.all_checks_requested(message), message)
        for message in (
            "不要求逐问实测",
            "第五问实测",
            "只要求第 5 问实际运行",
            "每问都实测吗？",
            "每问可选实测",
            "能否逐问实测",
            "只实测第一问",
        ):
            self.assertFalse(constraints.all_checks_requested(message), message)
        self.assertFalse(constraints.all_checks_requested(text, "第 3 问改成静态分析"))
        data = self.data
        data["scope"]["selected_hash"] = "x"
        data["conversation"] = [{"role": "examiner", "text": text}]
        row = dict(
            kind=data["kind"],
            title="读取",
            summary="读取参数",
            suggestion="查值",
            audience="初学者",
            difficulty="入门",
            outline=list("甲乙丙丁戊"),
            sources={"s1": dict(path="items.py", start=1, end=1)},
            static={"3": "静态阅读即可"},
        )
        with self.assertRaises(Parts) as exc:
            prompts.plan(data, self.agent.inputs.files, row, online=True)
        self.assertEqual(set(exc.exception.paths), {"static", "outline"})
        patched = exc.exception.apply(row, dict(outline=list("甲乙新丁戊"), static={}))
        approved = prompts.plan(data, self.agent.inputs.files, patched, online=True)
        self.assertEqual(approved["check_questions"], [1, 2, 3, 4, 5])


class CallNotationTests(unittest.TestCase):
    def test_preserve_nested_references_and_measure_identity_without_object_ids(self):
        from app.grading import python_scenarios

        # Only audited platform code is executed here. No user source is imported.
        namespace = {}
        exec(python_scenarios.OBSERVE, namespace)
        lines = [
            "a = {'bins': [[1]]}",
            "b = {'same': [a['bins'][0]], 'copy': [[1]]}",
            {"call": "a['bins'][0] is b['same'][0]", "expect": True},
            {"call": "a['bins'][0] is b['copy'][0]", "expect": False},
            {"call": "a['bins'][0] is not b['copy'][0]", "expect": True},
        ]
        from app.authoring import call_notation

        steps = call_notation.lower(lines)
        expected = [s.pop("expect") for s in steps if "expect" in s]
        case = python_scenarios.Scenario(
            key="inventory", name="货架", steps=steps, expected=expected
        )
        case.check_modules({})
        result = namespace["observe"](steps)
        self.assertEqual(
            result,
            {"observations": [{"value": True}, {"value": False}, {"value": True}]},
        )
        self.assertEqual(result["observations"], case.expected)
        self.assertIn(" is not ", prompts.operations(case))
        self.assertNotIn("same_object(", prompts.operations(case))

    def test_identity_is_not_an_equality_or_an_arbitrary_expression(self):
        from app.authoring import call_notation

        for expr in (
            "x is y == True",
            "x is y is x",
            "x == y",
            "x is z",
            "x is thing()",
            "x is []",
            "x is y.secret",
            "x is y[fn()]",
            "{'a': [fn()]}",
            "{'a': [z[0]]}",
        ):
            with self.subTest(expr=expr), self.assertRaises(ValueError):
                call_notation.lower(
                    ["x = []", "y = []", {"call": expr, "expect": True}]
                )
        for expr, prediction in (("x is y", 1), ("same_object(x, [])", True)):
            with self.assertRaises(ValueError):
                examples.cases(
                    {"document": None},
                    {"shop.py": "# test"},
                    1,
                    dict(
                        name="无效",
                        lines=[
                            "x = shop.stock()",
                            "y = []",
                            {"call": expr, "expect": prediction},
                        ],
                    ),
                )

    def test_nested_transforms_are_explicit_bounded_and_observe_the_saved_value(self):
        def check(lines):
            return examples.cases(
                {"document": None},
                {"shop.py": "# fixture"},
                2,
                dict(name="往返", lines=lines),
            )[0]

        raw = ["path0 = 'NewItem'", "back = shop.read(shop.write(path0))"]
        scenario = check([*raw, "back == path0"])
        self.assertEqual(
            [s.target for s in scenario.steps],
            ["getitem", "shop.write", "shop.read", "getitem"],
        )
        self.assertEqual(scenario.steps[1].store, "path1")
        self.assertEqual(scenario.steps[2].args, [{"$ref": "path1"}])
        self.assertEqual(scenario.expected, [{"value": "NewItem"}])
        display = prompts.operations(scenario)
        self.assertIn("path0 = 'NewItem'", display)
        self.assertIn("back = shop.read(path1)", display)
        with self.assertRaisesRegex(ValueError, "同一变量"):
            check([*raw, "back == 'Newitem'", "back == path0"])
        with self.assertRaisesRegex(ValueError, "同一变量"):
            check(
                ["back = shop.read(shop.write('NewItem'))", "back == True", "back == 1"]
            )
        for line in (
            "back == back",
            "back == shop.read(path0)",
            "shop.read(missing.fn(path0)) == path0",
            "shop.read(shop._hidden(path0)) == path0",
            "shop.read(shop.prepare()) == path0",
            "shop.read(shop.combine(path0,1)) == path0",
            "raises(KeyError, shop.read(shop.write(path0)))",
            "shop.read(" * 32 + "path0" + ")" * 32 + " == path0",
        ):
            with self.subTest(line=line), self.assertRaises(ValueError):
                check([*raw, line])

    def test_lower_only_declarative_lines(self):
        from app.authoring import call_notation

        state = examples.cases(
            {"document": None},
            {"shop.py": "# test"},
            1,
            dict(name="原值", lines=["obj = shop.read()", "obj == {'v': 1}"]),
        )[0]
        self.assertEqual(state.steps[1].args, [[{"$ref": "obj"}], 0])
        self.assertIn("print(obj)", prompts.operations(state))

        steps = call_notation.lower(
            [
                "item = {'fee': 5, 'empty': None}",
                "new = shop.price(item, -4, inplace=False)",
                "item['fee'] == 5",
                "new['fee'] == -4",
                "box = shop.Box([True, 'x'])",
                "box.peek() == 'x'",
                "raises(KeyError, shop.price({}, 1))",
            ]
        )
        self.assertEqual(steps[1]["args"], [{"$ref": "item"}, -4])
        self.assertEqual(steps[1]["kwargs"], {"inplace": False})
        self.assertEqual(steps[-2]["target"], "$box.peek")
        self.assertEqual(steps[2]["target"], "getitem")
        self.assertEqual(steps[-1]["expect"], {"raised": "KeyError"})
        test = examples.cases(
            {"document": None},
            {"shop.py": "# test"},
            1,
            dict(
                name="场景",
                lines=["obj = shop.Box()", "x = obj.get()", "dict(x) == {'ok': True}"],
            ),
        )[0]
        self.assertEqual(test.expected, [dict(value=dict(ok=True))])
        self.assertEqual(test.steps[1].target, "$obj.get")

    def test_nested_reads_lower_to_explicit_bounded_intermediate_values(self):
        from app.authoring import call_notation

        lines = [
            "path0 = shop.stock()",
            "item = path0['架子'][0]",
            "item['库存']['总量'] == 30",
        ]
        steps = call_notation.lower(lines)
        self.assertEqual([s["target"] for s in steps], ["shop.stock"] + ["getitem"] * 4)
        self.assertEqual(
            [s.get("store") for s in steps], ["path0", "path1", "item", "path2", None]
        )
        self.assertEqual(steps[2]["args"], [{"$ref": "path1"}, 0])
        self.assertEqual(steps[-1]["expect"], {"value": 30})
        scenario = examples.cases(
            {"document": None}, {"shop.py": "# test"}, 2, dict(name="读取", lines=lines)
        )[0]
        self.assertEqual(len(scenario.expected), 1)
        self.assertIn("print(path2['总量'])", prompts.operations(scenario))
        for invalid in [
            "path0['x'][danger()] == 0",
            "path0['x'][0:3] == []",
            "unknown['x']['y'] == 1",
            "shop.stock()['x'][0] == 1",
            "path0" + "[0]" * 33 + " == 1",
            "path0" + "[0]" * 30 + " == 1",
        ]:
            with self.assertRaises(ValueError):
                call_notation.lower([*lines, invalid])

    def test_disallowed_syntax_never_reaches_a_driver(self):
        for line in [
            "import shop",
            "s = shop.x(); s.go()",
            "x = shop.run(*items)",
            "x = shop.run(**params)",
            "x = shop._internal()",
            "x = shop.run(f'{1}')",
            "shop.a() == 2+1",
            "shop.a() == b'no'",
            "x = [k for k in []]",
            "x = shop.exec(shop.go())",
            "shop.a() == float('inf')",
            "open('example') == 1",
            "x = __import__('os')",
            "shop.f() == {'v':1, 'v':0}",
            "shop.f() == 1e998",
            "shop.f() == False # comment",
            "x = {'$ref':'data'}",
            "x = shop.a(kw=1,kw=2)",
            "x = shop.x('a')\ny=1",
            "x = shop.y().go()",
            "x = shop.Box.attr",
            "shop.foo('x') == x",
            "shop.missing.fn() == 1",
            "shop.test(unknown) == 1",
            "shop.test() == 'a\\x00b'",
            "shop.a() == '\\udfff'",
        ]:
            with self.subTest(line=line), self.assertRaises(ValueError):
                examples.cases(
                    {"document": None},
                    {"shop.py": "# test"},
                    2,
                    dict(name="不可接受", lines=[line, "shop.test() == 1"]),
                )
