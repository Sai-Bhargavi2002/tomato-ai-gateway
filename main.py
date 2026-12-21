import os
import time
import uuid
import json
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from dotenv import load_dotenv
from providers import PROVIDERS, call_provider

load_dotenv()
app = FastAPI(title="Tomato AI Gateway")

ENABLE_EVAL_HOOKS = os.getenv("ENABLE_EVAL_HOOKS", "true").lower() == "true"

TEAMS = {
    "sk-tomato-demo": {"policy": "cheapest", "rpm": 60, "budget_inr": 500.0, "blocked_topics": []}
}
CIRCUIT_FAILURES = {"groq": 0, "gemini": 0}
CIRCUIT_OPEN_UNTIL = {"groq": 0.0, "gemini": 0.0}

def get_provider_order(policy: str) -> list[str]:
    if policy == "best_quality":
        return ["gemini", "groq"]
    return ["groq", "gemini"]

@app.get("/")
def health():
    return {"status": "Tomato AI Gateway is running"}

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
    TEAMS[api_key] = {
        "policy": body.get("policy", "cheapest"),
        "rpm": body.get("rpm", 60),
        "budget_inr": body.get("budget_inr", 100.0),
        "blocked_topics": body.get("blocked_topics", []),
    }
    return {"api_key": api_key}

@app.post("/v1/chat/completions")
async def chat_completions(
    request: Request,
    authorization: str | None = Header(default=None),
    x_tomato_chaos: str | None = Header(default=None),
):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer API key")
    api_key = authorization.split(" ", 1)[1].strip()
    team = TEAMS.get(api_key)
    if not team:
        raise HTTPException(status_code=401, detail="Invalid team API key")

    payload = await request.json()
    chaos_fail = None
    if x_tomato_chaos and "fail-provider=" in x_tomato_chaos:
        chaos_fail = x_tomato_chaos.split("fail-provider=", 1)[1].strip()

    order = get_provider_order(team["policy"])
    last_error = None

    for provider in order:
        if time.time() < CIRCUIT_OPEN_UNTIL[provider]:
            continue
        try:
            data = await call_provider(provider, payload, chaos_fail)
            CIRCUIT_FAILURES[provider] = 0

            if payload.get("stream"):
                content = data["choices"][0]["message"].get("content", "")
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

            return data
        except Exception as e:
            last_error = str(e)
            CIRCUIT_FAILURES[provider] += 1
            if CIRCUIT_FAILURES[provider] >= 3:
                CIRCUIT_OPEN_UNTIL[provider] = time.time() + 30

    raise HTTPException(status_code=502, detail=f"All providers failed: {last_error}")
