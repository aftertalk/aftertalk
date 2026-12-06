"""Running jobs, in this process (spec: item 61, as far as phase 3 goes).

One asyncio task per job, keyed by `job_id`. While a job runs, a heartbeat goes to web at the start of
each step and every 30 seconds; when web answers 409 or 404 the task is cancelled and no result is sent.
The engine keeps nothing after a task ends: web owns the queue and the retries.
"""

import asyncio
from collections.abc import Awaitable, Callable
from uuid import UUID

from aftertalk.api.callback import WebCallbacks
from aftertalk.api.contract import JobFailure, JobRequest, JobResult, StepReport
from aftertalk.logging import log
from aftertalk.models.errors import EngineError, ErrorCode

# Called by a pipeline at the start of each step, with the step's name.
StepStart = Callable[[str], Awaitable[None]]
Pipeline = Callable[[JobRequest, StepStart], Awaitable[JobResult]]

FIRST_STEP = "start"


class JobRegistry:
    def __init__(self, callbacks: WebCallbacks, pipeline: Pipeline | None) -> None:
        self._callbacks = callbacks
        # None until a pipeline exists: `POST /jobs` then answers 503.
        self.pipeline = pipeline
        self._tasks: dict[UUID, asyncio.Task[None]] = {}

    def is_running(self, job_id: UUID) -> bool:
        return job_id in self._tasks

    def start(self, request: JobRequest) -> bool:
        """Start the job. False when a job with this id is already running."""
        if self.pipeline is None:
            raise RuntimeError("no pipeline")
        if request.job_id in self._tasks:
            return False
        task = asyncio.create_task(self._run(request, self.pipeline), name=f"job-{request.job_id}")
        self._tasks[request.job_id] = task
        task.add_done_callback(lambda done: self._forget(request.job_id, done))
        return True

    def _forget(self, job_id: UUID, task: asyncio.Task[None]) -> None:
        if self._tasks.get(job_id) is task:
            del self._tasks[job_id]

    async def wait(self, job_id: UUID) -> None:
        """Return when the job's task has ended, however it ended."""
        task = self._tasks.get(job_id)
        if task is not None:
            await asyncio.wait([task])

    async def shutdown(self) -> None:
        """Cancel every running job and wait for the tasks to end. Web sends the jobs again."""
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks)

    async def _run(self, request: JobRequest, pipeline: Pipeline) -> None:
        fields = {"job_id": str(request.job_id), "attempt": request.attempt}
        step = FIRST_STEP
        job = asyncio.current_task()
        assert job is not None

        async def start_step(name: str) -> None:
            nonlocal step
            step = name
            if not await self._callbacks.heartbeat(request.job_id, name):
                withdraw()
                await asyncio.sleep(0)  # the cancellation lands here

        def withdraw() -> None:
            log("info", "web no longer waits for this job, stopping", step=step, **fields)
            job.cancel()

        async def beat() -> None:
            while True:
                await self._callbacks.sleep(self._callbacks.timing.heartbeat_interval_s)
                try:
                    wanted = await self._callbacks.heartbeat(request.job_id, step)
                except Exception as exc:
                    log("warning", f"heartbeat failed: {type(exc).__name__}", step=step, **fields)
                    continue
                if not wanted:
                    withdraw()
                    return

        heartbeats = asyncio.create_task(beat(), name=f"heartbeat-{request.job_id}")
        try:
            log("info", "job started", **fields)
            try:
                result = await pipeline(request, start_step)
            except Exception as exc:
                # The exception's type is logged, never its message: it can hold provider text.
                code: ErrorCode = exc.code if isinstance(exc, EngineError) else "internal"
                log("error", f"job failed: {type(exc).__name__}", step=step, error_code=code, **fields)
                result = JobResult(
                    job_id=request.job_id,
                    attempt=request.attempt,
                    status="failed",
                    steps=[StepReport(name=step, status="failed", error_code=code)],
                    error=JobFailure(step=step, code=code),
                )
            # Heartbeats go on while the result is sent, so a 409 or 404 stops the resending too.
            delivery = await self._callbacks.send_result(result)
            log("info", f"job ended: {result.status}, result {delivery}", **fields)
        except Exception as exc:
            log("error", f"job task failed: {type(exc).__name__}", step=step, error_code="internal", **fields)
        finally:
            heartbeats.cancel()
            await asyncio.wait([heartbeats])
