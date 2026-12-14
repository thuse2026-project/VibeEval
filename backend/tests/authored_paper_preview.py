"""Local authored-paper demo with a separate sample workspace per stage."""

import hashlib
import os
from pathlib import Path

from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from stage_resource_support import Sandbox
from test_paper_binding import BindingTests

from app.admin.authoring_bank import FixedPaperCatalogue
from app.db.config import get_database_url
from app.db.models import StageFileRevision, StageWorkspace
from app.submissions.storage import SnapshotStore
from examples import r2_exam


class PaperPreviewSandbox(Sandbox):
    # The base test double echoes commands with exit code zero. In a browser
    # preview report the runner as unavailable rather than certifying a pass.
    run_command = None

    def __init__(self, release_files):
        super().__init__()
        self.releases = {
            key + "-fixture": files for key, files in release_files.items()
        }
        for key, folder in (
            ("tinydb-understanding", "01-explore"),
            ("tinydb-review", "03-review"),
        ):
            self.releases[key + "-v1"] = {
                path: r2_exam.checked_source(folder, path, sha).decode()
                for path, sha in r2_exam.source_files(folder).items()
            }

    def initial_files(self, version, paths, hashes):
        files = self.releases[version]
        if set(files) != set(paths) or any(
            hashlib.sha256(files[path].encode()).hexdigest() != sha
            for path, sha in hashes.items()
        ):
            raise ValueError("Preview source does not match this version's manifest")
        return dict(files)

    def ensure_bound(self, view):
        if view.session_id not in self.volumes:
            self.volumes[view.session_id] = self.initial_files(
                view.task_version_id, view.allowed_files, view.file_sha256
            )
        return super().ensure_bound(view)

    def check_paper_image(self, image_ref):
        return bool(image_ref)


def site():
    ctx = BindingTests()
    ctx.setUp()
    sandbox = PaperPreviewSandbox(ctx.release_files)
    ctx.resources.sandbox = sandbox
    # The local preview keeps its database across restarts. Frozen code needs the
    # same lifetime, separate from both real exams and other preview databases.
    root = Path(__file__).resolve().parents[2]
    db_url = get_database_url()
    identity = f"{db_url.host}:{db_url.port}/{db_url.database}".encode()
    ctx.resources.snapshots = SnapshotStore(
        root
        / "runtime/examiner-preview/snapshots"
        / hashlib.sha256(identity).hexdigest()
    )
    # Opt-in recovery for a preview which never delivered its first file list.
    workspace = os.getenv("VIBEEVAL_PREVIEW_UNOPENED_WORKSPACE")
    if workspace:
        with ctx.factory() as db:
            row = db.get(StageWorkspace, workspace)
            seen = db.scalar(
                select(StageFileRevision.path)
                .where(StageFileRevision.workspace_id == workspace)
                .limit(1)
            )
            if (
                row is None
                or seen is not None
                or not row.sandbox_id
                or row.status != "active"
            ):
                raise ValueError("Workspace is not an unopened active preview")
            spec = row.spec_json
            sandbox.volumes[workspace] = sandbox.initial_files(
                spec["task_version"], spec["files"], spec["file_sha256"]
            )
            sandbox.containers[workspace] = row.sandbox_id
    app = ctx.app
    app.state.imported_question_bank.base = FixedPaperCatalogue.from_exam(
        ctx.exam, ctx.resources.specs
    )
    app.add_event_handler("shutdown", ctx.doCleanups)
    dist = root / "frontend/dist"
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    def index(rest=""):
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-store"})

    for route in (
        "/admin",
        "/admin/login",
        "/admin/submissions/{rest:path}",
        "/admin/r2",
        "/admin/r2/{rest:path}",
        "/entry",
        "/r2-workspace",
    ):
        app.add_api_route(route, index, methods=["GET"], include_in_schema=False)
    return app
