# Real-Time Client-Server Messaging System (CSEN 503)

A laptop runs a Python server; every team member's phone opens a mobile web
client on the same Wi-Fi/hotspot. Messages are delivered in real time, with no
loss or duplication, and phones that were offline catch up automatically.

**Additional features:** (1) registration + persistent storage, (2) group chat.

## How to run
1. Install Python 3.10+ on the laptop, then in this folder:
   ```
   pip install -r requirements.txt
   python -m server
   ```
2. Connect the phones to the same Wi-Fi/hotspot as the laptop and open the
   **"Phones open"** address the server prints, e.g. `http://192.168.1.5:8080`.
3. Register a user, pick Protocol A or B, and chat.
4. Live metrics: open `http://<laptop-ip>:8080/metrics`.

If phones can't open the page: allow Python through the laptop firewall, and
make sure the hotspot does not use "client isolation".

## Folder structure
| Folder | What is inside | Owner |
|---|---|---|
| `server/` | `__main__.py` start-up, `app.py` HTTP + WebSocket, `hub.py` login/routing/ACK/dedup/sync, `session.py` per-client send queue | Member 1 |
| `protocol/` | `messages.py` message types + validation, `json_codec.py` Protocol A, `custom_codec.py` Protocol B | Member 2 |
| `client/codec.js` | Both protocols on the browser side | Member 2 |
| `client/` | Mobile web UI, reconnect, outbox, de-duplication, group UI ([client/README.md](client/README.md)) | Member 3 |
| `db/` | SQLite storage and password hashing | Member 4 |
| `server/groups.py`, `server/metrics.py`, `server/metrics.html` | Group chat on the server, live metrics | Member 4 |
| `tests/` | `test_protocol.py` encapsulation tests, `perf.py` performance evaluation | Members 2 & 4 |
| `docs/` | Design document (PDF) | All |

## Architecture
```
 phone (browser) ──WebSocket, Protocol A or B──┐
 phone (browser) ──WebSocket, Protocol A or B──┴──> aiohttp server :8080
                                                          ▼
              codec (bytes <-> message dict) -> Hub (login, route, ACK, sync)
                                                          ▼
                                 SQLite chat.db (users, messages, groups)
```
- **Link/network layer:** all devices are on one LAN; the server listens on `0.0.0.0` and prints its LAN IP.
- **Transport layer:** TCP for everything (WebSocket runs on top of TCP). One asyncio event loop
  handles all clients at once; each client has its own send queue, so a slow phone never delays others.
- **Closed sockets:** the server pings every client every 4 s and drops it if it stops answering.
  The page also sends a `ping` message every 3 s; a phone that puts the browser in the background
  stops running the page, so if the server hears nothing for 9 s it closes that connection
  (some Android phones keep the socket itself open in the background). The page also closes
  its socket itself when it is hidden. Errors on one socket are caught so they never affect
  other connections.

## Application-layer protocols
Both protocols carry the same message types ([client/README.md](client/README.md) has the full table):
`hello`, `auth_ok`/`auth_error`, `sync_request`/`sync_response`, `chat`, `ack`, `group_create`,
`group_info`, `users`, `error`, `ping`.

**Protocol A: JSON over WebSocket** (`protocol/json_codec.py`, sub-protocol `chat-json`)
- One JSON object per WebSocket message; WebSocket does the framing.
- Special characters are escaped by JSON (`\"`, `\\`, `\n`).

**Protocol B: CHAT/1** (`protocol/custom_codec.py`, sub-protocol `chat-custom`)
```
CHAT/1 chat\r\n
id: k3-9x\r\n
to: omar\r\n
isGroup: 0\r\n
timestamp: 1733400000000\r\n
Content: text\r\n
Length: 2\r\n
\r\n
hi
```
- Start line `CHAT/1 <type>`, then one `field: value` header per field, then `Length` and a blank line.
- Header values are percent-encoded; lists are comma-separated.
- The message text is the body: raw UTF-8, **not escaped**, exactly `Length` bytes.
- `Content: frames` = the body holds more CHAT/1 frames (used by `sync_response`).
- Because each frame states its length, it does not depend on WebSocket to mark where a message ends.

**How they differ**
| | A: JSON | B: CHAT/1 |
|---|---|---|
| Framing | relies on WebSocket | own `Length` header in every frame |
| Special characters | escaped inside the JSON string | body sent raw, never escaped |
| Typing | self-describing (numbers, booleans, arrays) | text headers; both sides know which fields are numbers/lists |
| Readability / tooling | built into every language | needs our own parser (`FrameReader`) |

## Reliability
- **No loss:** the client keeps every message in an outbox until the server ACKs it; the server
  commits the message to SQLite *before* sending the ACK; unACKed messages are resent after reconnect.
- **No duplication:** every message has a unique `id` (database primary key). A resent message is
  ACKed again but not stored or forwarded again; clients also ignore ids they already showed.
- **Instant sync:** the server gives each message an increasing `serverTs`. On every (re)connect the
  client sends `sync_request(since = newest serverTs it has)` and receives everything newer.

## Additional features
**1. Registration and persistent storage** (`db/`)
- Register/log in from the login screen; wrong passwords are rejected.
- Passwords are stored as salted PBKDF2-SHA256 hashes, never in plain text.
- All messages and groups are in `chat.db`, so a second device gets the full history
  and a server restart loses nothing.
- Limits: no password reset; the server uses plain HTTP/WebSocket on the LAN (no TLS).

**2. Group chat** (`server/groups.py`)
- Any user can create a group of 2+ registered users.
- Each group message is stored once; the server sends a copy to every online member, and offline
  members get it through sync.
- Group messages carry `isGroup`, so they never appear in one-to-one chats.
- Limits: members can't be added or removed after creation.

## Metrics and performance
- `/metrics` shows live: active connections (by protocol), online users, messages/s, bytes in/out per
  second, average processing time, totals and duplicates ignored.
- `python -m tests.perf` measures latency per protocol, bytes on the wire, and scalability
  (run it against a separate server: `python -m server --port 8081 --db perf.db`).
- `python -m unittest tests.test_protocol -v` checks encapsulation with Arabic, quotes, braces,
  pipes, backslashes, literal `\n`/`\t` and multi-line text.
