"""Read-only market data CLI. No autonomous recovery."""

import argparse
import asyncio
import json
import time
from pathlib import Path

from tradepulse import deriv
from tradepulse.monitoring import SAMPLE, StreamHealth, finite, replay_health


async def watch(ws, symbol: str, threshold_s: float, count: int | None):
    from websockets.exceptions import ConnectionClosed

    health = StreamHealth(symbol, threshold_s)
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


async def live(
    mode: str, symbol: str, count: int | None, endpoint: str = deriv.PUBLIC, threshold_s: float = 6
):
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
            for snapshot in replay_health(map(json.loads, source), threshold_s):
                report("REPLAY", snapshot)
            return
        for line in source:
            row = json.loads(line)
            print(f"REPLAY | +{row['offset_s']:.3f}s | {row['symbol']} | {row['price']}")


def count_arg(value: str) -> int:
    count = int(value)
    if not 1 <= count <= 10000:
        raise argparse.ArgumentTypeError("Choose a count from 1 to 10000")
    return count


def threshold_arg(value: str) -> float:
    threshold = float(value)
    if not finite(threshold) or threshold <= 0:
        raise argparse.ArgumentTypeError("Choose a positive, finite threshold")
    return threshold


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    commands.add_parser("symbols", help="List public Deriv instruments")

    offline = commands.add_parser("replay", help="Read a local recording")
    offline.add_argument("--file", type=Path, default=SAMPLE)
    offline.add_argument("--health", action="store_true", help="Include timer checks")

    capture = commands.add_parser("live", help="Save a bounded public capture")
    monitor = commands.add_parser("watch", help="Print live health until stopped")
    for command in (capture, monitor):
        command.add_argument("--symbol", required=True)
        command.add_argument("--count", type=count_arg, help="Stop after this many ticks")
    capture.set_defaults(count=10, threshold=6)
    for command in (offline, monitor):
        command.add_argument(
            "--threshold", type=threshold_arg, default=6, help="Inactivity limit in seconds"
        )

    args = parser.parse_args()
    try:
        if args.mode == "replay":
            replay(args.file, args.health, args.threshold)
            return
        from websockets.exceptions import WebSocketException

        try:
            if args.mode == "symbols":
                asyncio.run(live("symbols", "", None))
            else:
                asyncio.run(live(args.mode, args.symbol, args.count, threshold_s=args.threshold))
        except WebSocketException as error:
            parser.exit(1, f"WebSocket failed: {error}\n")
    except TimeoutError:
        parser.exit(1, "Timed out waiting for connection or feed. No recovery attempted.\n")
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, ImportError) as error:
        parser.exit(1, f"{args.mode} failed: {error}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Stopped.\n")


if __name__ == "__main__":
    main()
