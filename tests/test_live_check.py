import json
import unittest
from unittest.mock import patch

from websockets.asyncio.server import serve

from live_check import check, planned_reconnect, verify_stream


async def observations(skip=(), timers=True, frozen=False, end=30):
    for t in range(end):
        if timers:
            yield "timer", t, None
        if t % 2 == 0 and t not in skip:
            yield (
                "tick",
                t,
                {"symbol": "R_100", "price": 100, "source_s": 100 if frozen else 100 + t},
            )


class LiveCheckTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_socket_and_fresh_evidence(self):
        connections = []

        async def server(ws):
            connections.append(ws)
            index = len(connections)
            self.assertEqual(json.loads(await ws.recv()), {"active_symbols": "brief"})
            await ws.send(json.dumps({"active_symbols": [{"underlying_symbol": "R_100"}]}))
            self.assertEqual(json.loads(await ws.recv()), {"ticks": "R_100", "subscribe": 1})
            for epoch in range(100 + 3 * index, 103 + 3 * index):
                await ws.send(
                    json.dumps(
                        {
                            "msg_type": "tick",
                            "subscription": {"id": str(index)},
                            "tick": {"symbol": "R_100", "quote": 42, "epoch": epoch},
                        }
                    )
                )
            await ws.wait_closed()

        async with serve(server, "127.0.0.1", 0) as listener:
            port = listener.sockets[0].getsockname()[1]
            with (
                patch("live_check.time") as client_time,
                patch("tradepulse.deriv.time") as receipt_time,
            ):
                client_time.time.side_effect = [103, 106]
                receipt_time.time.side_effect = range(103, 109)
                result = await planned_reconnect(f"ws://127.0.0.1:{port}")
        self.assertEqual(len(connections), 2)
        self.assertEqual(result["verified_ticks"], 3)

    async def test_reject_false_recovery(self):
        async def stream(samples):
            for offset, source, sid in samples:
                yield (
                    "tick",
                    offset,
                    {
                        "symbol": "R_100",
                        "source_s": source,
                        "received_s": 100 + offset,
                        "subscription_id": sid,
                    },
                )

        good = [(0, 100, "new"), (2, 102, "new"), (4, 104, "new")]
        for samples in [
            [],
            good[:2],
            [(0, 100, "old")] + good,
            good[:1] + [(2, 102, "other")] + good[2:],
            good[:2] + [(4, 102, "new")],
            good[:2] + [(7, 107, "new")],
            [(0, 90, "new")] + good[1:],
            good[:2] + [(4, 110, "new")],
        ]:
            with self.subTest(samples=samples), self.assertRaises(RuntimeError):
                await verify_stream(stream(samples), 100, "old", 99)
        self.assertEqual(
            await verify_stream(stream([(0, 99, "new")] + good), 100, "old", 99), ("new", 104)
        )

    async def test_local_pause_and_return(self):
        report = await check(observations())
        self.assertEqual(report["alarm_after_s"], 6)
        self.assertEqual(report["withheld"], 4)
        self.assertEqual(report["control_ticks"], 12)
        self.assertEqual(report["advancing_ticks_after_pause"], 3)

    async def test_no_pass_without_clean_control_timer_and_return(self):
        for options in [
            dict(skip=(10, 12, 14)),
            dict(timers=False),
            dict(frozen=True),
            dict(end=21),
        ]:
            with self.subTest(options=options), self.assertRaises(RuntimeError):
                await check(observations(**options))
