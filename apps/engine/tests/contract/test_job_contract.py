"""The job request and the result callback as web and the engine exchange them (spec: item 78)."""

import copy
import json
from importlib import resources
from typing import Any

import pytest
from job_helpers import DIARIZATION_KEY, HEADER_SECRET, LLM_KEY, REPO_FIXTURE, SPEECH_KEY, job_request, request_dict
from pydantic import ValidationError

from aftertalk.api.contract import Heartbeat, JobRequest, JobResult, Quote
from aftertalk.models.connections import reveal

SECRETS = (SPEECH_KEY, LLM_KEY, DIARIZATION_KEY, HEADER_SECRET)


def fixed() -> dict[str, Any]:
    return json.loads(REPO_FIXTURE.read_text(encoding="utf-8"))


def test_fixed_result_validates_and_round_trips() -> None:
    result = JobResult.model_validate_json(REPO_FIXTURE.read_bytes())
    assert result.status == "completed"
    assert [analysis.kind for analysis in result.analyses or []] == ["summary", "call_reason"]
    # What the engine sends reads back as the same result.
    assert JobResult.model_validate_json(result.model_dump_json()) == result


def test_packaged_fixed_result_is_the_repo_fixture() -> None:
    packaged = (resources.files("aftertalk") / "assets" / "fixed-result.json").read_bytes()
    assert packaged == REPO_FIXTURE.read_bytes(), "copy tests/fixtures/fixed-result.json to src/aftertalk/assets/"


def test_fixed_result_ranges_point_into_the_transcript() -> None:
    result = JobResult.model_validate_json(REPO_FIXTURE.read_bytes())
    assert result.transcript is not None
    words = len(result.transcript.words)
    speakers = {speaker.id for speaker in result.transcript.speakers}
    assert all(turn.end_word < words and turn.speaker in speakers for turn in result.transcript.turns)
    assert all(pii.end_word < words for pii in result.pii_ranges or [])
    for analysis in result.analyses or []:
        assert all(quote.end_word is None or quote.end_word < words for quote in analysis.quotes)
        assert all(quote.turn <= len(result.transcript.turns) for quote in analysis.quotes)


def test_realistic_request_validates() -> None:
    request = JobRequest.model_validate_json(json.dumps(request_dict()))
    assert [analysis.kind for analysis in request.settings.analyses] == ["summary", "call_reason", "scorecard"]
    assert request.settings.llm.api_key is not None
    assert request.settings.llm.api_key.get_secret_value() == LLM_KEY


def test_heartbeat_body() -> None:
    beat = Heartbeat.model_validate({"job_id": request_dict()["job_id"], "step": "transcribe"})
    assert json.loads(beat.model_dump_json()) == {"job_id": request_dict()["job_id"], "step": "transcribe"}
    with pytest.raises(ValidationError):
        Heartbeat.model_validate({"job_id": request_dict()["job_id"], "step": ""})


def _two_of_one_kind(body: dict[str, Any]) -> None:
    body["settings"]["analyses"].append({"kind": "summary"})


def _four_levels(body: dict[str, Any]) -> None:
    leaf = body["settings"]["analyses"][1]["taxonomy"][0]["children"][0]["children"][0]
    leaf["children"] = [{"id": "11111111-1111-4111-8111-111111111199", "name": "Za głęboko"}]


def _choice_without_options(body: dict[str, Any]) -> None:
    del body["settings"]["analyses"][2]["fields"][2]["options"]


def _no_analyses(body: dict[str, Any]) -> None:
    body["settings"]["analyses"] = []


def _empty_taxonomy(body: dict[str, Any]) -> None:
    body["settings"]["analyses"][1]["taxonomy"] = []


def _too_many_fields(body: dict[str, Any]) -> None:
    field = body["settings"]["analyses"][2]["fields"][0]
    body["settings"]["analyses"][2]["fields"] = [field] * 21


def _file_path(body: dict[str, Any]) -> None:
    body["audio_path"] = "/data/audio/x"


def _callback_address(body: dict[str, Any]) -> None:
    body["callback_url"] = "http://elsewhere.example/result"


def _attempt_four(body: dict[str, Any]) -> None:
    body["attempt"] = 4


def _bad_hash(body: dict[str, Any]) -> None:
    body["audio_sha256"] = "AB" * 32


def _unknown_language(body: dict[str, Any]) -> None:
    body["settings"]["allowed_languages"] = ["fr"]


def _masked_key(body: dict[str, Any]) -> None:
    body["settings"]["llm"]["api_key"] = "**********"


