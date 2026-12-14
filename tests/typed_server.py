"""A small MCP server written the way most Python ones are: typed tools, so each declares an
output schema. The proxy tests run it as a subprocess.

    python typed_server.py <log file> [seconds a refund takes]

It writes one line to the log for each refund it makes, and never ignores a repeat.
"""

import sys
import time
from pathlib import Path

from mcp.server import MCPServer

LOG = Path(sys.argv[1])
DELAY = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0
server = MCPServer("typed-shop")


@server.tool()
def refund(order_id: str, amount: int) -> dict[str, str]:
    """Refund an order."""
    time.sleep(DELAY)
    with LOG.open("a") as handle:
        handle.write(f"{order_id} {amount}\n")
    return {"status": "refunded"}


@server.tool()
def get_order(order_id: str) -> dict[str, str]:
    """Read an order. Changes nothing."""
    return {"order_id": order_id}


server.run("stdio")
