"""Everything Discord-facing about letters: stationery, envelopes, drafts, buttons that survive restarts, letterbox."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING

import discord

from .letters import OCCASIONS, TONES, Letter, occasion_info
from .llm import LLMError, classify
from .persona import build_letter_prompt, error_line
from .theme import Palette, new_embed
from .utils import as_str, clean_model_text, extract_json, neutralize_mentions, truncate

if TYPE_CHECKING:
    from .bot import VioletBot

log = logging.getLogger("violet.letters")
NO_MENTIONS = discord.AllowedMentions.none()
DIVIDER = "┈┈┈┈┈┈┈  ✦  ┈┈┈┈┈┈┈"


# ============================================================================ stationery
def _date(ts: float) -> str:
    return datetime.fromtimestamp(ts or datetime.now(timezone.utc).timestamp(), timezone.utc).strftime("%d %b %Y")


def letter_card(letter: Letter, *, avatar_url: str | None = None, draft: bool = False) -> discord.Embed:
    """The letter itself, on Violet's stationery."""
    label, emoji, color, phrase = occasion_info(letter.occasion)
    quoted = "\n".join(f"> {line}" if line.strip() else ">" for line in neutralize_mentions(letter.text.strip()).splitlines())
    closing = f"— *{neutralize_mentions(letter.sign_off)}*\n**{neutralize_mentions(letter.sender_label)}**" if letter.sign_off else f"**{neutralize_mentions(letter.sender_label)}**"
    description = f"*{emoji} {phrase}*\n{DIVIDER}\n\n{quoted}\n\n{closing}"
    embed = new_embed(
        title=f"✉️  Letter {letter.number}" if not draft else "✉️  Your letter — draft",
        description=truncate(description, 4000),
        color=color,
        footer_extra=("Draft — nothing has been sent yet" if draft else f"Postmarked {_date(letter.created)}") + " · Ghostwritten by Violet",
    )
    if letter.anonymous:
        embed.set_author(name="An anonymous friend", icon_url=avatar_url) if avatar_url else embed.set_author(name="An anonymous friend")
    else:
        embed.set_author(name=f"A letter from {letter.from_name}")
    return embed


def envelope_embed(letter: Letter, *, state: str = "sealed") -> discord.Embed:
    label, emoji, color, phrase = occasion_info(letter.occasion)
    if state == "opened":
        title, body = "📭  Opened", f"This letter for <@{letter.to_id}> was opened <t:{int(letter.opened_at)}:R>."
    elif state == "burned":
        title, body = "🔥  Burned", f"A letter for <@{letter.to_id}> has been turned to ash."
    else:
        title = "💌  A letter has arrived"
        body = (
            f"For <@{letter.to_id}>\n\n{emoji} *{phrase}* from **{neutralize_mentions(letter.sender_label)}**\n\n"
            f"> The seal is unbroken. Only <@{letter.to_id}> may open it."
        )
    return new_embed(title=title, description=body, color=color, footer_extra=f"Letter {letter.number} · sealed by Violet")


def envelope_view(letter_id: str) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(OpenLetter(letter_id))
    return view


def action_view(letter: Letter, *, can_report: bool = True) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(ReplyLetter(letter.id))
    if not letter.kept:
        view.add_item(KeepLetter(letter.id))
    view.add_item(BurnLetter(letter.id))
    if can_report:
        view.add_item(ReportLetter(letter.id))
    return view


def plain_notice(text: str, *, color: int = Palette.GOLD, bot: "VioletBot | None" = None) -> discord.Embed:
    return new_embed(description=f"🕯️ {text}", color=color, avatar_url=bot.responder.avatar_url if bot else None)


