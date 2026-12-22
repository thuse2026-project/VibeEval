"""Resolve an examiner's ordered selection against the server-side question bank."""

from typing import Protocol

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.admin.paper_binding import PaperBindingError, check_image_available
from app.exam_flow.types import ExamDefinition, Identifier, PaperStageDefinition, digest
from app.grading.objective import matches_archived_rule
from app.grading.paper_rules import archived_binding
from app.sandbox.runtime import SandboxOperationFailed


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


def check_archived_resources(db, resources, stages, *, check_images=True):
    images = {}
    for ordinal, stage in enumerate(stages, start=1):
        if not stage.resource_ref.startswith("paper-resource:"):
            continue
        binding = archived_binding(
            db, stage.model_dump(include={"question_version_id", "grading_ref"})
        )
        if binding is None:
            raise HTTPException(409, f"第 {ordinal} 题的评分材料与题目版本不匹配")
        if stage.task_version.startswith("auth-"):
            from app.authoring.certificate import certified

            if not certified(db, resources, binding):
                raise HTTPException(
                    409,
                    f"第 {ordinal} 题的试考归档或评分环境已变化，请重新核对发布版本",
                )
        expected = binding.marking.get("objective_sha256")
        if expected and not matches_archived_rule(
            binding.objective, expected, stage=binding.stage, spec=binding.spec
        ):
            raise HTTPException(409, f"第 {ordinal} 题的客观评分材料与题目版本不匹配")
        questions = binding.questions
        for phase in stage.phases:
            items = (
                questions.get(phase.question_ref)
                if isinstance(questions, dict)
                else None
            )
            if items is None or digest(items) != phase.question_ref:
                raise HTTPException(409, f"第 {ordinal} 题的公开材料与题目版本不匹配")
        spec = binding.spec
        if (
            not isinstance(spec, dict)
            or spec.get("task_version") != stage.task_version
            or not spec.get("image_ref")
            or "paper-resource:" + digest(spec) != stage.resource_ref
        ):
            raise HTTPException(409, f"第 {ordinal} 题的工作区配置与题目版本不匹配")
        image = spec["image_ref"]
        images.setdefault(image, ordinal)
    if check_images:
        missing = unavailable_images(resources, images)
        for image, ordinal in images.items():
            if image in missing:
                raise HTTPException(409, f"第 {ordinal} 题的沙箱镜像或运行环境暂不可用")
    return images


def unavailable_images(resources, images):
    if not images:
        return set()
    batch = getattr(getattr(resources, "sandbox", None), "check_paper_images", None)
    if callable(batch):
        try:
            return set(images).difference(batch(images))
        except (SandboxOperationFailed, TimeoutError, OSError):
            return set(images)
    missing = set()
    for image in images:
        try:
            check_image_available(resources, image)
        except PaperBindingError:
            missing.add(image)
    return missing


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
