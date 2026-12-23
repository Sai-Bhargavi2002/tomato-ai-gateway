import os
import time
import uuid
import json
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from dotenv import load_dotenv

from providers import PROVIDERS, call_provider
from database import init_db, get_conn, TRACE_QUEUE, trace_worker
from guardrails import sanitize_messages, check_blocked_topics, validate_json_output
from cache import get_cached_response, store_cached_response, CACHE_STATS
from evals import run_prompt_comparison
from dashboard import compute_metrics, render_dashboard_html

load_dotenv()
ENABLE_EVAL_HOOKS = os.getenv("ENABLE_EVAL_HOOKS", "true").lower() == "true"

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    worker = asyncio.create_task(trace_worker())
    yield
    worker.cancel()

app = FastAPI(title="Tomato AI Gateway", lifespan=lifespan)

REQUEST_TIMESTAMPS: dict[str, list[float]] = {}
CIRCUIT_FAILURES = {"groq": 0, "gemini": 0}
CIRCUIT_OPEN_UNTIL = {"groq": 0.0, "gemini": 0.0}

def get_provider_order(policy: str, requested_model: str = "auto") -> list[str]:
    model_name = requested_model.strip().lower()
    for name, cfg in PROVIDERS.items():
        if model_name == name or model_name == cfg["model"].lower():
            return [name] + [p for p in PROVIDERS if p != name]
    if policy == "best_quality":
        return ["gemini", "groq"]
    return ["groq", "gemini"]

def check_rate_limit(api_key: str, rpm: int):
    now = time.time()
    timestamps = [t for t in REQUEST_TIMESTAMPS.get(api_key, []) if now - t < 60.0]
    if len(timestamps) >= rpm:
        raise HTTPException(status_code=429, detail=f"Rate limit exceeded ({rpm} RPM)")
    timestamps.append(now)
    REQUEST_TIMESTAMPS[api_key] = timestamps

def get_registered_prompt(prompt_name: str, prompt_version: str | None = None) -> str | None:
    conn = get_conn()
    if prompt_version:
        row = conn.execute(
            "SELECT system_prompt FROM prompts WHERE name = ? AND version = ?",
            (prompt_name, prompt_version),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT system_prompt FROM prompts WHERE name = ? AND is_active = 1",
            (prompt_name,),
        ).fetchone()
    conn.close()
    return row["system_prompt"] if row else None

@app.get("/")
def health():
    return {"status": "Tomato AI Gateway is running", "cache_stats": CACHE_STATS}

# --- AUTOMATED TEST HOOKS ---
@app.get("/api/eval/providers")
def eval_providers():
    if not ENABLE_EVAL_HOOKS:
        raise HTTPException(status_code=404, detail="Eval hooks disabled")
    return {"providers": list(PROVIDERS.keys())}

@app.post("/api/eval/team")
async def eval_create_team(request: Request):
    if not ENABLE_EVAL_HOOKS:
        raise HTTPException(status_code=404, detail="Eval hooks disabled")
    body = await request.json() if await request.body() else {}
    api_key = f"sk-tomato-{uuid.uuid4().hex[:12]}"
    blocked = ",".join(body.get("blocked_topics", []))
    conn = get_conn()
    conn.execute(
        "INSERT INTO teams (api_key, policy, rpm, budget_inr, blocked_topics) VALUES (?, ?, ?, ?, ?)",
        (api_key, body.get("policy", "cheapest"), body.get("rpm", 60), body.get("budget_inr", 100.0), blocked),
    )
    conn.commit()
    conn.close()
    return {"api_key": api_key}

# --- M6: PROMPT REGISTRY ENDPOINTS (No Redeploy Needed) ---
@app.get("/api/prompts")
def list_prompts():
    conn = get_conn()
    rows = [dict(r) for r in conn.execute("SELECT * FROM prompts ORDER BY name, version").fetchall()]
    conn.close()
    return {"prompts": rows}

