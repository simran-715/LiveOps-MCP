"""Normalize public Statuspage v2 feeds into operational records.

The client uses only fields the status pages publish. It does not invent
latency, error rate, or rollback availability.
"""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Callable

import httpx

from src.settings import CACHE_PATH, cache_ttl, status_pages

logger = logging.getLogger("ops.statuspage")

STATUS_MAP = {
    "operational": "HEALTHY",
    "degraded_performance": "DEGRADED",
    "partial_outage": "DEGRADED",
    "major_outage": "UNHEALTHY",
    "under_maintenance": "MAINTENANCE",
}

SEVERITY = {"UNHEALTHY": 0, "DEGRADED": 1, "MAINTENANCE": 2, "UNKNOWN": 3, "HEALTHY": 4}

PRIORITY = {
    "critical": "P1",
    "major": "P1",
    "minor": "P2",
    "none": "P3",
    "maintenance": "P3",
}

RISK = {
    "critical": "HIGH",
    "major": "HIGH",
    "minor": "MEDIUM",
    "maintenance": "MEDIUM",
    "none": "LOW",
}

CHANGE_STATUS = {
    "scheduled": "SCHEDULED",
    "in_progress": "IN_PROGRESS",
    "verifying": "VERIFYING",
    "completed": "COMPLETED",
}

OPEN_INCIDENT_STATUSES = {"investigating", "identified", "monitoring"}
CLOSED_INCIDENT_STATUSES = {"resolved", "postmortem", "completed"}

Fetcher = Callable[[str, str], dict]

_provider = None
_provider_key = None
_provider_guard = threading.Lock()


def reset_provider() -> None:
    global _provider, _provider_key
    with _provider_guard:
        _provider = None
        _provider_key = None


def get_provider() -> "StatusPageClient":
    global _provider, _provider_key
    key = (cache_ttl(), tuple((p["id"], p["base_url"]) for p in status_pages()))
    with _provider_guard:
        if _provider is None or _provider_key != key:
            _provider = StatusPageClient(pages=status_pages(), ttl=cache_ttl(), cache_path=CACHE_PATH)
            _provider_key = key
        return _provider


