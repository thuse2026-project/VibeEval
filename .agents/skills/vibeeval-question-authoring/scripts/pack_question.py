"""Build the stable v1 upload ZIP for one question."""

import argparse
import json
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

KINDS = ("repository_understanding", "code_review", "feature_extension", "bug_fix")
MAX_UPLOAD = 1024 * 1024


def pack(args):
    if not re.fullmatch(r"author_[a-f0-9]{32}", args.task):
        raise ValueError("use the exact task ID from the VibeEval task page")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", args.item):
        raise ValueError("use a stable item key such as q1")
    if not re.fullmatch(
        r"(?:[a-f0-9]{40}|[a-f0-9]{64}|sha256:[a-f0-9]{64})", args.version
    ):
        raise ValueError("use a fixed Git commit or sha256 snapshot")
    title, repository = args.title.strip(), args.repository.strip()
    if not 1 <= len(title) <= 120 or not 1 <= len(repository) <= 512:
        raise ValueError("title and repository must be nonempty and within size limits")
    if not args.question.is_file() or args.question.stat().st_size > 4 * MAX_UPLOAD:
        raise ValueError("QUESTION.md is missing or too large")
    document = args.question.read_bytes()
    document.decode("utf-8-sig")
    manifest = {
        "schema_version": 1,
        "task_id": args.task,
        "item_key": args.item,
        "kind": args.kind,
        "title": title,
        "repository": repository,
        "source_version": args.version,
    }
    entries = {
        "manifest.json": json.dumps(manifest, ensure_ascii=False).encode("utf-8"),
        "QUESTION.md": document,
    }
    if args.materials:
        if not args.materials.is_dir() or args.materials.is_symlink():
            raise ValueError("materials must be an ordinary directory")
        total = sum(map(len, entries.values()))
        for path in sorted(args.materials.rglob("*")):
            if path.is_symlink():
                raise ValueError("material links are not supported")
            if path.is_file():
                name = "materials/" + path.relative_to(args.materials).as_posix()
                total += path.stat().st_size
                if len(entries) >= 64 or total > 4 * MAX_UPLOAD:
                    raise ValueError("materials exceed package limits")
                entries[name] = path.read_bytes()

    from io import BytesIO

    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            from zipfile import ZipInfo

            # Pin member timestamps so rerunning on identical input is idempotent.
            archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    if buffer.tell() > MAX_UPLOAD:
        raise ValueError("ZIP exceeds 1 MiB")
    with args.output.open("xb") as output:
        output.write(buffer.getvalue())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("task", "item", "title", "repository", "version"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--kind", choices=KINDS, required=True)
    parser.add_argument("--question", type=Path, required=True)
    parser.add_argument("--materials", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        pack(args)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(args.output.resolve())


if __name__ == "__main__":
    main()
