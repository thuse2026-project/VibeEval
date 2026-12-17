"""Structured Skill output. Models may propose content, never a trusted result."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.admin.authoring_package import TYPE_FIELDS
from app.exam_flow.types import QuestionKind
from app.grading.python_scenarios import Plan, Scenario
from app.stage_resources.types import safe_path

Title = Annotated[str, Field(min_length=1, max_length=120, pattern=r"^[^\r\n\x00]+$")]
Detail = Annotated[str, Field(min_length=1, max_length=1600, pattern=r"\S")]
Body = Annotated[str, Field(min_length=1, max_length=12000, pattern=r"\S")]
Key = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,47}$")]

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


class Question(Strict):
    title: Title
    body: Body
    reference: Body
    marks: list[Mark] = Field(min_length=1, max_length=10)
    checks: list[Scenario] = Field(default_factory=list, max_length=8)


def required(kind):
    return ("C1", "C2", "C3", "C4", "C5", *TYPE_FIELDS[kind])


class Draft(Strict):
    kind: QuestionKind
    title: Title
    fields: dict[str, FieldValue]
    sources: dict[Key, SourceLine] = Field(min_length=1, max_length=80)
    first: Body
    questions: list[Question] = Field(min_length=1, max_length=5)
    tests: Plan | None = None

    @property
    def coding(self):
        return self.kind in ("feature_extension", "bug_fix")

    @model_validator(mode="after")
    def coherent(self):
        if set(self.fields) != set(required(self.kind)):
            raise ValueError("请按命题 Skill 补齐必备信息")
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
        for q in self.questions:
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
                raise ValueError("请核对分项编号及总分")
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
