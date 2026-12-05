"""Private marking keys. Never include these records in the candidate definition."""

import json
from pathlib import Path

from app.exam_flow.types import digest
from app.grading.interview import Rubric

ROOT = Path(__file__).resolve().parents[3] / "maintainer/tinydb-pilot"
INTERVIEW = {
    "column-statistics": [
        [
            ("goal", 4, "说明核心使用目标与约束"),
            ("choice", 4, "结合实际方案解释取舍的理由"),
            ("check", 2, "指出本人的核对及对应证据"),
        ],
        [
            ("coverage", 4, "把实际验证与业务要求对应"),
            ("risk", 3, "解释现有验证的局限及关键风险"),
            ("followup", 3, "给出有明确预期的补充验证"),
        ],
    ],
    "facet-pagination": [
        [
            ("trigger", 4, "说清触发条件、因果链和用户现象"),
            ("cause", 4, "解释根因及修复位置"),
            ("check", 2, "说明本人怎样核对根因及依据"),
        ],
        [
            ("coverage", 4, "说明实际验证怎样检出原问题"),
            ("risk", 3, "识别伪修复或相邻行为回归"),
            ("followup", 3, "给出区分方法与明确预期"),
        ],
    ],
}
PROCESS = [
    ("direction", 3, "理解任务并选择实现方向"),
    ("judgment", 4, "核对依据并作独立判断"),
    ("feedback", 3, "验证并根据结果反馈。纯手工操作同样可得满分"),
]
REVIEW = {
    "location": "准确定位",
    "trigger": "必要触发条件",
    "actual_expected": "实际与预期",
    "cause": "解释根因",
}


def interview_sections(stage_key, questions):
    return {
        q["id"]: {
            key: dict(
                anchor=label,
                maximum=maximum,
                evidence_required=key in {"check", "coverage"},
            )
            for key, maximum, label in criteria
        }
        for q, criteria in zip(questions, INTERVIEW[stage_key], strict=True)
    }


def onboarding_criteria(rules):
    for question in rules["onboarding"]:
        for criterion in question["criteria"]:
            yield (
                criterion["id"],
                criterion["description"],
                criterion["points"],
                question["id"].lower(),
            )


def review_criteria(rules):
    for finding in rules["review"]:
        for criterion in finding["criteria"]:
            yield (
                finding["id"] + "." + criterion["id"],
                finding["reference"] + " · " + REVIEW[criterion["id"]],
                criterion["points"],
                "findings",
            )


def material(content, stage_key):
    phase = next(
        p
        for p in content["phases"]
        if "edit_answers" in p["definition"]["capabilities"]
    )
    answers = {
        q["id"]: phase["answers"].get(q["id"], {}).get("value", "")
        for q in phase["questions"]
    }
    lines = []

    def line(key, label, maximum, answer_id, group="answers"):
        lines.append(
            dict(
                key=key, label=label, maximum=maximum, answer_id=answer_id, group=group
            )
        )

    interview = None
    if stage_key in INTERVIEW:
        sections = interview_sections(stage_key, phase["questions"])
        for qid, criteria in sections.items():
            for key, c in criteria.items():
                line(qid + "." + key, c["anchor"], c["maximum"], qid)
        interview = Rubric(
            version="r2-interview-v1",
            prompt_version="r2-subjective-v1",
            task_version=content["task_version"],
            questions_sha256=digest(phase["questions"]),
            questions=sections,
        )
        for key, maximum, label in PROCESS:
            line("process." + key, label, maximum, "", "process")
    else:
        rules = json.loads((ROOT / "rubric-v1.json").read_bytes())
        if stage_key == "tinydb-understanding":
            for criterion in onboarding_criteria(rules):
                line(*criterion)
        elif stage_key == "tinydb-review":
            for criterion in review_criteria(rules):
                line(*criterion)
        else:
            raise ValueError("Unknown four-stage marking key")
    return phase["questions"], answers, lines, interview
