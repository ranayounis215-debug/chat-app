/*
 * Web client for the CSEN 503 Real-Time Messaging System (member 3).
 *
 * My responsibilities in this file:
 *   1. UI          - conversation list, separate chat log per person/group
 *   2. Reconnect   - auto-reconnect with exponential backoff + sync of missed messages
 *   3. Reliability - offline outbox (no loss) + seen-ID set (no duplicates)
 *   4. Group chat  - create groups, show sender names inside groups
 *   5. Login       - log in / register with a password before chatting
 *
 * The client talks to the server over ONE WebSocket. The messages can be
 * encoded with either application-layer protocol (chosen on the login screen):
 * JSON (Protocol A) or CHAT/1 (Protocol B). Encoding lives in codec.js.
 * The message types are documented in client/README.md.
 */
"use strict";

// =====================================================================
// Config
// =====================================================================

// The server also serves this page, so the WebSocket lives on the same host:port.
const WS_URL = `ws://${location.host}`;
const PING_EVERY_MS = 3000;                 // keep-alive interval (server drops us after ~9 s of silence)
const RETRY_MIN = 1000;   // first reconnect attempt after 1 s
const RETRY_MAX = 3000;   // never wait more than 3 s between attempts (the server is on our LAN)

// =====================================================================
// State (everything the client knows lives here)
// =====================================================================

const state = {
  me: null,             // my username
  password: null,       // kept in memory only, re-sent on every reconnect
  authMode: "login",    // "register" only for the very first connect
  loggedIn: false,      // true once the server accepted the password
  codec: Codecs.json,   // Protocol A or B (see codec.js)
  ws: null,             // current WebSocket
  retryDelay: RETRY_MIN,
  retryTimer: null,
  conversations: {},    // key -> { key, title, isGroup, target, members, messages[], unread }
  activeKey: null,      // which conversation is open
  seenIds: new Set(),   // IDs of messages already shown -> prevents duplicates
  outbox: [],           // messages sent but not ACKed yet -> resent after reconnect
  lastServerTs: 0,      // newest server timestamp received -> "give me everything after this"
  allUsers: [],         // every user the server knows
  onlineUsers: [],      // users connected right now
};

const $ = (id) => document.getElementById(id);

// =====================================================================
// Helpers
// =====================================================================

// crypto.randomUUID() only works on https or localhost. Phones open the page
// via http://<laptop-ip>, so we make our own unique-enough ID instead.
function makeId() {
  return Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
}

