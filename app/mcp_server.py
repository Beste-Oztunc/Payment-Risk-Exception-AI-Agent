from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from app.config import get_settings
from app.db import Database
from app.models import DecisionResult, HumanReview, MerchantContext, StripeSnapshot
from app.services.decisioning import build_signals


settings = get_settings()
database = Database(settings.database_path)
database.initialize()

mcp = MCPServer(
    "Payments AI Decisioning Agent Tools",
    version="1.0.0",
    instructions=(
        "Use these tools to retrieve normalized transaction context, record an AI "
        "approval or denial, or create a human-review case. Human review resolution "
        "is intentionally not available to the AI."
    ),
)


def _require(row_id: str) -> dict:
    try:
        return database.get(row_id)
    except KeyError as exc:
        raise ValueError(f"Transaction row not found: {row_id}") from exc


@mcp.tool()
def get_transaction_context(transaction_row_id: str) -> dict[str, Any]:
    """Return normalized Stripe and merchant context plus deterministic signals."""
    transaction = _require(transaction_row_id)
    if transaction["stripe_snapshot"] is None:
        raise ValueError("Stripe context has not been retrieved for this transaction")

    snapshot = StripeSnapshot.model_validate(transaction["stripe_snapshot"])
    merchant = MerchantContext.model_validate(transaction["merchant_context"])
    signals = build_signals(snapshot, merchant)
    database.add_audit(
        transaction_row_id,
        "mcp.tool_called",
        "ai_agent",
        {"tool": "get_transaction_context"},
    )
    return {
        "transaction_row_id": transaction_row_id,
        "transaction_id": transaction["transaction_id"],
        "customer_id": transaction["customer_id"],
        "stripe_snapshot": snapshot.model_dump(mode="json"),
        "merchant_context": merchant.model_dump(mode="json"),
        "signals": signals,
        "constraint": (
            "Stripe Mock supplies fixture data only; do not claim it performed "
            "risk analysis or maintained transaction state."
        ),
    }


@mcp.tool()
def record_ai_decision(
    transaction_row_id: str,
    status: Literal["approved", "denied"],
    confidence: float,
    summary: str,
    risk_factors: list[str],
    mitigating_factors: list[str],
    mismatches: list[str],
    missing_information: list[str],
    recommended_action: str,
    model_name: str,
    mcp_tool_calls: list[str],
) -> dict[str, Any]:
    """Persist an AI approval or denial. Human-review outcomes are not accepted here."""
    _require(transaction_row_id)
    decision = DecisionResult(
        status=status,
        source="ai_model",
        model_name=model_name,
        confidence=confidence,
        summary=summary,
        risk_factors=risk_factors,
        mitigating_factors=mitigating_factors,
        mismatches=mismatches,
        missing_information=missing_information,
        recommended_action=recommended_action,
        mcp_tool_calls=mcp_tool_calls,
    )
    updated = database.set_decision(
        transaction_row_id, decision, actor="mcp:record_ai_decision"
    )
    database.add_audit(
        transaction_row_id,
        "mcp.tool_called",
        "ai_agent",
        {"tool": "record_ai_decision", "status": status},
    )
    return updated


@mcp.tool()
def create_human_review(
    transaction_row_id: str,
    confidence: float,
    summary: str,
    risk_factors: list[str],
    mitigating_factors: list[str],
    mismatches: list[str],
    missing_information: list[str],
    recommended_action: str,
    model_name: str,
    mcp_tool_calls: list[str],
) -> dict[str, Any]:
    """Create a pending human-review case after the AI finds the evidence inconclusive."""
    _require(transaction_row_id)
    decision = DecisionResult(
        status="under_investigation",
        source="ai_model",
        model_name=model_name,
        confidence=confidence,
        summary=summary,
        risk_factors=risk_factors,
        mitigating_factors=mitigating_factors,
        mismatches=mismatches,
        missing_information=missing_information,
        recommended_action=recommended_action,
        mcp_tool_calls=mcp_tool_calls,
    )
    review = HumanReview(
        state="pending",
        reason=summary,
        requested_information=missing_information,
        created_at=datetime.now(timezone.utc),
    )
    updated = database.create_human_review(
        transaction_row_id, decision, review, actor="mcp:create_human_review"
    )
    database.add_audit(
        transaction_row_id,
        "mcp.tool_called",
        "ai_agent",
        {"tool": "create_human_review"},
    )
    return updated


@mcp.tool()
def list_pending_reviews() -> dict[str, Any]:
    """List review cases awaiting a human analyst; this tool cannot resolve them."""
    reviews = database.list_pending_reviews()
    return {
        "count": len(reviews),
        "transactions": [
            {
                "id": item["id"],
                "transaction_id": item["transaction_id"],
                "customer_id": item["customer_id"],
                "status": item["status"],
            }
            for item in reviews
        ],
    }


if __name__ == "__main__":
    # Docker's service name appears in the Host header. Explicitly allow it while
    # preserving DNS-rebinding protection instead of disabling the check.
    security = TransportSecuritySettings(
        allowed_hosts=[
            "mcp-server",
            "mcp-server:*",
            "localhost",
            "localhost:*",
            "127.0.0.1",
            "127.0.0.1:*",
        ],
    )
    mcp.run(
        transport="streamable-http",
        host="0.0.0.0",
        port=8000,
        json_response=True,
        stateless_http=True,
        transport_security=security,
    )
