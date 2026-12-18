"""Local contract tests. These examples are not evidence from a sandbox."""

import unittest
from copy import deepcopy

from app.authoring import alignment, examples, prompts


class AlignmentTests(unittest.TestCase):
    def setUp(self):
        self.case = examples.cases(
            {"document": None},
            {"shop.py": "# fixture"},
            1,
            dict(
                name="清洗后应用",
                lines=[
                    "identifier = shop.normalize('Alpha-Beta')",
                    "text = shop.display(identifier, False)",
                    "identifier == 'alpha_beta'",
                    "text == 'alphaBeta'",
                ],
            ),
        )[0]
        self.document = dict(
            kind="repository_understanding",
            first="查阅选定的源码",
            questions=[
                dict(
                    body="请根据代码推断结果。",
                    checks=[self.case.model_dump(mode="json")],
                    marks=[dict(key="result", anchor="给出依据")],
                )
            ],
        )

    def test_concrete_observations_are_never_sent_to_the_blind_reader(self):
        values = deepcopy(self.case.expected)
        values[0]["value"] = "measured_hidden"
        presented = prompts.operations(self.case, observed=values)
        self.assertIn("measured_hidden", presented)
        self.assertNotIn("alpha_beta", presented)
        blind = prompts.predict_prompt([self.case])
        for private in ("measured_hidden", "alpha_beta", "alphaBeta", "清洗后应用"):
            self.assertNotIn(private, blind)
        values[0]["value"] = ["mutable"]
        self.assertNotIn("identifier", alignment.strings(self.case, values))

    def test_only_unequivocal_claims_trigger_a_grading_conflict(self):
        mark = self.document["questions"][0]["marks"][0]
        mark["anchor"] = "`display('Alpha-Beta', False)` 返回 `alphaBeta`"
        self.assertIn("处理前", prompts.delivery_conflicts(self.document)["q1"])
        mark["anchor"] = "`shop.display('alpha_beta', False)` 返回 `alpha_Beta`"
        self.assertIn("输出 2", prompts.delivery_conflicts(self.document)["q1"])
        for line in (
            "`shop.display('alpha_beta', False)` 得到 `alphaBeta`",
            "误将 `display('Alpha-Beta', False)` 返回 `alphaBeta` 作为答案不得分",
            "`other.display('alpha_beta', False)` 返回 `another`",
            "`display('unseen', False)` 返回 `otherValue`",
            "`display(identifier, False)` 返回 `alphaBeta`",
            "`display('alpha_beta', flag=False)` 返回 `alphaBeta`",
        ):
            mark["anchor"] = line
            self.assertEqual(prompts.delivery_conflicts(self.document), {}, line)

    def test_read_only_exam_has_no_runtime_requirement(self):
        for body in (
            "请实际执行以下操作",
            "请使用给出的模块实际运行测试",
            "请在终端执行命令",
        ):
            self.document["questions"][0]["body"] = body
            self.assertIn("q1", prompts.reading_conflicts(self.document))
        for body in (
            "请推测实际运行结果",
            "无需实际执行以下操作",
            "请推演函数调用并按实际执行顺序列举分支",
        ):
            self.document["questions"][0]["body"] = body
            self.assertEqual(prompts.reading_conflicts(self.document), {})
        self.document.update(first="请运行测试", kind="code_review")
        self.assertEqual(set(prompts.reading_conflicts(self.document)), {"first"})
        for kind in ("bug_fix", "feature_extension"):
            self.document["kind"] = kind
            self.assertFalse(prompts.reading_conflicts(self.document))

    def test_extra_reviewer_notes_can_never_produce_a_pass(self):
        review = dict(
            verdict="需核实",
            fields=["C1", "C2", "C4"],
            refs=["s1"],
            issues=["第 2 问的证据与评分点没有对应"],
            conclusion="尚有评分问题",
        )

        def parse(row):
            return prompts.review(
                row, "repository_understanding", {"s1": {}}, "preliminary"
            )

        self.assertEqual(parse({**review, "choice_omitted": True}), review)
        choice = dict(
            reason="授权不足",
            quote="要求",
            consequence="可在既定范围内修订，无需考官再作取舍",
        )
        self.assertEqual(
            parse({**review, "coverage_review": "已核对", "choice": choice}), review
        )
        for addition in (
            {"choice": {**choice, "consequence": "应先修改授权范围"}},
            {"choice_omitted": False},
            {"extra": True},
        ):
            with self.assertRaises(ValueError):
                parse({**review, **addition})
        for addition in (
            {"choice": choice},
            {"choice_omitted": True},
            {"coverage_review": "有疑点"},
        ):
            with self.assertRaises(ValueError):
                parse({**review, "verdict": "通过", "issues": [], **addition})
