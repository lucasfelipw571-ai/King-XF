import re

import discord
from discord import app_commands
from discord.ext import commands

from core.i18n import add_language_button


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


def make_embed(title: str, description: str, footer: str, color: int, image_url: str) -> discord.Embed:
    embed = discord.Embed(
        title=title[:256] or None,
        description=description[:4096] or None,
        color=discord.Color(color),
    )
    if footer:
        embed.set_footer(text=footer[:2048])
    if image_url:
        embed.set_image(url=image_url[:1000])
    return embed


class EmbedModal(discord.ui.Modal, title="Criar ou editar embed"):
    title_text = discord.ui.TextInput(label="Título", required=False, max_length=256)
    description = discord.ui.TextInput(label="Descrição", style=discord.TextStyle.paragraph, max_length=3500)
    footer = discord.ui.TextInput(label="Rodapé (opcional)", required=False, max_length=200)
    color = discord.ui.TextInput(label="Cor hexadecimal", default="#5865F2", max_length=7)
    image_url = discord.ui.TextInput(label="URL da imagem (opcional)", required=False, max_length=1000)

    def __init__(self, target_channel: discord.abc.Messageable):
        super().__init__()
        self.target_channel = target_channel

    async def on_submit(self, interaction: discord.Interaction):
        raw = self.color.value.strip().removeprefix("#")
        if not re.fullmatch(r"(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})", raw):
            await interaction.response.send_message("Enter a color such as `#5865F2`.", ephemeral=True)
            return
        if len(raw) == 3:
            raw = "".join(char * 2 for char in raw)
        image_url = self.image_url.value.strip()
        if image_url and not image_url.lower().startswith(("https://", "http://")):
            await interaction.response.send_message("The image URL must start with `https://` or `http://`.", ephemeral=True)
            return
        embed = make_embed(self.title_text.value, self.description.value, self.footer.value, int(raw, 16), image_url)
        await interaction.response.send_message(
            "Pré-visualização do embed. Clique em **Publicar embed** para enviá-lo ao canal onde abriu o painel.",
            embed=embed,
            view=PublishEmbedView(self.target_channel, embed),
            ephemeral=True,
        )


class PublishEmbedView(discord.ui.View):
    def __init__(self, channel: discord.abc.Messageable, embed: discord.Embed):
        super().__init__(timeout=300)
        self.channel = channel
        self.embed = embed

    @discord.ui.button(label="Publicar embed", style=discord.ButtonStyle.success)
    async def publish(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            await self.channel.send(embed=self.embed, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException):
            await interaction.response.send_message("I could not post the embed. Check my channel permissions.", ephemeral=True)
            return
        button.disabled = True
        await interaction.response.edit_message(content="Embed published.", view=self)


class EmbedEditorView(discord.ui.View):
    def __init__(self, target_channel: discord.abc.Messageable, guild_id: int | None):
        super().__init__(timeout=300)
        self.target_channel = target_channel
        add_language_button(self, guild_id)

    @discord.ui.button(label="Personalizar embed", style=discord.ButtonStyle.primary)
    async def customize(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(EmbedModal(self.target_channel))


class EmbedEditorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="embededitor", description="Open the embed creation dashboard.")
    async def embededitor(self, interaction: discord.Interaction):
        if not can_manage(interaction):
            await interaction.response.send_message("You need Manage Server permission to open the embed editor.", ephemeral=True)
            return
        if interaction.channel is None or not hasattr(interaction.channel, "send"):
            await interaction.response.send_message("Open the embed editor in a text channel.", ephemeral=True)
            return
        embed = discord.Embed(
            title="Editor de embeds",
            description="Personalize o título, a descrição, a cor e a imagem. Revise a prévia antes de publicar.",
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed, view=EmbedEditorView(interaction.channel, interaction.guild_id), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(EmbedEditorCog(bot))
