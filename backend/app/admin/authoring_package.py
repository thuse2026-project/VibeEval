"""Validate a single authored item without fetching repositories or extracting files."""

import hashlib
import json
import re
from io import BytesIO
from pathlib import PurePosixPath
from typing import Literal
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as CompressionError

from pydantic import BaseModel, ConfigDict, Field, ValidationError

VERSION_PREFIX = "authq_"
MAX_UPLOAD = 1024 * 1024
MAX_EXPANDED = 4 * MAX_UPLOAD
MAX_FILES = 64
MANIFEST_LIMIT = 8192
TYPE_FIELDS = {
    "repository_understanding": ("U1", "U2", "U3"),
    "code_review": ("R1", "R2", "R3"),
    "feature_extension": ("F1", "F2", "F3", "F4"),
    "bug_fix": ("B1", "B2", "B3", "B4"),
}
DOCUMENT_SECTIONS = (
    "私有信息表与版本依据",
    "阶段和提交",
    "阶段一公开材料",
    "阶段二公开材料",
    "私有评分与验证",
    "审核记录",
)


class PackageIdentity(BaseModel):
    task_id: str = Field(pattern=r"^author_[a-f0-9]{32}$")
    item_key: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")


class PackageManifest(PackageIdentity):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    schema_version: Literal[1]
    title: str = Field(min_length=1, max_length=120)
    kind: Literal[
        "repository_understanding", "code_review", "feature_extension", "bug_fix"
    ]
    repository: str = Field(min_length=1, max_length=512)
    source_version: str = Field(
        pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64}|sha256:[a-f0-9]{64})$"
    )


class PackageError(ValueError):
    def __init__(self, message: str, manifest: PackageIdentity | None = None):
        super().__init__(message)
        self.manifest = manifest


def _safe_name(name):
    path = PurePosixPath(name)
    return (
        len(name) <= 240
        and "\\" not in name
        and ":" not in name
        and not any(ord(c) < 32 for c in name)
        and not path.is_absolute()
        and path.as_posix() == name
        and ".." not in path.parts
        and (name in {"manifest.json", "QUESTION.md"} or name.startswith("materials/"))
    )


def _check_archive(archive):
    entries = archive.infolist()
    if len(entries) > MAX_FILES or sum(i.file_size for i in entries) > MAX_EXPANDED:
        raise PackageError("题目包解压内容过大或文件过多")
    if len({i.filename.casefold() for i in entries}) != len(entries):
        raise PackageError("题目包中存在重名文件")
    if any(
        i.is_dir()
        or not _safe_name(i.filename)
        or i.flag_bits & 1
        or i.compress_type not in {ZIP_STORED, ZIP_DEFLATED}
        or (i.external_attr >> 16) & 0o170000 == 0o120000
        for i in entries
    ):
        raise PackageError("题目包含不支持的路径、链接、加密或压缩格式")


def _read_manifest(archive):
    if "manifest.json" not in archive.namelist():
        raise PackageError("题目包缺少 manifest.json")
    if archive.getinfo("manifest.json").file_size > MANIFEST_LIMIT:
        raise PackageError("manifest.json 超出大小限制")
    raw = archive.read("manifest.json")
    try:
        identity = PackageIdentity.model_validate_json(raw)
    except ValidationError as error:
        raise PackageError("manifest.json 缺少有效的任务或题目编号") from error
    try:
        return PackageManifest.model_validate_json(raw)
    except ValidationError as error:
        fields = ", ".join(
            ".".join(map(str, issue["loc"])) or "JSON" for issue in error.errors()
        )
        raise PackageError(f"manifest.json 字段需检查：{fields}", identity) from error


def _check_document(archive, manifest):
    if "QUESTION.md" not in archive.namelist():
        raise PackageError("题目包缺少 QUESTION.md", manifest)
    try:
        document = archive.read("QUESTION.md").decode("utf-8-sig")
    except UnicodeError as error:
        raise PackageError("QUESTION.md 必须使用 UTF-8", manifest) from error
    sections = {}
    current = None
    fence = None
    for line in document.splitlines():
        line = line.strip()
        if line.startswith(("```", "~~~")):
            marker = line[0]
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
        if fence is not None:
            continue
        if line.startswith("## "):
            current = line[3:]
            if current in sections:
                raise PackageError(f"QUESTION.md 存在重复章节：{current}", manifest)
            sections[current] = []
        elif current is not None and line:
            sections[current].append(line)
    for section in DOCUMENT_SECTIONS:
        if not sections.get(section):
            raise PackageError(f"QUESTION.md 缺少或未填写「{section}」", manifest)
    header = document.split("\n## ", 1)[0]
    if [line.strip() for line in header.splitlines() if line.startswith("状态：")] != [
        "状态：可交付"
    ]:
        raise PackageError(
            "请先完成审核，并将 QUESTION.md 的状态写为「可交付」", manifest
        )
    fields = {}
    for line in sections[DOCUMENT_SECTIONS[0]]:
        cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip("|"))]
        if re.fullmatch(r"[CURFB][1-5]", cells[0]):
            if cells[0] in fields:
                raise PackageError(f"QUESTION.md 重复记录必备信息 {cells[0]}", manifest)
            fields[cells[0]] = len(cells) == 4 and all(cells)
    expected = ("C1", "C2", "C3", "C4", "C5", *TYPE_FIELDS[manifest.kind])
    missing = [key for key in expected if not fields.get(key)]
    if missing:
        raise PackageError(f"QUESTION.md 缺少必备信息：{', '.join(missing)}", manifest)


def question_version_id(fingerprint):
    return VERSION_PREFIX + fingerprint if fingerprint else None


def content_digest(manifest, files):
    metadata = manifest.model_dump(exclude={"task_id", "item_key"})
    entries = sorted((name, hashlib.sha256(data).hexdigest()) for name, data in files)
    return hashlib.sha256(
        json.dumps([metadata, entries], sort_keys=True).encode()
    ).hexdigest()


def read_package(data):
    manifest = None
    try:
        with ZipFile(BytesIO(data)) as archive:
            _check_archive(archive)
            manifest = _read_manifest(archive)
            _check_document(archive, manifest)
            fingerprint = content_digest(
                manifest,
                (
                    (name, archive.read(name))
                    for name in archive.namelist()
                    if name != "manifest.json"
                ),
            )
    except (
        BadZipFile,
        OSError,
        RuntimeError,
        EOFError,
        UnicodeError,
        CompressionError,
    ) as error:
        raise PackageError("无法读取题目 ZIP，请重新打包", manifest) from error
    return manifest, fingerprint
