# TripCraft ADK Agent

> **Synthetic demo notice:** TripCraft is a strictly synthetic, toy multi-agent project built for learning and evaluation. All cities (*Port Verbena*, *Pinecrest*, *Cinderford*), attractions, restaurants, prices, and transit schedules are fictional. No real user, production, or internal data or credentials are used or stored anywhere in this repository.

TripCraft is a weekend trip and budget planning agent built with **Google's Agent Development Kit (`ADK`)** for Python. Given a traveler's destination, trip length, budget, pace, dietary needs, and accessibility requirements, TripCraft fans out parallel research across synthetic catalogs, drafts a day-by-day itinerary, runs a deterministic constraint validator in a bounded refinement loop, and returns a structured, budget-checked plan.

---

## Architecture

```mermaid
flowchart TD
    U[User Request / HTTP API] --> G[before_model_guardrail<br/>Length & Prompt-Injection Checks]
    G --> I[intake_router<br/>Recalls Preferences & Extracts Constraints]
    I --> PA[Parallel Research Fan-Out]
    PA --> A[attractions_researcher]
    PA --> D[dining_researcher]
    PA --> T[transit_researcher]
    A --> J[Join & Draft Synthesis]
    D --> J
    T --> J
    J --> DR[itinerary_drafter]
    DR --> V[budget_validator<br/>Deterministic Cost, Pace, Diet & Access Checks]
    V -->|Violations & retries left| DR
    V -->|Passed or max retries reached| P[response_presenter<br/>gemini-2.5-flash]
    P --> H{HITL Confirmation Gate<br/>Unvalidated / $250+ Draft Save<br/>or Simulated Booking}
    H -->|Approved / Safe| O[User Response + OTel Trace + JSON Logs]
```

---

## Evaluation Criteria Mapping

| Criterion | Where It Lives in This Repo | Highlights |
| :--- | :--- | :--- |
| **Tool & Interface Design** | `app/tools/`, `app/schemas.py`, `app/server.py` | Strongly typed Pydantic schemas, consistent `{status, data, error_message}` envelopes, strict input bounds, read-only vs. state-mutating tool separation, and an A2A-style agent card at `/.well-known/agent.json`. |
| **Context & Memory** | `app/memory.py`, `app/tools/planning_tools.py` | `SessionService` factory (`InMemorySessionService` default, `DatabaseSessionService` via `SESSION_DB_URL`), `MemoryService` factory (`InMemoryMemoryService` default, optional `VertexAiMemoryBankService`), preference save/recall tools, and `build_bounded_context()` compaction. |
| **Orchestration & Logic** | `app/agent.py`, `app/sub_agents/`, `app/callbacks.py`, `app/tools/planning_tools.py` | Multi-agent ADK 2.x `Workflow` graph (parallel fan-out/fan-in, bounded refinement loop), **strategic two-tier model routing** (`gemini-2.5-flash` vs. `gemini-2.5-pro`), **native ADK Human-in-the-Loop (`HITL`) confirmation stops** (`FunctionTool(..., require_confirmation=...)` + `request_confirmation`), deterministic safety/audit callbacks, and structured `TripItinerary` output. |
| **Observability & Tracing** | `app/observability.py`, `app/server.py`, `tests/evals/` | OpenTelemetry tracing (JSONL default, console, or OTLP exporter), trace-correlated structured JSON logging with secret redaction, in-process latency/token metrics at `/metrics/summary`, and synthetic ADK evaluation dataset (`tripcraft.evalset.json`). |
| **Infrastructure & CI/CD** | `infra/Dockerfile`, `infra/docker-compose.yml`, `infra/terraform/`, `.github/workflows/ci.yml` | Multi-stage non-root Docker image, optional Jaeger OTLP compose profile, parameterized Cloud Run Terraform IaC (least-privilege SA, Artifact Registry, Secret Manager container, health probes), and GitHub Actions running `ruff`, `mypy`, `pytest`, secret scan, `terraform fmt/validate`, and Docker build. |

---

## Strategic Model Routing & Human-in-the-Loop (`HITL`)

### Model Routing Tiers
Configurable via `GEMINI_FAST_MODEL` and `GEMINI_REASONING_MODEL` (see `.env.example` and `infra/terraform/variables.tf`):

| Agent Node | Model Tier | Default Model | Rationale |
| :--- | :--- | :--- | :--- |
| `intake_router`, `attractions_researcher`, `dining_researcher`, `transit_researcher`, `budget_validator`, `response_presenter` | Fast | `gemini-2.5-flash` | Low-latency, cost-efficient intent extraction, parallel lookups, tool dispatch, and formatting. |
| `itinerary_drafter` | Reasoning | `gemini-2.5-pro` | Balances competing budget, pace, duplicate, dietary, and accessibility constraints across days and applies validator feedback. |

