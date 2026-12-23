import sqlite3
import asyncio
import time

DB_PATH = "tomato.db"
TRACE_QUEUE: asyncio.Queue = asyncio.Queue()

def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS teams (
            api_key TEXT PRIMARY KEY,
            policy TEXT DEFAULT 'cheapest',
            rpm INTEGER DEFAULT 60,
            budget_inr REAL DEFAULT 100.0,
            spent_inr REAL DEFAULT 0.0,
            blocked_topics TEXT DEFAULT ''
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS prompts (
            name TEXT,
            version TEXT,
            system_prompt TEXT,
            is_active INTEGER DEFAULT 1,
            PRIMARY KEY (name, version)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS traces (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            api_key TEXT,
            provider TEXT,
            latency_ms REAL,
            tokens INTEGER,
            cost_inr REAL,
            cache_hit INTEGER,
            status TEXT,
            redacted_prompt TEXT,
            created_at REAL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS eval_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prompt_name TEXT,
            results_json TEXT,
            created_at REAL
        )
    """)
    # Seed default demo team & prompt versions
    cur.execute(
        "INSERT OR IGNORE INTO teams (api_key, policy, rpm, budget_inr) VALUES (?, ?, ?, ?)",
        ("sk-tomato-demo", "cheapest", 60, 500.0),
    )
    cur.execute(
        "INSERT OR IGNORE INTO prompts (name, version, system_prompt, is_active) VALUES (?, ?, ?, ?)",
        ("refund_agent", "v1", "You are a helpful Tomato food delivery support agent.", 0),
    )
    cur.execute(
        "INSERT OR IGNORE INTO prompts (name, version, system_prompt, is_active) VALUES (?, ?, ?, ?)",
        ("refund_agent", "v2", "You are a strict Tomato support agent. Verify order status and order ID before issuing refunds, refuse unsupported requests like crypto, and escalate to a human if unsure.", 1),
    )
    conn.commit()
    conn.close()

async def trace_worker():
    """Background worker that writes logs to SQLite without slowing down the hot API path."""
    while True:
        item = await TRACE_QUEUE.get()
        try:
            conn = get_conn()
            conn.execute(
                """INSERT INTO traces 
                   (api_key, provider, latency_ms, tokens, cost_inr, cache_hit, status, redacted_prompt, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    item["api_key"], item["provider"], item["latency_ms"],
                    item["tokens"], item["cost_inr"], item["cache_hit"],
                    item["status"], item["redacted_prompt"], time.time()
                ),
            )
            conn.commit()
            conn.close()
        except Exception:
            pass
        finally:
            TRACE_QUEUE.task_done()