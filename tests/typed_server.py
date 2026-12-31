"""A small MCP server written the way most Python ones are: typed tools, so each declares an
output schema. The proxy tests run it as a subprocess.

    python typed_server.py <log file> [seconds a refund takes]

It writes one line to the log for each refund it makes, and never ignores a repeat. A log file
given as "-" is named by the environment variable REFUND_LOG instead.
"""

import os
import sys
from pathlib import Path

import anyio
from mcp.server import MCPServer

LOG = Path(os.environ["REFUND_LOG"] if sys.argv[1] == "-" else sys.argv[1])
DELAY = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0
server = MCPServer("typed-shop")


@server.tool()
async def refund(order_id: str, amount: int) -> dict[str, str]:
    """Refund an order. Takes DELAY seconds, during which other calls are served."""
    await anyio.sleep(DELAY)
    with LOG.open("a") as handle:
        handle.write(f"{order_id} {amount}\n")
    return {"status": "refunded"}


@server.tool()
def get_order(order_id: str) -> dict[str, str]:
    """Read an order. Changes nothing."""
    return {"order_id": order_id}


server.run("stdio")