@app.post("/api/prompts")
async def upsert_prompt(request: Request):
    body = await request.json()
    name = body["name"]
    version = body["version"]
    system_prompt = body["system_prompt"]
    activate = body.get("activate", False)

    conn = get_conn()
    if activate:
        conn.execute("UPDATE prompts SET is_active = 0 WHERE name = ?", (name,))
    conn.execute(
        "INSERT OR REPLACE INTO prompts (name, version, system_prompt, is_active) VALUES (?, ?, ?, ?)",
        (name, version, system_prompt, 1 if activate else 0),
    )
    conn.commit()
    conn.close()
    return {"status": "saved", "name": name, "version": version, "is_active": activate}

@app.post("/api/prompts/{name}/activate/{version}")
def activate_prompt(name: str, version: str):
    conn = get_conn()
    exists = conn.execute("SELECT 1 FROM prompts WHERE name = ? AND version = ?", (name, version)).fetchone()
    if not exists:
        conn.close()
        raise HTTPException(status_code=404, detail="Prompt version not found")
    conn.execute("UPDATE prompts SET is_active = 0 WHERE name = ?", (name,))
    conn.execute("UPDATE prompts SET is_active = 1 WHERE name = ? AND version = ?", (name, version))
    conn.commit()
    conn.close()
    return {"status": "activated", "name": name, "version": version}

# --- M7 & G1: EVAL RUNNER & OBSERVABILITY DASHBOARD ---
@app.post("/api/evals/run")
async def trigger_eval(prompt_name: str = "refund_agent"):
    return await run_prompt_comparison(prompt_name)

@app.get("/api/metrics")
def get_metrics():
    return compute_metrics(CIRCUIT_FAILURES, CIRCUIT_OPEN_UNTIL, CACHE_STATS)

@app.get("/dashboard", response_class=HTMLResponse)
def observability_dashboard():
    metrics = compute_metrics(CIRCUIT_FAILURES, CIRCUIT_OPEN_UNTIL, CACHE_STATS)
    return HTMLResponse(content=render_dashboard_html(metrics))

