"""Route validated single-question archives to their published exam resources."""

import hashlib
import json
import os
import re
from io import BytesIO
from zipfile import ZipFile

from pydantic import BaseModel, ConfigDict, ValidationError

from app.admin.authoring_package import question_version_id
from app.admin.paper_binding import (
    DATASETTE_STAGES,
    DatasetteImport,
    PaperBindingError,
    bind_datasette_version,
)
from app.admin.tinydb_binding import bind_understanding


class DatasetteReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: str
    source_commit: str
    files: tuple[str, ...]
    writable: tuple[str, ...]
    grading_profile: str


def _interview(document):
    match = re.search(
        r"^## 阶段二公开材料[ \t]*\n(.*?)(?=^## |\Z)", document, re.M | re.S
    )
    answers = re.findall(r"^- Q([12])[ \t]+(.+)$", match[1] if match else "", re.M)
    if [number for number, _ in answers] != ["1", "2"]:
        raise PaperBindingError("MATERIAL_MISMATCH", "candidate.interview")
    return tuple(body for _, body in answers)


def _reference(archive, manifest, version):
    try:
        approved = json.loads(os.getenv("VIBEEVAL_AUTHORING_DATASETTE_BINDINGS", "{}"))
        trusted = approved.get(version)
    except (ValueError, AttributeError) as exc:
        raise PaperBindingError("RELEASE_UNAVAILABLE", "binding.manifest") from exc

    if "materials/datasette-binding.json" in archive.namelist():
        parsed = DatasetteReference.model_validate_json(
            archive.read("materials/datasette-binding.json")
        )
        if parsed.source_commit == manifest.source_version:
            return parsed
        # Snapshot-form source versions need an explicit release attestation.
        if trusted is not None and parsed == DatasetteReference.model_validate(trusted):
            return parsed
        raise PaperBindingError("MATERIAL_MISMATCH", "source.commit")
    if trusted is not None:
        return DatasetteReference.model_validate(trusted)
    raise PaperBindingError("RELEASE_UNAVAILABLE", "binding.manifest")


def bind_import(db, app, manifest, fingerprint, content):
    version = question_version_id(fingerprint)
    with ZipFile(BytesIO(content)) as archive:
        if (
            manifest.kind == "repository_understanding"
            and manifest.item_key == "tinydb-understanding"
        ):
            if "materials/tinydb-binding.json" not in archive.namelist():
                return None
            return bind_understanding(db, app, manifest, fingerprint, version, archive)
        has_reference = "materials/datasette-binding.json" in archive.namelist()
        stage_key = DATASETTE_STAGES.get(manifest.kind)
        if stage_key is None or (manifest.item_key != stage_key and not has_reference):
            return None
        try:
            reference = _reference(archive, manifest, version)
            task = (
                archive.read("materials/README.md")
                .decode("utf-8")
                .replace("\r\n", "\n")
            )
            test = archive.read("materials/test_public.py")
            document = (
                archive.read("QUESTION.md").decode("utf-8-sig").replace("\r\n", "\n")
            )
            imported = DatasetteImport(
                question_version_id=version,
                kind=manifest.kind,
                title=manifest.title,
                task_text=task,
                interview=_interview(document),
                public_test_sha256=hashlib.sha256(test).hexdigest(),
                **reference.model_dump(),
            )
        except KeyError as exc:
            raise PaperBindingError("MATERIAL_MISMATCH", str(exc.args[0])) from exc
        except (UnicodeError, ValidationError) as exc:
            raise PaperBindingError("MATERIAL_MISMATCH", "binding.manifest") from exc
    return bind_datasette_version(db, app, imported)
