"""Exercise the real packer and keep private materials out of both student phases."""

import json
import runpy
import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from app.admin.authoring_package import read_package

ROOT = Path(__file__).resolve().parents[2]
CAMPUS = ROOT / "maintainer/campus-r2"
CATALOGUE = ROOT / "backend/app/admin/campus_catalogue.json"


class CampusPackages(unittest.TestCase):
    def test_student_archives_and_upload_versions(self):
        export = runpy.run_path(str(CAMPUS / "export.py"))["export"]
        items = json.loads(CATALOGUE.read_text(encoding="utf-8"))
        self.assertEqual(len(items), 32)
        self.assertEqual(len({i["source_commit"] for i in items}), 32)
        self.assertEqual(len({i["title"] for i in items}), 32)
        with TemporaryDirectory() as temp:
            root = Path(temp)
            export(root / "student")
            tasks = ["author_" + uuid4().hex for _ in range(2)]
            for task in tasks:
                export(root / task, task)
            versions = set()
            for item in items:
                key = item["question_id"]
                folder = root / "student" / key
                with self.subTest(question=key):
                    with ZipFile(folder / "阶段1.zip") as first:
                        self.assertIn("README.md", first.namelist())
                        self.assertIn(
                            item["questions"][0]["body"],
                            first.read("README.md").decode(),
                        )
                        files = set(first.namelist()) - {"README.md"}
                        allowed = {
                            "src/" + f.name
                            for f in (ROOT / "problems/campus-r2" / key / "src").glob(
                                "*.py"
                            )
                        }
                        if item["kind"] in {"feature_extension", "bug_fix"}:
                            allowed.add("tests/test_public.py")
                        self.assertEqual(files, allowed)
                    with ZipFile(folder / "阶段2.zip") as second:
                        self.assertEqual(second.namelist(), ["README.md"])
                        body = second.read("README.md").decode()
                        self.assertNotIn("私有评分与验证", body)
                        self.assertNotIn("test_private.py", body)
                    with ZipFile(folder / "仅考官.zip") as private:
                        self.assertIn("private/test_private.py", private.namelist())
                        self.assertIn("QUESTION.md", private.namelist())
                    hashes = set()
                    for task in tasks:
                        path = root / task / f"{key}.zip"
                        manifest, fingerprint = read_package(path.read_bytes())
                        self.assertEqual(manifest.task_id, task)
                        self.assertEqual(manifest.item_key, key)
                        self.assertEqual(manifest.source_version, item["source_commit"])
                        self.assertEqual(manifest.kind, item["kind"])
                        hashes.add(fingerprint)
                    self.assertEqual(len(hashes), 1)
                    versions.update(hashes)
            self.assertEqual(len(versions), 32)

    def test_expansion_has_five_per_kind_and_separate_source_archives(self):
        export = runpy.run_path(str(CAMPUS / "export.py"))["export"]
        items = json.loads(CATALOGUE.read_text(encoding="utf-8"))
        originals = {"library", "course", "shuttle"}
        added = {
            q["question_id"]: q
            for q in items
            if q["question_id"].split("-", 1)[0] not in originals
        }
        self.assertEqual(len(added), 20)
        self.assertEqual(
            sorted(Counter(q["kind"] for q in added.values()).values()), [5] * 4
        )
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source"
            private = root / "private"
            task = "author_" + uuid4().hex
            export(source, expansion=True, source_only=True)
            export(private, task, expansion=True)
            for folder in (source, private):
                self.assertEqual(
                    {p.name for p in folder.iterdir()}, {k + ".zip" for k in added}
                )
            for key, item in added.items():
                with self.subTest(question=key):
                    path = ROOT / "problems/campus-r2" / key / "src"
                    with ZipFile(source / (key + ".zip")) as z:
                        self.assertEqual(
                            z.namelist(),
                            sorted("src/" + p.name for p in path.glob("*.py")),
                        )
                        for name in z.namelist():
                            original = (path.parent / name).read_text(encoding="utf-8")
                            self.assertEqual(z.read(name).decode(), original)
                    manifest, _ = read_package((private / (key + ".zip")).read_bytes())
                    self.assertEqual(manifest.source_version, item["source_commit"])
            with self.assertRaises(ValueError):
                export(root / "invalid", task, source_only=True)
