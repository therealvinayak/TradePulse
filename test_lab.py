import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import app
from benchmark import evaluate, export
from investigator import groq_provider, investigate
from recovery import Coordinator, Verifier
from simulation import simulate


class SafetyTests(unittest.TestCase):
    def test_verification_rejects_old_wrong_or_invalid_ticks(self):
        v = Verifier(2, 18, 24)
        for t, session, source, valid in [(24, 2, 24, True), (25, 1, 25, True),
                                           (26, 2, 18, True), (27, 2, 27, True),
                                           (28, 2, 27, True), (29, 2, 29, False)]:
            self.assertFalse(v.check(t, session, source, valid))
        self.assertEqual(v.streak, 0)
        for now in (30, 32, 36, 38):
            self.assertFalse(v.check(now, 2, now, True))
        self.assertTrue(v.check(40, 2, 40, True))

    def test_single_flight_and_invalid_action(self):
        c = Coordinator(100)
        c.detect(0, "market", 0)
        self.assertEqual(c.attempts, 0)
        c.detect(2, "delay", 1, lambda: "arbitrary")
        c.detect(3, "stale", 1)
        self.assertEqual((c.attempts, c.rejected, c.action), (1, 1, "resubscribe"))
        with self.assertRaises(ValueError):
            c._execute(4, "reconnect", 2)

    def test_controls_and_market_isolation(self):
        for mode in "ABC":
            for scenario in ("healthy", "price_jump"):
                s = simulate(scenario, mode)["summary"]
                self.assertEqual(s["actions"], 0)
                self.assertEqual(s["market_alert"], 18 if scenario == "price_jump" else None)

    def test_transport_success_is_insufficient(self):
        for scenario in ("failed", "old_ticks"):
            s = simulate(scenario)["summary"]
            self.assertEqual(s["actions"], 2)
            self.assertIsNone(s["resolved"])
            self.assertEqual(s["status"], "ESCALATED")

    def test_recovery_and_quality_counters(self):
        result = simulate("freeze")
        self.assertEqual([e["state"] for e in result["events"]],
                         ["DETECTED", "RECOVERING", "VERIFYING", "RESOLVED"])
        self.assertEqual(result["summary"]["resolved"], 30)
        for scenario, field in [("reorder", "late"), ("duplicate", "duplicates"),
                                ("malformed", "invalid")]:
            self.assertEqual(simulate(scenario)["summary"][field], 2)

    def test_bounded_investigator_and_fallback(self):
        self.assertEqual(simulate("delay")["summary"]["actions"], 1)
        self.assertEqual(simulate("slow_feed")["audit"][-1]["result"]["action"], "resubscribe")
        self.assertEqual(simulate("agent_down")["summary"]["rejected"], 1)
        for answer in [("shell", {}), ("timing", {}), ("propose", {"action": "reconnect"})]:
            result = simulate("delay", provider=lambda evidence: answer)
            self.assertEqual(result["summary"]["rejected"], 1)
            self.assertLessEqual(len(result["audit"]), 1)
            self.assertEqual(result["summary"]["status"], "RESOLVED")

    def test_groq_contract_with_mock_transport(self):
        outputs = iter([("timing", {}), ("transport", {}), ("propose", {
            "action": "reconnect", "evidence": ["timing", "transport"], "confidence": .8})])

        def handler(request):
            self.assertEqual(request.url.host, "api.groq.com")
            name, args = next(outputs)
            call = {"function": {"name": name, "arguments": json.dumps(args)}}
            return httpx.Response(200, json={"choices": [{"message": {"tool_calls": [call]}}]})

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            provider = groq_provider("test-model", "placeholder", client)
            self.assertEqual(investigate(provider, {"timing": dict, "transport": dict}, []), "reconnect")

    def test_benchmark_matched_and_exportable(self):
        report = evaluate(1)
        groups = report["metrics"]
        self.assertEqual(len(report["runs"]), 3*len(app.SCENARIOS))
        for group in groups:
            self.assertEqual(group["false_resolutions"], 0)
            self.assertEqual(group["control_actions"], 0)
        self.assertLess(groups[0]["detected"], groups[1]["detected"])
        with tempfile.TemporaryDirectory() as tmp:
            export(report, Path(tmp))
            self.assertEqual(json.loads((Path(tmp)/"benchmark.json").read_text()), report)
            self.assertTrue((Path(tmp)/"runs.csv").is_file())


class DashboardTests(unittest.IsolatedAsyncioTestCase):
    async def test_history_and_request_validation(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "DB", Path(tmp)/"lab.sqlite"):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app),
                                         base_url="http://testserver") as client:
                self.assertIn("TradePulse", (await client.get("/")).text)
                self.assertEqual((await client.post("/api/run", json={"scenario": "invented"})).status_code, 422)
                response = await client.post("/api/run", json={"scenario": "freeze"},
                                             headers={"Origin": "https://example.org"})
                self.assertEqual(response.status_code, 403)
                self.assertEqual((await client.get("/api/history/0")).status_code, 404)
                result = (await client.post("/api/run", json={"scenario": "freeze"})).json()
                saved = (await client.get("/api/history")).json()[0]
                detail = (await client.get("/api/history/"+str(saved["id"]))).json()
                self.assertEqual(detail["trace"], result["trace"])
                for _ in range(101):
                    app.journal({"summary": {}})
                self.assertEqual((await client.get("/api/history/1")).status_code, 404)
