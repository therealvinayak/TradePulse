"""Bounded, read-only investigation. The default provider is an offline test double."""

import json

import httpx


def local_provider(evidence):
    if "timing" not in evidence:
        return "timing", {}
    if "transport" not in evidence:
        return "transport", {}
    impaired = evidence["transport"]["ping_ms"] > 500
    return "propose", {
        "action": "reconnect" if impaired else "resubscribe",
        "evidence": ["timing", "transport"],
        "confidence": 0.8,
    }


def investigate(provider, tools, audit):
    evidence = {}
    try:
        for _ in range(3):
            name, args = provider(dict(evidence))
            if name in tools and name not in evidence and args == {}:
                evidence[name] = tools[name]()
                audit.append({"tool": name, "result": evidence[name]})
                continue
            if (
                name != "propose"
                or not isinstance(args, dict)
                or set(args) != {"action", "evidence", "confidence"}
            ):
                return None
            score = args["confidence"]
            if (
                type(score) not in (int, float)
                or not 0.6 <= score <= 1
                or not isinstance(args["evidence"], list)
                or len(args["evidence"]) != 2
                or set(args["evidence"]) != set(evidence)
                or len(evidence) != 2
                or args["action"] not in ("reconnect", "resubscribe")
            ):
                return None
            audit.append({"tool": name, "result": args})
            return args["action"]
    except (httpx.HTTPError, TimeoutError, TypeError, ValueError, KeyError, IndexError):
        return None
    return None


def groq_provider(model, key, client):
    """Explicit dependency injection only. Never selected by the web app or benchmarks."""
    proposal = {
        "action": {"type": "string", "enum": ["reconnect", "resubscribe"]},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "number"},
    }
    tools = []
    for name in ("timing", "transport", "propose"):
        props = proposal if name == "propose" else {}
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "parameters": {
                        "type": "object",
                        "properties": props,
                        "required": list(props),
                        "additionalProperties": False,
                    },
                },
            }
        )

    def request(evidence):
        prompt = (
            "Investigate a delayed simulated feed. Read timing and transport once each, "
            "then propose one action with evidence names and confidence from 0 to 1. "
            "Reconnect only for high ping latency. Current evidence: " + json.dumps(evidence)
        )
        response = client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            timeout=3,
            json={
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "tools": tools,
                "tool_choice": "required",
                "max_completion_tokens": 128,
            },
        )
        response.raise_for_status()
        calls = response.json()["choices"][0]["message"]["tool_calls"]
        if len(calls) != 1:
            raise ValueError("Expected one tool request")
        function = calls[0]["function"]
        return function["name"], json.loads(function["arguments"])

    return request
