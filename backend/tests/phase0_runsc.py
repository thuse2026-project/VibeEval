"""Linux smoke test for the real process-bounded R2 sandbox, no database needed."""

import argparse
import hashlib
import os
import time
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import docker

from app.admin.paper_binding import PaperBindingError, check_image_available
from app.sandbox.runtime import SandboxOperationFailed
from app.stage_resources import StageSandboxRuntime
from app.stage_resources.types import WorkspaceView
from app.workspace.files import ReadOnlyFile
from examples.r2_exam import checked_source, source_files


def exercise(runtime, engine, image, folder):
    files = source_files(folder)
    expected = {path: checked_source(folder, path, sha) for path, sha in files.items()}
    key = "phase0-" + uuid4().hex
    view = WorkspaceView(
        session_id=key,
        status="provisioning",
        task_version_id="phase0",
        sandbox_resource_key=key,
        sandbox_image_ref=image,
        sandbox_backend_ref=runtime.settings[1],
        sandbox_id=None,
        admitted_at=int(time.time()),
        started_at=None,
        deadline_at=None,
        submitted_at=None,
        sandbox_deleted_at=None,
        lifecycle_error_code=None,
        lifecycle_error_at=None,
        allowed_files=tuple(files),
        read_only=True,
        file_sha256=files,
    )
    identity = runtime.ensure_bound(view)
    view = replace(view, sandbox_id=identity, status="in_progress")
    try:
        assert runtime.check_ready(view)
        actual = runtime.read_files(view)
        assert {path: content.encode() for path, content in actual.items()} == expected
        path = next(iter(files))
        try:
            runtime.save_file(view, path, files[path], "forbidden")
        except ReadOnlyFile:
            pass
        else:
            raise AssertionError("read-only save succeeded")
        wrong = {**files, path: hashlib.sha256(b"incorrect").hexdigest()}
        try:
            runtime.check_ready(replace(view, file_sha256=wrong))
        except SandboxOperationFailed:
            # Disambiguate a negative health check from an unavailable engine.
            assert runtime.check_ready(view)
        else:
            raise AssertionError("wrong snapshot accepted")
        print(folder, image, len(actual), "files, write denied, hash mismatch rejected")
    finally:
        closing = replace(view, status="submitting")
        try:
            runtime.close_workspace(closing)
        except SandboxOperationFailed:
            print("retrying workspace close")
            time.sleep(5)
            runtime.close_workspace(closing)
        volume = engine.volumes.get(key + "-data")
        if volume.attrs.get("Labels") != {
            "vibeeval.session": key,
            "vibeeval.image": image,
        }:
            raise ValueError("unexpected volume ownership")
        volume.remove()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument(
        "--folder", choices=("01-explore", "03-review"), default="01-explore"
    )
    args = parser.parse_args()
    if not __debug__ or os.getenv("VIBEEVAL_PHASE0_LIVE") != "1":
        raise RuntimeError("use an isolated Docker daemon and enable assertions")
    runtime = StageSandboxRuntime(backend_ref="phase0", docker_url=args.socket)
    resources = SimpleNamespace(sandbox=runtime)
    engine = docker.DockerClient(base_url=args.socket)
    try:
        check_image_available(resources, args.image)
        try:
            check_image_available(resources, "sha256:" + "0" * 64)
        except PaperBindingError as error:
            assert error.code == "SANDBOX_UNAVAILABLE"
            print("missing image rejected")
        else:
            raise AssertionError("unavailable image accepted")
        exercise(runtime, engine, args.image, args.folder)
    finally:
        engine.close()


if __name__ == "__main__":
    main()
