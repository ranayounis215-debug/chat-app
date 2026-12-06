"""
Application-layer protocols (Member 2).

The chat supports two application-layer protocols. Both carry the SAME
messages (see messages.py); they only differ in how a message is turned
into bytes on the wire:

  json_codec   - Protocol A: one JSON object per WebSocket message.
  custom_codec - Protocol B: "CHAT/1", our own text protocol with headers and
                 a length-prefixed body.
"""
from . import json_codec, custom_codec
from .messages import ProtocolError, validate_client_message

# WebSocket sub-protocol name -> codec. The browser asks for one of these
# names when it opens the WebSocket; the server answers with the one it picked.
CODECS_BY_SUBPROTOCOL = {
    json_codec.WS_SUBPROTOCOL: json_codec,
    custom_codec.WS_SUBPROTOCOL: custom_codec,
}

__all__ = ["json_codec", "custom_codec", "ProtocolError",
           "validate_client_message", "CODECS_BY_SUBPROTOCOL"]
