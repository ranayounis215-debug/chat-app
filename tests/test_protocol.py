"""
Encapsulation tests for both protocols (Member 2).

Checks that tricky text survives encode -> decode unchanged, and that the
CHAT/1 frame reader handles frames that are split or glued together.

    python -m unittest tests.test_protocol -v
"""
import unittest

from protocol import custom_codec, json_codec, ProtocolError, validate_client_message

TRICKY = [
    "مرحبا يا جماعة 👋",
    'quotes " and \' and {braces} | pipe \\ backslash',
    "literal \\n and \\t typed as characters",
    "real\nmulti\nline\r\nmessage\twith tab",
    "CHAT/1 chat\r\nLength: 999\r\n\r\nfake frame inside a body",
    "%41 percent, commas, colons: here",
    "",
]


def chat(body):
    return {"type": "chat", "id": "id-1", "from": "رنا", "to": "omar, the 2nd",
            "isGroup": False, "timestamp": 1733400000000, "body": body, "serverTs": 42}


class RoundTrip(unittest.TestCase):
    def test_json_roundtrip(self):
        for body in TRICKY:
            msg = chat(body)
            self.assertEqual(json_codec.decode(json_codec.encode(msg)), [msg])

    def test_custom_roundtrip(self):
        for body in TRICKY:
            msg = chat(body)
            self.assertEqual(custom_codec.decode(custom_codec.encode(msg)), [msg])

    def test_custom_lists_and_nested_frames(self):
        msg = {"type": "sync_response", "messages": [chat("a"), chat("b\r\n\r\n")]}
        self.assertEqual(custom_codec.decode(custom_codec.encode(msg)), [msg])
        users = {"type": "users", "all": ["a,b", "c d", "رنا"], "online": []}
        self.assertEqual(custom_codec.decode(custom_codec.encode(users)), [users])


class Framing(unittest.TestCase):
    def test_frames_glued_together(self):
        msgs = [chat(f"message {i}") for i in range(5)]
        data = b"".join(custom_codec.encode(m) for m in msgs)
        self.assertEqual(custom_codec.FrameReader().feed(data), msgs)

    def test_frame_split_byte_by_byte(self):
        msg = chat(TRICKY[0])
        reader, out = custom_codec.FrameReader(), []
        for b in custom_codec.encode(msg):
            out += reader.feed(bytes([b]))
        self.assertEqual(out, [msg])

    def test_garbage_is_rejected(self):
        with self.assertRaises(ProtocolError):
            custom_codec.decode(b"HTTP/1.1 200 OK\r\n\r\n")
        with self.assertRaises(ProtocolError):
            json_codec.decode(b"{not json")


class Validation(unittest.TestCase):
    def test_valid_and_invalid(self):
        validate_client_message({"type": "chat", "id": "x", "to": "a", "isGroup": False,
                                 "timestamp": 1, "body": "hi"})
        with self.assertRaises(ProtocolError):
            validate_client_message({"type": "chat", "id": "x"})
        with self.assertRaises(ProtocolError):
            validate_client_message({"type": "sync_request", "since": True})
        with self.assertRaises(ProtocolError):
            validate_client_message({"type": "drop_tables"})


if __name__ == "__main__":
    unittest.main()
