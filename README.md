# Support Agent

A tiny deterministic customer-support agent that speaks **Verdict's generic eval protocol** — a reference agent proving that the eval harness is agent-agnostic.

**Live Verdict workspace:** https://verdict-workbench.vercel.app/agents/support-agent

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

- **Public workspace:** https://verdict-workbench.vercel.app/agents/support-agent — overview, tasks, runs, compare, batch, and judge scores are public.
- **Manage it:** on the workspace, click **Owner Token** and paste this agent's owner token (kept privately by the owner, never committed) to unlock Edit/Delete, suite import, batches, and judge scoring.
- **Connect a new instance:** open https://verdict-workbench.vercel.app/#connect → **Publish Agent**
  - URL: `https://support-agent-n55m.onrender.com/api/eval` (or your own deployment / local `/api/eval`)
  - Response mode: **SSE stream** (or JSON)
  - Auth header: `X-Eval-Key`, scheme blank, API key: your `EVAL_API_KEY` if set
  - Publishing returns a one-time owner token for the new agent.
- **Suite file:** [`suite/support-suite.json`](suite/support-suite.json) — 12 tasks, smoke tier of 4, declarative checks + `support_quality` judge rubric. Import it from the workspace **Tasks** tab.
- Run a task live in **Run & Inspect**, or run the smoke/full tier as a batch.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q
```
