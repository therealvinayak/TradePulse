"""Read-only market data CLI. No autonomous recovery."""
import argparse
import asyncio
import json
import time
from pathlib import Path

import deriv
from freshness import classify
from monitoring import StreamHealth, finite, replay_health


def parse_tick(raw: str, expected: str) -> dict:
    return deriv.parse_tick(deriv.decode(raw), expected)


async def watch(ws, symbol: str, threshold_s: float, count: int | None):
    from websockets.exceptions import ConnectionClosed

    health = StreamHealth(symbol, threshold_s, classify)
    clock = asyncio.get_running_loop().time
    start = clock()
    try:
        async for event, elapsed, tick in deriv.updates(ws, symbol, monitor=True, start=start):
            if event == "invalid":
                health.invalid += 1
            elif event == "tick":
                event = health.observe(tick, elapsed)
            report("LIVE", health.snapshot(elapsed, event))
            if count is not None and health.accepted >= count:
                return
    except ConnectionClosed:
        report("LIVE", health.snapshot(clock() - start, "disconnect"))
        raise


async def live(mode: str, symbol: str, count: int | None, endpoint: str = deriv.PUBLIC,
               threshold_s: float = 6):
    from websockets.asyncio.client import connect

    async with connect(endpoint, open_timeout=10, close_timeout=2, max_queue=16) as ws:
        names = await deriv.discover(ws)
        if mode == "symbols":
            for code, name in sorted(names.items()):
                print(code, name)
            return
        if symbol not in names:
            raise ValueError("Unavailable symbol. Run python probe.py symbols")
        if mode == "watch":
            return await watch(ws, symbol, threshold_s, count)
        if mode != "live" or count is None or not 1 <= count <= 10000:
            raise ValueError("Expected a bounded live capture")
        directory = Path("data")
        directory.mkdir(exist_ok=True)
        path = directory / f"capture-{time.time_ns()}.jsonl"
        print("LIVE | recording to", path, flush=True)
        with path.open("x", encoding="utf-8") as output:
            async for _, _, row in deriv.updates(ws, symbol):
                line = json.dumps(row, allow_nan=False)
                print(line, file=output, flush=True)
                print("LIVE |", line, flush=True)
                count -= 1
                if count == 0:
                    break


def report(mode: str, snapshot: dict):
    print(json.dumps({"mode": mode, **snapshot}, allow_nan=False), flush=True)


def replay(path: Path, health: bool = False, threshold_s: float = 6):
    with path.open(encoding="utf-8") as source:
        if health:
            for snapshot in replay_health(map(json.loads, source), threshold_s, classify):
                report("REPLAY", snapshot)
            return
        for line in source:
            row = json.loads(line)
            print(f"REPLAY | +{row['offset_s']:.3f}s | {row['symbol']} | {row['price']}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["symbols", "live", "replay", "watch"])
    parser.add_argument("--symbol")
    parser.add_argument("--count", type=int, help="Tick limit (live defaults to 10, watch continues)")
    parser.add_argument("--health", action="store_true", help="Show replay timer and tick metrics")
    parser.add_argument("--threshold", type=float, default=6, help="Freshness threshold in seconds")
    parser.add_argument("--file", type=Path, default=Path(__file__).parent / "sample.jsonl")
    args = parser.parse_args()
    if args.mode == "watch" and not args.symbol:
        parser.error("Specify --symbol for watch")
    if args.health and args.mode != "replay":
        parser.error("--health requires replay")
    if not finite(args.threshold) or args.threshold <= 0:
        parser.error("Specify a finite positive threshold")
    if args.mode == "live":
        if not args.symbol:
            parser.error("Specify --symbol for live")
        if args.count is None:
            args.count = 10
    if args.count is not None and (args.mode not in ("watch", "live") or not 1 <= args.count <= 10000):
        parser.error("Use --count from 1 to 10000 with live or watch")
    try:
        if args.mode == "replay":
            replay(args.file, args.health, args.threshold)
        else:
            from websockets.exceptions import WebSocketException
            try:
                asyncio.run(live(args.mode, args.symbol, args.count, threshold_s=args.threshold))
            except WebSocketException as error:
                parser.exit(1, f"WebSocket failed: {error}\n")
    except TimeoutError:
        parser.exit(1, "Timed out waiting for connection or feed. No recovery attempted.\n")
    except (OSError, RuntimeError, ValueError, KeyError, ImportError) as error:
        parser.exit(1, f"{args.mode} failed: {error}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Stopped.\n")


if __name__ == "__main__":
    main()