function formatTime(ms) {
  return new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

// Save state in the browser so a page reload does not lose the chat or the outbox.
// Wrapped in try/catch because storage can be unavailable (e.g. private mode).
function save() {
  try {
    localStorage.setItem("chat:" + state.me, JSON.stringify({
      conversations: state.conversations,
      outbox: state.outbox,
      lastServerTs: state.lastServerTs,
    }));
  } catch (e) { /* app still works in memory */ }
}

function load() {
  try {
    const data = JSON.parse(localStorage.getItem("chat:" + state.me) || "null");
    if (!data) return;
    state.conversations = data.conversations || {};
    state.outbox = data.outbox || [];
    state.lastServerTs = data.lastServerTs || 0;
    for (const conv of Object.values(state.conversations)) {
      for (const m of conv.messages) state.seenIds.add(m.id);
    }
  } catch (e) { /* ignore corrupted storage */ }
}

// =====================================================================
// Connection + reconnect behaviour
// =====================================================================

function connect() {
  clearTimeout(state.retryTimer);
  if (document.hidden) return;                       // reconnect when the page is shown again
  // Don't open a second socket if one is already open/opening.
  if (state.ws && state.ws.readyState <= WebSocket.OPEN) return;

  setStatus("connecting");
  // The sub-protocol tells the server which encoding this connection uses.
  const ws = new WebSocket(WS_URL, [state.codec.subprotocol]);
  state.ws = ws;

  ws.onopen = () => {
    state.retryDelay = RETRY_MIN;   // connection worked -> reset the backoff
    setStatus("online");
    // Order matters: 1) say who I am  2) ask for missed messages  3) resend my unsent ones
    send({ type: "hello", from: state.me, password: state.password, mode: state.authMode });
    send({ type: "sync_request", from: state.me, since: state.lastServerTs });
    flushOutbox();
  };

  ws.onmessage = (event) => {
    let messages;
    try { messages = state.codec.decode(event.data); } catch { return; } // ignore malformed frames
    messages.forEach(handleServerMessage);
  };

  ws.onclose = () => {
    if (state.ws !== ws) return;    // an old socket closing; ignore
    setStatus("offline");
    scheduleReconnect();
  };

  ws.onerror = () => ws.close();    // onclose takes care of retrying
}

// Exponential backoff: 1s, 2s, 4s, 8s, 10s, 10s ... so we don't spam the server.
function scheduleReconnect() {
  clearTimeout(state.retryTimer);
  state.retryTimer = setTimeout(connect, state.retryDelay);
  state.retryDelay = Math.min(state.retryDelay * 2, RETRY_MAX);
}

// Phones drop Wi-Fi and pause background tabs, so reconnect immediately when:
// When the network comes back after airplane mode, the old socket may still
// look "open" even though it is dead, so we always replace it with a fresh one.
window.addEventListener("online", () => {            // the network comes back
  if (!state.me) return;
  state.retryDelay = RETRY_MIN;
  const old = state.ws;
  state.ws = null;                                    // its onclose will now be ignored
  if (old) old.close();
  connect();
});
// When the phone hides the page (app switched, screen locked, tab closed) we close
// the socket ourselves. Otherwise the phone may keep it half-alive for minutes and
// the server would still count us as connected. Nothing is lost: messages sent to
// us meanwhile are stored on the server and arrive via sync when we come back.
function dropConnection() {
  const old = state.ws;
  state.ws = null;                                    // its onclose will now be ignored
  clearTimeout(state.retryTimer);
  if (old) old.close();
  setStatus("offline");
}

document.addEventListener("visibilitychange", () => {
  if (!state.me) return;
  if (document.hidden) {
    dropConnection();                                 // user left the page
  } else {
    state.retryDelay = RETRY_MIN;
    connect();                                        // user came back: reconnect + sync
  }
});
window.addEventListener("pagehide", () => { if (state.me) dropConnection(); });

// Keep-alive: tell the server "I'm still here" every 3 seconds. When the phone
// puts the browser in the background it stops running this timer, the server
// hears nothing for ~9 s and closes the connection (see server/app.py).
setInterval(() => { if (state.me) send({ type: "ping" }); }, PING_EVERY_MS);

// Returns false if we are offline (the caller keeps the message in the outbox).
function send(obj) {
  if (state.ws && state.ws.readyState === WebSocket.OPEN) {
    state.ws.send(state.codec.encode(obj));
    return true;
  }
  return false;
}

// Resend everything the server has not ACKed yet. If the server already got
// a message (only the ACK was lost), it recognises the ID and does not store it twice.
function flushOutbox() {
  for (const m of state.outbox) send(m);
}

// =====================================================================
// Incoming messages from the server
// =====================================================================

function handleServerMessage(msg) {
  switch (msg.type) {
    case "auth_ok":       onLoggedIn(); break;
    case "auth_error":    onAuthError(msg.reason); break;
    case "chat":          receiveChat(msg); break;
    case "ack":           markSent(msg.id); break;
    case "sync_response": (msg.messages || []).forEach(receiveChat); break;
    case "group_info":    addGroup(msg); break;
    case "users":
      state.allUsers = msg.all || [];
      state.onlineUsers = msg.online || [];
      renderSidebar();
      break;
    case "error":         console.warn("Server error:", msg.reason); break;
  }
}

// Password accepted: show the chat screen (first time) and use "login" for reconnects.
function onLoggedIn() {
  state.authMode = "login";
  if (state.loggedIn) return;
  state.loggedIn = true;
  $("login-error").textContent = "";
  $("login-screen").classList.add("hidden");
  $("app-screen").classList.remove("hidden");
  renderSidebar();
}

// Wrong password / name taken: stop reconnecting and go back to the login screen.
function onAuthError(reason) {
  const ws = state.ws;
  state.ws = null;
  clearTimeout(state.retryTimer);
  if (ws) ws.close();
  Object.assign(state, {
    me: null, password: null, loggedIn: false, conversations: {}, activeKey: null,
    seenIds: new Set(), outbox: [], lastServerTs: 0, allUsers: [], onlineUsers: [],
  });
  $("app-screen").classList.add("hidden");
  $("login-screen").classList.remove("hidden");
  $("login-error").textContent = reason || "Login failed";
  setStatus("offline");
}

// Which conversation does a message belong to?
//  - group message  -> "group:<groupId>"
//  - direct message -> the OTHER person's name
function conversationKeyFor(msg) {
  if (msg.isGroup) return "group:" + msg.to;
  return msg.from === state.me ? msg.to : msg.from;
}

function getConversation(key, defaults) {
  if (!state.conversations[key]) {
    state.conversations[key] = { key, messages: [], unread: 0, ...defaults };
  }
  return state.conversations[key];
}

function receiveChat(msg) {
  if (msg.serverTs) state.lastServerTs = Math.max(state.lastServerTs, msg.serverTs);

  // Duplicate check: if we've shown this ID before, don't show it again.
  // (This happens when sync returns my own messages, or after a resend.)
  if (state.seenIds.has(msg.id)) {
    markSent(msg.id);
    save();
    return;
  }
  state.seenIds.add(msg.id);

  const key = conversationKeyFor(msg);
  const conv = msg.isGroup
    ? getConversation(key, { isGroup: true, target: msg.to, title: "Group" })
    : getConversation(key, { isGroup: false, target: key, title: key });

  conv.messages.push({ ...msg, status: "sent" });
  conv.messages.sort((a, b) => a.timestamp - b.timestamp); // synced messages may arrive out of order
  if (key !== state.activeKey) conv.unread++;

  save();
  renderSidebar();
  if (key === state.activeKey) renderMessages();
}

// Server confirmed it stored my message -> remove from outbox, show a tick.
function markSent(id) {
  state.outbox = state.outbox.filter((m) => m.id !== id);
  for (const conv of Object.values(state.conversations)) {
    const m = conv.messages.find((x) => x.id === id);
    if (m && m.status !== "sent") {
      m.status = "sent";
      if (conv.key === state.activeKey) renderMessages();
      break;
    }
  }
  save();
}

function addGroup(g) {
  const conv = getConversation("group:" + g.groupId, {});
  conv.isGroup = true;
  conv.target = g.groupId;
  conv.title = g.name;
  conv.members = g.members;
  save();
  renderSidebar();
  if (conv.key === state.activeKey) renderHeader();
}

// =====================================================================
// Outgoing messages
// =====================================================================

function sendChat(text) {
  const conv = state.conversations[state.activeKey];
  const msg = {
    type: "chat",
    id: makeId(),           // unique ID -> lets the server and clients detect duplicates
    from: state.me,
    to: conv.target,        // username, or groupId if isGroup
    isGroup: !!conv.isGroup,
    timestamp: Date.now(),
    body: text,
  };

  state.seenIds.add(msg.id);
  state.outbox.push(msg);                          // stays here until ACKed
  conv.messages.push({ ...msg, status: "pending" });
  save();
  renderMessages();
  if (!send(msg)) {                                // offline: flushOutbox() sends it after reconnecting
    state.retryDelay = RETRY_MIN;                  // ...and try to reconnect right now, not after the backoff
    connect();
  }
}

function createGroup(name, members) {
  send({
    type: "group_create",
    groupId: makeId(),
    name,
    members: [...members, state.me],
  });
}

// =====================================================================
// Rendering (UI)
// =====================================================================

function setStatus(s) {
  const el = $("status");
  el.textContent = s;
  el.className = "status " + s;
}

// One row in the conversation list.
function convItem(key, title, subtitle, unread, online) {
  const li = document.createElement("li");
  li.className = "conv" + (key === state.activeKey ? " active" : "");

  if (online !== undefined) {
    const dot = document.createElement("span");
    dot.className = "dot" + (online ? " on" : "");
    li.appendChild(dot);
  }

  const text = document.createElement("div");
  text.className = "text";
  const name = document.createElement("div");
  name.className = "name";
  name.textContent = title;           // textContent (not innerHTML) -> safe from HTML injection
  const sub = document.createElement("div");
  sub.className = "hint";
  sub.textContent = subtitle;
  text.append(name, sub);
  li.appendChild(text);

  if (unread) {
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.textContent = unread;
    li.appendChild(badge);
  }

  li.onclick = () => openConversation(key);
  return li;
}

function renderSidebar() {
  $("me-label").textContent = state.me;

  const groups = Object.values(state.conversations).filter((c) => c.isGroup);
  $("group-list").replaceChildren(...groups.map((c) =>
    convItem(c.key, c.title, (c.members ? c.members.length : "?") + " members", c.unread)));

  // People = everyone the server knows + anyone we already chatted with (minus me)
  const names = new Set(state.allUsers);
  Object.values(state.conversations).filter((c) => !c.isGroup).forEach((c) => names.add(c.key));
  names.delete(state.me);

  $("user-list").replaceChildren(...[...names].sort().map((n) => {
    const isOnline = state.onlineUsers.includes(n);
    const conv = state.conversations[n];
    return convItem(n, n, isOnline ? "online" : "offline", conv ? conv.unread : 0, isOnline);
  }));
}

function renderHeader() {
  const conv = state.conversations[state.activeKey];
  if (!conv) return;
  $("chat-title").textContent = conv.title;
  $("chat-subtitle").textContent = conv.isGroup
    ? (conv.members || []).join(", ")
    : (state.onlineUsers.includes(conv.key) ? "online" : "offline");
}

function renderMessages() {
  const conv = state.conversations[state.activeKey];
  if (!conv) return;

  const list = $("messages");
  list.replaceChildren(...conv.messages.map((m) => {
    const mine = m.from === state.me;
    const li = document.createElement("li");
    li.className = "msg " + (mine ? "mine" : "theirs");

    if (conv.isGroup && !mine) {        // in groups, show who sent it
      const sender = document.createElement("div");
      sender.className = "sender";
      sender.textContent = m.from;
      li.appendChild(sender);
    }

    const body = document.createElement("div");
    body.textContent = m.body;
    const meta = document.createElement("div");
    meta.className = "meta";
    // pending = still in outbox (clock icon), sent = ACKed by server (tick)
    meta.textContent = formatTime(m.timestamp) + (mine ? (m.status === "sent" ? " ✓" : " 🕓") : "");
    li.append(body, meta);
    return li;
  }));
  list.scrollTop = list.scrollHeight;   // keep newest message in view
}

function openConversation(key) {
  const conv = getConversation(key, { isGroup: false, target: key, title: key });
  conv.unread = 0;
  state.activeKey = key;
  document.body.classList.add("chat-open");   // phones: switch from list to chat
  $("message-input").disabled = false;
  $("send-btn").disabled = false;
  renderHeader();
  renderMessages();
  renderSidebar();
  save();
  $("message-input").focus();
}

// =====================================================================
// Event listeners (buttons and forms)
// =====================================================================

$("login-form").onsubmit = (e) => {
  e.preventDefault();
  const name = $("username-input").value.trim();
  const password = $("password-input").value;
  if (!name || !password) return;
  state.me = name;
  state.password = password;
  state.authMode = e.submitter && e.submitter.value === "register" ? "register" : "login";
  state.codec = $("protocol-select").value === "custom" ? Codecs.custom : Codecs.json;
  $("login-error").textContent = "Connecting…";
  try {
    localStorage.setItem("chat:lastUser", name);
    localStorage.setItem("chat:protocol", $("protocol-select").value);
  } catch (err) {}
  load();
  connect();   // the chat screen appears when the server answers auth_ok
};

$("send-form").onsubmit = (e) => {
  e.preventDefault();
  const text = $("message-input").value;
  // Send the text exactly as typed (no trimming), but ignore messages that are only spaces.
  if (!text.trim() || !state.activeKey) return;
  sendChat(text);
  $("message-input").value = "";
};

// Enter sends, Shift+Enter starts a new line.
$("message-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    $("send-form").requestSubmit();
  }
});

$("back-btn").onclick = () => {
  document.body.classList.remove("chat-open");
  state.activeKey = null;
  renderSidebar();
};

$("new-group-btn").onclick = () => {
  const others = state.allUsers.filter((u) => u !== state.me);
  $("group-members").replaceChildren(...others.map((u) => {
    const label = document.createElement("label");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.value = u;
    box.style.width = "auto";
    label.append(box, document.createTextNode(u));
    return label;
  }));
  $("group-name-input").value = "";
  $("group-dialog").classList.remove("hidden");
};

$("group-cancel").onclick = () => $("group-dialog").classList.add("hidden");

$("group-form").onsubmit = (e) => {
  e.preventDefault();
  const name = $("group-name-input").value.trim();
  const members = [...$("group-members").querySelectorAll("input:checked")].map((b) => b.value);
  if (!name || members.length === 0) {
    alert("Give the group a name and pick at least one member.");
    return;
  }
  createGroup(name, members);
  $("group-dialog").classList.add("hidden");
};

// Pre-fill the last username used on this device
try {
  $("username-input").value = localStorage.getItem("chat:lastUser") || "";
  $("protocol-select").value = localStorage.getItem("chat:protocol") || "json";
} catch (e) {}
