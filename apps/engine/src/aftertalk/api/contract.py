"""The job contract between web and the engine (spec: "Job contract", item 59).

Web sends a `JobRequest` to `POST /jobs`. While the job runs the engine posts a `Heartbeat` to
`{WEB_URL}/internal/jobs/{job_id}/progress`, and at the end one `JobResult` to
`{WEB_URL}/internal/jobs/{job_id}/result`. A request cannot name a file path or a callback address.

`scripts/export_openapi.py` writes these models into `openapi.json`, and web's client and zod
schemas are generated from that file. Change the three together.

The result uses its own flat transcript shape (`ResultWord`, `ResultTurn`, `ResultSpeaker`), not
`aftertalk.models.Transcript`: web stores words in one list and addresses a range by word index.
"""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, StringConstraints, model_validator

from aftertalk.models.connections import ApiKey, BaseUrl, LLMConnection, SpeechConnection
from aftertalk.models.errors import ErrorCode

_CONFIG = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

Language = Literal["pl", "en", "uk", "de"]
AnalysisKind = Literal["summary", "call_reason", "scorecard"]
AnswerType = Literal["text", "boolean", "choice", "numeric"]
JobStatus = Literal["completed", "completed_with_errors", "failed"]
QuoteMatch = Literal["verbatim", "normalised", "other_turn", "unverified"]
PiiType = Literal[
    "PERSON",
    "PHONE",
    "EMAIL",
    "IBAN",
    "CREDIT_CARD",
    "PESEL",
    "NIP",
    "REGON",
    "ID_CARD",
    "ID_NUMBER",
    "POSTAL_CODE",
    "LOCATION",
    "ORGANIZATION",
    "DATE_TIME",
    "IP_ADDRESS",
    "URL",
]

MAX_TAXONOMY_DEPTH = 3
MAX_SCORECARD_FIELDS = 20
MAX_ERROR_MESSAGE = 500

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Unit = Annotated[float, Field(ge=0, le=1)]


# --- request ----------------------------------------------------------------------------------


class ChannelRoles(BaseModel):
    """The labels of a two-channel file's speakers, by channel."""

    model_config = _CONFIG

    channel_0: Label
    channel_1: Label


class DiarizationSettings(BaseModel):
    """The diarization service for a mixed (mono) file. Without it a mono file gets one speaker."""

    model_config = _CONFIG

    adapter: Literal["pyannote-ai"]
    base_url: BaseUrl
    api_key: ApiKey | None = None


class TaxonomyNode(BaseModel):
    """A call reason category. At most three levels."""

    model_config = _CONFIG

    id: UUID
    name: Label
    description: str | None = None
    children: list["TaxonomyNode"] = []


def _depth(node: TaxonomyNode) -> int:
    return 1 + max((_depth(child) for child in node.children), default=0)


class SummaryAnalysis(BaseModel):
    model_config = _CONFIG

    kind: Literal["summary"]


class CallReasonAnalysis(BaseModel):
    model_config = _CONFIG

    kind: Literal["call_reason"]
    taxonomy: list[TaxonomyNode] = Field(min_length=1)

    @model_validator(mode="after")
    def _levels(self) -> Self:
        if any(_depth(node) > MAX_TAXONOMY_DEPTH for node in self.taxonomy):
            raise ValueError(f"a taxonomy has at most {MAX_TAXONOMY_DEPTH} levels")
        return self


class ScorecardField(BaseModel):
    model_config = _CONFIG

    id: UUID
    label: Label
    prompt: str = Field(min_length=1)
    answer_type: AnswerType
    options: list[str] | None = None

    @model_validator(mode="after")
    def _options(self) -> Self:
        if self.answer_type == "choice" and not self.options:
            raise ValueError("a choice field needs options")
        return self


class ScorecardAnalysis(BaseModel):
    model_config = _CONFIG

    kind: Literal["scorecard"]
    template_id: UUID
    fields: list[ScorecardField] = Field(min_length=1, max_length=MAX_SCORECARD_FIELDS)


Analysis = Annotated[SummaryAnalysis | CallReasonAnalysis | ScorecardAnalysis, Field(discriminator="kind")]


class JobSettings(BaseModel):
    model_config = _CONFIG

    # The project's list, or the call's forced language alone.
    allowed_languages: list[Language] = Field(min_length=1)
    speech: SpeechConnection
    channel_roles: ChannelRoles
    diarization: DiarizationSettings | None = None
    # One connection for every analysis.
    llm: LLMConnection
    # One entry per kind.
    analyses: list[Analysis] = Field(min_length=1)

    @model_validator(mode="after")
    def _one_per_kind(self) -> Self:
        kinds = [analysis.kind for analysis in self.analyses]
        if len(set(kinds)) != len(kinds):
            raise ValueError("at most one analysis per kind")
        return self


