import discord
from discord import app_commands
from discord.ext import commands

from core.i18n import LanguagePickerView, is_server_manager, language_embed, language_for, _page_for_language


class LanguageCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _send_settings(self, interaction: discord.Interaction) -> None:
        # Painel privado (ephemeral) sempre em português.
        if interaction.guild is None:
            await interaction.response.send_message(
                "A configuração de idioma só está disponível dentro de um servidor.",
                ephemeral=True,
            )
            return
        if not is_server_manager(interaction):
            await interaction.response.send_message(
                "Somente gerentes do servidor podem mudar o idioma do servidor.",
                ephemeral=True,
            )
            return
        page = _page_for_language(language_for(interaction.guild_id))
        await interaction.response.send_message(
            embed=language_embed(interaction.guild_id, page),
            view=LanguagePickerView(interaction.guild_id, page),
            ephemeral=True,
        )

    @app_commands.command(name="language", description="Escolha o idioma usado pelo bot neste servidor.")
    async def language(self, interaction: discord.Interaction) -> None:
        await self._send_settings(interaction)

    @app_commands.command(name="settings", description="Abrir configurações do bot neste servidor.")
    async def settings(self, interaction: discord.Interaction) -> None:
        await self._send_settings(interaction)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(LanguageCog(bot))
