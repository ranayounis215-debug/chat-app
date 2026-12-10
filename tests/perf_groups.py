"""
Additional-feature comparison (Member 4): group chat vs one-to-one.

Measures the time from the sender's send until the LAST recipient has the
message, for a one-to-one chat and for groups of 3, 5, 10, 20 and 40 members.
Every client uses Protocol A (JSON over WebSocket).

Run it on a SEPARATE database so test users don't show up in the real chat:
    python -m server --port 8081 --db perf.db
    python -m tests.perf_groups --port 8081

Results are printed and saved to tests/results_groups.md.
"""
import argparse
import asyncio
import statistics
import time
import uuid

from .perf import Client, run_id, stats


async def one_to_one(args, samples):
    rid = run_id()
    a, b = Client("json", args.host, args.port), Client("json", args.host, args.port)
    await a.connect(f"ga{rid}")
    await b.connect(f"gb{rid}")
    times = []
    for _ in range(samples):
        start = time.perf_counter()
        msg = a.chat(b.user, "group test message")
        arrived = await asyncio.wait_for(b.wait_for(msg["id"]), 10)
        times.append((arrived - start) * 1000)
    await a.close()
    await b.close()
    return times


async def group(args, size, samples):
    rid = run_id()
    members = [Client("json", args.host, args.port) for _ in range(size)]
    await asyncio.gather(*(c.connect(f"g{rid}-{i}") for i, c in enumerate(members)))
    sender, others = members[0], members[1:]

    group_id = uuid.uuid4().hex
    sender.send({"type": "group_create", "groupId": group_id, "name": f"perf {size}",
                 "members": [c.user for c in others]})
    await asyncio.sleep(0.5)                       # let every member learn about the group

    times = []
    for _ in range(samples):
        msg = {"type": "chat", "id": uuid.uuid4().hex, "to": group_id, "isGroup": True,
               "timestamp": int(time.time() * 1000), "body": "group test message"}
        start = time.perf_counter()
        sender.send(msg)
        arrivals = await asyncio.wait_for(
            asyncio.gather(*(c.wait_for(msg["id"]) for c in others)), 10)
        times.append((max(arrivals) - start) * 1000)   # until the LAST member has it
    await asyncio.gather(*(c.close() for c in members))
    return times


async def main(args):
    rows = [("1-to-1", stats(await one_to_one(args, args.samples)))]
    for size in args.groups:
        rows.append((f"Group {size}", stats(await group(args, size, args.samples))))

    out = [f"# Group chat vs one-to-one\n\nServer: {args.host}  |  samples per row: {args.samples}  |  "
           "time until the last recipient has the message\n",
           "| Mode | Avg (ms) | Median (ms) | 95th pct (ms) |", "|---|---|---|---|"]
    out += [f"| {name} | {avg:.2f} | {med:.2f} | {p95:.2f} |" for name, (avg, med, p95) in rows]
    text = "\n".join(out) + "\n"
    print(text)
    with open("tests/results_groups.md", "w", encoding="utf-8") as f:
        f.write(text)
    print("Saved to tests/results_groups.md")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Group chat vs one-to-one latency")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8081)
    p.add_argument("--samples", type=int, default=50)
    p.add_argument("--groups", type=int, nargs="+", default=[3, 5, 10, 20, 40])
    asyncio.run(main(p.parse_args()))
