"""The server-care look: colors, brand, banner, texts. Saved in data/theme.json.

Nothing here needs staff to edit code: `ThemeStore.update()` is what a theme panel calls. Until something is saved,
the defaults come from the environment settings.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any

import discord

from ..config import ServerSettings
from ..store import JsonStore
from .persona import signature

COLOR_KEYS = ("primary", "success", "warning", "danger", "info")

DEFAULT_COLORS = {
    "primary": "#9B7EDE",  # violet: the hair ribbon
    "success": "#4FB99F",  # emerald: the brooch
    "warning": "#E3C27D",  # gold: the hair ornaments
    "danger": "#D96C7B",  # rose
    "info": "#7C9CD6",  # dusk blue
}
DEFAULT_STATUSES = (
    "✉️ Writing letters for those who cannot",
    "💜 Delivering feelings, one letter at a time",
    "🌸 Tending the garden of Evergarden",
    "📮 Auto Memory Doll, at your service",
    "💜 {members} guests in the garden",
    "🪻 Need help? Type /help",
)


@dataclass
class Theme:
    brand_name: str = "Violet Evergarden"
    footer_text: str = "Auto Memory Doll Service"
    banner_url: str = ""
    logo_url: str = ""
    statuses: tuple[str, ...] = DEFAULT_STATUSES
    status_interval_min: int = 5
    colors: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_COLORS))
    welcome_title: str = ""
    welcome_description: str = ""
    welcome_gif_url: str = ""
    welcome_voice: str = ""
    verification_title: str = ""
    verification_description: str = ""
    verification_button_label: str = ""
    verification_button_emoji: str = ""

    @property
    def footer_line(self) -> str:
        return f"{self.brand_name} • {self.footer_text}" if self.footer_text else self.brand_name

    @property
    def signature(self) -> str:
        return signature(self.brand_name)


# ----------------------------------------------------------------------------- validation
_HEX = re.compile(r"^#?[0-9a-fA-F]{6}$")
_CUSTOM_EMOJI = re.compile(r"^<a?:\w{2,32}:\d{17,20}>$")


def is_hex_color(value: str) -> bool:
    return bool(_HEX.match((value or "").strip()))


def normalize_hex(value: str) -> str:
    return "#" + value.strip().lstrip("#").lower()


def is_http_url(value: str) -> bool:
    v = (value or "").strip()
    return bool(re.match(r"^https?://[^\s/$.?#][^\s]*$", v, re.IGNORECASE))


def is_valid_emoji(value: str) -> bool:
    """A custom Discord emoji, or something that is not letters/digits/space (a unicode emoji). Best-effort."""
    v = (value or "").strip()
    if not v or len(v) > 40:
        return False
    if _CUSTOM_EMOJI.match(v):
        return True
    return not any(ch.isalnum() or ch.isspace() for ch in v)


def color_int(hex_color: str) -> int:
    return int(hex_color.strip().lstrip("#"), 16)


# ----------------------------------------------------------------------------- store
def _merge(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Shallow merge, with the nested groups merged one level deep (like Evergarden's mergePatch)."""
    out = {**a, **b}
    for group in ("colors", "welcome", "verification"):
        out[group] = {**(a.get(group) or {}), **(b.get(group) or {})}
    return out


class ThemeStore:
    """Holds the saved patch (camelCase JSON, Evergarden-compatible) and the resulting Theme."""

    def __init__(self, server: ServerSettings, *, default_status_minutes: int = 5, store: JsonStore | None = None) -> None:
        self._server = server
        self._default_minutes = default_status_minutes
        self._store = store or JsonStore("theme.json", dict)
        raw = self._store.read()
        self._saved: dict[str, Any] = raw if isinstance(raw, dict) else {}
        self.current = self._build()

    # ------------------------------------------------------------------ building
    def _defaults(self) -> Theme:
        s = self._server
        return Theme(
            status_interval_min=self._default_minutes,
            welcome_title=s.welcome_title,
            welcome_description=s.welcome_description,
            welcome_gif_url=s.welcome_gif_url,
            welcome_voice=s.welcome_voice,
            verification_title=s.verification_portal_title,
            verification_description=s.verification_portal_desc,
            verification_button_label=s.verification_btn_label,
            verification_button_emoji=s.verification_btn_emoji,
        )

    def _build(self) -> Theme:
        t, p = self._defaults(), self._saved

        def text(key: str, default: str) -> str:
            v = p.get(key)
            return v if isinstance(v, str) else default

        colors = dict(t.colors)
        for k, v in (p.get("colors") or {}).items():
            if k in COLOR_KEYS and isinstance(v, str) and is_hex_color(v):
                colors[k] = normalize_hex(v)

        welcome = p.get("welcome") if isinstance(p.get("welcome"), dict) else {}
        verification = p.get("verification") if isinstance(p.get("verification"), dict) else {}
        statuses = p.get("statuses")
        if not (isinstance(statuses, list) and all(isinstance(x, str) for x in statuses) and statuses):
            statuses = list(t.statuses)
        minutes = p.get("statusIntervalMin")
        return Theme(
            brand_name=text("brandName", t.brand_name),
            footer_text=text("footerText", t.footer_text),
            banner_url=text("bannerUrl", t.banner_url),
            logo_url=text("logoUrl", t.logo_url),
            statuses=tuple(statuses),
            status_interval_min=int(minutes) if isinstance(minutes, int) and not isinstance(minutes, bool) and minutes >= 1 else t.status_interval_min,
            colors=colors,
            welcome_title=str(welcome.get("title", t.welcome_title)),
            welcome_description=str(welcome.get("description", t.welcome_description)),
            welcome_gif_url=str(welcome.get("gifUrl", t.welcome_gif_url)),
            welcome_voice=str(welcome.get("voiceChannel", t.welcome_voice)).strip().lower(),
            verification_title=str(verification.get("title", t.verification_title)),
            verification_description=str(verification.get("description", t.verification_description)),
            verification_button_label=str(verification.get("buttonLabel", t.verification_button_label)),
            verification_button_emoji=str(verification.get("buttonEmoji", t.verification_button_emoji)),
        )

    # ------------------------------------------------------------------ changing
    def update(self, patch: dict[str, Any]) -> None:
        self._saved = _merge(self._saved, copy.deepcopy(patch))
        self._store.write(self._saved)
        self.current = self._build()

    def reset(self) -> None:
        self._saved = {}
        self._store.write({})
        self.current = self._build()

    # ------------------------------------------------------------------ embeds
    def color(self, kind: str = "primary") -> int:
        return color_int(self.current.colors.get(kind, DEFAULT_COLORS["primary"]))

    def embed(self, kind: str = "primary", *, title: str | None = None, description: str | None = None) -> discord.Embed:
        """A base embed with the theme's color and footer. Use it for every server-care message."""
        embed = discord.Embed(title=title, description=description, color=self.color(kind))
        t = self.current
        embed.set_footer(text=t.footer_line, icon_url=t.logo_url) if t.logo_url else embed.set_footer(text=t.footer_line)
        return embed

    def with_banner(self, embed: discord.Embed) -> discord.Embed:
        if self.current.banner_url:
            embed.set_image(url=self.current.banner_url)
        return embed
