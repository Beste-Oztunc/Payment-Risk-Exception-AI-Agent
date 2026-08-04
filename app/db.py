from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.models import DecisionResult, HumanReview, StripeSnapshot, TransactionSeed


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS transactions (
                    id TEXT PRIMARY KEY,
                    scenario_key TEXT NOT NULL,
                    scenario_label TEXT NOT NULL,
                    transaction_id TEXT NOT NULL UNIQUE,
                    customer_id TEXT NOT NULL,
                    payment_intent_id TEXT NOT NULL,
                    charge_id TEXT NOT NULL,
                    payment_method_id TEXT NOT NULL,
                    merchant_context_json TEXT NOT NULL,
                    stripe_snapshot_json TEXT,
                    decision_json TEXT,
                    human_review_json TEXT,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    transaction_row_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(transaction_row_id) REFERENCES transactions(id) ON DELETE CASCADE
                )
                """
            )

    def count(self) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS count FROM transactions").fetchone()
        return int(row["count"])

    def clear(self) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM audit_events")
            conn.execute("DELETE FROM transactions")

    def seed(self, row_id: str, seed: TransactionSeed) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO transactions (
                    id, scenario_key, scenario_label, transaction_id, customer_id,
                    payment_intent_id, charge_id, payment_method_id,
                    merchant_context_json, stripe_snapshot_json, decision_json,
                    human_review_json, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, 'not_evaluated', ?, ?)
                """,
                (
                    row_id,
                    seed.scenario_key,
                    seed.scenario_label,
                    seed.transaction_id,
                    seed.customer_id,
                    seed.payment_intent_id,
                    seed.charge_id,
                    seed.payment_method_id,
                    seed.merchant_context.model_dump_json(),
                    now,
                    now,
                ),
            )
        self.add_audit(row_id, "transaction.seeded", "demo_loader", {"scenario": seed.scenario_key})
        return self.get(row_id)

    def list(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM transactions ORDER BY created_at ASC, id ASC"
            ).fetchall()
        return [self._decode(dict(row), include_audit=False) for row in rows]

    def get(self, row_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM transactions WHERE id = ?", (row_id,)).fetchone()
        if row is None:
            raise KeyError(row_id)
        return self._decode(dict(row), include_audit=True)

    def get_by_transaction_id(self, transaction_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM transactions WHERE transaction_id = ?", (transaction_id,)
            ).fetchone()
        if row is None:
            raise KeyError(transaction_id)
        return self._decode(dict(row), include_audit=True)

    def set_snapshot(self, row_id: str, snapshot: StripeSnapshot) -> dict[str, Any]:
        self._update(
            row_id,
            stripe_snapshot_json=snapshot.model_dump_json(),
            decision_json=None,
            human_review_json=None,
            status="not_evaluated",
            updated_at=utc_now(),
        )
        self.add_audit(
            row_id,
            "stripe.snapshot_retrieved",
            "stripe_gateway",
            {"sdk_calls": snapshot.sdk_calls},
        )
        return self.get(row_id)

    def set_decision(self, row_id: str, decision: DecisionResult, actor: str) -> dict[str, Any]:
        self._update(
            row_id,
            decision_json=decision.model_dump_json(),
            human_review_json=None,
            status=decision.status,
            updated_at=utc_now(),
        )
        self.add_audit(
            row_id,
            "decision.recorded",
            actor,
            {
                "status": decision.status,
                "source": decision.source,
                "confidence": decision.confidence,
                "mcp_tool_calls": decision.mcp_tool_calls,
            },
        )
        return self.get(row_id)

    def create_human_review(
        self,
        row_id: str,
        decision: DecisionResult,
        review: HumanReview,
        actor: str,
    ) -> dict[str, Any]:
        self._update(
            row_id,
            decision_json=decision.model_dump_json(),
            human_review_json=review.model_dump_json(),
            status="under_investigation",
            updated_at=utc_now(),
        )
        self.add_audit(
            row_id,
            "human_review.created",
            actor,
            {
                "reason": review.reason,
                "requested_information": review.requested_information,
                "mcp_tool_calls": decision.mcp_tool_calls,
            },
        )
        return self.get(row_id)

    def resolve_human_review(
        self,
        row_id: str,
        resolution: str,
        analyst: str,
        note: str | None,
    ) -> dict[str, Any]:
        transaction = self.get(row_id)
        raw_review = transaction.get("human_review")
        if not raw_review or raw_review.get("state") != "pending":
            raise ValueError("This transaction does not have a pending human review")

        review = HumanReview.model_validate(raw_review).model_copy(
            update={
                "state": "resolved",
                "resolved_at": datetime.now(timezone.utc),
                "resolved_by": analyst,
                "resolution": resolution,
                "note": note,
            }
        )
        prior = transaction.get("decision") or {}
        decision = DecisionResult(
            status=resolution,
            source="human_analyst",
            model_name=None,
            confidence=1.0,
            summary=f"Human analyst {analyst} resolved the pending review as {resolution}.",
            risk_factors=prior.get("risk_factors", []),
            mitigating_factors=prior.get("mitigating_factors", []),
            mismatches=prior.get("mismatches", []),
            missing_information=prior.get("missing_information", []),
            recommended_action=(
                "Proceed with the payment according to the analyst's approval."
                if resolution == "approved"
                else "Block or cancel the payment according to the analyst's denial."
            ),
            mcp_tool_calls=prior.get("mcp_tool_calls", []),
        )
        self._update(
            row_id,
            decision_json=decision.model_dump_json(),
            human_review_json=review.model_dump_json(),
            status=resolution,
            updated_at=utc_now(),
        )
        self.add_audit(
            row_id,
            "human_review.resolved",
            analyst,
            {"resolution": resolution, "note": note},
        )
        return self.get(row_id)

    def list_pending_reviews(self) -> list[dict[str, Any]]:
        return [item for item in self.list() if item["status"] == "under_investigation"]

    def add_audit(self, row_id: str, event_type: str, actor: str, details: dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_events (
                    transaction_row_id, event_type, actor, details_json, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (row_id, event_type, actor, json.dumps(details), utc_now()),
            )

    def _audit_for(self, row_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, event_type, actor, details_json, created_at
                FROM audit_events
                WHERE transaction_row_id = ?
                ORDER BY id ASC
                """,
                (row_id,),
            ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "event_type": row["event_type"],
                "actor": row["actor"],
                "details": json.loads(row["details_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def _update(self, row_id: str, **fields: Any) -> None:
        assignments = ", ".join(f"{name} = ?" for name in fields)
        values = list(fields.values()) + [row_id]
        with self.connect() as conn:
            cursor = conn.execute(
                f"UPDATE transactions SET {assignments} WHERE id = ?", values
            )
            if cursor.rowcount == 0:
                raise KeyError(row_id)

    def _decode(self, row: dict[str, Any], include_audit: bool) -> dict[str, Any]:
        row["merchant_context"] = json.loads(row.pop("merchant_context_json"))

        raw_snapshot = row.pop("stripe_snapshot_json")
        raw_decision = row.pop("decision_json")
        raw_review = row.pop("human_review_json")

        row["stripe_snapshot"] = json.loads(raw_snapshot) if raw_snapshot else None
        row["decision"] = json.loads(raw_decision) if raw_decision else None
        row["human_review"] = json.loads(raw_review) if raw_review else None
        row["audit_events"] = self._audit_for(row["id"]) if include_audit else []
        return row
