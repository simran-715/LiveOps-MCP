"""Lightweight built-in HTTP server for the Live Operations Console (no uvicorn required)."""

from __future__ import annotations

import asyncio
import json
import mimetypes
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from src.providers.statuspage import get_provider
from src.settings import GROQ_HELP, groq_configured, groq_model

ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = ROOT / "web"


class OpsHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        return

    def _send_json(self, payload: dict, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not found")
            return
        ctype, _ = mimetypes.guess_type(str(path))
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/":
            return self._send_file(WEB_DIR / "index.html")
        if path.startswith("/static/"):
            rel = path.removeprefix("/static/").lstrip("/")
            target = (WEB_DIR / rel).resolve()
            if WEB_DIR.resolve() not in target.parents and target != WEB_DIR.resolve():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            return self._send_file(target)

        if path == "/health":
            snap = get_provider().snapshot()
            meta = snap["meta"]
            return self._send_json(
                {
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
            )

        if path == "/api/overview":
            refresh = (qs.get("refresh", ["false"])[0]).lower() == "true"
            snap = get_provider().snapshot(force=refresh)
            services = snap["services"]
            incidents = snap["incidents"]
            tickets = snap["tickets"]
            changes = snap["changes"]
            counts = {"HEALTHY": 0, "DEGRADED": 0, "UNHEALTHY": 0, "MAINTENANCE": 0, "UNKNOWN": 0}
            for svc in services:
                s = svc.get("status", "UNKNOWN")
                counts[s] = counts.get(s, 0) + 1
            active_incidents = [i for i in incidents if i.get("active")]
            open_tickets = [t for t in tickets if t.get("is_open")]
            upcoming_changes = [
                c for c in changes if c.get("status") in {"SCHEDULED", "IN_PROGRESS", "VERIFYING"}
            ]
            return self._send_json(
                {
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
            )

        if path == "/api/services":
            platform = qs.get("platform", [None])[0]
            status = qs.get("status", [None])[0]
            snap = get_provider().snapshot()
            rows = snap["services"]
            if platform and platform.lower() != "all":
                rows = [r for r in rows if r["platform"].casefold() == platform.casefold()]
            if status and status.lower() != "all":
                rows = [r for r in rows if r["status"].casefold() == status.casefold()]
            return self._send_json(
                {
                    "count": len(rows),
                    "services": rows,
                    "platforms": [p["name"] for p in snap["platforms"]],
                    "meta": snap["meta"],
                }
            )

        if path == "/api/incidents":
            active_only = (qs.get("active_only", ["false"])[0]).lower() == "true"
            snap = get_provider().snapshot()
            rows = [r for r in snap["incidents"] if r.get("active")] if active_only else snap["incidents"]
            return self._send_json(
                {
                    "count": len(rows),
                    "incidents": rows,
                    "tickets": snap["tickets"],
                    "meta": snap["meta"],
                }
            )

        if path == "/api/changes":
            snap = get_provider().snapshot()
            return self._send_json(
                {
                    "count": len(snap["changes"]),
                    "changes": snap["changes"],
                    "meta": snap["meta"],
                }
            )

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/api/ask":
            self.send_error(HTTPStatus.NOT_FOUND, "Not found")
            return
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            body = {}
        query = str(body.get("query") or "")
        try:
            from src.host import ask_operations

            result = asyncio.run(ask_operations(query))
        except Exception as exc:
            return self._send_json(
                {
                    "ok": False,
                    "error": {"code": "server_error", "message": str(exc)},
                    "user_query": query,
                },
                status=HTTPStatus.INTERNAL_SERVER_ERROR,
            )
        if not result.get("ok"):
            code = (result.get("error") or {}).get("code")
            status_code = 503 if code == "missing_groq_key" else 400 if code == "empty_query" else 502
            return self._send_json(result, status=status_code)
        return self._send_json(result)


def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 8000), OpsHandler)
    print("Live Operations Console running at http://127.0.0.1:8000")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.server_close()


if __name__ == "__main__":
    main()
