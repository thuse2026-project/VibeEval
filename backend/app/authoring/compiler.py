"""Deterministic, private projection of an examined draft onto R2.

This module accepts only inputs resolved by the platform. Its output is a
candidate, never authority to activate an uploaded package.
"""

import hashlib
import importlib.util
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from app.admin.authoring_package import question_version_id, read_package
from app.admin.paper_binding import PaperBindingError, save_binding
from app.authoring.draft import KIND_NAMES, Draft, required
from app.authoring.images import files_hash, specification
from app.authoring.skill import SKILL, skill_digest
from app.db.models import PaperVersionBinding
from app.exam_flow.tinydb_materials import review_question, text_question
from app.exam_flow.types import PhaseDefinition, PublicQuestion, StageDefinition, digest
from app.grading import four_worker, python_scenarios
from app.grading.four_rules import PROCESS
from app.grading.paper_rules import AnswerCriterion, PaperRule
from app.stage_resources.types import ResourceSpec


def profile(kind):
    read = {"read_repository"}
    answer = read | {"edit_answers"}
    if kind == "repository_understanding":
        return (
            (
                "explore",
                "仓库探索",
                20,
                read | {"use_agent", "read_notes", "edit_notes"},
            ),
            ("answer", "独立作答", 15, answer | {"read_notes"}),
        )
    if kind == "code_review":
        return (("inspect", "阅读源码", 20, read), ("review", "独立报告", 10, answer))
    if kind not in {"feature_extension", "bug_fix"}:
        raise ValueError("未知题型")
    return (
        (
            "coding",
            "编程",
            40 if kind == "bug_fix" else 50,
            read | {"use_agent", "use_terminal", "write_repository"},
        ),
        ("interview", "冻结问答", 10, answer | {"read_frozen_code"}),
    )


def public(draft):
    (first, title, _, _), (second, _, _, _) = profile(draft.kind)
    questions = []
    for i, q in enumerate(draft.questions, 1):
        if draft.kind == "code_review":
            item = review_question(q.body).model_copy(
                update={"title": q.title, "body": q.body}
            )
        else:
            item = text_question("q" + str(i), q.title, q.body)
        questions.append(item.model_dump(mode="json"))
    introduction = PublicQuestion(
        id="task" if draft.coding else first, title=title, body=draft.first
    )
    return {first: [introduction.model_dump(mode="json")], second: questions}


def rubric(draft, questions, objective):
    rows = []
    for q, prompt in zip(draft.questions, questions, strict=True):
        for i, m in enumerate(q.marks):
            rows.append(
                AnswerCriterion(
                    key=m.key if draft.coding else prompt["id"] + "." + m.key,
                    label=m.anchor
                    + "（"
                    + "、".join(draft.sources[r].position for r in m.refs)
                    + "）",
                    reference=q.reference if i == 0 else None,
                    maximum=m.points,
                    answer_id=prompt["id"],
                    evidence_required=m.evidence_required,
                )
            )
    return PaperRule(
        questions_sha256=digest(questions),
        criteria=tuple(rows),
        objective_sha256=objective.get("fingerprint"),
    )


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def worker_contract(coding, *, indexed=False):
    if indexed and not coding:
        from app.grading import answer_passages

        return {
            "prompt": answer_passages.VERSION,
            "system_sha256": digest(answer_passages.SYSTEM),
            "schema_sha256": digest(
                answer_passages.LocatedSuggestion.model_json_schema()
            ),
            "process": [],
        }
    return {
        "prompt": (
            four_worker.PROMPT_VERSION if coding else four_worker.TEXT_PROMPT_VERSION
        ),
        "system_sha256": digest(
            four_worker.SYSTEM if coding else four_worker.TEXT_SYSTEM
        ),
        "schema_sha256": digest(
            (
                four_worker.TextSuggestion if coding else four_worker.AnswerSuggestion
            ).model_json_schema()
        ),
        "process": [list(step) for step in PROCESS] if coding else [],
    }