class JobRequest(BaseModel):
    """`POST /jobs`. The engine reads the audio from `{DATA_DIR}/audio/{call_id}`."""

    model_config = _CONFIG

    job_id: UUID
    attempt: int = Field(ge=1, le=3)  # for logs only
    call_id: UUID
    audio_sha256: Sha256  # part of the transcript cache key
    cache_namespace: UUID  # the organisation id: the cache folder for this job
    settings: JobSettings


# --- heartbeat --------------------------------------------------------------------------------


class Heartbeat(BaseModel):
    """Sent every 30 seconds and at the start of each step."""

    model_config = _CONFIG

    job_id: UUID
    step: Annotated[str, StringConstraints(min_length=1, max_length=64)]


# --- result -----------------------------------------------------------------------------------


# Limits on a result, so a body that passes the signature still cannot be without end. A four-hour
# call has about 40 000 words; web reads at most 16 MiB (`MAX_RESULT_BYTES`), about 80 bytes a word.
MAX_RESULT_WORDS = 150_000
MAX_WORD_CHARS = 200
MAX_RESULT_SPEAKERS = 32
MAX_RESULT_QUOTES = 500
MAX_RESULT_STEPS = 64


class ResultWord(BaseModel):
    model_config = _CONFIG

    w: Annotated[str, StringConstraints(max_length=MAX_WORD_CHARS)]
    start_ms: NonNegativeInt
    end_ms: NonNegativeInt
    speaker: str  # a `ResultSpeaker.id`


class ResultTurn(BaseModel):
    """An inclusive range of 0-based word indexes."""

    model_config = _CONFIG

    speaker: str
    start_word: NonNegativeInt
    end_word: NonNegativeInt


class ResultSpeaker(BaseModel):
    model_config = _CONFIG

    id: Annotated[str, StringConstraints(min_length=1)]
    label: Annotated[str, StringConstraints(min_length=1)]


class ResultTranscript(BaseModel):
    model_config = _CONFIG

    words: list[ResultWord] = Field(max_length=MAX_RESULT_WORDS)
    turns: list[ResultTurn] = Field(max_length=MAX_RESULT_WORDS)
    speakers: list[ResultSpeaker] = Field(max_length=MAX_RESULT_SPEAKERS)


class PiiRange(BaseModel):
    """Words `start_word` to `end_word` (inclusive) are personal data, shown as `token`."""

    model_config = _CONFIG

    start_word: NonNegativeInt
    end_word: NonNegativeInt
    type: PiiType
    token: Annotated[str, StringConstraints(min_length=1, max_length=64)]  # for example "[OSOBA_1]"


class Quote(BaseModel):
    """Where the transcript supports a claim. An unverified quote has no word range."""

    model_config = _CONFIG

    claim_path: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    turn: int = Field(ge=1)  # 1-based, the number shown to the model
    start_word: NonNegativeInt | None = None
    end_word: NonNegativeInt | None = None
    match: QuoteMatch

    @model_validator(mode="after")
    def _range(self) -> Self:
        has_range = self.start_word is not None and self.end_word is not None
        if (self.start_word is None) != (self.end_word is None):
            raise ValueError("a quote has both start_word and end_word, or neither")
        if (self.match == "unverified") == has_range:
            raise ValueError("a quote has a word range unless it is unverified")
        return self


class AnalysisError(BaseModel):
    model_config = _CONFIG

    code: ErrorCode
    message: Annotated[str, StringConstraints(max_length=MAX_ERROR_MESSAGE)] | None = None


class Sentiment(BaseModel):
    model_config = _CONFIG

    overall_sentiment: Literal["very_negative", "negative", "neutral", "positive", "very_positive"]
    sentiment_progression: str | None = None
    confidence: Unit


class ActionItem(BaseModel):
    model_config = _CONFIG

    description: str = Field(min_length=1)
    responsible_party: Literal["agent", "customer", "company", "unknown"]
    deadline_mentioned: str | None = None


class SummaryResult(BaseModel):
    model_config = _CONFIG

    title: Annotated[str, StringConstraints(max_length=60)]
    executive_summary: str
    key_discussion_points: list[str] = Field(min_length=1, max_length=10)
    resolution_provided: str | None = None
    follow_up_required: bool
    next_steps: list[str] = Field(max_length=5)
    sentiment: Sentiment
    action_items: list[ActionItem]