### Human-in-the-Loop Confirmation Stops
High-stakes or unvalidated mutations are gated with native ADK `FunctionTool(..., require_confirmation=...)` and `ToolContext.request_confirmation(...)`:
- **`book_trip_itinerary` (always gated):** `require_confirmation=True`. Simulates a booking (zero real charges) and emits a `SYNTH-*` confirmation code only after explicit traveler approval (`confirmed=True`).
- **`save_itinerary_draft` (conditionally gated):** `require_confirmation=requires_draft_confirmation`. Auto-saves validated drafts under `$250`, and pauses for human sign-off when `validation_passed` is `False` or `budget.total_usd >= $250`.

---

## Project Layout

```text
tripcraft-adk-agent/
├── .github/workflows/ci.yml       # Lint, typecheck, pytest, tf validate, secret scan, Docker build
├── app/
│   ├── agent.py                   # Root orchestrator & ADK App export
│   ├── callbacks.py               # Input/tool guardrails & telemetry callbacks
│   ├── memory.py                  # Session/memory factories & context compaction
│   ├── observability.py           # OTel tracing, redacted JSON logs & metrics
│   ├── schemas.py                 # Pydantic v2 models & tool envelopes
│   ├── server.py                  # FastAPI server, /healthz, /metrics/summary, agent card
│   ├── sub_agents/                # Specialized intake, research, draft, validate & present agents
│   ├── tools/                     # Typed catalog lookup & planning/validation tools
│   └── data/                      # 100% synthetic JSON fixtures
├── docs/
│   └── demo_script.md             # Optional 3-minute English demo walkthrough script
├── infra/
│   ├── Dockerfile                 # Multi-stage non-root container
│   ├── docker-compose.yml         # Local API + optional Jaeger tracing profile
│   └── terraform/                 # Parameterized GCP IaC (placeholders only, no .tfstate)
├── tests/
│   ├── unit/                      # Tools, schemas, memory, callbacks, observability
│   ├── integration/               # Mocked workflow & FastAPI endpoint tests
│   └── evals/                     # Golden synthetic ADK evalset & rubric config
├── .env.example
├── Makefile
└── pyproject.toml
```

---

## Quickstart

### 1. Local Setup (No Cloud Account Required for Tests)

```bash
cp .env.example .env
make install
make lint
make typecheck
make test
```

All unit and integration tests use deterministic mocks, so CI and local tests run with zero API keys.

### 2. Run TripCraft Interactively (Requires Personal Gemini API Key)

Set `GEMINI_API_KEY` in `.env`, then run either the ADK web playground or the FastAPI service:

```bash
# Option A: ADK web playground
make run-web

# Option B: FastAPI HTTP service (port 8080)
make run-api
```

Key HTTP endpoints:
- `GET /healthz` — liveness/readiness check
- `GET /.well-known/agent.json` — A2A-style agent capability card
- `GET /metrics/summary` — in-process counters and p95 tool latencies
- `POST /api/v1/plan` — synchronous trip-planning request endpoint

### 3. Run Evaluations

```bash
make eval
```

### 4. Container & Optional Local Tracing (Jaeger)

```bash
make docker-build
docker compose -f infra/docker-compose.yml --profile tracing up --build
# Open Jaeger UI at http://localhost:16686
```

### 5. Validate Terraform (No Credentials Required)

```bash
make tf-validate
```

See [infra/terraform/README.md](infra/terraform/README.md) for deployment instructions using placeholder variables.

---

## Sample Sanitized Log & Trace

```json
{"timestamp":"2026-01-15T18:20:01.104Z","level":"INFO","logger":"tripcraft.callbacks","message":"Tool call finished","trace_id":"4bf92f3577b34da6a3ce929d0e0e4736","span_id":"00f067aa0ba902b7","event":"after_tool","tool_name":"validate_itinerary_constraints","status":"ok","latency_ms":1.84}
```

```json
{"name":"tripcraft.tool.validate_itinerary_constraints","trace_id":"4bf92f3577b34da6a3ce929d0e0e4736","span_id":"00f067aa0ba902b7","duration_ms":1.842,"status":"UNSET","attributes":{"gen_ai.tool.name":"validate_itinerary_constraints","tripcraft.tool.status":"ok","tripcraft.tool.latency_ms":1.84}}
```

---

## Security Practices

- Zero secrets, API keys, `.env` files, or `.tfstate` files committed.
- Automatic secret-key and token-pattern redaction inside structured logs and exported spans.
- Prompt-injection, oversized-input, and path-traversal guardrails in deterministic ADK callbacks.
- Non-root container user and least-privilege IAM bindings in Terraform.
