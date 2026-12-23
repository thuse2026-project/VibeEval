"""Produce per-phase learner materials or private uploads for an examiner task."""
import argparse
import hashlib
import json
import re
import runpy
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BANK = ROOT / "backend/app/admin/campus_catalogue.json"
PACK = ROOT / ".agents/skills/vibeeval-question-authoring/scripts/pack_question.py"
PUBLIC = ROOT / "problems/campus-r2"
CODING = {"feature_extension", "bug_fix"}
EXPANSION = {"canteen", "meet", "press", "lost", "maker"}


def contents(path):
    return path.read_bytes().replace(b"\r\n", b"\n")


def snapshot(files):
    stream = b"".join(
        name.encode() + b"\0" + data + b"\0" for name, data in sorted(files.items())
    )
    return "sha256:" + hashlib.sha256(stream).hexdigest()


def materials(item):
    key = item["question_id"]
    if not re.fullmatch(r"[a-z]+-[a-z]+", key):
        raise ValueError(key)
    private = HERE / key
    source = PUBLIC / key
    document = contents(private / "QUESTION.md").decode()
    first, rest = document.split("## 阶段一公开材料\n", 1)[1].split("## 阶段二公开材料\n")
    second, grading = rest.split("## 私有评分与验证\n")
    if (
        not document.startswith("# " + item["title"] + "\n")
        or "\n状态：可交付\n" not in document
        or item["questions"] != [{"title": item["title"], "body": first.strip()}]
        or len(item["phases"]) != 2
        or not second.strip()
        or not grading.strip()
    ):
        raise ValueError("题面或阶段目录不一致 " + key)
    raw = {p.name: contents(p) for p in (source / "src").glob("*.py")}
    if not raw or snapshot(raw) != item["source_commit"] or snapshot(raw) not in document:
        raise ValueError("源码版本不一致 " + key)
    public = {"src/" + name: data for name, data in raw.items()}
    if item["kind"] in CODING:
        public["tests/test_public.py"] = contents(source / "tests/test_public.py")
    hidden = {"private/test_private.py": contents(private / "test_private.py")}
    if item["kind"] != "repository_understanding":
        ref = {p.name: contents(p) for p in (private / "reference").glob("*.py")}
        if ref.keys() != raw.keys() or snapshot(ref) not in document:
            raise ValueError("参考版不一致 " + key)
        hidden.update({"private/reference/" + name: data for name, data in ref.items()})
    return document, (first.strip(), second.strip()), public, hidden


def archive(path, entries):
    with ZipFile(path, "x") as z:
        for name, data in sorted(entries.items()):
            z.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)


def upload(item, task, output, document, entries):
    from app.admin.authoring_package import read_package

    key = item["question_id"]
    with TemporaryDirectory() as work:
        temp = Path(work)
        target = temp / "question.zip"
        md = temp / "QUESTION.md"
        md.write_bytes(document.encode())
        for name, data in entries.items():
            path = temp / "materials" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        runpy.run_path(str(PACK))["pack"](
            argparse.Namespace(
                task=task, item=key, title=item["title"], kind=item["kind"],
                repository="VibeEval", version=item["source_commit"],
                question=md, materials=temp / "materials", output=target,
            )
        )
        data = target.read_bytes()
        manifest, _ = read_package(data)
        if manifest.item_key != key or manifest.task_id != task:
            raise ValueError("任务或题目编号不匹配")
        with (output / (key + ".zip")).open("xb") as handle:
            handle.write(data)


def export(output, task=None, *, expansion=False, source_only=False):
    if source_only and task is not None:
        raise ValueError("源码素材与私有上传包应分开导出")
    if task is not None:
        if not re.fullmatch(r"author_[0-9a-f]{32}", task):
            raise ValueError("请使用考官端实际创建的任务编号")
        if str(ROOT / "backend") not in sys.path:
            sys.path.insert(0, str(ROOT / "backend"))
    items = json.loads(BANK.read_text(encoding="utf-8"))
    if expansion:
        items = [i for i in items if i["question_id"].split("-", 1)[0] in EXPANSION]
    bundles = [(item, materials(item)) for item in items]
    output.mkdir(parents=True, exist_ok=False)
    for item, (document, prompts, public, hidden) in bundles:
        if source_only:
            sources = {k: v for k, v in public.items() if k.startswith("src/")}
            archive(output / (item["question_id"] + ".zip"), sources)
            continue
        if task:
            upload(item, task, output, document, public | hidden)
            continue
        sub = output / item["question_id"]
        sub.mkdir()
        for n, (phase, body) in enumerate(zip(item["phases"], prompts, strict=True), 1):
            title = f"# {item['title']} · {phase['title']}（{phase['duration_seconds'] // 60} 分钟）"
            entries = {"README.md": title + "\n\n" + body + "\n"}
            if n == 1:
                entries.update(public)
            archive(sub / f"阶段{n}.zip", entries)
        archive(sub / "仅考官.zip", {"QUESTION.md": document, **hidden})
    if not task and not source_only:
        (output / "使用说明.md").write_bytes(contents(HERE / "README.md"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--expansion", action="store_true", help="仅导出扩至 40 题时新增的 20 题")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--task", help="考官端出题任务编号，提供时导出私有上传包")
    mode.add_argument("--source-only", action="store_true", help="每题仅导出在线命题用的源码 ZIP")
    args = parser.parse_args()
    export(args.output, args.task, expansion=args.expansion, source_only=args.source_only)