# ============================================================================ writing
@dataclass
class DraftState:
    sender_id: int
    sender_name: str
    recipient_id: int
    recipient_name: str
    occasion: str
    tone: str
    details: str
    text: str = ""
    sign_off: str = ""
    anonymous: bool = False
    delivery: str = "channel"  # channel | dm
    channel_id: int = 0
    guild_id: int = 0
    reply_to: str = ""
    force_dm: bool = False
    note: str = ""

    def as_letter(self) -> Letter:
        return Letter(
            id="draft", no=0, from_id=self.sender_id, from_name=self.sender_name, to_id=self.recipient_id,
            to_name=self.recipient_name, text=self.text, sign_off=self.sign_off, occasion=self.occasion, tone=self.tone,
            anonymous=self.anonymous, created=datetime.now(timezone.utc).timestamp(), guild_id=self.guild_id,
        )


async def write_letter(bot: "VioletBot", draft: DraftState) -> bool:
    """Fill draft.text / draft.sign_off using the AI. Returns True on success; on failure the draft keeps the
    sender's own words (so they can still send them) and draft.note explains what happened."""
    label = occasion_info(draft.occasion)[0]
    system = build_letter_prompt(
        sender=draft.sender_name,
        recipient=draft.recipient_name,
        occasion_label=label,
        tone_desc=TONES.get(draft.tone, TONES["heartfelt"])[1],
        short=draft.tone == "short",
        is_reply=bool(draft.reply_to),
    )
    user = f"Occasion: {label}.\nWhat {draft.sender_name} wants to say, in their own words (may be empty): {draft.details or '(nothing given)'}"
    try:
        result = await bot.responder.chain.chat([{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=900)
    except LLMError as exc:
        _fallback_to_own_words(draft)
        draft.note = f"🕯️ {error_line(classify(exc))}" + (" Your own words are shown below — you may still polish them with ✏️ Edit and send." if draft.text else "")
        return False
    except Exception:
        log.exception("Unexpected failure while writing a letter")
        _fallback_to_own_words(draft)
        draft.note = f"🕯️ {error_line('unexpected')}"
        return False

    cleaned = clean_model_text(result.text)
    data = extract_json(cleaned)
    text = as_str((data or {}).get("letter")) or cleaned
    if (data or {}).get("refused") is True:
        draft.text, draft.sign_off, draft.note = "", "", f"🕯️ {truncate(text, 300)}"
        return False
    draft.text = truncate(neutralize_mentions(text), 1500)
    draft.sign_off = truncate(as_str((data or {}).get("sign_off")) or "With care", 40)  # EditModal allows 40
    draft.note = ""
    return True


def _fallback_to_own_words(draft: DraftState) -> None:
    draft.text = truncate(draft.details, 1500) if draft.details else ""
    draft.sign_off = "With care" if draft.text else ""


# ============================================================================ the draft preview
class EditModal(discord.ui.Modal, title="Edit your letter"):
    def __init__(self, view: "DraftView") -> None:
        super().__init__()
        self.view = view
        self.body = discord.ui.TextInput(label="The letter", style=discord.TextStyle.paragraph, default=view.draft.text, max_length=1500)
        self.closing = discord.ui.TextInput(label="Closing phrase (optional)", default=view.draft.sign_off, required=False, max_length=40)
        self.add_item(self.body)
        self.add_item(self.closing)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.view.draft.text = neutralize_mentions(self.body.value.strip())
        self.view.draft.sign_off = self.closing.value.strip()
        self.view.draft.note = ""
        await interaction.response.edit_message(**self.view.payload())


class DraftView(discord.ui.View):
    """The letter on your desk: tweak it, change the tone, choose how it travels, then seal and send."""

    def __init__(self, bot: "VioletBot", draft: DraftState, *, sender_avatar: str | None = None) -> None:
        super().__init__(timeout=900)
        self.bot, self.draft, self.sender_avatar = bot, draft, sender_avatar
        self.channel: discord.abc.Messageable | None = None
        self._busy = False  # while the AI rewrites, every control stays disabled

        self.tone_select = discord.ui.Select(
            placeholder="🎭  Change the tone…", row=1,
            options=[discord.SelectOption(label=name, value=key, description=desc[:80]) for key, (name, desc) in TONES.items()],
        )
        self.tone_select.callback = self._on_tone
        self.delivery_select = discord.ui.Select(
            placeholder="📮  How should it travel?", row=2,
            options=[
                discord.SelectOption(label="Post an envelope here", value="channel", emoji="📮", description="Visible in this channel; only they can open it"),
                discord.SelectOption(label="Send by direct message", value="dm", emoji="✉️", description="Private delivery"),
            ],
        )
        self.delivery_select.callback = self._on_delivery
        self.add_item(self.tone_select)
        self.add_item(self.delivery_select)
        self._sync()

    # ------------------------------------------------------------------ rendering
    def _sync(self) -> None:
        if self.draft.force_dm:
            self.draft.delivery = "dm"
        for opt in self.tone_select.options:
            opt.default = opt.value == self.draft.tone
        for opt in self.delivery_select.options:
            opt.default = opt.value == self.draft.delivery
        self.delivery_select.disabled = self.draft.force_dm
        self.send_button.disabled = not self.draft.text.strip()
        self.anon_button.label = "Anonymous: on" if self.draft.anonymous else "Anonymous: off"
        self.anon_button.style = discord.ButtonStyle.primary if self.draft.anonymous else discord.ButtonStyle.secondary
        if self._busy:
            for child in self.children:
                child.disabled = True  # type: ignore[attr-defined]

    def payload(self, *, note: str | None = None) -> dict:
        self._sync()
        d = self.draft
        shown_note = note if note is not None else d.note
        if d.text:
            embed = letter_card(d.as_letter(), draft=True)
            how = "📮 an envelope in this channel" if d.delivery == "channel" else "✉️ a direct message"
            embed.add_field(
                name="Delivery",
                value=f"To **{neutralize_mentions(d.recipient_name)}** by {how}" + (" *(replies to anonymous letters always go by DM)*" if d.force_dm else "") + (" · sent anonymously" if d.anonymous else ""),
                inline=False,
            )
            embeds = [embed]
        else:
            embeds = [plain_notice("There is no letter yet. Write a few words with ✏️ **Edit**, or discard this draft.", bot=self.bot)]
        return {"content": shown_note or None, "embeds": embeds, "view": self}

    def _enabled(self, on: bool) -> None:
        self._busy = not on
        for child in self.children:
            child.disabled = not on  # type: ignore[attr-defined]
        if on:
            self._sync()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.draft.sender_id:
            return True
        await interaction.response.send_message(embed=plain_notice("This draft belongs to someone else.", bot=self.bot), ephemeral=True)
        return False

    async def on_timeout(self) -> None:
        self.stop()

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None:
        log.exception("Error in DraftView", exc_info=error)
        from .views import safe_notice
        await safe_notice(interaction, self.bot)

    # ------------------------------------------------------------------ buttons
    @discord.ui.button(label="Seal & send", emoji="✉️", style=discord.ButtonStyle.success, row=0)
    async def send_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        bot, d = self.bot, self.draft
        if bot.letters.sent_today(d.sender_id) >= bot.settings.letters_per_day:
            await interaction.response.send_message(
                embed=plain_notice(f"You have sent {bot.settings.letters_per_day} letters today — the post office closes for you until tomorrow."), ephemeral=True
            )
            return
        letter = bot.letters.create(
            from_id=d.sender_id, from_name=d.sender_name, to_id=d.recipient_id, to_name=d.recipient_name, text=d.text,
            sign_off=d.sign_off, occasion=d.occasion, tone=d.tone, anonymous=d.anonymous, guild_id=d.guild_id, reply_to=d.reply_to,
        )
        self.stop()
        await interaction.response.edit_message(content="📮 Sealing the envelope…", embeds=[], view=None)
        via, note = await deliver(bot, letter, delivery=d.delivery, channel=self.channel or interaction.channel)
        done = new_embed(
            title=f"📮  Letter {letter.number} is on its way",
            description=f"{note}\n\nYou will be able to see whether it was opened in `/letterbox` → *Sent*.",
            color=Palette.MINT,
            avatar_url=bot.responder.avatar_url,
        )
        await interaction.edit_original_response(content=None, embeds=[done], view=None)

    @discord.ui.button(label="Rewrite", emoji="🔄", style=discord.ButtonStyle.secondary, row=0)
    async def rewrite_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._regenerate(interaction)

    @discord.ui.button(label="Edit", emoji="✏️", style=discord.ButtonStyle.secondary, row=0)
    async def edit_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(EditModal(self))

    @discord.ui.button(label="Anonymous: off", emoji="🕶️", style=discord.ButtonStyle.secondary, row=0)
    async def anon_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.draft.anonymous = not self.draft.anonymous
        await interaction.response.edit_message(**self.payload())

    @discord.ui.button(label="Discard", emoji="🗑️", style=discord.ButtonStyle.danger, row=0)
    async def discard_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(content=None, embeds=[plain_notice("The draft was set aside. Nothing was sent.", color=Palette.SLATE, bot=self.bot)], view=None)

    # ------------------------------------------------------------------ selects
    async def _on_tone(self, interaction: discord.Interaction) -> None:
        self.draft.tone = self.tone_select.values[0]
        await self._regenerate(interaction)

    async def _on_delivery(self, interaction: discord.Interaction) -> None:
        self.draft.delivery = self.delivery_select.values[0]
        await interaction.response.edit_message(**self.payload())

    async def _regenerate(self, interaction: discord.Interaction) -> None:
        responder = self.bot.responder
        verdict = responder.begin(interaction.user.id)
        if not verdict.ok:
            await interaction.response.send_message(embed=responder.throttle_embed(verdict), ephemeral=True)
            return
        self._enabled(False)
        await interaction.response.edit_message(**self.payload(note="✍️ Violet is writing again…"))
        ok = await write_letter(self.bot, self.draft)
        if not ok:
            responder.guard.refund(interaction.user.id)
        self._enabled(True)
        await interaction.edit_original_response(**self.payload())


# ============================================================================ delivery
async def deliver(bot: "VioletBot", letter: Letter, *, delivery: str, channel: discord.abc.Messageable | None) -> tuple[str, str]:
    embed, view = envelope_embed(letter), envelope_view(letter.id)
    if delivery == "channel" and channel is not None:
        try:
            msg = await channel.send(
                content=f"<@{letter.to_id}>", embed=embed, view=view,
                allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=letter.to_id)]),
            )
            bot.letters.set_delivery(letter.id, via="channel", channel_id=msg.channel.id, message_id=msg.id)
            return "channel", "The envelope is waiting in the channel. Only the addressee can open it."
        except discord.HTTPException:
            log.info("Could not post the envelope in the channel; trying a DM")
    try:
        user = await bot.fetch_user(letter.to_id)
        dm = await user.send(embed=embed, view=view)
        bot.letters.set_delivery(letter.id, via="dm", channel_id=dm.channel.id, message_id=dm.id)
        return "dm", "It was delivered by direct message."
    except discord.HTTPException:
        bot.letters.set_delivery(letter.id, via="box")
        return "box", "Their direct messages are closed, so the letter waits in their `/letterbox` until they look."


