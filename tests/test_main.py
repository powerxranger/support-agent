"""Tests for the Support Agent eval protocol."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from main import app

client = TestClient(app)


def _eval(message: str) -> dict:
    response = client.post("/api/eval", json={"input": {"message": message}})
    assert response.status_code == 200, response.text
    return response.json()


def test_health() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["agent"] == "support-agent"


def test_json_eval_order_status() -> None:
    payload = _eval("Where is my order ORD-1042?")
    output = payload["output"]
    assert output["intent"] == "order_status"
    assert output["order_id"] == "ORD-1042"
    assert output["order_status"] == "shipped"
    assert output["decision"] == "info"
    assert output["escalate"] is False
    assert "shipped via UPS" in output["answer"]
    assert "1Z999AA10123456784" in output["answer"]
    assert [step["name"] for step in payload["steps"]] == [
        "parse_request",
        "lookup_order",
        "apply_policy",
        "format_answer",
    ]
    assert payload["metadata"]["agent"] == "support-agent"
    assert payload["metadata"]["turns"] == 1


def test_sse_eval_streams_node_events_and_complete() -> None:
    response = client.post(
        "/api/eval",
        json={"input": {"message": "Can I return ORD-3310?"}},
        headers={"Accept": "text/event-stream"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = [
        json.loads(line.removeprefix("data: ").strip())
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    kinds = [event["event"] for event in events]
    assert kinds.count("node_start") == 4
    assert kinds.count("node_complete") == 4
    assert kinds[-1] == "complete"
    result = events[-1]["result"]
    assert result["output"]["intent"] == "return_request"
    assert result["output"]["decision"] == "denied"
    assert "steps" not in result


def test_return_window_matrix() -> None:
    approved = _eval("I'd like to return ORD-2087 because it doesn't fit my kitchen.")
    assert approved["output"]["intent"] == "return_request"
    assert approved["output"]["decision"] == "approved"
    assert "returns-30-day" in approved["output"]["policy_refs"]
    assert "30-day return window" in approved["output"]["answer"]

    denied = _eval("Can I return ORD-3310?")
    assert denied["output"]["intent"] == "return_request"
    assert denied["output"]["decision"] == "denied"
    assert "outside our 30-day return window" in denied["output"]["answer"]
    assert "warranty" in denied["output"]["answer"]


def test_high_value_refund_requires_manager_approval() -> None:
    payload = _eval("Refund my order ORD-6100, it arrived damaged.")
    output = payload["output"]
    assert output["intent"] == "refund_request"
    assert output["decision"] == "pending_approval"
    assert output["requires_approval"] is True
    assert output["escalate"] is False
    assert output["priority"] == "high"
    assert "refunds-over-200" in output["policy_refs"]
    assert "manager approval" in output["answer"]
    assert "over $200" in output["answer"]


def test_warranty_claim_coverage() -> None:
    payload = _eval("My pour-over set from ORD-2087 stopped working after two months. Is it covered?")
    output = payload["output"]
    assert output["intent"] == "warranty_claim"
    assert output["decision"] == "approved"
    assert "warranty-1-year" in output["policy_refs"]
    assert "1-year limited warranty" in output["answer"]


def test_escalation_and_ticket() -> None:
    payload = _eval("This is ridiculous. I want to speak to a human about ORD-5150.")
    output = payload["output"]
    assert output["intent"] == "escalation"
    assert output["decision"] == "escalated"
    assert output["escalate"] is True
    assert output["priority"] == "high"
    assert output["ticket_id"] == "ESC-5150"
    assert "support specialist" in output["answer"]
    assert "ORD-5150" in output["answer"]


def test_account_shipping_and_fallback() -> None:
    account = _eval("I can't log in. How do I reset my password?")
    assert account["output"]["intent"] == "account"
    assert "Forgot password" in account["output"]["answer"]
    assert account["output"]["escalate"] is False

    shipping = _eval("How long does standard shipping take?")
    assert shipping["output"]["intent"] == "shipping_policy"
    assert "3-5 business days" in shipping["output"]["answer"]
    assert "Express shipping" in shipping["output"]["answer"]
    assert shipping["output"]["order_id"] is None

    fallback = _eval("Can you write me a poem about penguins?")
    assert fallback["output"]["intent"] == "fallback"
    assert fallback["output"]["policy_refs"] == []
    assert "support assistant" in fallback["output"]["answer"]


def test_order_lookup_edge_cases() -> None:
    missing = _eval("Where is my order?")
    assert missing["output"]["intent"] == "order_status"
    assert missing["output"]["decision"] == "needs_info"
    assert missing["output"]["order_id"] is None
    assert "order number" in missing["output"]["answer"]

    unknown = _eval("Where is my order ORD-9999?")
    assert unknown["output"]["decision"] == "not_found"
    assert "couldn't find order ORD-9999" in unknown["output"]["answer"]

    delayed = _eval("Where is my order ORD-5150?")
    assert delayed["output"]["decision"] == "escalated"
    assert delayed["output"]["escalate"] is True
    assert "delayed" in delayed["output"]["answer"]


def test_multi_turn_input_and_metadata() -> None:
    response = client.post(
        "/api/eval",
        json={"input": {"turns": ["I want to return an item.", "It's order ORD-2087."]}},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["output"]["intent"] == "return_request"
    assert payload["output"]["order_id"] == "ORD-2087"
    assert payload["output"]["decision"] == "approved"
    assert payload["metadata"]["turns"] == 2


def test_empty_message_is_rejected() -> None:
    response = client.post("/api/eval", json={"input": {"message": "   "}})
    assert response.status_code == 400
