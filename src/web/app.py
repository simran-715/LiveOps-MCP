from pathlib import Path

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from src.host import ask_operations
from src.providers.statuspage import get_provider
from src.settings import GROQ_HELP, groq_configured, groq_model

ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = ROOT / "web"

app = FastAPI(title="Live Operations Console", version="1.0.0")

if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


class AskRequest(BaseModel):
    query: str = ""


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/health")
def health():
    snap = get_provider().snapshot()
    meta = snap["meta"]
    return {
        "status": "ok" if meta["sources_ok"] > 0 else "degraded",
        "sources_ok": meta["sources_ok"],
        "sources_total": len(meta["sources"]),
        "cache_age_seconds": meta["cache_age_seconds"],
        "stale": meta["stale"],
        "from_disk": meta["from_disk"],
        "fetched_at": meta["fetched_at"],
        "failed_pages": [f for f in meta["failures"] if not f.get("partial")],
        "partial_failures": [f for f in meta["failures"] if f.get("partial")],
        "groq_configured": groq_configured(),
        "groq_model": groq_model(),
    }


@app.get("/api/overview")
def overview(refresh: bool = Query(default=False)):
    snap = get_provider().snapshot(force=refresh)
    services = snap["services"]
    incidents = snap["incidents"]
    tickets = snap["tickets"]
    changes = snap["changes"]

    counts = {
        "HEALTHY": 0,
        "DEGRADED": 0,
        "UNHEALTHY": 0,
        "MAINTENANCE": 0,
        "UNKNOWN": 0,
    }
    for svc in services:
        status = svc.get("status", "UNKNOWN")
        counts[status] = counts.get(status, 0) + 1

    active_incidents = [i for i in incidents if i.get("active")]
    open_tickets = [t for t in tickets if t.get("is_open")]
    upcoming_changes = [
        c for c in changes if c.get("status") in {"SCHEDULED", "IN_PROGRESS", "VERIFYING"}
    ]

    return {
        "summary": {
            "total_services": len(services),
            "status_counts": counts,
            "active_incidents": len(active_incidents),
            "open_tickets": len(open_tickets),
            "upcoming_maintenance": len(upcoming_changes),
        },
        "platforms": snap["platforms"],
        "attention": snap["attention"],
        "active_incidents": active_incidents[:12],
        "upcoming_changes": upcoming_changes[:12],
        "meta": snap["meta"],
        "groq_configured": groq_configured(),
        "groq_help": GROQ_HELP,
    }


@app.get("/api/services")
def services(platform: str | None = None, status: str | None = None):
    snap = get_provider().snapshot()
    rows = snap["services"]
    if platform and platform.lower() != "all":
        rows = [r for r in rows if r["platform"].casefold() == platform.casefold()]
    if status and status.lower() != "all":
        rows = [r for r in rows if r["status"].casefold() == status.casefold()]
    return {
        "count": len(rows),
        "services": rows,
        "platforms": [p["name"] for p in snap["platforms"]],
        "meta": snap["meta"],
    }


@app.get("/api/incidents")
def incidents(active_only: bool = False):
    snap = get_provider().snapshot()
    rows = snap["incidents"]
    if active_only:
        rows = [r for r in rows if r.get("active")]
    return {
        "count": len(rows),
        "incidents": rows,
        "tickets": snap["tickets"],
        "meta": snap["meta"],
    }


@app.get("/api/changes")
def changes():
    snap = get_provider().snapshot()
    return {
        "count": len(snap["changes"]),
        "changes": snap["changes"],
        "meta": snap["meta"],
    }


@app.post("/api/ask")
async def ask(body: AskRequest):
    result = await ask_operations(body.query)
    if not result.get("ok"):
        code = (result.get("error") or {}).get("code")
        status_code = 503 if code == "missing_groq_key" else 400 if code == "empty_query" else 502
        return JSONResponse(status_code=status_code, content=result)
    return result
