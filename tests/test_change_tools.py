import json
from pathlib import Path

from servers.change_management_server import (
    get_change_details,
    get_changes_for_service,
    list_recent_changes,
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


def test_list_recent_changes_newest_first(monkeypatch, tmp_path):
    provider = _make_provider(tmp_path)
    monkeypatch.setattr("servers.change_management_server.get_provider", lambda: provider)

    result = list_recent_changes(limit=10)
    assert result["count"] == 2
    assert result["changes"][0]["change_id"] == "mnt-gh-1"
    assert result["changes"][1]["change_id"] == "mnt-gh-2"


def test_get_changes_for_service_and_empty(monkeypatch, tmp_path):
    provider = _make_provider(tmp_path)
    monkeypatch.setattr("servers.change_management_server.get_provider", lambda: provider)

    result = get_changes_for_service("GitHub / Actions")
    assert result["count"] == 1
    assert result["changes"][0]["change_id"] == "mnt-gh-1"
    assert result["changes"][0]["rollback_available"] is None

    empty = get_changes_for_service("GitHub / Pages")
    assert empty["count"] == 0


def test_get_change_details(monkeypatch, tmp_path):
    provider = _make_provider(tmp_path)
    monkeypatch.setattr("servers.change_management_server.get_provider", lambda: provider)

    found = get_change_details("mnt-gh-1")
    assert found["found"] is True
    assert found["change"]["status"] == "SCHEDULED"

    missing = get_change_details("CHG-9999")
    assert missing["found"] is False
