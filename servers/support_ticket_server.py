from fastmcp import FastMCP

from src.providers.statuspage import get_provider

mcp = FastMCP("support-ticket")


@mcp.tool()
def search_ticket(
    service_name: str | None = None,
    priority: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> dict:
    """Search public incident records mapped as customer-impact tickets."""
    return get_provider().search_tickets(
        service_name=service_name,
        priority=priority,
        status=status,
        limit=limit,
    )


@mcp.tool()
def get_ticket_details(ticket_id: str) -> dict:
    """Return full details and public update thread for one incident ticket."""
    return get_provider().ticket_details(ticket_id)


@mcp.tool()
def get_high_priority_tickets(service_name: str | None = None) -> dict:
    """Return open P1 and P2 incident tickets, optionally filtered by service."""
    return get_provider().high_priority_tickets(service_name=service_name)


if __name__ == "__main__":
    mcp.run()
