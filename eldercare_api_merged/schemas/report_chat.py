from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

USER_HISTORY_CONTENT_MAX_LENGTH = 2000
ASSISTANT_REPLY_MAX_LENGTH = 2500


class ChatHistoryMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=ASSISTANT_REPLY_MAX_LENGTH)

    @field_validator("content")
    @classmethod
    def content_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message content cannot be blank.")
        return cleaned

    @model_validator(mode="after")
    def enforce_role_content_length(self) -> "ChatHistoryMessage":
        max_len = (
            ASSISTANT_REPLY_MAX_LENGTH
            if self.role == "assistant"
            else USER_HISTORY_CONTENT_MAX_LENGTH
        )
        if len(self.content) > max_len:
            raise ValueError(
                f"{self.role} history message content must be at most {max_len} characters."
            )
        return self


class ReportChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patient_profile_id: UUID
    message: str = Field(min_length=1, max_length=500)
    history: list[ChatHistoryMessage] = Field(default_factory=list)
    poc: bool = False

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message cannot be blank.")
        return cleaned

    @field_validator("history")
    @classmethod
    def cap_history_to_last_six(
        cls, value: list[ChatHistoryMessage]
    ) -> list[ChatHistoryMessage]:
        return value[-6:]


ChartType = Literal["line", "bar", "grouped_bar", "range_indicator"]
ChartReferenceSource = Literal["laboratory", "general_desirable"]


class ChartReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: ChartReferenceSource
    comparator: Literal["<", "<=", ">", ">="]
    value: float
    display: str
    higher_is_better: bool | None = None


class ChartPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: str | None = None
    label: str | None = None
    value: float
    display_value: str
    report_label: str | None = None
    date_basis: str | None = None
    status: str | None = None


class ChartSeries(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parameter: str
    label: str
    unit: str | None = None
    is_dimensionless_ratio: bool = False
    higher_is_better: bool | None = None
    points: list[ChartPoint]
    gap_dates: list[str] = Field(default_factory=list)
    reference: ChartReference | None = None
    reference_line_applicable: bool = False


class ReportChatChart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: ChartType
    title: str
    unit: str | None = None
    x_axis_label: str
    y_axis_label: str
    series: list[ChartSeries] = Field(min_length=1, max_length=3)
    is_synthetic: bool = False
    coverage_note: str | None = None
    notes: list[str] = Field(default_factory=list)


class LLMChartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["none", "line", "bar", "grouped_bar", "range_indicator"] = "none"
    parameters: list[str] = Field(default_factory=list, max_length=3)
    months: list[int] = Field(default_factory=list, max_length=2)
    lookback_months: int | None = Field(default=None, ge=1, le=60)


class LLMReportClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parameter: str
    claim_type: Literal[
        "reading",
        "reference",
        "statistic",
        "difference",
        "percent_change",
        "classification",
        "missing_parameter",
    ]
    value: float | None = None
    unit: str | None = None
    date: str | None = None
    report_label: str | None = None
    is_latest: bool | None = None
    comparator: Literal["<", "<=", ">", ">="] | None = None
    direction: Literal["increase", "decrease", "unchanged", "improved", "worsened"] | None = None
    classification: str | None = None
    reference_source: Literal["laboratory", "general_desirable", "configured_threshold"] | None = None
    statistic_name: Literal["minimum", "maximum", "mean", "median"] | None = None
    from_date: str | None = None
    to_date: str | None = None


class ReportChatResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reply: str = Field(min_length=1)
    suggested_questions: list[str] = Field(default_factory=list, max_length=4)
    is_out_of_scope: bool
    is_urgent: bool = False
    chart: ReportChatChart | None = None


class ReadingView(BaseModel):
    """Internal instructions for rendering trusted data, never part of the public API."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["none", "latest", "all", "explain", "compare", "summary"] = "none"
    parameters: list[str] = Field(default_factory=list)
    closing: str = Field(default="", max_length=600)


class LLMReportChatOutput(BaseModel):
    """Structured output returned by GPT-6 Luna for report-scoped chat."""

    model_config = ConfigDict(extra="forbid")

    intent: Literal[
        "overview", "complete", "priority", "simplify", "comparison",
        "medication", "missing", "clarify", "mixed", "other"
    ] = "other"
    is_out_of_scope: bool
    is_urgent: bool = False
    reply: str = Field(min_length=1, max_length=ASSISTANT_REPLY_MAX_LENGTH)
    reading_view: ReadingView = Field(default_factory=ReadingView)
    chart_request: LLMChartRequest = Field(default_factory=LLMChartRequest)
    claims: list[LLMReportClaim] = Field(default_factory=list, max_length=20)
    follow_ups: list[str] | None = Field(default=None, max_length=3)
