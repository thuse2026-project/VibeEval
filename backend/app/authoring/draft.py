"""Structured Skill output. Models may propose content, never a trusted result."""

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from app.admin.authoring_package import TYPE_FIELDS
from app.authoring.native import PythonCase, scenario
from app.exam_flow.types import QuestionKind
from app.grading.python_scenarios import Plan, Scenario
from app.stage_resources.types import safe_path

Title = Annotated[str, Field(min_length=1, max_length=120, pattern=r"^[^\r\n\x00]+$")]
Detail = Annotated[str, Field(min_length=1, max_length=1600, pattern=r"\S")]
Body = Annotated[str, Field(min_length=1, max_length=12000, pattern=r"\S")]
Key = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,47}$")]

# Compile recursive JSON under the execution models' own configuration.
# The enclosing document trims human prose. Applying that rule to arguments,
# object keys or expected values can change the program being tested.
LiteralScenario = Annotated[Scenario | PythonCase, BeforeValidator(scenario)]
LiteralPlan = Annotated[Plan, BeforeValidator(Plan.model_validate)]

KIND_NAMES = {
    "repository_understanding": "仓库理解",
    "code_review": "代码审阅",
    "feature_extension": "业务拓展",
    "bug_fix": "历史 Bug 修复",
}


class Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        str_strip_whitespace=True,
        hide_input_in_errors=True,
    )


class SourceLine(Strict):
    path: str = Field(max_length=240)
    start: int = Field(ge=1)
    end: int = Field(ge=1)
    quote: str = Field(min_length=1, max_length=300)

    def verify(self, files):
        if (
            not safe_path(self.path)
            or self.path not in files
            or not 0 <= self.end - self.start < 80
        ):
            raise ValueError("请核对源码引用路径与行号")
        lines = files[self.path].splitlines()
        sample = "\n".join(lines[self.start - 1 : self.end])
        if self.end > len(lines) or not self.quote or self.quote not in sample:
            raise ValueError(f"源码引用与快照不符 {self.path} L{self.start}–{self.end}")
        return sample

    @property
    def position(self):
        return f"{self.path} L{self.start}–{self.end}"


class FieldValue(Strict):
    value: Detail
    source: Literal["考官", "源码", "默认", "方案"]
    refs: list[Key] = Field(default_factory=list, max_length=8)


class Mark(Strict):
    key: Key
    points: int = Field(ge=1, le=100)
    anchor: Detail
    refs: list[Key] = Field(min_length=1, max_length=4)
    evidence_required: bool = False


class Finding(Strict):
    location: Detail
    trigger: Detail
    actual: Detail
    expected: Detail
    cause: Detail

    @model_validator(mode="after")
    def concise(self):
        if sum(len(part) for part in self.model_dump().values()) > 1200:
            raise ValueError("每条试考发现最多 1200 字符")
        return self


class Question(Strict):
    title: Title
    body: Body
    reference: Body
    sample: str | None = Field(
        None, min_length=1, max_length=1500, exclude_if=lambda v: v is None
    )
    marks: list[Mark] = Field(min_length=1, max_length=20)
    checks: list[LiteralScenario] = Field(default_factory=list, max_length=8)
    findings: list[Finding] = Field(
        default_factory=list, max_length=5, exclude_if=lambda v: not v
    )


def required(kind):
    return ("C1", "C2", "C3", "C4", "C5", *TYPE_FIELDS[kind])


