"""The fake providers of `tests/fake-providers/` (item 80a): replay, failures, record mode, and the engine's own
adapters against them. Record mode is tested with the local fakes as the "real" providers."""

import importlib.util
import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
import uvicorn
from audio_tools import make_tone
from fake_llm import FakeLLM
from fake_pyannote import FakePyannote, segments
from fake_speech import FakeSpeech, reply
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from aftertalk.cli import app as cli

APP_FILE = Path(__file__).parents[4] / "tests" / "fake-providers" / "app.py"


def load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("fake_providers_app", APP_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    module = load_module()
    monkeypatch.setattr(module, "RECORDINGS", tmp_path / "recordings")
    monkeypatch.setattr(module, "SLOW_SECONDS", 0.0)
    monkeypatch.delenv("FAKE_RECORD", raising=False)
    return module


@pytest.fixture
def client(fake: ModuleType) -> TestClient:
    return TestClient(fake.app)


def record(fake: ModuleType, key: str, body: object, *, kind: str = "chat", model: str | None = "m1") -> None:
    fake.save(key, kind, model, 200, body, "application/json")


def form(model: str = "whisper-1", data: bytes = b"RIFF-audio") -> dict:
    return {
        "data": {"model": model, "response_format": "verbose_json"},
        "files": {"file": ("a.wav", data, "audio/wav")},
    }


# Keys


def test_chat_key_is_canonical(fake: ModuleType) -> None:
    a = fake.chat_key("m1", [{"role": "user", "content": "hi"}])
    b = fake.chat_key("m1", [{"content": "hi", "role": "user"}])
    assert a == b and len(a) == 64
    assert fake.chat_key("m2", [{"role": "user", "content": "hi"}]) != a


def test_a_bad_key_never_becomes_a_path(fake: ModuleType) -> None:
    with pytest.raises(ValueError):
        fake.load("chat", "../../etc/passwd")
    with pytest.raises(ValueError):
        fake.load("../chat", "0" * 64)


def test_the_same_bytes_keep_one_recording_per_kind(fake: ModuleType, client: TestClient) -> None:
    key = fake.audio_key(b"RIFF-audio")
    record(fake, key, {"text": "spoken"}, kind="transcription")
    record(fake, key, {"status": "succeeded", "output": {}}, kind="diarization", model=None)
    assert client.post("/v1/audio/transcriptions", **form()).json() == {"text": "spoken"}


# Replay


def test_chat_replays_by_model_and_messages(fake: ModuleType, client: TestClient) -> None:
    messages = [{"role": "user", "content": "hi"}]
    record(fake, fake.chat_key("m1", messages), {"id": "c1", "choices": []})
    body = {"model": "m1", "messages": messages, "temperature": 0.2, "tools": []}
    response = client.post("/v1/chat/completions", json=body)
    assert response.status_code == 200 and response.json() == {"id": "c1", "choices": []}


def test_a_missing_recording_is_a_500_that_names_the_key(
    fake: ModuleType, client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    messages = [{"role": "user", "content": "unrecorded"}]
    response = client.post("/v1/chat/completions", json={"model": "m1", "messages": messages})
    key = fake.chat_key("m1", messages)
    assert response.status_code == 500
    assert response.json()["error"]["key"] == key and key in response.json()["error"]["message"]
    assert f"no recording for chat {key}" in capsys.readouterr().err


def test_transcription_replays_by_audio_bytes(fake: ModuleType, client: TestClient) -> None:
    record(fake, fake.audio_key(b"RIFF-audio"), {"text": "hello"}, kind="transcription", model="whisper-1")
    assert client.post("/v1/audio/transcriptions", **form()).json() == {"text": "hello"}
    missing = client.post("/v1/audio/transcriptions", **form(data=b"other"))
    assert missing.status_code == 500 and missing.json()["error"]["key"] == fake.audio_key(b"other")


def test_a_text_answer_is_replayed_as_text(fake: ModuleType, client: TestClient) -> None:
    fake.save(fake.audio_key(b"RIFF-audio"), "transcription", "whisper-1", 200, "hello", "text/plain")
    response = client.post("/v1/audio/transcriptions", **form())
    assert response.text == "hello" and response.headers["content-type"].startswith("text/plain")


def test_a_form_without_a_file_is_a_400(client: TestClient) -> None:
    assert client.post("/v1/audio/transcriptions", data={"model": "whisper-1"}).status_code == 400


def test_diarization_flow_replays_by_audio_bytes(fake: ModuleType, client: TestClient) -> None:
    job = {"status": "succeeded", "output": {"diarization": [{"start": 0, "end": 1, "speaker": "A"}]}}
    record(fake, fake.audio_key(b"wav-bytes"), job, kind="diarization", model=None)
    upload = client.post("/v1/media/input", json={"url": "media://a/b"}).json()["url"]
    assert upload.startswith("http://testserver/v1/upload/")
    assert client.put(upload.removeprefix("http://testserver"), content=b"wav-bytes").status_code == 200
    job_id = client.post("/v1/diarize", json={"url": "media://a/b", "model": "precision-2"}).json()["jobId"]
    assert client.get(f"/v1/jobs/{job_id}").json() == job


def test_diarization_refuses_what_was_not_uploaded(client: TestClient) -> None:
    assert client.post("/v1/media/input", json={"url": "https://elsewhere"}).status_code == 400
    assert client.put("/v1/upload/unknown", content=b"x").status_code == 404
    client.post("/v1/media/input", json={"url": "media://a/c"})
    assert client.post("/v1/diarize", json={"url": "media://a/c"}).status_code == 400
    assert client.get("/v1/jobs/unknown").status_code == 404


def test_models_lists_the_recorded_and_the_failure_models(fake: ModuleType, client: TestClient) -> None:
    record(fake, fake.chat_key("gpt-x", []), {}, model="gpt-x")
    names = [m["id"] for m in client.get("/v1/models").json()["data"]]
    assert names == sorted(["gpt-x", "fail-500", "fail-429", "slow"])


# Failures


def test_failure_models(fake: ModuleType, client: TestClient) -> None:
    assert client.post("/v1/chat/completions", json={"model": "fail-500", "messages": []}).status_code == 500
    limited = client.post("/v1/audio/transcriptions", **form(model="fail-429"))
    assert limited.status_code == 429 and limited.headers["retry-after"] == "1"
    slow = client.post("/v1/chat/completions", json={"model": "slow", "messages": []})
    assert slow.status_code == 500 and slow.json()["error"]["code"] == "missing_recording"


def test_streaming_and_bad_bodies_are_refused(client: TestClient) -> None:
    assert client.post("/v1/chat/completions", json={"model": "m1", "messages": [], "stream": True}).status_code == 400
    assert client.post("/v1/chat/completions", content=b"not json").status_code == 400
    assert client.post("/v1/chat/completions", json=[1]).status_code == 400
    assert client.post("/v1/media/input", content=b"not json").status_code == 400
    assert client.post("/v1/diarize", content=b"[").status_code == 400


def test_record_mode_needs_the_token(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_RECORD", "1")
    monkeypatch.setenv("FAKE_RECORD_TOKEN", "any-key")
    monkeypatch.setenv("FAKE_RECORD_TOKEN", "the-token")
    body = {"model": "m1", "messages": []}
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        response = client.post("/v1/chat/completions", json=body, headers=headers)
        assert response.status_code == 401
    assert client.get("/v1/models", headers={"Authorization": "Bearer the-token"}).status_code == 200
    assert client.get("/healthz").status_code == 200


# The engine's adapters against the fake, recorded from the local fakes and replayed without them


class Server:
    def __init__(self, module: ModuleType) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        config = uvicorn.Config(module.app, host="127.0.0.1", port=self.port, log_level="warning", access_log=False)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def __enter__(self) -> "Server":
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            assert time.monotonic() < deadline, "the fake providers did not start"
            time.sleep(0.02)
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.should_exit = True
        self.thread.join(10)


@pytest.fixture
def served(fake: ModuleType, allow_requests: None) -> Iterator[Server]:
    with Server(fake) as server:
        yield server


def invoke(tmp_path: Path, text: str, *args: str):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (home / "connections.yaml").write_text(text, encoding="utf-8")
    return CliRunner().invoke(cli, [*args], env={"AFTERTALK_HOME": str(home), "K": "any-key"})


def test_transcribe_records_then_replays(
    fake: ModuleType,
    served: Server,
    fake_speech: FakeSpeech,
    fake_pyannote: FakePyannote,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audio = make_tone(tmp_path / "talk.wav", seconds=3.0, rate=16000, channels=1)
    fake_speech.forced = [reply(["hi", "there", "hello", "back"])]
    fake_pyannote.statuses = ["succeeded"]
    fake_pyannote.output = segments((0.0, 0.95, "X"), (0.95, 3.0, "Y"))
    connections = (
        f'speech: {{base_url: "{served.base_url}", api_key: "${{K}}", model: whisper-1}}\n'
        f'diarization: {{base_url: "{served.base_url}", api_key: "${{K}}"}}\n'
    )
    monkeypatch.setenv("FAKE_RECORD", "1")
    monkeypatch.setenv("FAKE_RECORD_TOKEN", "any-key")
    monkeypatch.setenv("FAKE_UPSTREAM_SPEECH_URL", fake_speech.base_url)
    monkeypatch.setenv("FAKE_UPSTREAM_SPEECH_KEY", "real-speech-key")
    monkeypatch.setenv("FAKE_UPSTREAM_PYANNOTE_URL", fake_pyannote.base_url)
    monkeypatch.setenv("FAKE_UPSTREAM_PYANNOTE_KEY", "real-pyannote-key")
    first = invoke(tmp_path, connections, "transcribe", str(audio), "--format", "json")
    assert first.exit_code == 0, first.output
    kinds = sorted(json.loads(p.read_text())["kind"] for p in fake.RECORDINGS.glob("*.json"))
    assert kinds == ["diarization", "transcription"]
    assert fake_speech.seen[0].headers["authorization"] == "Bearer real-speech-key"
    diarize = fake_pyannote.requests("diarize")
    assert (
        diarize[0].json["model"] == "community-1" and diarize[0].headers["authorization"] == "Bearer real-pyannote-key"
    )

    # Replay: record mode off, and the upstream fakes would now fail every request.
    monkeypatch.delenv("FAKE_RECORD")
    fake_speech.forced = []
    calls = len(fake_speech.seen)
    second = invoke(tmp_path, connections, "transcribe", str(audio), "--format", "json")
    assert second.exit_code == 0, second.output
    assert len(fake_speech.seen) == calls
    assert json.loads(second.stdout)["transcript"] == json.loads(first.stdout)["transcript"]
    assert [s["label"] for s in json.loads(second.stdout)["transcript"]["speakers"]] == ["Speaker 1", "Speaker 2"]


def test_an_unrecorded_transcription_fails_the_cli(served: Server, tmp_path: Path) -> None:
    audio = make_tone(tmp_path / "talk.wav", seconds=1.0, rate=16000, channels=1)
    connections = f'speech: {{base_url: "{served.base_url}", api_key: "${{K}}", model: whisper-1}}\n'
    result = invoke(tmp_path, connections, "transcribe", str(audio), "--no-diarize")
    assert result.exit_code != 0


def test_llm_check_records_then_replays(
    fake: ModuleType, served: Server, fake_llm: FakeLLM, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connections = f'llm:\n  default: {{adapter: openai-compatible, base_url: "{served.base_url}", api_key: "${{K}}", model: m1}}\n'
    monkeypatch.setenv("FAKE_RECORD", "1")
    monkeypatch.setenv("FAKE_RECORD_TOKEN", "any-key")
    monkeypatch.setenv("FAKE_UPSTREAM_LLM_URL", fake_llm.base_url)
    monkeypatch.setenv("FAKE_UPSTREAM_LLM_KEY", "real-llm-key")
    first = invoke(tmp_path, connections, "--json", "providers", "test", "--kind", "llm")
    assert first.exit_code == 0, first.output
    assert fake_llm.seen[0].headers["authorization"] == "Bearer real-llm-key"
    monkeypatch.delenv("FAKE_RECORD")
    calls = len(fake_llm.seen)
    second = invoke(tmp_path, connections, "--json", "providers", "test", "--kind", "llm")
    assert second.exit_code == 0, second.output
    assert json.loads(second.stdout)["ok"] is True and len(fake_llm.seen) == calls
