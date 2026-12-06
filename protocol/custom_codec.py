"""
Protocol B: CHAT/1, our custom text protocol (Member 2).

Format of one message (a "frame"), similar in spirit to HTTP:

    CHAT/1 <type>\r\n
    <field>: <value>\r\n          one header line per field
    ...
    Content: text | frames\r\n    only if the frame has a body
    Length: <body size in BYTES>\r\n
    \r\n
    <body bytes>

Rules
  * Header values are percent-encoded (like URLs), so a value can never
    contain ":" confusion, "\r\n" or non-ASCII bytes. Lists are
    comma-separated, each item percent-encoded on its own.
  * The chat text goes in the BODY as raw UTF-8 and is NOT escaped.
    Length says exactly how many bytes to read, so quotes, backslashes,
    newlines, "\r\n\r\n" or Arabic inside a message cannot break anything.
  * "Content: frames" means the body is itself a list of CHAT/1 frames
    (used by sync_response to carry many missed messages at once).
  * Because every frame carries its own Length, frames can be put one after
    another (as inside sync_response): the reader always knows where one
    message ends and the next begins, without relying on WebSocket.

Example on the wire:
    CHAT/1 chat\r\n
    id: k3-9x\r\n
    to: omar\r\n
    isGroup: 0\r\n
    timestamp: 1733400000000\r\n
    Content: text\r\n
    Length: 2\r\n
    \r\n
    hi
"""
from urllib.parse import quote, unquote

from .messages import ProtocolError

NAME = "custom"
WS_SUBPROTOCOL = "chat-custom"
VERSION = "CHAT/1"

MAX_HEADER_BYTES = 16 * 1024
MAX_BODY_BYTES = 4 * 1024 * 1024
END_OF_HEADERS = b"\r\n\r\n"

# How to turn header text back into the right Python type.
INT_FIELDS = {"timestamp", "serverTs", "since"}
BOOL_FIELDS = {"isGroup"}
LIST_FIELDS = {"members", "all", "online"}
RESERVED = {"Content", "Length"}          # protocol headers, not message fields


def _enc(value):
    return quote(str(value), safe="")


def _header_value(field, value):
    if field in BOOL_FIELDS:
        return "1" if value else "0"
    if field in LIST_FIELDS:
        return ",".join(_enc(v) for v in value)
    return _enc(value)


def _parse_value(field, raw):
    try:
        if field in INT_FIELDS:
            return int(raw)
        if field in BOOL_FIELDS:
            if raw not in ("0", "1"):
                raise ValueError
            return raw == "1"
        if field in LIST_FIELDS:
            return [unquote(v) for v in raw.split(",")] if raw else []
        return unquote(raw)
    except ValueError:
        raise ProtocolError(f"bad value for header '{field}'") from None


def encode(msg):
    """dict -> bytes of one CHAT/1 frame."""
    lines = [f"{VERSION} {_enc(msg['type'])}"]
    for field, value in msg.items():
        if field in ("type", "body", "messages"):
            continue
        if not field.isalnum() or field in RESERVED:
            raise ValueError(f"field name not allowed in CHAT/1: {field!r}")
        lines.append(f"{field}: {_header_value(field, value)}")

    if "messages" in msg:                      # nested frames (sync_response)
        body = b"".join(encode(m) for m in msg["messages"])
        lines.append("Content: frames")
    elif "body" in msg:                        # chat text
        body = str(msg["body"]).encode("utf-8")
        lines.append("Content: text")
    else:
        body = b""
    lines.append(f"Length: {len(body)}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii") + body


class FrameReader:
    """
    Collects bytes and cuts them into complete frames.

    The bytes may hold half a frame, or several frames glued together.
    feed() keeps any unfinished part in a buffer until the rest
    arrives, and returns every frame that is complete.
    """

    def __init__(self):
        self.buffer = bytearray()

    def feed(self, data):
        self.buffer += data
        messages = []
        while True:
            msg, used = _try_parse(self.buffer)
            if msg is None:
                return messages
            del self.buffer[:used]
            messages.append(msg)


def _try_parse(buf):
    """Parse one frame from the start of buf. Returns (msg, bytes_used) or (None, 0) if incomplete."""
    end = buf.find(END_OF_HEADERS)
    if end == -1:
        if len(buf) > MAX_HEADER_BYTES:
            raise ProtocolError("header section too long")
        return None, 0

    try:
        lines = bytes(buf[:end]).decode("ascii").split("\r\n")
    except UnicodeDecodeError:
        raise ProtocolError("headers must be ASCII") from None

    first = lines[0].split(" ")
    if len(first) != 2 or first[0] != VERSION:
        raise ProtocolError(f"bad start line: {lines[0]!r}")
    msg = {"type": unquote(first[1])}

    length, content = None, None
    for line in lines[1:]:
        field, sep, raw = line.partition(": ")
        if not sep:
            raise ProtocolError(f"bad header line: {line!r}")
        if field == "Length":
            if not raw.isdigit():
                raise ProtocolError("Length must be a number")
            length = int(raw)
        elif field == "Content":
            content = raw
        else:
            msg[field] = _parse_value(field, raw)

    if length is None:
        raise ProtocolError("missing Length header")
    if length > MAX_BODY_BYTES:
        raise ProtocolError("body too large")

    start = end + len(END_OF_HEADERS)
    if len(buf) < start + length:
        return None, 0                         # body not fully received yet
    body = bytes(buf[start:start + length])

    if content == "text":
        try:
            msg["body"] = body.decode("utf-8")
        except UnicodeDecodeError:
            raise ProtocolError("body is not valid UTF-8") from None
    elif content == "frames":
        msg["messages"] = decode(body)
    elif content is not None or length:
        raise ProtocolError("unknown Content type")
    return msg, start + length


def decode(data):
    """Bytes that must hold only complete frames (one WebSocket message) -> list of dicts."""
    reader = FrameReader()
    messages = reader.feed(data)
    if reader.buffer:
        raise ProtocolError("incomplete frame")
    return messages
