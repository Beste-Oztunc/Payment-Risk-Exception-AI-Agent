from __future__ import annotations

from datetime import datetime, timezone

from app.config import Settings
from app.db import Database
from app.demo_cases import DEMO_CASES
from app.models import DecisionResult, HumanReview, StripeSnapshot
from app.services.decisioning import build_signals, deterministic_approval


def snapshot() -> StripeSnapshot:
    return StripeSnapshot(
        requested_payment_intent_id="pi_demo",
        requested_charge_id="ch_demo",
        requested_customer_id="cus_demo",
        requested_payment_method_id="pm_demo",
        mock_payment_intent_id="pi_fixture",
        mock_charge_id="ch_fixture",
        mock_customer_id="cus_fixture",
        mock_payment_method_id="pm_fixture",
        amount=1099,
        currency="usd",
        payment_status="requires_payment_method",
        charge_status="succeeded",
        charge_paid=True,
        card_brand="visa",
        card_funding="credit",
        card_country="US",
        card_fingerprint="fixture-fingerprint",
        card_last4="4242",
        billing_country="US",
        shipping_country="US",
        customer_email="jenny@example.com",
        sdk_calls=[
            "client.v1.payment_intents.retrieve",
            "client.v1.charges.retrieve",
            "client.v1.customers.retrieve",
            "client.v1.payment_methods.retrieve",
        ],
    )


def test_clean_case_uses_deterministic_policy() -> None:
    result = deterministic_approval(snapshot(), DEMO_CASES[0].merchant_context)
    assert result is not None
    assert result.status == "approved"
    assert result.source == "deterministic_policy"
    assert result.mcp_tool_calls == []


def test_travel_case_contains_mismatch_and_explanation() -> None:
    signals = build_signals(snapshot(), DEMO_CASES[1].merchant_context)
    assert any("IP country CA" in text for text in signals["mismatches"])
    assert any("travel notice" in text.lower() for text in signals["mitigating_factors"])
    assert any("recognized" in text.lower() for text in signals["mitigating_factors"])


def test_high_risk_case_contains_compounding_signals() -> None:
    signals = build_signals(snapshot(), DEMO_CASES[2].merchant_context)
    assert len(signals["risk_factors"]) >= 7
    assert any("password" in text.lower() for text in signals["risk_factors"])
    assert any("unrecognized device" in text.lower() for text in signals["risk_factors"])
    assert any("step-up" in text.lower() for text in signals["missing_information"])


def test_ambiguous_case_contains_both_risk_and_mitigation() -> None:
    signals = build_signals(snapshot(), DEMO_CASES[3].merchant_context)
    assert signals["risk_factors"]
    assert signals["mitigating_factors"]
    assert signals["mismatches"]


def test_llm_key_placeholder_is_not_configured() -> None:
    settings = Settings(llm_api_key="PASTE_YOUR_API_KEY_HERE")
    assert settings.llm_is_configured() is False
    settings = Settings(llm_api_key="sk-real-looking-key")
    assert settings.llm_is_configured() is True


def test_database_human_review_lifecycle(tmp_path) -> None:
    database = Database(str(tmp_path / "decisioning.db"))
    database.initialize()
    database.seed("row_test", DEMO_CASES[3])
    database.set_snapshot("row_test", snapshot())

    signals = build_signals(snapshot(), DEMO_CASES[3].merchant_context)
    decision = DecisionResult(
        status="under_investigation",
        source="ai_model",
        model_name="test-model",
        confidence=0.78,
        summary="The evidence is mixed and requires additional verification.",
        risk_factors=signals["risk_factors"],
        mitigating_factors=signals["mitigating_factors"],
        mismatches=signals["mismatches"],
        missing_information=["Customer confirmation"],
        recommended_action="Create a human review.",
        mcp_tool_calls=["get_transaction_context", "create_human_review"],
    )
    review = HumanReview(
        state="pending",
        reason=decision.summary,
        requested_information=decision.missing_information,
        created_at=datetime.now(timezone.utc),
    )
    database.create_human_review("row_test", decision, review, actor="test")

    pending = database.get("row_test")
    assert pending["status"] == "under_investigation"
    assert pending["human_review"]["state"] == "pending"

    resolved = database.resolve_human_review(
        "row_test", "approved", "analyst.test", "Verified customer"
    )
    assert resolved["status"] == "approved"
    assert resolved["decision"]["source"] == "human_analyst"
    assert resolved["human_review"]["state"] == "resolved"
    assert resolved["human_review"]["resolved_by"] == "analyst.test"