def _now() -> float:
    return datetime.now(timezone.utc).timestamp()


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _text(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _sort_time(value: str | None) -> str:
    return value or ""


class StatusPageClient:
    def __init__(
        self,
        pages: list[dict] | None = None,
        ttl: int = 60,
        cache_path=CACHE_PATH,
        fetcher: Fetcher | None = None,
        clock: Callable[[], float] | None = None,
    ):
        self.pages = pages if pages is not None else status_pages()
        self.ttl = ttl
        self.cache_path = cache_path
        self.fetcher = fetcher or _http_fetch
        self._clock = clock or _now
        self._lock = threading.Lock()
        self._memory: dict | None = None
        self._memory_at = 0.0

    def snapshot(self, force: bool = False) -> dict:
        now = self._clock()
        with self._lock:
            if self._memory and not force and (now - self._memory_at) < self.ttl:
                return self._view(self._memory, now, stale=False, from_disk=False)

        fresh = self._fetch_all(now)
        with self._lock:
            # At least one host answered: this is live data.
            if fresh["meta"]["sources_ok"] > 0:
                self._memory = fresh
                self._memory_at = now
                self._write_disk(fresh)
                return self._view(fresh, now, stale=False, from_disk=False)

            # Every live fetch failed. Fall back to the last good copy, and say so.
            if self._memory:
                return self._view(self._memory, now, stale=True, from_disk=False)

            disk = self._read_disk()
            if disk:
                self._memory = disk
                self._memory_at = now
            return self._view(disk, now, stale=True, from_disk=True)

        # Nothing anywhere: return the empty, honest snapshot (failures listed) instead of crashing.
        return self._view(fresh, now, stale=True, from_disk=False)

    def list_services(self, limit: int = 200) -> dict:
        snap = self.snapshot()
        services = snap["services"]
        page = services[: max(0, limit)]
        return {
            "count": len(services),
            "returned": len(page),
            "truncated": len(services) > len(page),
            "services": [_brief_service(item) for item in page],
            "platforms": snap["platforms"],
            "failures": snap["meta"]["failures"],
        }

    def get_service(self, service_name: str | None) -> dict:
        if not service_name or not str(service_name).strip():
            return {"found": False, "message": "Service name is required"}
        matches = [
            item for item in self.snapshot()["services"] if _service_match(item, service_name)
        ]
        if not matches:
            return {"found": False, "message": "Service not found"}
        exact = [
            item for item in matches if item["service_name"].casefold() == service_name.strip().casefold()
        ]
        if len(exact) == 1:
            return {"found": True, "service": exact[0]}
        if len(matches) == 1:
            return {"found": True, "service": matches[0]}
        return {
            "found": False,
            "message": "Multiple services match. Use the full platform / component name.",
            "matches": [item["service_name"] for item in matches[:8]],
        }

    def active_incidents(self, service_name: str | None = None) -> dict:
        snap = self.snapshot()
        rows = [item for item in snap["incidents"] if item["active"]]
        if service_name:
            rows = [item for item in rows if _record_match(item, service_name)]
        public = [_public_incident(item) for item in rows]
        return {"count": len(public), "incidents": public, "failures": snap["meta"]["failures"]}

    def search_tickets(
        self,
        service_name: str | None = None,
        priority: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> dict:
        rows = list(self.snapshot()["tickets"])
        if service_name:
            rows = [item for item in rows if _record_match(item, service_name)]
        if priority:
            rows = [item for item in rows if item["priority"].casefold() == priority.casefold()]
        if status:
            wanted = status.casefold()
            rows = [
                item
                for item in rows
                if item["status"].casefold() == wanted or (wanted == "open" and item["is_open"])
            ]
        rows = rows[: max(0, limit)]
        return {"count": len(rows), "tickets": [_brief_ticket(item) for item in rows]}

    def ticket_details(self, ticket_id: str) -> dict:
        for item in self.snapshot()["tickets"]:
            if item["ticket_id"] == ticket_id:
                return {"found": True, "ticket": item}
        return {"found": False, "message": "Ticket not found"}

    def high_priority_tickets(self, service_name: str | None = None) -> dict:
        rows = [
            item
            for item in self.snapshot()["tickets"]
            if item["is_open"] and item["priority"] in {"P1", "P2"}
        ]
        if service_name:
            rows = [item for item in rows if _record_match(item, service_name)]
        brief = [_brief_ticket(item) for item in rows]
        return {"count": len(brief), "tickets": brief}

    def list_changes(self, limit: int = 10) -> dict:
        changes = self.snapshot()["changes"][: max(0, limit)]
        return {"count": len(changes), "changes": changes}

    def change_details(self, change_id: str) -> dict:
        for item in self.snapshot()["changes"]:
            if item["change_id"] == change_id:
                return {"found": True, "change": item}
        return {"found": False, "message": "Change not found"}

    def changes_for_service(self, service_name: str) -> dict:
        rows = [item for item in self.snapshot()["changes"] if _record_match(item, service_name)]
        return {"count": len(rows), "changes": rows}

    def _fetch_all(self, now: float) -> dict:
        failures: list[dict] = []
        bundles = []
        workers = min(4, max(1, len(self.pages)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(self._load_page, page): page for page in self.pages}
            for future in as_completed(futures):
                page = futures[future]
                try:
                    bundle, partials = future.result()
                except Exception as exc:  # defensive; _load_page already catches
                    logger.warning("status page failed: %s", page["name"], exc_info=True)
                    failures.append(_failure(page, str(exc), partial=False))
                    continue
                if bundle is None:
                    failures.extend(partials or [_failure(page, "summary unavailable", partial=False)])
                    continue
                failures.extend(partials)
                bundles.append(bundle)

        services: list[dict] = []
        incidents: list[dict] = []
        tickets: list[dict] = []
        changes: list[dict] = []
        for bundle in bundles:
            part = normalize_bundle(
                bundle["page"],
                bundle["summary"],
                bundle["incidents"],
                bundle["maintenances"],
            )
            services.extend(part["services"])
            incidents.extend(part["incidents"])
            tickets.extend(part["tickets"])
            changes.extend(part["changes"])

        services.sort(key=lambda item: (SEVERITY.get(item["status"], 9), item["platform"], item["service_name"]))
        incidents.sort(key=lambda item: _sort_time(item.get("started_at")), reverse=True)
        tickets.sort(key=lambda item: (_open_rank(item), _sort_time(item.get("created_at"))), reverse=True)
        changes.sort(key=lambda item: _sort_time(item.get("scheduled_for") or item.get("created_at")), reverse=True)

        ok_ids = {bundle["page"]["id"] for bundle in bundles}
        sources = [
            {
                "id": page["id"],
                "name": page["name"],
                "base_url": page["base_url"],
                "ok": page["id"] in ok_ids,
            }
            for page in self.pages
        ]
        platforms = _platforms(services, sources)
        attention = _attention(services, incidents, changes)
        return {
            "services": services,
            "incidents": incidents,
            "tickets": tickets,
            "changes": changes,
            "platforms": platforms,
            "attention": attention,
            "meta": {
                "fetched_at": _iso(now),
                "fetched_at_epoch": now,
                "sources_ok": len(bundles),
                "sources": sources,
                "failures": _unique_failures(failures),
                "stale": False,
                "from_disk": False,
                "cache_age_seconds": 0,
            },
        }

    def _load_page(self, page: dict) -> tuple[dict | None, list[dict]]:
        try:
            summary = self.fetcher(page["base_url"], "/api/v2/summary.json")
        except Exception as exc:
            logger.warning("%s summary failed: %s", page["name"], exc)
            return None, [_failure(page, str(exc), partial=False)]
        if not isinstance(summary, dict):
            return None, [_failure(page, "summary was not a JSON object", partial=False)]
        partials: list[dict] = []
        incidents = self._side(page, "/api/v2/incidents.json", "incidents", summary, partials)
        maintenances = self._side(
            page,
            "/api/v2/scheduled-maintenances.json",
            "scheduled_maintenances",
            summary,
            partials,
        )
        return {
            "page": page,
            "summary": summary,
            "incidents": incidents,
            "maintenances": maintenances,
        }, partials

    def _side(self, page, path, key, summary, partials) -> list:
        try:
            payload = self.fetcher(page["base_url"], path)
            if isinstance(payload, dict) and isinstance(payload.get(key), list):
                return payload[key]
        except Exception as exc:
            partials.append(_failure(page, f"{path}: {exc}", partial=True))
        embedded = summary.get(key) if isinstance(summary, dict) else None
        return embedded if isinstance(embedded, list) else []

    def _view(self, snap: dict, now: float, stale: bool, from_disk: bool) -> dict:
        meta = dict(snap["meta"])
        epoch = float(meta.get("fetched_at_epoch") or now)
        meta["cache_age_seconds"] = round(max(0.0, now - epoch), 1)
        meta["stale"] = stale
        meta["from_disk"] = from_disk
        return {
            "services": snap["services"],
            "incidents": snap["incidents"],
            "tickets": snap["tickets"],
            "changes": snap["changes"],
            "platforms": snap["platforms"],
            "attention": snap["attention"],
            "meta": meta,
        }

    def _write_disk(self, snap: dict) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.cache_path.with_suffix(".tmp")
            temp.write_text(json.dumps(snap), encoding="utf-8")
            temp.replace(self.cache_path)
        except OSError:
            logger.warning("could not write status cache", exc_info=True)

    def _read_disk(self) -> dict | None:
        try:
            if not self.cache_path.exists():
                return None
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict) or "services" not in data:
            return None
        return data


def normalize_bundle(page: dict, summary: dict, incidents: list, maintenances: list) -> dict:
    platform = page["name"]
    base_url = page["base_url"]
    components = _components(summary)
    services = [_service(page, component) for component in components]
    known = {item["service_name"] for item in services}

    incident_rows = []
    ticket_rows = []
    for raw in incidents or []:
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        incident = _incident(page, raw, known)
        incident_rows.append(incident)
        ticket_rows.append(_ticket(incident))

    change_rows = []
    for raw in maintenances or []:
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        change_rows.append(_change(page, raw, known))

    return {
        "services": services,
        "incidents": incident_rows,
        "tickets": ticket_rows,
        "changes": change_rows,
        "platform": platform,
        "base_url": base_url,
    }


def _components(summary: dict) -> list[dict]:
    raw = summary.get("components") if isinstance(summary, dict) else None
    if not isinstance(raw, list):
        return []
    items = [item for item in raw if isinstance(item, dict) and _text(item.get("name")) and not item.get("group")]
    if items:
        return items
    return [item for item in raw if isinstance(item, dict) and _text(item.get("name"))]


def _service(page: dict, component: dict) -> dict:
    raw_status = _text(component.get("status")) or "unknown"
    name = _text(component.get("name"))
    return {
        "service_id": f"{page['id']}:{component.get('id') or name}",
        "service_name": f"{page['name']} / {name}",
        "component_name": name,
        "platform": page["name"],
        "status": STATUS_MAP.get(raw_status, "UNKNOWN"),
        "status_raw": raw_status,
        "description": _text(component.get("description")),
        "updated_at": component.get("updated_at"),
        "source_url": page["base_url"],
    }


def _names_for(page: dict, raw: dict, known: set[str]) -> tuple[str, list[str]]:
    qualified = []
    for component in raw.get("components") or []:
        if not isinstance(component, dict) or not _text(component.get("name")):
            continue
        full = f"{page['name']} / {_text(component.get('name'))}"
        qualified.append(full if full in known or not known else full)
    service_name = qualified[0] if qualified else page["name"]
    return service_name, qualified


def _updates(raw: dict) -> list[dict]:
    rows = []
    for update in raw.get("incident_updates") or []:
        if not isinstance(update, dict):
            continue
        rows.append(
            {
                "id": update.get("id"),
                "status": update.get("status"),
                "body": _text(update.get("body")),
                "created_at": update.get("created_at"),
            }
        )
    rows.sort(key=lambda item: _sort_time(item.get("created_at")), reverse=True)
    return rows


def _incident(page: dict, raw: dict, known: set[str]) -> dict:
    status = _text(raw.get("status")).lower() or "unknown"
    active = status not in CLOSED_INCIDENT_STATUSES and not raw.get("resolved_at")
    service_name, affected = _names_for(page, raw, known)
    updates = _updates(raw)
    latest = updates[0]["body"] if updates else ""
    return {
        "incident_id": str(raw.get("id")),
        "service_name": service_name,
        "affected_services": affected,
        "platform": page["name"],
        "component_name": service_name.split(" / ", 1)[-1] if " / " in service_name else "",
        "status": status,
        "active": active,
        "impact": _text(raw.get("impact")) or "none",
        "title": _text(raw.get("name")),
        "started_at": raw.get("started_at") or raw.get("created_at"),
        "created_at": raw.get("created_at"),
        "updated_at": raw.get("updated_at"),
        "resolved_at": raw.get("resolved_at"),
        "latest_update": latest,
        "updates": updates,
        "source_url": raw.get("shortlink") or page["base_url"],
    }


def _ticket(incident: dict) -> dict:
    impact = incident["impact"]
    return {
        "ticket_id": incident["incident_id"],
        "service_name": incident["service_name"],
        "affected_services": incident["affected_services"],
        "platform": incident["platform"],
        "component_name": incident["component_name"],
        "priority": PRIORITY.get(impact, "P3"),
        "impact": impact,
        "status": incident["status"],
        "is_open": incident["active"],
        "subject": incident["title"],
        "customer_impact": impact,
        "assigned_group": f"{incident['platform']} status",
        "description": incident["latest_update"],
        "updates": incident["updates"],
        "created_at": incident["created_at"],
        "updated_at": incident["updated_at"],
        "source_url": incident["source_url"],
    }


def _change(page: dict, raw: dict, known: set[str]) -> dict:
    service_name, affected = _names_for(page, raw, known)
    impact = _text(raw.get("impact")) or "none"
    raw_status = _text(raw.get("status")).lower()
    updates = _updates(raw)
    return {
        "change_id": str(raw.get("id")),
        "service_name": service_name,
        "affected_services": affected,
        "platform": page["name"],
        "component_name": service_name.split(" / ", 1)[-1] if " / " in service_name else "",
        "change_type": "SCHEDULED_MAINTENANCE",
        "status": CHANGE_STATUS.get(raw_status, raw_status.upper() or "UNKNOWN"),
        "status_raw": raw_status,
        "impact": impact,
        "risk": RISK.get(impact, "UNKNOWN"),
        "scheduled_for": raw.get("scheduled_for"),
        "scheduled_until": raw.get("scheduled_until"),
        "implemented_at": raw.get("scheduled_for") or raw.get("started_at"),
        "implemented_by": f"{page['name']} status page",
        "summary": _text(raw.get("name")),
        "rollback_available": None,
        "latest_update": updates[0]["body"] if updates else "",
        "updates": updates,
        "created_at": raw.get("created_at"),
        "source_url": raw.get("shortlink") or page["base_url"],
    }


def _platforms(services: list[dict], sources: list[dict]) -> list[dict]:
    grouped: dict[str, list[dict]] = {}
    urls = {item["name"]: item["base_url"] for item in sources}
    for service in services:
        grouped.setdefault(service["platform"], []).append(service)
    rows = []
    for source in sources:
        if not source["ok"]:
            continue
        items = grouped.get(source["name"], [])
        counts = {key: 0 for key in SEVERITY}
        for item in items:
            counts[item["status"]] = counts.get(item["status"], 0) + 1
        worst = "HEALTHY"
        for status in ("UNHEALTHY", "DEGRADED", "MAINTENANCE", "UNKNOWN"):
            if counts.get(status):
                worst = status
                break
        if not items:
            worst = "UNKNOWN"
        rows.append(
            {
                "name": source["name"],
                "base_url": urls.get(source["name"], source["base_url"]),
                "status": worst,
                "components": len(items),
                "healthy": counts.get("HEALTHY", 0),
                "degraded": counts.get("DEGRADED", 0),
                "unhealthy": counts.get("UNHEALTHY", 0),
                "maintenance": counts.get("MAINTENANCE", 0),
                "unknown": counts.get("UNKNOWN", 0),
            }
        )
    rows.sort(key=lambda item: (SEVERITY.get(item["status"], 9), item["name"]))
    return rows


def _attention(services, incidents, changes) -> list[dict]:
    rows = []
    for service in services:
        if service["status"] == "HEALTHY":
            continue
        related_incidents = [
            item["incident_id"]
            for item in incidents
            if item["active"] and _record_match(item, service["service_name"])
        ]
        windows = [
            item
            for item in changes
            if item["status"] in {"SCHEDULED", "IN_PROGRESS", "VERIFYING"}
            and _record_match(item, service["service_name"])
        ]
        completed = [
            item
            for item in changes
            if item["status"] == "COMPLETED" and _record_match(item, service["service_name"])
        ]
        related_changes = [item["change_id"] for item in windows]
        if completed:
            related_changes.append(completed[0]["change_id"])
        if service["status"] != "UNHEALTHY" and not related_incidents and not related_changes:
            continue
        rows.append(
            {
                "service_name": service["service_name"],
                "platform": service["platform"],
                "status": service["status"],
                "incident_ids": related_incidents[:3],
                "change_ids": related_changes[:3],
            }
        )
        if len(rows) >= 8:
            break
    return rows


def _service_match(service: dict, query: str) -> bool:
    needle = query.strip().casefold()
    if not needle:
        return False
    values = [service.get("service_name"), service.get("component_name"), service.get("platform")]
    return any(_text(value).casefold() == needle for value in values)


def _record_match(record: dict, query: str) -> bool:
    needle = query.strip().casefold()
    if not needle:
        return False
    values = [
        record.get("service_name"),
        record.get("component_name"),
        record.get("platform"),
        *((record.get("affected_services") or [])),
    ]
    return any(_text(value).casefold() == needle for value in values)


def _brief_service(item: dict) -> dict:
    return {
        "service_name": item["service_name"],
        "platform": item["platform"],
        "status": item["status"],
        "status_raw": item["status_raw"],
        "description": item["description"],
        "updated_at": item["updated_at"],
        "source_url": item["source_url"],
    }


def _public_incident(item: dict) -> dict:
    data = dict(item)
    data["updates"] = (item.get("updates") or [])[:3]
    return data


def _brief_ticket(item: dict) -> dict:
    return {
        "ticket_id": item["ticket_id"],
        "service_name": item["service_name"],
        "platform": item["platform"],
        "priority": item["priority"],
        "status": item["status"],
        "is_open": item["is_open"],
        "subject": item["subject"],
        "customer_impact": item["customer_impact"],
        "assigned_group": item["assigned_group"],
        "description": item["description"],
        "source_url": item["source_url"],
        "created_at": item["created_at"],
    }


def _open_rank(item: dict) -> int:
    return 1 if item.get("is_open") else 0


def _failure(page: dict, error: str, partial: bool) -> dict:
    return {
        "id": page["id"],
        "name": page["name"],
        "base_url": page["base_url"],
        "error": error,
        "partial": partial,
    }


def _unique_failures(failures: list[dict]) -> list[dict]:
    seen = set()
    rows = []
    for item in failures:
        key = (item["id"], item["error"], item["partial"])
        if key in seen:
            continue
        seen.add(key)
        rows.append(item)
    return rows


def _http_fetch(base_url: str, path: str) -> dict:
    url = base_url.rstrip("/") + path
    headers = {
        "Accept": "application/json",
        "User-Agent": "EnterpriseOpsAssistant/1.0",
    }
    last_error: Exception | None = None
    with httpx.Client(timeout=12.0, follow_redirects=True, headers=headers) as client:
        for _ in range(2):
            try:
                response = client.get(url)
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    raise ValueError("expected a JSON object")
                return payload
            except Exception as exc:
                last_error = exc
    assert last_error is not None
    raise last_error
