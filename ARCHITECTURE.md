# Tomato AI Platform — System Architecture

## High-Level Request Flow

```text
+-------------------+       +--------------------------------------------------------+
|  Internal Teams   |       |              Tomato AI Gateway (main.py)               |
|  & Refund Agent   | ----> |                                                        |
|    (agent.py)     |       |  [HOT PATH - Low Latency]                              |
+-------------------+       |   1. Bearer Auth & SQLite Team Lookup                  |
                            |   2. Sliding-Window RPM Check (429) & INR Budget (402) |
                            |   3. Blocked Topics (400) & Regex PII Redaction        |
                            |   4. Per-Team Semantic Cache Lookup (cache.py)         |
                            |   5. Policy Router + Circuit Breaker + Fallback        |
                            +-------------+--------------------------+---------------+
                                          |                          | (non-blocking)
                                          v                          v
                            +---------------------------+   +------------------------+
                            |  Upstream LLM Providers   |   |  [ASYNC PATH]          |
                            |  - groq (gpt-oss-20b)     |   |  TRACE_QUEUE           |
                            |  - gemini (3.5-flash-lite)|   |  (asyncio.Queue)       |
                            |  + X-Tomato-Chaos Hook    |   |          |             |
                            +---------------------------+   |          v             |
                                                            |  trace_worker()        |
                                                            |          |             |
                                                            |          v             |
                                                            |  SQLite (tomato.db)    |
                                                            |  -> /dashboard (G1)    |
                                                            +------------------------+
```

---

## Key Design Decisions & Trade-offs

### 1. Hot Path vs. Async Path
- **Hot Path:** Authentication, RPM rate-limiting, INR budget verification, PII redaction, cache lookup, and upstream LLM invocation execute inline because the caller needs them to produce a safe, accurate response.
- **Async Path:** Writing request traces (`provider`, `latency_ms`, `tokens`, `cost_inr`, `redacted_prompt`) to SQLite is decoupled via `TRACE_QUEUE` (`asyncio.Queue`) and drained by a background `trace_worker()` coroutine (`database.py`). This ensures disk I/O never blocks or slows down user responses.

### 2. Circuit Breaker State Machine (`main.py`)
- Each provider (`groq`, `gemini`) starts in the **`CLOSED`** state (`failures = 0`).
- On retryable errors (`429`, `5xx`, timeouts, or `X-Tomato-Chaos: fail-provider=<name>`), `CIRCUIT_FAILURES[provider]` increments and the gateway immediately fails over to the backup provider.
- Once a provider hits **3 consecutive failures**, its circuit switches to **`OPEN`** for a **30-second cooldown** (`CIRCUIT_OPEN_UNTIL`). During this window, incoming requests bypass the failing provider immediately without waiting for timeouts. Any successful call resets failures to `0`.

### 3. Preventing Bad Cache Hits (`cache.py` & `main.py`)
- **Tenant Isolation:** Cache entries are scoped strictly by team `api_key`, preventing cross-team data leakage.
- **Configurable Threshold & TTL:** Lookups require similarity `>= X-Cache-Threshold` (default `0.85`) and respect TTL expiration.
- **PII-Safe Keys & Unsafe Request Bypass:** Prompts are redacted *before* generating cache keys, and caching is skipped completely whenever `stream: true` or `tools` are present (since tool-calling queries require live execution).

### 4. Tech Stack Choice & What Breaks First at 10x Traffic
- **Why SQLite + In-Memory State:** The brief allows any stack (`Tech stack: Any`). For a single-instance deployment on a free cloud tier, SQLite + `asyncio.Queue` + in-memory cache/RPM tracking provides zero-ops reliability with no external database downtime.
- **What Breaks at 10x Scale & Upgrade Path:**
  1. **Multi-Instance Rate Limits & Cache:** In-memory `REQUEST_TIMESTAMPS` and `cache.py` are local to one process; scaling horizontally across multiple workers/pods requires moving both to **Redis** (and **pgvector/Qdrant** for large-scale vector similarity).
  2. **SQLite Write Concurrency:** SQLite allows only one writer at a time (`spent_inr` updates + trace inserts); at 10x traffic, swap SQLite for **PostgreSQL** (control plane) and **Kafka / Redis Streams → ClickHouse** (telemetry).
  3. **Upstream Free-Tier RPM Limits:** As observed in `load_test.py` (`30/50` `200 OK` under a 50-stream burst), single free-tier provider keys saturate quickly; production scale requires provisioned enterprise throughput tiers and weighted load balancing across multiple provider keys.