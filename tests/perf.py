"""
Performance evaluation (Member 4).

Measures, against a running server:
  1. Latency per protocol   - time from A sending to B receiving, for
                              Protocol A (JSON) and Protocol B (CHAT/1),
                              with small (20 B) and large (1000 B) messages.
  2. Bytes on the wire      - size of the same chat message in each encoding.
  3. Scalability            - N clients all sending at once: average latency
                              and total throughput as N grows.

Run it on a SEPARATE database so test users don't show up in the real chat:
    python -m server --port 8081 --db perf.db
    python -m tests.perf --port 8081

To test Wi-Fi distance, run this script on a second laptop near / far from the
hotspot with --host <server ip>. Results are printed and saved to tests/results.md.
"""
import argparse
import asyncio
import statistics
import time
import uuid

import aiohttp

from protocol import custom_codec, json_codec


class Client:
    """Minimal test client: logs in, sends chats, records when each id arrives."""

    def __init__(self, kind, host, port):
        self.kind, self.host, self.port = kind, host, port
        self.arrived = {}                 # message id -> arrival time
        self.waiters = {}                 # message id -> Future
        self.authed = asyncio.get_running_loop().create_future()

    async def connect(self, user, password="perf-pass"):
        self.user = user
        self.codec = json_codec if self.kind == "json" else custom_codec
        self.http = aiohttp.ClientSession()
        self.ws = await self.http.ws_connect(f"http://{self.host}:{self.port}/ws",
                                             protocols=(f"chat-{self.codec.NAME}",))
        self._send = lambda data: asyncio.ensure_future(self.ws.send_str(data.decode()))
        self.task = asyncio.create_task(self._read_ws())
        self.pinger = asyncio.create_task(self._ping())   # like the web page: "I'm still here"
        self.send({"type": "hello", "from": user, "password": password, "mode": "register"})
        await asyncio.wait_for(self.authed, 10)

    def send(self, msg):
        self._send(self.codec.encode(msg))

    def chat(self, to, body):
        msg = {"type": "chat", "id": uuid.uuid4().hex, "to": to, "isGroup": False,
               "timestamp": int(time.time() * 1000), "body": body}
        self.send(msg)
        return msg

    def wait_for(self, msg_id):
        if msg_id in self.arrived:
            f = asyncio.get_running_loop().create_future()
            f.set_result(self.arrived[msg_id])
            return f
        return self.waiters.setdefault(msg_id, asyncio.get_running_loop().create_future())

    def _on(self, msg):
        now = time.perf_counter()
        if msg["type"] == "auth_ok" and not self.authed.done():
            self.authed.set_result(True)
        elif msg["type"] == "auth_error" and not self.authed.done():
            self.authed.set_exception(RuntimeError(msg.get("reason")))
        elif msg["type"] == "chat":
            self.arrived[msg["id"]] = now
            f = self.waiters.pop(msg["id"], None)
            if f and not f.done():
                f.set_result(now)

    async def _ping(self):
        while True:
            await asyncio.sleep(3)
            self.send({"type": "ping"})

    async def _read_ws(self):
        async for frame in self.ws:
            if frame.type == aiohttp.WSMsgType.TEXT:
                for m in self.codec.decode(frame.data.encode()):
                    self._on(m)

    async def close(self):
        self.task.cancel()
        self.pinger.cancel()
        await self.ws.close()
        await self.http.close()


def run_id():
    return uuid.uuid4().hex[:6]


async def latency_test(args, kind, size, samples):
    rid = run_id()
    a, b = Client(kind, args.host, args.port), Client(kind, args.host, args.port)
    await a.connect(f"pa{rid}")
    await b.connect(f"pb{rid}")
    body = ("x" * size)
    times = []
    for _ in range(samples):
        start = time.perf_counter()
        msg = a.chat(b.user, body)
        arrived = await asyncio.wait_for(b.wait_for(msg["id"]), 10)
        times.append((arrived - start) * 1000)
    await a.close()
    await b.close()
    return times


async def scalability_test(args, n, per_client):
    rid = run_id()
    clients = [Client("json", args.host, args.port) for _ in range(n)]
    await asyncio.gather(*(c.connect(f"s{rid}-{i}") for i, c in enumerate(clients)))
    latencies = []

    async def sender(i):
        me, peer = clients[i], clients[(i + 1) % n]       # everyone sends to the next one
        for _ in range(per_client):
            start = time.perf_counter()
            msg = me.chat(peer.user, "scalability test message")
            arrived = await asyncio.wait_for(peer.wait_for(msg["id"]), 15)
            latencies.append((arrived - start) * 1000)

    t0 = time.perf_counter()
    await asyncio.gather(*(sender(i) for i in range(n)))
    elapsed = time.perf_counter() - t0
    await asyncio.gather(*(c.close() for c in clients))
    return statistics.mean(latencies), n * per_client / elapsed


def stats(times):
    s = sorted(times)
    return statistics.mean(s), s[len(s) // 2], s[int(len(s) * 0.95) - 1]


async def main(args):
    out = [f"# Performance results\n\nServer: {args.host}  |  samples per test: {args.samples}\n"]

    out.append("## 1. Latency by protocol (ms, sender -> receiver)\n")
    out.append("| Protocol | Message size | Avg | Median | 95th pct |\n|---|---|---|---|---|")
    for kind in ("json", "custom"):
        for size in (20, 1000):
            avg, med, p95 = stats(await latency_test(args, kind, size, args.samples))
            out.append(f"| {kind} | {size} B | {avg:.2f} | {med:.2f} | {p95:.2f} |")

    out.append("\n## 2. Bytes on the wire for one chat message\n")
    out.append("| Body text | JSON (A) | CHAT/1 (B) |\n|---|---|---|")
    for label, body in (("'hi'", "hi"), ("100 ASCII chars", "a" * 100),
                        ("Arabic sentence", "مرحبا كيف حالك اليوم"), ('text with quotes/newlines', 'he said "hi"\nok\\')):
        msg = {"type": "chat", "id": "0123456789abcdef", "from": "rana", "to": "omar",
               "isGroup": False, "timestamp": 1733400000000, "body": body, "serverTs": 1733400000001}
        out.append(f"| {label} | {len(json_codec.encode(msg))} B | {len(custom_codec.encode(msg))} B |")

    out.append("\n## 3. Scalability (JSON/WebSocket, every client sends to the next)\n")
    out.append("| Clients | Avg latency (ms) | Throughput (msg/s) |\n|---|---|---|")
    for n in args.clients:
        lat, tput = await scalability_test(args, n, args.per_client)
        out.append(f"| {n} | {lat:.2f} | {tput:.0f} |")

    text = "\n".join(out) + "\n"
    print(text)
    with open("tests/results.md", "w", encoding="utf-8") as f:
        f.write(text)
    print("Saved to tests/results.md")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Chat server performance tests")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8081)
    p.add_argument("--samples", type=int, default=50, help="messages per latency test")
    p.add_argument("--clients", type=int, nargs="+", default=[2, 5, 10, 20, 40])
    p.add_argument("--per-client", type=int, default=20)
    asyncio.run(main(p.parse_args()))
