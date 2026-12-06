import json

from job_helpers import (
    CHILD_INVOICE,
    FIELD_IDS,
    LEAF_COMPLAINT,
    REPO_FIXTURE,
    ROOT_BILLING,
    ROOT_OTHER,
    TEMPLATE_ID,
    job_request,
    request_dict,
)

from aftertalk.api.contract import JobRequest, JobResult
from aftertalk.api.stub_pipeline import build_result, fixed_result, step_names


def with_analyses(*kinds: str) -> JobRequest:
    body = request_dict()
    body["settings"]["analyses"] = [a for a in body["settings"]["analyses"] if a["kind"] in kinds]
    return JobRequest.model_validate(body)


def dumped(result: JobResult) -> dict:
    return json.loads(result.model_dump_json())


def test_result_carries_the_request_ids_and_validates() -> None:
    request = job_request(job_id="33333333-3333-4333-8333-333333333302", attempt=3)
    result = build_result(request)
    assert (result.job_id, result.attempt) == (request.job_id, 3)
    assert JobResult.model_validate(dumped(result)) == result
    fixed = fixed_result()
    assert (result.transcript, result.pii_ranges, result.language) == (fixed.transcript, fixed.pii_ranges, "pl")


def test_only_the_requested_analyses_are_returned() -> None:
    result = build_result(with_analyses("summary"))
    assert [analysis.kind for analysis in result.analyses or []] == ["summary"]
    assert [step.name for step in result.steps] == ["decode", "transcribe", "redact", "summary", "quotes"]
    assert step_names(with_analyses("scorecard")) == ["decode", "transcribe", "redact", "scorecard", "quotes"]
    # With everything the fixture has, the stub changes nothing but the ids in the taxonomy.
    same = build_result(with_analyses("summary", "call_reason"))
    fixed = fixed_result()
    assert (same.analyses or [])[0] == (fixed.analyses or [])[0]
    assert same.steps == fixed.steps


def test_call_reason_uses_paths_from_the_request_taxonomy() -> None:
    reason = (build_result(with_analyses("call_reason")).analyses or [])[0].result
    assert [str(node) for node in reason.primary.category_path] == [ROOT_BILLING, CHILD_INVOICE, LEAF_COMPLAINT]
    assert [[str(node) for node in other.category_path] for other in reason.secondary] == [[ROOT_OTHER]]

    body = request_dict()
    body["settings"]["analyses"] = [
        {"kind": "call_reason", "taxonomy": [{"id": ROOT_OTHER, "name": "Inne"}]},
    ]
    reason = (build_result(JobRequest.model_validate(body)).analyses or [])[0].result
    assert [str(node) for node in reason.primary.category_path] == [ROOT_OTHER]
    assert reason.secondary == []


def test_scorecard_without_fixed_answers_gets_one_answer_per_field_of_its_type() -> None:
    scorecard = (build_result(with_analyses("scorecard")).analyses or [])[0]
    assert str(scorecard.template_id) == TEMPLATE_ID
    assert [str(answer.field_id) for answer in scorecard.result.fields] == FIELD_IDS
    assert [answer.value for answer in scorecard.result.fields] == [True, 4.0, "resolved", "Stub answer"]
    assert scorecard.quotes == []


def test_fixed_scorecard_answers_go_onto_the_request_fields() -> None:
    old = [f"99999999-9999-4999-8999-99999999990{n}" for n in range(6)]
    fixture = json.loads(REPO_FIXTURE.read_text(encoding="utf-8"))
    fixture["analyses"].append(
        {
            "kind": "scorecard",
            "status": "completed",
            "template_id": "99999999-9999-4999-8999-999999999999",
            "result": {
                "fields": [
                    {"field_id": field, "value": f"answer {n}", "confidence": "low", "answered": True}
                    for n, field in enumerate(old)
                ]
            },
            "quotes": [
                {"claim_path": f"fields.{old[1]}", "turn": 1, "start_word": 0, "end_word": 1, "match": "verbatim"},
                {"claim_path": f"fields.{old[5]}", "turn": 2, "match": "unverified"},
            ],
        }
    )
    scorecard = (build_result(with_analyses("scorecard"), JobResult.model_validate(fixture)).analyses or [])[0]
    assert str(scorecard.template_id) == TEMPLATE_ID
    assert [(str(a.field_id), a.value) for a in scorecard.result.fields] == [
        (FIELD_IDS[n], f"answer {n}") for n in range(4)
    ]
    # The quote of the sixth fixed field is dropped: the request has four fields.
    assert [quote.claim_path for quote in scorecard.quotes] == [f"fields.{FIELD_IDS[1]}"]
