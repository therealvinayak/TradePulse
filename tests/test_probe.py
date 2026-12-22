import asyncio
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from probe import live, replay
from tradepulse import deriv


def packet(**values):
    tick = {"symbol": "TEST", "epoch": 10, "quote": 42.0}
    tick.update(values)
    return json.dumps({"msg_type": "tick", "tick": tick})


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    def test_repeated_price(self):
        self.assertEqual(deriv.parse_tick(deriv.decode(packet(epoch=11)), "TEST")["price"], 42)

    def test_reject_invalid(self):
        for raw in [
            "bad",
            "{}",
            packet(symbol="OTHER"),
            packet(epoch=None),
            packet(quote=True),
            packet(quote=float("nan")),
        ]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                deriv.parse_tick(deriv.decode(raw), "TEST")

    async def test_loopback(self):
        async def server(ws):
            self.assertEqual(json.loads(await ws.recv()), {"active_symbols": "brief"})
            await ws.send(json.dumps({"active_symbols": [{"underlying_symbol": "TEST"}]}))
            self.assertEqual(json.loads(await ws.recv()), {"ticks": "TEST", "subscribe": 1})
            for epoch in [10, 11]:
                await ws.send(packet(epoch=epoch))

        async with serve(server, "127.0.0.1", 0) as listener:
            port = listener.sockets[0].getsockname()[1]
            with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    await live("live", "TEST", 2, f"ws://127.0.0.1:{port}")
                    (path,) = Path("data").glob("*.jsonl")
                    replay(path)
                self.assertEqual(out.getvalue().count("REPLAY |"), 2)
                rows = [json.loads(line) for line in path.read_text().splitlines()]
                self.assertEqual([r["source_s"] for r in rows], [10, 11])
                self.assertLessEqual(rows[0]["offset_s"], rows[1]["offset_s"])

    async def test_watch_checks_during_silence_and_reports_close(self):
        observed = []
        checked = asyncio.Event()

        def collect(mode, snapshot):
            self.assertEqual(mode, "LIVE")
            observed.append(snapshot)
            if snapshot["event"] == "timer" and snapshot["invalid"]:
                checked.set()

        async def server(ws):
            await ws.recv()
            await ws.send(json.dumps({"active_symbols": [{"underlying_symbol": "TEST"}]}))
            await ws.recv()
            await ws.send(packet())
            await ws.send("bad")
            await ws.send(packet(epoch=9))
            # Never send a new valid tick. Close only after the timer has fired.
            await checked.wait()

        with patch("probe.report", collect):
            async with serve(server, "127.0.0.1", 0) as listener:
                port = listener.sockets[0].getsockname()[1]
                try:
                    with self.assertRaises(ConnectionClosed):
                        await asyncio.wait_for(
                            live("watch", "TEST", None, f"ws://127.0.0.1:{port}"), 5
                        )
                finally:
                    checked.set()
        self.assertEqual(observed[0]["event"], "timer")
        self.assertEqual(observed[0]["state"], "WAITING")
        self.assertIsNone(observed[0]["age_s"])
        self.assertTrue(any(e["event"] == "timer" and e["age_s"] for e in observed))
        last = observed[-1]
        self.assertEqual(last["state"], "DISCONNECTED")
        self.assertEqual((last["accepted"], last["invalid"], last["late"]), (1, 1, 1))

    async def test_ping_response_never_counts_as_tick(self):
        async def server(ws):
            self.assertEqual(json.loads(await ws.recv()), {"ticks": "TEST", "subscribe": 1})
            self.assertEqual(json.loads(await ws.recv()), {"ping": 1})
            await ws.send(json.dumps({"msg_type": "ping", "ping": "pong"}))
            await ws.send(packet())

        async with serve(server, "127.0.0.1", 0) as listener:
            port = listener.sockets[0].getsockname()[1]
            async with connect(f"ws://127.0.0.1:{port}") as ws:
                async with contextlib.aclosing(deriv.updates(ws, "TEST", ping_s=0.05)) as feed:
                    event, elapsed, tick = await asyncio.wait_for(anext(feed), 3)
        self.assertEqual(event, "tick")
        self.assertEqual(tick["source_s"], 10)
        self.assertEqual(tick["offset_s"], elapsed)
        self.assertGreater(tick["received_s"], 0)

    def test_api_error_is_fatal_without_echoing_payload(self):
        with self.assertRaises(RuntimeError) as failure:
            deriv.decode('{"error":{"message":"untrusted text"}}')
        self.assertNotIn("untrusted text", str(failure.exception))