@dataclass(frozen=True)
class Candidate:
    draft: Draft
    repository: str
    commit: str
    spec: ResourceSpec
    stage: StageDefinition
    phases: dict
    rule: PaperRule
    objective: dict
    release: dict

    def bind_checked(self, db, app, meta, checksum):
        """Internal writer only. Caller must verify exact approved bytes first."""
        if (meta.title, meta.kind, meta.repository, meta.source_version) != (
            self.draft.title,
            self.draft.kind,
            self.repository,
            self.commit,
        ):
            raise PaperBindingError("MATERIAL_MISMATCH", "metadata")
        version = question_version_id(checksum)
        metadata = {
            "question_version_id": version,
            "title": meta.title,
            "kind": meta.kind,
            "repository_id": meta.repository,
            "source_commit": meta.source_version,
        }
        profile_id = self.objective.get("profile")
        bound = save_binding(
            db,
            app,
            self.stage,
            self.spec,
            self.rule,
            self.phases,
            metadata=metadata,
            fingerprint=checksum,
            objective=self.objective,
            test_profile=profile_id,
        )
        row = db.get(PaperVersionBinding, version)
        expected = {
            **self.stage.model_dump(mode="json"),
            **metadata,
            "resource_ref": "paper-resource:"
            + digest(self.spec.model_dump(mode="json")),
            "grading_ref": "paper-rule:" + self.rule.fingerprint,
        }
        if profile_id:
            expected["public_test_profile"] = profile_id
        if (
            row.stage != expected
            or row.spec != self.spec.model_dump(mode="json")
            or row.questions != {digest(items): items for items in self.phases.values()}
            or row.marking != self.rule.model_dump(mode="json")
            or row.objective != self.objective
        ):
            raise PaperBindingError("VERSION_CONFLICT", "archive")
        return bound


def compile_draft(draft, repository, commit, spec, files, *, control_hashes):
    # Do not accept a model-provided spec, script, question schema or timing.
    draft = Draft.model_validate(draft.model_dump())
    if specification(
        spec.image_ref, files, spec.writable
    ) != spec or draft.coding != bool(spec.writable):
        raise ValueError("运行镜像与快照范围不一致")
    sources = {
        key: sha(ref.verify(files).encode()) for key, ref in draft.sources.items()
    }
    objective = {}
    if draft.coding:
        if set(control_hashes) != {"partial", "reference"}:
            raise ValueError("编程题需要两份对照实现")
        objective = python_scenarios.build(
            draft.tests, files, spec.writable, spec.image_ref, spec.task_version
        )
    phases = public(draft)
    definition = profile(draft.kind)
    rule = rubric(draft, phases[definition[1][0]], objective)
    stage = StageDefinition(
        key="authored",
        title=draft.title,
        task_version=spec.task_version,
        resource_ref="paper-resource:" + digest(spec.model_dump(mode="json")),
        submission_kind="code" if draft.coding else "text",
        phases=tuple(
            PhaseDefinition(
                key=k,
                title=t,
                duration_seconds=m * 60,
                capabilities=c,
                question_ref=digest(phases[k]),
            )
            for k, t, m, c in definition
        ),
    )
    release = {
        "format": "vibeeval-release-v1",
        "draft": draft.model_dump(mode="json"),
        "skill_sha256": skill_digest(),
        "source": {
            "repository": repository,
            "commit": commit,
            "files": files_hash(files),
            "citations": sources,
        },
        "controls": control_hashes,
        "resource": spec.model_dump(mode="json"),
        "stage": stage.model_dump(mode="json"),
        "public_test_profile": objective.get("profile"),
        "marking_sha256": rule.fingerprint,
        "objective_sha256": objective.get("fingerprint"),
        "worker": worker_contract(
            draft.coding, indexed=draft.kind == "repository_understanding"
        ),
        "observation_driver": (
            sha(observation_driver(draft).encode())
            if any(q.checks for q in draft.questions)
            else None
        ),
    }
    return Candidate(
        draft, repository, commit, spec, stage, phases, rule, objective, release
    )


def fragment(text):
    """Nest headings in user/agent Markdown under the original Skill sections.

    The original package reader treats any level-two heading outside fenced
    code as a new section. Keep Python examples and literal Markdown intact.
    """
    result = []
    fence = None
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith(("\x60\x60\x60", "~~~")):
            marker = stripped[0]
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
        elif fence is None and stripped.startswith(("# ", "## ")):
            line = line.replace("#", "###", 1)
        result.append(line)
    if fence is not None:
        raise ValueError("材料中的 Markdown 代码块未闭合")
    return "".join(result)


