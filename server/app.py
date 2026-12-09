"""
HTTP + WebSocket side of the server (Member 1).

One port serves:
  GET /               the web client page (or a WebSocket, if the request asks to upgrade)
  GET /<file>         client files (app.js, style.css, codec.js)
  GET /metrics        live metrics page
  GET /api/metrics    metrics as JSON (the metrics page polls this every second)

The WebSocket can speak either protocol. The browser offers a sub-protocol
name ("chat-json" or "chat-custom") and the codec is chosen per connection,
so phones on different protocols can still chat with each other.
"""
import asyncio
import logging
import time
from pathlib import Path

from aiohttp import web, WSMsgType

from protocol import CODECS_BY_SUBPROTOCOL, json_codec, ProtocolError, validate_client_message
from .session import Session

log = logging.getLogger("ws")

# The server pings every client every few seconds. A phone that vanished
# (airplane mode, closed tab) stops answering, and its socket is closed
# within ~2 heartbeats, so the connection count drops quickly.
HEARTBEAT_S = 4

# The page also sends {"type":"ping"} every 3 s. A phone that moves the browser
# to the background (home button, app switch, screen lock) stops running the
# page, so the pings stop, even if the phone keeps the socket itself open.
# If we hear nothing for CLIENT_SILENT_S seconds we close the connection.
# This only applies to clients that send pings at all, so an older page that
# never pings (e.g. a phone still using a cached copy) is not kicked in a loop.
CLIENT_SILENT_S = 9

# Tell browsers not to reuse an old saved copy of the client files.
NO_CACHE = {"Cache-Control": "no-cache"}
CLIENT_DIR = Path(__file__).resolve().parent.parent / "client"
METRICS_PAGE = Path(__file__).resolve().parent / "metrics.html"


def create_app(hub, metrics):
    app = web.Application()

    async def websocket(request):
        ws = web.WebSocketResponse(protocols=tuple(CODECS_BY_SUBPROTOCOL),
                                   heartbeat=HEARTBEAT_S, max_msg_size=4 * 1024 * 1024)
        await ws.prepare(request)
        codec = CODECS_BY_SUBPROTOCOL.get(ws.ws_protocol, json_codec)   # default: JSON

        async def write(data):
            await ws.send_str(data.decode("utf-8"))

        session = Session(codec, write, metrics, peer=request.remote or "")
        hub.attach(session)
        last_heard = time.monotonic()
        sends_pings = False                    # becomes True at this client's first ping

        async def watchdog():
            while not ws.closed:
                await asyncio.sleep(1)
                if sends_pings and time.monotonic() - last_heard > CLIENT_SILENT_S:
                    log.info("closing silent client %s", session)
                    await ws.close()
                    return

        watchdog_task = asyncio.create_task(watchdog())
        try:
            async for frame in ws:
                if frame.type != WSMsgType.TEXT:
                    continue
                last_heard = time.monotonic()
                data = frame.data.encode("utf-8")
                metrics.bytes_received(len(data))
                try:
                    messages = [validate_client_message(m) for m in codec.decode(data)]
                except ProtocolError as e:
                    session.send({"type": "error", "reason": str(e)})
                    continue
                for msg in messages:
                    if msg["type"] == "ping":
                        sends_pings = True
                    hub.handle(session, msg)
        except Exception:                      # never let one client crash the server
            log.exception("error on %s", session)
        finally:
            watchdog_task.cancel()
            hub.detach(session)
            session.close()
        return ws

    async def index(request):
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return await websocket(request)
        return web.FileResponse(CLIENT_DIR / "index.html", headers=NO_CACHE)

    async def client_file(request):
        path = (CLIENT_DIR / request.match_info["name"]).resolve()
        if path.parent != CLIENT_DIR or not path.is_file():   # no "../" tricks
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers=NO_CACHE)

    async def metrics_page(request):
        return web.FileResponse(METRICS_PAGE)

    async def metrics_json(request):
        return web.json_response(metrics.snapshot(hub))

    app.router.add_get("/", index)
    app.router.add_get("/ws", websocket)
    app.router.add_get("/metrics", metrics_page)
    app.router.add_get("/api/metrics", metrics_json)
    app.router.add_get("/{name}", client_file)
    return app
