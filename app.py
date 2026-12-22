"""Loopback-only dashboard for the deterministic fault lab."""

import json
import sqlite3
from contextlib import closing, contextmanager
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from benchmark import evaluate
from tradepulse.simulation import SCENARIOS, simulate

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
DB = ROOT / "data" / "lab.sqlite"
app = FastAPI(title="TradePulse", version="1.0", redoc_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
app.mount("/static", StaticFiles(directory=WEB), name="static")
lock = Lock()


class Experiment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    scenario: str = Field(max_length=20)
    mode: Literal["A", "B", "C", "D", "E"] = "C"
    seed: int = Field(default=100, ge=100, le=9999)


@app.middleware("http")
async def local_only(request: Request, call_next):
    if request.method == "POST":
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"detail": "Cross-origin request refused"}, status_code=403)
        if (
            request.headers.get("content-type", "").split(";")[0].strip().lower()
            != "application/json"
        ):
            return JSONResponse({"detail": "JSON required"}, status_code=415)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    return response


@contextmanager
def journal():
    DB.parent.mkdir(exist_ok=True)
    with closing(sqlite3.connect(DB, timeout=5)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS runs (
                   id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
                   kind TEXT, payload TEXT)""")
        yield db


def save_run(kind, payload):
    with journal() as db:
        cursor = db.execute(
            "INSERT INTO runs(kind, payload) VALUES (?, ?)",
            (kind, json.dumps(payload, allow_nan=False)),
        )
        db.execute("DELETE FROM runs WHERE id <= ?", (cursor.lastrowid - 100,))
        return cursor.lastrowid


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(WEB / "index.html")


@app.get("/api/preview")
def preview():
    """Show the first example without filling history on every page load."""
    return simulate()


@app.get("/api/scenarios")
def scenarios():
    return SCENARIOS


@app.post("/api/run")
def run(experiment: Experiment):
    if experiment.scenario not in SCENARIOS:
        raise HTTPException(422, "Unknown scenario")
    result = simulate(experiment.scenario, experiment.mode, experiment.seed)
    result["id"] = save_run("simulation", result)
    return result


@lru_cache(maxsize=1)
def comparison():
    report = evaluate()
    report.pop("runs")
    return report


@app.post("/api/benchmark")
def benchmark():
    with lock:
        report = comparison()
    return dict(report, id=save_run("benchmark", report))


@app.get("/api/history")
def history():
    with journal() as db:
        rows = db.execute("SELECT id, created, kind, payload FROM runs ORDER BY id DESC LIMIT 20")
        return [
            dict(id=i, created=t, kind=k, summary=json.loads(p).get("summary"))
            for i, t, k, p in rows
        ]


@app.get("/api/history/{run_id}")
def detail(run_id: int):
    with journal() as db:
        row = db.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Run not found")
    return json.loads(row[0])


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8765, proxy_headers=False)