class Reason(BaseModel):
    model_config = _CONFIG

    category_path: list[UUID] = Field(min_length=1, max_length=MAX_TAXONOMY_DEPTH)
    confidence: Unit
    explanation: str | None = None


class CallReasonResult(BaseModel):
    model_config = _CONFIG

    primary: Reason
    secondary: list[Reason] = []
    overall_confidence: Unit
    reasoning: str | None = None


class ScorecardAnswer(BaseModel):
    model_config = _CONFIG

    field_id: UUID
    value: str | float | bool | None = None
    confidence: Literal["high", "medium", "low"]
    answered: bool


class ScorecardResult(BaseModel):
    model_config = _CONFIG

    fields: list[ScorecardAnswer]


class _AnalysisOutcome(BaseModel):
    """What every analysis reports. A completed one has a result, a failed one an error."""

    model_config = _CONFIG

    status: Literal["completed", "failed"]
    error: AnalysisError | None = None
    quotes: list[Quote] = Field(default=[], max_length=MAX_RESULT_QUOTES)

    @model_validator(mode="after")
    def _outcome(self) -> Self:
        result = getattr(self, "result", None)
        if self.status == "completed" and (result is None or self.error is not None):
            raise ValueError("a completed analysis has a result and no error")
        if self.status == "failed" and (result is not None or self.error is None):
            raise ValueError("a failed analysis has an error and no result")
        return self


class SummaryOutcome(_AnalysisOutcome):
    """Quotes: claim_path `sentiment` and `action_items.{n}`."""

    kind: Literal["summary"]
    result: SummaryResult | None = None


class CallReasonOutcome(_AnalysisOutcome):
    """No quotes: an explanation is the model's own words and is shown as such."""

    kind: Literal["call_reason"]
    result: CallReasonResult | None = None


class ScorecardOutcome(_AnalysisOutcome):
    """Quotes: claim_path `fields.{field_id}`, zero or more per field."""

    kind: Literal["scorecard"]
    template_id: UUID
    result: ScorecardResult | None = None


AnalysisOutcome = Annotated[SummaryOutcome | CallReasonOutcome | ScorecardOutcome, Field(discriminator="kind")]


class StepReport(BaseModel):
    model_config = _CONFIG

    name: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    status: Literal["completed", "failed", "skipped"]
    error_code: ErrorCode | None = None  # present on a failed step
    cached: bool = False  # true when transcribe read the transcript cache
    tokens_in: NonNegativeInt = 0
    tokens_out: NonNegativeInt = 0
    duration_ms: NonNegativeInt = 0


class JobFailure(BaseModel):
    """Why a job failed. The message never holds transcript text or a provider's answer."""

    model_config = _CONFIG

    step: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    code: ErrorCode
    message: Annotated[str, StringConstraints(max_length=MAX_ERROR_MESSAGE)] | None = None


class JobResult(BaseModel):
    """The result callback. Always present: job_id, attempt, status, steps. A failed job has `error`
    and may have nothing else; the two completed statuses have everything else and no `error`."""

    model_config = _CONFIG

    job_id: UUID
    attempt: int = Field(ge=1, le=3)
    status: JobStatus
    language: Language | None = None
    duration_ms: NonNegativeInt | None = None
    transcript: ResultTranscript | None = None
    pii_ranges: list[PiiRange] | None = Field(default=None, max_length=MAX_RESULT_WORDS)
    analyses: list[AnalysisOutcome] | None = None
    steps: list[StepReport] = Field(max_length=MAX_RESULT_STEPS)
    error: JobFailure | None = None

    @model_validator(mode="after")
    def _by_status(self) -> Self:
        if self.status == "failed":
            if self.error is None:
                raise ValueError("a failed job has an error")
            return self
        if self.error is not None:
            raise ValueError("only a failed job has an error")
        missing = [
            name
            for name in ("language", "duration_ms", "transcript", "pii_ranges", "analyses")
            if getattr(self, name) is None
        ]
        if missing:
            raise ValueError(f"a completed job needs {', '.join(missing)}")
        failed = any(analysis.status == "failed" for analysis in self.analyses or [])
        if failed != (self.status == "completed_with_errors"):
            raise ValueError("status is completed_with_errors exactly when an analysis failed")
        return self


class JobAccepted(BaseModel):
    job_id: UUID
