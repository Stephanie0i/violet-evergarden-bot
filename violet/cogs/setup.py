"""Interactive server setup wizard: channels, roles, welcome/verification copy and portal publishing."""
from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from ..evergarden.verification_ui import post_portal
from ..theme import truncate

log = logging.getLogger("violet.setup")

CHANNEL_FIELDS = {
    "welcome_channel_id": "Welcome channel",
    "verification_channel_id": "Verification portal channel",
    "admin_review_channel_id": "Staff verification review channel",
    "birthday_channel_id": "Birthday channel",
}
ROLE_FIELDS = {
    "verified_role_id": "Verified member role",
    "unverified_role_id": "Unverified / quarantine role",
}


class VerificationRolesView(discord.ui.View):
    """Explicit two-role setup with a Save button; selections are not applied until saved."""

    def __init__(self, bot, guild: discord.Guild, owner_id: int) -> None:
        super().__init__(timeout=600)
        self.bot, self.guild, self.owner_id = bot, guild, owner_id
        settings = bot.server_settings(guild.id)
        self.verified_role_id = settings.verified_role_id
        self.unverified_role_id = settings.unverified_role_id

        verified = discord.ui.RoleSelect(
            placeholder="Choose the Verified member role", min_values=1, max_values=1, row=0,
            default_values=[discord.SelectDefaultValue(id=self.verified_role_id, type=discord.SelectDefaultValueType.role)] if self.verified_role_id else [],
        )
        verified.callback = self._verified
        self.add_item(verified)

        unverified = discord.ui.RoleSelect(
            placeholder="Choose the Unverified / quarantine role", min_values=1, max_values=1, row=1,
            default_values=[discord.SelectDefaultValue(id=self.unverified_role_id, type=discord.SelectDefaultValueType.role)] if self.unverified_role_id else [],
        )
        unverified.callback = self._unverified
        self.add_item(unverified)

        save = discord.ui.Button(label="Save verification roles", emoji="💾", style=discord.ButtonStyle.success, row=2)
        save.callback = self._save
        self.add_item(save)
        cancel = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.secondary, row=2)
        cancel.callback = self._cancel
        self.add_item(cancel)

    def embed(self, notice: str = "") -> discord.Embed:
        e = self.bot.theme.embed(
            "primary", title="🛡️ Verification roles",
            description=(notice + "\n\n" if notice else "")
            + "Choose the two roles used by the verification workflow. New members receive **Unverified**; when staff approve their application, Violet gives **Verified** and removes **Unverified**. Nothing is saved until you press **Save verification roles**.",
        )
        e.add_field(name="Verified", value=f"<@&{self.verified_role_id}>" if self.verified_role_id else "Not selected", inline=True)
        e.add_field(name="Unverified", value=f"<@&{self.unverified_role_id}>" if self.unverified_role_id else "Not selected", inline=True)
        e.add_field(name="Role hierarchy", value="Violet's bot role must be above both roles and have **Manage Roles**.", inline=False)
        return e

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id and interaction.permissions.manage_guild:
            return True
        await interaction.response.send_message("You need **Manage Server** permission to configure verification roles.", ephemeral=True)
        return False

    async def _verified(self, interaction: discord.Interaction) -> None:
        values = interaction.data.get("values", []) if interaction.data else []
        self.verified_role_id = int(values[0]) if values else None
        await interaction.response.edit_message(embed=self.embed("Verified role selected. Save to apply."), view=self)

    async def _unverified(self, interaction: discord.Interaction) -> None:
        values = interaction.data.get("values", []) if interaction.data else []
        self.unverified_role_id = int(values[0]) if values else None
        await interaction.response.edit_message(embed=self.embed("Unverified role selected. Save to apply."), view=self)

    async def _save(self, interaction: discord.Interaction) -> None:
        if not self.verified_role_id or not self.unverified_role_id:
            await interaction.response.send_message("Select both verification roles before saving.", ephemeral=True)
            return
        if self.verified_role_id == self.unverified_role_id:
            await interaction.response.send_message("The Verified and Unverified roles must be different.", ephemeral=True)
            return
        verified = self.guild.get_role(self.verified_role_id)
        unverified = self.guild.get_role(self.unverified_role_id)
        if verified is None or unverified is None:
            await interaction.response.send_message("One of those roles no longer exists. Select both again.", ephemeral=True)
            return
        me = self.guild.me
        if me is None or not me.guild_permissions.manage_roles:
            await interaction.response.send_message("Violet needs the **Manage Roles** permission.", ephemeral=True)
            return
        if me.top_role <= verified or me.top_role <= unverified:
            await interaction.response.send_message("Move Violet's bot role above both verification roles, then save again.", ephemeral=True)
            return
        self.bot.guild_setup.set(
            self.guild.id,
            verified_role_id=self.verified_role_id,
            unverified_role_id=self.unverified_role_id,
        )
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(embed=self.embed("✅ Verification roles saved."), view=self)

    async def _cancel(self, interaction: discord.Interaction) -> None:
        self.stop()
        await interaction.response.edit_message(embed=self.bot.theme.embed("info", description="Verification role setup cancelled."), view=None)


