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

    def test_explicit_prose_claims_are_checked_without_guessing_about_other_calls(self):
        files = {
            "shop.py": """def normalize(word):
    word = word.replace("-", "_")
    word = word.replace(".", "_")
    return word.lower()
PATTERN = r"(alpha|beta)$"
"""
        }
        rows = {
            self.case.key: [
                dict(
                    call="shop.normalize",
                    input="Alpha-Beta",
                    parameter="word",
                    after_line=[[2, "Alpha_Beta"]],
                    return_line=4,
                )
            ]
        }

        def check(text, traces=rows):
            self.document["questions"][0]["reference"] = text
            return alignment.explanation_conflicts(self.document, files, traces)

        self.assertIn("实际为 C", check("`ABC` 的末位 `B`")["q1"])
        self.assertIn("正则", check("第 5 行规则 `(alpha|beta)s$`")["q1"])
        claim = "`normalize('Alpha-Beta')` 由第 3 行把两段分开"
        self.assertIn("没有记录", check(claim)["q1"])
        self.assertFalse(check(claim, {}))
        for line in (
            "误将 `ABC` 的末位 `B` 作为结论不得分",
            "第 5 行规则 `(alpha|beta)$`",
            claim.replace("3", "2"),
            claim.replace("Alpha-Beta", "Alpha.Beta"),
            claim.replace("把", "没有把"),
        ):
            self.assertFalse(check(line), line)

    def test_literal_claim_distinguishes_stored_return_from_intermediate_assignment(
        self,
    ):
        q = self.document["questions"][0]
        q["reference"] = "结论：`normalize('Alpha-Beta')` 返回 `Alpha_Beta`"
        row = dict(
            call="shop.normalize",
            input="Alpha-Beta",
            single_input=True,
            returned="alpha_beta",
        )

        def check(*rows):
            return alignment.explanation_conflicts(
                self.document, {}, {self.case.key: rows}
            )

        self.assertIn("最终返回值", check(row)["q1"])
        self.assertFalse(check(row, row))
        self.assertFalse(check(dict(row, single_input=False)))
        q["reference"] = (
            "中间值为 `Alpha_Beta`，`normalize('Alpha-Beta')` 返回 `alpha_beta`"
        )
        self.assertFalse(check(row))

    def test_claimed_literal_capture_is_compared_only_to_a_bound_return(self):
        row = dict(
            call="shop.normalize",
            input="bikes",
            single_input=True,
            return_line=8,
            substitutions=[
                dict(line=8, pattern="(?i)(b)ikes$", replacement=r"\1ike", changed=True)
            ],
        )
        q = self.document["questions"][0]
        claim = (
            "\x60normalize('bikes')\x60 命中规则 \x60(?i)(bikes)$\x60 → \x60\\1ike\x60"
        )

        def check(text, *rows):
            q["reference"] = text
            return alignment.explanation_conflicts(
                self.document, {}, {self.case.key: rows}
            )

        self.assertIn("第一组是 'b'", check(claim, row)["q1"])
        self.assertFalse(check(claim))
        self.assertFalse(check(claim, row, row))
        self.assertFalse(check(claim, dict(row, return_line=9)))
        self.assertFalse(check(claim, dict(row, input="Bikes")))
        self.assertFalse(check(claim.replace("(bikes)", "(b)ikes"), row))
        self.assertFalse(check(claim.replace("(bikes)", "(b.*s)"), row))
        self.assertFalse(check("反例" + claim, row))

    def test_claims_are_bound_to_a_specific_mutation_and_explicit_group_names(self):
        question = self.document["questions"][0]
        question["body"] = "两个团队提交 x（团队 A）、y（团队 B）、z（团队 C）。"
        question["reference"] = (
            "用 \x60([0-9])\x60 的前瞻替换，把 \x60ABC\x60 变为 \x60abc\x60。"
        )
        files = {
            "shop.py": '    x = re.sub(r"([0-9])", "", x)\n    x = re.sub(r"([A-Z])", lower, x)'
        }
        row = dict(input="ABC", parameter="x", after_line=[[2, "abc"]])

        def check(*rows):
            return alignment.explanation_conflicts(
                self.document, files, {self.case.key: rows}
            )

        issue = check(row)["q1"]
        self.assertIn("A、B、C", issue)
        self.assertIn("第 2 行", issue)
        question["body"] = question["body"].replace("团队 C", "团队 B")
        self.assertFalse(check(row, row))
        self.assertFalse(check())
        question["reference"] = question["reference"].replace("[0-9]", "[A-Z]")
        self.assertFalse(check(row))

    def test_named_groups_cannot_be_added_by_deleting_the_count(self):
        item = self.document["questions"][0]
        data = dict(
            kind="repository_understanding",
            proposal={"outline": ["给定两个团队的任务名，比较输出。"]},
        )
        item["body"] = "几支团队分别提供（团队 A）、（团队 B）、（团队 C）。"

        def check():
            return alignment.explanation_conflicts(
                self.document, {}, {}, topics=prompts.confirmed_topics(data)
            )

        self.assertIn("已确认的提纲", check()["q1"])
        item["body"] = "消息甲（团队 A）和消息乙（团队 B）。\n团队 C 发了丙。"
        self.assertIn("A、B、C", check()["q1"])
        item["body"] = "消息甲（团队 A）和消息乙（团队 B）。团队 API 返回丙。"
        self.assertFalse(check())
        item["body"] = "消息甲（团队 A）和消息乙（团队 B）。团队 C 发了丙。"
        data["decision"] = {"amend": True, "text": "改成三个团队"}
        self.assertFalse(check())
        data["adjustment"] = {"outline": ["对比三个团队的任务名。"]}
        self.assertFalse(check())
        data["proposal"] = None
        self.assertFalse(check())

    def test_literal_predicates_reject_only_unequivocal_assertions(self):
        claim = "\x60(?i)py$\x60 也会匹配 \x60script.js\x60"
        pair = "\x60R\x60 后面是数字 \x603\x60，不符合 \x60[A-Z][0-9]\x60"
        self.assertIn("不以", alignment.literal_contradiction(claim))
        self.assertIn("本身符合", alignment.literal_contradiction(pair))
        for compatible in (
            claim.replace("script.js", "script.PY"),
            claim.replace("py$", "(py|js)$"),
            claim.replace("会匹配", "不会匹配"),
            "反例" + claim,
            pair.replace("[0-9]", "[a-z]"),
            pair.replace("[0-9]", "[0-9][a-z]"),
        ):
            self.assertIsNone(alignment.literal_contradiction(compatible))
        self.document["questions"][0]["reference"] = claim
        self.assertIn(
            "不以", alignment.explanation_conflicts(self.document, {}, {})["q1"]
        )

    def test_only_literal_unique_neighbors_and_incompatible_credit_are_blocking(self):
        item = self.document["questions"][0]
        item["sample"] = "\x60Big-Box\x60 的字母 \x60B\x60 后面不是小写字母。"
        self.assertFalse(alignment.explanation_conflicts(self.document, {}, {}))
        item["sample"] = "\x60Big-box\x60 的字母 \x60B\x60 后面不是小写字母。"
        self.assertIn(
            "后一位是 'i'", alignment.explanation_conflicts(self.document, {}, {})["q1"]
        )
        item["sample"] = (
            "错称 \x60Big-box\x60 的字母 \x60B\x60 后面不是小写字母不得分。"
        )
        self.assertFalse(alignment.explanation_conflicts(self.document, {}, {}))
        item["reference"] = "输出每正确一项均可得分。"
        item["marks"][0][
            "anchor"
        ] = "输出 \x60blue\x60 和 \x60yellow\x60，全部正确才得分。"
        self.assertIn("逐项", alignment.marking_conflict(item))
        item["body"] = "来源记录（团队 A）（团队 B）（团队 C）。"
        data = {"proposal": {"outline": ["对比两个团队的输入。"]}}
        conflicts = prompts.verified_conflicts(data, self.document, {}, {})
        self.assertEqual(set(conflicts), {"q1"})
        self.assertIn("提纲", conflicts["q1"])
        self.assertIn("逐项", conflicts["q1"])
        item["marks"][0][
            "anchor"
        ] = "输出 \x60blue\x60 和 \x60yellow\x60，全部正确才得满分。"
        self.assertIsNone(alignment.marking_conflict(item))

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