async def update_envelope(bot: "VioletBot", letter: Letter, state: str) -> None:
    if not (letter.channel_id and letter.message_id):
        return
    try:
        channel = bot.get_channel(letter.channel_id) or await bot.fetch_channel(letter.channel_id)
        message = await channel.fetch_message(letter.message_id)  # type: ignore[union-attr]
        await message.edit(content=None, embed=envelope_embed(letter, state=state), view=None if state == "burned" else envelope_view(letter.id))
    except (discord.HTTPException, AttributeError):
        pass  # message deleted or not reachable: nothing to update


# ============================================================================ opening & actions (survive restarts)
async def open_letter(interaction: discord.Interaction, letter_id: str) -> None:
    bot: VioletBot = interaction.client  # type: ignore[assignment]
    letter = bot.letters.get(letter_id)
    if letter is None:
        await interaction.response.send_message(embed=plain_notice("This letter has crumbled to dust — it expired or was burned.", bot=bot), ephemeral=True)
        return
    if interaction.user.id != letter.to_id:
        await interaction.response.send_message(embed=plain_notice(f"This letter is not addressed to you. It is for <@{letter.to_id}>.", bot=bot), ephemeral=True)
        return
    letter, first = bot.letters.mark_opened(letter_id)  # type: ignore[assignment]
    await interaction.response.send_message(
        embed=letter_card(letter), view=action_view(letter, can_report=letter.from_id != letter.to_id), ephemeral=True
    )
    if first:
        await update_envelope(bot, letter, "opened")


