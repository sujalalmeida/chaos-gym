"""Read-only access to local run evidence."""

from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from starlette.middleware.trustedhost import TrustedHostMiddleware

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

    return app
