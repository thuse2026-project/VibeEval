"""Resolve an examiner's ordered selection against the server-side question bank."""

from typing import Protocol

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.exam_flow.types import ExamDefinition, Identifier, PaperStageDefinition, digest


class PaperItem(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    question_version_id: Identifier


class Paper(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    items: list[PaperItem] = Field(min_length=1, max_length=16)
    same_repository_only: bool


class QuestionBank(Protocol):
    def resolve_versions(
        self, db: Session, examiner: str, versions: list[str]
    ) -> dict[str, PaperStageDefinition | None]:
        """Return visible versions only. None denotes a visible, unready version."""
        ...


def build_exam(paper: Paper, bank: QuestionBank | None, db, examiner: str):
    if bank is None:
        raise HTTPException(503, "组卷题库尚未接入")
    versions = [item.question_version_id for item in paper.items]
    visible = bank.resolve_versions(db, examiner, versions)
    stages = []
    for ordinal, version in enumerate(versions, start=1):
        if version not in visible:
            raise HTTPException(404, "未找到可选的题目版本")
        stage = visible[version]
        if stage is None:
            raise HTTPException(409, f"第 {ordinal} 题的资源或评分规则尚未就绪")
        if stage.question_version_id != version:
            raise HTTPException(503, "题库返回的题目版本不一致")
        if (
            paper.same_repository_only
            and stages
            and stage.repository_id != stages[0].repository_id
        ):
            raise HTTPException(422, f"第 {ordinal} 题来自其他仓库")
        stages.append(stage.model_copy(update={"key": f"item-{ordinal}"}))
    return ExamDefinition(
        key="r2-custom-paper",
        version=digest([stage.model_dump(mode="json") for stage in stages]),
        title="自组试卷",
        stages=tuple(stages),
    )
