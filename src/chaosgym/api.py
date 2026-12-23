"""Read-only access to local run evidence."""

from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from starlette.middleware.trustedhost import TrustedHostMiddleware

from chaosgym.artifacts import ArtifactError, report_path
from chaosgym.comparison import Comparison, compare_runs
from chaosgym.core.models import RunResult
from chaosgym.history import HistoryError, HistoryStore
from chaosgym.results import RunStatus


def create_app(root: Path) -> FastAPI:
    store = HistoryStore(root)
    app = FastAPI(docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.middleware("http")
    async def private_response(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/runs")
    def runs(
        status: RunStatus | None = None,
        project: str | None = None,
        scenario: str | None = None,
        fault_type: str | None = None,
        limit: Annotated[int, Query(ge=1, le=1000)] = 20,
        offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
    ):
        try:
            rows = store.list_runs(
                status=status,
                project=project,
                scenario=scenario,
                fault_type=fault_type,
                limit=limit,
                offset=offset,
            )
        except HistoryError as error:
            raise HTTPException(503, "History unavailable") from error
        return {"runs": rows, "limit": limit, "offset": offset}

    def load(run_id: str) -> RunResult:
        try:
            path = report_path(root, run_id)
            if not path.is_file():
                raise HTTPException(404, "Run not found")
            return store.load(run_id)
        except (ArtifactError, OSError) as error:
            raise HTTPException(422, "Invalid run identifier or report") from error

    @app.get("/runs/{run_id}")
    def detail(run_id: str) -> RunResult:
        return load(run_id)

    @app.get("/runs/{run_id}/events")
    def events(
        run_id: str,
        operation: str | None = None,
        event_type: str | None = None,
        effect_id: str | None = None,
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        matched = [
            event
            for event in load(run_id).events
            if (operation is None or event.operation == operation)
            and (event_type is None or event.event_type == event_type)
            and (effect_id is None or event.effect_id == effect_id)
        ]
        return {
            "events": matched[offset : offset + limit],
            "total": len(matched),
            "limit": limit,
            "offset": offset,
        }

    @app.get("/runs/{run_id}/effects")
    def effects(
        run_id: str,
        kind: str | None = None,
        resource_id: str | None = None,
        operation_id: str | None = None,
    ):
        matched = [
            item
            for item in load(run_id).effects
            if (kind is None or item.kind == kind)
            and (resource_id is None or item.resource_id == resource_id)
            and (operation_id is None or item.operation_id == operation_id)
        ]
        return {"effects": matched, "total": len(matched)}

    @app.get("/compare")
    def compare(before: str, after: str) -> Comparison:
        left, right = load(before), load(after)
        try:
            return compare_runs(left, right)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    return app
