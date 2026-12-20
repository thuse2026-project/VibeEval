"""Question assignments, changing directions, and proposal boundaries."""

import json
import unittest
from copy import deepcopy
from unittest.mock import Mock, patch

from app.authoring import agent, brief, constraints, examples, prompts, records
from app.authoring.corrections import Parts

FILES = {
    "metrics.py": "def before(items): return items[0]\ndef after(items): return items[-1]\n"
}


class BriefTests(unittest.TestCase):
    def setUp(self):
        self.data = records.fresh(
            "请设计一组面向新人的数据分析题",
            "repository_understanding",
            dict(
                repository="demo/reports",
                version="v",
                selected_hash="a",
                files=list(FILES),
                writable=[],
                reference=None,
            ),
        )
        self.assign = "第四问考查时间顺序，必须直接调用 after，输入长度为 3 的列表。第 1 小问围绕空输入。其他三问你来设计。五问都实际运行。"
        self.send(self.assign)
        self.free = dict(q5="归档", q2="过滤", q3="累计")
        self.proposal = dict(
            kind=self.data["kind"],
            title="每日指标",
            summary="按天处理",
            suggestion="读源码",
            audience="新员工",
            difficulty="普通",
            outline=self.free,
            sources={"x": dict(path="metrics.py", start=1, end=2)},
        )

    def send(self, text, **extra):
        self.data["conversation"].append(dict(role="examiner", text=text, **extra))

    def plan(self, **fields):
        return prompts.plan(self.data, FILES, {**self.proposal, **fields}, online=True)

    def test_order_and_scope_are_bound_by_human_text(self):
        self.data["conversation"].append(dict(role="agent", text="第2问改成别的"))
        self.send("第2问改成别的", acknowledgement=True)
        self.send("第4问还需补充原因，其他要求不变")
        self.send("第4问和第2问可以对比吗？")
        result = self.plan()
        self.assertEqual(result["fixed_questions"], [1, 4])
        self.assertEqual(
            result["outline"],
            [
                "第 1 小问围绕空输入",
                "过滤",
                "累计",
                "第四问考查时间顺序，必须直接调用 after，输入长度为 3 的列表。第4问还需补充原因",
                "归档",
            ],
        )
        self.assertEqual(result["check_questions"], [1, 2, 3, 4, 5])
        self.assertEqual(
            self.plan(outline={"2": "过滤", "3": "累计", "5": "归档"}), result
        )
        self.assertEqual(self.plan(outline=result["outline"]), result)
        prompt = prompts.plan_prompt(self.data)
        self.assertIn('"q4":{"topic"', prompt)
        self.assertIn("平台已按原话填好 q1、q4", prompt)
        self.assertNotIn("改成别的", prompt)

    def test_repair_preserves_sources_and_disallows_wrong_order(self):
        row = dict(
            self.proposal, outline=["过滤", "空输入", "时间顺序", "累计", "归档"]
        )
        with self.assertRaises(Parts) as error:
            self.plan(**row)
        self.assertEqual(set(error.exception.paths), {"outline"})
        fixed = error.exception.apply(row, self.free)
        self.assertEqual(self.plan(**fixed), self.plan())
        self.assertEqual(row["outline"][0], "过滤")
        with self.assertRaises(Parts):
            self.plan(outline=dict(self.free, q4="另作一问"))
        with self.assertRaises(Parts):
            self.plan(outline=dict(self.free, q3="第 1 小问围绕空输入"))
        with self.assertRaises(Parts):
            self.plan(static={"1": "放弃实测"})

    def test_scope_and_evidence_are_repaired_together_with_one_followup(self):
        result = dict(
            self.proposal,
            outline=list("甲乙丙丁戊"),
            sources={"x": dict(path="metrics.py", start=1, end=3)},
        )
        client = agent.Agent(Mock(), Mock(), agent.Inputs(self.data, FILES, {}, {}, {}))
        replies = [
            dict(
                tools=[],
                scope="s",
                session="id",
                result=json.dumps(reply, ensure_ascii=False),
            )
            for reply in [
                result,
                dict(outline=self.free, sources=self.proposal["sources"]),
            ]
        ]
        with patch.object(client, "turn", side_effect=replies) as turn:
            plan, _ = client.ask(
                "plan",
                "author",
                prompts.plan_prompt(self.data),
                lambda r: self.plan(**r),
                lambda r: set(FILES),
            )
        self.assertEqual(turn.call_count, 2)
        self.assertEqual(plan, self.plan())

    def test_explicit_change_then_release_and_ambiguous_hints(self):
        self.send("请把第 4 问换成异常传播，必须调用 before。")
        self.send("第4问的评分点允许同义表达", question=4)
        result = self.plan()
        self.assertNotIn("时间顺序", result["outline"][3])
        self.assertIn("异常传播", result["outline"][3])
        self.assertIn("评分点", result["outline"][3])
        self.send("第4问不再指定考点，由你设计。")
        self.assertEqual(set(brief.collect(self.data)), {"q1"})
        self.send("取消原有的全部考点。Q2: 写入失败时如何处理")
        self.assertEqual(
            brief.fixed(brief.collect(self.data)), {"q2": "Q2: 写入失败时如何处理"}
        )
        for text in (
            "如果第2问改成相反方向",
            "不要把第2问改成其他内容",
            "第1、2问改成排序",
            "第3问用什么接口？",
            "为什么第2问用这个规则",
            "对比第1问和第2问",
            "例如第2问改成分页",
        ):
            with self.subTest(text=text):
                self.assertEqual(list(brief.clauses(text)), [])

    def test_enforce_literal_input_and_real_call_with_aliases(self):
        self.data["proposal"] = self.plan()
        self.data["decision"] = dict(
            id="p", text="确认", check_questions=list(range(1, 6))
        )
        self.data["question_requirements"] = brief.collect(self.data)

        def check(code, i=4):
            return examples.cases(self.data, FILES, i, {"python": code}, designing=True)

        with self.assertRaisesRegex(ValueError, "长度为 3"):
            check("from metrics import after\nprint(after([2]))")
        wrong = "from metrics import after, before\nprint(before([1,2,3]))"
        with self.assertRaisesRegex(ValueError, "metrics.after"):
            check(wrong)
        check(wrong, 2)
        check("from metrics import after as fn\nx=[1,2,3]\nprint(fn(x))")
        check("import metrics as m\nprint(m.after([1,2,3]))")
        for packet in (
            examples.request(self.data, [4]),
            prompts.draft_prompt(self.data, None),
        ):
            self.assertIn("question_requirements", packet)
            self.assertIn("必须直接调用 after", packet)

    def test_old_suggestion_requires_explicit_replan_not_mutation(self):
        self.data["proposal"] = dict(self.proposal, outline=list("甲乙丙丁戊"))
        old = deepcopy(self.data)
        self.assertTrue(brief.unbound(self.data))
        self.assertEqual(self.data, old)
        self.assertFalse(brief.unbound(dict(self.data, decision={"id": "old"})))
        self.assertFalse(brief.unbound(dict(self.data, proposal=self.plan())))

    def test_scoped_pause_uses_original_words_without_a_planner(self):
        self.data["proposal"] = self.plan()
        self.data["decision"] = dict(
            amend=True, text="只修改第 4 问。用时间戳的列表观察最早记录，其他不变。"
        )
        self.send(self.data["decision"]["text"])
        adjusted = prompts.scoped_adjustment(self.data)
        expected = list(self.data["proposal"]["outline"])
        expected[3] = self.data["decision"]["text"]
        self.assertEqual(adjusted["outline"], expected)
        self.data["adjustment"] = adjusted
        self.data["decision"] = dict(
            amend=True, text="仅修改第4问评分点，保留答案", question=4, marks_only=True
        )
        self.assertEqual(prompts.scoped_adjustment(self.data)["outline"], expected)

    def test_supported_kinds_and_supplementary_limits(self):
        for kind, size in [
            ("feature_extension", 2),
            ("bug_fix", 2),
            ("code_review", 1),
            ("repository_understanding", 5),
        ]:
            with self.subTest(kind=kind):
                data = dict(
                    self.data, kind=kind, conversation=[], goal="第1问考查输入约束"
                )
                row = dict(
                    self.proposal,
                    kind=kind,
                    outline={f"q{n}": "其他考点" for n in range(2, size + 1)},
                )
                self.assertEqual(
                    len(prompts.plan(data, FILES, row, online=True)["outline"]), size
                )
        self.send("第4问输入改为长度为 6 的列表。")
        self.data["question_requirements"] = brief.collect(self.data)
        self.assertEqual(
            constraints.for_question(self.data, 4), {"input_list_length": 6}
        )
        self.assertEqual(constraints.for_question(self.data, 3), {})
