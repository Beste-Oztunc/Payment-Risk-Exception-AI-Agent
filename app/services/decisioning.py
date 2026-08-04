from __future__ import annotations

from typing import Any

from app.models import DecisionResult, MerchantContext, StripeSnapshot


AGENT_INSTRUCTIONS = """You are the Payments AI Decisioning Agent.

Your task is to evaluate one payment exception by using the MCP tools provided to you.

Required workflow:
1. First call get_transaction_context for the supplied transaction_row_id.
2. Review the Stripe fixture fields, merchant context, deterministic mismatches, risk factors,
   mitigating factors, and missing information returned by that tool.
3. Then call exactly one terminal tool:
   - record_ai_decision with status approved or denied; or
   - create_human_review when the evidence is mixed, incomplete, or requires customer verification.

Decision policy:
- Approve only when mitigating evidence clearly explains or outweighs the exception.
- Deny only when multiple independent high-risk signals reinforce one another.
- Create human review when evidence is ambiguous, contradictory, incomplete, or needs verification.
- Never invent facts.
- Never claim Stripe Mock performed risk analysis or maintained real transaction state.
- Do not resolve human reviews; no such tool is available to you.
- Use concise, audit-ready reasoning.
"""


def build_signals(snapshot: StripeSnapshot, merchant: MerchantContext) -> dict[str, Any]:
    mismatches: list[str] = []
    risk: list[str] = []
    mitigating: list[str] = []
    missing: list[str] = []

    if snapshot.card_country and merchant.ip_country != snapshot.card_country:
        mismatches.append(
            f"IP country {merchant.ip_country} differs from card country {snapshot.card_country}."
        )

    if snapshot.billing_country and snapshot.shipping_country:
        if snapshot.billing_country != snapshot.shipping_country:
            mismatches.append(
                f"Billing country {snapshot.billing_country} differs from shipping country {snapshot.shipping_country}."
            )

    if snapshot.card_country and snapshot.billing_country:
        if snapshot.card_country != snapshot.billing_country:
            mismatches.append(
                f"Card country {snapshot.card_country} differs from billing country {snapshot.billing_country}."
            )

    if merchant.recognized_device:
        mitigating.append("The device is recognized from prior account activity.")
    else:
        risk.append("The checkout is coming from an unrecognized device.")

    if merchant.mfa_completed:
        mitigating.append("Multi-factor authentication was completed.")
    else:
        risk.append("Multi-factor authentication was not completed.")
        missing.append("Successful step-up authentication")

    if merchant.recent_password_reset:
        risk.append("The account password was reset recently.")

    if merchant.card_fingerprint_seen_before:
        mitigating.append("The card fingerprint has successful history on the account.")
    else:
        risk.append("The card fingerprint has not been seen before on the account.")

    if merchant.account_age_days >= 365:
        mitigating.append("The account has more than one year of history.")
    elif merchant.account_age_days <= 14:
        risk.append("The account is less than two weeks old.")

    if merchant.previous_successful_payments >= 5:
        mitigating.append("The account has multiple successful prior payments.")
    elif merchant.previous_successful_payments == 0:
        risk.append("The account has no successful payment history.")

    amount_ratio: float | None = None
    if snapshot.amount is not None and merchant.typical_amount > 0:
        amount_ratio = snapshot.amount / merchant.typical_amount
        if amount_ratio >= 3:
            risk.append(
                f"The amount is {amount_ratio:.1f}× the customer's typical transaction amount."
            )
        elif amount_ratio <= 1.5:
            mitigating.append("The amount is within the customer's normal range.")

    if merchant.shipping_address_recently_changed:
        risk.append("The shipping address was changed recently.")

    if merchant.travel_notice_country:
        if merchant.travel_notice_country == merchant.ip_country:
            mitigating.append(
                f"A customer travel notice explains activity from {merchant.ip_country}."
            )
        else:
            risk.append("The recorded travel notice does not explain the current IP country.")

    if merchant.customer_support_note:
        risk.append(f"Customer-support context: {merchant.customer_support_note}")

    return {
        "mismatches": mismatches,
        "risk_factors": risk,
        "mitigating_factors": mitigating,
        "missing_information": missing,
        "amount_ratio": amount_ratio,
    }


def deterministic_approval(
    snapshot: StripeSnapshot,
    merchant: MerchantContext,
) -> DecisionResult | None:
    signals = build_signals(snapshot, merchant)
    amount_ratio = signals["amount_ratio"]

    clean = (
        snapshot.card_country is not None
        and snapshot.card_fingerprint is not None
        and not signals["mismatches"]
        and merchant.recognized_device
        and merchant.mfa_completed
        and not merchant.recent_password_reset
        and merchant.card_fingerprint_seen_before
        and not merchant.shipping_address_recently_changed
        and merchant.account_age_days >= 30
        and merchant.previous_successful_payments >= 1
        and (amount_ratio is None or amount_ratio <= 2)
    )
    if not clean:
        return None

    return DecisionResult(
        status="approved",
        source="deterministic_policy",
        model_name=None,
        confidence=0.99,
        summary="The transaction passed all deterministic continuity and consistency checks.",
        risk_factors=[],
        mitigating_factors=signals["mitigating_factors"],
        mismatches=[],
        missing_information=signals["missing_information"],
        recommended_action="Approve automatically without invoking the AI exception path.",
        mcp_tool_calls=[],
    )
