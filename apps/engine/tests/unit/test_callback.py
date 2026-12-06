import json
import time

import httpx
import pytest
from job_helpers import JOB_ID, SECRET, FakeWeb, sequence, status

from aftertalk.api.callback import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    CallbackTiming,
    make_client,
    sign,
    signed_headers,
    verify,
)
from aftertalk.api.contract import JobFailure, JobResult

VECTOR_PATH = f"/internal/jobs/{JOB_ID}/progress"
VECTOR_BODY = b'{"job_id":"33333333-3333-4333-8333-333333333399","step":"transcribe"}'
VECTOR_SIGNATURE = "cd8b410397fcb7b6f80b147e5f96f74395e639678f106cafb0b5af14e25b846f"
NOW = 1_700_000_000


def failed_result() -> JobResult:
    return JobResult(
        job_id=JOB_ID, attempt=1, status="failed", steps=[], error=JobFailure(step="transcribe", code="internal")
    )


def test_signature_vector_shared_with_web() -> None:
    assert sign(SECRET, NOW, "POST", VECTOR_PATH, VECTOR_BODY) == VECTOR_SIGNATURE
    assert sign(SECRET, str(NOW), "post", VECTOR_PATH, VECTOR_BODY) == VECTOR_SIGNATURE
    assert signed_headers(SECRET, "POST", VECTOR_PATH, VECTOR_BODY, now=NOW + 0.9) == {
        TIMESTAMP_HEADER: str(NOW),
        SIGNATURE_HEADER: VECTOR_SIGNATURE,
    }


def test_verify_accepts_the_vector_within_five_minutes() -> None:
    for now in (NOW, NOW + 300, NOW - 300):
        assert verify(SECRET, "POST", VECTOR_PATH, VECTOR_BODY, str(NOW), VECTOR_SIGNATURE, now=now)


@pytest.mark.parametrize(
    ("timestamp", "signature", "now", "body", "path", "method"),
    [
        (None, VECTOR_SIGNATURE, NOW, VECTOR_BODY, VECTOR_PATH, "POST"),
        (str(NOW), None, NOW, VECTOR_BODY, VECTOR_PATH, "POST"),
        (str(NOW), VECTOR_SIGNATURE, NOW + 301, VECTOR_BODY, VECTOR_PATH, "POST"),  # stale
        (str(NOW), VECTOR_SIGNATURE, NOW - 301, VECTOR_BODY, VECTOR_PATH, "POST"),  # from the future
        (str(NOW), VECTOR_SIGNATURE, NOW, VECTOR_BODY + b" ", VECTOR_PATH, "POST"),
        (str(NOW), VECTOR_SIGNATURE, NOW, VECTOR_BODY, VECTOR_PATH.replace("progress", "result"), "POST"),
        (str(NOW), VECTOR_SIGNATURE, NOW, VECTOR_BODY, VECTOR_PATH, "PUT"),
        (str(NOW), VECTOR_SIGNATURE.upper(), NOW, VECTOR_BODY, VECTOR_PATH, "POST"),
        (str(NOW), VECTOR_SIGNATURE[:-1], NOW, VECTOR_BODY, VECTOR_PATH, "POST"),
        (str(NOW), "é" * 64, NOW, VECTOR_BODY, VECTOR_PATH, "POST"),
        (f"{NOW}.0", VECTOR_SIGNATURE, NOW, VECTOR_BODY, VECTOR_PATH, "POST"),
        (f" {NOW}", VECTOR_SIGNATURE, NOW, VECTOR_BODY, VECTOR_PATH, "POST"),
        ("-1", VECTOR_SIGNATURE, NOW, VECTOR_BODY, VECTOR_PATH, "POST"),
        ("١٧٠٠٠٠٠٠٠٠", VECTOR_SIGNATURE, NOW, VECTOR_BODY, VECTOR_PATH, "POST"),
        ("", VECTOR_SIGNATURE, NOW, VECTOR_BODY, VECTOR_PATH, "POST"),
    ],
)
def test_verify_refuses(timestamp, signature, now, body, path, method) -> None:
    assert not verify(SECRET, method, path, body, timestamp, signature, now=now)


def test_verify_refuses_another_secret() -> None:
    assert not verify("other-secret", "POST", VECTOR_PATH, VECTOR_BODY, str(NOW), VECTOR_SIGNATURE, now=NOW)


def test_client_follows_no_redirect_and_ignores_the_environment() -> None:
    client = make_client()
    assert client.follow_redirects is False
    assert client.trust_env is False
    assert client.timeout == httpx.Timeout(30.0)


