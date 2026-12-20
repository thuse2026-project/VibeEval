"""Export allowlisted student materials or task-specific examiner uploads."""
import argparse
import json
import runpy
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BANK = ROOT / "backend/app/admin/booking_catalogue.json"
PROJECT = ROOT / "problems/python-debug-01"
PACK = ROOT / ".agents/skills/vibeeval-question-authoring/scripts/pack_question.py"
VERSION = "47a3e35774194b149446c3cc4dbf649bf74928bd"


def workspace(key):
    files = {"src/booking.py": (PROJECT / "src/booking.py").read_bytes()}
    if key == "booking-window":
        files["tests/test_window.py"] = (HERE / "window_public.py").read_bytes()
    elif key == "booking-repair":
        files["tests/test_public.py"] = (PROJECT / "tests/test_public.py").read_bytes()
        files["tests/test_candidate.py"] = b""
    return files


def write_zip(path, files):
    with ZipFile(path, "x") as archive:
        for name, data in files.items():
            archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)


def upload(item, task, output, document, files):
    sys.path.insert(0, str(ROOT / "backend"))
    from app.admin.authoring_package import read_package

    key = item["question_id"]
    with TemporaryDirectory() as folder:
        materials = Path(folder) / "materials"
        for name, data in files.items():
            path = materials / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        target = Path(folder) / "question.zip"
        runpy.run_path(str(PACK))["pack"](argparse.Namespace(
            task=task, item=key, title=item["title"], kind=item["kind"],
            repository="VibeEval", version=VERSION, question=document,
            materials=materials, output=target,
        ))
        data = target.read_bytes()
        manifest, _ = read_package(data)
        if manifest.item_key != key or manifest.task_id != task:
            raise ValueError("Unexpected task or question")
        with (output / (key + ".zip")).open("xb") as stream:
            stream.write(data)


def export(output, task=None):
    catalogue = json.loads(BANK.read_text(encoding="utf-8"))
    output.mkdir(parents=True, exist_ok=False)
    for item in catalogue:
        key = item["question_id"]
        document = HERE / key / "QUESTION.md"
        source = document.read_text(encoding="utf-8")
        first, rest = source.split("## 阶段一公开材料\n", 1)[1].split("## 阶段二公开材料\n")
        second = rest.split("## 私有评分与验证\n")[0]
        if first.strip() != item["questions"][0]["body"] or VERSION not in source:
            raise ValueError("Catalogue does not match " + key)
        public = workspace(key)
        private = {}
        if key in {"booking-window", "booking-repair"}:
            ref = (HERE / "window_reference.py" if key == "booking-window"
                   else HERE.parent / "python-debug-01/reference/booking.py")
            private["private/" + ref.name] = ref.read_bytes()
            private["private/checks.py"] = (HERE / "checks.py").read_bytes()
        if task:
            upload(item, task, output, document, public | private)
            continue
        folder = output / key
        folder.mkdir()
        for index, (phase, body) in enumerate(zip(item["phases"], [first, second]), 1):
            title = f"# {item['title']} · {phase['title']}（{phase['duration_seconds'] // 60} 分钟）"
            files = {"README.md": title + "\n\n" + body.strip() + "\n"}
            if index == 1:
                files.update(public)
            write_zip(folder / f"阶段{index}.zip", files)
        write_zip(folder / "仅考官.zip", {"QUESTION.md": document.read_bytes(), **private})
    if not task:
        (output / "使用说明.md").write_bytes((HERE / "README.md").read_bytes())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--task", help="Actual authoring task ID for private uploads")
    args = parser.parse_args()
    export(args.output, args.task)
