"""The same read-only tools as an MCP server (stdio), for any MCP client (Claude Desktop, Cursor, ...).

A director can then ask about stock from their own AI chat, without the Telegram bot.
Nothing here can create or change documents.
"""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from .config import Settings
from .engine import Params
from .sources import make_source
from .tools import Toolbox


def build_server(toolbox: Toolbox) -> MCPServer:
    server = MCPServer(
        name="qoldiq-agent",
        instructions="Stock, sales, dead stock and transfer proposals across the chain's stores. "
                     "All numbers come from the accounting system; do not estimate figures the tools did not return.",
    )

    @server.tool()
    def list_stores() -> str:
        """List the chain's stores (branches) and when the data was taken."""
        return toolbox.call("list_stores", {})

    @server.tool()
    def find_products(query: str, limit: int = 10) -> str:
        """Search products by name, size, article or category, e.g. 'kombinezon 74'."""
        return toolbox.call("find_products", {"query": query, "limit": limit})

    @server.tool()
    def product_stock(product: str) -> str:
        """Stock, sales, daily rate and days left of one product in every store."""
        return toolbox.call("product_stock", {"product": product})

    @server.tool()
    def branch_overview(store: str) -> str:
        """Totals for one store: stock value, dead stock, items running out, sales."""
        return toolbox.call("branch_overview", {"store": store})

    @server.tool()
    def slow_movers(store: str = "", limit: int = 10) -> str:
        """Dead stock (no sales over the long window, sitting a long time), most money first. Empty store = all."""
        return toolbox.call("slow_movers", {"store": store, "limit": limit})

    @server.tool()
    def running_out(store: str = "", limit: int = 10) -> str:
        """Goods that sell but run out within a week, with stores that have surplus. Empty store = all."""
        return toolbox.call("running_out", {"store": store, "limit": limit})

    @server.tool()
    def transfer_proposals(limit: int = 10) -> str:
        """Today's proposed transfers between stores (read-only)."""
        return toolbox.call("transfer_proposals", {"limit": limit})

    return server


def main() -> None:
    settings = Settings.load()
    source = make_source(settings)
    build_server(Toolbox(source.snapshot, Params(), settings.snapshot_ttl_s)).run("stdio")


if __name__ == "__main__":
    main()
