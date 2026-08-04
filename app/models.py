from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


DecisionStatus = Literal[
    "not_evaluated",
    "approved",
    "denied",
    "under_investigation",
]
DecisionSource = Literal[
    "none",
    "deterministic_policy",
    "ai_model",
    "human_analyst",
]
ReviewState = Literal["pending", "resolved"]
ReviewResolution = Literal["approved", "denied"]


class MerchantContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ip_country: str = Field(min_length=2, max_length=2)
    browser: str = Field(min_length=1, max_length=80)
    browser_version: str = Field(min_length=1, max_length=40)
    platform: str = Field(min_length=1, max_length=80)
    device_id: str = Field(min_length=1, max_length=120)
    recognized_device: bool
    mfa_completed: bool
    recent_password_reset: bool
    account_age_days: int = Field(ge=0)
    previous_successful_payments: int = Field(ge=0)
    card_fingerprint_seen_before: bool
    typical_amount: int = Field(gt=0, description="Smallest currency unit")
    shipping_address_recently_changed: bool = False
    travel_notice_country: str | None = Field(default=None, min_length=2, max_length=2)
    customer_support_note: str | None = Field(default=None, max_length=1000)


class TransactionSeed(BaseModel):
    scenario_key: str
    scenario_label: str
    transaction_id: str
    customer_id: str
    payment_intent_id: str
    charge_id: str
    payment_method_id: str
    merchant_context: MerchantContext


class StripeSnapshot(BaseModel):
    requested_payment_intent_id: str
    requested_charge_id: str
    requested_customer_id: str
    requested_payment_method_id: str

    mock_payment_intent_id: str | None = None
    mock_charge_id: str | None = None
    mock_customer_id: str | None = None
    mock_payment_method_id: str | None = None

    amount: int | None = None
    currency: str | None = None
    payment_status: str | None = None
    charge_status: str | None = None
    charge_paid: bool | None = None

    card_brand: str | None = None
    card_funding: str | None = None
    card_country: str | None = None
    card_fingerprint: str | None = None
    card_last4: str | None = None
    billing_country: str | None = None
    shipping_country: str | None = None

    customer_email: str | None = None
    customer_name: str | None = None
    sdk_calls: list[str] = Field(default_factory=list)


class DecisionProposal(BaseModel):
    """Model output before it is persisted by an MCP tool."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["approved", "denied", "under_investigation"]
    confidence: float = Field(ge=0, le=1)
    summary: str = Field(min_length=1, max_length=1400)
    risk_factors: list[str] = Field(default_factory=list)
    mitigating_factors: list[str] = Field(default_factory=list)
    mismatches: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    recommended_action: str = Field(min_length=1, max_length=700)


class DecisionResult(DecisionProposal):
    source: DecisionSource
    model_name: str | None = None
    mcp_tool_calls: list[str] = Field(default_factory=list)


class HumanReview(BaseModel):
    state: ReviewState
    reason: str
    requested_information: list[str] = Field(default_factory=list)
    created_at: datetime
    resolved_at: datetime | None = None
    resolved_by: str | None = None
    resolution: ReviewResolution | None = None
    note: str | None = None


class AuditEvent(BaseModel):
    id: int
    event_type: str
    actor: str
    details: dict
    created_at: datetime


class TransactionResponse(BaseModel):
    id: str
    scenario_key: str
    scenario_label: str
    transaction_id: str
    customer_id: str
    payment_intent_id: str
    charge_id: str
    payment_method_id: str
    merchant_context: MerchantContext
    stripe_snapshot: StripeSnapshot | None
    decision: DecisionResult | None
    human_review: HumanReview | None
    audit_events: list[AuditEvent] = Field(default_factory=list)
    status: DecisionStatus
    created_at: datetime
    updated_at: datetime


class TransactionSummary(BaseModel):
    id: str
    scenario_label: str
    transaction_id: str
    customer_id: str
    amount: int | None
    currency: str | None
    status: DecisionStatus
    source: DecisionSource
    updated_at: datetime


class DashboardSummary(BaseModel):
    total: int
    approved: int
    denied: int
    under_investigation: int
    not_evaluated: int


class DemoRunResponse(BaseModel):
    summary: DashboardSummary
    transactions: list[TransactionSummary]


class HealthResponse(BaseModel):
    status: str
    llm_model: str
    llm_configured: bool
    stripe_api_base: str
    mcp_server_url: str
    mcp_status: str
    mcp_tools: list[str] = Field(default_factory=list)


class MCPToolInfo(BaseModel):
    name: str
    description: str | None = None
    input_schema: dict = Field(default_factory=dict)


class ResolveReviewRequest(BaseModel):
    resolution: ReviewResolution
    analyst: str = Field(min_length=1, max_length=120)
    note: str | None = Field(default=None, max_length=1000)
