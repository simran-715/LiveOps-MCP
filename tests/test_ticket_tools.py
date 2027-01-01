import json
from pathlib import Path

from servers.support_ticket_server import (
    get_high_priority_tickets,
    get_ticket_details,
    search_ticket,
)
from src.providers import statuspage

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "statuspage_fixtures.json"


def _make_provider(tmp_path):
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    pages = [{"id": "github", "name": "GitHub", "base_url": "https://www.githubstatus.com"}]

    def fetcher(base_url: str, path: str) -> dict:
        return data["github"][path]

    return statuspage.StatusPageClient(
        pages=pages,
        ttl=60,
        cache_path=tmp_path / "statuspage.json",
        fetcher=fetcher,
    )


def test_search_open_tickets(monkeypatch, tmp_path):
    provider = _make_provider(tmp_path)
    monkeypatch.setattr("servers.support_ticket_server.get_provider", lambda: provider)

    result = search_ticket(service_name="GitHub / Actions", status="open")
    assert result["count"] == 1
    ticket = result["tickets"][0]
    assert ticket["ticket_id"] == "inc-gh-1"
    assert ticket["priority"] == "P1"
    assert ticket["is_open"] is True


def test_get_ticket_details_valid_and_invalid(monkeypatch, tmp_path):
    provider = _make_provider(tmp_path)
    monkeypatch.setattr("servers.support_ticket_server.get_provider", lambda: provider)

    found = get_ticket_details("inc-gh-1")
    assert found["found"] is True
    assert found["ticket"]["ticket_id"] == "inc-gh-1"
    assert len(found["ticket"]["updates"]) == 2

    missing = get_ticket_details("TKT-9999")
    assert missing["found"] is False
    assert missing["message"]


def test_high_priority_tickets_only_open_p1_p2(monkeypatch, tmp_path):
    provider = _make_provider(tmp_path)
    monkeypatch.setattr("servers.support_ticket_server.get_provider", lambda: provider)

    result = get_high_priority_tickets()
    assert result["count"] == 1
    assert result["tickets"][0]["priority"] in {"P1", "P2"}
    assert result["tickets"][0]["is_open"] is True
