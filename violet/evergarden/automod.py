"""Auto-moderation rules, as plain functions (no Discord objects, so they are fully unit-tested)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

# discord.gg/xyz, discord.io/xyz, discord.me/xyz, discord.li/xyz, discord.com/invite/xyz, discordapp.com/invite/xyz
INVITE_RE = re.compile(r"(discord\.(gg|io|me|li)|discord(app)?\.com/invite)/\S+", re.IGNORECASE)


@dataclass(frozen=True)
class Violation:
    kind: str  # "invite" | "keyword"
    reason: str  # what goes in the mod log
    hit: str = ""


def check_message(content: str, *, anti_invite: bool, keywords: Iterable[str]) -> Violation | None:
    """Return the first rule the message breaks, or None. Invites are checked before keywords."""
    text = content or ""
    if not text.strip():
        return None
    if anti_invite and INVITE_RE.search(text):
        return Violation("invite", "Posted a Discord invite link")
    lowered = text.lower()
    for word in keywords:
        w = (word or "").strip().lower()
        if w and w in lowered:
            return Violation("keyword", f"Used a blocked keyword: `{word}`", hit=word)
    return None