def document(compiled, review):
    draft = compiled.draft

    def cell(text):
        return " ".join(text.splitlines()).replace("|", "\\|")

    def cite(refs):
        return "、".join(draft.sources[r].position for r in refs)

    lines = [
        "# " + draft.title,
        "",
        "题型：" + KIND_NAMES[draft.kind],
        "状态：可交付",
        "",
        "## 私有信息表与版本依据",
        "",
        f"{compiled.repository} @ {compiled.commit}",
        "",
        "| 编号 | 最终值 | 来源与依据 | 成稿位置 |",
        "| --- | --- | --- | --- |",
    ]
    for key in required(draft.kind):
        field = draft.fields[key]
        destination = {
            "C1": "版本依据",
            "C2": "阶段一公开材料",
            "C3": "阶段一公开材料",
            "C4": "阶段和提交",
            "C5": "私有评分与验证",
        }.get(key)
        if destination is None:
            destination = (
                "阶段一公开材料",
                "阶段二公开材料",
                "私有评分与验证",
                "阶段二公开材料与私有评分",
            )[int(key[-1]) - 1]
            if draft.coding and key[-1] == "2":
                destination = "阶段一公开材料"
        lines.append(
            f"| {key} | {cell(field.value)} | {field.source} {cell(cite(field.refs))} | {destination} |"
        )
    lines.extend(["", "## 阶段和提交", ""])
    for _, title, minutes, caps in profile(draft.kind):
        lines.append(f"- {title} {minutes} 分钟，开放 " + "、".join(sorted(caps)))
    lines.extend(
        [
            "",
            "## 阶段一公开材料",
            "",
            fragment(draft.first),
            "",
            "## 阶段二公开材料",
            "",
        ]
    )
    for i, q in enumerate(draft.questions, 1):
        lines.extend([f"### Q{i}：" + q.title, "", fragment(q.body), ""])
    lines.extend(["## 私有评分与验证", ""])
    for i, q in enumerate(draft.questions, 1):
        lines.extend([f"### Q{i}", "", fragment(q.reference), ""])
        for check in q.checks:
            lines.append(
                f"- {check.name}（{check.key}）预期观测 "
                + json.dumps(check.expected, ensure_ascii=False)
            )
        for mark in q.marks:
            lines.append(
                f"- {mark.key} · {mark.points} 分　{fragment(mark.anchor)}（{cite(mark.refs)}）"
            )
    if draft.coding:
        lines.extend(["", "### 业务与过程", "", fragment(draft.tests.cap_basis)])
        for case in draft.tests.criteria:
            scope = "公开" if case.public else "私有"
            lines.append(f"- {case.name} · {case.max} 分（{scope}，{case.key}）")
        lines.extend([f"- {label} · {maximum} 分" for _, maximum, label in PROCESS])
    lines.extend(["", "## 审核记录", "", fragment(review), ""])
    return "\n".join(lines)


def pack(compiled, task, item, review):
    if not review.strip():
        raise ValueError("缺少审核记录")
    # Load exactly the platform's original packer. No paths or code from a ZIP.
    spec = importlib.util.spec_from_file_location(
        "vibeeval_packer", SKILL / "scripts/pack_question.py"
    )
    packer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(packer)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        question = root / "QUESTION.md"
        materials = root / "materials"
        materials.mkdir()
        output = root / "item.zip"
        question.write_bytes(document(compiled, review).encode())
        (materials / "vibeeval-release.json").write_bytes(
            json.dumps(
                compiled.release,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode()
        )
        packer.pack(
            SimpleNamespace(
                task=task,
                item=item,
                kind=compiled.draft.kind,
                title=compiled.draft.title,
                repository=compiled.repository,
                version=compiled.commit,
                question=question,
                materials=materials,
                output=output,
            )
        )
        raw = output.read_bytes()
        read_package(raw)
        return raw


def observation_driver(draft):
    from app.authoring.native import PythonCase, driver_bundle

    return python_scenarios.DRIVER + driver_bundle(
        c for q in draft.questions for c in q.checks if isinstance(c, PythonCase)
    )
