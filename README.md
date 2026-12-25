# 🍅 Tomato AI Platform — Production LLM Gateway

An OpenAI-compatible central LLM Gateway built with **Python, FastAPI, httpx, Pydantic, and SQLite** for multi-team routing, resilience, cost/rate governance, PII guardrails, semantic caching, prompt versioning, automated evals, and real-time observability.

---

## Key Features Implemented

| Requirement | Implementation | File(s) |
|---|---|---|
| **M1: OpenAI-Compatible Gateway** | `POST /v1/chat/completions` supporting SSE `stream: true`, `tools`, and 2 real LLM providers (`groq` via `openai/gpt-oss-20b`, `gemini` via `gemini-3.5-flash-lite`) | `main.py`, `providers.py` |
| **M2: Routing, Fallback & Circuit Breaker** | Policy-based routing (`cheapest`, `fastest`, `best_quality`) for `model: "auto"`, automatic fallback on 429/5xx/timeouts/`X-Tomato-Chaos`, and 3-failure / 30s circuit breaker | `main.py`, `providers.py` |
| **M3: Rate Limits & INR Budgets** | Per-team sliding-window RPM limiter (`429`) and token-to-₹ budget enforcement (`402`) persisted in SQLite | `main.py`, `database.py` |
| **M4: Per-Team Semantic Cache** | Team-isolated similarity cache (`X-Cache-Threshold`, default `0.85`) bypassing `stream`/`tools`. Verified live cache hit in **6.19 ms at ₹0.0** | `cache.py`, `main.py` |
| **M5: Guardrails** | Regex PII redaction (Indian mobile, email, Aadhaar, PAN) before LLM calls & logs, blocked-topics filter (`400`), JSON validation with 1 repair retry (`422`) | `guardrails.py`, `main.py` |
| **M6: Prompt Registry** | SQLite-backed versioned prompts (`v1`, `v2`) switchable live with zero server restart via `/api/prompts` | `database.py`, `main.py` |
| **M7: Automated Eval Runner** | Concurrent `v1` vs `v2` prompt evaluation via `asyncio.gather` comparing accuracy (`100%` on 4/4 cases), latency, and ₹ cost | `evals.py`, `main.py` |
| **M8: Reference Refund Agent** | Tomato Refund-Resolution Agent using OpenAI `tools` (`check_order_status`, `issue_refund`) routing all calls through the gateway | `agent.py` |
| **G1: Async Tracing & Dashboard** | Non-blocking `asyncio.Queue` (`TRACE_QUEUE`) background writer + HTML Observability Dashboard (`GET /dashboard`) with `p50`/`p95` latency | `database.py`, `dashboard.py` |
| **G2: 50-Stream Load Test** | Concurrent SSE load test (`load_test.py`) + Architecture docs | `load_test.py`, `ARCHITECTURE.md` |

---

## Local Setup

```bash
git clone https://github.com/Sai-Bhargavi2002/tomato-ai-gateway.git
cd tomato-ai-gateway
python -m venv venv
# Windows: venv\Scripts\activate  |  Linux/Mac: source venv/bin/activate
pip install -r requirements.txt