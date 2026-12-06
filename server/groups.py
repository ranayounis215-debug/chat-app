"""
Group chat on the server (Member 4).

Design: a group message is stored ONCE in the database with to = groupId and
isGroup = true. When it arrives, the server sends one copy to every member
who is online; members who are offline get it from sync when they reconnect,
because the sync query includes all groups the user belongs to.
Group messages are tagged isGroup, so clients never mix them with one-to-one chats.
"""
import logging

log = logging.getLogger("groups")


def create_group(hub, session, msg):
    me = session.user
    # Only real users can be members; the creator is always a member.
    members = sorted({m for m in msg["members"] if hub.db.user_exists(m)} | {me})
    if len(members) < 2:
        session.send({"type": "error", "reason": "a group needs at least 2 members"})
        return
    if not hub.db.create_group(msg["groupId"], msg["name"].strip(), members, me):
        session.send({"type": "error", "reason": "group id already exists"})
        return

    info = hub.db.group_info(msg["groupId"])
    for user in members:                      # everyone online learns about the group now
        hub.send_to_user(user, info)
    log.info("group %r created by %s: %s", info["name"], me, ", ".join(members))


def members_if_allowed(hub, group_id, sender):
    """Members of the group, or None if the sender is not one of them."""
    members = hub.db.group_members(group_id)
    return members if sender in members else None
