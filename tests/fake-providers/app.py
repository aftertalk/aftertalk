"""Stands in for the speech, language-model and diarization providers (item 80a).

Answers the OpenAI-compatible `/v1/audio/transcriptions`, `/v1/chat/completions` and `/v1/models`, and the
pyannote.ai job flow (`/v1/media/input`, the upload, `/v1/diarize`, `/v1/jobs/{id}`), from JSON files in
`recordings/`. Each file is named after its key, the SHA-256 of:

- transcription and diarization: the uploaded audio bytes;
- chat: the canonical JSON of the request's `model` and `messages`.

A request without a recording gets a 500 that names the missing key. The model names `fail-500`, `fail-429` and
`slow` make a request fail or stall, for tests. In record mode (`record.py`) a missing recording is fetched from the
real provider, with the key from the developer's environment, and saved; every request must then carry the record
token as its API key, so that nobody else can spend the developer's key through it.

For tests and keyless demos only: no authentication, state kept in memory, never exposed outside the compose network.
"""

import asyncio
import hashlib
import hmac
import json
import os
import sys
import uuid
from collections import OrderedDict
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

RECORDINGS = Path(os.environ.get("FAKE_RECORDINGS_DIR") or Path(__file__).parent / "recordings")
SLOW_SECONDS = float(os.environ.get("FAKE_SLOW_SECONDS", "30"))
MAX_BODY_BYTES = 512 * 1024 * 1024
MAX_STATE = 1000  # uploads and jobs remembered at once; the oldest are forgotten
FAILURE_MODELS = ("fail-500", "fail-429", "slow")

app = FastAPI(title="Aftertalk fake providers", docs_url=None, redoc_url=None, openapi_url=None)


class _Bounded(OrderedDict[str, Any]):
    def __setitem__(self, key: str, value: Any) -> None:
        super().__setitem__(key, value)
        while len(self) > MAX_STATE:
            self.popitem(last=False)


_media: _Bounded = _Bounded()  # media:// address -> upload token
_uploads: _Bounded = _Bounded()  # upload token -> (audio key, the bytes in record mode until a job takes them)
_jobs: _Bounded = _Bounded()  # job id -> (audio key, bytes or None, the engine's /diarize body)
KINDS = ("transcription", "chat", "diarization")


# Keys and recordings


