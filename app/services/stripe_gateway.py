from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from stripe import StripeClient

from app.config import Settings
from app.models import StripeSnapshot


class StripeGateway:
    """Retrieves Stripe-shaped payment data through Stripe's official Python SDK."""

    def __init__(self, settings: Settings):
        self.client = StripeClient(
            settings.stripe_api_key,
            base_addresses={"api": settings.stripe_api_base},
            max_network_retries=1,
        )

    @staticmethod
    def _as_dict(value: Any) -> dict[str, Any]:
        # stripe-python 15.x exposes StripeObject.to_dict(). Older releases used
        # to_dict_recursive(). Avoid dict(value): StripeObject is not a Mapping
        # and Python would probe value[0], producing the misleading KeyError(0).
        if hasattr(value, "to_dict"):
            return value.to_dict(recursive=True, for_json=True)
        if hasattr(value, "to_dict_recursive"):
            return value.to_dict_recursive()
        if isinstance(value, Mapping):
            return dict(value)
        raise TypeError(
            f"Unsupported Stripe response type: {type(value).__name__}"
        )

    @staticmethod
    def _dict(value: Any) -> dict[str, Any]:
        return value if isinstance(value, dict) else {}

    def fetch_snapshot(self, transaction: dict[str, Any]) -> StripeSnapshot:
        payment_intent = self._as_dict(
            self.client.v1.payment_intents.retrieve(transaction["payment_intent_id"])
        )
        charge = self._as_dict(
            self.client.v1.charges.retrieve(transaction["charge_id"])
        )
        customer = self._as_dict(
            self.client.v1.customers.retrieve(transaction["customer_id"])
        )
        payment_method = self._as_dict(
            self.client.v1.payment_methods.retrieve(transaction["payment_method_id"])
        )

        card = self._dict(payment_method.get("card"))
        billing = self._dict(payment_method.get("billing_details"))
        billing_address = self._dict(billing.get("address"))

        # Stripe fixtures may place billing details on the Charge instead.
        if not billing_address:
            charge_billing = self._dict(charge.get("billing_details"))
            billing_address = self._dict(charge_billing.get("address"))

        shipping = self._dict(payment_intent.get("shipping"))
        shipping_address = self._dict(shipping.get("address"))
        if not shipping_address:
            charge_shipping = self._dict(charge.get("shipping"))
            shipping_address = self._dict(charge_shipping.get("address"))

        # If PaymentMethod.card is absent in a particular fixture, the Charge often
        # contains equivalent card details under payment_method_details.card.
        if not card:
            pmd = self._dict(charge.get("payment_method_details"))
            card = self._dict(pmd.get("card"))

        return StripeSnapshot(
            requested_payment_intent_id=transaction["payment_intent_id"],
            requested_charge_id=transaction["charge_id"],
            requested_customer_id=transaction["customer_id"],
            requested_payment_method_id=transaction["payment_method_id"],
            mock_payment_intent_id=payment_intent.get("id"),
            mock_charge_id=charge.get("id"),
            mock_customer_id=customer.get("id"),
            mock_payment_method_id=payment_method.get("id"),
            amount=payment_intent.get("amount") or charge.get("amount"),
            currency=payment_intent.get("currency") or charge.get("currency"),
            payment_status=payment_intent.get("status"),
            charge_status=charge.get("status"),
            charge_paid=charge.get("paid"),
            card_brand=card.get("brand"),
            card_funding=card.get("funding"),
            card_country=card.get("country"),
            card_fingerprint=card.get("fingerprint"),
            card_last4=card.get("last4"),
            billing_country=billing_address.get("country"),
            shipping_country=shipping_address.get("country"),
            customer_email=customer.get("email"),
            customer_name=customer.get("name"),
            sdk_calls=[
                "client.v1.payment_intents.retrieve",
                "client.v1.charges.retrieve",
                "client.v1.customers.retrieve",
                "client.v1.payment_methods.retrieve",
            ],
        )
