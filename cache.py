import time
import math
import re

# In-memory cache isolated per team: { api_key: [ { "vec": dict, "response": dict, "expires_at": float } ] }
TEAM_CACHE: dict[str, list[dict]] = {}
CACHE_STATS = {"hits": 0, "misses": 0}

def _text_to_vector(text: str) -> dict[str, float]:
    """Converts text into a lightweight word-frequency vector (zero external dependencies)."""
    words = re.findall(r"\w+", text.lower())
    vec: dict[str, float] = {}
    for w in words:
        vec[w] = vec.get(w, 0.0) + 1.0
    return vec

def _cosine_similarity(v1: dict[str, float], v2: dict[str, float]) -> float:
    """Measures how similar two prompts are from 0.0 (different) to 1.0 (identical)."""
    if not v1 or not v2:
        return 0.0
    common = set(v1.keys()) & set(v2.keys())
    dot = sum(v1[k] * v2[k] for k in common)
    mag1 = math.sqrt(sum(v * v for v in v1.values()))
    mag2 = math.sqrt(sum(v * v for v in v2.values()))
    if mag1 == 0 or mag2 == 0:
        return 0.0
    return dot / (mag1 * mag2)

def get_cached_response(api_key: str, prompt_text: str, threshold: float = 0.85) -> dict | None:
    entries = TEAM_CACHE.get(api_key, [])
    now = time.time()
    # Clean expired entries
    valid_entries = [e for e in entries if e["expires_at"] > now]
    TEAM_CACHE[api_key] = valid_entries

    query_vec = _text_to_vector(prompt_text)
    best_score = 0.0
    best_resp = None

    for entry in valid_entries:
        score = _cosine_similarity(query_vec, entry["vec"])
        if score >= threshold and score > best_score:
            best_score = score
            best_resp = entry["response"]

    if best_resp is not None:
        CACHE_STATS["hits"] += 1
        return best_resp

    CACHE_STATS["misses"] += 1
    return None

def store_cached_response(api_key: str, prompt_text: str, response: dict, ttl_seconds: int = 300):
    TEAM_CACHE.setdefault(api_key, []).append({
        "vec": _text_to_vector(prompt_text),
        "response": response,
        "expires_at": time.time() + ttl_seconds,
    })
