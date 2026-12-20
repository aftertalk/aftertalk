"""Stands in for the speech, language-model and diarization providers (item 80a).

Answers the OpenAI-compatible `/v1/audio/transcriptions`, `/v1/chat/completions` and `/v1/models`, and the
pyannote.ai job flow (`/v1/media/input`, the upload, `/v1/diarize`, `/v1/jobs/{id}`), from JSON files in
`recordings/`. Each file is named after its key, the SHA-256 of:

- transcription and diarization: the uploaded audio bytes;
- chat: the canonical JSON of the request's `model` and `messages`.

A request without a recording gets a 500 that names the missing key. The model names `fail-500`, `fail-429` and
`slow` make a request fail or stall, for tests. In record mode (`record.py`) a missing recording is fetched from the
real provider, with the key from the developer's environment, and saved.

For tests and keyless demos only: no authentication, state kept in memory, never exposed outside the compose network.
"""

import asyncio
import hashlib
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
_uploads: _Bounded = _Bounded()  # upload token -> audio key (and, in record mode, the bytes)
_jobs: _Bounded = _Bounded()  # job id -> audio key


# Keys and recordings


def audio_key(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def chat_key(model: Any, messages: Any) -> str:
    canonical = json.dumps(
        {"model": model, "messages": messages}, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _path(key: str) -> Path:
    if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("not a SHA-256 key")
    return RECORDINGS / f"{key}.json"


def load(key: str) -> dict[str, Any] | None:
    path = _path(key)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def save(key: str, kind: str, model: str | None, status: int, body: Any, content_type: str) -> None:
    RECORDINGS.mkdir(parents=True, exist_ok=True)
    record = {"kind": kind, "model": model, "status": status, "content_type": content_type, "body": body}
    _path(key).write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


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
    return os.environ.get("FAKE_RECORD") == "1"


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


async def record_diarization(key: str, data: bytes) -> Response:
    base, secret = upstream("PYANNOTE")
    auth = {"Authorization": f"Bearer {secret}"}
    media = f"media://aftertalk-fake/{key[:32]}"
    async with httpx.AsyncClient(timeout=600) as client:
        address = (await client.post(f"{base}/media/input", headers=auth, json={"url": media})).raise_for_status()
        (await client.put(address.json()["url"], content=data)).raise_for_status()
        body = {"url": media, "model": "precision-2", "exclusive": True}
        job = (await client.post(f"{base}/diarize", headers=auth, json=body)).raise_for_status().json()["jobId"]
        while True:
            result = (await client.get(f"{base}/jobs/{job}", headers=auth)).raise_for_status().json()
            if result.get("status") in ("succeeded", "failed", "canceled"):
                break
            await asyncio.sleep(5)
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
    if (record := load(key)) is not None:
        return replay(record)
    if recording():
        return await record_transcription(key, fields, data, meta)
    return missing("transcription", key)


@app.post("/v1/chat/completions")
async def chat(request: Request) -> Response:
    try:
        payload = json.loads(await request.body())
    except ValueError:
        return error(400, "The body is not JSON", "invalid_request")
    if not isinstance(payload, dict):
        return error(400, "The body is not a JSON object", "invalid_request")
    if payload.get("stream"):
        return error(400, "The fake providers do not stream", "invalid_request")
    if (answer := await failure(payload.get("model"))) is not None:
        return answer
    key = chat_key(payload.get("model"), payload.get("messages"))
    if (record := load(key)) is not None:
        return replay(record)
    if recording():
        return await record_chat(key, payload)
    return missing("chat", key)


@app.post("/v1/media/input")
async def media_input(request: Request) -> Response:
    payload = await request.json()
    media = payload.get("url") if isinstance(payload, dict) else None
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
    payload = await request.json()
    media = payload.get("url") if isinstance(payload, dict) else None
    token = _media.get(media) if isinstance(media, str) else None
    if token is None or token not in _uploads:
        return error(400, "Nothing was uploaded to this media address", "invalid_request")
    job = str(uuid.uuid4())
    _jobs[job] = _uploads[token]
    return JSONResponse({"jobId": job, "status": "created"})


@app.get("/v1/jobs/{job}")
async def job_status(job: str) -> Response:
    if job not in _jobs:
        return error(404, "Unknown job", "not_found")
    key, data = _jobs[job]
    if (record := load(key)) is not None:
        return replay(record)
    if recording() and data is not None:
        return await record_diarization(key, data)
    return missing("diarization", key)
