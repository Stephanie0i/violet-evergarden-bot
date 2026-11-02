"""/theme — the Theme Studio: change colors, banner, logo, texts and status messages without touching any file."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord

from ..utils import truncate
from .theme import COLOR_KEYS, is_hex_color, is_http_url, is_valid_emoji, normalize_hex
from .welcome import build_welcome_embed

if TYPE_CHECKING:
    from ..bot import VioletBot

log = logging.getLogger("violet.theme")
Notice = tuple[str, str]  # (color kind, text)


async def _log(bot: "VioletBot", user_id: int, what: str) -> None:
    await bot.modlog.log("THEME_UPDATED", moderator=f"<@{user_id}>", target="Bot theme", reason=what)


def _text(label: str, value: str, *, max_length: int, paragraph: bool = False, required: bool = True, placeholder: str = "") -> discord.ui.TextInput:
    return discord.ui.TextInput(
        label=label[:45], default=(value or "")[:max_length] or None, max_length=max_length, required=required,
        style=discord.TextStyle.paragraph if paragraph else discord.TextStyle.short, placeholder=placeholder[:100] or None,
    )


class ThemeView(discord.ui.View):
    def __init__(self, bot: "VioletBot", owner_id: int, *, notice: Notice | None = None, confirm_reset: bool = False) -> None:
        super().__init__(timeout=840)
        self.bot, self.owner_id, self.notice, self.confirm_reset = bot, owner_id, notice, confirm_reset
        if confirm_reset:
            self._add("Yes, reset everything", "♻️", discord.ButtonStyle.danger, 0, self._reset_yes)
            self._add("Cancel", "✖️", discord.ButtonStyle.secondary, 0, self._reset_no)
            return
        self._add("Colors", "🎨", discord.ButtonStyle.primary, 0, lambda i: i.response.send_modal(ColorsModal(self)))
        self._add("Images", "🖼️", discord.ButtonStyle.primary, 0, lambda i: i.response.send_modal(ImagesModal(self)))
        self._add("Branding & welcome", "🏷️", discord.ButtonStyle.primary, 0, lambda i: i.response.send_modal(BrandingModal(self)))
        self._add("Verification portal", "🛡️", discord.ButtonStyle.primary, 0, lambda i: i.response.send_modal(PortalModal(self)))
        self._add("Status messages", "🔁", discord.ButtonStyle.primary, 1, lambda i: i.response.send_modal(StatusModal(self)))
        self._add("Preview", "👁️", discord.ButtonStyle.secondary, 1, self._preview)
        self._add("Reset to default", "♻️", discord.ButtonStyle.secondary, 1, self._reset)

    def _add(self, label: str, emoji: str, style: discord.ButtonStyle, row: int, handler) -> None:
        button = discord.ui.Button(label=label, emoji=emoji, style=style, row=row)
        button.callback = handler
        self.add_item(button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id and interaction.permissions.manage_guild:
            return True
        embed = self.bot.theme.embed("danger", description="❌ You need the **Manage Server** permission to edit the theme.")
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return False

    # ------------------------------------------------------------------ rendering
    def embed(self) -> discord.Embed:
        bot, t = self.bot, self.bot.theme.current
        kind, text = self.notice or ("primary", "")
        embed = bot.theme.embed(
            kind, title="🎨  Theme Studio",
            description=(f"{text}\n\n" if text else "")
            + "Edit how the bot looks. The bar on the left of this card always shows your current **primary** color.\n"
            "> New messages use the changes immediately. Re-run `/verify-setup` to refresh an existing verification portal.",
        )
        embed.add_field(name="🏷️ Branding", value=f"Name: **{t.brand_name}**\nFooter: " + (f"`{truncate(t.footer_text, 60)}`" if t.footer_text else "_none_"), inline=True)
        embed.add_field(name="🎨 Colors", value="\n".join(f"`{k:<7}` {t.colors[k]}" for k in COLOR_KEYS), inline=True)
        embed.add_field(name="🖼️ Images", value=f"Banner: {'✅ set' if t.banner_url else '—'}\nLogo: {'✅ set' if t.logo_url else '—'}\nWelcome GIF: {'✅ set' if t.welcome_gif_url else '—'}", inline=True)
        embed.add_field(name="👋 Welcome title", value=truncate(t.welcome_title, 100) or "—", inline=True)
        embed.add_field(name="🛡️ Portal title", value=truncate(t.verification_title, 100) or "—", inline=True)
        embed.add_field(name="🔘 Portal button", value=f"{t.verification_button_emoji} {t.verification_button_label}", inline=True)
        embed.add_field(name="🔁 Status rotation", value=f"**{len(t.statuses)}** theme phrase(s), changing every **{t.status_interval_min} min**", inline=True)
        if t.banner_url:
            embed.set_image(url=t.banner_url)
        if t.logo_url:
            embed.set_thumbnail(url=t.logo_url)
        return embed

    async def show(self, interaction: discord.Interaction, notice: Notice | None = None, *, confirm_reset: bool = False) -> None:
        fresh = ThemeView(self.bot, self.owner_id, notice=notice, confirm_reset=confirm_reset)
        self.stop()
        if interaction.response.is_done():
            await interaction.edit_original_response(embed=fresh.embed(), view=fresh)
        else:
            await interaction.response.edit_message(embed=fresh.embed(), view=fresh)

    # ------------------------------------------------------------------ buttons
    async def _preview(self, interaction: discord.Interaction) -> None:
        bot, server, guild = self.bot, self.bot.settings.server, interaction.guild
        user = interaction.user
        embeds = [
            build_welcome_embed(bot.theme, server, mention="**A New Guest**", display_name=user.display_name, avatar_url=user.display_avatar.with_size(256).url, guild_name=guild.name if guild else "the server", member_count=guild.member_count if guild and guild.member_count else 21),
            bot.theme.embed("success", description="✅ **Success** — this is how confirmations look."),
            bot.theme.embed("warning", description="⚠️ **Warning** — this is how warnings and automod notices look."),
            bot.theme.embed("danger", description="❌ **Error** — this is how errors look."),
            bot.theme.embed("info", description="ℹ️ **Info** — this is how neutral info looks."),
        ]
        await interaction.response.send_message(embeds=embeds, ephemeral=True)

    async def _reset(self, interaction: discord.Interaction) -> None:
        await self.show(interaction, ("warning", "⚠️ Reset **all** theme settings to the defaults?"), confirm_reset=True)

    async def _reset_no(self, interaction: discord.Interaction) -> None:
        await self.show(interaction)

    async def _reset_yes(self, interaction: discord.Interaction) -> None:
        self.bot.theme.reset()
        await _log(self.bot, interaction.user.id, "Theme reset to defaults")
        await self.show(interaction, ("success", "✅ Theme reset to the defaults."))


# ============================================================================ forms
class _ThemeModal(discord.ui.Modal):
    def __init__(self, view: ThemeView, *, title: str) -> None:
        super().__init__(title=title[:45])
        self.view = view

    @property
    def bot(self) -> "VioletBot":
        return self.view.bot

    async def fail(self, interaction: discord.Interaction, text: str) -> None:
        await self.view.show(interaction, ("danger", f"❌ {text} Nothing was saved."))

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Error in a theme form", exc_info=error)
        await self.view.show(interaction, ("danger", "❌ Something went wrong. Nothing was saved."))


class ColorsModal(_ThemeModal):
    def __init__(self, view: ThemeView) -> None:
        super().__init__(view, title="Colors (hex, e.g. #B794F4)")
        colors = view.bot.theme.current.colors
        self.inputs = {k: _text(f"{k.capitalize()} color", colors[k], max_length=7, placeholder="#B794F4") for k in COLOR_KEYS}
        for item in self.inputs.values():
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        picked: dict[str, str] = {}
        for key, field in self.inputs.items():
            if not is_hex_color(field.value):
                await self.fail(interaction, f"**{key}** must be a hex color like `#B794F4`.")
                return
            picked[key] = normalize_hex(field.value)
        self.bot.theme.update({"colors": picked})
        await _log(self.bot, interaction.user.id, "Colors changed")
        await self.view.show(interaction, ("success", "✅ Colors updated."))


class ImagesModal(_ThemeModal):
    def __init__(self, view: ThemeView) -> None:
        super().__init__(view, title="Images (direct image links)")
        t = view.bot.theme.current
        self.banner = _text("Banner image URL (empty = none)", t.banner_url, max_length=400, required=False, placeholder="https://…/banner.png")
        self.logo = _text("Logo / thumbnail URL (empty = none)", t.logo_url, max_length=400, required=False, placeholder="https://…/logo.png")
        self.gif = _text("Welcome GIF URL (empty = none)", t.welcome_gif_url, max_length=400, required=False, placeholder="https://…/welcome.gif")
        for item in (self.banner, self.logo, self.gif):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        values = {"Banner": self.banner.value.strip(), "Logo": self.logo.value.strip(), "Welcome GIF": self.gif.value.strip()}
        for name, value in values.items():
            if value and not is_http_url(value):
                await self.fail(interaction, f"**{name}** must be a direct http(s) link.")
                return
        self.bot.theme.update({"bannerUrl": values["Banner"], "logoUrl": values["Logo"], "welcome": {"gifUrl": values["Welcome GIF"]}})
        await _log(self.bot, interaction.user.id, "Images changed")
        await self.view.show(interaction, ("success", "✅ Images updated."))


class BrandingModal(_ThemeModal):
    def __init__(self, view: ThemeView) -> None:
        super().__init__(view, title="Branding & welcome message")
        t = view.bot.theme.current
        self.brand = _text("Brand name (shown in footers)", t.brand_name, max_length=40)
        self.footer = _text("Extra footer text (optional)", t.footer_text, max_length=80, required=False)
        self.wtitle = _text("Welcome title", t.welcome_title, max_length=100)
        self.wdesc = _text("Welcome text: {user} {server} {verify}", t.welcome_description, max_length=800, paragraph=True)
        self.wvoice = _text("Voice room on the card: ID, or off", t.welcome_voice, max_length=25, required=False, placeholder="blank = my 24/7 room · a channel ID · off = hide the line")
        for item in (self.brand, self.footer, self.wtitle, self.wdesc, self.wvoice):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        voice = self.wvoice.value.strip().strip("<#>").lower()
        if voice and voice != "off":
            channel = interaction.guild.get_channel(int(voice)) if voice.isdigit() and interaction.guild else None
            if not isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
                await self.fail(interaction, "The voice room must be the **ID of a voice channel** in this server, `off`, or empty.")
                return
        self.bot.theme.update({
            "brandName": self.brand.value.strip() or "Violet Evergarden", "footerText": self.footer.value.strip(),
            "welcome": {"title": self.wtitle.value.strip(), "description": self.wdesc.value.strip(), "voiceChannel": voice},
        })
        await _log(self.bot, interaction.user.id, "Branding & welcome text changed")
        await self.view.show(interaction, ("success", "✅ Branding and welcome message updated."))


class PortalModal(_ThemeModal):
    def __init__(self, view: ThemeView) -> None:
        super().__init__(view, title="Verification portal")
        t = view.bot.theme.current
        self.ptitle = _text("Portal title", t.verification_title, max_length=100)
        self.pdesc = _text("Portal description", t.verification_description, max_length=800, paragraph=True)
        self.plabel = _text("Button label", t.verification_button_label, max_length=40)
        self.pemoji = _text("Button emoji", t.verification_button_emoji, max_length=40, placeholder="📋")
        for item in (self.ptitle, self.pdesc, self.plabel, self.pemoji):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        emoji = self.pemoji.value.strip()
        if not is_valid_emoji(emoji):
            await self.fail(interaction, "The button emoji must be a single emoji (e.g. 📋) or a custom emoji like `<:name:123…>`.")
            return
        self.bot.theme.update({"verification": {
            "title": self.ptitle.value.strip(), "description": self.pdesc.value.strip(),
            "buttonLabel": self.plabel.value.strip(), "buttonEmoji": emoji,
        }})
        await _log(self.bot, interaction.user.id, "Verification portal text changed")
        await self.view.show(interaction, ("success", "✅ Verification portal updated. Run `/verify-setup` again to post the new version."))


class StatusModal(_ThemeModal):
    def __init__(self, view: ThemeView) -> None:
        super().__init__(view, title="Rotating status messages")
        t = view.bot.theme.current
        self.lines = _text("One status per line (max 10)", "\n".join(t.statuses), max_length=900, paragraph=True, placeholder="✉️ Writing letters…\n💜 Delivering feelings…\nUse {members} for the member count")
        self.interval = _text("Change every how many minutes? (1-60)", str(t.status_interval_min), max_length=2, placeholder="5")
        self.add_item(self.lines)
        self.add_item(self.interval)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        lines = [ln.strip() for ln in self.lines.value.splitlines() if ln.strip()]
        raw = self.interval.value.strip()
        minutes = int(raw) if raw.isdigit() else 0
        if not 1 <= len(lines) <= 10:
            await self.fail(interaction, "Write between **1 and 10** status lines.")
            return
        if any(len(ln) > 100 for ln in lines):
            await self.fail(interaction, "Each status must be **100 characters or fewer**.")
            return
        if not 1 <= minutes <= 60:
            await self.fail(interaction, "The interval must be a number of minutes from **1 to 60**.")
            return
        self.bot.theme.update({"statuses": lines, "statusIntervalMin": minutes})
        general = self.bot.get_cog("GeneralCog")
        if general is not None:  # apply right away instead of waiting for the next tick
            try:
                general._index = 0  # type: ignore[attr-defined]
                general.rotate_status.restart()  # type: ignore[attr-defined]
            except Exception:
                log.debug("Could not restart the status rotation", exc_info=True)
        await _log(self.bot, interaction.user.id, f"Status rotation changed ({len(lines)} phrases, every {minutes} min)")
        await self.view.show(interaction, ("success", f"✅ Saved **{len(lines)}** status phrase(s). They rotate every **{minutes} min**."))
