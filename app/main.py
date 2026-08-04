from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import Settings, get_settings
from app.db import Database
from app.demo_cases import DEMO_CASES
from app.models import (
    DashboardSummary,
    DemoRunResponse,
    HealthResponse,
    MerchantContext,
    MCPToolInfo,
    ResolveReviewRequest,
    StripeSnapshot,
    TransactionResponse,
    TransactionSummary,
)
from app.services.agent import LLMConfigurationError, PaymentDecisionAgent
from app.services.decisioning import deterministic_approval
from app.services.mcp_client import MCPToolClient
from app.services.stripe_gateway import StripeGateway


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


def seed_demo_records(database: Database) -> None:
    for seed in DEMO_CASES:
        database.seed(f"row_{uuid.uuid4().hex[:10]}", seed)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    database = Database(settings.database_path)
    database.initialize()
    if database.count() == 0:
        seed_demo_records(database)

    mcp_client = MCPToolClient(settings.mcp_server_url)
    app.state.settings = settings
    app.state.database = database
    app.state.stripe_gateway = StripeGateway(settings)
    app.state.mcp_client = mcp_client
    app.state.agent = PaymentDecisionAgent(
        mcp_client=mcp_client,
        settings=settings,
    )
    yield


app = FastAPI(
    title="Payments AI Decisioning Agent",
    version="1.0.0",
    description=(
        "Payment-decisioning demonstration using Stripe's Python SDK and mock server, "
        "deterministic policy checks, a real LLM that invokes MCP tools, and a "
        "human-review dashboard."
    ),
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def db() -> Database:
    return app.state.database


def stripe_gateway() -> StripeGateway:
    return app.state.stripe_gateway


def mcp_client() -> MCPToolClient:
    return app.state.mcp_client


def agent() -> PaymentDecisionAgent:
    return app.state.agent


def require_transaction(database: Database, row_id: str) -> dict[str, Any]:
    try:
        return database.get(row_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Transaction not found") from exc


def to_summary(transaction: dict[str, Any]) -> TransactionSummary:
    snapshot = transaction.get("stripe_snapshot") or {}
    decision = transaction.get("decision") or {}
    return TransactionSummary(
        id=transaction["id"],
        scenario_label=transaction["scenario_label"],
        transaction_id=transaction["transaction_id"],
        customer_id=transaction["customer_id"],
        amount=snapshot.get("amount"),
        currency=snapshot.get("currency"),
        status=transaction["status"],
        source=decision.get("source", "none"),
        updated_at=transaction["updated_at"],
    )


def build_dashboard_summary(transactions: list[dict[str, Any]]) -> DashboardSummary:
    counts = {
        "approved": 0,
        "denied": 0,
        "under_investigation": 0,
        "not_evaluated": 0,
    }
    for item in transactions:
        counts[item["status"]] += 1
    return DashboardSummary(total=len(transactions), **counts)


async def evaluate_one(
    row_id: str,
    database: Database,
    gateway: StripeGateway,
    decision_agent: PaymentDecisionAgent,
) -> dict[str, Any]:
    transaction = require_transaction(database, row_id)
    try:
        snapshot: StripeSnapshot = await asyncio.to_thread(
            gateway.fetch_snapshot, transaction
        )
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Stripe Mock request failed for {transaction['transaction_id']}: {exc}",
        ) from exc

    transaction = database.set_snapshot(row_id, snapshot)
    merchant = MerchantContext.model_validate(transaction["merchant_context"])
    policy_decision = deterministic_approval(snapshot, merchant)
    if policy_decision is not None:
        return database.set_decision(
            row_id, policy_decision, actor="deterministic_policy"
        )

    try:
        await decision_agent.evaluate_exception(row_id)
    except LLMConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"MCP/LLM exception flow failed for {transaction['transaction_id']}: {exc}",
        ) from exc
    return database.get(row_id)


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health", response_model=HealthResponse)
async def health(
    settings: Settings = Depends(get_settings),
    tools: MCPToolClient = Depends(mcp_client),
) -> HealthResponse:
    mcp_status = "ok"
    tool_names: list[str] = []
    try:
        tool_names = [item["name"] for item in await tools.list_tools()]
    except Exception:
        mcp_status = "unavailable"
    return HealthResponse(
        status="ok",
        llm_model=settings.llm_model,
        llm_configured=settings.llm_is_configured(),
        stripe_api_base=settings.stripe_api_base,
        mcp_server_url=settings.mcp_server_url,
        mcp_status=mcp_status,
        mcp_tools=tool_names,
    )


@app.get("/api/mcp/tools", response_model=list[MCPToolInfo])
async def list_mcp_tools(tools: MCPToolClient = Depends(mcp_client)) -> list[dict]:
    try:
        return await tools.list_tools()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"MCP server unavailable: {exc}") from exc


@app.get("/api/transactions", response_model=list[TransactionSummary])
def list_transactions(database: Database = Depends(db)) -> list[TransactionSummary]:
    return [to_summary(item) for item in database.list()]


@app.get("/api/transactions/{row_id}", response_model=TransactionResponse)
def get_transaction(row_id: str, database: Database = Depends(db)) -> dict:
    return require_transaction(database, row_id)


@app.post("/api/transactions/{row_id}/evaluate", response_model=TransactionResponse)
async def evaluate_transaction(
    row_id: str,
    database: Database = Depends(db),
    gateway: StripeGateway = Depends(stripe_gateway),
    decision_agent: PaymentDecisionAgent = Depends(agent),
) -> dict:
    return await evaluate_one(row_id, database, gateway, decision_agent)


@app.post("/api/demo/run", response_model=DemoRunResponse)
async def run_demo(
    database: Database = Depends(db),
    gateway: StripeGateway = Depends(stripe_gateway),
    decision_agent: PaymentDecisionAgent = Depends(agent),
    settings: Settings = Depends(get_settings),
) -> DemoRunResponse:
    if not settings.llm_is_configured():
        raise HTTPException(
            status_code=503,
            detail=(
                "LLM_API_KEY is not configured. Edit the included .env file and "
                "restart Docker Compose before running the complete flow."
            ),
        )
    for transaction in database.list():
        await evaluate_one(transaction["id"], database, gateway, decision_agent)

    transactions = database.list()
    return DemoRunResponse(
        summary=build_dashboard_summary(transactions),
        transactions=[to_summary(item) for item in transactions],
    )


@app.post("/api/demo/reset", response_model=list[TransactionSummary])
def reset_demo(database: Database = Depends(db)) -> list[TransactionSummary]:
    database.clear()
    seed_demo_records(database)
    return [to_summary(item) for item in database.list()]


@app.get("/api/reviews/pending", response_model=list[TransactionSummary])
def pending_reviews(database: Database = Depends(db)) -> list[TransactionSummary]:
    return [to_summary(item) for item in database.list_pending_reviews()]


@app.post("/api/reviews/{row_id}/resolve", response_model=TransactionResponse)
def resolve_review(
    row_id: str,
    payload: ResolveReviewRequest,
    database: Database = Depends(db),
) -> dict:
    require_transaction(database, row_id)
    try:
        return database.resolve_human_review(
            row_id=row_id,
            resolution=payload.resolution,
            analyst=payload.analyst,
            note=payload.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