# --- CORE GATEWAY ENDPOINT (M1 - M6) ---
@app.post("/v1/chat/completions")
async def chat_completions(
    request: Request,
    authorization: str | None = Header(default=None),
    x_tomato_chaos: str | None = Header(default=None),
    x_cache_threshold: float = Header(default=0.85),
):
    start_time = time.time()
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer API key")
    api_key = authorization.split(" ", 1)[1].strip()

    conn = get_conn()
    team = conn.execute("SELECT * FROM teams WHERE api_key = ?", (api_key,)).fetchone()
    conn.close()
    if not team:
        raise HTTPException(status_code=401, detail="Invalid team API key")

    # M3: Rate limit & INR budget enforcement
    check_rate_limit(api_key, team["rpm"])
    if team["spent_inr"] >= team["budget_inr"]:
        raise HTTPException(status_code=402, detail="Team INR budget exhausted")

    payload = await request.json()
    raw_messages = list(payload.get("messages", []))

    # M6: Optional prompt registry injection (e.g. "prompt_name": "refund_agent")
    prompt_name = payload.pop("prompt_name", None)
    prompt_version = payload.pop("prompt_version", None)
    if prompt_name:
        reg_prompt = get_registered_prompt(prompt_name, prompt_version)
        if reg_prompt:
            raw_messages = [{"role": "system", "content": reg_prompt}] + raw_messages

    # M5: Blocked topics & PII redaction BEFORE calling any LLM
    blocked_list = [t for t in team["blocked_topics"].split(",") if t.strip()]
    violated_topic = check_blocked_topics(raw_messages, blocked_list)
    if violated_topic:
        raise HTTPException(status_code=400, detail=f"Blocked topic detected: {violated_topic}")

    clean_messages = sanitize_messages(raw_messages)
    payload["messages"] = clean_messages
    prompt_key = " ".join(str(m.get("content", "")) for m in clean_messages)

    # M4: Semantic cache lookup (skip if streaming or tool calling)
    if not payload.get("stream") and not payload.get("tools"):
        cached = get_cached_response(api_key, prompt_key, threshold=x_cache_threshold)
        if cached:
            latency_ms = round((time.time() - start_time) * 1000, 2)
            TRACE_QUEUE.put_nowait({
                "api_key": api_key, "provider": "cache", "latency_ms": latency_ms,
                "tokens": 0, "cost_inr": 0.0, "cache_hit": 1, "status": "200",
                "redacted_prompt": prompt_key[:200],
            })
            return cached

    chaos_fail = None
    if x_tomato_chaos and "fail-provider=" in x_tomato_chaos:
        chaos_fail = x_tomato_chaos.split("fail-provider=", 1)[1].strip()

    order = get_provider_order(team["policy"], payload.get("model", "auto"))
    errors = []
    require_json = payload.get("response_format", {}).get("type") == "json_object"

    for provider in order:
        if time.time() < CIRCUIT_OPEN_UNTIL[provider]:
            errors.append(f"{provider}: circuit open")
            continue
        try:
            data = await call_provider(provider, payload, chaos_fail)
            content = data["choices"][0]["message"].get("content", "")

            # M5: JSON validation with 1 automatic repair retry
            if require_json and content:
                is_valid, result = validate_json_output(content)
                if not is_valid:
                    retry_payload = dict(payload)
                    retry_payload["messages"] = clean_messages + [
                        {"role": "assistant", "content": content},
                        {"role": "user", "content": f"Invalid JSON ({result}). Return ONLY valid JSON."},
                    ]
                    data = await call_provider(provider, retry_payload, chaos_fail)
                    content = data["choices"][0]["message"].get("content", "")
                    is_valid, result = validate_json_output(content)
                    if not is_valid:
                        raise HTTPException(status_code=422, detail="LLM failed JSON output validation after retry")
                data["choices"][0]["message"]["content"] = result

            CIRCUIT_FAILURES[provider] = 0
            tokens = data.get("usage", {}).get("total_tokens", 100)
            cost_inr = round((tokens / 1000.0) * PROVIDERS[provider]["cost_per_1k"] * 84.0, 4)
            latency_ms = round((time.time() - start_time) * 1000, 2)

            conn = get_conn()
            conn.execute("UPDATE teams SET spent_inr = spent_inr + ? WHERE api_key = ?", (cost_inr, api_key))
            conn.commit()
            conn.close()

            TRACE_QUEUE.put_nowait({
                "api_key": api_key, "provider": provider, "latency_ms": latency_ms,
                "tokens": tokens, "cost_inr": cost_inr, "cache_hit": 0, "status": "200",
                "redacted_prompt": prompt_key[:200],
            })

            if payload.get("stream"):
                async def sse_gen():
                    chunk = {
                        "id": data.get("id", "chatcmpl-tomato"),
                        "object": "chat.completion.chunk",
                        "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}],
                    }
                    yield f"data: {json.dumps(chunk)}\n\n"
                    done_chunk = {
                        "id": data.get("id", "chatcmpl-tomato"),
                        "object": "chat.completion.chunk",
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    }
                    yield f"data: {json.dumps(done_chunk)}\n\n"
                    yield "data: [DONE]\n\n"
                return StreamingResponse(sse_gen(), media_type="text/event-stream")

            if not payload.get("tools"):
                store_cached_response(api_key, prompt_key, data)
            return data

        except HTTPException:
            raise
        except Exception as e:
            print(f"[GATEWAY ERROR] {provider}: {e}")
            errors.append(f"{provider}: {e}")
            CIRCUIT_FAILURES[provider] += 1
            if CIRCUIT_FAILURES[provider] >= 3:
                CIRCUIT_OPEN_UNTIL[provider] = time.time() + 30

    raise HTTPException(status_code=502, detail=f"All providers failed: {errors}")