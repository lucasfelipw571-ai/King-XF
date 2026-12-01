import json
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from core.i18n import add_language_button


DATA_FILE = Path(__file__).resolve().parent / "welcome_data.json"
DEFAULT_EMBED = {
    "title": "Welcome to {server}, {username}!",
    "description": "Please read the rules and enjoy your stay, {member}!\nYou are member **#{member_count}**.",
    "footer": "Welcome to {server}",
    "color": 0x5865F2,
    "image_url": "",
}


def load_store() -> dict:
    try:
        value = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {"guilds": {}}
    except (OSError, json.JSONDecodeError):
        return {"guilds": {}}


def save_store(data: dict) -> None:
    temporary = DATA_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(DATA_FILE)


def can_manage(interaction: discord.Interaction) -> bool:
    return bool(
        interaction.guild
        and isinstance(interaction.user, discord.Member)
        and (
            interaction.user.id == interaction.guild.owner_id
            or interaction.user.guild_permissions.administrator
            or interaction.user.guild_permissions.manage_guild
        )
    )


def make_embed(config: dict, member: discord.Member) -> discord.Embed:
    values = {
        "member": member.mention,
        "username": member.name,
        "display_name": member.display_name,
        "user_id": str(member.id),
        "server": member.guild.name,
        "member_count": str(member.guild.member_count or 0),
    }

    def render(text: str, limit: int) -> str:
        for key, value in values.items():
            text = text.replace("{" + key + "}", value)
        return text[:limit]

    try:
        color = int(config.get("color", DEFAULT_EMBED["color"]))
        if not 0 <= color <= 0xFFFFFF:
            color = DEFAULT_EMBED["color"]
    except (TypeError, ValueError):
        color = DEFAULT_EMBED["color"]
    embed = discord.Embed(
        title=render(str(config.get("title", DEFAULT_EMBED["title"])), 256) or None,
        description=render(str(config.get("description", DEFAULT_EMBED["description"])), 4096) or None,
        color=discord.Color(color),
    )
    footer = render(str(config.get("footer", "")), 2048)
    if footer:
        embed.set_footer(text=footer)
    embed.set_thumbnail(url=member.display_avatar.url)
    image_url = str(config.get("image_url", "")).strip()
    if image_url.lower().startswith(("https://", "http://")):
        embed.set_image(url=image_url[:1000])
    return embed


class WelcomeEditModal(discord.ui.Modal, title="Personalizar boas-vindas"):
    title_text = discord.ui.TextInput(label="Título", max_length=256)
    description = discord.ui.TextInput(label="Descrição", style=discord.TextStyle.paragraph, max_length=1800)
    footer = discord.ui.TextInput(label="Rodapé (opcional)", required=False, max_length=200)
    color = discord.ui.TextInput(label="Cor hexadecimal (ex.: #5865F2)", default="#5865F2", max_length=7)
    image_url = discord.ui.TextInput(label="URL de imagem/banner (opcional)", required=False, max_length=1000)

    def __init__(self, cog: "WelcomeCog", guild_id: int, current: dict):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        self.title_text.default = str(current.get("title", DEFAULT_EMBED["title"]))[:256]
        self.description.default = str(current.get("description", DEFAULT_EMBED["description"]))[:1800]
        self.footer.default = str(current.get("footer", ""))[:200]
        self.image_url.default = str(current.get("image_url", ""))[:1000]
        try:
            self.color.default = f"#{int(current.get('color', 0x5865F2)):06X}"
        except (TypeError, ValueError):
            self.color.default = "#5865F2"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.color.value.strip().removeprefix("#")
        try:
            color = int(raw, 16)
            if len(raw) not in (3, 6) or color > 0xFFFFFF:
                raise ValueError
            if len(raw) == 3:
                color = int("".join(char * 2 for char in raw), 16)
        except ValueError:
            await interaction.response.send_message("Enter a valid hexadecimal color, such as `#5865F2`.", ephemeral=True)
            return
        image_url = self.image_url.value.strip()
        if image_url and not image_url.lower().startswith(("https://", "http://")):
            await interaction.response.send_message("The image URL must start with `https://` or `http://`.", ephemeral=True)
            return
        config = self.cog.config(self.guild_id)
        config["embed"] = {
            "title": self.title_text.value,
            "description": self.description.value,
            "footer": self.footer.value,
            "color": color,
            "image_url": image_url,
        }
        self.cog.save()
        await interaction.response.send_message("Welcome message saved.", ephemeral=True)


