"""
Start the chat server (Member 1).

    python -m server                          # port 8080, database chat.db
    python -m server --port 8081 --db perf.db

Prints the address phones should open (all devices on the same Wi-Fi/hotspot).
"""
import argparse
import asyncio
import logging
import socket

from aiohttp import web

from db import Database
from .app import create_app
from .hub import Hub
from .metrics import Metrics


def lan_ip():
    """IP of this laptop on the local network (no packet is actually sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


async def main(args):
    db = Database(args.db)
    metrics = Metrics()
    hub = Hub(db, metrics)

    runner = web.AppRunner(create_app(hub, metrics))
    await runner.setup()
    await web.TCPSite(runner, args.host, args.port).start()

    ip = lan_ip()
    print(f"\nChat server running  (database: {args.db})")
    print(f"  Phones open:   http://{ip}:{args.port}")
    print(f"  Metrics page:  http://{ip}:{args.port}/metrics")
    print("Press Ctrl+C to stop.\n")
    await asyncio.Event().wait()               # run forever


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="CSEN 503 real-time chat server")
    p.add_argument("--host", default="0.0.0.0", help="0.0.0.0 = reachable from other devices")
    p.add_argument("--port", type=int, default=8080, help="HTTP + WebSocket port")
    p.add_argument("--db", default="chat.db", help="SQLite database file")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    try:
        asyncio.run(main(args))
    except KeyboardInterrupt:
        print("Server stopped.")
