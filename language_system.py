import discord
from discord import app_commands
from discord.ext import commands

from core.i18n import LanguagePickerView, is_server_manager, language_embed, text


class LanguageCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="language", description="Choose the language used by King XF in this server.")
    async def language(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(text(None, "language_server_only"), ephemeral=True)
            return
        if not is_server_manager(interaction):
            await interaction.response.send_message(text(interaction.guild_id, "language_manager_only"), ephemeral=True)
            return
        await interaction.response.send_message(
            embed=language_embed(interaction.guild_id),
            view=LanguagePickerView(interaction.guild_id),
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(LanguageCog(bot))
