"""The welcome card posted the moment someone joins."""
from __future__ import annotations

import discord

from ..config import ServerSettings
from .ui import fill


def welcome_voice_channel(server: ServerSettings, theme_choice: str = "") -> int | None:
    """Which voice room the welcome card points at, or None for no voice line.

    The theme (edited with /theme) wins over the .env setting. 'off' hides the line, a channel ID chooses another room,
    and anything else falls back to the bot's own 24/7 room.
    """
    choice = (theme_choice or server.welcome_voice or "").strip().lower()
    if choice == "off":
        return None
    return int(choice) if choice.isdigit() else server.voice_channel_id


PLAIN_WELCOME = "Welcome to {server}, {user}. We are so glad you found us."


def build_welcome_embed(theme, server: ServerSettings, *, mention: str, display_name: str, avatar_url: str, guild_name: str, member_count: int) -> discord.Embed:
    """Template placeholders (editable in the theme): {user} {server} {members} {verify}.

    The card only talks about things that exist: no verification channel set = no letter-of-introduction line,
    no voice channel set = no voice line.
    """
    t = theme.current
    template = t.welcome_description
    if not server.verification_channel_id and template == ServerSettings().welcome_description:
        template = PLAIN_WELCOME  # the stock text points at a verification channel that does not exist here
    verify = f"<#{server.verification_channel_id}>" if server.verification_channel_id else "the verification channel"
    values = {"user": mention, "server": guild_name, "members": str(member_count), "verify": verify}
    intro = fill(template, values)
    body = intro if "{user}" in template else f"Hey {mention}, {intro[:1].lower()}{intro[1:]}"

    lines = []
    if server.verification_channel_id:
        lines.append(f"> 📮 Write your letter of introduction in {verify}")
    voice = welcome_voice_channel(server, t.welcome_voice)
    if voice:
        lines.append(f"> 🔊 Visit <#{voice}> once the doors open")
    lines.append("> 🌸 Be kind — every word is a letter someone will read")

    embed = theme.embed("primary", title=fill(t.welcome_title, values), description=f"{body}\n\n" + "\n".join(lines) + t.signature)
    embed.set_author(name=display_name, icon_url=avatar_url)
    embed.set_thumbnail(url=avatar_url)
    image = t.welcome_gif_url or t.banner_url
    if image:
        embed.set_image(url=image)
    if server.welcome_show_member_count:
        embed.set_footer(text=f"{t.brand_name} • Guest #{member_count}")
    return embed