async def test_heartbeat_body_path_and_signature() -> None:
    web = FakeWeb()
    assert await web.callbacks().heartbeat(JOB_ID, "transcribe") is True
    assert web.heartbeats == [{"job_id": JOB_ID, "step": "transcribe"}]
    assert web.bad_signatures == 0 and web.other_paths == []


@pytest.mark.parametrize(("code", "goes_on"), [(204, True), (200, True), (409, False), (404, False), (500, True)])
async def test_heartbeat_answers(code: int, goes_on: bool) -> None:
    web = FakeWeb(progress=status(code))
    assert await web.callbacks().heartbeat(JOB_ID, "decode") is goes_on


@pytest.mark.parametrize("error", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")])
async def test_heartbeat_ignores_a_connection_error(error: Exception) -> None:
    web = FakeWeb(progress=sequence(error))
    assert await web.callbacks().heartbeat(JOB_ID, "decode") is True


class Schedule:
    """A clock that moves only when the sender waits."""

    def __init__(self) -> None:
        self.waits: list[float] = []
        self.time = 0.0

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.time += seconds

    def clock(self) -> float:
        return self.time


def real_timing_callbacks(web: FakeWeb, schedule: Schedule):
    return web.callbacks(CallbackTiming(), sleep=schedule.sleep, clock=schedule.clock)


async def test_result_is_sent_once_when_web_accepts_it() -> None:
    web, schedule = FakeWeb(), Schedule()
    result = failed_result()
    assert await real_timing_callbacks(web, schedule).send_result(result) == "delivered"
    assert schedule.waits == []
    assert len(web.results) == 1 and web.bad_signatures == 0
    assert JobResult.model_validate(web.results[0]) == result


async def test_result_is_resent_on_5xx_and_connection_errors_until_2xx() -> None:
    answers = sequence(500, httpx.ConnectError("refused"), 503, httpx.ReadTimeout("slow"), 502, 500, 200)
    web, schedule = FakeWeb(result=answers), Schedule()
    assert await real_timing_callbacks(web, schedule).send_result(failed_result()) == "delivered"
    assert schedule.waits == [2, 10, 30, 120, 300, 300]
    assert len(web.results) == 7 and web.bad_signatures == 0
    assert all(body == web.results[0] for body in web.results)


@pytest.mark.parametrize("code", [400, 401, 404, 409, 422])
async def test_a_4xx_result_is_not_resent(code: int) -> None:
    web, schedule = FakeWeb(result=status(code)), Schedule()
    assert await real_timing_callbacks(web, schedule).send_result(failed_result()) == "rejected"
    assert schedule.waits == [] and len(web.results) == 1


async def test_a_redirect_is_not_followed_and_not_resent() -> None:
    def redirect(_: int) -> httpx.Response:
        return httpx.Response(307, headers={"Location": "http://elsewhere.test/steal"})

    web, schedule = FakeWeb(result=redirect), Schedule()
    assert await real_timing_callbacks(web, schedule).send_result(failed_result()) == "rejected"
    assert len(web.results) == 1 and web.other_paths == []


async def test_result_sending_gives_up_after_an_hour() -> None:
    web, schedule = FakeWeb(result=status(503)), Schedule()
    assert await real_timing_callbacks(web, schedule).send_result(failed_result()) == "gave_up"
    assert schedule.waits == [2, 10, 30, 120] + [300] * 11
    assert schedule.time <= 3600 < schedule.time + 300
    assert len(web.results) == 16


async def test_every_send_is_signed_with_a_fresh_timestamp() -> None:
    wall = iter([NOW, NOW + 2, NOW + 12])
    web, schedule = FakeWeb(result=sequence(500, 500, 200)), Schedule()
    # FakeWeb checks freshness against the real clock, so check these signatures by hand.
    callbacks = web.callbacks(CallbackTiming(), sleep=schedule.sleep, clock=schedule.clock, now=lambda: next(wall))
    assert await callbacks.send_result(failed_result()) == "delivered"
    stamps = [headers[TIMESTAMP_HEADER] for headers in web.result_headers]
    assert stamps == [str(NOW), str(NOW + 2), str(NOW + 12)]
    body = json.dumps(web.results[0], separators=(",", ":")).encode()
    path = f"/internal/jobs/{JOB_ID}/result"
    signatures = [headers[SIGNATURE_HEADER] for headers in web.result_headers]
    assert signatures == [sign(SECRET, stamp, "POST", path, body) for stamp in stamps]
    assert len(set(signatures)) == 3


async def test_callbacks_use_the_real_clock_by_default() -> None:
    web = FakeWeb()
    await web.callbacks().send_result(failed_result())
    assert abs(int(web.result_headers[0][TIMESTAMP_HEADER]) - time.time()) < 5
