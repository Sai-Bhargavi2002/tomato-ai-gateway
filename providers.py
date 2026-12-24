import os
import httpx
from dotenv import load_dotenv

load_dotenv()

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

GROQ_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"

PROVIDERS = {
    "groq": {
        "url": GROQ_ENDPOINT,
        "key": GROQ_API_KEY,
        "model": "openai/gpt-oss-20b",
        "cost_per_1k": 0.005,
    },
    "gemini": {
        "url": GEMINI_ENDPOINT,
        "key": GEMINI_API_KEY,
        "model": "gemini-3.5-flash-lite",
        "cost_per_1k": 0.01,
    },
}

async def call_provider(provider_name: str, payload: dict, chaos_fail_provider: str | None = None):
    if chaos_fail_provider and chaos_fail_provider.lower() == provider_name.lower():
        raise RuntimeError(f"Chaos simulated failure for {provider_name}")

    cfg = PROVIDERS[provider_name]
    req_body = {
        "model": cfg["model"],
        "messages": payload.get("messages", []),
        "temperature": payload.get("temperature", 0.7),
    }
    if "tools" in payload:
        req_body["tools"] = payload["tools"]

    headers = {
        "Authorization": f"Bearer {cfg['key']}",
        "Content-Type": "application/json",
    }

    print(f"[PROVIDER] Calling {provider_name} ({cfg['model']})...")
    async with httpx.AsyncClient(timeout=10.0) as client:
        res = await client.post(cfg["url"], json=req_body, headers=headers)
        if res.status_code == 429 or res.status_code >= 500:
            raise RuntimeError(f"{provider_name} returned HTTP {res.status_code}")
        res.raise_for_status()
        return res.json()