"""/explain — explain a subject with supporting images from public image sources."""
from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from ..persona import language_hint
from ..theme import Palette, new_embed
from ..utils import neutralize_mentions, truncate

log = logging.getLogger("violet.cogs.visual")
NO_MENTIONS = discord.AllowedMentions.none()

CATEGORY_CHOICES = [
    app_commands.Choice(name="Auto-detect (recommended)", value="auto"),
    app_commands.Choice(name="Anime, manga & characters", value="anime"),
    app_commands.Choice(name="Computer parts & technology", value="tech"),
    app_commands.Choice(name="Products & devices", value="product"),
    app_commands.Choice(name="Films & series", value="movie"),
]


class VisualCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @app_commands.command(name="explain", description="Explain a topic and show relevant images")
    @app_commands.describe(
        subject="What should Violet explain? e.g. a manga, a character, a GPU, a phone",
        category="Optional. Leave empty and Violet will work it out",
    )
    @app_commands.choices(category=CATEGORY_CHOICES)
    async def explain(
        self,
        interaction: discord.Interaction,
        subject: app_commands.Range[str, 2, 120],
        category: app_commands.Choice[str] | None = None,
    ) -> None:
        cat_value = category.value if category else "auto"
        cat_name = category.name if category else "auto"
        responder = self.bot.responder
        verdict = responder.begin(interaction.user.id)
        if not verdict.ok:
            await interaction.response.send_message(embed=responder.throttle_embed(verdict), ephemeral=True)
            return

        await interaction.response.defer(thinking=True)
        result = await self.bot.visual_search.search(cat_value, str(subject))
        if result is None:
            responder.guard.refund(interaction.user.id)
            try:
                await self.bot.botlog.explain_miss(subject=str(subject), category=cat_name, member=interaction.user.display_name, member_id=interaction.user.id)
            except Exception:
                pass
            await interaction.followup.send(
                _not_found(str(subject), cat_name),
                allowed_mentions=NO_MENTIONS,
            )
            return

        context = [f"Subject: {result.title}", f"Category: {cat_value}"]
        if result.summary:
            context.append("Source description (may be incomplete): " + truncate(result.summary, 1100))
        if result.facts:
            context.append("Verified metadata: " + "; ".join(result.facts))
        context.append("The attached images are illustrative references, not proof of every technical detail.")
        system = (
            "You are Violet, a reserved, precise and direct explainer. Explain the subject to a Discord member in AT MOST three short "
            "sentences of plain text: what it is, who made it or what it is for, and the one thing worth knowing. No headings, no lists, "
            "no questions, no spoilers, no filler. "
            + language_hint(str(subject)).replace("This message is", "The subject was written in").replace("Reply in", "Answer in")
            + " For hardware and products, do not invent prices or specifications. "
            "Use the supplied source description only as evidence; if it is insufficient, say plainly what is uncertain."
        )
        answer = await responder.write(system, "Explain this for the member:\n" + "\n".join(context), max_tokens=500)
        if not answer:
            answer = result.summary or f"وجدت صوراً مرجعية لـ **{result.title}**. لا تتوفر معلومات وصفية كافية لإعداد شرح موثوق."
        answer = neutralize_mentions(answer)

        embeds: list[discord.Embed] = []
        first = new_embed(title=truncate(result.title, 180), description=truncate(answer, 3500),
                          color=Palette.SKY if cat_value in {"tech", "product"} else Palette.LILAC,
                          avatar_url=responder.avatar_url,
                          footer_extra=f"Image/source: {result.source_url}" if result.source_url else "Images are linked from their original sources")
        if result.assets:
            first.set_image(url=result.assets[0].image_url)
            first.add_field(name="Image source", value=f"[Open original]({result.assets[0].source_url})", inline=True)
            if result.assets[0].credit:
                first.add_field(name="Credit / licence", value=truncate(result.assets[0].credit, 900), inline=True)
        embeds.append(first)

        for asset in result.assets[1:3]:
            extra = new_embed(title=truncate(asset.title, 180), color=Palette.SLATE,
                              avatar_url=responder.avatar_url,
                              footer_extra=asset.credit or "Image linked from original source")
            extra.set_image(url=asset.image_url)
            extra.description = f"[Open original source]({asset.source_url})"
            embeds.append(extra)

        await interaction.followup.send(embeds=embeds, allowed_mentions=NO_MENTIONS)


async def setup(bot) -> None:
    await bot.add_cog(VisualCog(bot))


def _not_found(subject: str, category: str) -> str:
    """Say exactly what was searched, in the language the member used, and what to try."""
    import re
    subject_clean = subject.replace("`", "'")[:80]
    if re.search(r"[\u0600-\u06FF]", subject):
        return f"لم أجد صوراً موثوقة لـ «{subject_clean}» في فئة {category}. جرّب الاسم الرسمي أو بالإنجليزية، أو غيّر الفئة."
    if len(re.findall(r"\b(?:le|la|les|des|une|un|est|avec|pour)\b", subject, re.I)) >= 1:
        return f"Aucune image fiable trouvée pour « {subject_clean} » ({category}). Essaie le nom officiel, en anglais de préférence, ou change de catégorie."
    return f"No reliable images found for \"{subject_clean}\" ({category}). Try the official name, or a different category."
