"""/memory — what Violet remembers about you. Opt-in, visible, erasable."""
from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from ..profiles import FIELDS, MAX_NOTES
from ..theme import Palette, new_embed
from ..utils import neutralize_mentions


class ProfileModal(discord.ui.Modal, title="Tell Violet about you"):
    def __init__(self, bot, user_id: int, guild_id: int = 0) -> None:
        super().__init__()
        self.bot, self.user_id, self.guild_id = bot, user_id, int(guild_id or 0)
        current = bot.profiles.get(user_id)
        hints = {
            "platform": "PC, PS5, Xbox, Switch, Android, iPhone…",
            "hardware": "e.g. RTX 3060, Ryzen 5 5600, 16 GB RAM / Galaxy S21",
            "favorites": "e.g. RPGs, Elden Ring, Hades, cozy games",
            "about": "Anything else that helps (language, budget, goals)",
        }
        self.inputs: dict[str, discord.ui.TextInput] = {}
        for key, label in FIELDS.items():
            field = discord.ui.TextInput(label=label, default=current.get(key, ""), placeholder=hints[key], required=False, max_length=200, style=discord.TextStyle.short)
            self.inputs[key] = field
            self.add_item(field)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.bot.profiles.set_fields(self.user_id, **{k: f.value for k, f in self.inputs.items()})
        view = MemoryView(self.bot, self.user_id, self.guild_id)
        await interaction.response.edit_message(embed=view.embed(), view=view)


class MemoryView(discord.ui.View):
    def __init__(self, bot, user_id: int, guild_id: int = 0) -> None:
        super().__init__(timeout=300)
        self.bot, self.user_id, self.guild_id = bot, user_id, int(guild_id or 0)

    def embed(self) -> discord.Embed:
        p = self.bot.profiles.get(self.user_id)
        lines = [f"**{label}:** {neutralize_mentions(p[key])}" for key, label in FIELDS.items() if p.get(key)]
        notes = p.get("notes", [])
        lines += [f"📝 {neutralize_mentions(n)}" for n in notes]
        learned_service = getattr(self.bot, "member_memory", None)
        learning_enabled = learned_service.learning_enabled(self.guild_id, self.user_id) if self.guild_id and learned_service else False
        learned = learned_service.prompt_text(self.guild_id, self.user_id) if self.guild_id and learned_service else ""
        if learned:
            lines += ["", "**Learned from our conversations (this server):**", neutralize_mentions(learned)]
        if self.guild_id and learned_service:
            lines += ["", f"**Automatic learning:** {'On' if learning_enabled else 'Paused'}"]
        body = "\n".join(lines) if lines else "_Nothing has been saved yet._"
        return new_embed(
            title="📔  What I remember about you",
            description=f"{body}\n\n-# Shared with the language service only to tailor my answers to you. You can also say “Violet, remember that …” (up to {MAX_NOTES} notes). Edit or erase anything at any time.",
            color=Palette.LILAC,
            avatar_url=self.bot.responder.avatar_url,
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    @discord.ui.button(label="Edit profile", emoji="✏️", style=discord.ButtonStyle.primary)
    async def edit(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(ProfileModal(self.bot, self.user_id, self.guild_id))

    @discord.ui.button(label="Clear notes", emoji="🧽", style=discord.ButtonStyle.secondary)
    async def clear_notes(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.bot.profiles.clear_notes(self.user_id)
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="Forget this chat", emoji="🧹", style=discord.ButtonStyle.secondary)
    async def forget_chat(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        cleared = self.bot.memory.clear((interaction.channel_id or 0, self.user_id))
        await interaction.response.send_message("🕯️ Our recent words here are forgotten." if cleared else "🕯️ There was nothing recent to forget.", ephemeral=True)

    @discord.ui.button(label="Toggle automatic learning", emoji="🧠", style=discord.ButtonStyle.secondary)
    async def toggle_learning(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not self.guild_id or not getattr(self.bot, "member_memory", None):
            await interaction.response.send_message("Automatic member learning is available only inside a server.", ephemeral=True)
            return
        enabled = not self.bot.member_memory.learning_enabled(self.guild_id, self.user_id)
        self.bot.member_memory.set_learning_enabled(self.guild_id, self.user_id, enabled)
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="Delete everything", emoji="⚠️", style=discord.ButtonStyle.danger)
    async def wipe(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.bot.profiles.delete(self.user_id)
        self.bot.memory.clear_user(self.user_id)
        if self.guild_id and getattr(self.bot, "member_memory", None):
            self.bot.member_memory.delete(self.guild_id, self.user_id)
        if self.guild_id and getattr(self.bot, "dialect_learning", None):
            self.bot.dialect_learning.delete_member(self.guild_id, self.user_id)
        await interaction.response.edit_message(embed=self.embed(), view=self)


class MemoryCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @app_commands.command(name="memory", description="Private: see, edit or erase what Violet remembers about YOU")
    async def memory(self, interaction: discord.Interaction) -> None:
        view = MemoryView(self.bot, interaction.user.id, interaction.guild_id or 0)
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(MemoryCog(bot))