def audio_key(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def chat_key(model: Any, messages: Any) -> str:
    canonical = json.dumps(
        {"model": model, "messages": messages}, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _path(kind: str, key: str) -> Path:
    if kind not in KINDS or len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("not a recording kind and SHA-256 key")
    return RECORDINGS / f"{kind}-{key}.json"


def load(kind: str, key: str) -> dict[str, Any] | None:
    path = _path(kind, key)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def save(key: str, kind: str, model: str | None, status: int, body: Any, content_type: str) -> None:
    RECORDINGS.mkdir(parents=True, exist_ok=True)
    record = {"kind": kind, "model": model, "status": status, "content_type": content_type, "body": body}
    _path(kind, key).write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def replay(record: dict[str, Any]) -> Response:
    status = int(record.get("status", 200))
    body = record.get("body")
    if isinstance(body, str) and not str(record.get("content_type", "")).startswith("application/json"):
        return PlainTextResponse(body, status_code=status)
    return JSONResponse(body, status_code=status)


def error(status: int, message: str, code: str, **extra: Any) -> JSONResponse:
    headers = {"Retry-After": "1"} if status == 429 else None
    body = {"error": {"message": message, "type": "fake_providers", "code": code, **extra}}
    return JSONResponse(body, status_code=status, headers=headers)


def missing(kind: str, key: str) -> JSONResponse:
    print(f"fake-providers: no recording for {kind} {key}", file=sys.stderr, flush=True)
    return error(500, f"No recording for {kind} key {key}", "missing_recording", key=key)


async def failure(model: Any) -> JSONResponse | None:
    """The answer for a failure model, or None to go on (after the stall of `slow`)."""
    if model == "fail-500":
        return error(500, "Failure requested by the model name fail-500", "fail_500")
    if model == "fail-429":
        return error(429, "Rate limit requested by the model name fail-429", "rate_limit_exceeded")
    if model == "slow":
        await asyncio.sleep(SLOW_SECONDS)
    return None


async def read_body(request: Request) -> bytes | None:
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def parse_form(content_type: str, body: bytes) -> tuple[dict[str, list[str]], bytes | None, tuple[str, str] | None]:
    """The text fields, the `file` part's bytes, and its file name and content type."""
    message = BytesParser(policy=policy.HTTP).parsebytes(f"Content-Type: {content_type}\r\n\r\n".encode() + body)
    fields: dict[str, list[str]] = {}
    data, meta = None, None
    if not message.is_multipart():
        return fields, data, meta
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not isinstance(name, str):
            continue
        payload = part.get_payload(decode=True) or b""
        if name == "file":
            data, meta = payload, (part.get_filename() or "audio", part.get_content_type())
        else:
            fields.setdefault(name, []).append(payload.decode("utf-8", "replace"))
    return fields, data, meta


# Record mode: missing recordings are fetched from the real providers and saved.


def recording() -> bool:
    if os.environ.get("FAKE_RECORD") != "1":
        return False
    if not os.environ.get("FAKE_RECORD_TOKEN"):
        raise RuntimeError("record mode needs FAKE_RECORD_TOKEN")
    return True


@app.middleware("http")
async def record_token(request: Request, call_next: Any) -> Response:
    """In record mode only the holder of the token may spend the real keys. The upload address carries its own
    unguessable token and, like pyannote's presigned URL, gets no key."""
    path = request.url.path
    if recording() and path.startswith("/v1/") and not path.startswith("/v1/upload/"):
        expected = f"Bearer {os.environ['FAKE_RECORD_TOKEN']}".encode()
        if not hmac.compare_digest(request.headers.get("authorization", "").encode(), expected):
            return error(401, "Record mode: use the record token as the API key", "invalid_api_key")
    return await call_next(request)


def upstream(name: str) -> tuple[str, str]:
    base = os.environ.get(f"FAKE_UPSTREAM_{name}_URL", "https://api.pyannote.ai/v1" if name == "PYANNOTE" else "")
    key = os.environ.get(f"FAKE_UPSTREAM_{name}_KEY", "")
    if not base or not key:
        raise RuntimeError(f"record mode needs FAKE_UPSTREAM_{name}_URL and FAKE_UPSTREAM_{name}_KEY")
    return base.rstrip("/"), key


def _decoded(response: httpx.Response) -> tuple[Any, str]:
    content_type = response.headers.get("content-type", "application/json").split(";")[0]
    return (response.json() if content_type == "application/json" else response.text), content_type


async def record_transcription(key: str, fields: dict[str, list[str]], data: bytes, meta: tuple[str, str]) -> Response:
    base, secret = upstream("SPEECH")
    async with httpx.AsyncClient(timeout=600) as client:
        response = await client.post(
            f"{base}/audio/transcriptions",
            headers={"Authorization": f"Bearer {secret}"},
            data=fields,
            files={"file": (meta[0], data, meta[1])},
        )
    body, content_type = _decoded(response)
    if response.status_code == 200:
        save(key, "transcription", (fields.get("model") or [None])[0], 200, body, content_type)
    return replay({"status": response.status_code, "body": body, "content_type": content_type})


async def record_chat(key: str, payload: dict[str, Any]) -> Response:
    base, secret = upstream("LLM")
    async with httpx.AsyncClient(timeout=600) as client:
        response = await client.post(
            f"{base}/chat/completions", headers={"Authorization": f"Bearer {secret}"}, json=payload
        )
    body, content_type = _decoded(response)
    if response.status_code == 200:
        save(key, "chat", payload.get("model"), 200, body, content_type)
    return replay({"status": response.status_code, "body": body, "content_type": content_type})


async def record_diarization(key: str, data: bytes, engine_body: dict[str, Any]) -> Response:
    """The whole pyannote flow with the engine's own /diarize body (its model and options), on the real service."""
    base, secret = upstream("PYANNOTE")
    auth = {"Authorization": f"Bearer {secret}"}
    media = f"media://aftertalk-fake/{key[:32]}"
    step = "media/input"
    try:
        async with httpx.AsyncClient(timeout=600) as client:
            address = (await client.post(f"{base}/media/input", headers=auth, json={"url": media})).raise_for_status()
            step = "upload"  # the presigned URL carries a signature: never in an error or a log
            (await client.put(address.json()["url"], content=data)).raise_for_status()
            step = "diarize"
            body = {**engine_body, "url": media}
            job = (await client.post(f"{base}/diarize", headers=auth, json=body)).raise_for_status().json()["jobId"]
            step = "jobs"
            while True:
                result = (await client.get(f"{base}/jobs/{job}", headers=auth)).raise_for_status().json()
                if result.get("status") in ("succeeded", "failed", "canceled"):
                    break
                await asyncio.sleep(5)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        return error(502, f"Recording from pyannote failed at {step} (status {status})", "upstream_failed")
    if result.get("status") == "succeeded":
        save(key, "diarization", None, 200, result, "application/json")
    return JSONResponse(result)


# Routes


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/v1/models")
async def models() -> dict[str, Any]:
    names = set(FAILURE_MODELS)
    if RECORDINGS.is_dir():
        for path in RECORDINGS.glob("*.json"):
            model = json.loads(path.read_text(encoding="utf-8")).get("model")
            if isinstance(model, str):
                names.add(model)
    data = [{"id": name, "object": "model", "created": 0, "owned_by": "aftertalk-fake"} for name in sorted(names)]
    return {"object": "list", "data": data}


@app.post("/v1/audio/transcriptions")
async def transcriptions(request: Request) -> Response:
    body = await read_body(request)
    if body is None:
        return error(413, "Upload too large", "too_large")
    fields, data, meta = parse_form(request.headers.get("content-type", ""), body)
    if data is None or meta is None:
        return error(400, "The form has no file part", "invalid_request")
    if (answer := await failure((fields.get("model") or [None])[0])) is not None:
        return answer
    key = audio_key(data)
    if (record := load("transcription", key)) is not None:
        return replay(record)
    if recording():
        return await record_transcription(key, fields, data, meta)
    return missing("transcription", key)


@app.post("/v1/chat/completions")
async def chat(request: Request) -> Response:
    payload = await json_object(request)
    if isinstance(payload, Response):
        return payload
    if payload.get("stream"):
        return error(400, "The fake providers do not stream", "invalid_request")
    if (answer := await failure(payload.get("model"))) is not None:
        return answer
    key = chat_key(payload.get("model"), payload.get("messages"))
    if (record := load("chat", key)) is not None:
        return replay(record)
    if recording():
        return await record_chat(key, payload)
    return missing("chat", key)


async def json_object(request: Request) -> dict[str, Any] | Response:
    body = await read_body(request)
    if body is None:
        return error(413, "Body too large", "too_large")
    try:
        payload = json.loads(body)
    except ValueError:
        return error(400, "The body is not JSON", "invalid_request")
    if not isinstance(payload, dict):
        return error(400, "The body is not a JSON object", "invalid_request")
    return payload


@app.post("/v1/media/input")
async def media_input(request: Request) -> Response:
    payload = await json_object(request)
    if isinstance(payload, Response):
        return payload
    media = payload.get("url")
    if not isinstance(media, str) or not media.startswith("media://"):
        return error(400, "url must be a media:// address", "invalid_request")
    token = uuid.uuid4().hex
    _media[media] = token
    return JSONResponse({"url": f"{str(request.base_url).rstrip('/')}/v1/upload/{token}"})


@app.put("/v1/upload/{token}")
async def upload(token: str, request: Request) -> Response:
    if token not in _media.values():
        return error(404, "Unknown upload address", "not_found")
    body = await read_body(request)
    if body is None:
        return error(413, "Upload too large", "too_large")
    _uploads[token] = (audio_key(body), body if recording() else None)
    return Response(status_code=200)


@app.post("/v1/diarize")
async def diarize(request: Request) -> Response:
    payload = await json_object(request)
    if isinstance(payload, Response):
        return payload
    media = payload.get("url")
    token = _media.get(media) if isinstance(media, str) else None
    if token is None or token not in _uploads:
        return error(400, "Nothing was uploaded to this media address", "invalid_request")
    job = str(uuid.uuid4())
    key, data = _uploads[token]
    _uploads[token] = (key, None)  # the bytes move to the job, never held twice
    _jobs[job] = (key, data, payload)
    return JSONResponse({"jobId": job, "status": "created"})


@app.get("/v1/jobs/{job}")
async def job_status(job: str) -> Response:
    if job not in _jobs:
        return error(404, "Unknown job", "not_found")
    key, data, body = _jobs[job]
    if (record := load("diarization", key)) is not None:
        _jobs[job] = (key, None, body)
        return replay(record)
    if recording() and data is not None:
        answer = await record_diarization(key, data, body)
        if answer.status_code == 200:
            _jobs[job] = (key, None, body)
        return answer
    return missing("diarization", key)
