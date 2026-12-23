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
    bind_release,
)
from app.admin.tinydb_binding import TINYDB_STAGES, bind_tinydb_version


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
        if manifest.item_key == TINYDB_STAGES.get(manifest.kind):
            if "materials/tinydb-binding.json" not in archive.namelist():
                return None
            return bind_tinydb_version(db, app, manifest, fingerprint, version, archive)
        has_reference = "materials/datasette-binding.json" in archive.namelist()
        stage_key = DATASETTE_STAGES.get(manifest.kind)
        snapshot = (
            manifest.source_version.startswith("sha256:")
            and manifest.repository.casefold() in {"datasette", "simonw/datasette"}
            and bool(os.getenv("VIBEEVAL_R2_RELEASE"))
        )
        if stage_key is None or (
            manifest.item_key != stage_key and not has_reference and not snapshot
        ):
            return None
        try:
            try:
                reference = _reference(archive, manifest, version)
            except PaperBindingError as error:
                if has_reference or error.code != "RELEASE_UNAVAILABLE" or not snapshot:
                    raise
                reference = None
            task = (
                archive.read("materials/README.md")
                .decode("utf-8")
                .replace("\r\n", "\n")
            )
            test = archive.read("materials/test_public.py")
            document = (
                archive.read("QUESTION.md").decode("utf-8-sig").replace("\r\n", "\n")
            )
            if reference is None or reference.source_commit.startswith("sha256:"):
                if manifest.repository.casefold() not in {
                    "datasette",
                    "simonw/datasette",
                }:
                    raise PaperBindingError("MATERIAL_MISMATCH", "source.repository")
                # A legacy alias may be mapped only by the trusted release configuration.
                return bind_release(
                    db,
                    app,
                    manifest.kind,
                    version=version,
                    title=manifest.title,
                    package={
                        "source": (
                            reference.source_commit
                            if reference
                            else manifest.source_version
                        ),
                        "reference": reference,
                        "task": task,
                        "interview": _interview(document),
                        "test": hashlib.sha256(test).hexdigest(),
                    },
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
