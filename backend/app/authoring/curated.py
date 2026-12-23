"""Compile the maintained public bank's phase materials and marking rules."""

import re
from dataclasses import dataclass

from app.authoring.compiler import profile
from app.exam_flow.tinydb_materials import review_question, text_question
from app.exam_flow.types import PhaseDefinition, PublicQuestion, StageDefinition, digest
from app.grading.paper_rules import AnswerCriterion, PaperRule, ProcessCriterion

NUMBERED = re.compile(r"^(?:- Q([1-5])|([1-5])\.) (.+)$", re.M)
WEIGHTED = re.compile(r"\s*(.+?)\s+([1-9][0-9]*)(?: 分)?\s*(?:[，、。]|$)")


@dataclass(frozen=True)
class Materials:
    phases: dict
    criteria: tuple[AnswerCriterion, ...]
    process: tuple[ProcessCriterion, ...] | None = None

    def marking(self, objective=None):
        if bool(objective) != bool(self.process):
            raise ValueError("编程题须绑定客观评分材料")
        answers = next(reversed(self.phases.values()))
        return PaperRule(
            questions_sha256=digest(answers),
            criteria=self.criteria,
            objective_sha256=objective,
            process=self.process,
        )

    def stage(self, entry, spec):
        return StageDefinition(
            key=entry["question_id"],
            title=entry["title"],
            task_version=spec.task_version,
            resource_ref="paper-resource:" + digest(spec.model_dump(mode="json")),
            submission_kind="code" if self.process else "text",
            phases=tuple(
                PhaseDefinition(
                    key=key,
                    title=published["title"],
                    duration_seconds=minutes * 60,
                    capabilities=capabilities,
                    question_ref=digest(self.phases[key]),
                )
                for (key, _, minutes, capabilities), published in zip(
                    profile(entry["kind"]), entry["phases"], strict=True
                )
            ),
        )


def _numbered(text, count):
    matches = list(NUMBERED.finditer(text))
    if [int(m[1] or m[2]) for m in matches] != list(range(1, count + 1)):
        raise ValueError("问答题号和数量不一致")
    return matches


def _reading(questions, private):
    marks = []
    references = _numbered(private, 5)
    for i, match in enumerate(references):
        qid = questions[i].id
        end = references[i + 1].start() if i + 1 < len(references) else len(private)
        explanation = private[match.end() : end].strip().split("\n\n", 1)[0]
        if match[3].startswith("**结论**") and explanation.startswith("**依据**"):
            result, evidence = match[3][6:].strip(), explanation[6:].strip()
        else:
            result, evidence = match[3].split("；", 1)
        for key, label, reference in (
            ("result", "结论", result),
            ("evidence", "源码依据", evidence),
        ):
            marks.append(
                AnswerCriterion(
                    key=f"{qid}.{key}",
                    label=label,
                    maximum=10,
                    answer_id=qid,
                    reference=reference,
                )
            )
    return tuple(marks)


def _review(private):
    findings = re.findall(r"^### 发现 ([12]) · (.+)\n\n([^\n]+)", private, re.M)
    if findings and [number for number, _, _ in findings] != ["1", "2"]:
        raise ValueError("代码审阅需核对两个独立根因")
    references = (
        [f"{location}\n{explanation}" for _, location, explanation in findings]
        if findings
        else [m[3] for m in _numbered(private, 2)]
    )
    return tuple(
        AnswerCriterion(
            key=f"R{i}.{key}",
            label=f"根因 {i} · {label}",
            maximum=points,
            answer_id="findings",
            reference=reference,
        )
        for i, reference in enumerate(references, 1)
        for key, label, points in (
            ("location", "位置", 10),
            ("trigger", "最小触发条件", 15),
            ("actual_expected", "实际与预期", 15),
            ("cause", "根因解释", 10),
        )
    )


def _weighted(text, total):
    items = []
    end = 0
    for match in WEIGHTED.finditer(text):
        if match.start() != end or not match[1].strip():
            raise ValueError("未识别的评分分项")
        items.append((match[1].strip(), int(match[2])))
        end = match.end()
    if text[end:].strip() or not items or sum(points for _, points in items) != total:
        raise ValueError("评分分项与总分不一致")
    return items


def _coding(private):
    parts = re.findall(r"^Q([12]) 共 10 分。(.+)$", private, re.M)
    if not parts:
        pair = re.search(r"^问答一给(.+?)。问答二给(.+?。)$", private, re.M)
        if pair:
            parts = [("1", pair[1] + "。"), ("2", pair[2])]
    if [i for i, _ in parts] != ["1", "2"]:
        raise ValueError("编程题须提供两道冻结问答的评分项")
    criteria = tuple(
        AnswerCriterion(key=f"mark{j}", label=label, maximum=points, answer_id=f"q{i}")
        for i, body in parts
        for j, (label, points) in enumerate(_weighted(body, 10), 1)
    )
    procedure = re.search(r"^过程(?:共)? 10 分。([^。]+)。", private, re.M)
    if not procedure:
        raise ValueError("缺少过程评分")
    details = (
        procedure[1]
        .removeprefix("结合修改和验证记录按")
        .removesuffix(" 评分，手工路径同分")
    )
    return criteria, tuple(
        ProcessCriterion(key=key, label=label, maximum=points)
        for key, (label, points) in zip(
            ("direction", "judgment", "feedback"), _weighted(details, 10), strict=True
        )
    )


def compile_materials(entry, document):
    """Require exact catalogue/phase agreement before making a release record."""
    kind = entry["kind"]
    (first_key, _, _, _), (second_key, _, _, _) = phases = profile(kind)
    if [p["duration_seconds"] for p in entry["phases"]] != [p[2] * 60 for p in phases]:
        raise ValueError("题库阶段和平台的时长不一致")
    header, content = document.split("\n## 阶段一公开材料\n", 1)
    first, content = content.split("\n## 阶段二公开材料\n", 1)
    second, content = content.split("\n## 私有评分与验证\n", 1)
    private, _ = content.split("\n## 审核记录", 1)
    if (
        not header.startswith(f"# {entry['title']}\n")
        or "\n状态：可交付\n" not in header
        or entry["questions"] != [{"title": entry["title"], "body": first.strip()}]
        or not second.strip()
    ):
        raise ValueError("题面版本和公共目录不一致")
    process = None
    if kind == "code_review":
        answers = [review_question(second.strip())]
        criteria = _review(private)
    else:
        coding = kind in {"feature_extension", "bug_fix"}
        numbered = _numbered(second, 2 if coding else 5)
        prompt_context = second[: numbered[0].start()].strip()
        answers = []
        for i, match in enumerate(numbered):
            end = numbered[i + 1].start() if i + 1 < len(numbered) else len(second)
            body = second[match.start(3) : end].strip()
            answers.append(
                text_question(
                    f"q{i + 1}",
                    f"第 {i + 1} 问",
                    "\n\n".join(filter(None, (prompt_context, body))),
                )
            )
        if coding:
            criteria, process = _coding(private)
        else:
            criteria = _reading(answers, private)
    intro = PublicQuestion(
        id="task" if process else first_key,
        title=entry["phases"][0]["title"],
        body=first.strip(),
    )
    return Materials(
        phases={
            first_key: [intro.model_dump(mode="json")],
            second_key: [q.model_dump(mode="json") for q in answers],
        },
        criteria=criteria,
        process=process,
    )
