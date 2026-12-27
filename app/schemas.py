"""Enums and models shared by the agents, services, databases and UI."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator


class Slot(StrEnum):
    SLOT_09 = "09:00-11:00"
    SLOT_11 = "11:00-13:00"
    SLOT_14 = "14:00-16:00"
    SLOT_16 = "16:00-18:00"


class VisitStatus(StrEnum):
    PENDING_CONFIRMATION = "pending_confirmation"
    CONFIRMED = "confirmed"
    RESCHEDULE_REQUESTED = "reschedule_requested"
    RESCHEDULED = "rescheduled"
    CANCELLED = "cancelled"
    WAITING_LIST = "waiting_list"
    UNDER_REVIEW = "under_review"


class Decision(StrEnum):
    SCHEDULED = "scheduled"
    CANCELLED = "cancelled"
    RESCHEDULE_REQUESTED = "reschedule_requested"
    WAITING_LIST = "waiting_list"
    HUMAN_HANDOFF = "human_handoff"
    NO_ANSWER = "no_answer"
    INVALID_INPUT = "invalid_input"
    OPTED_OUT = "opted_out"


class Intent(StrEnum):
    CONFIRM = "confirm"
    CANCEL = "cancel"
    RESCHEDULE = "reschedule"
    NOT_AVAILABLE = "not_available"
    GIVE_DETAILS = "give_details"
    ASK_QUESTION = "ask_question"
    ACCEPT_OFFER = "accept_offer"
    DECLINE_OFFER = "decline_offer"
    KEEP_CURRENT = "keep_current"
    OPT_OUT = "opt_out"
    UNSUPPORTED = "unsupported"


class Priority(StrEnum):
    NORMAL = "normal"
    URGENT = "urgent"


class HandoffStatus(StrEnum):
    PENDING = "pending"
    ASSIGNED = "assigned"
    RESOLVED = "resolved"


class InputType(StrEnum):
    DTMF = "dtmf"
    SPEECH = "speech"
    NO_ANSWER = "no_answer"
    HANGUP = "hangup"


class RepairDetails(BaseModel):
    """Repair information taken from the customer's own words. Never guess a missing value."""

    appliance: str | None = Field(
        description="Appliance in lowercase English, such as 'refrigerator'. Null if not said."
    )
    problem: str | None = Field(
        description="Problem in English snake_case, such as 'cooling_issue'. Null if not said."
    )
    landmark: str | None = Field(
        description="Nearby landmark in English, such as 'railway station'. Null if not said."
    )
    preferred_slot: str | None = Field(
        description=(
            "One of '09:00-11:00', '11:00-13:00', '14:00-16:00', '16:00-18:00', 'morning', "
            "'afternoon', 'evening', 'any' or 'after_lunch'. Null if no time was said."
        )
    )
    language: str = Field(
        description="Language spoken: 'Hindi' (also for Hinglish), 'English' or another name."
    )
    is_clear: bool = Field(description="False if the reply is vague or contradicts itself.")
    is_urgent: bool = Field(
        description="True for danger such as a burning smell, smoke, sparks or electric shock."
    )
    needs_human: bool = Field(description="True if a person must review this reply.")
    reason: str | None = Field(
        description="One short English sentence saying why it is unclear, urgent or needs a human."
    )


class CustomerTurn(BaseModel):
    """What the customer meant in one reply."""

    intent: Intent = Field(description="The main thing the customer wants in this reply.")
    customer_question: str | None = Field(
        description="The customer's question, translated to English. Null if nothing was asked."
    )
    confidence: float = Field(
        ge=0, le=1, description="How sure you are of this reading, from 0 (guess) to 1 (certain)."
    )
    slot_is_ambiguous: bool = Field(
        description="True if a time was mentioned but is vague, such as 'after lunch, maybe'."
    )
    details: RepairDetails = Field(description="Repair details said in this reply.")


class CustomerInput(BaseModel):
    """One customer action: a key press, a spoken reply, no answer or a hang-up."""

    type: InputType
    value: str | None = None

    @model_validator(mode="after")
    def check_value(self) -> Self:
        if self.type in (InputType.DTMF, InputType.SPEECH) and not (self.value or "").strip():
            raise ValueError(f"A {self.type} input needs a value.")
        return self


class DecisionResult(BaseModel):
    customer_id: str
    decision: Decision
    priority: Priority = Priority.NORMAL
    reason: str = Field(min_length=1)

    @field_validator("reason")
    @classmethod
    def keep_on_one_line(cls, value: str) -> str:
        return " ".join(value.split())


class TranscriptLine(BaseModel):
    speaker: Literal["agent", "customer"]
    text: str


class HandoffCase(BaseModel):
    """A case waiting for a person. There is at most one per call."""

    call_id: str
    customer_id: str
    customer_name: str
    visit_id: int | None = None
    appliance: str | None = None
    problem: str | None = None
    priority: Priority = Priority.NORMAL
    reason: str
    transcript: list[TranscriptLine] = Field(default_factory=list)
    next_action: str
    status: HandoffStatus = HandoffStatus.PENDING
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class RagSource(BaseModel):
    source: str  # File name in data/knowledge/
    item_id: str | None = None
    text: str
    score: float


class RagResult(BaseModel):
    answer: str
    answered: bool
    sources: list[RagSource] = Field(default_factory=list)
    matched_price_item_id: str | None = None
    needs_human: bool = False
