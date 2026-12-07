"""Signed HTTP between web and the engine (spec: items 59 and 60).

Both directions use one scheme. A request carries two headers: `X-Aftertalk-Timestamp` (Unix seconds)
and `X-Aftertalk-Signature`, the lowercase hex HMAC-SHA256 of `{timestamp}.{METHOD}.{path}.{raw body}`
keyed with `ENGINE_CALLBACK_SECRET`. `path` is the URL path alone, the body exactly the bytes sent.

`SignedRoute` checks an incoming request before its body is parsed. `WebCallbacks` sends the
heartbeat and the result to web. The secret and the signature are never logged or echoed.
"""

import asyncio
import hashlib
import hmac
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

import httpx
from fastapi import HTTPException, Request, Response
from fastapi.routing import APIRoute

from aftertalk.api.contract import Heartbeat, JobResult
from aftertalk.logging import log
from aftertalk.settings import get_settings

TIMESTAMP_HEADER = "X-Aftertalk-Timestamp"
SIGNATURE_HEADER = "X-Aftertalk-Signature"
MAX_CLOCK_SKEW_S = 300
REQUEST_TIMEOUT_S = 30.0

_TIMESTAMP = re.compile(r"[0-9]{1,12}", re.ASCII)
_SIGNATURE = re.compile(r"[0-9a-f]{64}", re.ASCII)

ResultDelivery = Literal["delivered", "rejected", "gave_up"]


def sign(secret: str, timestamp: int | str, method: str, path: str, body: bytes) -> str:
    message = f"{timestamp}.{method.upper()}.{path}.".encode() + body
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def signed_headers(secret: str, method: str, path: str, body: bytes, *, now: float | None = None) -> dict[str, str]:
    timestamp = int(time.time() if now is None else now)
    return {TIMESTAMP_HEADER: str(timestamp), SIGNATURE_HEADER: sign(secret, timestamp, method, path, body)}


def timestamp_is_fresh(timestamp: str | None, *, now: float | None = None) -> bool:
    """True for a well-formed timestamp within five minutes of now, in either direction."""
    if timestamp is None or not _TIMESTAMP.fullmatch(timestamp):
        return False
    return abs((time.time() if now is None else now) - int(timestamp)) <= MAX_CLOCK_SKEW_S


def verify(
    secret: str,
    method: str,
    path: str,
    body: bytes,
    timestamp: str | None,
    signature: str | None,
    *,
    now: float | None = None,
) -> bool:
    if not timestamp_is_fresh(timestamp, now=now):
        return False
    if signature is None or not _SIGNATURE.fullmatch(signature):
        return False
    return hmac.compare_digest(sign(secret, timestamp, method, path, body), signature)


# The largest request body the engine reads. A job request is settings and a taxonomy, a few kilobytes.
MAX_REQUEST_BYTES = 1024 * 1024


async def _read_capped(request: Request) -> bytes:
    """The raw body, or 413 when it is larger than the cap. Nothing past the cap is kept."""
    too_large = HTTPException(status_code=413, detail="Body too large")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_REQUEST_BYTES:
        raise too_large
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_REQUEST_BYTES:
            raise too_large
        chunks.append(chunk)
    return b"".join(chunks)


def _unauthorized() -> HTTPException:
    # One answer for every cause, so a caller without the secret learns nothing from it.
    return HTTPException(status_code=401, detail="Bad signature")


class SignedRoute(APIRoute):
    """A route that checks the signature over the raw bytes before FastAPI parses or validates the body.

    A dependency would run too late: FastAPI decodes the JSON first and answers 422 for a broken body.
    """

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def signed(request: Request) -> Response:
            timestamp = request.headers.get(TIMESTAMP_HEADER)
            signature = request.headers.get(SIGNATURE_HEADER)
            # The headers are checked before the body is read.
            if not timestamp_is_fresh(timestamp) or signature is None or not _SIGNATURE.fullmatch(signature):
                raise _unauthorized()
            body = await _read_capped(request)
            # Kept on the request, so the handler parses the same bytes.
            request._body = body  # noqa: SLF001
            secret = get_settings().engine_callback_secret
            if not verify(secret, request.method, request.url.path, body, timestamp, signature):
                raise _unauthorized()
            return await handler(request)

        return signed


@dataclass(frozen=True)
class CallbackTiming:
    """When the engine sends. Tests pass small numbers."""

    heartbeat_interval_s: float = 30.0
    # A result that did not arrive is sent again after these waits, then every `result_resend_every_s`,
    # until the next wait would pass `result_budget_s` since the first send.
    result_resend_after_s: tuple[float, ...] = (2.0, 10.0, 30.0, 120.0)
    result_resend_every_s: float = 300.0
    result_budget_s: float = 3600.0


class WebCallbacks:
    """Sends heartbeats and results to web. Every send is signed afresh."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        web_url: str,
        secret: str,
        timing: CallbackTiming = CallbackTiming(),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], float] = time.time,
    ) -> None:
        self._client = client
        self._web_url = web_url.rstrip("/")
        self._secret = secret
        self.timing = timing
        self.sleep = sleep
        self._clock = clock
        self._now = now

    async def _post(self, path: str, body: bytes) -> int | None:
        """The status code, or None when web could not be reached or did not answer in time."""
        headers = signed_headers(self._secret, "POST", path, body, now=self._now())
        headers["Content-Type"] = "application/json"
        try:
            response = await self._client.post(self._web_url + path, content=body, headers=headers)
        except httpx.HTTPError:
            return None
        return response.status_code

    async def heartbeat(self, job_id: UUID, step: str) -> bool:
        """False when web no longer waits for this job (409 or 404): the job must stop.

        A connection error, a timeout and any other status are ignored.
        """
        body = Heartbeat(job_id=job_id, step=step).model_dump_json().encode()
        status = await self._post(f"/internal/jobs/{job_id}/progress", body)
        return status not in (404, 409)

    async def send_result(self, result: JobResult) -> ResultDelivery:
        """Send the result until web answers. Only a connection error, a timeout or a 5xx is sent again."""
        body = result.model_dump_json().encode()  # serialised once; each send signs these bytes again
        path = f"/internal/jobs/{result.job_id}/result"
        fields = {"job_id": str(result.job_id), "attempt": result.attempt}
        started = self._clock()
        sends = 0
        while True:
            status = await self._post(path, body)
            sends += 1
            if status is not None and status < 500:
                if 200 <= status < 300:
                    return "delivered"
                log("error", f"web refused the result with status {status}", **fields)
                return "rejected"
            after = self.timing.result_resend_after_s
            wait = after[sends - 1] if sends <= len(after) else self.timing.result_resend_every_s
            if self._clock() - started + wait > self.timing.result_budget_s:
                log("error", f"result not delivered after {sends} sends, giving up", **fields)
                return "gave_up"
            log("warning", "result not delivered, sending again later", **fields)
            await self.sleep(wait)


def make_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """The client for calls to web: no redirects, no proxy or other settings from the environment."""
    return httpx.AsyncClient(transport=transport, follow_redirects=False, timeout=REQUEST_TIMEOUT_S, trust_env=False)
