"""Per-server language settings and reusable Discord language controls."""

import json
from pathlib import Path

import discord


PROJECT_DIR = Path(__file__).resolve().parent.parent
SETTINGS_FILE = PROJECT_DIR / "language_settings.json"
DEFAULT_LANGUAGE = "en"
LANGUAGES = {
    "en": "English",
    "pt-BR": "Português (Brasil)",
    "es": "Español",
}

TEXT = {
    "en": {
        "language": "Language",
        "language_title": "King XF Language",
        "language_description": "Choose the language King XF should use for new messages in this server. This affects future bot messages; existing messages are not edited.",
        "language_current": "Current language",
        "language_saved": "King XF will now use **{language}** for new messages in this server.",
        "language_manager_only": "Only server managers can change the server language.",
        "language_server_only": "The language setting is only available inside a server.",
        "language_select": "Choose the output language",
    },
    "pt-BR": {
        "language": "Idioma",
        "language_title": "Idioma do King XF",
        "language_description": "Escolha o idioma que o King XF deve usar nas novas mensagens deste servidor. Mensagens já enviadas não são alteradas.",
        "language_current": "Idioma atual",
        "language_saved": "O King XF usará **{language}** nas novas mensagens deste servidor.",
        "language_manager_only": "Somente gerentes do servidor podem mudar o idioma do servidor.",
        "language_server_only": "A configuração de idioma só está disponível dentro de um servidor.",
        "language_select": "Escolha o idioma das mensagens",
    },
    "es": {
        "language": "Idioma",
        "language_title": "Idioma de King XF",
        "language_description": "Elige el idioma que King XF debe usar en los nuevos mensajes de este servidor. Los mensajes existentes no se modifican.",
        "language_current": "Idioma actual",
        "language_saved": "King XF ahora usará **{language}** para los nuevos mensajes de este servidor.",
        "language_manager_only": "Solo los administradores del servidor pueden cambiar el idioma.",
        "language_server_only": "La configuración de idioma solo está disponible dentro de un servidor.",
        "language_select": "Elige el idioma de salida",
    },
}


def _load() -> dict:
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"guilds": {}}
    except (OSError, json.JSONDecodeError):
        return {"guilds": {}}


_settings = _load()
_settings.setdefault("guilds", {})


def _save() -> None:
    temporary = SETTINGS_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(_settings, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(SETTINGS_FILE)


def language_for(guild_id: int | None) -> str:
    if not guild_id:
        return DEFAULT_LANGUAGE
    language = _settings["guilds"].get(str(guild_id), DEFAULT_LANGUAGE)
    return language if language in LANGUAGES else DEFAULT_LANGUAGE


def set_language(guild_id: int, language: str) -> None:
    if language not in LANGUAGES:
        raise ValueError("Unsupported language")
    _settings["guilds"][str(guild_id)] = language
    _save()


def text(guild_id: int | None, key: str, **values: object) -> str:
    language = language_for(guild_id)
    template = TEXT.get(language, TEXT[DEFAULT_LANGUAGE]).get(key)
    if template is None:
        template = TEXT[DEFAULT_LANGUAGE].get(key, key)
    return template.format(**values)


def is_server_manager(interaction: discord.Interaction) -> bool:
    return bool(
        interaction.guild
        and isinstance(interaction.user, discord.Member)
        and (
            interaction.user.id == interaction.guild.owner_id
            or interaction.user.guild_permissions.administrator
            or interaction.user.guild_permissions.manage_guild
        )
    )


class LanguageSelect(discord.ui.Select):
    def __init__(self, guild_id: int):
        self.guild_id = guild_id
        current = language_for(guild_id)
        super().__init__(
            placeholder=text(guild_id, "language_select"),
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label=label, value=code, default=code == current)
                for code, label in LANGUAGES.items()
            ],
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not is_server_manager(interaction):
            await interaction.response.send_message(text(self.guild_id, "language_manager_only"), ephemeral=True)
            return
        language = self.values[0]
        set_language(self.guild_id, language)
        await interaction.response.edit_message(
            embed=language_embed(self.guild_id), view=LanguagePickerView(self.guild_id)
        )
        await interaction.followup.send(
            text(self.guild_id, "language_saved", language=LANGUAGES[language]), ephemeral=True
        )


class LanguagePickerView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=300)
        self.add_item(LanguageSelect(guild_id))


def language_embed(guild_id: int) -> discord.Embed:
    embed = discord.Embed(title=text(guild_id, "language_title"), color=discord.Color.blurple())
    embed.description = text(guild_id, "language_description")
    embed.add_field(name=text(guild_id, "language_current"), value=LANGUAGES[language_for(guild_id)], inline=False)
    return embed


class LanguageButton(discord.ui.Button):
    def __init__(self, guild_id: int):
        super().__init__(label=text(guild_id, "language"), emoji="🌐", style=discord.ButtonStyle.secondary)
        self.guild_id = guild_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if not is_server_manager(interaction):
            await interaction.response.send_message(text(self.guild_id, "language_manager_only"), ephemeral=True)
            return
        await interaction.response.send_message(
            embed=language_embed(self.guild_id), view=LanguagePickerView(self.guild_id), ephemeral=True
        )


def add_language_button(view: discord.ui.View, guild_id: int | None) -> discord.ui.View:
    """Adds the common language control once to an administrative dashboard."""
    if guild_id and not any(isinstance(item, LanguageButton) for item in view.children):
        view.add_item(LanguageButton(guild_id))
    return view
