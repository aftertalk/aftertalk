from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from aftertalk.api.callback import SignedRoute, WebCallbacks, make_client
from aftertalk.api.contract import Heartbeat, JobAccepted, JobRequest, JobResult
from aftertalk.api.jobs import JobRegistry
from aftertalk.api.shared_models import add_shared_models
from aftertalk.api.stub_pipeline import make_stub_pipeline
from aftertalk.settings import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()  # fail at start, not on the first job, when a setting is missing
    async with make_client() as client:
        callbacks = WebCallbacks(client, web_url=settings.web_url, secret=settings.engine_callback_secret)
        # No real pipeline is wired to jobs yet: without the stub, `POST /jobs` answers 503.
        jobs = JobRegistry(callbacks, make_stub_pipeline() if settings.engine_stub_pipeline else None)
        app.state.jobs = jobs
        try:
            yield
        finally:
            await jobs.shutdown()


app = FastAPI(title="Aftertalk engine", lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
    # FastAPI's own answer repeats the rejected input, which for a job request holds provider keys.
    errors = [{"loc": list(error["loc"]), "msg": error["msg"], "type": error["type"]} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


def get_jobs(request: Request) -> JobRegistry:
    return request.app.state.jobs


# What the engine posts to web while and after a job runs. Declared as callbacks of `POST /jobs`, so both
# bodies are in openapi.json and web gets generated types and schemas for them.
web_callbacks = APIRouter()


@web_callbacks.post("{$request.header.x-aftertalk-web-url}/internal/jobs/{job_id}/progress", status_code=204)
def job_progress(job_id: UUID, body: Heartbeat) -> None: ...


@web_callbacks.post("{$request.header.x-aftertalk-web-url}/internal/jobs/{job_id}/result", status_code=200)
def job_result(job_id: UUID, body: JobResult) -> None: ...


# Every route of this router is signed by web; the signature is checked before the body is read as JSON.
signed = APIRouter(route_class=SignedRoute)


@signed.post(
    "/jobs",
    status_code=202,
    callbacks=web_callbacks.routes,
    responses={
        401: {"description": "Missing, stale or wrong signature"},
        409: {"description": "Already running this job"},
        503: {"description": "No pipeline in this engine; send the job again later"},
    },
)
async def post_jobs(body: JobRequest, jobs: JobRegistry = Depends(get_jobs)) -> JobAccepted:
    if jobs.pipeline is None:
        raise HTTPException(status_code=503, detail="No pipeline is available")
    if not jobs.start(body):
        raise HTTPException(status_code=409, detail="Job is already running")
    return JobAccepted(job_id=body.job_id)


app.include_router(signed)


def _openapi() -> dict:
    if app.openapi_schema is None:
        app.openapi_schema = add_shared_models(FastAPI.openapi(app))
    return app.openapi_schema


app.openapi = _openapi
