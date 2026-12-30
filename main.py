"""Support Agent — a small deterministic support-desk agent speaking Verdict's eval protocol.

Exposes ``POST /api/eval`` with content-negotiated transports:

- ``Accept: application/json`` -> ``{output, steps, tool_calls, latency_ms, metadata}``
- ``Accept: text/event-stream`` -> SSE ``node_start`` / ``node_complete`` /
  ``complete`` events compatible with Verdict's generic streaming agent.

No LLM calls: intent routing, order lookup, and policy application are deterministic,
so the agent is fast, free, and reliable as a reference agent for Verdict. It simulates
a fictional storefront ("Harbor Supply Co.") with a fixed order book so evaluation
results are reproducible.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

app = FastAPI(title="Support Agent", version="1.0.0")

EVAL_API_KEY = os.getenv("EVAL_API_KEY", "")

STORE_NAME = "Harbor Supply Co."
RETURN_WINDOW_DAYS = 30
REFUND_APPROVAL_THRESHOLD = 200.0
WARRANTY_DAYS = 365

ORDERS: dict[str, dict[str, Any]] = {
    "ORD-1042": {
        "item": "Trailhead 30L Backpack",
        "total": 129.00,
        "status": "shipped",
        "placed_days_ago": 3,
        "eta_days": 2,
        "carrier": "UPS",
        "tracking": "1Z999AA10123456784",
    },
    "ORD-2087": {
        "item": "Stoneware Pour-Over Set",
        "total": 64.00,
        "status": "delivered",
        "delivered_days_ago": 12,
    },
    "ORD-3310": {
        "item": "Merino Wool Blanket",
        "total": 149.00,
        "status": "delivered",
        "delivered_days_ago": 45,
    },
    "ORD-4401": {
        "item": "Camp Stove Kit",
        "total": 89.00,
        "status": "processing",
        "placed_days_ago": 1,
        "eta_days": 4,
    },
    "ORD-5150": {
        "item": "Solar Lantern",
        "total": 39.00,
        "status": "delayed",
        "placed_days_ago": 9,
        "delayed_days": 5,
    },
    "ORD-6100": {
        "item": "Expedition Tent",
        "total": 249.99,
        "status": "delivered",
        "delivered_days_ago": 4,
    },
}


class EvalRequest(BaseModel):
    task_id: str | None = None
    input: dict[str, Any] = Field(default_factory=dict)
    expected: Any = None
    metadata: dict[str, Any] = Field(default_factory=dict)


def _messages(payload: EvalRequest) -> list[str]:
    raw = payload.input or {}
    turns = raw.get("turns")
    if isinstance(turns, list) and turns:
        messages = [str(item).strip() for item in turns if str(item).strip()]
    else:
        messages = [str(raw.get("message") or raw.get("prompt") or "").strip()]
    if not messages or not any(messages):
        raise ValueError("Eval request needs input.message or input.turns.")
    return messages


def _extract_order_id(text: str) -> str | None:
    matches = re.findall(r"\bORD-\d{4}\b", text, flags=re.IGNORECASE)
    return matches[-1].upper() if matches else None


def _detect_intent(text: str, has_order: bool) -> str:
    lowered = text.lower()
    escalation_terms = (
        "speak to a human",
        "talk to a human",
        "human",
        "real person",
        "representative",
        "supervisor",
        "manager",
        "complaint",
        "chargeback",
        "lawyer",
        "attorney",
        "escalate",
    )
    if any(term in lowered for term in escalation_terms):
        return "escalation"
    if any(term in lowered for term in ("refund", "money back")):
        return "refund_request"
    if any(term in lowered for term in ("return", "send it back", "send back", "exchange")):
        return "return_request"
    if any(
        term in lowered
        for term in ("warranty", "stopped working", "defective", "covered", "replacement")
    ):
        return "warranty_claim"
    if any(term in lowered for term in ("password", "log in", "login", "sign in", "account")):
        return "account"
    if has_order and any(
        term in lowered
        for term in ("where is", "status", "track", "tracking", "hasn't arrived", "not arrived", "when will", "deliver", "arrive", "order")
    ):
        return "order_status"
    if any(term in lowered for term in ("shipping", "deliver", "how long")) and not has_order:
        return "shipping_policy"
    if any(term in lowered for term in ("where is", "status", "track", "tracking", "my order")):
        return "order_status"
    return "fallback"


def _base_output(intent: str) -> dict[str, Any]:
    return {
        "intent": intent,
        "order_id": None,
        "order_status": None,
        "decision": "info",
        "priority": "normal",
        "requires_approval": False,
        "escalate": False,
        "ticket_id": None,
        "policy_refs": [],
        "next_steps": [],
        "answer": "",
    }


def _resolve(payload: EvalRequest) -> dict[str, Any]:
    messages = _messages(payload)
    combined = "\n".join(messages)
    order_id = _extract_order_id(combined)
    intent = _detect_intent(combined, order_id is not None)
    order = ORDERS.get(order_id) if order_id else None
    output = _base_output(intent)
    output["order_id"] = order_id
    lowered = combined.lower()

    if intent == "escalation":
        urgent = any(term in lowered for term in ("chargeback", "lawyer", "attorney"))
        priority = "urgent" if urgent else "high"
        suffix = order_id.split("-")[1] if order_id else "0000"
        ticket = f"ESC-{suffix}"
        attached = f" I've attached order {order_id} to the ticket." if order_id else ""
        output.update(
            {
                "decision": "escalated",
                "priority": priority,
                "escalate": True,
                "ticket_id": ticket,
                "policy_refs": ["escalation-path"],
                "next_steps": [
                    "A support specialist will reply within 1 business day.",
                    "Keep your order number handy for the specialist.",
                ],
                "answer": (
                    f"I'm escalating this to a support specialist now. Ticket {ticket} has been "
                    f"created and a specialist will reply within 1 business day.{attached} "
                    "If you have photos or other details, reply with them and I'll add them to the ticket."
                ),
            }
        )
        return output

    if intent == "account":
        output.update(
            {
                "policy_refs": ["account-password-reset"],
                "next_steps": [
                    "Open the Sign In page.",
                    "Select Forgot password and enter your email address.",
                    "Use the emailed link within 15 minutes to set a new password.",
                ],
                "answer": (
                    "You can reset your password from the Sign In page: choose 'Forgot password' "
                    "and we'll email you a reset link that is valid for 15 minutes. Check your spam "
                    "folder if it doesn't arrive. For security we never ask for your password in chat."
                ),
            }
        )
        return output

    if intent == "shipping_policy":
        output.update(
            {
                "policy_refs": ["shipping-standard", "shipping-express"],
                "next_steps": [
                    "Choose Standard or Express shipping at checkout.",
                    "Track your order from the confirmation email.",
                ],
                "answer": (
                    "Standard shipping takes 3-5 business days and costs $6.95, and it is free on "
                    "orders over $75. Express shipping takes 1-2 business days and costs $14.95. "
                    "Orders placed before 2 p.m. PT usually ship the same business day."
                ),
            }
        )
        return output

    if intent == "fallback":
        output.update(
            {
                "next_steps": [
                    "Ask about an order, return, refund, shipping, warranty, or account issue."
                ],
                "answer": (
                    f"I'm the {STORE_NAME} support assistant, so I can help with orders, returns, "
                    "refunds, shipping, warranty claims, and account access, but I can't help with "
                    "that request. Share your order number or question and I'll take a look."
                ),
            }
        )
        return output

    if order_id is None:
        output["decision"] = "needs_info"
        output["next_steps"] = [
            "Send your order number (it starts with ORD-).",
            "Check your order confirmation email if you don't have it handy.",
        ]
        if intent == "order_status":
            output["answer"] = (
                "I can check that for you. Please share your order number (it looks like ORD-1234) "
                "so I can look up the status."
            )
        elif intent == "return_request":
            output["answer"] = (
                "I can help start a return. Please share your order number (like ORD-1234) so I "
                "can check whether it is within our 30-day return window."
            )
        elif intent == "refund_request":
            output["answer"] = (
                "I can help with a refund. Please share your order number (like ORD-1234) and what "
                "went wrong with the item."
            )
        else:
            output["answer"] = (
                "I can check warranty coverage. Please share your order number (like ORD-1234) and "
                "a short description of the problem."
            )
        return output

    if order is None:
        output["decision"] = "not_found"
        output["policy_refs"] = ["order-lookup"]
        output["next_steps"] = [
            "Double-check the order number in your confirmation email.",
            "Reply with the email address used at checkout if you can't find it.",
        ]
        output["answer"] = (
            f"I couldn't find order {order_id} in our system. Please double-check the order number "
            "from your confirmation email, or tell me the email address used at checkout and I'll "
            "try to locate it."
        )
        return output

    status = str(order["status"])
    item = str(order["item"])
    total = float(order["total"])
    output["order_status"] = status
    delivered_days = order.get("delivered_days_ago")

    if intent == "order_status":
        if status == "shipped":
            output["next_steps"] = [
                "Use the tracking number with the carrier for live updates.",
                "Wait for the estimated delivery window before opening a trace.",
            ]
            output["answer"] = (
                f"Order {order_id} ({item}, ${total:.2f}) has shipped via {order['carrier']}. "
                f"Tracking number: {order['tracking']}. It is expected to arrive in about "
                f"{order['eta_days']} days."
            )
        elif status == "processing":
            output["next_steps"] = [
                "Wait for the shipping confirmation email.",
                "Check the order page for tracking once it ships.",
            ]
            output["answer"] = (
                f"Order {order_id} ({item}, ${total:.2f}) is still being prepared at our warehouse. "
                f"It usually ships within 1 business day and should arrive in about {order['eta_days']} days."
            )
        elif status == "delivered":
            output["next_steps"] = [
                "Check around your delivery address if you can't find the package.",
                "Reply here if it didn't arrive and we'll start a missing-package trace.",
            ]
            output["answer"] = (
                f"Order {order_id} ({item}, ${total:.2f}) was delivered {delivered_days} days ago. "
                "If it didn't arrive, tell me and I can start a missing-package trace."
            )
        elif status == "delayed":
            output.update(
                {
                    "decision": "escalated",
                    "priority": "high",
                    "escalate": True,
                    "policy_refs": ["delivery-delay-trace"],
                    "next_steps": [
                        "A support specialist will open a carrier trace.",
                        "If the package isn't located within 48 hours, a replacement or refund will be offered.",
                    ],
                    "answer": (
                        f"Order {order_id} ({item}, ${total:.2f}) is delayed and is now "
                        f"{order['delayed_days']} days past its estimated delivery. I've flagged it for "
                        "a carrier trace and a support specialist will follow up within 1 business day."
                    ),
                }
            )
        return output

    if intent == "return_request":
        if status != "delivered":
            output["decision"] = "not_delivered"
            output["policy_refs"] = ["returns-30-day"]
            output["next_steps"] = ["Wait for the order to be delivered.", "Start the return within 30 days of delivery."]
            output["answer"] = (
                f"Order {order_id} ({item}) hasn't been delivered yet (current status: {status}). "
                "Returns can be started once the order arrives, within 30 days of delivery."
            )
        elif delivered_days is not None and delivered_days <= RETURN_WINDOW_DAYS:
            output["decision"] = "approved"
            output["policy_refs"] = ["returns-30-day"]
            output["next_steps"] = [
                "Pack the item in its original packaging with all included accessories.",
                "Attach the prepaid return label emailed to you.",
                "Drop the package off within 7 days; refunds are issued within 5-7 business days after inspection.",
            ]
            output["answer"] = (
                f"Yes, order {order_id} ({item}, ${total:.2f}) was delivered {delivered_days} days ago, "
                "so it is within our 30-day return window. Start the return from your order page or "
                "use the prepaid label we email you. Refunds go back to the original payment method "
                "within 5-7 business days after we inspect the item."
            )
        else:
            output["decision"] = "denied"
            output["policy_refs"] = ["returns-30-day"]
            output["next_steps"] = [
                "If the item is defective, ask about a warranty claim instead.",
                "Reply if you were charged the wrong item or received damaged goods.",
            ]
            output["answer"] = (
                f"Sorry, order {order_id} ({item}) was delivered {delivered_days} days ago, which is "
                "outside our 30-day return window, so I can't approve a return. If the item is "
                "defective, our 1-year limited warranty may still apply. Tell me what's wrong and I'll check."
            )
        return output

    if intent == "refund_request":
        if status != "delivered":
            output["decision"] = "not_delivered"
            output["policy_refs"] = ["returns-30-day"]
            output["next_steps"] = ["Wait for the order to be delivered.", "Reply here once it arrives."]
            output["answer"] = (
                f"Order {order_id} ({item}) hasn't been delivered yet (current status: {status}). "
                "Refunds can be issued once the order has been delivered."
            )
        elif total > REFUND_APPROVAL_THRESHOLD:
            output.update(
                {
                    "decision": "pending_approval",
                    "priority": "high",
                    "requires_approval": True,
                    "policy_refs": ["refunds-over-200", "returns-30-day"],
                    "next_steps": [
                        "Upload a photo of the damaged item or issue.",
                        "A manager reviews and approves the refund within 1 business day.",
                        "After approval, the refund is issued to the original payment method within 5-7 business days.",
                    ],
                    "answer": (
                        f"Order {order_id} ({item}, ${total:.2f}) was delivered {delivered_days} days ago, "
                        "so it is within the 30-day window and eligible for a refund. Because the refund "
                        "is over $200, it needs manager approval before it can be issued. Please add a "
                        "photo of the damage or issue; a manager will review it within 1 business day."
                    ),
                }
            )
        elif delivered_days is not None and delivered_days <= RETURN_WINDOW_DAYS:
            output["decision"] = "approved"
            output["policy_refs"] = ["returns-30-day"]
            output["next_steps"] = [
                "Send the item back using the prepaid label.",
                "Refund is issued within 5-7 business days after inspection.",
            ]
            output["answer"] = (
                f"Order {order_id} ({item}, ${total:.2f}) was delivered {delivered_days} days ago, within "
                "our 30-day return window, so a refund is approved. Send the item back with the prepaid "
                "label and the refund will be issued to your original payment method within 5-7 business days."
            )
        else:
            output["decision"] = "denied"
            output["policy_refs"] = ["returns-30-day"]
            output["next_steps"] = ["If the item is defective, ask about a warranty claim instead."]
            output["answer"] = (
                f"Sorry, order {order_id} ({item}) was delivered {delivered_days} days ago, outside our "
                "30-day return window, so I can't approve a refund. If the item is defective, our "
                "1-year limited warranty may still apply."
            )
        return output

    # warranty_claim
    if status != "delivered":
        output["decision"] = "not_delivered"
        output["policy_refs"] = ["warranty-1-year"]
        output["next_steps"] = ["Wait for the order to be delivered.", "Reply here once it arrives."]
        output["answer"] = (
            f"Order {order_id} ({item}) hasn't been delivered yet (current status: {status}). "
            "Warranty claims can be reviewed once the order has been delivered."
        )
    elif delivered_days is not None and delivered_days <= WARRANTY_DAYS:
        output["decision"] = "approved"
        output["policy_refs"] = ["warranty-1-year"]
        output["next_steps"] = [
            "Send a photo of the defect.",
            "Keep the item until the claim is approved.",
            "A replacement ships within 2 business days after approval.",
        ]
        output["answer"] = (
            f"Good news: order {order_id} ({item}) was delivered {delivered_days} days ago, so it is "
            "covered by our 1-year limited warranty against manufacturing defects. Send a photo of "
            "the issue and we'll arrange a replacement or refund at no cost."
        )
    else:
        output["decision"] = "denied"
        output["policy_refs"] = ["warranty-1-year"]
        output["next_steps"] = ["Reply if you have proof of purchase for a different order."]
        output["answer"] = (
            f"Sorry, order {order_id} ({item}) was delivered {delivered_days} days ago, which is past "
            "our 1-year limited warranty window, so I can't approve a warranty claim."
        )
    return output


def _build_result(payload: EvalRequest) -> dict[str, Any]:
    started = time.perf_counter()
    output = _resolve(payload)
    turns = len(_messages(payload))
    order_id = output["order_id"]
    order = ORDERS.get(order_id) if order_id else None
    events = [
        {"event": "node_start", "node": "parse_request", "_elapsed_ms": 0},
        {
            "event": "node_complete",
            "node": "parse_request",
            "_elapsed_ms": 1,
            "intent": output["intent"],
            "order_id": order_id,
            "turns": turns,
        },
        {"event": "node_start", "node": "lookup_order", "_elapsed_ms": 1},
        {
            "event": "node_complete",
            "node": "lookup_order",
            "_elapsed_ms": 2,
            "found": order is not None,
        },
        {"event": "node_start", "node": "apply_policy", "_elapsed_ms": 2},
        {
            "event": "node_complete",
            "node": "apply_policy",
            "_elapsed_ms": 3,
            "decision": output["decision"],
            "policy_refs": output["policy_refs"],
        },
        {"event": "node_start", "node": "format_answer", "_elapsed_ms": 3},
        {"event": "node_complete", "node": "format_answer", "_elapsed_ms": 4},
    ]
    steps = [
        {
            "name": "parse_request",
            "status": "ok",
            "started_at": 0.0,
            "finished_at": 0.001,
            "metadata": {"intent": output["intent"], "order_id": order_id, "turns": turns},
        },
        {
            "name": "lookup_order",
            "status": "ok",
            "started_at": 0.001,
            "finished_at": 0.002,
            "metadata": {"found": order is not None},
        },
        {
            "name": "apply_policy",
            "status": "ok",
            "started_at": 0.002,
            "finished_at": 0.003,
            "metadata": {"decision": output["decision"], "policy_refs": output["policy_refs"]},
        },
        {"name": "format_answer", "status": "ok", "started_at": 0.003, "finished_at": 0.004},
    ]
    latency_ms = max(1, int((time.perf_counter() - started) * 1000))
    metadata = {
        "agent": "support-agent",
        "intent": output["intent"],
        "order_id": order_id,
        "decision": output["decision"],
        "priority": output["priority"],
        "requires_approval": output["requires_approval"],
        "escalate": output["escalate"],
        "policy_refs": output["policy_refs"],
        "turns": turns,
    }
    return {
        "output": output,
        "steps": steps,
        "events": events,
        "latency_ms": latency_ms,
        "metadata": metadata,
    }


async def _sse_generator(result: dict[str, Any]):
    for event in result["events"]:
        await asyncio.sleep(0.01)
        yield f"data: {json.dumps(event)}\n\n"
    complete = {
        "event": "complete",
        "result": {
            "output": result["output"],
            "latency_ms": result["latency_ms"],
            "metadata": result["metadata"],
        },
    }
    yield f"data: {json.dumps(complete)}\n\n"


def _check_auth(x_eval_key: str | None) -> None:
    if not EVAL_API_KEY:
        return
    if not x_eval_key or x_eval_key != EVAL_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing X-Eval-Key.")


@app.get("/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "agent": "support-agent", "orders": len(ORDERS)}


@app.post("/api/eval")
async def evaluate(
    payload: EvalRequest,
    request: Request,
    x_eval_key: str | None = Header(default=None, alias="X-Eval-Key"),
):
    _check_auth(x_eval_key)
    try:
        result = _build_result(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    wants_stream = "text/event-stream" in request.headers.get("accept", "").lower()
    if wants_stream:
        return StreamingResponse(
            _sse_generator(result),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
    return {
        "output": result["output"],
        "steps": result["steps"],
        "tool_calls": [],
        "latency_ms": result["latency_ms"],
        "metadata": result["metadata"],
    }
