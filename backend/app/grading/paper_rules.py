"""Trusted, version-specific marking materials for examiner-selected questions."""

from typing import Annotated

from fastapi import HTTPException
from pydantic import Field, model_validator

from app.db.models import PaperVersionBinding
from app.exam_flow.types import Contract, Identifier, digest
from app.grading.four_rules import PROCESS
from app.grading.interview import Criterion, Rubric, Text


class AnswerCriterion(Contract):
    key: str = Field(max_length=128, pattern=r"^[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*$")
    label: Text
    maximum: int = Field(strict=True, ge=1, le=100)
    answer_id: Identifier
    evidence_required: bool = False
    reference: str | None = Field(
        default=None,
        min_length=1,
        max_length=12000,
        exclude_if=lambda value: value is None,
    )


class ProcessCriterion(Contract):
    key: Identifier
    label: Text
    maximum: int = Field(strict=True, ge=1, le=10)


class PaperRule(Contract):
    questions_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    criteria: tuple[AnswerCriterion, ...] = Field(min_length=1)
    objective_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None
    process: tuple[ProcessCriterion, ...] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def process_weights(self):
        if self.process is not None and (
            self.objective_sha256 is None
            or len({item.key for item in self.process}) != len(self.process)
            or sum(item.maximum for item in self.process) != 10
        ):
            raise ValueError("invalid process marking weights")
        return self

    @property
    def fingerprint(self):
        return digest(self.model_dump(mode="json"))

    def material(self, content, code):
        phases = [
            p
            for p in content["phases"]
            if "edit_answers" in p["definition"]["capabilities"]
        ]
        if len(phases) != 1:
            raise HTTPException(409, "本题的答题阶段与评分材料不匹配")
        phase = phases[0]
        questions = phase["questions"] or []
        question_ids = {q["id"] for q in questions}
        keys = [(c.answer_id if code else None, c.key) for c in self.criteria]
        if (
            digest(questions) != self.questions_sha256
            or len(question_ids) != len(questions)
            or question_ids != {c.answer_id for c in self.criteria}
            or len(set(keys)) != len(keys)
            or (self.objective_sha256 is not None) != code
            or (
                code
                and (
                    question_ids != {"q1", "q2"}
                    or any(
                        sum(c.maximum for c in self.criteria if c.answer_id == qid)
                        != 10
                        for qid in ("q1", "q2")
                    )
                )
            )
            or sum(c.maximum for c in self.criteria) != (20 if code else 100)
        ):
            raise HTTPException(409, "封存问答与本题绑定的评分材料不匹配")
        answers = {
            q["id"]: phase["answers"].get(q["id"], {}).get("value", "")
            for q in questions
        }
        lines = [{**c.model_dump(), "group": "answers"} for c in self.criteria]
        interview = None
        if code:
            sections = {}
            for c, line in zip(self.criteria, lines, strict=True):
                sections.setdefault(c.answer_id, {})[c.key] = Criterion(
                    maximum=c.maximum,
                    anchor=c.label,
                    evidence_required=c.evidence_required,
                )
                line["key"] = c.answer_id + "." + c.key
            interview = Rubric(
                version="paper-interview-v1",
                prompt_version="r2-subjective-v1",
                task_version=content["task_version"],
                questions_sha256=self.questions_sha256,
                questions=sections,
            )
            process = (
                [(item.key, item.maximum, item.label) for item in self.process]
                if self.process is not None
                else PROCESS
            )
            for key, maximum, label in process:
                lines.append(
                    dict(
                        key="process." + key,
                        maximum=maximum,
                        label=label,
                        group="process",
                        answer_id="",
                    )
                )
        return questions, answers, lines, interview


def archived_binding(db, metadata, *, bindings=None):
    version = metadata["question_version_id"]
    row = (
        db.get(PaperVersionBinding, version)
        if bindings is None
        else bindings.get(version)
    )
    ref = metadata["grading_ref"]
    if (
        row
        and isinstance(row.stage, dict)
        and row.stage.get("grading_ref") == ref
        and isinstance(row.marking, dict)
        and "paper-rule:" + digest(row.marking) == ref
    ):
        return row
    return None


def lookup_rule(db, rules, metadata, *, bindings=None):
    if metadata["grading_ref"].startswith("paper-rule:"):
        row = archived_binding(db, metadata, bindings=bindings)
        return PaperRule.model_validate(row.marking) if row else None
    return rules.get((metadata["question_version_id"], metadata["grading_ref"]))


def bound_rule(request, metadata):
    with request.app.state.stage_resources.factory() as db:
        rule = lookup_rule(db, request.app.state.paper_rules, metadata)
    if rule is None:
        raise HTTPException(409, "本题版本绑定的评分材料尚未就绪")
    return rule
