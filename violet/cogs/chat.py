"""Violet as a member of the server: she answers when addressed — by mention, by name, by replying to her,
or while a one-to-one conversation with her continues — in plain text, with a card only when it helps."""
from __future__ import annotations

import logging
from dataclasses import dataclass

import discord
from discord.ext import commands

from ..mood import read as read_mood
from ..address import Detector, FollowupTracker, classify_closer, match_not_you, match_remember, match_remind, match_teach, quick_reply, wants_letter
from ..notebook import teach_reply
from ..responder import ChatRequest, Reply
from ..utils import neutralize_mentions, strip_bot_mention, truncate
from ..views import AnswerView
from ..vision import pick_images

log = logging.getLogger("violet.chat")
NO_MENTIONS = discord.AllowedMentions.none()
NOT_TALKING_TO_YOU_SECONDS = 900  # how long her automatic follow-ups stay off after "I'm not talking to you"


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
        # A Discord reply to someone else is part of THEIR conversation, not a message for her.
        replying_to_other = m.reference is not None and not (isinstance(ref, discord.Message) and ref.author.id == me.id)
        if (
            not replying_to_other and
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
            if match_not_you(m.content or ""):
                # "machi m3ak" / "I'm not talking to you": stay out of it. No reply, no explanation, no apology.
                # Calling her by name or replying to her message still works; only the automatic follow-ups pause.
                self.followups.block(m.channel.id, m.author.id, NOT_TALKING_TO_YOU_SECONDS)
                return
        decision = self.decide(m)
        if decision is None:
            await self._maybe_social_followup(m)
            return

        speaker = m.author.display_name
        if m.guild is not None and getattr(self.bot, "member_memory", None) is not None:
            learned = self.bot.member_memory
            if learned.is_silenced(m.guild.id, m.author.id):
                if learned.should_silence(decision.text):
                    return
                learned.clear_silence(m.guild.id, m.author.id)  # a fresh, non-stop direct address reopens contact
            elif learned.should_silence(decision.text):
                if learned.note_stop_request(m.guild.id, m.author.id):
                    return  # repeated request: no final message, no further initiation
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
        closer = classify_closer(text) if not images else None
        if closer == "laugh":
            bot.usage.record("chat:ack")
            return  # "hhh" / "lol" / 😂: nothing to answer, nothing to add
        if closer == "ack":
            # "saha" / "ma3lich" / "ok": the exchange is finished. No reply, no question; a small reaction shows she saw it.
            bot.usage.record("chat:ack")
            try:
                await m.add_reaction("👍")
            except discord.HTTPException:
                pass
            return
        instant = quick_reply(text, speaker) or (quick_reply("choukran", speaker) if closer == "thanks" else None)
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
            guild_id=m.guild.id if m.guild else 0,
            channel_name=getattr(m.channel, "name", "") or "",
            images=tuple(images),
            reply_context=reply_context,
            reading=(read_mood(text) or _NOTHING).hint,
        )
        async with m.channel.typing():
            reply = await responder.converse(request)
        await self._send(m, reply, request)
        if not reply.ok:
            try:
                await bot.botlog.failed_reply(
                    kind=reply.error_key or "unexpected", detail=reply.detail, provider=reply.provider,
                    guild=request.guild_name, channel=request.channel_name, member=speaker, member_id=m.author.id, message=text,
                )
            except Exception:
                pass  # logging must never break a reply
        if reply.ok:
            bot.usage.record("chat:ai")
            self.followups.note_reply(m.channel.id, m.author.id)
            if m.guild is not None and getattr(bot, "member_memory", None) is not None:
                assistant_text = reply.text or (reply.embed.description if reply.embed else "")
                await responder.learn_member_context(request, assistant_text or "")

    async def _maybe_social_followup(self, m: discord.Message) -> None:
        """One restrained follow-up when a member independently returns to a known open topic."""
        if m.guild is None or m.author.bot or not (m.content or "").strip():
            return
        learned = getattr(self.bot, "member_memory", None)
        if learned is None or learned.is_silenced(m.guild.id, m.author.id):
            return
        if not self.bot.runtime.channel_allowed(m.channel.id):
            return
        if self.followups.is_blocked(m.channel.id, m.author.id) or m.reference is not None:
            return  # they asked her to stay out, or this is a reply inside someone else's conversation
        if any(u.id != (self.bot.user.id if self.bot.user else 0) and not u.bot for u in m.mentions):
            return  # they are talking to another member
        topic = learned.match_followup(m.guild.id, m.author.id, m.content)
        if not topic:
            return
        prompt = (
            "You are Violet, reserved and selective. A member has independently returned to a subject "
            "they previously left unresolved. Make one brief, natural acknowledgement or ask whether "
            "they want to continue. Do not sound like a notification, do not claim details not supplied, "
            "and do not force a question if it would be awkward. Match the member's language."
        )
        message = f"Known open topic: {topic}\nTheir current message: {truncate(m.content, 500)}"
        answer = await self.bot.responder.write(prompt, message, max_tokens=90)
        if answer:
            await m.channel.send(neutralize_mentions(truncate(answer, 450)), allowed_mentions=NO_MENTIONS)
            learned.mark_social_followup(m.guild.id, m.author.id)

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
