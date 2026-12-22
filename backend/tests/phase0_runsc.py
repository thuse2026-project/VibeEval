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


def workspace(runtime, image, files, *, writable=()):
    key = "phase0-" + uuid4().hex
    return WorkspaceView(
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
        read_only=not writable,
        writable_files=writable,
        file_sha256={k: v for k, v in files.items() if k not in writable},
    )


def cleanup(runtime, engine, view):
    closing = replace(view, status="submitting")
    try:
        runtime.close_workspace(closing)
    except SandboxOperationFailed:
        print("retrying workspace close")
        time.sleep(5)
        runtime.close_workspace(closing)
    volume = engine.volumes.get(view.sandbox_resource_key + "-data")
    if volume.attrs.get("Labels") != {
        "vibeeval.session": view.session_id,
        "vibeeval.image": view.sandbox_image_ref,
    }:
        raise ValueError("unexpected volume ownership")
    volume.remove()


def freeze_while_writing(runtime, engine, image):
    """Check the old PID namespace is gone and the retained volume is stable."""
    from pathlib import Path

    repo = Path(__file__).resolve().parents[2] / "problems/python-debug-01"
    names = (
        "README.md",
        "requirements.txt",
        "src/main.py",
        "tests/test_public.py",
        "src/booking.py",
        "tests/test_candidate.py",
    )
    files = {
        path: hashlib.sha256((repo / path).read_bytes()).hexdigest() for path in names
    }
    view = workspace(runtime, image, files, writable=names[-2:])
    view = replace(view, sandbox_id=runtime.ensure_bound(view), status="in_progress")
    try:
        assert runtime.check_ready(view)
        obj = engine.containers.get(view.sandbox_id)
        obj.exec_run(
            [
                "python",
                "-I",
                "-c",
                "import time\nwith open('/workspace/tests/test_candidate.py','a') as f:\n while True:\n  f.write('# tick\\n');f.flush();time.sleep(.01)",
            ],
            user="1000:1000",
            detach=True,
        )
        time.sleep(0.3)
        assert runtime.read_file(view, "tests/test_candidate.py").startswith("# tick")
        closing = replace(view, status="submitting")
        runtime.close_workspace(closing)
        assert not engine.containers.list(all=True, filters={"id": view.sandbox_id})
        runtime.close_workspace(closing)

        def capture():
            return {
                f.path: f.content
                for f in runtime.export_volume(replace(closing, sandbox_id=None))
            }

        a = capture()
        assert set(a) == set(files) and a["tests/test_candidate.py"].startswith(
            "# tick"
        )
        assert a == capture()
        print("background writer stopped, retry and two exports stable")
    finally:
        cleanup(runtime, engine, view)


def exercise(runtime, engine, image, folder):
    files = source_files(folder)
    expected = {path: checked_source(folder, path, sha) for path, sha in files.items()}
    view = workspace(runtime, image, files)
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
        cleanup(runtime, engine, view)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument(
        "--folder",
        choices=("01-explore", "03-review", "python-debug-01"),
        default="01-explore",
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
        if args.folder == "python-debug-01":
            freeze_while_writing(runtime, engine, args.image)
        else:
            exercise(runtime, engine, args.image, args.folder)
    finally:
        engine.close()


if __name__ == "__main__":
    main()
