"""Read-only Deriv public market data adapter."""

import asyncio
import json
import time

from tradepulse.monitoring import validate_tick

PUBLIC = "wss://api.derivws.com/trading/v1/options/ws/public"


def decode(raw: str) -> dict:
    message = json.loads(raw)
    if not isinstance(message, dict):
        raise ValueError("Expected a message object")
    if "error" in message:
        raise RuntimeError("Public API returned an error")
    return message


def parse_tick(message: dict, expected: str) -> dict:
    tick = message.get("tick")
    if message.get("msg_type") != "tick" or not isinstance(tick, dict):
        raise ValueError("Expected tick message")
    return validate_tick(tick.get("symbol"), tick.get("quote"), tick.get("epoch"), expected)


async def discover(ws) -> dict:
    await ws.send(json.dumps({"active_symbols": "brief"}))
    instruments = decode(await asyncio.wait_for(ws.recv(), timeout=15))["active_symbols"]
    if not isinstance(instruments, list):
        raise ValueError("Expected a list of instruments")
    return {
        item["underlying_symbol"]: item.get("underlying_symbol_name", "")
        for item in instruments
        if isinstance(item, dict) and isinstance(item.get("underlying_symbol"), str)
    }


async def updates(
    ws, symbol: str, *, monitor=False, start=None, ping_s=30, include_subscription=False
):
    """One reader. Local timer and ping deadlines advance even during silence."""
    await ws.send(json.dumps({"ticks": symbol, "subscribe": 1}))
    clock = asyncio.get_running_loop().time
    if start is None:
        start = clock()
    next_ping = start + ping_s
    next_check = start if monitor else start + 15
    while True:
        now = clock()
        if now >= next_check:
            if not monitor:
                raise TimeoutError("No tick within 15 seconds")
            next_check = now + 1
            yield "timer", now - start, None
            continue
        if now >= next_ping:
            await ws.send(json.dumps({"ping": 1}))
            next_ping = now + ping_s
            continue
        # A cancelled websockets recv leaves the next message available.
        deadline = asyncio.timeout_at(min(next_ping, next_check))
        try:
            async with deadline:
                raw = await ws.recv()
        except TimeoutError:
            if not deadline.expired():
                raise
            continue
        arrival, received = clock(), time.time()
        try:
            message = decode(raw)
            if message.get("msg_type") == "ping":
                continue
            tick = parse_tick(message, symbol)
            if include_subscription:
                subscription = message.get("subscription")
                sid = subscription.get("id") if isinstance(subscription, dict) else None
                if not isinstance(sid, str) or not sid.strip():
                    raise ValueError("Missing subscription identity")
                tick["subscription_id"] = sid
        except ValueError:
            if not monitor:
                raise
            yield "invalid", arrival - start, None
            continue
        if not monitor:
            next_check = arrival + 15
        tick.update(offset_s=arrival - start, received_s=received)
        yield "tick", arrival - start, tick
