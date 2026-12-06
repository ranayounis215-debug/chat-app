/*
 * Browser side of the two application-layer protocols (Member 2).
 * Mirrors protocol/json_codec.py and protocol/custom_codec.py on the server.
 *
 *   Codecs.json   -> Protocol A: one JSON object per WebSocket message
 *   Codecs.custom -> Protocol B: CHAT/1 frames (headers + length-prefixed body)
 *
 * Each codec has:
 *   subprotocol  name offered when opening the WebSocket
 *   encode(obj)  -> string to pass to ws.send()
 *   decode(str)  -> array of message objects
 */
"use strict";

const Codecs = (() => {
  const utf8 = new TextEncoder();
  const fromUtf8 = new TextDecoder("utf-8", { fatal: true });

  // ---------------- Protocol A: JSON ----------------
  const json = {
    subprotocol: "chat-json",
    encode: (obj) => JSON.stringify(obj),
    decode: (text) => [JSON.parse(text)],
  };

  // ---------------- Protocol B: CHAT/1 ----------------
  const VERSION = "CHAT/1";
  const INT_FIELDS = new Set(["timestamp", "serverTs", "since"]);
  const BOOL_FIELDS = new Set(["isGroup"]);
  const LIST_FIELDS = new Set(["members", "all", "online"]);

  const enc = (v) => encodeURIComponent(String(v));

  function headerValue(field, value) {
    if (BOOL_FIELDS.has(field)) return value ? "1" : "0";
    if (LIST_FIELDS.has(field)) return value.map(enc).join(",");
    return enc(value);
  }

  function parseValue(field, raw) {
    if (INT_FIELDS.has(field)) return Number(raw);
    if (BOOL_FIELDS.has(field)) return raw === "1";
    if (LIST_FIELDS.has(field)) return raw ? raw.split(",").map(decodeURIComponent) : [];
    return decodeURIComponent(raw);
  }

  // obj -> Uint8Array of one frame
  function encodeFrame(obj) {
    const lines = [VERSION + " " + enc(obj.type)];
    for (const [field, value] of Object.entries(obj)) {
      if (field === "type" || field === "body" || field === "messages") continue;
      lines.push(field + ": " + headerValue(field, value));
    }
    let body = new Uint8Array(0);
    if (obj.messages) {
      const parts = obj.messages.map(encodeFrame);
      body = concat(parts);
      lines.push("Content: frames");
    } else if ("body" in obj) {
      body = utf8.encode(String(obj.body));
      lines.push("Content: text");
    }
    lines.push("Length: " + body.length);          // length in BYTES, not characters
    return concat([utf8.encode(lines.join("\r\n") + "\r\n\r\n"), body]);
  }

  // Uint8Array holding complete frames -> array of objects
  function decodeFrames(bytes) {
    const out = [];
    let pos = 0;
    while (pos < bytes.length) {
      const end = findHeaderEnd(bytes, pos);
      if (end < 0) throw new Error("incomplete frame");
      const lines = fromUtf8.decode(bytes.subarray(pos, end)).split("\r\n");
      const [version, type] = lines[0].split(" ");
      if (version !== VERSION) throw new Error("not a CHAT/1 frame");

      const msg = { type: decodeURIComponent(type) };
      let length = null, content = null;
      for (const line of lines.slice(1)) {
        const i = line.indexOf(": ");
        if (i < 0) throw new Error("bad header line");
        const field = line.slice(0, i), raw = line.slice(i + 2);
        if (field === "Length") length = Number(raw);
        else if (field === "Content") content = raw;
        else msg[field] = parseValue(field, raw);
      }
      if (length === null) throw new Error("missing Length");

      const start = end + 4;
      const body = bytes.subarray(start, start + length);
      if (body.length < length) throw new Error("incomplete body");
      if (content === "text") msg.body = fromUtf8.decode(body);
      else if (content === "frames") msg.messages = decodeFrames(body);
      out.push(msg);
      pos = start + length;
    }
    return out;
  }

  function findHeaderEnd(bytes, from) {           // index of "\r\n\r\n"
    for (let i = from; i + 3 < bytes.length; i++) {
      if (bytes[i] === 13 && bytes[i + 1] === 10 && bytes[i + 2] === 13 && bytes[i + 3] === 10) return i;
    }
    return -1;
  }

  function concat(parts) {
    const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
    let i = 0;
    for (const p of parts) { out.set(p, i); i += p.length; }
    return out;
  }

  const custom = {
    subprotocol: "chat-custom",
    // Sent as a WebSocket TEXT message: the frame is valid UTF-8 (ASCII headers + UTF-8 body).
    encode: (obj) => fromUtf8.decode(encodeFrame(obj)),
    decode: (text) => decodeFrames(utf8.encode(text)),
  };

  return { json, custom };
})();

if (typeof module !== "undefined") module.exports = Codecs;   // lets Node run the tests
