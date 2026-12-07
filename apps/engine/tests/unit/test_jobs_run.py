"""A job from start to result against a fake web (spec: items 60 and 61)."""

import asyncio
import json

import httpx
import pytest
from job_helpers import (
    FAST,
    FIELD_IDS,
    JOB_ID,
    LLM_KEY,
    SPEECH_KEY,
    TEMPLATE_ID,
    FakeWeb,
    job_request,
    sequence,
    status,
)

from aftertalk.api.callback import CallbackTiming
from aftertalk.api.contract import JobRequest, JobResult
from aftertalk.api.jobs import JobRegistry, StepStart
from aftertalk.api.stub_pipeline import make_stub_pipeline, step_names
from aftertalk.logging import setup_logging
from aftertalk.models.errors import EngineError

STUB_STEPS = ["decode", "transcribe", "redact", "summary", "call_reason", "scorecard", "quotes"]


async def run(web: FakeWeb, pipeline, timing: CallbackTiming = FAST, request: JobRequest | None = None) -> JobRegistry:
    request = request or job_request()
    jobs = JobRegistry(web.callbacks(timing), pipeline)
    assert jobs.start(request) is True
    assert jobs.start(request) is False
    async with asyncio.timeout(5):
        await jobs.wait(request.job_id)
    assert not jobs.is_running(request.job_id)
    return jobs


def steps_seen(web: FakeWeb) -> list[str]:
    """The heartbeat steps in order, without the repeats the timer adds."""
    seen: list[str] = []
    for beat in web.heartbeats:
        if not seen or seen[-1] != beat["step"]:
            seen.append(beat["step"])
    return seen


async def test_stub_job_sends_heartbeats_then_one_result() -> None:
    web = FakeWeb()
    request = job_request()
    await run(web, make_stub_pipeline(step_delay_s=0.025), request=request)

    assert steps_seen(web) == STUB_STEPS == step_names(request)
    assert all(beat["job_id"] == JOB_ID for beat in web.heartbeats)
    # The 10 ms timer adds heartbeats between the step starts.
    assert len(web.heartbeats) > len(STUB_STEPS)
    assert web.bad_signatures == 0 and web.other_paths == []

    assert len(web.results) == 1
    result = JobResult.model_validate(web.results[0])
    assert str(result.job_id) == JOB_ID and result.attempt == request.attempt == 2
    assert result.status == "completed"
    assert [step.name for step in result.steps] == STUB_STEPS
    assert [analysis.kind for analysis in result.analyses or []] == ["summary", "call_reason", "scorecard"]
    scorecard = (result.analyses or [])[2]
    assert str(scorecard.template_id) == TEMPLATE_ID
    assert [str(answer.field_id) for answer in scorecard.result.fields] == FIELD_IDS
    sent = json.dumps(web.results[0])
    assert SPEECH_KEY not in sent and LLM_KEY not in sent


@pytest.mark.parametrize("code", [409, 404])
async def test_heartbeat_409_or_404_at_a_step_start_cancels_the_job(code: int) -> None:
    web = FakeWeb(progress=sequence(204, 204, code))
    await run(web, make_stub_pipeline(step_delay_s=0), timing=CallbackTiming(heartbeat_interval_s=60))
    assert [beat["step"] for beat in web.heartbeats] == ["decode", "transcribe", "redact"]
    assert web.results == []


@pytest.mark.parametrize("code", [409, 404])
async def test_heartbeat_409_or_404_from_the_timer_cancels_the_job(code: int) -> None:
    web = FakeWeb(progress=sequence(204, code))
    cancelled = False

    async def pipeline(request: JobRequest, start_step: StepStart) -> JobResult:
        nonlocal cancelled
        await start_step("transcribe")
        try:
            await asyncio.Event().wait()  # a step that never ends
        except asyncio.CancelledError:
            cancelled = True
            raise
        raise AssertionError("unreachable")

    await run(web, pipeline)
    assert cancelled
    assert [beat["step"] for beat in web.heartbeats] == ["transcribe", "transcribe"]
    assert web.results == []


async def test_heartbeat_connection_errors_and_other_statuses_are_ignored() -> None:
    answers = sequence(httpx.ConnectError("refused"), 500, httpx.ReadTimeout("slow"), 302, 204)
    web = FakeWeb(progress=answers)
    await run(web, make_stub_pipeline(step_delay_s=0.005))
    assert steps_seen(web) == STUB_STEPS
    assert len(web.results) == 1 and web.results[0]["status"] == "completed"


async def test_heartbeats_go_on_while_the_result_is_resent() -> None:
    web = FakeWeb(result=sequence(503, 503, 503, 200))
    timing = CallbackTiming(
        heartbeat_interval_s=0.005, result_resend_after_s=(0.03,), result_resend_every_s=0.03, result_budget_s=5
    )
    await run(web, make_stub_pipeline(step_delay_s=0), timing=timing)
    assert len(web.results) == 4
    # Seven at the step starts; the rest came from the timer during the three waits.
    assert len(web.heartbeats) > len(STUB_STEPS) + 3
    assert web.bad_signatures == 0


@pytest.mark.parametrize("code", [409, 404])
async def test_heartbeat_409_or_404_stops_the_resending(code: int) -> None:
    web = FakeWeb(result=status(503))
    web.progress = lambda _: httpx.Response(code if web.results else 204)
    timing = CallbackTiming(
        heartbeat_interval_s=0.005, result_resend_after_s=(0.5,), result_resend_every_s=0.5, result_budget_s=60
    )
    await run(web, make_stub_pipeline(step_delay_s=0), timing=timing)
    assert len(web.results) == 1  # cancelled during the first wait, long before the second send


async def test_giving_up_on_the_result_ends_the_job() -> None:
    web = FakeWeb(result=status(500))
    timing = CallbackTiming(
        heartbeat_interval_s=60, result_resend_after_s=(0.001, 0.001), result_resend_every_s=0.001, result_budget_s=0.02
    )
    await run(web, make_stub_pipeline(step_delay_s=0), timing=timing)
    assert len(web.results) >= 3


@pytest.mark.parametrize(
    ("error", "code"),
    [(RuntimeError("provider said: secret body"), "internal"), (EngineError("provider_auth"), "provider_auth")],
)
async def test_a_pipeline_exception_becomes_a_failed_result(
    error: Exception, code: str, capsys: pytest.CaptureFixture[str]
) -> None:
    setup_logging("info")

    async def pipeline(request: JobRequest, start_step: StepStart) -> JobResult:
        await start_step("decode")
        await start_step("transcribe")
        raise error

    web = FakeWeb()
    jobs = await run(web, pipeline)

    assert len(web.results) == 1
    result = JobResult.model_validate(web.results[0])
    assert result.status == "failed" and result.attempt == 2
    assert result.error is not None
    assert (result.error.step, result.error.code, result.error.message) == ("transcribe", code, None)
    assert "secret body" not in json.dumps(web.results[0])

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    failure = next(line for line in lines if line["level"] == "error")
    assert (failure["job_id"], failure["attempt"], failure["step"], failure["error_code"]) == (
        JOB_ID,
        2,
        "transcribe",
        code,
    )
    assert "secret body" not in json.dumps(lines)

    # The registry still takes jobs after a failure.
    assert jobs.start(job_request()) is True
    await jobs.shutdown()


async def test_a_failure_before_the_first_step_names_the_start() -> None:
    async def pipeline(request: JobRequest, start_step: StepStart) -> JobResult:
        raise ValueError("boom")

    web = FakeWeb()
    await run(web, pipeline)
    assert web.results[0]["error"] == {"step": "start", "code": "internal", "message": None}
