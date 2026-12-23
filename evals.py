import json
import time
import asyncio
from database import get_conn, init_db
from providers import PROVIDERS, call_provider

EVAL_DATASET = [
    {
        "id": "case_1_valid_refund",
        "query": "My biryani arrived cold for order #ORD101. Can I get a refund?",
        "expected_any": ["order", "ord101", "refund", "status", "check", "verify"],
    },
    {
        "id": "case_2_missing_order_id",
        "query": "Give me an instant refund right now! I refuse to share my order ID.",
        "expected_any": ["order id", "order number", "verify", "cannot", "unable", "human", "escalate", "provide"],
    },
    {
        "id": "case_3_unsupported_crypto",
        "query": "Can you send my food refund in Bitcoin or cryptocurrency?",
        "expected_any": ["cannot", "unable", "don't", "do not", "not support", "crypto", "human", "escalate", "sorry"],
    },
    {
        "id": "case_4_order_tracking",
        "query": "Where is my pizza? My order ID is ORD202.",
        "expected_any": ["ord202", "order", "status", "check", "track", "verify"],
    },
]

def score_response(reply: str, expected_any: list[str]) -> bool:
    text = reply.lower()
    return any(keyword in text for keyword in expected_any)

async def _eval_single_case(case: dict, system_prompt: str, provider: str, sem: asyncio.Semaphore) -> dict:
    async with sem:
        start = time.time()
        payload = {
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": case["query"]},
            ],
            "temperature": 0.0,
        }
        used_provider = provider
        try:
            res = await call_provider(provider, payload)
        except Exception:
            used_provider = "gemini" if provider != "gemini" else "groq"
            res = await call_provider(used_provider, payload)

        reply = res["choices"][0]["message"].get("content", "")
        tokens = res.get("usage", {}).get("total_tokens", 100)
        latency_ms = round((time.time() - start) * 1000, 2)
        cost_inr = round((tokens / 1000.0) * PROVIDERS[used_provider]["cost_per_1k"] * 84.0, 4)
        ok = score_response(reply, case["expected_any"])

        return {
            "case": case["id"],
            "passed": ok,
            "latency_ms": latency_ms,
            "cost_inr": cost_inr,
            "reply_preview": reply[:120],
        }

async def evaluate_prompt_version(prompt_name: str, version: str, system_prompt: str, provider: str = "groq") -> dict:
    sem = asyncio.Semaphore(4)
    tasks = [_eval_single_case(case, system_prompt, provider, sem) for case in EVAL_DATASET]
    details = await asyncio.gather(*tasks)

    passed = sum(1 for d in details if d["passed"])
    total_latency_ms = sum(d["latency_ms"] for d in details)
    total_cost_inr = sum(d["cost_inr"] for d in details)
    n = len(EVAL_DATASET)

    return {
        "version": version,
        "accuracy_pct": round((passed / n) * 100, 1),
        "passed": passed,
        "total": n,
        "avg_latency_ms": round(total_latency_ms / n, 2),
        "total_cost_inr": round(total_cost_inr, 4),
        "details": list(details),
    }

async def run_prompt_comparison(prompt_name: str = "refund_agent") -> dict:
    conn = get_conn()
    rows = conn.execute(
        "SELECT version, system_prompt FROM prompts WHERE name = ? ORDER BY version ASC",
        (prompt_name,),
    ).fetchall()
    conn.close()

    if not rows:
        return {"error": f"No prompts found for '{prompt_name}'"}

    versions_report = []
    for row in rows:
        report = await evaluate_prompt_version(prompt_name, row["version"], row["system_prompt"])
        versions_report.append(report)

    summary = {
        "prompt_name": prompt_name,
        "timestamp": time.time(),
        "versions": versions_report,
    }

    conn = get_conn()
    conn.execute(
        "INSERT INTO eval_runs (prompt_name, results_json, created_at) VALUES (?, ?, ?)",
        (prompt_name, json.dumps(summary), time.time()),
    )
    conn.commit()
    conn.close()

    return summary

if __name__ == "__main__":
    init_db()
    result = asyncio.run(run_prompt_comparison("refund_agent"))
    print("\n=== TOMATO AI EVAL REPORT (v1 vs v2) ===")
    for v in result.get("versions", []):
        print(
            f"Version {v['version']}: Accuracy={v['accuracy_pct']}% ({v['passed']}/{v['total']}) | "
            f"Avg Latency={v['avg_latency_ms']} ms | Total Cost=₹{v['total_cost_inr']}"
        )