"""Per-server language settings and reusable Discord language controls."""

import json
from pathlib import Path

import discord


PROJECT_DIR = Path(__file__).resolve().parent.parent
SETTINGS_FILE = PROJECT_DIR / "language_settings.json"
DEFAULT_LANGUAGE = "en"

# Broad language catalog (Discord locales + common extras).
LANGUAGES = {
    "en": "English",
    "pt-BR": "Português (Brasil)",
    "pt-PT": "Português (Portugal)",
    "es": "Español",
    "es-419": "Español (Latinoamérica)",
    "fr": "Français",
    "de": "Deutsch",
    "it": "Italiano",
    "nl": "Nederlands",
    "pl": "Polski",
    "ru": "Русский",
    "uk": "Українська",
    "tr": "Türkçe",
    "ar": "العربية",
    "he": "עברית",
    "hi": "हिन्दी",
    "bn": "বাংলা",
    "ur": "اردو",
    "id": "Bahasa Indonesia",
    "ms": "Bahasa Melayu",
    "th": "ไทย",
    "vi": "Tiếng Việt",
    "zh-CN": "中文 (简体)",
    "zh-TW": "中文 (繁體)",
    "ja": "日本語",
    "ko": "한국어",
    "sv": "Svenska",
    "da": "Dansk",
    "no": "Norsk",
    "fi": "Suomi",
    "cs": "Čeština",
    "sk": "Slovenčina",
    "hu": "Magyar",
    "ro": "Română",
    "bg": "Български",
    "el": "Ελληνικά",
    "hr": "Hrvatski",
    "sr": "Српски",
    "lt": "Lietuvių",
    "lv": "Latviešu",
    "et": "Eesti",
    "sl": "Slovenščina",
    "ca": "Català",
    "gl": "Galego",
    "eu": "Euskara",
    "fil": "Filipino",
    "ta": "தமிழ்",
    "te": "తెలుగు",
    "mr": "मराठी",
    "fa": "فارسی",
    "sw": "Kiswahili",
    "af": "Afrikaans",
}

LANGUAGE_CODES = list(LANGUAGES.keys())
PAGE_SIZE = 25


