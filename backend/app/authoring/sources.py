"""Turn a user-selected ZIP or a GitHub commit into an inert UTF-8 snapshot.

Keep the metadata for omitted entries. Never unpack into a host directory,
invoke git or pass repository configuration to OpenCode.
"""

import hashlib
import io
import re
import stat
import time
from pathlib import PurePosixPath
from urllib.parse import quote, urlsplit
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as CompressionError

import httpx
from fastapi import HTTPException
from pydantic import Field, SecretStr

from app.authoring.draft import Strict
from app.authoring.images import files_hash
from app.db.models import AuthoringSource
from app.exam_flow.types import digest
from app.stage_resources.types import safe_path

ARCHIVE_BYTES = 16 * 1024**2
MAX_SOURCE_FILES = 1500
SOURCE_BYTES = 12 * 1024**2
NAME = re.compile(r"[\w./ +@-]{1,240}")
GITHUB_REPO = re.compile(
    r"(?:https://github\.com/)?([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_-][A-Za-z0-9._-]{0,99})/?"
)
RESTRICTED = {
    "agents.md",
    "claude.md",
    "opencode.json",
    "opencode.jsonc",
    "node_modules",
    "mcp.json",
    "skills",
    "plugins",
    "__pycache__",
    "venv",
    "id_rsa",
    "id_ed25519",
    "credentials",
    "credentials.json",
    "secrets",
    "secrets.json",
    "auth.json",
    "dist",
    "build",
    "vendor",
}
SECRETS = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|\b(?:ghp_|ghs_|github_pat_)[a-zA-Z0-9_]{20,}"
    r"|\bsk-[a-zA-Z0-9_-]{20,}|\bAKIA[A-Z0-9]{16}\b|https?://[^/\s:]{1,80}:[^/ @\s]{1,240}@"
    r"""|(?im:^\s*['"]?(?:api_key|access_token|password|secret_key|private_key)['"]?\s*[:=]\s*['"][^"'\r\n]{8,}['"])"""
)


def require(condition, message):
    if not condition:
        raise HTTPException(422, message)


def public_path(path):
    parts = path.lower().split("/")
    return bool(
        NAME.fullmatch(path)
        and all(
            part
            and not part.startswith(".")
            and part == part.strip()
            and part not in RESTRICTED
            and not part.endswith(
                (".pem", ".key", ".p12", ".pfx", ".env", ".jks", ".vibeeval-save")
            )
            for part in parts
        )
    )


def visible_text(text):
    return "\x00" not in text and not SECRETS.search(text)


def safe_material(value):
    """Check decoded values as well as JSON to catch escaped line breaks."""
    if isinstance(value, dict):
        return all(visible_text(k) and safe_material(v) for k, v in value.items())
    if isinstance(value, list):
        return all(safe_material(v) for v in value)
    return not isinstance(value, str) or visible_text(value)


def extract(raw, *, strip_root=False):
    """Return the selected text and a count of excluded entries by category."""
    require(0 < len(raw) <= ARCHIVE_BYTES, "源码 ZIP 不能超过 16 MiB")
    try:
        with ZipFile(io.BytesIO(raw)) as z:
            entries = z.infolist()
            require(
                len(entries) <= 4000
                and sum(f.file_size for f in entries) <= 48 * 1024**2,
                "源码 ZIP 展开超过 48 MiB 或条目超过 4000，请缩小范围",
            )
            prefix = {f.filename.split("/", 1)[0] for f in entries}
            if strip_root:
                require(
                    len(prefix) == 1 and all("/" in f.filename for f in entries),
                    "仓库压缩包目录不完整",
                )
            seen = set()
            files = {}
            excluded = {}
            size = 0
            for f in entries:
                path = f.filename.removesuffix("/")
                mode = stat.S_IFMT(f.external_attr >> 16)
                require(
                    safe_path(path)
                    and f.filename == f.orig_filename
                    and path.casefold() not in seen
                    and mode in (0, stat.S_IFREG, stat.S_IFDIR)
                    and not f.flag_bits & 1
                    and f.compress_type in {ZIP_STORED, ZIP_DEFLATED},
                    "源码包含不安全路径、重复名称、链接或不支持的条目",
                )
                seen.add(path.casefold())
                if f.is_dir():
                    continue
                if strip_root:
                    path = path.split("/", 1)[1]
                reason = None
                if not public_path(path):
                    reason = "restricted"
                elif f.file_size > 1048576:
                    reason = "large"
                else:
                    try:
                        content = z.read(f).decode("utf8")
                    except UnicodeDecodeError:
                        reason = "binary"
                    else:
                        if "\x00" in content:
                            reason = "binary"
                        elif not visible_text(content):
                            reason = "sensitive"
                if reason:
                    excluded[reason] = excluded.get(reason, 0) + 1
                    continue
                size += f.file_size
                require(
                    size <= SOURCE_BYTES and len(files) < MAX_SOURCE_FILES,
                    "可用源码超过 12 MiB 或 1500 个文件，请缩小范围",
                )
                files[path] = content
            require(files, "没有可用的 UTF-8 源码，请检查文件和私密配置")
            lower = {name.casefold() for name in files}
            require(
                not any(
                    p.as_posix().casefold() in lower
                    for name in files
                    for p in PurePosixPath(name).parents
                ),
                "文件与文件夹名称冲突",
            )
            return files, excluded
    except (
        BadZipFile,
        CompressionError,
        UnicodeError,
        ValueError,
        EOFError,
        NotImplementedError,
    ) as exc:
        raise HTTPException(422, "无法读取源码 ZIP，请检查格式和完整性") from exc


