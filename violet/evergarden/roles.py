"""Role requests: which roles may be requested, who is waiting, and the safety rules. (Buttons: roles_ui.py)"""
from __future__ import annotations

import time
from typing import Any

from ..store import JsonStore

PENDING_TTL_SECONDS = 72 * 3600

# A role carrying any of these can never be requestable: it would let a member promote themselves.
DANGEROUS_PERMISSIONS = (
    "administrator", "manage_guild", "manage_roles", "manage_channels", "manage_webhooks",
    "manage_messages", "kick_members", "ban_members", "moderate_members", "mention_everyone",
)


def role_problem(role: Any, *, guild_id: int, protected_ids: set[int], bot_top: int) -> str | None:
    """Why this role can't be offered or granted (None = fine). `role` is a discord.Role (or anything alike)."""
    if role.id == guild_id:
        return "that is @everyone"
    if role.managed:
        return "it is managed by an integration"
    if role.id in protected_ids:
        return "it is used by the verification system"
    if any(getattr(role.permissions, name, False) for name in DANGEROUS_PERMISSIONS):
        return "it has moderation/admin permissions"
    if role.position >= bot_top:
        return "it is above my highest role"
    return None


class RoleRequests:
    """data/roles.json — same format Evergarden used, so the saved role list carries over."""

    def __init__(self, fallback_review_channel: int | None = None, *, store: JsonStore | None = None) -> None:
        self._store = store or JsonStore("roles.json", dict)
        raw = self._store.read()
        raw = raw if isinstance(raw, dict) else {}
        self._role_ids: list[str] = [str(x) for x in raw.get("roleIds", []) if str(x).isdigit()]
        self._review: str = str(raw.get("reviewChannelId") or "")
        portal = raw.get("portal")
        self._portal: dict[str, str] | None = portal if isinstance(portal, dict) and portal.get("channelId") and portal.get("messageId") else None
        pending = raw.get("pending")
        self._pending: dict[str, float] = {k: float(v) for k, v in pending.items()} if isinstance(pending, dict) else {}
        self._fallback = fallback_review_channel

    def _save(self) -> None:
        self._store.write({"roleIds": self._role_ids, "reviewChannelId": self._review, "portal": self._portal, "pending": self._pending})

    # ------------------------------------------------------------------ settings
    @property
    def role_ids(self) -> list[int]:
        return [int(x) for x in self._role_ids]

    @property
    def review_channel_id(self) -> int | None:
        return int(self._review) if self._review.isdigit() else self._fallback

    @property
    def portal(self) -> tuple[int, int] | None:
        return (int(self._portal["channelId"]), int(self._portal["messageId"])) if self._portal else None

    @property
    def role_id(self) -> int | None:
        """The one role members may ask for (the first saved one; older files may hold several)."""
        return self.role_ids[0] if self._role_ids else None

    def set_role(self, role_id: int | None) -> None:
        self._role_ids = [str(role_id)] if role_id else []
        self._save()

    def set_role_ids(self, ids: list[int]) -> None:
        self._role_ids = [str(i) for i in ids]
        self._save()

    def set_review_channel(self, channel_id: int) -> None:
        self._review = str(channel_id)
        self._save()

    def set_portal(self, channel_id: int, message_id: int) -> None:
        self._portal = {"channelId": str(channel_id), "messageId": str(message_id)}
        self._save()

    # ------------------------------------------------------------------ pending requests (72 h)
    @staticmethod
    def _key(user_id: int, role_id: int) -> str:
        return f"{user_id}:{role_id}"

    def has_pending(self, user_id: int, role_id: int, *, now: float | None = None) -> bool:
        key = self._key(user_id, role_id)
        at = self._pending.get(key)
        if at is None:
            return False
        if (time.time() if now is None else now) - at > PENDING_TTL_SECONDS:
            del self._pending[key]
            self._save()
            return False
        return True

    def mark_pending(self, user_id: int, role_id: int, *, now: float | None = None) -> None:
        self._pending[self._key(user_id, role_id)] = time.time() if now is None else now
        self._save()

    def clear_pending(self, user_id: int, role_id: int) -> None:
        if self._pending.pop(self._key(user_id, role_id), None) is not None:
            self._save()
