"""Read-only R_100 drills. Pause a local copy or replace one public connection."""

import argparse
import asyncio
import json
import time

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from tradepulse import deriv
from tradepulse.monitoring import StreamHealth

SYMBOL = "R_100"
THRESHOLD = 6
PAUSE = 9


async def check(events):
    """Compare the untouched feed with a second monitor on the same clock."""
    control = StreamHealth(SYMBOL, THRESHOLD)
    shadow = StreamHealth(SYMBOL, THRESHOLD)
    pause_at = stale_at = resumed_at = None
    dropped = resumed = 0
    max_gap = 0
    async for event, now, tick in events:
        if event == "timer":
            if control.snapshot(now, event)["state"] == "STALE":
                raise RuntimeError("The original feed also stalled")
            if stale_at is None and shadow.snapshot(now, event)["state"] == "STALE":
                stale_at = now
            continue
        if event != "tick" or tick["symbol"] != SYMBOL:
            raise RuntimeError("Invalid control observation")
        if control.recent:
            previous = control.recent[-1]
            gap = now - previous["offset_s"]
            max_gap = max(max_gap, gap)
            if gap >= THRESHOLD or tick["source_s"] <= previous["source_s"]:
                raise RuntimeError("Control gap or non-advancing source time")
        control.observe(tick, now)
        if pause_at is not None and now < pause_at + PAUSE:
            dropped += 1
            continue
        shadow.observe(tick, now)
        if pause_at is None:
            if control.accepted == 5:
                pause_at = now
            continue
        if not dropped or stale_at is None or not THRESHOLD <= stale_at - pause_at < PAUSE:
            raise RuntimeError("No timely timer alarm during the local pause")
        if shadow.snapshot(now, event)["state"] != "HEALTHY":
            raise RuntimeError("Local monitor did not return to healthy")
        if resumed_at is None:
            resumed_at = now
        resumed += 1
        if resumed == 3:
            return dict(
                mode="LIVE",
                symbol=SYMBOL,
                fault="LOCAL_COPY_ONLY",
                control_ticks=control.accepted,
                max_gap_s=round(max_gap, 3),
                pause_s=PAUSE,
                withheld=dropped,
                alarm_after_s=round(stale_at - pause_at, 3),
                first_return_after_s=round(resumed_at - pause_at, 3),
                advancing_ticks_after_pause=resumed,
                result="PASS",
            )
    raise RuntimeError("Feed ended before the check completed")


async def verify_stream(events, requested_s, previous_id=None, floor=0):
    """Fail closed on identity changes. Count only a fresh consecutive streak."""
    identity = last_offset = None
    streak = 0
    async for event, offset, tick in events:
        if event != "tick" or tick["symbol"] != SYMBOL:
            raise RuntimeError("Unexpected observation")
        current = tick["subscription_id"]
        if not current or current == previous_id or (identity is not None and current != identity):
            raise RuntimeError("Unexpected subscription identity")
        identity = current
        source = tick["source_s"]
        age = tick["received_s"] - source
        if last_offset is not None and offset - last_offset > 3:
            streak = 0
        last_offset = offset
        # A provider may send its last quote immediately on subscription.
        if source <= floor or source < int(requested_s) or not -2 <= age <= 3:
            streak = 0
            continue
        floor = source
        streak += 1
        if streak == 3:
            return identity, floor
    raise RuntimeError("Subscription ended without three fresh updates")


async def planned_reconnect(endpoint=deriv.PUBLIC):
    """Close our own client once. Never inject a fault upstream or retry on failure."""
    clock = asyncio.get_running_loop().time
    identity, floor = None, 0
    for attempt in range(2):
        if attempt == 1:
            started = clock()
        async with connect(endpoint, open_timeout=10, close_timeout=2, max_queue=16) as ws:
            if SYMBOL not in await deriv.discover(ws):
                raise RuntimeError("R_100 unavailable")
            async with asyncio.timeout(15):
                events = deriv.updates(ws, SYMBOL, include_subscription=True)
                identity, floor = await verify_stream(events, time.time(), identity, floor)
            if attempt == 1:
                elapsed = clock() - started
    return dict(
        mode="LIVE",
        symbol=SYMBOL,
        test="PLANNED_CLIENT_RECONNECT",
        new_subscription=True,
        verified_ticks=3,
        open_to_verified_s=round(elapsed, 3),
        result="PASS",
    )


async def main(reconnect=False):
    async with asyncio.timeout(60):
        if reconnect:
            return await planned_reconnect()
        async with connect(deriv.PUBLIC, open_timeout=10, close_timeout=2, max_queue=16) as ws:
            if SYMBOL not in await deriv.discover(ws):
                raise RuntimeError("R_100 unavailable")
            return await check(deriv.updates(ws, SYMBOL, monitor=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reconnect",
        action="store_true",
        help="Replace the read-only socket once and verify a new subscription",
    )
    args = parser.parse_args()
    try:
        print(json.dumps(asyncio.run(main(args.reconnect))))
    except (OSError, RuntimeError, WebSocketException, ValueError, KeyError) as exc:
        raise SystemExit(f"LIVE check failed ({type(exc).__name__}): {exc}") from None
