"""
Protocol A: JSON over WebSocket (Member 2).

Every message is one JSON object sent as one WebSocket text message.
WebSocket already marks where each message starts and ends (framing), so we
don't need a length field. JSON escapes special characters itself
(quotes, backslashes, newlines), so any text arrives exactly as typed.

Example on the wire:
  {"type":"chat","id":"k3-9x","to":"omar","isGroup":false,
   "timestamp":1733400000000,"body":"hi \"there\"\n"}
"""
import json

from .messages import ProtocolError

NAME = "json"
WS_SUBPROTOCOL = "chat-json"


def encode(msg):
    """dict -> UTF-8 bytes. ensure_ascii=False keeps Arabic text readable and small."""
    return json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def decode(data):
    """Bytes of ONE WebSocket message -> list with one message dict."""
    try:
        msg = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ProtocolError(f"invalid JSON: {e}") from None
    if not isinstance(msg, dict):
        raise ProtocolError("JSON message must be an object")
    return [msg]
