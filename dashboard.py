import html
import json
import time
from database import get_conn
from providers import PROVIDERS

def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = int(pct * (len(sorted_vals) - 1))
    return round(sorted_vals[idx], 2)

def compute_metrics(circuit_failures: dict, circuit_open_until: dict, cache_stats: dict) -> dict:
    conn = get_conn()
    traces = [dict(r) for r in conn.execute("SELECT * FROM traces ORDER BY id DESC LIMIT 200").fetchall()]
    teams = [dict(r) for r in conn.execute("SELECT * FROM teams").fetchall()]
    prompts = [dict(r) for r in conn.execute("SELECT * FROM prompts ORDER BY name, version").fetchall()]
    latest_eval_row = conn.execute("SELECT results_json FROM eval_runs ORDER BY id DESC LIMIT 1").fetchone()
    conn.close()

    latencies = sorted(float(t["latency_ms"]) for t in traces)
    total_requests = len(traces)
    total_tokens = sum(int(t["tokens"]) for t in traces)
    total_cost_inr = round(sum(float(t["cost_inr"]) for t in traces), 4)
    cache_hits = sum(int(t["cache_hit"]) for t in traces)
    cache_hit_rate = round((cache_hits / total_requests) * 100, 1) if total_requests else 0.0

    now = time.time()
    provider_health = {
        name: {
            "state": "OPEN" if circuit_open_until.get(name, 0) > now else "CLOSED",
            "failures": circuit_failures.get(name, 0),
        }
        for name in PROVIDERS
    }

    latest_eval = json.loads(latest_eval_row["results_json"]) if latest_eval_row else None

    return {
        "summary": {
            "total_requests": total_requests,
            "p50_latency_ms": _percentile(latencies, 0.50),
            "p95_latency_ms": _percentile(latencies, 0.95),
            "total_tokens": total_tokens,
            "total_cost_inr": total_cost_inr,
            "cache_hit_rate_pct": cache_hit_rate,
            "live_cache_stats": cache_stats,
        },
        "providers": provider_health,
        "teams": teams,
        "prompts": prompts,
        "latest_eval": latest_eval,
        "recent_traces": traces[:15],
    }

