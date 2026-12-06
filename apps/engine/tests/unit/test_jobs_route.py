import asyncio
import json
import time
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from job_helpers import JOB_ID, LLM_KEY, SPEECH_KEY, FakeWeb, request_dict, signed

from aftertalk.api.app import app, get_jobs
from aftertalk.api.callback import MAX_REQUEST_BYTES, SIGNATURE_HEADER, TIMESTAMP_HEADER
from aftertalk.api.contract import JobRequest, JobResult
from aftertalk.api.jobs import JobRegistry, StepStart
from aftertalk.settings import get_settings

BODY = json.dumps(request_dict()).encode()


@pytest.fixture(autouse=True)
def fresh_settings() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def test_signed_request_without_a_pipeline_is_503(client: TestClient) -> None:
    res = client.post("/jobs", content=BODY, headers=signed(BODY))
    assert res.status_code == 503
    assert res.json() == {"detail": "No pipeline is available"}


def test_stub_flag_gives_the_engine_a_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    with TestClient(app):
        assert app.state.jobs.pipeline is None
    monkeypatch.setenv("ENGINE_STUB_PIPELINE", "1")
    get_settings.cache_clear()
    with TestClient(app):
        assert app.state.jobs.pipeline is not None


def _without(header: str) -> dict[str, str]:
    headers = signed(BODY)
    del headers[header]
    return headers


def _at(offset: int) -> dict[str, str]:
    return signed(BODY, timestamp=int(time.time()) + offset)


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param(lambda: {"Content-Type": "application/json"}, id="unsigned"),
        pytest.param(lambda: _without(TIMESTAMP_HEADER), id="no timestamp"),
        pytest.param(lambda: _without(SIGNATURE_HEADER), id="no signature"),
        pytest.param(lambda: _at(-400), id="stale"),
        pytest.param(lambda: _at(400), id="future"),
        pytest.param(lambda: signed(BODY, secret="another-secret"), id="wrong secret"),
        pytest.param(lambda: signed(BODY + b" "), id="signature of another body"),
        pytest.param(lambda: signed(BODY, path="/jobs/"), id="signature of another path"),
        pytest.param(lambda: {**signed(BODY), SIGNATURE_HEADER: "zz"}, id="malformed signature"),
        pytest.param(lambda: {**signed(BODY), TIMESTAMP_HEADER: "soon"}, id="malformed timestamp"),
    ],
)
def test_bad_signature_is_401(client: TestClient, headers) -> None:
    res = client.post("/jobs", content=BODY, headers=headers())
    assert res.status_code == 401
    assert res.json() == {"detail": "Bad signature"}


def test_a_body_over_the_cap_is_413_signed_or_not(client: TestClient) -> None:
    huge = b" " * (MAX_REQUEST_BYTES + 1)
    assert client.post("/jobs", content=huge, headers=signed(huge)).status_code == 413
    # Without well-formed headers nothing is read at all.
    assert client.post("/jobs", content=huge).status_code == 401


def test_tampered_body_is_401(client: TestClient) -> None:
    tampered = BODY.replace(b'"attempt": 2', b'"attempt": 3')
    assert tampered != BODY
    assert client.post("/jobs", content=tampered, headers=signed(BODY)).status_code == 401


@pytest.mark.parametrize("body", [b"{not json", b"{}", b"", b'{"job_id": 1}'])
def test_unsigned_invalid_body_is_401_not_422(client: TestClient, body: bytes) -> None:
    assert client.post("/jobs", content=body, headers={"Content-Type": "application/json"}).status_code == 401
    stale = signed(body, timestamp=int(time.time()) - 400)
    assert client.post("/jobs", content=body, headers=stale).status_code == 401


def test_signed_invalid_body_is_422_and_does_not_repeat_keys(client: TestClient) -> None:
    broken = request_dict()
    broken["settings"]["analyses"].append({"kind": "summary"})
    broken["callback_url"] = "http://elsewhere.example"
    body = json.dumps(broken).encode()
    res = client.post("/jobs", content=body, headers=signed(body))
    assert res.status_code == 422
    assert all(set(error) == {"loc", "msg", "type"} for error in res.json()["detail"])
    assert SPEECH_KEY not in res.text and LLM_KEY not in res.text

    res = client.post("/jobs", content=b"{not json", headers=signed(b"{not json"))
    assert res.status_code == 422


def test_healthz_needs_no_signature(client: TestClient) -> None:
    assert client.get("/healthz").status_code == 200


def test_openapi_documents_the_answers_and_both_callbacks() -> None:
    post = app.openapi()["paths"]["/jobs"]["post"]
    assert {"202", "401", "409", "422", "503"} <= set(post["responses"])
    callbacks = json.dumps(post["callbacks"])
    assert "/internal/jobs/{job_id}/progress" in callbacks and "/internal/jobs/{job_id}/result" in callbacks
    assert "Heartbeat" in callbacks and "JobResult" in callbacks


@pytest.fixture
async def running() -> AsyncIterator[tuple[httpx.AsyncClient, JobRegistry, FakeWeb, asyncio.Event]]:
    """The app in this event loop, with a pipeline that waits until the test releases it."""
    web = FakeWeb()
    release = asyncio.Event()

    async def pipeline(request: JobRequest, start_step: StepStart) -> JobResult:
        await start_step("decode")
        await release.wait()
        return JobResult.model_validate(
            {
                "job_id": str(request.job_id),
                "attempt": request.attempt,
                "status": "failed",
                "steps": [],
                "error": {"step": "decode", "code": "audio_unreadable"},
            }
        )

    jobs = JobRegistry(web.callbacks(), pipeline)
    app.dependency_overrides[get_jobs] = lambda: jobs
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://engine.test") as http:
            yield http, jobs, web, release
    finally:
        app.dependency_overrides.clear()
        await jobs.shutdown()


async def test_202_then_409_while_running_then_202_again(running) -> None:
    http, jobs, web, release = running
    res = await http.post("/jobs", content=BODY, headers=signed(BODY))
    assert res.status_code == 202
    assert res.json() == {"job_id": JOB_ID}

    res = await http.post("/jobs", content=BODY, headers=signed(BODY))
    assert res.status_code == 409
    assert res.json() == {"detail": "Job is already running"}

    other = {**request_dict(), "job_id": "33333333-3333-4333-8333-333333333301"}
    other_body = json.dumps(other).encode()
    assert (await http.post("/jobs", content=other_body, headers=signed(other_body))).status_code == 202

    release.set()
    await jobs.wait(JobRequest.model_validate(request_dict()).job_id)
    await jobs.wait(JobRequest.model_validate(other).job_id)
    assert sorted(result["job_id"] for result in web.results) == sorted([JOB_ID, other["job_id"]])
    assert web.bad_signatures == 0

    # A finished job is forgotten: web may send it again.
    assert (await http.post("/jobs", content=BODY, headers=signed(BODY))).status_code == 202


async def test_shutdown_cancels_running_jobs_and_sends_no_result(running) -> None:
    http, jobs, web, _ = running
    assert (await http.post("/jobs", content=BODY, headers=signed(BODY))).status_code == 202
    job_id = JobRequest.model_validate(request_dict()).job_id
    assert jobs.is_running(job_id)
    await jobs.shutdown()
    assert not jobs.is_running(job_id)
    assert web.results == []