class Draft(Strict):
    kind: QuestionKind
    title: Title
    fields: dict[str, FieldValue]
    sources: dict[Key, SourceLine] = Field(min_length=1, max_length=80)
    first: Body
    questions: list[Question] = Field(min_length=1, max_length=5)
    tests: LiteralPlan | None = None

    @property
    def coding(self):
        return self.kind in ("feature_extension", "bug_fix")

    @model_validator(mode="after")
    def coherent(self):
        expected = set(required(self.kind))
        if self.fields.keys() != expected:
            missing = sorted(expected - self.fields.keys())
            extra = sorted(self.fields.keys() - expected)
            raise ValueError(
                "请核对命题信息 fields"
                + ("，缺少 " + "、".join(missing) if missing else "")
                + ("，多出 " + "、".join(extra)[:120] if extra else "")
                + "。源码位置写在顶层 sources。"
            )
        for key, item in self.fields.items():
            if not set(item.refs) <= self.sources.keys() or (
                (item.source == "源码" or key == "C3") and not item.refs
            ):
                raise ValueError(f"请补齐 {key} 的源码依据")
        count, points = (
            (2, 10)
            if self.coding
            else ((1, 100) if self.kind == "code_review" else (5, 20))
        )
        if len(self.questions) != count or self.coding != (self.tests is not None):
            raise ValueError("请核对问答数量与测试方案")
        if len({q.body for q in self.questions}) != count:
            raise ValueError("各问题需要独立题干")
        if self.kind == "bug_fix" and not self.tests.cap_basis.strip():
            raise ValueError("历史题需要核实封顶口径")
        public = "\n".join(
            [self.title, self.first]
            + [line for q in self.questions for line in (q.title, q.body)]
        )
        if any(
            word in public
            for word in ("私有评分", "参考答案", "审核记录", "隐藏测试答案")
        ):
            raise ValueError("公开材料含有私有内容标记")
        checks = [c.key for q in self.questions for c in q.checks]
        if (
            len(checks) != len(set(checks))
            or len(checks) > 20
            or (checks and self.coding)
        ):
            raise ValueError("文字题核验项需唯一，编程题使用客观测试")
        for index, q in enumerate(self.questions, 1):
            if q.findings and self.kind != "code_review":
                raise ValueError("只有代码审阅使用结构化报告")
            if (
                q.body in self.first
                or q.reference in public
                or any(m.anchor in public for m in q.marks)
            ):
                raise ValueError("请检查分阶段材料与私有答案")
            if (
                len({m.key for m in q.marks}) != len(q.marks)
                or sum(m.points for m in q.marks) != points
            ):
                total = sum(m.points for m in q.marks)
                missing = (
                    "。须补齐该小问的 findings 试考报告数组"
                    if self.kind == "code_review" and not q.findings
                    else ""
                )
                raise ValueError(
                    f"第 {index} 问各评分键必须唯一，合计 {total} 分，应为 {points} 分"
                    + missing
                )
            for m in q.marks:
                if (
                    not set(m.refs) <= self.sources.keys()
                    or (m.evidence_required and not self.coding)
                    or len(m.anchor)
                    + sum(len(self.sources[r].position) + 2 for r in m.refs)
                    > 1950
                ):
                    raise ValueError("评分依据需要引用本题的简短证据")
        return self


def apply_coding_rules(doc):
    """Compute the platform-owned fields for a new revision, never on archive reads."""
    if not doc.coding:
        return doc
    plan = doc.tests
    visible = [c for c in plan.criteria if c.public]
    total = sum(c.max for c in visible)
    cap = (
        f"有核心项未通过时总分上限 {plan.failure_cap} 分。"
        if plan.failure_cap is not None
        else "未启用额外封顶。"
    )
    doc.fields["C5"] = FieldValue(
        source="默认",
        value=(
            f"客观测试共 {len(plan.criteria)} 项 70 分，公开 {len(visible)} 项计 {total} 分，"
            f"非公开 {len(plan.criteria) - len(visible)} 项计 {70 - total} 分。逐项判据、预期及权重见私有测试表。{cap}"
            "冻结问答每问 10 分，具体给分条件和源码依据见对应私有评分项。本人证据由评分时核对操作记录或冻结文件。"
            "过程 10 分，方向选择 3 分、独立判断 4 分、验证反馈 3 分。仅在编程阶段提供公开用例，私有测试、评分依据与参考实现不下发。"
        ),
    )
    for q, key in zip(doc.questions, ("check", "coverage"), strict=True):
        mark = next((m for m in q.marks if m.key == key), None)
        if not mark:
            raise ValueError("请补齐冻结问答中需要本人证据的评分项 " + key)
        mark.evidence_required = True
    return doc