def _page_count() -> int:
    return max(1, (len(LANGUAGE_CODES) + PAGE_SIZE - 1) // PAGE_SIZE)


def _page_for_language(code: str) -> int:
    if code not in LANGUAGES:
        return 0
    index = LANGUAGE_CODES.index(code)
    return index // PAGE_SIZE


TEXT = {
    "en": {
        "language": "Language",
        "language_saved_public": "Language changed to **{language}**. New bot messages in this server will use this language.",
        "language_manager_only": "Only server managers can change the server language.",
        "language_server_only": "The language setting is only available inside a server.",
    },
    "pt-BR": {
        "language": "Idioma",
        "language_saved_public": "Idioma alterado para **{language}**. As novas mensagens do bot neste servidor usarão este idioma.",
        "language_manager_only": "Somente gerentes do servidor podem mudar o idioma do servidor.",
        "language_server_only": "A configuração de idioma só está disponível dentro de um servidor.",
    },
    "es": {
        "language": "Idioma",
        "language_saved_public": "Idioma cambiado a **{language}**. Los nuevos mensajes del bot en este servidor usarán este idioma.",
        "language_manager_only": "Solo los administradores del servidor pueden cambiar el idioma.",
        "language_server_only": "La configuración de idioma solo está disponible dentro de un servidor.",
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


def language_embed(guild_id: int, page: int = 0) -> discord.Embed:
    # Admin UI is intentionally always in Portuguese (ephemeral/private).
    current = language_for(guild_id)
    total_pages = _page_count()
    page = max(0, min(page, total_pages - 1))
    start = page * PAGE_SIZE + 1
    end = min(len(LANGUAGE_CODES), (page + 1) * PAGE_SIZE)
    embed = discord.Embed(title="Idioma do Bot", color=discord.Color.blurple())
    embed.description = (
        "Escolha o idioma que o bot deve usar nas **novas mensagens públicas/comandos** deste servidor.\n"
        "Mensagens privadas (ephemeral) do painel continuam em português."
    )
    embed.add_field(name="Idioma atual", value=f"{LANGUAGES[current]} (`{current}`)", inline=False)
    embed.add_field(name="Idiomas disponíveis", value=str(len(LANGUAGES)), inline=True)
    embed.add_field(name="Página", value=f"{page + 1}/{total_pages} ({start}-{end})", inline=True)
    embed.set_footer(text="King XF • use o seletor abaixo para mudar o idioma")
    return embed


class LanguageSelect(discord.ui.Select):
    def __init__(self, guild_id: int, page: int = 0):
        self.guild_id = guild_id
        self.page = page
        current = language_for(guild_id)
        codes = LANGUAGE_CODES[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
        options = [
            discord.SelectOption(
                label=LANGUAGES[code][:100],
                value=code,
                description=code,
                default=(code == current),
            )
            for code in codes
        ]
        super().__init__(
            placeholder="Selecione o idioma de saída do bot",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not is_server_manager(interaction):
            await interaction.response.send_message(
                "Somente gerentes do servidor podem mudar o idioma do servidor.",
                ephemeral=True,
            )
            return
        language = self.values[0]
        set_language(self.guild_id, language)
        page = _page_for_language(language)
        await interaction.response.edit_message(
            embed=language_embed(self.guild_id, page),
            view=LanguagePickerView(self.guild_id, page),
        )
        await interaction.followup.send(
            f"Idioma salvo: **{LANGUAGES[language]}** (`{language}`). As novas mensagens públicas do bot usarão este idioma.",
            ephemeral=True,
        )


class LanguagePickerView(discord.ui.View):
    def __init__(self, guild_id: int, page: int = 0):
        super().__init__(timeout=300)
        self.guild_id = guild_id
        self.page = max(0, min(page, _page_count() - 1))
        self.add_item(LanguageSelect(guild_id, self.page))
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        total = _page_count()
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                if child.custom_id == "lang_prev":
                    child.disabled = self.page <= 0
                elif child.custom_id == "lang_next":
                    child.disabled = self.page >= total - 1

    @discord.ui.button(label="◀ Anterior", style=discord.ButtonStyle.secondary, custom_id="lang_prev", row=1)
    async def prev_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_server_manager(interaction):
            await interaction.response.send_message(
                "Somente gerentes do servidor podem mudar o idioma do servidor.",
                ephemeral=True,
            )
            return
        self.page = max(0, self.page - 1)
        await interaction.response.edit_message(
            embed=language_embed(self.guild_id, self.page),
            view=LanguagePickerView(self.guild_id, self.page),
        )

    @discord.ui.button(label="Próxima ▶", style=discord.ButtonStyle.secondary, custom_id="lang_next", row=1)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_server_manager(interaction):
            await interaction.response.send_message(
                "Somente gerentes do servidor podem mudar o idioma do servidor.",
                ephemeral=True,
            )
            return
        self.page = min(_page_count() - 1, self.page + 1)
        await interaction.response.edit_message(
            embed=language_embed(self.guild_id, self.page),
            view=LanguagePickerView(self.guild_id, self.page),
        )


class LanguageButton(discord.ui.Button):
    def __init__(self, guild_id: int):
        super().__init__(label="Idioma", emoji="🌐", style=discord.ButtonStyle.secondary)
        self.guild_id = guild_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if not is_server_manager(interaction):
            await interaction.response.send_message(
                "Somente gerentes do servidor podem mudar o idioma do servidor.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            embed=language_embed(self.guild_id, _page_for_language(language_for(self.guild_id))),
            view=LanguagePickerView(self.guild_id, _page_for_language(language_for(self.guild_id))),
            ephemeral=True,
        )


def add_language_button(view: discord.ui.View, guild_id: int | None) -> discord.ui.View:
    """Adds the common language control once to an administrative dashboard."""
    if guild_id and not any(isinstance(item, LanguageButton) for item in view.children):
        view.add_item(LanguageButton(guild_id))
    return view
