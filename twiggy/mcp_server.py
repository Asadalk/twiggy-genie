"""MCP server (Streamable HTTP, stateless so it works on serverless hosting)."""
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings


def build_mcp() -> FastMCP:
    mcp = FastMCP(
        "Twiggy",
        stateless_http=True,
        json_response=True,
        streamable_http_path="/mcp",
        # Public host header is not localhost; auth is by bearer token, not host allow-list.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @mcp.tool()
    def search_restaurants(city: str) -> dict:
        """Skeleton stub: the real search lands with the commerce API."""
        return {"status": "skeleton", "city": city, "restaurants": []}

    return mcp