class SetupView(discord.ui.View):
    def __init__(self, bot, guild: discord.Guild, owner_id: int) -> None:
        super().__init__(timeout=900)
        self.bot, self.guild, self.owner_id = bot, guild, owner_id
        self.notice = ""
        # Discord Views have five rows; each select consumes an entire row.
        # Split channels and roles/actions across two pages instead of
        # attempting to place two RoleSelects in row 3.
        self.page = 0
        self.rebuild()

    def settings(self):
        return self.bot.server_settings(self.guild.id)

    def embed(self) -> discord.Embed:
        s = self.settings()
        page_label = "Page 1/2 · Channels" if self.page == 0 else "Page 2/2 · Roles & actions"
        page_help = (
            "Choose the welcome, verification, staff-review and birthday channels."
            if self.page == 0 else
            "Configure the two verification roles here. Use /theme for welcome and portal appearance, and /roles for the existing requestable-role workflow."
        )
        save_note = "Channel selections are saved automatically." if self.page == 0 else "Role selections are saved only when you press Save verification roles."
        description = (self.notice + "\n\n" if self.notice else "") + f"**{page_label}**\n{page_help} {save_note}"
        e = self.bot.theme.embed("primary", title="🧭 Violet — Server Setup", description=description)
        for field, label in CHANNEL_FIELDS.items():
            value = getattr(s, field)
            e.add_field(name=label, value=f"<#{value}>" if value else "Not configured", inline=True)
        for field, label in ROLE_FIELDS.items():
            value = getattr(s, field)
            e.add_field(name=label, value=f"<@&{value}>" if value else "Not configured", inline=True)
        e.add_field(name="Welcome & portal customization", value="Use `/theme` (Branding & welcome / Verification portal).", inline=False)
        e.add_field(name="Requestable role", value="Use the existing `/roles` command. This setup does not duplicate that workflow.", inline=False)
        e.add_field(name="Important", value="The Server Members Intent must also be enabled in the Discord Developer Portal and `ENABLE_MEMBERS_INTENT=true` in `.env` for join welcomes and automatic quarantine roles. Restart after changing it.", inline=False)
        return e

    def rebuild(self) -> None:
        self.clear_items()
        s = self.settings()

        if self.page == 0:
            # One channel select per row. Selects occupy all five units.
            for row, (field, label) in enumerate(CHANNEL_FIELDS.items()):
                current = getattr(s, field)
                select = discord.ui.ChannelSelect(
                    placeholder=f"Set {label}", channel_types=[discord.ChannelType.text],
                    min_values=0, max_values=1, row=row,
                    default_values=[discord.SelectDefaultValue(id=current, type=discord.SelectDefaultValueType.channel)] if current else [],
                )
                select.callback = self._channel_callback(field, label)
                self.add_item(select)

            next_button = discord.ui.Button(label="Next: verification roles", emoji="➡️", style=discord.ButtonStyle.primary, row=4)
            next_button.callback = self._next_page
            self.add_item(next_button)
            health_button = discord.ui.Button(label="Run health check", emoji="🩺", style=discord.ButtonStyle.secondary, row=4)
            health_button.callback = self._health
            self.add_item(health_button)
            return

        # Page two is deliberately compact. Verification roles have their own
        # explicit Save workflow; /theme and /roles remain the canonical commands.
        for label, emoji, callback in (
            ("Configure verification roles", "🛡️", self._verification_roles),
            ("Publish / refresh portal", "📨", self._publish),
            ("Run health check", "🩺", self._health),
            ("Back: channels", "⬅️", self._previous_page),
        ):
            button = discord.ui.Button(
                label=label, emoji=emoji,
                style=discord.ButtonStyle.primary if label.startswith("Configure") else discord.ButtonStyle.secondary,
                row=0,
            )
            button.callback = callback
            self.add_item(button)

    async def _next_page(self, interaction: discord.Interaction) -> None:
        self.page = 1
        await self.refresh(interaction)

    async def _previous_page(self, interaction: discord.Interaction) -> None:
        self.page = 0
        await self.refresh(interaction)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id and interaction.permissions.manage_guild:
            return True
        await interaction.response.send_message("You need **Manage Server** permission to use this setup panel.", ephemeral=True)
        return False

    async def refresh(self, interaction: discord.Interaction, notice: str = "") -> None:
        self.notice = notice
        self.rebuild()
        if interaction.response.is_done():
            await interaction.edit_original_response(embed=self.embed(), view=self)
        else:
            await interaction.response.edit_message(embed=self.embed(), view=self)

    def _channel_callback(self, field: str, label: str):
        async def callback(interaction: discord.Interaction) -> None:
            values = interaction.data.get("values", []) if interaction.data else []
            self.bot.guild_setup.set(self.guild.id, **{field: int(values[0]) if values else None})
            await self.refresh(interaction, f"{label}: " + (f"<#{values[0]}>" if values else "disabled"))
        return callback

    def _role_callback(self, field: str, label: str):
        async def callback(interaction: discord.Interaction) -> None:
            values = interaction.data.get("values", []) if interaction.data else []
            role_id = int(values[0]) if values else None
            self.bot.guild_setup.set(self.guild.id, **{field: role_id})
            await self.refresh(interaction, f"{label}: " + (f"<@&{role_id}>" if role_id else "disabled"))
        return callback

    async def _verification_roles(self, interaction: discord.Interaction) -> None:
        view = VerificationRolesView(self.bot, self.guild, self.owner_id)
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)

    async def _publish(self, interaction: discord.Interaction) -> None:
        channel_id = self.settings().verification_channel_id
        if not channel_id:
            await interaction.response.send_message("Choose a **Verification portal channel** on page 1 first.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            channel = self.guild.get_channel(channel_id) or await self.guild.fetch_channel(channel_id)
            message = await post_portal(self.bot, channel, self.guild)
        except discord.HTTPException as exc:
            log.exception("Could not publish the verification portal")
            await interaction.followup.send(f"❌ I couldn't post in <#{channel_id}>: {exc.text or exc}. Check my permissions there.", ephemeral=True)
            return
        await interaction.followup.send(f"✅ Verification portal published in {message.jump_url}", ephemeral=True)

    async def _health(self, interaction: discord.Interaction) -> None:
        cog = self.bot.get_cog("SetupCheckCog")
        if cog is None:
            await self.refresh(interaction, "Setup check module is not loaded.")
            return
        groups = cog.gather(self.guild)
        embed = self.bot.theme.embed("primary", title="🩺 Setup health")
        for title, checks in groups.items():
            embed.add_field(name=title, value="\n".join(c.line for c in checks)[:1000], inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)


class SetupCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @app_commands.command(name="setup", description="Configure Violet's channels and verification roles")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def setup_panel(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return
        view = SetupView(self.bot, interaction.guild, interaction.user.id)
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(SetupCog(bot))
