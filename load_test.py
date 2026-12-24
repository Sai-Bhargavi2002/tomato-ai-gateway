import asyncio
import time
import httpx

GATEWAY_URL = "http://127.0.0.1:8000"
CONCURRENT_STREAMS = 50

async def send_stream_request(client: httpx.AsyncClient, api_key: str, idx: int) -> tuple[int, float]:
    start = time.time()
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "auto",
        "stream": True,
        "messages": [{"role": "user", "content": f"Say ok #{idx}"}],
    }
    try:
        async with client.stream(
            "POST", f"{GATEWAY_URL}/v1/chat/completions", headers=headers, json=payload
        ) as res:
            async for _ in res.aiter_lines():
                pass
            return res.status_code, round((time.time() - start) * 1000, 2)
    except Exception:
        return 0, round((time.time() - start) * 1000, 2)

async def main():
    async with httpx.AsyncClient(timeout=45.0) as client:
        # Create a high-RPM eval team so the gateway doesn't rate-limit our 50-stream burst
        team_res = await client.post(
            f"{GATEWAY_URL}/api/eval/team",
            json={"rpm": 200, "budget_inr": 500.0, "policy": "cheapest"},
        )
        team_res.raise_for_status()
        api_key = team_res.json()["api_key"]

        print(f"Firing {CONCURRENT_STREAMS} concurrent SSE streams against {GATEWAY_URL}...")
        wall_start = time.time()
        results = await asyncio.gather(
            *[send_stream_request(client, api_key, i) for i in range(CONCURRENT_STREAMS)]
        )
        wall_ms = round((time.time() - wall_start) * 1000, 2)

    statuses = [r[0] for r in results]
    latencies = sorted(r[1] for r in results)
    ok_count = sum(1 for s in statuses if s == 200)
    err_count = len(statuses) - ok_count
    p50 = latencies[int(0.50 * (len(latencies) - 1))]
    p95 = latencies[int(0.95 * (len(latencies) - 1))]

    print("\n=== 50-CONCURRENT-STREAM LOAD TEST RESULTS ===")
    print(f"Total Streams   : {CONCURRENT_STREAMS}")
    print(f"200 OK          : {ok_count}")
    print(f"Non-200 / Errors: {err_count}")
    print(f"Total Wall Time : {wall_ms} ms")
    print(f"p50 Latency     : {p50} ms")
    print(f"p95 Latency     : {p95} ms")

if __name__ == "__main__":
    asyncio.run(main())