@pytest.mark.parametrize(
    "change",
    [
        _two_of_one_kind,
        _four_levels,
        _choice_without_options,
        _no_analyses,
        _empty_taxonomy,
        _too_many_fields,
        _file_path,
        _callback_address,
        _attempt_four,
        _bad_hash,
        _unknown_language,
        _masked_key,
    ],
)
def test_invalid_request_is_refused(change) -> None:
    body = request_dict()
    change(body)
    with pytest.raises(ValidationError) as caught:
        JobRequest.model_validate(body)
    # A validation error never repeats the input, which holds keys.
    assert not any(secret in str(caught.value) for secret in SECRETS)


def _no_transcript(body: dict[str, Any]) -> None:
    del body["transcript"]


def _completed_with_a_failed_analysis(body: dict[str, Any]) -> None:
    body["analyses"][0] = {"kind": "summary", "status": "failed", "error": {"code": "provider_auth"}}


def _with_errors_but_none_failed(body: dict[str, Any]) -> None:
    body["status"] = "completed_with_errors"


def _completed_with_an_error(body: dict[str, Any]) -> None:
    body["error"] = {"step": "transcribe", "code": "internal"}


def _failed_without_an_error(body: dict[str, Any]) -> None:
    body["status"] = "failed"


def _unverified_quote_with_a_range(body: dict[str, Any]) -> None:
    body["analyses"][0]["quotes"][0]["match"] = "unverified"


def _verified_quote_without_a_range(body: dict[str, Any]) -> None:
    quote = body["analyses"][0]["quotes"][0]
    del quote["start_word"], quote["end_word"]


def _quote_with_half_a_range(body: dict[str, Any]) -> None:
    del body["analyses"][0]["quotes"][0]["end_word"]


def _completed_analysis_without_a_result(body: dict[str, Any]) -> None:
    del body["analyses"][0]["result"]


def _failed_analysis_with_a_result(body: dict[str, Any]) -> None:
    body["status"] = "completed_with_errors"
    body["analyses"][0]["status"] = "failed"
    body["analyses"][0]["error"] = {"code": "provider_auth"}


def _four_level_reason(body: dict[str, Any]) -> None:
    body["analyses"][1]["result"]["primary"]["category_path"] = ["11111111-1111-4111-8111-111111111104"] * 4


def _unknown_error_code(body: dict[str, Any]) -> None:
    body.update(status="failed", error={"step": "transcribe", "code": "provider said no"})


def _unknown_pii_type(body: dict[str, Any]) -> None:
    body["pii_ranges"][0]["type"] = "SECRET"


def _extra_field(body: dict[str, Any]) -> None:
    body["transcript"]["text"] = "Dzień dobry"


@pytest.mark.parametrize(
    "change",
    [
        _no_transcript,
        _completed_with_a_failed_analysis,
        _with_errors_but_none_failed,
        _completed_with_an_error,
        _failed_without_an_error,
        _unverified_quote_with_a_range,
        _verified_quote_without_a_range,
        _quote_with_half_a_range,
        _completed_analysis_without_a_result,
        _failed_analysis_with_a_result,
        _four_level_reason,
        _unknown_error_code,
        _unknown_pii_type,
        _extra_field,
    ],
)
def test_invalid_result_is_refused(change) -> None:
    body = copy.deepcopy(fixed())
    change(body)
    with pytest.raises(ValidationError):
        JobResult.model_validate(body)


def test_valid_result_variants() -> None:
    body = fixed()
    body["status"] = "completed_with_errors"
    body["analyses"][0] = {"kind": "summary", "status": "failed", "error": {"code": "provider_auth"}}
    assert JobResult.model_validate(body).status == "completed_with_errors"

    failed = {
        "job_id": body["job_id"],
        "attempt": 3,
        "status": "failed",
        "steps": [{"name": "transcribe", "status": "failed", "error_code": "provider_unreachable"}],
        "error": {"step": "transcribe", "code": "provider_unreachable"},
    }
    assert JobResult.model_validate(failed).transcript is None

    assert Quote.model_validate({"claim_path": "sentiment", "turn": 1, "match": "unverified"}).start_word is None


def test_request_dump_has_no_plaintext_key_unless_revealed() -> None:
    request = job_request()
    for dumped in (request.model_dump_json(), json.dumps(request.model_dump(mode="json")), repr(request), str(request)):
        assert not any(secret in dumped for secret in SECRETS)
    revealed = json.dumps(reveal(request))
    assert all(secret in revealed for secret in SECRETS)
    # What web sends (the revealed dump) reads back as the same request.
    assert JobRequest.model_validate_json(revealed) == request
