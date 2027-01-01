from fastmcp import FastMCP

from src.providers.statuspage import get_provider

mcp = FastMCP("service-health")


@mcp.tool()
def list_services(limit: int = 200) -> dict:
    """List monitored platform components and their current public health status."""
    return get_provider().list_services(limit=limit)


@mcp.tool()
def get_service_health(service_name: str | None = None) -> dict:
    """Return detailed public health information for a platform component."""
    return get_provider().get_service(service_name)


@mcp.tool()
def get_active_incidents(service_name: str | None = None) -> dict:
    """Return unresolved public incidents, optionally filtered by platform or component."""
    return get_provider().active_incidents(service_name)


if __name__ == "__main__":
    mcp.run()
