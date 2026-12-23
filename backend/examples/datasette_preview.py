"""Serve the existing R2 API and built preview on a single private origin."""

import os
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.agent_integration.window import WindowPolicy
from app.exam_flow.types import digest
from app.exams.postgres import PostgresEntryStore
from app.llm.config import load_settings
from examples.datasette_exam import create_app


def create_preview():
    app = create_app()
    app.state.stage_resources.agent_budget_overrides = {
        "max_model_calls": 64,
        "max_compactions": 8,
        "max_tool_calls": 128,
        "max_total_tokens": 1_500_000,
    }
    settings = load_settings()
    if (
        urlsplit(settings.base_url).hostname == "api.deepseek.com"
        and settings.model == "deepseek-flash"
    ):
        app.state.stage_resources.settings = replace(
            settings, thinking=True, max_output_tokens=8192
        )
        # Keep this preview bounded well below the provider's 1M-token window.
        app.state.stage_resources.agent_window_policy = WindowPolicy(
            context_window_tokens=131_072,
            safety_reserve_tokens=4096,
            soft_input_tokens=80_000,
            hard_input_tokens=110_000,
            soft_request_chars=256_000,
            hard_request_chars=440_000,
            compaction_input_chars=440_000,
        )
    flow = app.state.exam_flow
    definition = app.state.datasette_definition
    rehearsal_id = os.environ.get("VIBEEVAL_R2_DATASETTE_REHEARSAL_ID")
    rehearsal = None
    if rehearsal_id:
        if definition.key != "r2-four-stage":
            raise ValueError("Datasette rehearsal requires the four-stage R2 exam")
        stages = definition.stages[2:]
        rehearsal = definition.model_copy(
            update={
                "stages": stages,
                "title": "Datasette 第三、四题联调",
                "version": digest([stage.model_dump(mode="json") for stage in stages]),
            }
        )

    class PreviewEntry(PostgresEntryStore):
        def admit(self, token, browser):
            admitted = super().admit(token, browser)
            if not admitted["exam_info"]["id"].startswith("room_") and not flow.manages(
                admitted["session_id"]
            ):
                selected = definition
                if (
                    rehearsal is not None
                    and admitted["exam_info"]["id"] == rehearsal_id
                ):
                    selected = rehearsal
                flow.attach(admitted["session_id"], selected)
            return admitted

    app.state.entry = PreviewEntry(app.state.entry.factory)
    frontend = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="assets")

    @app.get("/vibeeval-icon.png", include_in_schema=False)
    def brand_icon():
        return FileResponse(frontend / "vibeeval-icon.png", media_type="image/png")

    def index():
        return FileResponse(
            frontend / "index.html", headers={"Cache-Control": "no-store"}
        )

    def model_status():
        settings = load_settings()
        return {"configured": bool(settings.model and settings.api_key)}

    def entry(mode: str = ""):
        if mode == "r2":
            return index()
        return RedirectResponse("/entry?mode=r2", headers={"Cache-Control": "no-store"})

    def workspace():
        return RedirectResponse("/r2-workspace", headers={"Cache-Control": "no-store"})

    @app.get("/favicon.svg", include_in_schema=False)
    def favicon():
        return FileResponse(frontend / "favicon.svg", media_type="image/svg+xml")

    app.add_api_route("/", index, methods=["GET"], include_in_schema=False)
    for path in ("/entry", "/entry/"):
        app.add_api_route(path, entry, methods=["GET"], include_in_schema=False)
    app.add_api_route("/workspace", workspace, methods=["GET"], include_in_schema=False)
    app.add_api_route("/r2-workspace", index, methods=["GET"], include_in_schema=False)
    for path in ("/admin", "/admin/login", "/admin/r2", "/admin/r2/{path:path}"):
        app.add_api_route(path, index, methods=["GET"], include_in_schema=False)
    app.add_api_route(
        "/r2-preview/model", model_status, methods=["GET"], include_in_schema=False
    )
    return app
