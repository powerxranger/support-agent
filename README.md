# Support Agent

A tiny deterministic customer-support agent that speaks **Verdict's generic eval protocol** — a reference agent proving that the eval harness is agent-agnostic.

- No LLM calls: intent routing, order lookup, and policy application are deterministic (fast, free, reliable).
- Simulates a fictional storefront, **Harbor Supply Co.**, with a fixed order book and clear policies:
  - 30-day returns from delivery
  - Refunds over $200 require manager approval
  - 1-year limited warranty against manufacturing defects
  - Explicit requests for a human, complaints, chargebacks, or legal threats escalate to a specialist
- `POST /api/eval` supports **both** transports via content negotiation:
  - `Accept: application/json` → `{output, steps, tool_calls, latency_ms, metadata}`
  - `Accept: text/event-stream` → `node_start` / `node_complete` / `complete` SSE events
- Emits trace steps (`parse_request`, `lookup_order`, `apply_policy`, `format_answer`), structured output (`intent`, `order_id`, `order_status`, `decision`, `priority`, `requires_approval`, `escalate`, `ticket_id`, `policy_refs`, `next_steps`, `answer`), and metadata (`intent`, `order_id`, `decision`, `policy_refs`, `turns`).
- Optional static auth: set `EVAL_API_KEY` and send `X-Eval-Key`; open when unset.

## Run locally

```bash
pip install -r requirements.txt
uvicorn main:app --host 127.0.0.1 --port 8002
```

```bash
curl -s http://127.0.0.1:8002/api/eval \
  -H "Content-Type: application/json" \
  -d '{"input":{"message":"Can I return ORD-3310?"}}'
```

## Evaluate with Verdict

1. In Verdict Workbench → **Publish Agent** (or admin connect):
   - URL: `https://support-agent-xxxx.onrender.com/api/eval` (or local `/api/eval`)
   - Response mode: **SSE stream** (or JSON)
   - Auth header: `X-Eval-Key`, scheme blank, API key: your `EVAL_API_KEY` if set
2. **Tasks** → import [`suite/support-suite.json`](suite/support-suite.json) (12 tasks, smoke tier of 4, declarative checks + rubric judge).
3. Run a task live, inspect trace/metrics/judge, or run the smoke tier as a batch.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q
```
