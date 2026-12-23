"""Run both trusted controls through the real runsc evaluator on staged images."""

import argparse
import json
import os
import runpy
from pathlib import Path

from app.grading import objective
from examples.curated_bank import (
    ROOT,
    reference_files,
    release_inputs,
    scoring_materials,
    staged_record,
)


def verify(item, record, url, failures):
    key = item.catalogue["question_id"]
    image = record["spec"]["image_ref"]
    stage = record["stage"]
    marking, rule = scoring_materials(item, image)
    if record != staged_record(item, image) or not objective.matches_archived_rule(
        rule,
        marking.objective_sha256,
        stage={**stage, "public_test_profile": rule["profile"]},
        spec=record["spec"],
    ):
        raise ValueError(f"{key}: different stage or workspace")
    results = {}
    for control, files in (
        ("baseline", item.files),
        ("reference", reference_files(item)),
    ):
        result = objective.evaluate(
            [{"path": path, "content": text} for path, text in files.items()],
            rule,
            image,
            url,
        )
        lost = {g["key"] for g in result["groups"] if not g["passed"]}
        expected = set() if control == "reference" else failures[key]
        if (
            result["status"] != "completed"
            or len(result["groups"]) != 7
            or lost != expected
            or result["score"] != 70 - 10 * len(expected)
        ):
            raise ValueError(
                f"{key}: {control} control failed ({result['status']}, {result['score']}, {sorted(lost)})"
            )
        results[control] = result["score"]
    return {
        "question": key,
        "image": image,
        "objective_sha256": rule["fingerprint"],
        **results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "manifest", type=Path, help="JSON from examples.curated_bank --base-image"
    )
    args = parser.parse_args()
    records = json.loads(args.manifest.read_bytes())
    url = os.environ["SANDBOX_DOCKER_URL"]
    if not url.startswith("unix://"):
        parser.error("local sandbox engine required")
    failures = runpy.run_path(str(ROOT / "maintainer/campus-r2/verify.py"))["FAILURES"]
    failures["booking-repair"] = {"adjacent", "cancel", "reverse", "mixed"}
    inputs = [item for item in release_inputs() if item.objective]
    if len(inputs) != 18 or not all(
        item.catalogue["question_id"] in records for item in inputs
    ):
        parser.error("expected all 18 coding workspaces")
    for item in inputs:
        key = item.catalogue["question_id"]
        if key == "booking-window":
            failures[key] = {g.key for g in item.objective.groups}
        print(json.dumps(verify(item, records[key], url, failures)), flush=True)