def render_dashboard_html(metrics: dict) -> str:
    s = metrics["summary"]

    provider_rows = "".join(
        f"<tr><td><b>{html.escape(name)}</b></td>"
        f"<td><span class='badge {info['state'].lower()}'>{info['state']}</span></td>"
        f"<td>{info['failures']}</td></tr>"
        for name, info in metrics["providers"].items()
    )

    team_rows = "".join(
        f"<tr><td><code>{html.escape(str(t['api_key']))}</code></td>"
        f"<td>{html.escape(str(t['policy']))}</td><td>{t['rpm']}</td>"
        f"<td>₹{round(t['spent_inr'], 4)} / ₹{t['budget_inr']}</td>"
        f"<td>{html.escape(str(t['blocked_topics'] or '-'))}</td></tr>"
        for t in metrics["teams"]
    )

    prompt_rows_list = []
    for p in metrics["prompts"]:
        pname = html.escape(str(p["name"]), quote=True)
        pver = html.escape(str(p["version"]), quote=True)
        psys = html.escape(str(p["system_prompt"]))
        if p["is_active"]:
            action_html = '<span class="badge closed">ACTIVE</span>'
        else:
            action_html = f"""<button onclick="activatePrompt('{pname}', '{pver}')">Activate</button>"""
        prompt_rows_list.append(
            f"<tr><td>{pname}</td><td><b>{pver}</b></td><td>{psys}</td><td>{action_html}</td></tr>"
        )
    prompt_rows = "".join(prompt_rows_list)

    eval_html = "<p>No eval run yet. Click <b>Run Eval (v1 vs v2)</b> above to compare prompt versions.</p>"
    if metrics["latest_eval"] and metrics["latest_eval"].get("versions"):
        erows = "".join(
            f"<tr><td><b>{html.escape(str(v['version']))}</b></td>"
            f"<td>{v['accuracy_pct']}% ({v['passed']}/{v['total']})</td>"
            f"<td>{v['avg_latency_ms']} ms</td><td>₹{v['total_cost_inr']}</td></tr>"
            for v in metrics["latest_eval"]["versions"]
        )
        eval_html = f"<table><tr><th>Version</th><th>Accuracy</th><th>Avg Latency</th><th>Total Cost</th></tr>{erows}</table>"

    trace_rows = "".join(
        f"<tr><td>{t['id']}</td><td>{html.escape(str(t['provider']))}</td><td>{t['latency_ms']} ms</td>"
        f"<td>{t['tokens']}</td><td>₹{t['cost_inr']}</td><td>{'YES' if t['cache_hit'] else 'NO'}</td>"
        f"<td><code>{html.escape(str(t['redacted_prompt']))}</code></td></tr>"
        for t in metrics["recent_traces"]
    )

    return f"""<!DOCTYPE html>
<html>
<head>
  <title>Tomato AI Gateway — Observability Dashboard</title>
  <style>
    body {{ font-family: Arial, sans-serif; margin: 24px; background: #f7f8fa; color: #222; }}
    h1 {{ color: #d9381e; margin-bottom: 4px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin: 16px 0; }}
    .card {{ background: #fff; padding: 14px; border-radius: 8px; box-shadow: 0 1px 4px rgba(0,0,0,0.08); }}
    .card small {{ color: #666; }}
    .card h2 {{ margin: 6px 0 0; font-size: 22px; }}
    .section {{ background: #fff; padding: 16px; border-radius: 8px; margin-bottom: 16px; box-shadow: 0 1px 4px rgba(0,0,0,0.08); }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 14px; }}
    th, td {{ text-align: left; padding: 8px; border-bottom: 1px solid #eee; }}
    th {{ background: #fafafa; }}
    .badge {{ padding: 3px 8px; border-radius: 4px; font-size: 12px; font-weight: bold; }}
    .closed {{ background: #d4edda; color: #155724; }}
    .open {{ background: #f8d7da; color: #721c24; }}
    button {{ background: #d9381e; color: #fff; border: none; padding: 6px 12px; border-radius: 4px; cursor: pointer; }}
    button:hover {{ background: #b82d16; }}
  </style>
</head>
<body>
  <h1>🍅 Tomato AI Gateway Dashboard</h1>
  <p>Real-time Observability, Prompt Registry, Circuit Breakers &amp; Eval Metrics</p>

  <div class="grid">
    <div class="card"><small>Total Requests</small><h2>{s['total_requests']}</h2></div>
    <div class="card"><small>p50 Latency</small><h2>{s['p50_latency_ms']} ms</h2></div>
    <div class="card"><small>p95 Latency</small><h2>{s['p95_latency_ms']} ms</h2></div>
    <div class="card"><small>Cache Hit Rate</small><h2>{s['cache_hit_rate_pct']}%</h2></div>
    <div class="card"><small>Total Tokens</small><h2>{s['total_tokens']}</h2></div>
    <div class="card"><small>Total Spend</small><h2>₹{s['total_cost_inr']}</h2></div>
  </div>

  <div class="section">
    <h3>Provider Circuit Breakers</h3>
    <table><tr><th>Provider</th><th>State</th><th>Consecutive Failures</th></tr>{provider_rows}</table>
  </div>

  <div class="section">
    <h3>Teams &amp; Budgets</h3>
    <table><tr><th>API Key</th><th>Policy</th><th>RPM</th><th>Spend / Budget</th><th>Blocked Topics</th></tr>{team_rows}</table>
  </div>

  <div class="section">
    <h3>Prompt Registry (Zero-Redeploy Switching)</h3>
    <table><tr><th>Name</th><th>Version</th><th>System Prompt</th><th>Action</th></tr>{prompt_rows}</table>
  </div>

  <div class="section">
    <h3>Automated Eval Comparison (v1 vs v2) <button onclick="runEval()">Run Eval (v1 vs v2)</button></h3>
    <div id="eval-box">{eval_html}</div>
  </div>

  <div class="section">
    <h3>Recent Traces (Async SQLite Log — PII Redacted)</h3>
    <table><tr><th>ID</th><th>Provider</th><th>Latency</th><th>Tokens</th><th>Cost</th><th>Cache</th><th>Prompt</th></tr>{trace_rows}</table>
  </div>

  <script>
    async function activatePrompt(name, version) {{
      await fetch(`/api/prompts/${{name}}/activate/${{version}}`, {{ method: 'POST' }});
      location.reload();
    }}
    async function runEval() {{
      document.getElementById('eval-box').innerHTML = '<p>Running evals against live LLMs... please wait (~5 seconds)...</p>';
      await fetch('/api/evals/run', {{ method: 'POST' }});
      location.reload();
    }}
  </script>
</body>
</html>"""