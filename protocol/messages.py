"""
Message types shared by both protocols (Member 2).

A message is a Python dict with a "type" field. The codecs turn these dicts
into bytes and back; this file decides which messages a CLIENT is allowed to
send and checks that every field has the right type, so the server never
works with malformed data.

Client -> server
  hello         from, password, mode ("login" | "register")
  sync_request  since            (newest serverTs the client already has)
  chat          id, to, isGroup, timestamp, body
  group_create  groupId, name, members[]
  ping          (no fields) "I'm still here", sent every few seconds by the page

Server -> client
  auth_ok / auth_error(reason)
  ack           id, serverTs     ("I stored your message")
  chat          id, from, to, isGroup, timestamp, body, serverTs
  sync_response messages[]       (everything missed while offline)
  group_info    groupId, name, members[]
  users         all[], online[]
  error         reason (+ id when it is about one message)
"""

MAX_BODY_CHARS = 5000
MAX_NAME_CHARS = 30


class ProtocolError(Exception):
    """Raised when bytes or a message do not follow the protocol."""


# Required fields for each message type a client may send.
CLIENT_SCHEMA = {
    "hello":        {"from": str, "password": str},
    "sync_request": {"since": int},
    "chat":         {"id": str, "to": str, "isGroup": bool, "timestamp": int, "body": str},
    "group_create": {"groupId": str, "name": str, "members": list},
    "ping":         {},
}


def _type_ok(value, expected):
    # bool is a subclass of int in Python, so True must not pass as a number.
    if expected is int:
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, expected)


def validate_client_message(msg):
    """Check a decoded client message. Returns it, or raises ProtocolError."""
    if not isinstance(msg, dict):
        raise ProtocolError("message must be an object")
    mtype = msg.get("type")
    if mtype not in CLIENT_SCHEMA:
        raise ProtocolError(f"unknown message type: {mtype!r}")

    for field, expected in CLIENT_SCHEMA[mtype].items():
        if field not in msg:
            raise ProtocolError(f"{mtype}: missing field '{field}'")
        if not _type_ok(msg[field], expected):
            raise ProtocolError(f"{mtype}: field '{field}' has the wrong type")

    if mtype == "hello":
        msg.setdefault("mode", "login")
        if msg["mode"] not in ("login", "register"):
            raise ProtocolError("hello: mode must be 'login' or 'register'")
    if mtype == "chat" and len(msg["body"]) > MAX_BODY_CHARS:
        raise ProtocolError(f"chat: body longer than {MAX_BODY_CHARS} characters")
    if mtype == "group_create":
        if not all(isinstance(m, str) for m in msg["members"]):
            raise ProtocolError("group_create: members must be names")
        if not msg["name"].strip() or len(msg["name"]) > MAX_NAME_CHARS:
            raise ProtocolError("group_create: bad group name")
    return msg
