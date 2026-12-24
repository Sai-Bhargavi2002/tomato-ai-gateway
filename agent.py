import os
import json
import asyncio
import httpx

GATEWAY_URL = os.getenv("GATEWAY_URL", "http://127.0.0.1:8000")
TEAM_API_KEY = os.getenv("AGENT_API_KEY", "sk-tomato-demo")

MOCK_ORDERS = {
    "ORD101": {
        "order_id": "ORD101",
        "item": "Hyderabadi Chicken Biryani",
        "amount_inr": 320.0,
        "status": "delivered",
        "eligible_for_refund": True,
    },
    "ORD102": {
        "order_id": "ORD102",
        "item": "Masala Dosa Combo",
        "amount_inr": 180.0,
        "status": "preparing",
        "eligible_for_refund": False,
    },
    "ORD202": {
        "order_id": "ORD202",
        "item": "Margherita Pizza",
        "amount_inr": 450.0,
        "status": "delivered",
        "eligible_for_refund": True,
    },
}

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "check_order_status",
            "description": "Look up a Tomato food order status, item, and refund eligibility by order_id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "Order ID like ORD101"}
                },
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "issue_refund",
            "description": "Issue a refund for an eligible delivered order.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "Order ID like ORD101"},
                    "reason": {"type": "string", "description": "Reason for the refund"},
                },
                "required": ["order_id", "reason"],
            },
        },
    },
]

def check_order_status(order_id: str) -> dict:
    key = order_id.strip().upper().lstrip("#")
    order = MOCK_ORDERS.get(key)
    if not order:
        return {"found": False, "error": f"Order {key} not found"}
    return {"found": True, **order}

def issue_refund(order_id: str, reason: str) -> dict:
    key = order_id.strip().upper().lstrip("#")
    order = MOCK_ORDERS.get(key)
    if not order:
        return {"refunded": False, "error": f"Order {key} not found"}
    if not order["eligible_for_refund"]:
        return {
            "refunded": False,
            "error": f"Order {key} is currently '{order['status']}' and cannot be refunded yet.",
        }
    return {
        "refunded": True,
        "refund_id": f"REF-{key}",
        "amount_inr": order["amount_inr"],
        "reason": reason,
    }

TOOL_FUNCTIONS = {
    "check_order_status": check_order_status,
    "issue_refund": issue_refund,
}

async def run_refund_agent(user_query: str) -> dict:
    headers = {
        "Authorization": f"Bearer {TEAM_API_KEY}",
        "Content-Type": "application/json",
    }
    messages = [{"role": "user", "content": user_query}]
    tools_used = []

    async with httpx.AsyncClient(timeout=90.0) as client:
        # Instant 3s check so we never hang if uvicorn is paused or stopped
        try:
            await client.get(f"{GATEWAY_URL}/", timeout=3.0)
        except Exception as e:
            return {
                "reply": f"ERROR: Gateway not responding at {GATEWAY_URL} ({type(e).__name__}). Restart uvicorn in Terminal 1!",
                "tools_used": [],
            }

        for _ in range(3):
            payload = {
                "model": "auto",
                "prompt_name": "refund_agent",
                "messages": messages,
                "tools": TOOLS_SCHEMA,
                "temperature": 0.0,
            }
            res = await client.post(
                f"{GATEWAY_URL}/v1/chat/completions",
                headers=headers,
                json=payload,
            )
            res.raise_for_status()
            data = res.json()

            assistant_msg = data["choices"][0]["message"]
            tool_calls = assistant_msg.get("tool_calls")

            if not tool_calls:
                return {
                    "reply": assistant_msg.get("content", ""),
                    "tools_used": tools_used,
                }

            clean_assistant_msg = dict(assistant_msg)
            if clean_assistant_msg.get("content") is None:
                clean_assistant_msg["content"] = ""
            messages.append(clean_assistant_msg)

            for i, tc in enumerate(tool_calls):
                fn_name = tc["function"]["name"]
                fn_args = json.loads(tc["function"].get("arguments", "{}"))
                fn = TOOL_FUNCTIONS.get(fn_name)
                result = fn(**fn_args) if fn else {"error": f"Unknown tool: {fn_name}"}
                tools_used.append({"tool": fn_name, "args": fn_args, "result": result})

                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.get("id") or f"call_{i}",
                    "content": json.dumps(result),
                })

    return {"reply": "Unable to complete request within tool-call limit.", "tools_used": tools_used}

if __name__ == "__main__":
    test_queries = [
        "My biryani in order ORD101 arrived cold. My phone is 9876543210. Please refund it.",
        "I want a refund for order ORD102 right now.",
    ]
    for q in test_queries:
        print(f"\nCustomer: {q}")
        out = asyncio.run(run_refund_agent(q))
        print(f"Tools called: {out['tools_used']}")
        print(f"Agent Reply : {out['reply']}")