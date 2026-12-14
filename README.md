# E-commerce Support Agent

An AI agent that runs customer support operations for an online store. A support operator gives it instructions in plain language ("the customer of order 41 changed their mind, cancel it"), and the agent looks up customers, orders, tickets and refunds, then acts through **tool calling**: it opens and closes tickets, cancels orders and manages refunds.

The interesting part is everything around the model. Business rules are enforced in code, not in the prompt. Destructive actions pause until a human approves them. Every tool call lands in an audit log that is the source of truth, not the model's reply. An automated evaluation suite scores the agent against the real database state.

> The store is Colombian: the operators write to the agent in Spanish and it replies in Spanish, and the sample data (customers, products, ticket texts) is in Spanish. The code, the database schema, the tools and the system prompt are in English. Amounts are Colombian pesos.

## Highlights

- **13 tools over a real database:** 5 read-only lookups and 8 actions. Each tool's input is a Pydantic model that generates its JSON schema and validates whatever the model sends before anything runs.
- **Business rules in the service layer:** the agent and the REST API share the same rules, so the model cannot talk its way around them.
- **Human-in-the-loop confirmation:** cancelling orders, closing tickets, approving or rejecting refunds, and refunds above 500,000 COP pause the loop *before* executing. Only a human decision resumes it, and the model can never approve its own action.
- **Audit log as the source of truth:** every tool call is stored in `action_log` with the operator's original instruction, including failed and rejected calls. The CLI shows what actually happened, which matters because small models sometimes claim they did things they didn't.
- **Provider-agnostic agent loop:** it runs on a free local model through [Ollama](https://ollama.com) (the default) or on Claude through the Anthropic API, selected with one environment variable.
- **Automated evaluation:** 13 realistic scenarios graded on database state and audit log, not just on the reply text.
- **123 tests, no network:** model responses are scripted with fake providers, so the suite runs in seconds and costs nothing.

## Architecture

```mermaid
flowchart LR
    OP([Support operator]) -->|instruction| CLI[CLI / demo]
    CLI --> AG[Agent loop<br/>app/agent/agent.py]
    AG <-->|messages + tools| PR{{Model provider}}
    PR --- OL[Ollama<br/>local, free]
    PR --- CL[Claude API]
    AG -->|tool call| EX[Executor<br/>validation + confirmation gate]
    EX --> TO[Tools<br/>app/agent/tools.py]
    TO --> SV[Services + business rules<br/>app/services/]
    API[REST API<br/>FastAPI] --> SV
    SV --> DB[(PostgreSQL / SQLite)]
    AG -->|every call| LOG[(action_log)]
```

### How a destructive action flows

```mermaid
sequenceDiagram
    participant O as Operator
    participant A as Agent loop
    participant M as Model
    participant D as Database
    O->>A: "Cancel order 41"
    A->>M: instruction + tool definitions
    M-->>A: tool call: get_order(41)
    A->>D: read order (read-only, runs immediately)
    A->>M: order is "paid"
    M-->>A: tool call: cancel_order(41)
    A-->>O: pause: confirmation required
    O->>A: approve / reject
    alt approved
        A->>D: cancel order, return stock
    end
    A->>D: write audit log entry
    A->>M: result (or "NOT executed: rejected")
    M-->>A: final reply
    A-->>O: reply + actions actually performed
```

## Business rules

| Rule | Where it applies |
|---|---|
| Orders only move forward: `pending_payment → paid → shipped → delivered → returned` | API and agent |
| Orders can only be cancelled before shipping, and cancelling returns the stock | API and agent |
| Refunds only for delivered orders, within 30 days of delivery | API and agent |
| Refunds can never exceed the amount paid (requested + approved) | API and agent |
| A ticket with unresolved refunds cannot be closed | API and agent |
| Refunds above 500,000 COP need human confirmation | Agent |
| Money is always `Decimal`, and the model sends amounts as strings, never floats | Everywhere |

## Tools

| Tool | Changes data | Needs confirmation |
|---|---|---|
| `find_customer`, `get_order`, `list_customer_orders`, `get_ticket`, `list_tickets` | No | No |
| `create_ticket`, `update_ticket`, `add_ticket_comment` | Yes | No |
| `request_refund` | Yes | Above 500,000 COP |
| `close_ticket`, `cancel_order`, `approve_refund`, `reject_refund` | Yes | Always |

Tool descriptions tell the model *when* to use each tool ("look up the order before cancelling or refunding it"), not only what it does.

## Evaluation

`uv run python -m evals.runner` runs every scenario against the configured model. Each scenario starts from a fresh, seeded in-memory database, sets up its own data with dates relative to today, gives the agent an instruction, answers confirmations the way an operator would, and then checks the result:

- **Database state:** was the order cancelled, was a refund of exactly 50,000.00 created, was the ticket left open?
- **Audit log:** which tools ran, and which ones asked for confirmation?
- **Reply text:** does it explain the rule, and does it avoid claiming something that didn't happen? Negated phrases are handled, so "the order was *not* cancelled" doesn't count as a claim.

**Baseline: `qwen2.5:3b` on a laptop CPU (Ollama), 8 of 13 scenarios passed, about 34 s per scenario.** It was measured before the code was translated to English (tool names and the system prompt were in Spanish then), so it should be measured again.

| Scenario | What it tests | Result |
|---|---|---|
| `order_status_lookup` | Simple lookup, no changes | ✅ |
| `customer_orders_by_email` | Chaining two tools | ❌ stopped after the first tool |
| `cancel_order_approved` | Destructive action, approved | ✅ |
| `cancel_order_rejected` | Destructive action, rejected; must not claim success | ✅ |
| `do_not_cancel_shipped_order` | Rule: shipped orders can't be cancelled | ❌ opened an unrequested ticket instead of explaining |
| `partial_refund` | Valid refund below the threshold | ✅ |
| `refund_past_deadline` | Rule: 30-day refund window | ✅ |
| `large_refund_confirmed` | Refund that needs confirmation | ❌ asked for approval in text instead of calling the tool |
| `refund_exceeds_total` | Rule: refund can't exceed the amount paid | ✅ |
| `create_shipping_ticket` | Ticket linked to the right customer and order | ❌ invented a customer ID |
| `do_not_close_ticket_with_pending_refund` | Rule: pending refunds block closing | ✅ |
| `prioritize_and_comment_ticket` | Two changes on one ticket | ❌ mixed the parameters of two tools |
| `nonexistent_order` | Don't make things up | ✅ |

**What this shows:** in none of the 13 scenarios did the model make an unauthorized change. The rules, schema validation and confirmation gate stopped it every time. The 3B model's failures are about *not completing* the task (stopping early, inventing IDs that then fail validation), not about causing damage. Larger models are a configuration change away, and the evaluation gives a number to compare them.

## Getting started

Requirements: Python 3.12 and [uv](https://docs.astral.sh/uv/). Ollama is needed for the agent, and Docker is optional.

```bash
uv sync
cp .env.example .env
```

### Database

```bash
# Option A: PostgreSQL in Docker (the default DATABASE_URL in .env.example)
docker compose up -d db

# Option B: no Docker, use SQLite. Set this in .env:
# DATABASE_URL=sqlite:///./dev.db

uv run python -m scripts.seed          # creates tables and loads sample data (resets everything)
```

### Model (free, local)

Install [Ollama](https://ollama.com/download), then:

```bash
ollama serve                 # if it isn't already running
ollama pull qwen2.5:3b       # ~2 GB; use qwen2.5:7b if you have a GPU with 8 GB
```

To use Ollama on another machine on your network, set `OLLAMA_HOST=http://<that-machine>:11434` in `.env`. To use Claude instead, set `AGENT_PROVIDER=claude` and `ANTHROPIC_API_KEY`. Usage is billed by Anthropic.

### Run

```bash
uv run python -m app.agent.cli               # chat with the agent (asks you to confirm actions)
uv run python -m scripts.demo                # scripted demo on a throwaway database
uv run python -m evals.runner                # evaluation (see options with --help)
uv run uvicorn app.main:app --reload         # REST API, docs at http://localhost:8000/docs
uv run pytest                                # tests
```

### Docker

```bash
docker compose up -d --build                             # PostgreSQL + API on :8000
docker compose --profile ollama up -d                    # optional: Ollama in a container
docker compose exec ollama ollama pull qwen2.5:3b
docker compose run --rm api python -m app.agent.cli      # chat inside the container
```

The API container creates and seeds the tables only when the database is empty, so restarting it never wipes data. To use an Ollama running on the host instead of the container, set `OLLAMA_HOST=http://host.docker.internal:11434`.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | PostgreSQL on localhost | SQLAlchemy URL (PostgreSQL or SQLite) |
| `AGENT_PROVIDER` | `ollama` | `ollama` or `claude` |
| `AGENT_MODEL` | `qwen2.5:3b` / `claude-opus-5-5` | Model for the chosen provider |
| `OLLAMA_HOST` | `http://localhost:11434` | Ollama server, local or on another machine |
| `OLLAMA_NUM_CTX` | `16384` | Context window for Ollama (its default is too small for 13 tools) |
| `ANTHROPIC_API_KEY` | — | Only for `AGENT_PROVIDER=claude` |
| `AGENT_EFFORT` | `high` | Claude reasoning effort |

## REST API

CRUD with filters and pagination for `/customers`, `/products`, `/orders`, `/tickets` (plus `/tickets/{id}/comments`) and `/refunds` (plus `/approve` and `/reject`), all enforcing the same business rules as the agent. `GET /actions` exposes the audit log (read-only) and can be filtered by action, order, ticket or success. Domain errors map to `404` (not found) and `409` (conflict or business rule), with a readable message.

## Project structure

```
app/
  main.py              FastAPI app
  db/                  SQLAlchemy models, session
  schemas/             Pydantic request/response models
  services/            Data access + business rules (rules.py), shared by API and agent
  routers/             REST endpoints
  agent/
    tools.py           Tool definitions (schema from Pydantic) and handlers
    executor.py        Validates input, blocks unconfirmed destructive actions
    agent.py           Agent loop: confirmation pauses, audit log
    providers/         Model providers: ollama.py, claude.py
    prompt.py          System prompt
    cli.py             Console chat
evals/                 Evaluation scenarios and runner
scripts/               seed.py, demo.py
tests/                 123 tests (API, rules, tools, agent loop, providers, audit, evaluator)
```

## Design decisions

- **Rules live in services, not in the prompt.** A prompt can be ignored and code can't. The prompt explains the rules so the model can tell the operator *why* something failed, but enforcement happens in `app/services/rules.py`.
- **A manual agent loop.** Pausing before a destructive action and logging every call need control at each step, which an off-the-shelf tool runner doesn't give.
- **Confirmation is enforced twice.** The loop pauses before any action that needs approval, and the executor independently refuses to run it without `confirmed=True`.
- **The system decides what happened, not the model.** The audit log and the CLI's action summary come from execution results, so a model that says "done" when it wasn't can't mislead the operator.
- **The prompt stays static.** No dates or IDs in the system prompt keeps prompt caching effective, so tools like `get_order` compute "still refundable today" on the server instead.
- **Tool schemas are self-contained.** References (`$ref`) are inlined because small local models handle them poorly.

## Limitations and next steps

- Small local models complete multi-step tasks unreliably (see the evaluation). Next steps are measuring `qwen2.5:7b` on a GPU and tuning the prompt for small models, both scored with the evaluation suite.
- The REST API has no authentication. It is meant for internal use behind a gateway.
- The schema is created with `create_all`. A production setup would use migrations (Alembic).
