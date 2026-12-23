"""Check the staged release inputs for the campus and reservation question bank."""

import argparse
import hashlib
import json
import os
import re
import runpy
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from app.authoring.curated import Materials, compile_materials
from app.authoring.images import create_image, specification, validate_files
from app.exam_flow.types import digest
from examples.curated_objective import ObjectiveInputs, booking_groups, campus_groups

ROOT = Path(__file__).resolve().parents[2]
CATALOGUE = ROOT / "backend/app/admin"
BOOKING_SOURCE = "6c9fc6f71ec7e992c84a2a1f2fa99d47dcbec5c933f5a2085ec7b9c472e8733d"
BOOKING_WRITABLE = {
    "booking-window": ("src/booking.py",),
    "booking-repair": ("src/booking.py", "tests/test_candidate.py"),
}


@dataclass(frozen=True)
class ReleaseInput:
    catalogue: dict
    materials: Materials
    files: dict[str, str]
    writable: tuple[str, ...]
    objective: ObjectiveInputs | None


def release_inputs():
    for family in ("campus", "booking"):
        source = ROOT / "maintainer" / (family + "-r2")
        exporter = runpy.run_path(str(source / "export.py"))
        catalogue = json.loads((CATALOGUE / (family + "_catalogue.json")).read_bytes())
        for entry in catalogue:
            key = entry["question_id"]
            if not re.fullmatch(r"[a-z]+-[a-z]+", key):
                raise ValueError("invalid catalogue key")
            coding = entry["kind"] in {"feature_extension", "bug_fix"}
            objective = None
            if family == "campus":
                document, _, public, private = exporter["materials"](entry)
                paths = set(re.findall(r"仅可修改 `([^`]+)`", document))
                if len(paths) != int(coding) or not all(
                    p.startswith("src/") for p in paths
                ):
                    raise ValueError(f"编程阶段可编辑文件不一致 · {key}")
                writable = tuple(sorted(paths))
                if coding:
                    objective = campus_groups(
                        document,
                        public["tests/test_public.py"],
                        private["private/test_private.py"],
                    )
            else:
                document = (source / key / "QUESTION.md").read_text(encoding="utf-8")
                public = exporter["workspace"](key)
                origin = public["src/booking.py"].replace(b"\r\n", b"\n")
                version = exporter["VERSION"]
                if (
                    hashlib.sha256(origin).hexdigest() != BOOKING_SOURCE
                    or entry.get("source_commit", version) != version
                    or version not in document
                ):
                    raise ValueError(f"预约题源码版本不一致 · {key}")
                entry = {**entry, "source_commit": version}
                writable = BOOKING_WRITABLE.get(key, ())
                if coding:
                    public_tests = (
                        "tests/test_window.py"
                        if key == "booking-window"
                        else "tests/test_public.py"
                    )
                    objective = booking_groups(
                        key, public[public_tests], (source / "checks.py").read_bytes()
                    )
            files = {
                name: content.decode("utf-8").replace("\r\n", "\n")
                for name, content in public.items()
            }
            validate_files(files, writable)
            materials = compile_materials(entry, document)
            if bool(writable) != bool(materials.process):
                raise ValueError(f"阶段权限与题型不一致 · {key}")
            yield ReleaseInput(entry, materials, files, writable, objective)


def prepare_images(inputs, engine, base):
    """Stage candidate-only images. The resulting records grant no bank access."""
    records = {}
    for item in inputs:
        key = item.catalogue["question_id"]
        if key in records:
            raise ValueError(f"公共题号重复 · {key}")
        image = create_image(engine, base, item.files, item.writable)
        spec = specification(image, item.files, item.writable)
        stage = item.materials.stage(item.catalogue, spec)
        records[key] = {
            "source_commit": item.catalogue["source_commit"],
            "stage": stage.model_dump(mode="json"),
            "spec": spec.model_dump(mode="json"),
            "materials_sha256": digest(
                {
                    "phases": item.materials.phases,
                    "criteria": [
                        rule.model_dump(mode="json") for rule in item.materials.criteria
                    ],
                    "process": [
                        rule.model_dump(mode="json")
                        for rule in item.materials.process or ()
                    ],
                    "objective": asdict(item.objective) if item.objective else None,
                }
            ),
        }
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-image", help="Approved immutable Python image ID for staging workspaces"
    )
    parser.add_argument(
        "--question", action="append", help="Stage only selected catalogue keys"
    )
    args = parser.parse_args()
    inputs = list(release_inputs())
    if args.question:
        keys = set(args.question)
        inputs = [item for item in inputs if item.catalogue["question_id"] in keys]
        if len(inputs) != len(keys):
            parser.error("unknown catalogue question")
    if args.base_image:
        from docker import DockerClient

        url = os.getenv("SANDBOX_DOCKER_URL", "unix:///var/run/docker.sock")
        with closing(DockerClient(base_url=url, timeout=50)) as engine:
            print(
                json.dumps(
                    prepare_images(inputs, engine, args.base_image), ensure_ascii=True
                )
            )
    else:
        print(
            f"Verified phase materials, marking and workspace files for {len(inputs)} questions."
        )
