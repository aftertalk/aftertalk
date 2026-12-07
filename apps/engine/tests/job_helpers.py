"""A job request as web sends it, and a fake web that records the engine's callbacks."""

import copy
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from aftertalk.api.callback import SIGNATURE_HEADER, TIMESTAMP_HEADER, CallbackTiming, WebCallbacks, sign, verify
from aftertalk.api.contract import JobRequest

SECRET = "test-callback-secret"
WEB_URL = "http://web.test:3000"
JOB_ID = "33333333-3333-4333-8333-333333333399"
REPO_FIXTURE = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "fixed-result.json"

SPEECH_KEY = "sk-speech-plaintext-key"
LLM_KEY = "sk-llm-plaintext-key"
DIARIZATION_KEY = "pyannote-plaintext-key"
HEADER_SECRET = "header-plaintext-value"

ROOT_BILLING = "11111111-1111-4111-8111-111111111101"
CHILD_INVOICE = "11111111-1111-4111-8111-111111111102"
LEAF_COMPLAINT = "11111111-1111-4111-8111-111111111103"
ROOT_OTHER = "11111111-1111-4111-8111-111111111104"
TEMPLATE_ID = "22222222-2222-4222-8222-222222222201"
FIELD_IDS = [f"22222222-2222-4222-8222-22222222221{n}" for n in range(4)]

_REQUEST: dict[str, Any] = {
    "job_id": JOB_ID,
    "attempt": 2,
    "call_id": "44444444-4444-4444-8444-444444444401",
    "audio_sha256": "ab" * 32,
    "cache_namespace": "55555555-5555-4555-8555-555555555501",
    "settings": {
        "allowed_languages": ["pl", "en"],
        "speech": {
            "adapter": "openai-compatible",
            "base_url": "https://api.openai.com/v1",
            "api_key": SPEECH_KEY,
            "model": "whisper-1",
        },
        "channel_roles": {"channel_0": "Konsultant", "channel_1": "Klient"},
        "diarization": {"adapter": "pyannote-ai", "base_url": "https://api.pyannote.ai/v1", "api_key": DIARIZATION_KEY},
        "llm": {
            "adapter": "openai-compatible",
            "preset": "openai",
            "base_url": "https://api.openai.com/v1",
            "api_key": LLM_KEY,
            "model": "gpt-4o-mini",
            "extra_headers": {"X-Team": HEADER_SECRET},
        },
        "analyses": [
            {"kind": "summary"},
            {
                "kind": "call_reason",
                "taxonomy": [
                    {
                        "id": ROOT_BILLING,
                        "name": "Rozliczenia",
                        "description": "Faktury i płatności",
                        "children": [
                            {
                                "id": CHILD_INVOICE,
                                "name": "Faktura",
                                "children": [{"id": LEAF_COMPLAINT, "name": "Reklamacja faktury"}],
                            }
                        ],
                    },
                    {"id": ROOT_OTHER, "name": "Inne"},
                ],
            },
            {
                "kind": "scorecard",
                "template_id": TEMPLATE_ID,
                "fields": [
                    {
                        "id": FIELD_IDS[0],
                        "label": "Powitanie",
                        "prompt": "Did the agent greet?",
                        "answer_type": "boolean",
                    },
                    {"id": FIELD_IDS[1], "label": "Ocena", "prompt": "Rate the call 1-5.", "answer_type": "numeric"},
                    {
                        "id": FIELD_IDS[2],
                        "label": "Wynik",
                        "prompt": "How did it end?",
                        "answer_type": "choice",
                        "options": ["resolved", "open"],
                    },
                    {"id": FIELD_IDS[3], "label": "Uwagi", "prompt": "Anything else?", "answer_type": "text"},
                ],
            },
        ],
    },
}


def request_dict() -> dict[str, Any]:
    return copy.deepcopy(_REQUEST)


def job_request(**changes: Any) -> JobRequest:
    return JobRequest.model_validate({**request_dict(), **changes})


def signed(body: bytes, *, path: str = "/jobs", timestamp: int | None = None, secret: str = SECRET) -> dict[str, str]:
    """The headers web sends with `POST /jobs`."""
    stamp = int(time.time()) if timestamp is None else timestamp
    return {
        TIMESTAMP_HEADER: str(stamp),
        SIGNATURE_HEADER: sign(secret, stamp, "POST", path, body),
        "Content-Type": "application/json",
    }


Answer = Callable[[int], httpx.Response | Exception]


def status(code: int) -> Answer:
    return lambda _: httpx.Response(code)


def sequence(*answers: int | Exception) -> Answer:
    """One answer per call, the last one repeated: a status code, or an exception to raise."""

    def answer(n: int) -> httpx.Response | Exception:
        item = answers[min(n, len(answers) - 1)]
        return item if isinstance(item, Exception) else httpx.Response(item)

    return answer


class FakeWeb:
    """Web's two internal routes as a mock transport. It records every call and checks its signature."""

    def __init__(self, progress: Answer = status(204), result: Answer = status(200)) -> None:
        self.progress = progress
        self.result = result
        self.heartbeats: list[dict[str, Any]] = []
        self.results: list[dict[str, Any]] = []
        self.result_headers: list[httpx.Headers] = []
        self.bad_signatures = 0
        self.other_paths: list[str] = []
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        body = request.content
        path = request.url.path
        headers = request.headers
        ok = request.url.host == "web.test" and verify(
            SECRET, request.method, path, body, headers.get(TIMESTAMP_HEADER), headers.get(SIGNATURE_HEADER)
        )
        if not ok:
            self.bad_signatures += 1
        if path.endswith("/progress"):
            self.heartbeats.append(json.loads(body))
            answer = self.progress(len(self.heartbeats) - 1)
        elif path.endswith("/result"):
            self.results.append(json.loads(body))
            self.result_headers.append(headers)
            answer = self.result(len(self.results) - 1)
        else:
            self.other_paths.append(path)
            answer = httpx.Response(404)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def callbacks(self, timing: CallbackTiming | None = None, **kwargs: Any) -> WebCallbacks:
        from aftertalk.api.callback import make_client

        return WebCallbacks(
            make_client(self.transport), web_url=WEB_URL, secret=SECRET, timing=timing or FAST, **kwargs
        )


# Milliseconds, so a test never waits for real seconds.
FAST = CallbackTiming(
    heartbeat_interval_s=0.01, result_resend_after_s=(0.01, 0.01), result_resend_every_s=0.01, result_budget_s=5.0
)
