import json
from pathlib import Path

import pytest

from servers.service_health_server import get_active_incidents, get_service_health, list_services
from src.providers import statuspage

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "statuspage_fixtures.json"


def _make_provider(tmp_path, include_failing: bool = False):
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    pages = [{"id": "github", "name": "GitHub", "base_url": "https://www.githubstatus.com"}]
    if include_failing:
        pages.append({"id": "broken", "name": "Broken", "base_url": "https://broken.example.com"})

    def fetcher(base_url: str, path: str) -> dict:
        if "broken.example.com" in base_url:
            raise RuntimeError("connection timeout")
        return data["github"][path]

    return statuspage.StatusPageClient(
        pages=pages,
        ttl=60,
        cache_path=tmp_path / "statuspage.json",
        fetcher=fetcher,
    )


def test_list_services_normalization_and_failed_host_skipped(monkeypatch, tmp_path):
    provider = _make_provider(tmp_path, include_failing=True)
    monkeypatch.setattr("servers.service_health_server.get_provider", lambda: provider)

    result = list_services()
    assert result["count"] == 3
    by_name = {item["service_name"]: item for item in result["services"]}
    assert by_name["GitHub / Actions"]["status"] == "DEGRADED"
    assert by_name["GitHub / Git Operations"]["status"] == "HEALTHY"
    assert by_name["GitHub / Pages"]["status"] == "UNHEALTHY"
    assert any(f["name"] == "Broken" for f in result["failures"])


def test_get_service_health_known_and_unknown(monkeypatch, tmp_path):
    provider = _make_provider(tmp_path)
    monkeypatch.setattr("servers.service_health_server.get_provider", lambda: provider)

    found = get_service_health("GitHub / Actions")
    assert found["found"] is True
    assert found["service"]["status"] == "DEGRADED"
    assert "error_rate_percent" not in found["service"]
    assert "average_latency_ms" not in found["service"]

    missing = get_service_health("Unknown Service")
    assert missing["found"] is False
    assert missing["message"]


def test_get_active_incidents_filters(monkeypatch, tmp_path):
    provider = _make_provider(tmp_path)
    monkeypatch.setattr("servers.service_health_server.get_provider", lambda: provider)

    result = get_active_incidents("GitHub / Actions")
    assert result["count"] == 1
    assert result["incidents"][0]["incident_id"] == "inc-gh-1"
    assert result["incidents"][0]["active"] is True

    empty = get_active_incidents("GitHub / Git Operations")
    assert empty["count"] == 0
    assert empty["incidents"] == []


def test_all_hosts_down_without_cache_does_not_crash(tmp_path):
    def broken(base_url, path):
        raise RuntimeError("down")

    client = statuspage.StatusPageClient(
        pages=[{"id": "g", "name": "G", "base_url": "https://g.example.com"}],
        ttl=60,
        cache_path=tmp_path / "statuspage.json",
        fetcher=broken,
    )
    snap = client.snapshot()
    assert snap["meta"]["stale"] is True
    assert snap["services"] == []
    assert snap["meta"]["failures"]