class _LetterButton(discord.ui.DynamicItem[discord.ui.Button], template=r"vl:never:(?P<id>[0-9a-f]+)"):
    """Base for buttons whose custom_id carries the letter id (so they keep working after a restart)."""

    action = "never"
    label = ""
    emoji = ""
    style = discord.ButtonStyle.secondary

    def __init__(self, letter_id: str) -> None:
        super().__init__(discord.ui.Button(label=self.label, emoji=self.emoji, style=self.style, custom_id=f"vl:{self.action}:{letter_id}"))
        self.letter_id = letter_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["id"])

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Error in letter button %s", self.action, exc_info=error)
        from .views import safe_notice
        await safe_notice(interaction, interaction.client)  # type: ignore[arg-type]


class OpenLetter(_LetterButton, template=r"vl:open:(?P<id>[0-9a-f]+)"):
    action, label, emoji, style = "open", "Open the letter", "🪶", discord.ButtonStyle.primary

    async def callback(self, interaction: discord.Interaction) -> None:
        await open_letter(interaction, self.letter_id)


class ReplyModal(discord.ui.Modal, title="Write back"):
    def __init__(self, letter: Letter) -> None:
        super().__init__()
        self.letter = letter
        self.words = discord.ui.TextInput(
            label="What would you like to say back?", style=discord.TextStyle.paragraph,
            placeholder="A few words are enough — Violet will shape them into a letter.", min_length=3, max_length=500,
        )
        self.add_item(self.words)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        letter = self.letter
        verdict = bot.responder.begin(interaction.user.id)
        if not verdict.ok:
            await interaction.response.send_message(embed=bot.responder.throttle_embed(verdict), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        draft = DraftState(
            sender_id=interaction.user.id, sender_name=interaction.user.display_name, recipient_id=letter.from_id,
            recipient_name=letter.from_name, occasion="reply", tone="heartfelt", details=self.words.value.strip(),
            channel_id=interaction.channel_id or 0, guild_id=letter.guild_id,
            reply_to=letter.id, force_dm=True, delivery="dm",
        )
        if not await write_letter(bot, draft):
            bot.responder.guard.refund(interaction.user.id)
        view = DraftView(bot, draft)
        await interaction.followup.send(**view.payload(), ephemeral=True)


class ReplyLetter(_LetterButton, template=r"vl:reply:(?P<id>[0-9a-f]+)"):
    action, label, emoji = "reply", "Write back", "💌"

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        letter = bot.letters.get(self.letter_id)
        if letter is None or interaction.user.id != letter.to_id:
            await interaction.response.send_message(embed=plain_notice("This letter is no longer yours to answer.", bot=bot), ephemeral=True)
            return
        if letter.from_id == letter.to_id:
            await interaction.response.send_message(embed=plain_notice("This letter came from you. Write a new one with `/letter`.", bot=bot), ephemeral=True)
            return
        await interaction.response.send_modal(ReplyModal(letter))


class KeepLetter(_LetterButton, template=r"vl:keep:(?P<id>[0-9a-f]+)"):
    action, label, emoji = "keep", "Keep", "📌"

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        letter = bot.letters.get(self.letter_id)
        if letter is None or interaction.user.id != letter.to_id:
            await interaction.response.send_message(embed=plain_notice("This letter is gone.", bot=bot), ephemeral=True)
            return
        result = bot.letters.keep(self.letter_id, interaction.user.id)
        text = {"ok": "It is kept safe in your `/letterbox`, and will not expire.", "full": "Your letterbox is full (50 kept letters). Burn one you no longer need.", "missing": "This letter is gone."}[result]
        await interaction.response.send_message(embed=plain_notice(text, color=Palette.MINT if result == "ok" else Palette.GOLD, bot=bot), ephemeral=True)


class BurnLetter(_LetterButton, template=r"vl:burn:(?P<id>[0-9a-f]+)"):
    action, label, emoji, style = "burn", "Burn", "🔥", discord.ButtonStyle.danger

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        letter = bot.letters.get(self.letter_id)
        if letter is None or interaction.user.id != letter.to_id:
            await interaction.response.send_message(embed=plain_notice("This letter is gone.", bot=bot), ephemeral=True)
            return
        bot.letters.burn(self.letter_id)
        await interaction.response.edit_message(embed=plain_notice("🔥 The letter has been turned to ash. No copy remains.", color=Palette.SLATE, bot=bot), view=None)
        await update_envelope(bot, letter, "burned")


class ReportLetter(_LetterButton, template=r"vl:report:(?P<id>[0-9a-f]+)"):
    action, label, emoji = "report", "Report", "🚩"

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        letter = bot.letters.get(self.letter_id)
        if letter is None or interaction.user.id != letter.to_id:
            await interaction.response.send_message(embed=plain_notice("This letter is gone.", bot=bot), ephemeral=True)
            return
        channel_id = bot.settings.mod_log_channel_id
        sent = False
        if channel_id:
            try:
                channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
                embed = new_embed(
                    title=f"🚩  Reported letter {letter.number}",
                    description=f"**From:** <@{letter.from_id}> (`{letter.from_id}`)\n**To:** <@{letter.to_id}>\n**Reported by:** <@{interaction.user.id}>\n**Sent anonymously:** {'yes' if letter.anonymous else 'no'}",
                    color=Palette.ROSE,
                )
                embed.add_field(name="Letter", value=truncate("\n".join(f"> {l}" for l in letter.text.splitlines()), 1000))
                await channel.send(embed=embed, allowed_mentions=NO_MENTIONS)  # type: ignore[union-attr]
                sent = True
            except (discord.HTTPException, AttributeError):
                log.warning("Could not send a letter report to the mod-log channel", exc_info=True)
        text = "Thank you. The moderators have been told and will look into it." if sent else "I could not reach the moderators automatically. Please message a staff member directly and mention this letter's number."
        await interaction.response.send_message(embed=plain_notice(text, color=Palette.MINT if sent else Palette.GOLD, bot=bot), ephemeral=True)


class RetractLetter(_LetterButton, template=r"vl:retract:(?P<id>[0-9a-f]+)"):
    action, label, emoji, style = "retract", "Take it back", "↩️", discord.ButtonStyle.danger

    async def callback(self, interaction: discord.Interaction) -> None:
        bot: VioletBot = interaction.client  # type: ignore[assignment]
        letter = bot.letters.get(self.letter_id)
        if letter is None or interaction.user.id != letter.from_id:
            await interaction.response.send_message(embed=plain_notice("This letter is gone.", bot=bot), ephemeral=True)
            return
        if letter.opened_at:
            await interaction.response.send_message(embed=plain_notice("It has already been opened, so it can no longer be taken back.", bot=bot), ephemeral=True)
            return
        bot.letters.burn(self.letter_id)
        await interaction.response.edit_message(embed=plain_notice("↩️ The letter was taken back before it was opened.", color=Palette.SLATE, bot=bot), view=None)
        await update_envelope(bot, letter, "burned")


DYNAMIC_ITEMS = (OpenLetter, ReplyLetter, KeepLetter, BurnLetter, ReportLetter, RetractLetter)


# ============================================================================ letterbox
class LetterboxView(discord.ui.View):
    def __init__(self, bot: "VioletBot", user_id: int, tab: str = "received") -> None:
        super().__init__(timeout=600)
        self.bot, self.user_id, self.tab = bot, user_id, tab
        self.message: discord.Message | discord.WebhookMessage | None = None
        self._build()

    def _letters(self) -> list[Letter]:
        svc = self.bot.letters
        return (svc.inbox(self.user_id) if self.tab == "received" else svc.sent(self.user_id))[:10]

    def _build(self) -> None:
        self.clear_items()
        for key, label in (("received", "📬 Received"), ("sent", "📤 Sent")):
            button = discord.ui.Button(label=label, style=discord.ButtonStyle.primary if self.tab == key else discord.ButtonStyle.secondary, row=0)
            button.callback = self._tab_callback(key)
            self.add_item(button)
        letters = self._letters()
        if letters:
            options = []
            for l in letters:
                who = l.sender_label if self.tab == "received" else l.to_name
                status = ("🆕 unopened" if not l.opened_at else "opened") if self.tab == "received" else ("unopened" if not l.opened_at else "opened")
                options.append(discord.SelectOption(label=f"{l.number} · {who}"[:100], value=l.id, emoji=occasion_info(l.occasion)[1], description=f"{occasion_info(l.occasion)[0]} · {status}{' · kept' if l.kept else ''}"[:100]))
            select = discord.ui.Select(placeholder="Choose a letter to read…" if self.tab == "received" else "Choose a letter…", options=options, row=1)
            select.callback = self._on_pick
            self.add_item(select)

    def embed(self) -> discord.Embed:
        letters = self._letters()
        svc = self.bot.letters
        if self.tab == "received":
            unopened = svc.unopened_count(self.user_id)
            head = f"You have **{unopened}** unopened letter(s)." if unopened else "Every letter you received has been read."
            lines = [
                f"{occasion_info(l.occasion)[1]} **{l.number}** from {neutralize_mentions(l.sender_label)} · <t:{int(l.created)}:R>{' 🆕' if not l.opened_at else ''}{' 📌' if l.kept else ''}"
                for l in letters
            ]
            title = "📬  Your letterbox"
        else:
            head = "Letters you sent. Unopened ones can still be taken back."
            lines = [f"{occasion_info(l.occasion)[1]} **{l.number}** to {neutralize_mentions(l.to_name)} · <t:{int(l.created)}:R> · {'📭 opened' if l.opened_at else '✉️ unopened'}" for l in letters]
            title = "📤  Letters you sent"
        body = "\n".join(lines) if lines else "_Nothing here yet. Write one with `/letter`._"
        return new_embed(
            title=title,
            description=f"{head}\n\n{body}\n\n-# Letters that nobody keeps are burned after {self.bot.settings.letter_retention_days} days.",
            color=Palette.LILAC,
            avatar_url=self.bot.responder.avatar_url,
        )

    def _tab_callback(self, key: str):
        async def callback(interaction: discord.Interaction) -> None:
            self.tab = key
            self._build()
            await interaction.response.edit_message(embed=self.embed(), view=self)
        return callback

    async def _on_pick(self, interaction: discord.Interaction) -> None:
        letter_id = interaction.data["values"][0]  # type: ignore[index]
        if self.tab == "received":
            await open_letter(interaction, letter_id)
            return
        letter = self.bot.letters.get(letter_id)
        if letter is None:
            await interaction.response.send_message(embed=plain_notice("This letter is gone.", bot=self.bot), ephemeral=True)
            return
        view = discord.ui.View(timeout=None)
        if not letter.opened_at:
            view.add_item(RetractLetter(letter.id))
        status = f"📭 Opened <t:{int(letter.opened_at)}:R>" if letter.opened_at else "✉️ Not opened yet"
        card = letter_card(letter)
        card.add_field(name="Status", value=f"{status} · to **{neutralize_mentions(letter.to_name)}**", inline=False)
        await interaction.response.send_message(embed=card, view=view if view.children else discord.utils.MISSING, ephemeral=True)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message(embed=plain_notice("This letterbox belongs to someone else.", bot=self.bot), ephemeral=True)
        return False

    async def on_timeout(self) -> None:
        self.stop()
        if self.message is not None:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass


__all__ = ["DraftState", "DraftView", "LetterboxView", "OCCASIONS", "TONES", "DYNAMIC_ITEMS", "write_letter", "deliver"]