class WelcomeDashboard(discord.ui.View):
    def __init__(self, cog: "WelcomeCog", guild_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id

    @discord.ui.button(label="Escolher canal", style=discord.ButtonStyle.primary, row=0)
    async def channel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Select the channel where new members should be welcomed.",
            view=WelcomeChannelSelect(self.cog, self.guild_id),
            ephemeral=True,
        )

    @discord.ui.button(label="Personalizar mensagem", style=discord.ButtonStyle.secondary, row=0)
    async def edit_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(
            WelcomeEditModal(self.cog, self.guild_id, self.cog.config(self.guild_id).get("embed", {}))
        )

    @discord.ui.button(label="Ativar/desativar DM", style=discord.ButtonStyle.secondary, row=1)
    async def dm_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        config = self.cog.config(self.guild_id)
        config["dm_enabled"] = not config.get("dm_enabled", False)
        self.cog.save()
        state = "enabled" if config["dm_enabled"] else "disabled"
        await interaction.response.send_message(f"Welcome direct messages are now **{state}**.", ephemeral=True)

    @discord.ui.button(label="Pré-visualizar", style=discord.ButtonStyle.success, row=1)
    async def preview_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("This preview is only available in a server.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=make_embed(self.cog.config(self.guild_id).get("embed", DEFAULT_EMBED), interaction.user),
            ephemeral=True,
        )


class WelcomeChannelSelect(discord.ui.View):
    def __init__(self, cog: "WelcomeCog", guild_id: int):
        super().__init__(timeout=180)
        self.add_item(WelcomeTextChannel(cog, guild_id))


class WelcomeTextChannel(discord.ui.ChannelSelect):
    def __init__(self, cog: "WelcomeCog", guild_id: int):
        super().__init__(placeholder="Escolha o canal de boas-vindas", channel_types=[discord.ChannelType.text])
        self.cog = cog
        self.guild_id = guild_id

    async def callback(self, interaction: discord.Interaction):
        channel = self.values[0]
        config = self.cog.config(self.guild_id)
        config["channel_id"] = channel.id
        self.cog.save()
        await interaction.response.send_message(f"Welcome channel set to {channel.mention}.", ephemeral=True)


class WelcomeCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        try:
            self.data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.data = {"guilds": {}}
        self.data.setdefault("guilds", {})

    def save(self):
        save_store(self.data)

    def config(self, guild_id: int) -> dict:
        return self.data.setdefault("guilds", {}).setdefault(str(guild_id), {"channel_id": 0, "embed": DEFAULT_EMBED.copy(), "dm_enabled": False})

    @app_commands.command(name="welcomedashboard", description="Configure the new-member welcome message.")
    async def welcomedashboard(self, interaction: discord.Interaction):
        if not can_manage(interaction):
            await interaction.response.send_message("You need Manage Server permission to open this dashboard.", ephemeral=True)
            return
        config = self.config(interaction.guild_id)
        channel = interaction.guild.get_channel(config.get("channel_id", 0)) if interaction.guild else None
        embed = discord.Embed(title="Painel de boas-vindas", color=discord.Color.blurple())
        embed.description = (
            f"Canal: {channel.mention if channel else 'não configurado'}\n"
            f"DM para novos membros: {'ativada' if config.get('dm_enabled') else 'desativada'}\n\n"
            "Variáveis: `{member}`, `{username}`, `{display_name}`, `{user_id}`, `{server}`, `{member_count}`"
        )
        await interaction.response.send_message(embed=embed, view=WelcomeDashboard(self, interaction.guild_id), ephemeral=True)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        config = self.config(member.guild.id)
        channel = member.guild.get_channel(config.get("channel_id", 0))
        if isinstance(channel, discord.TextChannel):
            try:
                await channel.send(embed=make_embed(config.get("embed", DEFAULT_EMBED), member), allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))
            except discord.HTTPException:
                pass
        if config.get("dm_enabled"):
            try:
                await member.send(embed=make_embed(config.get("embed", DEFAULT_EMBED), member))
            except discord.HTTPException:
                pass


async def setup(bot: commands.Bot):
    await bot.add_cog(WelcomeCog(bot))
