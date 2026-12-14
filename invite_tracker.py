import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands


DATA_FILE = Path(__file__).resolve().parent / "invite_data.json"
FAKE_ACCOUNT_AGE = timedelta(days=7)
DEFAULT_JOIN_EMBED = {
    "title": "Welcome, {username}!",
    "description": "{member} joined **{server}** using an invite from {inviter}.\nAccount age: {account_age}.\nNew account flag: {fake_status}.",
    "footer": "Welcome to {server}",
    "color": 0x57F287,
}
JOIN_VARIABLES = (
    "{member}", "{username}", "{display_name}", "{user_id}", "{server}", "{member_count}",
    "{inviter}", "{inviter_id}", "{inviter_invites}", "{invite_code}", "{account_age}",
    "{created_at}", "{fake_status}",
)
def load_data() -> dict:
    if not DATA_FILE.exists():
        return {"guilds": {}}
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"guilds": {}}
    return data if isinstance(data, dict) else {"guilds": {}}


def save_data(data: dict) -> None:
    temporary = DATA_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(DATA_FILE)


def can_manage_invites(interaction: discord.Interaction) -> bool:
    guild, user = interaction.guild, interaction.user
    return bool(
        guild is not None
        and isinstance(user, discord.Member)
        and (
            user.id == guild.owner_id
            or user.guild_permissions.administrator
            or user.guild_permissions.manage_guild
        )
    )


class InviteTrackerCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.data = load_data()
        self.invite_cache: dict[int, dict[str, dict[str, int | None]]] = {}

    def save(self) -> None:
        save_data(self.data)

    def guild_data(self, guild_id: int) -> dict:
        guilds = self.data.setdefault("guilds", {})
        config = guilds.setdefault(
            str(guild_id),
            {
                "log_channel_id": 0,
                "inviter_stats": {},
                "join_embed": DEFAULT_JOIN_EMBED.copy(),
            },
        )
        config.setdefault("log_channel_id", 0)
        config.setdefault("inviter_stats", {})
        config.setdefault("join_embed", DEFAULT_JOIN_EMBED.copy())
        migrated = config.pop("members", None) is not None
        migrated = config.pop("leave_embed", None) is not None or migrated
        for stats in config["inviter_stats"].values():
            if isinstance(stats, dict):
                migrated = stats.pop("active", None) is not None or migrated
                migrated = stats.pop("left", None) is not None or migrated
        if migrated:
            self.save()
        return config

    @staticmethod
    def render_text(template: str, values: dict[str, str], limit: int) -> str:
        rendered = str(template)
        for key, value in values.items():
            rendered = rendered.replace("{" + key + "}", str(value))
        return rendered[:limit]

    def render_embed(self, config: dict, values: dict[str, str]) -> discord.Embed:
        template = config.get("join_embed") or DEFAULT_JOIN_EMBED
        try:
            color_value = int(template.get("color", 0x5865F2))
            if not 0 <= color_value <= 0xFFFFFF:
                color_value = 0x5865F2
        except (TypeError, ValueError):
            color_value = 0x5865F2
        title = self.render_text(template.get("title", ""), values, 256)
        description = self.render_text(template.get("description", ""), values, 4096)
        embed = discord.Embed(
            title=title or None,
            description=description or None,
            color=discord.Color(color_value),
        )
        footer = self.render_text(template.get("footer", ""), values, 2048)
        if footer:
            embed.set_footer(text=footer)
        return embed

    @staticmethod
    def account_age_text(created_at: datetime) -> str:
        age = discord.utils.utcnow() - created_at
        days = max(0, age.days)
        if days:
            return f"{days} day(s)"
        hours = max(0, age.seconds // 3600)
        return f"{hours} hour(s)"

    def join_embed(self, guild: discord.Guild, member: discord.Member, record: dict) -> discord.Embed:
        inviter_id = record.get("inviter_id")
        config = self.guild_data(guild.id)
        inviter_stats = config["inviter_stats"].get(str(inviter_id), {}) if inviter_id else {}
        values = {
            "member": member.mention,
            "username": member.name,
            "display_name": member.display_name,
            "user_id": str(member.id),
            "server": guild.name,
            "member_count": str(guild.member_count or 0),
            "inviter": f"<@{inviter_id}>" if inviter_id else "Unknown",
            "inviter_id": str(inviter_id) if inviter_id else "Unknown",
            "inviter_invites": str(inviter_stats.get("total", 0)) if inviter_id else "Unknown",
            "invite_code": str(record.get("invite_code") or "Unknown"),
            "account_age": self.account_age_text(member.created_at),
            "created_at": discord.utils.format_dt(member.created_at, style="D"),
            "fake_status": "Yes (account younger than 7 days)" if record.get("fake") else "No",
        }
        return self.render_embed(config, values)

    async def read_invites(self, guild: discord.Guild) -> dict[str, dict[str, int | None]] | None:
        try:
            invites = await guild.invites()
        except (discord.Forbidden, discord.HTTPException):
            return None
        return {
            invite.code: {
                "uses": int(invite.uses or 0),
                "inviter_id": invite.inviter.id if invite.inviter else None,
            }
            for invite in invites
        }

    async def sync_guild(self, guild: discord.Guild) -> bool:
        current = await self.read_invites(guild)
        if current is None:
            return False
        self.invite_cache[guild.id] = current
        return True

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        for guild in self.bot.guilds:
            await self.sync_guild(guild)

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite) -> None:
        guild = invite.guild
        if not isinstance(guild, discord.Guild):
            return
        cache = self.invite_cache.setdefault(guild.id, {})
        cache[invite.code] = {
            "uses": int(invite.uses or 0),
            "inviter_id": invite.inviter.id if invite.inviter else None,
        }

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite) -> None:
        guild = invite.guild
        if isinstance(guild, discord.Guild):
            self.invite_cache.setdefault(guild.id, {}).pop(invite.code, None)

    async def log_event(self, guild: discord.Guild, embed: discord.Embed) -> None:
        config = self.guild_data(guild.id)
        channel_id = int(config.get("log_channel_id") or 0)
        channel = guild.get_channel(channel_id) if channel_id else None
        if isinstance(channel, discord.TextChannel):
            try:
                await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        guild = member.guild
        previous = self.invite_cache.get(guild.id)
        current = await self.read_invites(guild)
        inviter_id = None
        invite_code = None
        if current is not None:
            if previous is not None:
                used = [
                    (code, record)
                    for code, record in current.items()
                    if int(record["uses"] or 0) > int(previous.get(code, {}).get("uses") or 0)
                ]
                if used:
                    invite_code, record = max(
                        used,
                        key=lambda pair: int(pair[1]["uses"] or 0)
                        - int(previous.get(pair[0], {}).get("uses") or 0),
                    )
                    inviter_id = record.get("inviter_id")
            self.invite_cache[guild.id] = current

        config = self.guild_data(guild.id)
        fake = (discord.utils.utcnow() - member.created_at) < FAKE_ACCOUNT_AGE
        member_record = {
            "inviter_id": inviter_id,
            "invite_code": invite_code,
            "fake": fake,
        }
        if inviter_id:
            stats = config["inviter_stats"].setdefault(
                str(inviter_id), {"total": 0, "fake": 0}
            )
            stats["total"] += 1
            if fake:
                stats["fake"] += 1
        self.save()

        embed = self.join_embed(guild, member, member_record)
        embed.timestamp = discord.utils.utcnow()
        embed.set_thumbnail(url=member.display_avatar.url)
        await self.log_event(guild, embed)

    @app_commands.command(name="invites", description="View invite statistics for a member.")
    @app_commands.describe(member="The member whose invite statistics you want to view")
    async def invites(
        self, interaction: discord.Interaction, member: discord.Member | None = None
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command in a server.", ephemeral=True)
            return
        target = member or interaction.user
        config = self.guild_data(interaction.guild.id)
        stats = config["inviter_stats"].get(
            str(target.id), {"total": 0, "fake": 0}
        )
        embed = discord.Embed(
            title=f"Invites for {target.display_name}",
            color=discord.Color.blurple(),
        )
        embed.add_field(name="Total invited", value=str(stats.get("total", 0)), inline=True)
        embed.add_field(name="New accounts", value=str(stats.get("fake", 0)), inline=True)
        embed.set_footer(text="Invite tracking starts after King XF is configured.")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="inviterank", description="Show the server invite leaderboard.")
    async def invite_rank(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command in a server.", ephemeral=True)
            return
        config = self.guild_data(interaction.guild.id)
        ranking = sorted(
            (
                (int(user_id), stats)
                for user_id, stats in config["inviter_stats"].items()
            ),
            key=lambda row: int(row[1].get("total", 0)),
            reverse=True,
        )[:10]
        if ranking:
            description = "\n".join(
                f"**{position}.** <@{user_id}> — **{stats['total']}** total "
                f"({stats.get('fake', 0)} new accounts)"
                for position, (user_id, stats) in enumerate(ranking, start=1)
            )
        else:
            description = "No invite statistics have been recorded yet."
        await interaction.response.send_message(
            embed=discord.Embed(
                title="Invite Leaderboard",
                description=description,
                color=discord.Color.blurple(),
            ),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="invitedashboard", description="Open the invite tracking settings.")
    async def invite_dashboard(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not can_manage_invites(interaction):
            await interaction.response.send_message(
                "Only server managers can use the invite dashboard.", ephemeral=True
            )
            return
        await interaction.response.send_message(
            embed=make_dashboard_embed(self, interaction.guild),
            view=InviteDashboardView(self),
            ephemeral=True,
        )

    @app_commands.command(name="invitesync", description="Refresh invite data for this server.")
    async def invite_sync(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not can_manage_invites(interaction):
            await interaction.response.send_message(
                "Only server managers can refresh invite data.", ephemeral=True
            )
            return
        if await self.sync_guild(interaction.guild):
            await interaction.response.send_message(
                "Invite data refreshed. New joins can now be matched to invite codes.",
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                "I could not read server invites. Give King XF Manage Channels and try again.",
                ephemeral=True,
            )


def make_dashboard_embed(cog: InviteTrackerCog, guild: discord.Guild) -> discord.Embed:
    config = cog.guild_data(guild.id)
    channel = guild.get_channel(int(config.get("log_channel_id") or 0))
    total = sum(int(stats.get("total", 0)) for stats in config["inviter_stats"].values())
    embed = discord.Embed(
        title="Painel de Convites do King XF",
        description="Configure entry logs and refresh invite tracking.",
        color=discord.Color.blurple(),
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(name="Canal de registros", value=channel.mention if channel else "Não configurado", inline=True)
    embed.add_field(name="Entradas rastreadas", value=str(total), inline=True)
    join_template = config.get("join_embed") or DEFAULT_JOIN_EMBED
    embed.add_field(
        name="Embed de entrada",
        value=(
            f"Título: {str(join_template.get('title', ''))[:150]}\n"
            f"Descrição: {str(join_template.get('description', ''))[:300]}\n"
            f"Rodapé: {str(join_template.get('footer', ''))[:100] or 'Sem rodapé'}\n"
            f"Cor: #{int(join_template.get('color', 0x57F287)):06X}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Variáveis de entrada",
        value=", ".join(JOIN_VARIABLES),
        inline=False,
    )
    embed.add_field(name="Comandos", value="/invites, /inviterank e /invitesync", inline=False)
    embed.set_footer(text="A contagem começa após o rastreador ser ativado. Use os botões para editar e pré-visualizar.")
    embed.set_footer(text="King XF • painel renovado")
    embed.timestamp = discord.utils.utcnow()
    return embed


class InviteEmbedSettingsModal(discord.ui.Modal):
    def __init__(self, cog: InviteTrackerCog, guild_id: int) -> None:
        super().__init__(title="Personalizar embed de entrada")
        self.cog = cog
        config = cog.guild_data(guild_id)
        defaults = config.get("join_embed") or DEFAULT_JOIN_EMBED
        self.title_input = discord.ui.TextInput(
            label="Título",
            default=str(defaults.get("title", ""))[:256],
            required=False,
            max_length=256,
        )
        self.description_input = discord.ui.TextInput(
            label="Descrição",
            default=str(defaults.get("description", ""))[:2000],
            style=discord.TextStyle.paragraph,
            required=False,
            max_length=2000,
        )
        self.footer_input = discord.ui.TextInput(
            label="Rodapé (opcional)",
            default=str(defaults.get("footer", ""))[:200],
            required=False,
            max_length=200,
        )
        self.color_input = discord.ui.TextInput(
            label="Cor hexadecimal",
            placeholder="#57F287",
            default=f"#{int(defaults.get('color', 0x5865F2)):06X}",
            max_length=7,
        )
        for field in (self.title_input, self.description_input, self.footer_input, self.color_input):
            self.add_item(field)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not can_manage_invites(interaction):
            await interaction.response.send_message(
                "Only server managers can customize invite embeds.", ephemeral=True
            )
            return
        title = str(self.title_input.value).strip()
        description = str(self.description_input.value).strip()
        footer = str(self.footer_input.value).strip()
        color_text = str(self.color_input.value).strip()
        if not title and not description:
            await interaction.response.send_message(
                "Enter a title or a description for the embed.", ephemeral=True
            )
            return
        if not re.fullmatch(r"#?[0-9a-fA-F]{6}", color_text):
            await interaction.response.send_message(
                "Enter a six-digit hexadecimal color, such as #57F287.", ephemeral=True
            )
            return
        allowed_names = {variable[1:-1] for variable in JOIN_VARIABLES}
        used_names = set(re.findall(r"{([^{}]+)}", f"{title}\n{description}\n{footer}"))
        unknown = sorted(used_names - allowed_names)
        if unknown:
            await interaction.response.send_message(
                f"Unknown variable(s): {', '.join(unknown)}. Check the variable list in /invitedashboard.",
                ephemeral=True,
            )
            return
        config = self.cog.guild_data(interaction.guild.id)
        config["join_embed"] = {
            "title": title,
            "description": description,
            "footer": footer,
            "color": int(color_text.lstrip("#"), 16),
        }
        self.cog.save()
        await interaction.response.send_message(
            "The member-join embed was saved. Reopen /invitedashboard to see the updated preview.",
            ephemeral=True,
        )


class InviteLogChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, cog: InviteTrackerCog) -> None:
        super().__init__(
            placeholder="Escolha o canal de registros",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=1,
            row=0,
        )
        self.cog = cog

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not can_manage_invites(interaction):
            await interaction.response.send_message("Only server managers can change invite settings.", ephemeral=True)
            return
        config = self.cog.guild_data(interaction.guild.id)
        config["log_channel_id"] = self.values[0].id
        self.cog.save()
        await interaction.response.edit_message(
            embed=make_dashboard_embed(self.cog, interaction.guild),
            view=self.view,
        )


class InviteActionSelect(discord.ui.Select):
    def __init__(self, cog: InviteTrackerCog):
        self.cog = cog
        options = [
            discord.SelectOption(label="Limpar canal", value="clear", emoji="🧹", description="Remover canal de logs de convites"),
            discord.SelectOption(label="Atualizar convites", value="refresh", emoji="🔄", description="Sincronizar cache de convites"),
            discord.SelectOption(label="Ver painel", value="show", emoji="📊", description="Atualizar painel"),
            discord.SelectOption(label="Prévia embed", value="preview", emoji="👀", description="Ver exemplo do embed de entrada"),
        ]
        super().__init__(placeholder="Escolha uma ação de convites...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this in a server.", ephemeral=True); return
        action = self.values[0]
        if action == "clear":
            if not can_manage_invites(interaction):
                await interaction.response.send_message("Only server managers can change invite settings.", ephemeral=True); return
            config = self.cog.guild_data(interaction.guild.id)
            config["log_channel_id"] = 0
            self.cog.save()
            await interaction.response.edit_message(embed=make_dashboard_embed(self.cog, interaction.guild), view=InviteDashboardView(self.cog))
        elif action == "refresh":
            if not can_manage_invites(interaction):
                await interaction.response.send_message("Only server managers can refresh invite data.", ephemeral=True); return
            await interaction.response.defer(ephemeral=True, thinking=True)
            ok = await self.cog.refresh_invites(interaction.guild)
            if not ok:
                await interaction.followup.send("I could not read current invites. Check my Manage Server permission.", ephemeral=True); return
            await interaction.followup.send("Invite cache updated.", ephemeral=True)
            try:
                await interaction.message.edit(embed=make_dashboard_embed(self.cog, interaction.guild), view=InviteDashboardView(self.cog))
            except discord.HTTPException:
                pass
        elif action == "show":
            await interaction.response.edit_message(embed=make_dashboard_embed(self.cog, interaction.guild), view=InviteDashboardView(self.cog))
        elif action == "preview":
            if not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Use this in a server.", ephemeral=True); return
            record = {"inviter_id": interaction.user.id, "invite_code": "sample123", "fake": False}
            embed = self.cog.join_embed(interaction.guild, interaction.user, record)
            embed.timestamp = discord.utils.utcnow()
            embed.set_thumbnail(url=interaction.user.display_avatar.url)
            await interaction.response.send_message(content="Preview of the member-join embed:", embed=embed, ephemeral=True)


class InviteDashboardView(discord.ui.View):
    def __init__(self, cog: InviteTrackerCog) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        self.add_item(InviteLogChannelSelect(cog))
        self.add_item(InviteActionSelect(cog))

async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(InviteTrackerCog(bot))
