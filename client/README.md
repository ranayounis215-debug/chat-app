# Web Client (Member 3)

A mobile-friendly web chat client. It connects to the Python server over a WebSocket and speaks either Protocol A (JSON) or Protocol B (CHAT/1).

## Files
| File | What it does |
|---|---|
| `index.html` | Page layout: login, conversation list, chat view, new-group dialog |
| `style.css` | Mobile-first styling (list *or* chat on phones, both side by side on laptops) |
| `app.js` | All the logic: login, connection, reconnect, outbox, de-duplication, rendering |
| `codec.js` | Encodes/decodes messages in Protocol A (JSON) or Protocol B (CHAT/1) |

## Message types (same in both protocols)
| `type` | Direction | Fields | Meaning |
|---|---|---|---|
| `hello` | client → server | `from`, `password`, `mode` | Log in (`mode: "login"`) or create the account (`"register"`). Sent on every connect |
| `auth_ok` / `auth_error` | server → client | `reason` (error only) | Password accepted / rejected |
| `ping` | client → server | none | "I'm still here", every 3 s. The server drops a client that is silent for 9 s |
| `sync_request` | client → server | `from`, `since` | "Send me everything after `since`" |
| `sync_response` | server → client | `messages[]` | Messages missed while offline |
| `chat` | both ways | `id`, `from`, `to`, `isGroup`, `timestamp`, `body` (+ `serverTs` from server) | A chat message. `to` is a username or a groupId |
| `ack` | server → client | `id`, `serverTs` | "I stored your message" |
| `group_create` | client → server | `groupId`, `name`, `members[]` | Create a group |
| `group_info` | server → client | `groupId`, `name`, `members[]` | Group details |
| `users` | server → client | `all[]`, `online[]` | Known users and who is online |

## Design decisions
- **Protocol choice:** the login screen offers Protocol A or B. The client asks for the WebSocket sub-protocol `chat-json` or `chat-custom`, and every message is encoded with the matching codec in `codec.js`. Phones on different protocols can chat with each other.
- **Login:** the password is kept in memory only (not in `localStorage`) and re-sent in `hello` on every reconnect.
- **No message loss:** every sent message goes into an **outbox** and stays there until the server sends an `ack`. Anything still in the outbox is resent on reconnect.
- **No duplication:** every message has a unique `id`. The client keeps a set of IDs it has already shown and ignores repeats. The server does the same, so a resend is never stored twice.
- **Reconnect:** when the socket closes, the client retries with **exponential backoff** (1 s, 2 s, 4 s … up to 10 s). It also reconnects immediately when the phone's network comes back (replacing the old socket, which may look open but be dead after airplane mode) or when the user returns to the tab.
- **Instant sync:** on every connect the client sends `sync_request` with the newest `serverTs` it has. The server replies with everything newer, so no manual refresh is needed.
- **Persistence:** chats and the outbox are saved in `localStorage`, so reloading the page loses nothing.
- **Leaving the page:** when the page is hidden (home button, app switch, screen lock, tab closed) the client closes its socket at once and reconnects + syncs when shown again. The `ping` every 3 s covers phones that keep a background socket open anyway.
- **Multi-line messages:** the message box is a textarea (Enter sends, Shift+Enter = new line) and text is sent exactly as typed.
- **Safety:** message text is inserted with `textContent`, not `innerHTML`, so a message can't inject HTML or scripts.

## Running
The client is served by the Python server (see the main README): run `python -m server`
and open the printed `http://<laptop-ip>:8080` address on each phone (same Wi-Fi).
