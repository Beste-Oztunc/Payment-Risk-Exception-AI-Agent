# Architecture

## Services

```text
Browser dashboard / Postman
            │
            ▼
FastAPI dashboard service :8000
  ├─ StripeGateway
  │    └─ stripe-python ──► stripe-mock :12111
  ├─ deterministic policy
  ├─ LLM agent
  │    └─ OpenAI Responses API or compatible endpoint
  ├─ MCP client ──────────► MCP server :8001/mcp
  └─ shared SQLite database
                              ▲
MCP server                    │
  ├─ get_transaction_context ─┘
  ├─ record_ai_decision
  ├─ create_human_review
  └─ list_pending_reviews
```

## Decision paths

### 1. Clean transaction

```text
Stripe snapshot + merchant context
        ▼
deterministic checks pass
        ▼
approved without LLM or MCP
```

### 2. Exception transaction

```text
deterministic checks find an exception
        ▼
real LLM receives MCP tool schemas
        ▼
LLM calls get_transaction_context
        ▼
MCP server reads shared SQLite and returns normalized context
        ▼
LLM calls record_ai_decision or create_human_review
        ▼
MCP server writes the result to shared SQLite
        ▼
dashboard displays the result
```

## Human boundary

The MCP server intentionally exposes no tool for resolving a pending review. The AI may create the handoff, but only this REST endpoint can resolve it:

```text
POST /api/reviews/{row_id}/resolve
```

