"""Verification cards (the portal, the staff review card and its decision). Buttons and the form live in verification_ui.py."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import discord

from ..config import ServerSettings
from ..utils import truncate
from .ui import format_span, stamp

NEW_ACCOUNT_DAYS = 7


@dataclass(frozen=True)
class Applicant:
    id: int
    name: str
    avatar_url: str
    created_ts: float
    joined_ts: float | None


def account_note(created_ts: float, now: float | None = None) -> str:
    """A short warning for brand-new accounts (staff should look twice), or '' for established ones."""
    import time as _time

    days = ((_time.time() if now is None else now) - created_ts) / 86400
    if days >= NEW_ACCOUNT_DAYS:
        return ""
    if days < 1:
        return "🆕 **created today**"
    return f"🆕 **only {int(days)} day{'s' if int(days) != 1 else ''} old**"


def decision_text(approved: bool, staff_id: int, seconds: float | None, *, now: float | None = None) -> str:
    """The Status line after staff answer: who, when, and how long the member waited."""
    verdict = "✅ **Approved**" if approved else "🚫 **Rejected**"
    wait = f" · answered in {format_span(seconds)}" if seconds is not None and seconds >= 1 else ""
    return f"{verdict} by <@{staff_id}> · {stamp(now)}{wait}"


PENDING_STATUS = "⏳ Waiting for staff"


def portal_embed(theme, *, fallback_icon: str | None) -> discord.Embed:
    t = theme.current
    embed = theme.embed(
        "primary",
        title=t.verification_title,
        description=(
            f"{t.verification_description}\n\n"
            "**How it works**\n"
            "> `1` Press the button below and write your letter\n"
            "> `2` Our staff read it with care\n"
            "> `3` The doors of the server open for you"
        ),
    )
    icon = t.logo_url or fallback_icon
    if icon:
        embed.set_thumbnail(url=icon)
    return theme.with_banner(embed)


def review_embed(theme, server: ServerSettings, who: Applicant, *, reason: str, rules: str, referral: str) -> discord.Embed:
    embed = theme.embed("warning", title="📥  New Verification Application", description=f"<@{who.id}>  •  `{who.name}`  •  `{who.id}`")
    embed.set_thumbnail(url=who.avatar_url)
    note = account_note(who.created_ts)
    embed.add_field(name="📅 Account created", value=stamp(who.created_ts) + (f"\n{note}" if note else ""), inline=True)
    embed.add_field(name="📥 Joined server", value=stamp(who.joined_ts) if who.joined_ts else "—", inline=True)
    embed.add_field(name="\u200b", value="\u200b", inline=True)
    embed.add_field(name=f"💬 {truncate(server.verify_q1_label, 240)}", value=f">>> {truncate(reason, 900)}", inline=False)
    embed.add_field(name=f"📜 {truncate(server.verify_q2_label, 240)}", value=f"`{truncate(rules, 40)}`", inline=True)
    embed.add_field(name=f"🔎 {truncate(server.verify_q3_label, 240)}", value=truncate(referral or "_None provided_", 100), inline=True)
    embed.add_field(name="Status", value=PENDING_STATUS, inline=False)
    embed.timestamp = datetime.now(timezone.utc)  # also lets the decision say how long the member waited
    return embed


def decided_embed(theme, original: discord.Embed, *, approved: bool, staff_id: int, title_ok: str, title_no: str) -> discord.Embed:
    """The same review card, recolored, with its Status line replaced by the decision."""
    embed = discord.Embed.from_dict(original.to_dict())
    embed.color = theme.color("success" if approved else "danger")
    embed.title = title_ok if approved else title_no
    waited = (datetime.now(timezone.utc) - original.timestamp).total_seconds() if original.timestamp else None
    text = decision_text(approved, staff_id, waited)
    for i, field in enumerate(embed.fields):
        if field.name == "Status":
            embed.set_field_at(i, name="Status", value=text, inline=False)
            break
    else:
        embed.add_field(name="Status", value=text, inline=False)
    return embed
