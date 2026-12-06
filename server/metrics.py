"""
Real-time server metrics (Member 4).

Counts connections, messages and bytes. Rates (per second) are averaged over
the last few seconds using one counter "bucket" per second. The numbers are
served as JSON at /api/metrics and shown live on the /metrics page.
"""
import time
from collections import Counter, deque

RATE_WINDOW = 5            # seconds used to average the rates


class Metrics:
    def __init__(self):
        self.started = time.time()
        self.sessions = set()
        self.totals = Counter()                 # messages, bytes_in, bytes_out, duplicates, ...
        self._buckets = deque(maxlen=RATE_WINDOW + 1)   # (second, Counter)
        self._latency = deque(maxlen=200)       # server processing time of recent messages (ms)

    def _bucket(self):
        now = int(time.time())
        if not self._buckets or self._buckets[-1][0] != now:
            self._buckets.append((now, Counter()))
        return self._buckets[-1][1]

    def _count(self, key, amount=1):
        self.totals[key] += amount
        self._bucket()[key] += amount

    # ---- called by the server ----
    def connection_opened(self, session):
        self.sessions.add(session)
        self._count("connections_opened")

    def connection_closed(self, session):
        self.sessions.discard(session)

    def bytes_received(self, n):
        self._count("bytes_in", n)

    def bytes_sent(self, n):
        self._count("bytes_out", n)

    def message_routed(self, processing_ms):
        self._count("messages")
        self._latency.append(processing_ms)

    def duplicate_ignored(self):
        self._count("duplicates_ignored")

    # ---- read by the metrics page ----
    def active_connections(self):
        return len(self.sessions)

    def _rate(self, key):
        now = int(time.time())
        total = sum(c[key] for sec, c in self._buckets if now - RATE_WINDOW <= sec < now)
        return total / RATE_WINDOW

    def snapshot(self, hub=None):
        by_protocol = Counter(s.protocol for s in self.sessions)
        lat = list(self._latency)
        return {
            "uptime_s": int(time.time() - self.started),
            "active_connections": len(self.sessions),
            "connections_by_protocol": dict(by_protocol),
            "online_users": sorted(hub.online) if hub else [],
            "messages_per_s": round(self._rate("messages"), 2),
            "bytes_in_per_s": round(self._rate("bytes_in"), 1),
            "bytes_out_per_s": round(self._rate("bytes_out"), 1),
            "avg_processing_ms": round(sum(lat) / len(lat), 3) if lat else 0,
            "total_messages": self.totals["messages"],
            "total_bytes_in": self.totals["bytes_in"],
            "total_bytes_out": self.totals["bytes_out"],
            "duplicates_ignored": self.totals["duplicates_ignored"],
            "stored_messages": hub.db.message_count() if hub else 0,
        }
