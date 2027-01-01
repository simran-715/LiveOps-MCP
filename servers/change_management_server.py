from fastmcp import FastMCP

from src.providers.statuspage import get_provider

mcp = FastMCP("change-management")


@mcp.tool()
def list_recent_changes(limit: int = 10) -> dict:
    """Return scheduled and recently completed maintenance windows, newest first."""
    return get_provider().list_changes(limit=limit)


@mcp.tool()
def get_change_details(change_id: str) -> dict:
    """Return details of a specific scheduled maintenance window."""
    return get_provider().change_details(change_id)


@mcp.tool()
def get_changes_for_service(service_name: str) -> dict:
    """Find scheduled and recent maintenance windows for a platform or component."""
    return get_provider().changes_for_service(service_name)


if __name__ == "__main__":
    mcp.run()
