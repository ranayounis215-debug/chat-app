"""
The heart of the server (Member 1): login, routing, ACKs, de-duplication and
offline sync. It does not know about sockets or byte formats; transports
(app.py) decodes bytes into dicts and call hub.handle().

How the reliability guarantees work
  * No loss:        a chat message is committed to the database BEFORE the ACK
                    is sent. The client keeps it in its outbox until the ACK
                    arrives and resends it after a reconnect.
  * No duplication: the message id is the database primary key. A resent id
                    is ACKed again but not stored or forwarded a second time.
  * Offline sync:   every stored message gets a strictly increasing serverTs.
                    On (re)connect a client sends sync_request(since=newest
                    serverTs it has) and gets everything newer. So a phone that
                    was offline catches up by itself, no refresh needed.
"""
import logging
import time
from collections import defaultdict

from . import groups

log = logging.getLogger("hub")

MAX_USERNAME = 20


def valid_username(name):
    return 0 < len(name) <= MAX_USERNAME and name.isprintable() and name == name.strip()


class Hub:
    def __init__(self, db, metrics):
        self.db = db
        self.metrics = metrics
        self.online = defaultdict(set)        # username -> set of Sessions (one per device)
        self._clock = db.max_server_ts()      # continue after a restart

    # ---------------- connections ----------------

    def attach(self, session):
        self.metrics.connection_opened(session)
        log.info("+ connection %s", session)

    def detach(self, session):
        """Called by the transport when a socket closes for ANY reason."""
        self.metrics.connection_closed(session)
        user = session.user
        if user and session in self.online.get(user, ()):
            self.online[user].discard(session)
            if not self.online[user]:
                del self.online[user]
                self.broadcast_users()        # user is now offline
        log.info("- connection %s (%d open)", session, self.metrics.active_connections())

    def send_to_user(self, user, msg, exclude=None):
        """Deliver to every device the user has online. Offline users get it later via sync."""
        for s in list(self.online.get(user, ())):
            if s is not exclude:
                s.send(msg)

    def broadcast_users(self):
        msg = {"type": "users", "all": self.db.all_usernames(), "online": sorted(self.online)}
        for user in list(self.online):
            self.send_to_user(user, msg)

    def next_server_ts(self):
        """Strictly increasing, so 'since' never skips a message."""
        self._clock = max(self._clock + 1, int(time.time() * 1000))
        return self._clock

    # ---------------- incoming messages ----------------

    def handle(self, session, msg):
        """msg has already been validated by protocol.validate_client_message."""
        mtype = msg["type"]
        if mtype == "ping":
            return                            # only shows the client is alive (see app.py)
        if mtype == "hello":
            self._hello(session, msg)
        elif session.user is None:
            session.send({"type": "error", "reason": "log in first"})
        elif mtype == "sync_request":
            self._sync(session, msg)
        elif mtype == "chat":
            self._chat(session, msg)
        elif mtype == "group_create":
            groups.create_group(self, session, msg)

    def _hello(self, session, msg):
        name, password = msg["from"].strip(), msg["password"]
        if not valid_username(name) or not password:
            session.send({"type": "auth_error", "reason": "Invalid username or password"})
            return
        if msg["mode"] == "register":
            if not self.db.create_user(name, password):
                session.send({"type": "auth_error", "reason": "Username already taken"})
                return
            log.info("new user registered: %s", name)
        elif not self.db.verify_user(name, password):
            session.send({"type": "auth_error", "reason": "Wrong username or password"})
            return

        session.user = name
        self.online[name].add(session)        # several devices may be online at once
        session.send({"type": "auth_ok", "user": name})
        for info in self.db.groups_of(name):  # tell the client which groups it is in
            session.send(info)
        self.broadcast_users()

    def _sync(self, session, msg):
        missed = self.db.messages_since(session.user, msg["since"])
        session.send({"type": "sync_response", "messages": missed})

    def _chat(self, session, msg):
        started = time.perf_counter()
        me = session.user

        # Resend of a message we already stored -> ACK again, store/forward nothing.
        existing = self.db.get_message(msg["id"])
        if existing:
            session.send({"type": "ack", "id": msg["id"], "serverTs": existing["serverTs"]})
            self.metrics.duplicate_ignored()
            return

        if msg["isGroup"]:
            recipients = groups.members_if_allowed(self, msg["to"], me)
            if recipients is None:
                session.send({"type": "error", "id": msg["id"], "reason": "not a member of this group"})
                return
        else:
            if not self.db.user_exists(msg["to"]):
                session.send({"type": "error", "id": msg["id"], "reason": "unknown user"})
                return
            recipients = [me, msg["to"]]

        # "from" is taken from the logged-in session, never trusted from the client.
        stored = self.db.save_message(msg["id"], me, msg["to"], msg["isGroup"],
                                      msg["timestamp"], msg["body"], self.next_server_ts())
        session.send({"type": "ack", "id": stored["id"], "serverTs": stored["serverTs"]})

        # Forward to every device of every recipient (incl. my other devices), except this one.
        for user in set(recipients):
            self.send_to_user(user, stored, exclude=session)
        self.metrics.message_routed((time.perf_counter() - started) * 1000)
