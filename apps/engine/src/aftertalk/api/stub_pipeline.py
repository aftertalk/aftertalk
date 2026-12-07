"""A stand-in for the pipeline until it is wired to jobs in phase 4. On with `ENGINE_STUB_PIPELINE=1`.

It reads no audio and calls no provider. It walks the step names of `assets/fixed-result.json`, waits a
moment at each, and returns that result fitted to the request: the request's ids, only the analyses the
request asked for, call reasons from the request's taxonomy, scorecard answers for the request's fields.
"""

import asyncio
from functools import cache
from importlib import resources
from uuid import UUID

from aftertalk.api.contract import (
    CallReasonAnalysis,
    CallReasonOutcome,
    CallReasonResult,
    JobRequest,
    JobResult,
    Quote,
    Reason,
    ScorecardAnalysis,
    ScorecardAnswer,
    ScorecardField,
    ScorecardOutcome,
    ScorecardResult,
    StepReport,
    TaxonomyNode,
)
from aftertalk.api.jobs import Pipeline, StepStart

ANALYSIS_KINDS = ("summary", "call_reason", "scorecard")
_FIELD_PREFIX = "fields."


@cache
def fixed_result() -> JobResult:
    data = (resources.files("aftertalk") / "assets" / "fixed-result.json").read_bytes()
    return JobResult.model_validate_json(data)


def _path_down(node: TaxonomyNode) -> list[UUID]:
    """From a root to a leaf, by the first child at each level."""
    path = [node.id]
    while node.children:
        node = node.children[0]
        path.append(node.id)
    return path


def _call_reason(fixed: CallReasonOutcome | None, analysis: CallReasonAnalysis) -> CallReasonOutcome:
    paths = [_path_down(root) for root in analysis.taxonomy]
    primary = fixed.result.primary if fixed and fixed.result else Reason(category_path=paths[0], confidence=0.9)
    secondary = fixed.result.secondary if fixed and fixed.result else []
    result = CallReasonResult(
        primary=Reason(category_path=paths[0], confidence=primary.confidence, explanation=primary.explanation),
        # One secondary reason per further root, as many as the fixed result has.
        secondary=[
            Reason(category_path=path, confidence=reason.confidence, explanation=reason.explanation)
            for path, reason in zip(paths[1:], secondary)
        ],
        overall_confidence=fixed.result.overall_confidence if fixed and fixed.result else 0.9,
        reasoning=fixed.result.reasoning if fixed and fixed.result else None,
    )
    return CallReasonOutcome(kind="call_reason", status="completed", result=result)


def _placeholder(field: ScorecardField) -> ScorecardAnswer:
    """An answer of the field's type, for a field the fixed result has no answer for."""
    value: str | float | bool
    if field.answer_type == "boolean":
        value = True
    elif field.answer_type == "numeric":
        value = 4.0
    elif field.answer_type == "choice":
        value = (field.options or [""])[0]
    else:
        value = "Stub answer"
    return ScorecardAnswer(field_id=field.id, value=value, confidence="medium", answered=True)


def _scorecard(fixed: ScorecardOutcome | None, analysis: ScorecardAnalysis) -> ScorecardOutcome:
    fixed_answers = fixed.result.fields if fixed and fixed.result else []
    # The fixed answers go onto the request's fields in order, as many as both have.
    new_id = {str(old.field_id): field.id for old, field in zip(fixed_answers, analysis.fields)}
    answers = [
        ScorecardAnswer(field_id=field.id, value=old.value, confidence=old.confidence, answered=old.answered)
        for old, field in zip(fixed_answers, analysis.fields)
    ]
    answers += [_placeholder(field) for field in analysis.fields[len(answers) :]]
    quotes = [
        Quote(
            claim_path=f"{_FIELD_PREFIX}{new_id[old_id]}",
            turn=quote.turn,
            start_word=quote.start_word,
            end_word=quote.end_word,
            match=quote.match,
        )
        for quote in (fixed.quotes if fixed else [])
        # A quote for a field the request does not have is dropped.
        if (old_id := quote.claim_path.removeprefix(_FIELD_PREFIX)) in new_id
    ]
    return ScorecardOutcome(
        kind="scorecard",
        status="completed",
        template_id=analysis.template_id,
        result=ScorecardResult(fields=answers),
        quotes=quotes,
    )


def step_names(request: JobRequest, fixed: JobResult | None = None) -> list[str]:
    """The fixed result's steps, with one step per analysis the request asked for."""
    fixed = fixed or fixed_result()
    wanted = [analysis.kind for analysis in request.settings.analyses]
    names: list[str] = []
    for name in (step.name for step in fixed.steps):
        if name == "quotes":
            # Analyses the fixed result has no step for run before the quotes.
            names += [kind for kind in wanted if kind not in names]
        if name not in ANALYSIS_KINDS or name in wanted:
            names.append(name)
    return names + [kind for kind in wanted if kind not in names]


def build_result(request: JobRequest, fixed: JobResult | None = None) -> JobResult:
    fixed = fixed or fixed_result()
    by_kind = {outcome.kind: outcome for outcome in fixed.analyses or []}
    analyses = []
    for analysis in request.settings.analyses:
        outcome = by_kind.get(analysis.kind)
        if isinstance(analysis, CallReasonAnalysis):
            analyses.append(_call_reason(outcome, analysis))
        elif isinstance(analysis, ScorecardAnalysis):
            analyses.append(_scorecard(outcome, analysis))
        elif outcome is not None:
            analyses.append(outcome)
    steps = {step.name: step for step in fixed.steps}
    return JobResult(
        job_id=request.job_id,
        attempt=request.attempt,
        status="completed",
        language=fixed.language,
        duration_ms=fixed.duration_ms,
        transcript=fixed.transcript,
        pii_ranges=fixed.pii_ranges,
        analyses=analyses,
        steps=[steps.get(name) or StepReport(name=name, status="completed") for name in step_names(request, fixed)],
    )


def make_stub_pipeline(step_delay_s: float = 1.0) -> Pipeline:
    async def run(request: JobRequest, start_step: StepStart) -> JobResult:
        for name in step_names(request):
            await start_step(name)
            await asyncio.sleep(step_delay_s)
        return build_result(request)

    return run
