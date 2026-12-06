"""
One connected client (Member 1).

A Session hides which protocol the client speaks (A: JSON or B: CHAT/1):
the rest of the server just calls session.send(message_dict).

Every session has its own outgoing queue and its own writer task. send() only
puts the message in the queue and returns immediately, so one slow or frozen
phone can never hold up messages to the other phones.
"""
import asyncio
import itertools
import logging

log = logging.getLogger("session")


class Session:
    _next_id = itertools.count(1)

    def __init__(self, codec, write, metrics, peer=""):
        """
        codec:     protocol.json_codec or protocol.custom_codec
        write:     async function(bytes) that puts bytes on the wire
        """
        self.id = next(self._next_id)
        self.codec = codec
        self.protocol = codec.NAME                        # "json" or "custom"
        self.peer = peer
        self.user = None                                  # set after a successful hello
        self._write = write
        self._metrics = metrics
        self._queue = asyncio.Queue()
        self._closed = False
        self._task = asyncio.create_task(self._writer())

    def send(self, msg):
        if not self._closed:
            self._queue.put_nowait(msg)

    async def _writer(self):
        while True:
            msg = await self._queue.get()
            if msg is None:                               # close() was called
                return
            data = self.codec.encode(msg)
            try:
                await self._write(data)
            except Exception as e:                        # socket died: stop quietly
                log.debug("write to %s failed: %s", self, e)
                self._closed = True
                return
            self._metrics.bytes_sent(len(data))

    def close(self):
        if not self._closed:
            self._closed = True
            self._queue.put_nowait(None)

    def __repr__(self):
        return f"<{self.protocol} #{self.id} {self.user or '?'} {self.peer}>"
