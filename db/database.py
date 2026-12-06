"""
SQLite database (Member 4).

Everything that must survive a server restart lives here: users, every
accepted chat message, and groups. SQLite is a single file (chat.db), so
nothing needs to be installed.

Key decisions
  * A message is written (committed) BEFORE the server sends its ACK, so an
    ACKed message is never lost, even if the server process is restarted.
  * messages.id is the PRIMARY KEY: the same message can never be stored twice
    (this is how the server ignores resends -> no duplication).
  * server_ts is a strictly increasing number given by the server. Clients ask
    "give me everything with server_ts > X" to catch up after being offline.
  * A group message is stored ONCE; who receives it is decided by the
    group_members table.
"""
import sqlite3
import time

from .passwords import hash_password, check_password

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username   TEXT PRIMARY KEY,
    salt       TEXT NOT NULL,
    pw_hash    TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id         TEXT PRIMARY KEY,          -- chosen by the sender, unique
    from_user  TEXT NOT NULL,
    to_target  TEXT NOT NULL,             -- a username, or a group id
    is_group   INTEGER NOT NULL,
    timestamp  INTEGER NOT NULL,          -- sender's clock (for display order)
    body       TEXT NOT NULL,
    server_ts  INTEGER NOT NULL UNIQUE    -- server's clock (for syncing)
);
CREATE INDEX IF NOT EXISTS idx_messages_server_ts ON messages(server_ts);
CREATE TABLE IF NOT EXISTS groups (
    group_id   TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS group_members (
    group_id   TEXT NOT NULL,
    username   TEXT NOT NULL,
    PRIMARY KEY (group_id, username)
);
"""


def _row_to_chat(row):
    """Database row -> the chat message dict that is sent to clients."""
    return {
        "type": "chat",
        "id": row["id"],
        "from": row["from_user"],
        "to": row["to_target"],
        "isGroup": bool(row["is_group"]),
        "timestamp": row["timestamp"],
        "body": row["body"],
        "serverTs": row["server_ts"],
    }


class Database:
    def __init__(self, path="chat.db"):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")     # safe + fast writes
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ---------------- users ----------------

    def create_user(self, username, password):
        """Returns False if the username is taken."""
        salt, pw_hash = hash_password(password)
        try:
            with self.conn:
                self.conn.execute(
                    "INSERT INTO users VALUES (?, ?, ?, ?)",
                    (username, salt, pw_hash, int(time.time() * 1000)))
            return True
        except sqlite3.IntegrityError:
            return False

    def verify_user(self, username, password):
        row = self.conn.execute(
            "SELECT salt, pw_hash FROM users WHERE username = ?", (username,)).fetchone()
        return row is not None and check_password(password, row["salt"], row["pw_hash"])

    def user_exists(self, username):
        return self.conn.execute(
            "SELECT 1 FROM users WHERE username = ?", (username,)).fetchone() is not None

    def all_usernames(self):
        return [r["username"] for r in self.conn.execute("SELECT username FROM users ORDER BY username")]

    # ---------------- messages ----------------

    def get_message(self, msg_id):
        row = self.conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
        return _row_to_chat(row) if row else None

    def save_message(self, msg_id, from_user, to, is_group, timestamp, body, server_ts):
        """Store a chat message and commit it. Returns the stored chat dict."""
        with self.conn:
            self.conn.execute(
                "INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?)",
                (msg_id, from_user, to, int(is_group), timestamp, body, server_ts))
        return self.get_message(msg_id)

    def messages_since(self, username, since):
        """Every message this user should have (direct + their groups) newer than `since`."""
        rows = self.conn.execute(
            """SELECT * FROM messages
               WHERE server_ts > ?
                 AND (   (is_group = 0 AND (from_user = ? OR to_target = ?))
                      OR (is_group = 1 AND to_target IN
                            (SELECT group_id FROM group_members WHERE username = ?)))
               ORDER BY server_ts""",
            (since, username, username, username))
        return [_row_to_chat(r) for r in rows]

    def max_server_ts(self):
        return self.conn.execute("SELECT COALESCE(MAX(server_ts), 0) FROM messages").fetchone()[0]

    def message_count(self):
        return self.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]

    # ---------------- groups ----------------

    def create_group(self, group_id, name, members, created_by):
        """Returns False if a group with this id already exists."""
        try:
            with self.conn:
                self.conn.execute("INSERT INTO groups VALUES (?, ?, ?, ?)",
                                  (group_id, name, created_by, int(time.time() * 1000)))
                self.conn.executemany("INSERT OR IGNORE INTO group_members VALUES (?, ?)",
                                      [(group_id, m) for m in members])
            return True
        except sqlite3.IntegrityError:
            return False

    def group_members(self, group_id):
        return [r["username"] for r in self.conn.execute(
            "SELECT username FROM group_members WHERE group_id = ? ORDER BY username", (group_id,))]

    def group_info(self, group_id):
        row = self.conn.execute("SELECT * FROM groups WHERE group_id = ?", (group_id,)).fetchone()
        if not row:
            return None
        return {"type": "group_info", "groupId": row["group_id"], "name": row["name"],
                "members": self.group_members(group_id)}

    def groups_of(self, username):
        rows = self.conn.execute(
            "SELECT group_id FROM group_members WHERE username = ?", (username,))
        return [self.group_info(r["group_id"]) for r in rows]
