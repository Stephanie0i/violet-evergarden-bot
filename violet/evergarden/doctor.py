"""/setup-check: turns facts about the server into a plain list of OK / warning / problem lines.

The functions take simple objects (anything with the right attributes), so they are unit-tested without Discord.
"""
from __future__ import annotations

from dataclasses import dataclass

OK, WARN, FAIL, OFF = "ok", "warn", "fail", "off"
ICON = {OK: "✅", WARN: "⚠️", FAIL: "❌", OFF: "➖"}


@dataclass(frozen=True)
class Check:
    area: str
    status: str
    text: str

    @property
    def line(self) -> str:
        return f"{ICON[self.status]} **{self.area}** — {self.text}"


def check_channel(area: str, channel_id: int | None, channel, perms, *, needs: tuple[str, ...] = ("view_channel", "send_messages", "embed_links")) -> Check:
    """channel: the resolved channel or None. perms: my permissions there (or None)."""
    if not channel_id:
        return Check(area, OFF, "not set (that feature is off)")
    if channel is None:
        return Check(area, FAIL, f"channel `{channel_id}` was not found, or I cannot see it")
    missing = [p.replace("_", " ") for p in needs if not getattr(perms, p, False)]
    if missing:
        return Check(area, FAIL, f"<#{channel_id}>: I am missing **{', '.join(missing)}** there")
    return Check(area, OK, f"<#{channel_id}>")


def check_role(area: str, role_id: int | None, role, bot_top: int, *, can_manage_roles: bool) -> Check:
    if not role_id:
        return Check(area, OFF, "not set (that feature is off)")
    if role is None:
        return Check(area, FAIL, f"role `{role_id}` does not exist in this server")
    if getattr(role, "managed", False):
        return Check(area, FAIL, f"<@&{role_id}> is managed by an integration: I can never give it")
    if not can_manage_roles:
        return Check(area, FAIL, f"<@&{role_id}>: I lack the **Manage Roles** permission")
    if role.position >= bot_top:
        return Check(area, FAIL, f"<@&{role_id}> is **above or equal to my highest role**: drag my role higher in Server Settings → Roles")
    return Check(area, OK, f"<@&{role_id}>")


def check_permissions(perms, wanted: dict[str, str]) -> list[Check]:
    """wanted: {permission_name: what it is for}. One line per missing permission, one OK line when all are present."""
    missing = [(p, why) for p, why in wanted.items() if not getattr(perms, p, False)]
    if not missing:
        return [Check("Permissions", OK, "I have everything the staff tools need")]
    return [Check("Permissions", WARN, f"missing **{p.replace('_', ' ')}** ({why})") for p, why in missing]


def summary(checks: list[Check]) -> tuple[str, str]:
    """(theme color kind, one-line verdict)."""
    fails = sum(1 for c in checks if c.status == FAIL)
    warns = sum(1 for c in checks if c.status == WARN)
    if fails:
        return "danger", f"**{fails} problem(s)** need fixing" + (f" and {warns} warning(s)" if warns else "") + "."
    if warns:
        return "warning", f"Working, with **{warns} warning(s)**."
    return "success", "Everything that is switched on looks healthy."
