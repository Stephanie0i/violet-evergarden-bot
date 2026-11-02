"""Violet as a member of the server: she answers when addressed — by mention, by name, by replying to her,
or while a one-to-one conversation with her continues — in plain text, with a card only when it helps."""
from __future__ import annotations

import logging
from dataclasses import dataclass

import discord
from discord.ext import commands

from ..mood import read as read_mood
from ..address import Detector, FollowupTracker, match_remember, match_remind, match_teach, quick_reply, wants_letter
from ..notebook import teach_reply
from ..responder import ChatRequest, Reply
from ..utils import neutralize_mentions, strip_bot_mention, truncate
from ..views import AnswerView
from ..vision import pick_images

log = logging.getLogger("violet.chat")
NO_MENTIONS = discord.AllowedMentions.none()


class _NoReading:
    hint = ""


_NOTHING = _NoReading()


@dataclass
class Addressed:
    text: str
    reason: str  # dm | mention | reply | name | followup


class ChatCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.detector = Detector(bot.settings.name_aliases)
        self.followups = FollowupTracker(bot.settings.followup_seconds)

    # ------------------------------------------------------------------ deciding
    def decide(self, m: discord.Message) -> Addressed | None:
        me = self.bot.user
        if me is None:
            return None
        settings, rt = self.bot.settings, self.bot.runtime
        content = m.content or ""

        if m.guild is None:
            return Addressed(strip_bot_mention(content, me.id), "dm") if settings.allow_dms else None
        if not rt.channel_allowed(m.channel.id) or m.mention_everyone:
            return None

        if any(u.id == me.id for u in m.mentions):
            return Addressed(strip_bot_mention(content, me.id), "mention")

        ref = m.reference.resolved if m.reference else None
        if isinstance(ref, discord.Message) and ref.author.id == me.id and (content.strip() or m.attachments):
            return Addressed(content.strip(), "reply")

        if settings.enable_message_content and rt.get("name_detection"):
            ok, cleaned = self.detector.by_name(content)
            if ok:
                return Addressed(cleaned, "name")

        others_mentioned = any(u.id != me.id and not u.bot for u in m.mentions)
        if (
            settings.enable_message_content
            and rt.get("followups")
            and not others_mentioned
            and len(content.strip()) >= 2
            and self.followups.is_followup(m.channel.id, m.author.id)
        ):
            return Addressed(content.strip(), "followup")
        return None

    # ------------------------------------------------------------------ listener
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        try:
            await self._handle(message)
        except Exception:  # a listener must never crash the bot
            log.exception("Unhandled error while answering a message")

    async def _handle(self, m: discord.Message) -> None:
        if m.author.bot:
            return
        if m.guild is not None:
            self.followups.note_message(m.channel.id, m.author.id)  # someone else speaking ends a one-to-one stretch
        decision = self.decide(m)
        if decision is None:
            return

        speaker = m.author.display_name
        text = decision.text.strip()
        images = list(pick_images(m.attachments))
        ref = m.reference.resolved if m.reference else None
        reply_context = ""
        if isinstance(ref, discord.Message) and ref.author.id != (self.bot.user.id if self.bot.user else 0):
            if not images:
                images = list(pick_images(ref.attachments))
            reply_context = f"{ref.author.display_name}: {ref.content or '[attachment]'}"

        bot = self.bot
        # ---- things that need no AI at all -------------------------------------------------
        if not text and not images:
            await self._say(m, quick_reply("hello", speaker) or "I am here.", decision)
            return
        instant = quick_reply(text, speaker)
        if instant:
            bot.usage.record("chat:quick")
            await self._say(m, instant, decision)
            return
        taught = match_teach(text)
        if taught:
            staff = isinstance(m.author, discord.Member) and m.author.guild_permissions.manage_guild
            outcome, entry = bot.notebook.add(taught[0], taught[1], m.author.id, speaker, is_staff=staff)
            await self._say(m, teach_reply(outcome, entry), decision)
            return
        note = match_remember(text)
        if note:
            ok = bot.profiles.add_note(m.author.id, note)
            reply = (
                f"Noted, {speaker}. I will keep that in mind: “{truncate(neutralize_mentions(note), 120)}”. "
                "You can review or erase what I remember with `/memory`."
                if ok
                else "I could not keep that one: my notebook for you is full, or it contained a link. You can tidy it with `/memory`."
            )
            await self._say(m, reply, decision)
            return
        remind = match_remind(text)
        if remind:
            seconds, what = remind
            created = bot.reminders.add(user_id=m.author.id, channel_id=m.channel.id, text=what, seconds=seconds)
            if created is None:
                await self._say(m, "You already have many letters waiting for the future. See `/remind list` to tidy them.", decision)
            else:
                await self._say(m, f"Of course. I will write to you {bot.reminders.when_phrase(created)}.", decision)
            return
        if wants_letter(text) and not images:
            await self._say(m, "I would be glad to. Use `/letter`: choose who it is for, and tell me in your own words what you wish to say — I will find the right ones.", decision)
            return

        # ---- the language service ------------------------------------------------------------
        responder = bot.responder
        verdict = responder.begin(m.author.id)
        if not verdict.ok:
            if verdict.kind == "cooldown":
                return  # stay quiet: a member who answers every quick message with a warning is annoying
            await m.reply(embed=responder.throttle_embed(verdict), mention_author=False, allowed_mentions=NO_MENTIONS)
            return

        request = ChatRequest(
            user_id=m.author.id,
            channel_id=m.channel.id,
            speaker=speaker,
            text=truncate(text, 1500),
            guild_name=m.guild.name if m.guild else "",
            channel_name=getattr(m.channel, "name", "") or "",
            images=tuple(images),
            reply_context=reply_context,
            reading=(read_mood(text) or _NOTHING).hint,
        )
        async with m.channel.typing():
            reply = await responder.converse(request)
        await self._send(m, reply, request)
        if reply.ok:
            bot.usage.record("chat:ai")
            self.followups.note_reply(m.channel.id, m.author.id)

    # ------------------------------------------------------------------ sending
    async def _say(self, m: discord.Message, text: str, decision: Addressed) -> None:
        await m.reply(text, mention_author=False, allowed_mentions=NO_MENTIONS)
        if m.guild is not None:
            self.followups.note_reply(m.channel.id, m.author.id)

    async def _send(self, m: discord.Message, reply: Reply, request: ChatRequest) -> None:
        if reply.kind == "card" and reply.embed is not None:
            responder = self.bot.responder

            async def redo(mode: str) -> Reply:
                return await responder.converse(request, mode=mode)

            view = AnswerView(self.bot, redo, owner_id=m.author.id, owner_name=m.author.display_name)
            sent = await m.reply(embed=reply.embed, view=view, mention_author=False, allowed_mentions=NO_MENTIONS)
            view.message = sent
        elif reply.embed is not None:
            await m.reply(embed=reply.embed, mention_author=False, allowed_mentions=NO_MENTIONS)
        else:
            await m.reply(reply.text or "…", mention_author=False, allowed_mentions=NO_MENTIONS)


async def setup(bot) -> None:
    await bot.add_cog(ChatCog(bot))