class Github(Strict):
    repository: str = Field(min_length=3, max_length=180)
    ref: str = Field(default="HEAD", max_length=140, pattern=r"^[A-Za-z0-9_.\-/]+$")
    token: SecretStr | None = None


def fetch_github(request: Github):
    match = GITHUB_REPO.fullmatch(request.repository)
    require(
        match
        and ".." not in request.ref
        and "//" not in request.ref
        and not request.ref.startswith("/"),
        "请填写 GitHub 仓库链接或 owner/repo，并指定有效的版本",
    )
    owner, name = match.groups()
    repo = owner + "/" + name.removesuffix(".git")
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "VibeEval-authoring/1",
    }
    if request.token is not None:
        token = request.token.get_secret_value()
        require(
            re.fullmatch("[A-Za-z0-9_-]{12,512}", token), "请使用只读的短期 GitHub 授权"
        )
        headers["Authorization"] = "Bearer " + token
    endpoint = "https://api.github.com/repos/" + repo
    try:
        with httpx.Client(
            timeout=25, trust_env=False, follow_redirects=False
        ) as client:
            found = client.get(
                endpoint + "/commits/" + quote(request.ref, safe=""), headers=headers
            )
            require(
                found.status_code == 200,
                "无法读取仓库或版本，请检查地址、授权范围和 GitHub 配额，或上传源码 ZIP",
            )
            version = found.json()["sha"]
            require(re.fullmatch("[0-9a-f]{40}", version), "未获得完整提交号")
            url = "https://codeload.github.com/" + repo + "/zip/" + version
            if request.token is not None:
                # A private zipball is a one-use download. Never forward credentials to a redirect.
                ticket = client.get(endpoint + "/zipball/" + version, headers=headers)
                url = ticket.headers.get("location", "")
                parts = urlsplit(url)
                require(
                    ticket.status_code == 302
                    and parts.scheme == "https"
                    and parts.netloc == "codeload.github.com",
                    "未获得允许的 GitHub 私有仓库下载地址",
                )
            data = bytearray()
            with client.stream("GET", url) as response:
                require(
                    response.status_code == 200,
                    "固定版本下载失败，请检查权限或上传源码 ZIP",
                )
                start = time.monotonic()
                for block in response.iter_bytes(65536):
                    require(
                        len(data) + len(block) <= ARCHIVE_BYTES
                        and time.monotonic() - start < 60,
                        "下载超时或仓库过大，请上传所需文件的源码 ZIP",
                    )
                    data.extend(block)
            return repo, version, bytes(data)
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        raise HTTPException(
            502, "GitHub 请求未完成，请稍后重试或上传源码 ZIP"
        ) from None


def source(owner, repository, raw, version=None, *, private=False):
    require(
        0 < len(repository) <= 150
        and re.fullmatch(r"[\w ./@+-]+", repository)
        and visible_text(repository),
        "请使用简短的仓库名，不要填写本机路径或凭据",
    )
    files, excluded = extract(raw, strip_root=version is not None)
    hashes = files_hash(files)
    return AuthoringSource(
        id="src_" + uuid4().hex,
        creator=owner,
        repository=repository,
        version=version or "sha256:" + hashlib.sha256(raw).hexdigest(),
        origin=("private_github" if private else "github") if version else "upload",
        manifest=dict(
            files=hashes,
            sha256=digest(hashes),
            excluded=excluded,
            bytes=sum(len(v.encode()) for v in files.values()),
        ),
        snapshot=files,
        created_at=int(time.time()),
    )


def summary(row, *, include_files=False):
    data = dict(
        id=row.id,
        repository=row.repository,
        version=row.version,
        origin=row.origin,
        count=len(row.manifest["files"]),
        sha256=row.manifest["sha256"],
        excluded=row.manifest["excluded"],
        bytes=row.manifest["bytes"],
        created_at=row.created_at,
    )
    if include_files:
        data["files"] = sorted(row.manifest["files"])
    return data


def selected(row, paths):
    require(
        1 <= len(paths) <= 200
        and len(set(paths)) == len(paths)
        and set(paths) <= row.manifest["files"].keys(),
        "请为考试选择 1 至 200 个不重复的可读文件",
    )
    scope = {path: row.snapshot[path] for path in paths}
    require(
        sum(len(x.encode()) for x in scope.values()) <= 8 * 1024**2,
        "选中的考试文件总量超过 8 MiB",
    )
    require(
        all(
            hashlib.sha256(data.encode()).hexdigest() == row.manifest["files"][path]
            for path, data in scope.items()
        ),
        "源码快照无法校验，请重新准备",
    )
    return scope
